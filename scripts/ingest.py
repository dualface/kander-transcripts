#!/usr/bin/env python3
import argparse
from concurrent.futures import ProcessPoolExecutor
import hashlib
import ipaddress
import json
import os
import pathlib
import re
import shutil
import sqlite3
import sys
from urllib.parse import unquote, urlparse
from datetime import datetime, timezone, timedelta

TZ_SHANGHAI = timezone(timedelta(hours=8))

CC_SKIP_TYPES = {
    "api-request-blob",
    "api-request-shape",
    "api-request",
    "data-flow-records",
    "atis-latch",
    "session-owner",
}

ACCOUNT_ID_KEYS = {
    "accountUuid",
    "organizationUuid",
    "creator_account_id",
    "creator_user_id",
}

NOISE_PREFIXES = (
    "You are a memory relevance compressor utility",
)

RE_PEM = re.compile(
    r"-----BEGIN [A-Z0-9 ]*PRIVATE KEY-----[\s\S]*?-----END [A-Z0-9 ]*PRIVATE KEY-----"
)
RE_DATA_URI = re.compile(
    r"data:((?:image|audio|video)/[a-zA-Z0-9.+-]+|application/pdf);base64,[A-Za-z0-9+/=\r\n]{100,}"
)
RE_OV_SESSION_START = re.compile(
    r"<openviking-context\b[^>]*source=\\?[\"'](?:session-start|startup)\\?[\"'][^>]*>[\s\S]*?</openviking-context>",
    re.IGNORECASE,
)
RE_OV_PROFILE_OR_MEMS = re.compile(
    r"<(?:user-profile|available-memories)\b[^>]*>[\s\S]*?</(?:user-profile|available-memories)>",
    re.IGNORECASE,
)
RE_OV_MEMORY_BLOCK = re.compile(
    r"<memory\b[^>]*>[\s\S]*?</memory>",
    re.IGNORECASE,
)
RE_JWT = re.compile(
    r"\beyJ[A-Za-z0-9_-]{10,}\.eyJ[A-Za-z0-9_-]{10,}\.[A-Za-z0-9_-]{10,}\b"
)
RE_TOKEN_PREFIXES = re.compile(
    r"\b(?:"
    r"sk-(?:ant-|proj-|live-|test-|svcacct-)?[A-Za-z0-9_-]{20,}"
    r"|(?:ghp|gho|ghu|ghs|ghr)_[A-Za-z0-9]{20,}"
    r"|github_pat_[A-Za-z0-9_]{20,}"
    r"|AIza[0-9A-Za-z_-]{30,}"
    r"|(?:AKIA|ASIA)[0-9A-Z]{16}"
    r"|xox[baprs]-[0-9A-Za-z-]{10,}"
    r"|ya29\.[0-9A-Za-z_-]{20,}"
    r"|npm_[A-Za-z0-9]{20,}"
    r"|pypi-[A-Za-z0-9_-]{20,}"
    r"|glpat-[A-Za-z0-9_-]{20,}"
    r")\b"
)
RE_AUTH_HEADER = re.compile(
    r"(?i)\b(Authorization|Proxy-Authorization)(\s*[:=]\s*)(?:Bearer|Basic|Token)\s+[^\s\"'`\\,;{}]+"
)
RE_BEARER = re.compile(
    r"(?i)\b(Bearer\s+)[A-Za-z0-9._~+/=-]{16,}"
)
RE_COOKIE_HEADER = re.compile(
    r"(?i)\b(Cookie|Set-Cookie)(\s*[:=]\s*)([^\r\n\"']{12,})"
)
RE_URL_CREDS = re.compile(
    r"\b(https?|ssh|postgres(?:ql)?|mysql|redis|mongodb(?:\+srv)?|amqp)://([^:/\s@\"'`]+):([^@\s\"'`]+)@"
)
RE_ENV_SECRET = re.compile(
    r"(?i)\b([A-Z0-9_]*(?:API_KEY|SECRET_KEY|ACCESS_TOKEN|REFRESH_TOKEN|PRIVATE_KEY|CLIENT_SECRET|PASSWORD|PASSWD|AUTH_TOKEN|SESSION_TOKEN|WEBHOOK_SECRET|SIGNING_SECRET))(\s*[=:]\s*)(['\"]?)([A-Za-z0-9._~+/=-]{12,})\3"
)
RE_EMAIL = re.compile(
    r"\b[A-Za-z0-9._%+-]+@[A-Za-z0-9.-]+\.[A-Za-z]{2,}\b"
)
RE_IPV4 = re.compile(
    r"(?<![0-9A-Za-z._-])((?:25[0-5]|2[0-4]\d|1\d\d|[1-9]?\d)(?:\.(?:25[0-5]|2[0-4]\d|1\d\d|[1-9]?\d)){3})(?![0-9A-Za-z._-])"
)
RE_CN_PHONE = re.compile(
    r"(?<!\d)(?:\+?86[-\s]?)?(1[3-9]\d{9})(?!\d)"
)
RE_GITHUB_REPO = re.compile(
    r"(?:https?://|git@)github\.com[:/]([A-Za-z0-9_.-]+/[A-Za-z0-9_.-]+)"
)
EMAIL_CODE_TLDS = {
    "go", "ts", "tsx", "js", "jsx", "py", "rs", "md", "json", "jsonl",
    "yaml", "yml", "toml", "sh", "css", "html", "swift", "kt", "java",
    "cpp", "hpp", "txt", "log", "lock", "env", "sql",
}
SAFE_SECRET_VALUES = {
    "redacted", "example", "placeholder", "changeme", "your_api_key",
    "your-api-key", "test_api_key", "dummy_secret", "fake_token",
}


RE_MAP_TOKEN = re.compile(r"__OVMAP_(HOST|PP|LAN|OH):([0-9a-f]+)__")


class PlaceholderMap:
    @staticmethod
    def _enc(raw):
        return raw.encode("utf-8").hex()

    def get_host(self, raw):
        return f"__OVMAP_HOST:{self._enc(raw.lower())}__"

    def get_private_project(self, raw):
        return f"__OVMAP_PP:{self._enc(raw.lower())}__"

    def get_lan_ip(self, ip):
        return f"__OVMAP_LAN:{self._enc(ip)}__"

    def get_other_hash(self, h):
        return f"__OVMAP_OH:{self._enc(h.lower())}__"


def resolve_placeholders(text, rmap):
    if "__OVMAP_" not in text:
        return text
    def _rep(m):
        kind = m.group(1)
        key = bytes.fromhex(m.group(2)).decode("utf-8")
        if kind == "HOST":
            return rmap.get_host(key)
        if kind == "PP":
            return rmap.get_private_project(key)
        if kind == "LAN":
            return rmap.get_lan_ip(key)
        return rmap.get_other_hash(key)
    return RE_MAP_TOKEN.sub(_rep, text)


def idx_to_letters(n):
    out = []
    while True:
        out.append(chr(ord("A") + (n % 26)))
        n = n // 26 - 1
        if n < 0:
            break
    return "".join(reversed(out))


class RedactionMap:
    def __init__(self, path):
        self.path = pathlib.Path(path)
        self.data = {
            "hosts": {},
            "private_projects": {},
            "lan_ips": {},
            "other_hashes": {},
            "session_ids": {},
        }
        self.dirty = False
        if self.path.is_file():
            loaded = json.loads(self.path.read_text(encoding="utf-8"))
            for k in self.data:
                if isinstance(loaded.get(k), dict):
                    self.data[k] = loaded[k]

    def get_host(self, raw):
        key = raw.lower()
        table = self.data["hosts"]
        if key not in table:
            table[key] = f"HOST_{idx_to_letters(len(table))}"
            self.dirty = True
        return table[key]

    def get_private_project(self, raw):
        key = raw.lower()
        table = self.data["private_projects"]
        if key not in table:
            table[key] = f"PRIVATE_PROJECT_{len(table) + 1}"
            self.dirty = True
        return table[key]

    def get_lan_ip(self, ip):
        table = self.data["lan_ips"]
        if ip not in table:
            table[ip] = f"LAN_IP_{len(table) + 1}"
            self.dirty = True
        return table[ip]

    def get_other_hash(self, h):
        key = h.lower()
        table = self.data["other_hashes"]
        if key not in table:
            table[key] = f"OTHER_PROJECT_HASH_{len(table) + 1}"
            self.dirty = True
        return table[key]

    def get_short_id(self, agent, raw_session_id):
        key = f"{agent}:{raw_session_id}"
        table = self.data["session_ids"]
        if key not in table:
            digest = hashlib.sha256(key.encode("utf-8")).hexdigest()[:8]
            table[key] = digest
            self.dirty = True
        return table[key]

    def save(self):
        if not self.dirty:
            return
        self.path.parent.mkdir(parents=True, exist_ok=True)
        self.path.write_text(
            json.dumps(self.data, ensure_ascii=False, indent=2, sort_keys=True) + "\n",
            encoding="utf-8",
        )
        self.dirty = False


class Redactor:
    def __init__(self, cfg, rmap):
        self.cfg = cfg
        self.rmap = rmap
        self.counts = self.empty_counts()
        self.email_allow = {e.lower() for e in cfg.get("email_allowlist", [])}
        self.ip_allow = set(cfg.get("ip_allowlist", []))
        self.kander_hashes = sorted([h for h in cfg.get("kander_worktree_hashes", []) if h], key=len, reverse=True)
        self.other_hashes = sorted([h for h in cfg.get("other_worktree_hashes", []) if h], key=len, reverse=True)
        self.extra_secrets = sorted([s for s in cfg.get("extra_secret_literals", []) if s], key=len, reverse=True)

        home_lits = []
        cc_home_lits = []
        for hd in sorted(cfg.get("home_dirs", []), key=len, reverse=True):
            if not hd:
                continue
            home_lits.append(hd)
            if "\\" in hd:
                home_lits.append(hd.replace("\\", "\\\\"))
                home_lits.append(hd.replace("\\", "/"))
            if hd.startswith("/"):
                cc_home_lits.append(hd.replace("/", "-"))
        home_lits = sorted(set(home_lits), key=len, reverse=True)
        cc_home_lits = sorted(set(cc_home_lits), key=len, reverse=True)
        self.home_dir_re = (
            re.compile("|".join(re.escape(x) for x in home_lits), re.IGNORECASE)
            if home_lits
            else None
        )
        self.cc_home_dir_re = (
            re.compile("|".join(re.escape(x) for x in cc_home_lits), re.IGNORECASE)
            if cc_home_lits
            else None
        )

        self.private_projects = sorted(
            [p for p in cfg.get("private_projects", []) if p],
            key=len,
            reverse=True,
        )
        self.private_project_re = (
            re.compile(
                r"(?<![A-Za-z0-9])(?:" + "|".join(re.escape(p) for p in self.private_projects) + r")(?![A-Za-z0-9])",
                re.IGNORECASE,
            )
            if self.private_projects
            else None
        )
        self.private_project_lower = [p.lower() for p in self.private_projects]

        self.hosts = sorted(
            [h for h in cfg.get("hosts", []) if h],
            key=len,
            reverse=True,
        )
        self.host_re = (
            re.compile(
                r"(?<![A-Za-z0-9_])(?:" + "|".join(re.escape(h) for h in self.hosts) + r")(?![A-Za-z0-9_])",
                re.IGNORECASE,
            )
            if self.hosts
            else None
        )

        pdoms = sorted([d for d in cfg.get("private_domains", []) if d], key=len, reverse=True)
        self.private_domain_re = (
            re.compile("|".join(re.escape(d) for d in pdoms), re.IGNORECASE)
            if pdoms
            else None
        )

        unames = sorted([u for u in cfg.get("usernames", []) if u], key=len, reverse=True)
        self.username_re = (
            re.compile(
                r"(?<![A-Za-z0-9_])(?:" + "|".join(re.escape(u) for u in unames) + r")(?![A-Za-z0-9_])",
                re.IGNORECASE,
            )
            if unames
            else None
        )

        self.other_hash_re = (
            re.compile("|".join(re.escape(h) for h in self.other_hashes), re.IGNORECASE)
            if self.other_hashes
            else None
        )

    @staticmethod
    def empty_counts():
        return {
            "secrets": 0,
            "pii": 0,
            "paths": 0,
            "hosts": 0,
            "private_projects": 0,
            "omitted_blocks": 0,
        }

    def reset_counts(self):
        self.counts = self.empty_counts()

    def _redact_ov_memory(self, match):
        block = match.group(0)
        low = block.lower()
        for p in self.private_project_lower:
            if p in low:
                self.counts["omitted_blocks"] += 1
                return "[OMITTED:OFF_TOPIC_PRIVATE]"
        return block

    def redact_text(self, text):
        if not text or len(text) < 3:
            return text

        if "<" in text and ("<openviking-context" in text or "<user-profile" in text or "<available-memories" in text):
            text, n = RE_OV_SESSION_START.subn("[OMITTED:SESSION_INJECTED_PRIVATE_CONTEXT]", text)
            self.counts["omitted_blocks"] += n
            text, n = RE_OV_PROFILE_OR_MEMS.subn("[OMITTED:SESSION_INJECTED_PRIVATE_CONTEXT]", text)
            self.counts["omitted_blocks"] += n
            if "<memory " in text:
                text = RE_OV_MEMORY_BLOCK.sub(self._redact_ov_memory, text)

        if "base64," in text:
            def _rep_data_uri(m):
                self.counts["omitted_blocks"] += 1
                return f"[OMITTED:BINARY_MEDIA mime={m.group(1)} bytes={len(m.group(0))}]"
            text = RE_DATA_URI.sub(_rep_data_uri, text)

        if "PRIVATE KEY-----" in text:
            text, n = RE_PEM.subn("[REDACTED:PRIVATE_KEY]", text)
            self.counts["secrets"] += n

        for lit in self.extra_secrets:
            if lit in text:
                c = text.count(lit)
                text = text.replace(lit, "[REDACTED:SECRET]")
                self.counts["secrets"] += c

        if "eyJ" in text:
            text, n = RE_JWT.subn("[REDACTED:TOKEN]", text)
            self.counts["secrets"] += n

        if len(text) >= 16 and ("-" in text or "_" in text or "AIza" in text or "AKIA" in text or "ASIA" in text or "ya29." in text):
            text, n = RE_TOKEN_PREFIXES.subn("[REDACTED:SECRET]", text)
            self.counts["secrets"] += n

        if "://" in text and "@" in text:
            text, n = RE_URL_CREDS.subn(r"\1://[REDACTED:USER]:[REDACTED:PASSWORD]@", text)
            self.counts["secrets"] += n

        low_check = None
        if "auth" in text or "Auth" in text or "AUTH" in text or "bearer" in text or "Bearer" in text or "BEARER" in text:
            text, n = RE_AUTH_HEADER.subn(r"\1\2[REDACTED:AUTH_HEADER]", text)
            self.counts["secrets"] += n
            text, n = RE_BEARER.subn(r"\1[REDACTED:TOKEN]", text)
            self.counts["secrets"] += n

        if "ookie" in text or "OOKIE" in text:
            def _rep_cookie(m):
                val = m.group(3)
                if "=" in val and not val.strip().startswith(("[REDACTED", "string", "Option")):
                    self.counts["secrets"] += 1
                    return f"{m.group(1)}{m.group(2)}[REDACTED:COOKIE]"
                return m.group(0)
            text = RE_COOKIE_HEADER.sub(_rep_cookie, text)

        if len(text) >= 16 and ("=" in text or ":" in text):
            def _rep_env_secret(m):
                val = m.group(4)
                low = val.lower()
                if low in SAFE_SECRET_VALUES or low.startswith(("redacted", "example", "dummy", "mock", "test_", "fake_")):
                    return m.group(0)
                self.counts["secrets"] += 1
                return f"{m.group(1)}{m.group(2)}{m.group(3)}[REDACTED:SECRET]{m.group(3)}"
            text = RE_ENV_SECRET.sub(_rep_env_secret, text)

        if self.private_domain_re is not None and "." in text:
            text, n = self.private_domain_re.subn("[REDACTED:PRIVATE_DOMAIN]", text)
            self.counts["secrets"] += n

        if "@" in text and "." in text:
            def _rep_email(m):
                em = m.group(0)
                if em.lower() in self.email_allow:
                    return em
                tld = em.rsplit(".", 1)[-1].lower()
                if tld in EMAIL_CODE_TLDS:
                    return em
                self.counts["pii"] += 1
                return "[REDACTED:EMAIL]"
            text = RE_EMAIL.sub(_rep_email, text)

        if "." in text and any(ch.isdigit() for ch in text):
            def _rep_ip(m):
                ip_s = m.group(1)
                if ip_s in self.ip_allow:
                    return ip_s
                try:
                    ip = ipaddress.IPv4Address(ip_s)
                except ValueError:
                    return ip_s
                if ip.is_loopback or ip.is_unspecified:
                    return ip_s
                if ip.is_private or (ipaddress.IPv4Address("100.64.0.0") <= ip <= ipaddress.IPv4Address("100.127.255.255")):
                    self.counts["hosts"] += 1
                    return self.rmap.get_lan_ip(ip_s)
                start = m.start()
                prefix = text[max(0, start - 16):start].lower()
                if re.search(r"(?:version|ver|v|release|go|node|python|rust|chrome|safari|webkit|mozilla|darwin|linux)\s*[:=/]?\s*$", prefix):
                    return ip_s
                self.counts["pii"] += 1
                return "[REDACTED:IP]"
            text = RE_IPV4.sub(_rep_ip, text)

        if self.home_dir_re is not None and ("/" in text or "\\" in text):
            text, n = self.home_dir_re.subn("<HOME>", text)
            self.counts["paths"] += n

        if self.cc_home_dir_re is not None and "-" in text:
            text, n = self.cc_home_dir_re.subn("-HOME", text)
            self.counts["paths"] += n

        if len(text) >= 32:
            for h in self.kander_hashes:
                if h in text:
                    c = text.count(h)
                    text = text.replace(h, "<KANDER_PROJECT_HASH>")
                    self.counts["paths"] += c

            if self.other_hash_re is not None:
                def _rep_oh(m):
                    self.counts["private_projects"] += 1
                    return self.rmap.get_other_hash(m.group(0))
                text = self.other_hash_re.sub(_rep_oh, text)

        if self.private_project_re is not None and len(text) >= 4:
            def _rep_pp(m):
                self.counts["private_projects"] += 1
                return self.rmap.get_private_project(m.group(0))
            text = self.private_project_re.sub(_rep_pp, text)

        if self.host_re is not None and len(text) >= 4:
            def _rep_host(m):
                self.counts["hosts"] += 1
                return self.rmap.get_host(m.group(0))
            text = self.host_re.sub(_rep_host, text)

        if self.username_re is not None and len(text) >= 3:
            text, n = self.username_re.subn("DEV_USER", text)
            self.counts["paths"] += n

        return text

    def redact_obj(self, obj):
        if isinstance(obj, str):
            return self.redact_text(obj)
        if isinstance(obj, list):
            return [self.redact_obj(x) for x in obj]
        if isinstance(obj, dict):
            if (
                obj.get("type") == "base64"
                and isinstance(obj.get("data"), str)
                and len(obj["data"]) > 200
            ):
                mime = obj.get("media_type") or obj.get("mimeType") or "application/octet-stream"
                self.counts["omitted_blocks"] += 1
                out = {}
                for k, v in obj.items():
                    if k == "data":
                        out[k] = f"[OMITTED:BINARY_MEDIA mime={mime} bytes={len(v)}]"
                    else:
                        out[k] = self.redact_obj(v)
                return out
            if (
                isinstance(obj.get("mimeType"), str)
                and obj["mimeType"].startswith(("image/", "audio/", "video/"))
                and isinstance(obj.get("data"), str)
                and len(obj["data"]) > 200
            ):
                mime = obj["mimeType"]
                self.counts["omitted_blocks"] += 1
                out = {}
                for k, v in obj.items():
                    if k == "data":
                        out[k] = f"[OMITTED:BINARY_MEDIA mime={mime} bytes={len(v)}]"
                    else:
                        out[k] = self.redact_obj(v)
                return out

            out = {}
            for k, v in obj.items():
                rk = self.redact_text(k) if isinstance(k, str) else k
                if k in ACCOUNT_ID_KEYS and v not in (None, ""):
                    self.counts["pii"] += 1
                    out[rk] = "[REDACTED:ACCOUNT_ID]"
                else:
                    out[rk] = self.redact_obj(v)
            return out
        return obj


def to_shanghai_iso(ts_str, fallback_mtime=None):
    if ts_str:
        s = ts_str.strip()
        if s.endswith("Z"):
            s = s[:-1] + "+00:00"
        try:
            dt = datetime.fromisoformat(s)
            if dt.tzinfo is None:
                dt = dt.replace(tzinfo=timezone.utc)
            return dt.astimezone(TZ_SHANGHAI).isoformat(timespec="seconds")
        except ValueError:
            pass
    if fallback_mtime is not None:
        return datetime.fromtimestamp(fallback_mtime, tz=TZ_SHANGHAI).isoformat(timespec="seconds")
    return datetime.now(tz=TZ_SHANGHAI).isoformat(timespec="seconds")


def write_jsonl_parts(dest_dir, base_name, lines, max_part_bytes):
    for old in dest_dir.glob(f"{base_name}*.jsonl"):
        old.unlink()
    encoded = [(ln + "\n").encode("utf-8") for ln in lines]
    total = sum(len(b) for b in encoded)
    if total <= max_part_bytes:
        out_path = dest_dir / f"{base_name}.jsonl"
        with out_path.open("wb") as fh:
            for b in encoded:
                fh.write(b)
        return [f"{base_name}.jsonl"], total

    parts = []
    part_idx = 1
    cur_buf = bytearray()
    for b in encoded:
        if cur_buf and len(cur_buf) + len(b) > max_part_bytes:
            fname = f"{base_name}.part{part_idx:03d}.jsonl"
            (dest_dir / fname).write_bytes(cur_buf)
            parts.append(fname)
            part_idx += 1
            cur_buf = bytearray()
        cur_buf.extend(b)
    if cur_buf or not parts:
        fname = f"{base_name}.part{part_idx:03d}.jsonl"
        (dest_dir / fname).write_bytes(cur_buf)
        parts.append(fname)
    return parts, total


def make_title_and_summary(agent, first_prompt, role, phase):
    cleaned = re.sub(r"<[^>]+>", " ", first_prompt or "")
    cleaned = re.sub(r"\s+", " ", cleaned).strip()
    if len(cleaned) > 72:
        title = cleaned[:72].rstrip() + "..."
    elif cleaned:
        title = cleaned
    else:
        title = f"Kander 开发会话（{agent}）"
    parts = [f"使用 {agent} 进行的 Kander 开发会话"]
    if phase:
        parts.append(f"阶段：{phase}")
    if role:
        parts.append(f"角色：{role}")
    summary = "，".join(parts) + "。"
    return title, summary


def infer_tags_and_phase(text_hint, agent):
    low = (text_hint or "").lower()
    tags = [agent]
    phase = None
    if "v2" in low or "202612" in low:
        phase = "v2"
    if "formal" in low or "lean" in low:
        tags.append("formal")
        if not phase:
            phase = "formal"
    if "worktree" in low:
        tags.append("worktree")
    if "review" in low or "pmqa" in low:
        tags.append("review")
    if "leader" in low:
        tags.append("leader")
    if "dispatch" in low or "orchestr" in low or "group" in low:
        tags.append("orchestration")
    if "release" in low or "gate" in low or "ci" in low:
        tags.append("release")
    if "gc" in low or "cleanup" in low or "prune" in low:
        tags.append("maintenance")
    role = None
    if "leader" in low:
        role = "leader"
    elif "review" in low or "pmqa" in low:
        role = "reviewer"
    elif "worktree" in low:
        role = "worker"
    return sorted(set(tags)), phase, role


def is_kander_path(path_str, cfg):
    if not path_str:
        return False
    s = path_str.replace("\\", "/")
    for ex in cfg.get("excluded_path_substrings", []):
        if ex and ex in s:
            return False
    for kp in cfg.get("kander_repo_paths", []):
        kp_norm = kp.replace("\\", "/").rstrip("/")
        if s == kp_norm or s.startswith(kp_norm + "/"):
            return True
    for h in cfg.get("kander_worktree_hashes", []):
        if h and h in s:
            return True
    return False


def is_kander_cc_dirname(name, cfg):
    for ex in cfg.get("excluded_path_substrings", []):
        if ex and ex in name:
            return False
    for kp in cfg.get("kander_repo_paths", []):
        enc = kp.replace("\\", "/").rstrip("/").replace("/", "-")
        if name == enc or name.startswith(enc + "-"):
            return True
    for h in cfg.get("kander_worktree_hashes", []):
        if h and h in name:
            return True
    return False


def is_kander_cursor_dirname(name, cfg):
    for ex in cfg.get("excluded_path_substrings", []):
        if ex and ex in name:
            return False
    for kp in cfg.get("kander_repo_paths", []):
        enc = kp.replace("\\", "/").strip("/").replace("/", "-")
        if name == enc or name.startswith(enc + "-"):
            return True
    return False


def discover_claude_code(cfg, source_root):
    cc_root = source_root / ".claude/projects"
    if not cc_root.exists():
        return []
    items = []
    for d in sorted(cc_root.iterdir()):
        if not d.is_dir() or not is_kander_cc_dirname(d.name, cfg):
            continue
        for f in sorted(d.glob("*.jsonl")):
            sub_dir = d / f.stem / "subagents"
            subs = sorted(sub_dir.glob("*.jsonl")) if sub_dir.is_dir() else []
            items.append({
                "agent": "claude-code",
                "source_format": "claude-code-jsonl",
                "source_id": f.stem,
                "main_file": f,
                "sub_files": subs,
                "dir_hint": d.name,
            })
    return items


def discover_codex(cfg, source_root):
    items = []
    seen = set()
    for sub in ("sessions", "archived_sessions"):
        cx_root = source_root / ".codex" / sub
        if not cx_root.exists():
            continue
        for f in sorted(cx_root.rglob("*.jsonl")):
            try:
                with f.open("r", encoding="utf-8", errors="ignore") as fh:
                    first = fh.readline()
                obj = json.loads(first)
                payload = obj.get("payload") if isinstance(obj, dict) else None
                if not isinstance(payload, dict):
                    continue
                cwd = payload.get("cwd", "")
                if not is_kander_path(cwd, cfg):
                    continue
                sid = payload.get("id") or payload.get("session_id") or f.stem
                if sid in seen:
                    continue
                seen.add(sid)
                items.append({
                    "agent": "codex",
                    "source_format": "codex-jsonl",
                    "source_id": sid,
                    "main_file": f,
                    "sub_files": [],
                    "dir_hint": cwd,
                })
            except Exception:
                continue
    return items


def _uri_to_path(uri):
    s = (uri or "").strip()
    if s.startswith("file://"):
        return unquote(urlparse(s).path)
    return s


def discover_antigravity(cfg, source_root):
    cli_root = source_root / ".gemini/antigravity-cli"
    ag_root = cli_root / "brain"
    if not ag_root.exists():
        return []

    db_path = cli_root / "conversation_summaries.db"
    if db_path.is_file():
        con = sqlite3.connect(f"file:{db_path}?mode=ro", uri=True)
        try:
            rows = con.execute(
                "SELECT conversation_id, title, workspace_uris, parent_conversation_id, agent_name "
                "FROM conversation_summaries ORDER BY last_modified_time ASC"
            ).fetchall()
        finally:
            con.close()

        matched = {}
        for cid, title, ws_raw, parent_id, agent_name in rows:
            try:
                uris = json.loads(ws_raw) if ws_raw and ws_raw.strip().startswith("[") else [ws_raw]
            except Exception:
                uris = [ws_raw]
            paths = [_uri_to_path(u) for u in uris if u]
            hit_path = None
            for p in paths:
                if is_kander_path(p, cfg):
                    hit_path = p
                    break
            if not hit_path:
                continue
            d = ag_root / cid
            tfull = d / ".system_generated/logs/transcript_full.jsonl"
            tcomp = d / ".system_generated/logs/transcript.jsonl"
            target = tfull if tfull.is_file() else (tcomp if tcomp.is_file() else None)
            if not target:
                continue
            matched[cid] = {
                "cid": cid,
                "title": (title or "").strip(),
                "parent_id": (parent_id or "").strip(),
                "agent_name": (agent_name or "").strip() or None,
                "main_file": target,
                "source_format": "antigravity-full-jsonl" if target == tfull else "antigravity-compact-jsonl",
                "dir_hint": hit_path,
                "children": [],
            }

        roots = []
        for cid, info in matched.items():
            pid = info["parent_id"]
            if pid and pid in matched:
                matched[pid]["children"].append(info)
            else:
                roots.append(info)

        items = []
        for info in roots:
            sub_specs = [
                {"path": ch["main_file"], "id": ch["cid"], "role": ch["agent_name"]}
                for ch in info["children"]
            ]
            items.append({
                "agent": "antigravity",
                "source_format": info["source_format"],
                "source_id": info["cid"],
                "main_file": info["main_file"],
                "sub_files": [s["path"] for s in sub_specs],
                "sub_specs": sub_specs,
                "dir_hint": info["dir_hint"],
                "preset_title": info["title"],
            })
        return items

    items = []
    for d in sorted(ag_root.iterdir()):
        if not d.is_dir():
            continue
        tfull = d / ".system_generated/logs/transcript_full.jsonl"
        tcomp = d / ".system_generated/logs/transcript.jsonl"
        target = tfull if tfull.is_file() else (tcomp if tcomp.is_file() else None)
        if not target:
            continue
        probe = tcomp if tcomp.is_file() else tfull
        try:
            with probe.open("r", encoding="utf-8", errors="ignore") as fh:
                head = fh.read(16384)
        except Exception:
            continue
        matched_hint = None
        for m in re.findall(r"/[^\s\"'\\<>]+", head):
            if is_kander_path(m, cfg):
                matched_hint = m
                break
        if not matched_hint:
            continue
        items.append({
            "agent": "antigravity",
            "source_format": "antigravity-full-jsonl" if target == tfull else "antigravity-compact-jsonl",
            "source_id": d.name,
            "main_file": target,
            "sub_files": [],
            "dir_hint": matched_hint,
        })
    return items


def discover_pi(cfg, source_root):
    pi_root = source_root / ".pi"
    if not pi_root.exists():
        return []
    items = []
    for f in sorted(pi_root.rglob("*.jsonl")):
        try:
            with f.open("r", encoding="utf-8", errors="ignore") as fh:
                first = fh.readline()
            obj = json.loads(first)
            cwd = obj.get("cwd", "") if isinstance(obj, dict) else ""
            if not is_kander_path(cwd, cfg):
                continue
            sid = obj.get("id") or f.stem
            items.append({
                "agent": "pi",
                "source_format": "pi-jsonl",
                "source_id": sid,
                "main_file": f,
                "sub_files": [],
                "dir_hint": cwd,
            })
        except Exception:
            continue
    return items


def discover_cursor(cfg, source_root):
    cur_root = source_root / ".cursor/projects"
    if not cur_root.exists():
        return []
    items = []
    for d in sorted(cur_root.iterdir()):
        if not d.is_dir() or not is_kander_cursor_dirname(d.name, cfg):
            continue
        tx_root = d / "agent-transcripts"
        if not tx_root.is_dir():
            continue
        for f in sorted(tx_root.rglob("*.jsonl")):
            if "subagents" in f.parts:
                continue
            sub_dir = f.parent / "subagents"
            subs = sorted(sub_dir.glob("*.jsonl")) if sub_dir.is_dir() else []
            items.append({
                "agent": "cursor",
                "source_format": "cursor-jsonl",
                "source_id": f.stem,
                "main_file": f,
                "sub_files": subs,
                "dir_hint": d.name,
            })
    return items


def extract_cc_user_text(obj):
    msg = obj.get("message")
    if not isinstance(msg, dict):
        return ""
    c = msg.get("content", "")
    if isinstance(c, str):
        return c
    if isinstance(c, list):
        parts = []
        for item in c:
            if isinstance(item, dict) and item.get("type") == "text":
                parts.append(str(item.get("text", "")))
        return "\n".join(parts)
    return ""


def process_jsonl_file(path, agent, redactor):
    out_lines = []
    models = set()
    agent_version = None
    first_ts = None
    last_ts = None
    turns = 0
    tool_calls = 0
    first_prompt = ""

    with path.open("r", encoding="utf-8", errors="ignore") as fh:
        for raw_line in fh:
            line = raw_line.strip()
            if not line:
                continue
            try:
                obj = json.loads(line)
            except json.JSONDecodeError:
                continue
            if not isinstance(obj, dict):
                continue

            if agent == "claude-code":
                t = obj.get("type")
                if t in CC_SKIP_TYPES:
                    continue
                ts = obj.get("timestamp")
                if ts:
                    if not first_ts:
                        first_ts = ts
                    last_ts = ts
                if not agent_version and obj.get("version"):
                    agent_version = str(obj["version"])
                if t == "user":
                    txt = extract_cc_user_text(obj)
                    if txt.strip():
                        if not first_prompt:
                            first_prompt = txt.strip()
                            if any(first_prompt.startswith(p) for p in NOISE_PREFIXES):
                                return None
                        turns += 1
                elif t == "assistant":
                    msg = obj.get("message") or {}
                    if isinstance(msg, dict):
                        if msg.get("model"):
                            models.add(str(msg["model"]))
                        content = msg.get("content")
                        if isinstance(content, list):
                            for blk in content:
                                if isinstance(blk, dict) and blk.get("type") == "tool_use":
                                    tool_calls += 1

            elif agent == "codex":
                t = obj.get("type")
                payload = obj.get("payload") if isinstance(obj.get("payload"), dict) else {}
                ts = obj.get("timestamp") or payload.get("timestamp")
                if ts:
                    if not first_ts:
                        first_ts = ts
                    last_ts = ts
                if t == "session_meta" and payload.get("cli_version"):
                    agent_version = str(payload["cli_version"])
                if payload.get("model"):
                    models.add(str(payload["model"]))
                if t == "response_item":
                    pt = payload.get("type")
                    if pt in ("function_call", "custom_tool_call"):
                        tool_calls += 1
                    elif pt == "message" and payload.get("role") == "user":
                        turns += 1
                        if not first_prompt:
                            for blk in payload.get("content") or []:
                                if isinstance(blk, dict) and blk.get("text"):
                                    cand = str(blk["text"]).strip()
                                    if cand and not cand.startswith("# AGENTS.md") and not cand.startswith("<environment_context>"):
                                        first_prompt = cand
                                        break
                elif t == "event_msg" and payload.get("type") == "user_message":
                    msg_txt = str(payload.get("message") or "").strip()
                    if msg_txt and not first_prompt:
                        first_prompt = msg_txt
                    if any(msg_txt.startswith(p) for p in NOISE_PREFIXES):
                        return None

            elif agent == "antigravity":
                t = obj.get("type")
                ts = obj.get("created_at")
                if ts:
                    if not first_ts:
                        first_ts = ts
                    last_ts = ts
                if obj.get("model"):
                    models.add(str(obj["model"]))
                if t == "USER_INPUT":
                    turns += 1
                    c = str(obj.get("content") or "").strip()
                    if c and not first_prompt:
                        first_prompt = c
                elif t == "SYSTEM_MESSAGE" and obj.get("source") == "SYSTEM" and not first_prompt:
                    c = str(obj.get("content") or "").strip()
                    if c and "<openviking-context" not in c:
                        first_prompt = c
                elif t == "PLANNER_RESPONSE":
                    tcs = obj.get("tool_calls")
                    if isinstance(tcs, list):
                        tool_calls += len(tcs)

            elif agent == "pi":
                t = obj.get("type")
                ts = obj.get("timestamp")
                if ts:
                    if not first_ts:
                        first_ts = ts
                    last_ts = ts
                if t == "model_change" and obj.get("modelId"):
                    models.add(str(obj["modelId"]))
                if t == "message":
                    msg = obj.get("message") or {}
                    if isinstance(msg, dict):
                        role = msg.get("role")
                        if role == "user":
                            turns += 1
                            if not first_prompt:
                                c = msg.get("content")
                                if isinstance(c, str):
                                    first_prompt = c.strip()
                                elif isinstance(c, list):
                                    for blk in c:
                                        if isinstance(blk, dict) and blk.get("text"):
                                            first_prompt = str(blk["text"]).strip()
                                            break
                        elif role == "assistant":
                            c = msg.get("content")
                            if isinstance(c, list):
                                for blk in c:
                                    if isinstance(blk, dict) and blk.get("type") in ("toolCall", "tool_use"):
                                        tool_calls += 1

            elif agent == "cursor":
                role_c = obj.get("role")
                ts = obj.get("timestamp")
                if ts:
                    if not first_ts:
                        first_ts = ts
                    last_ts = ts
                msg = obj.get("message") if isinstance(obj.get("message"), dict) else {}
                if msg.get("model"):
                    models.add(str(msg["model"]))
                c = msg.get("content")
                if role_c == "user":
                    turns += 1
                    if not first_prompt:
                        if isinstance(c, str):
                            first_prompt = c.strip()
                        elif isinstance(c, list):
                            for blk in c:
                                if isinstance(blk, dict) and blk.get("text"):
                                    cand = str(blk["text"]).strip()
                                    if cand:
                                        first_prompt = cand
                                        break
                elif role_c == "assistant" and isinstance(c, list):
                    for blk in c:
                        if isinstance(blk, dict) and blk.get("type") in ("tool_use", "toolCall", "tool-call"):
                            tool_calls += 1

            redacted_obj = redactor.redact_obj(obj)
            out_lines.append(json.dumps(redacted_obj, ensure_ascii=False, separators=(",", ":")))

    if agent == "claude-code" and not first_prompt:
        return None
    if not out_lines:
        return None

    redacted_prompt = redactor.redact_text(first_prompt) if first_prompt else ""
    return {
        "lines": out_lines,
        "models": sorted(models),
        "agent_version": agent_version,
        "first_ts": first_ts,
        "last_ts": last_ts,
        "turns": turns,
        "tool_calls": tool_calls,
        "first_prompt": redacted_prompt,
    }


def rebuild_index(repo_root):
    transcripts_root = repo_root / "transcripts"
    rows = []
    if transcripts_root.exists():
        for meta_path in transcripts_root.rglob("meta.json"):
            meta = json.loads(meta_path.read_text(encoding="utf-8"))
            rel_dir = meta_path.parent.relative_to(repo_root).as_posix()
            rows.append({
                "id": meta["id"],
                "path": rel_dir,
                "files": meta["files"],
                "agent": meta["agent"],
                "models": meta.get("models", []),
                "started_at": meta["started_at"],
                "ended_at": meta.get("ended_at"),
                "phase": meta.get("phase"),
                "role": meta.get("role"),
                "title": meta["title"],
                "tags": meta.get("tags", []),
                "stats": meta["stats"],
                "subagent_count": len(meta.get("subagents") or []),
            })
    rows.sort(key=lambda r: (r["started_at"], r["id"]))
    idx_path = repo_root / "index.jsonl"
    with idx_path.open("w", encoding="utf-8", newline="\n") as fh:
        for r in rows:
            fh.write(json.dumps(r, ensure_ascii=False, separators=(",", ":")) + "\n")
    return len(rows)


def source_fingerprint(item):
    mf = item["main_file"]
    st = mf.stat()
    sub_fp = [[sf.name, sf.stat().st_size, int(sf.stat().st_mtime)] for sf in item["sub_files"]]
    return {"size": st.st_size, "mtime": int(st.st_mtime), "subs": sub_fp}


_WORKER_REDACTOR = None


def _init_worker(cfg):
    global _WORKER_REDACTOR
    _WORKER_REDACTOR = Redactor(cfg, PlaceholderMap())


def _worker_process_item(item):
    redactor = _WORKER_REDACTOR
    redactor.reset_counts()
    main_path = pathlib.Path(item["main_file"])
    res = process_jsonl_file(main_path, item["agent"], redactor)
    if res is None:
        return {"item": item, "noise": True}

    sub_specs = item.get("sub_specs") or [{"path": sf, "id": pathlib.Path(sf).stem, "role": None} for sf in item["sub_files"]]
    subs_out = []
    for spec in sub_specs:
        sf = pathlib.Path(spec["path"])
        sub_res = process_jsonl_file(sf, item["agent"], redactor)
        if sub_res is None:
            continue
        subs_out.append({
            "id": spec["id"],
            "role": spec.get("role"),
            "lines": sub_res["lines"],
            "models": sub_res["models"],
        })

    return {
        "item": item,
        "noise": False,
        "main_mtime": main_path.stat().st_mtime,
        "res": res,
        "subs": subs_out,
        "redacted_hint": redactor.redact_text(item["dir_hint"]),
        "preset_title": redactor.redact_text(item.get("preset_title") or ""),
        "counts": dict(redactor.counts),
    }


def main():
    parser = argparse.ArgumentParser(description="Ingest and redact kander agent transcripts.")
    parser.add_argument("--config", default="redaction.local.json")
    parser.add_argument("--source-root", default="")
    parser.add_argument("--agent", default="all", choices=["all", "claude-code", "codex", "antigravity", "pi", "cursor"])
    parser.add_argument("--limit", type=int, default=0)
    parser.add_argument("--since", default="")
    parser.add_argument("--workers", type=int, default=min(16, os.cpu_count() or 4))
    parser.add_argument("--force", action="store_true")
    parser.add_argument("--dry-run", action="store_true")
    parser.add_argument("--rebuild-index-only", action="store_true")
    args = parser.parse_args()

    repo_root = pathlib.Path(__file__).resolve().parent.parent
    if args.rebuild_index_only:
        n = rebuild_index(repo_root)
        print(f"Rebuilt index.jsonl with {n} sessions.")
        return

    cfg_path = pathlib.Path(args.config)
    if not cfg_path.is_absolute():
        cfg_path = repo_root / cfg_path
    if not cfg_path.is_file():
        print(f"ERROR: config file not found: {cfg_path}", file=sys.stderr)
        sys.exit(1)

    cfg = json.loads(cfg_path.read_text(encoding="utf-8"))
    map_path = pathlib.Path(cfg.get("map_file", "redaction-map.local.json"))
    if not map_path.is_absolute():
        map_path = repo_root / map_path
    state_path = pathlib.Path(cfg.get("state_file", "ingest-state.local.json"))
    if not state_path.is_absolute():
        state_path = repo_root / state_path
    max_part_bytes = int(cfg.get("max_part_bytes", 45 * 1024 * 1024))

    rmap = RedactionMap(map_path)
    state = {}
    if state_path.is_file():
        state = json.loads(state_path.read_text(encoding="utf-8"))

    source_root = pathlib.Path(args.source_root).expanduser().resolve() if args.source_root else pathlib.Path.home()

    discovered = []
    agents = ["claude-code", "codex", "antigravity", "pi", "cursor"] if args.agent == "all" else [args.agent]
    for ag in agents:
        if ag == "claude-code":
            discovered.extend(discover_claude_code(cfg, source_root))
        elif ag == "codex":
            discovered.extend(discover_codex(cfg, source_root))
        elif ag == "antigravity":
            discovered.extend(discover_antigravity(cfg, source_root))
        elif ag == "pi":
            discovered.extend(discover_pi(cfg, source_root))
        elif ag == "cursor":
            discovered.extend(discover_cursor(cfg, source_root))

    print(f"Discovered {len(discovered)} candidate sessions across {agents}.")
    if args.dry_run:
        by_ag = {}
        for it in discovered:
            by_ag[it["agent"]] = by_ag.get(it["agent"], 0) + 1
        print("Breakdown:", by_ag)
        return

    todo = []
    skipped_unchanged = 0
    skipped_noise = 0
    for item in discovered:
        state_key = f"{item['agent']}:{item['source_id']}"
        fp = source_fingerprint(item)
        prev = state.get(state_key)
        if not args.force and prev and prev.get("fp") == fp:
            if prev.get("noise"):
                skipped_noise += 1
                continue
            dest_check = repo_root / prev.get("rel_dir", "") / "meta.json"
            if dest_check.is_file():
                skipped_unchanged += 1
                continue
        work_item = dict(item)
        work_item["main_file"] = str(item["main_file"])
        work_item["sub_files"] = [str(p) for p in item["sub_files"]]
        if item.get("sub_specs"):
            work_item["sub_specs"] = [{**s, "path": str(s["path"])} for s in item["sub_specs"]]
        work_item["_fp"] = fp
        work_item["_state_key"] = state_key
        todo.append(work_item)

    processed = 0
    total_written_bytes = 0
    now_iso = datetime.now(tz=TZ_SHANGHAI).isoformat(timespec="seconds")
    workers = max(1, min(args.workers, len(todo) or 1))

    def handle_result(out):
        nonlocal processed, skipped_noise, total_written_bytes
        item = out["item"]
        state_key = item["_state_key"]
        fp = item["_fp"]
        if out["noise"]:
            skipped_noise += 1
            state[state_key] = {"fp": fp, "noise": True}
            return

        res = out["res"]
        started_at = to_shanghai_iso(res["first_ts"], out["main_mtime"])
        ended_at = to_shanghai_iso(res["last_ts"], out["main_mtime"]) if res["last_ts"] else None
        date_str = started_at[:10]
        if args.since and date_str < args.since:
            return

        yyyy, mm, dd = date_str.split("-")
        short_id = rmap.get_short_id(item["agent"], item["source_id"])
        session_id = f"{yyyy}{mm}{dd}-{item['agent']}-{short_id}"
        rel_dir = pathlib.Path("transcripts") / yyyy / mm / session_id
        dest_dir = repo_root / rel_dir
        dest_dir.mkdir(parents=True, exist_ok=True)

        resolved_lines = [resolve_placeholders(ln, rmap) for ln in res["lines"]]
        files, main_bytes = write_jsonl_parts(dest_dir, "transcript", resolved_lines, max_part_bytes)
        total_written_bytes += main_bytes

        subagents_meta = []
        if out["subs"]:
            sub_out_dir = dest_dir / "subagents"
            if sub_out_dir.exists():
                shutil.rmtree(sub_out_dir)
            sub_out_dir.mkdir(parents=True, exist_ok=True)
            for sub in out["subs"]:
                sub_short = "sub-" + rmap.get_short_id(item["agent"] + ":sub", f"{item['source_id']}:{sub['id']}")
                sub_lines = [resolve_placeholders(ln, rmap) for ln in sub["lines"]]
                sub_parts, sub_bytes = write_jsonl_parts(sub_out_dir, sub_short, sub_lines, max_part_bytes)
                total_written_bytes += sub_bytes
                for sp in sub_parts:
                    subagents_meta.append({
                        "id": sub_short,
                        "file": f"subagents/{sp}",
                        "role": sub.get("role"),
                        "models": sub["models"],
                    })

        redacted_hint = resolve_placeholders(out["redacted_hint"], rmap)
        preset_title = resolve_placeholders(out["preset_title"], rmap)
        first_prompt = resolve_placeholders(res["first_prompt"], rmap)
        tags, phase, role = infer_tags_and_phase(redacted_hint + " " + preset_title + " " + first_prompt[:200], item["agent"])
        title, summary = make_title_and_summary(item["agent"], preset_title or first_prompt, role, phase)

        meta = {
            "schema_version": 1,
            "id": session_id,
            "agent": item["agent"],
            "agent_version": res["agent_version"],
            "models": res["models"],
            "started_at": started_at,
            "ended_at": ended_at,
            "source_format": item["source_format"],
            "files": files,
            "subagents": subagents_meta,
            "project_scope": "kander",
            "phase": phase,
            "role": role,
            "title": title,
            "summary": summary,
            "tags": tags,
            "stats": {
                "turns": res["turns"],
                "tool_calls": res["tool_calls"],
                "bytes": main_bytes,
            },
            "redaction": {
                "policy_version": 1,
                "redacted_at": now_iso,
                "counts": out["counts"],
            },
        }
        (dest_dir / "meta.json").write_text(
            json.dumps(meta, ensure_ascii=False, indent=2) + "\n",
            encoding="utf-8",
        )
        state[state_key] = {"fp": fp, "noise": False, "rel_dir": rel_dir.as_posix()}
        processed += 1
        if processed % 25 == 0:
            print(f"  progress: processed={processed} skipped_unchanged={skipped_unchanged} skipped_noise={skipped_noise}", flush=True)

    if workers == 1 or args.limit:
        _init_worker(cfg)
        for wi in todo:
            if args.limit and processed >= args.limit:
                break
            handle_result(_worker_process_item(wi))
    else:
        with ProcessPoolExecutor(max_workers=workers, initializer=_init_worker, initargs=(cfg,)) as ex:
            for out in ex.map(_worker_process_item, todo, chunksize=4):
                handle_result(out)

    rmap.save()
    state_path.write_text(json.dumps(state, ensure_ascii=False, indent=2, sort_keys=True) + "\n", encoding="utf-8")
    idx_cnt = rebuild_index(repo_root)
    print(
        f"Done: processed={processed}, skipped_unchanged={skipped_unchanged}, "
        f"skipped_noise={skipped_noise}, written={total_written_bytes / (1024 * 1024):.1f} MiB, "
        f"index_total={idx_cnt}"
    )


if __name__ == "__main__":
    main()
