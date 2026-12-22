#!/usr/bin/env python3
import argparse
from concurrent.futures import ProcessPoolExecutor
import json
import os
import pathlib
import re
import sys

SOFT_FILE_LIMIT = 50 * 1024 * 1024
HARD_FILE_LIMIT = 95 * 1024 * 1024

REQUIRED_META_KEYS = {
    "schema_version", "id", "agent", "models", "started_at",
    "source_format", "files", "project_scope", "title", "summary",
    "tags", "stats", "redaction",
}

SECRET_PATTERNS = [
    ("PEM_PRIVATE_KEY", re.compile(r"-----BEGIN [A-Z0-9 ]*PRIVATE KEY-----")),
    ("API_KEY_PREFIX", re.compile(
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
    )),
    ("JWT", re.compile(r"\beyJ[A-Za-z0-9_-]{10,}\.eyJ[A-Za-z0-9_-]{10,}\.[A-Za-z0-9_-]{10,}\b")),
    ("BEARER_TOKEN", re.compile(r"(?i)\bBearer\s+(?!\[REDACTED)[A-Za-z0-9._~+/=-]{20,}")),
    ("URL_CREDS", re.compile(r"\b(?:https?|ssh|postgres(?:ql)?|mysql|redis|mongodb(?:\+srv)?|amqp)://(?!\[REDACTED)[^:/\s@\"'`]+:(?!\[REDACTED)[^@\s\"'`]+@")),
    ("ACCOUNT_UUID_FIELD", re.compile(r"\"(?:accountUuid|organizationUuid|creator_account_id|creator_user_id)\"\s*:\s*\"(?!\[REDACTED:ACCOUNT_ID\])[^\"]+\"")),
    ("RAW_BASE64_MEDIA", re.compile(r"data:(?:image|audio|video)/[a-zA-Z0-9.+-]+;base64,[A-Za-z0-9+/=]{200,}")),
    ("OV_PRIVATE_INJECTION", re.compile(r"<(?:user-profile|available-memories)\b", re.IGNORECASE)),
    ("UNRESOLVED_MAP_TOKEN", re.compile(r"__OVMAP_(?:HOST|PP|LAN|OH):")),
]


def load_blacklist(cfg_path):
    if not cfg_path or not cfg_path.is_file():
        return []
    cfg = json.loads(cfg_path.read_text(encoding="utf-8"))
    rules = []

    def add_group(kind, items, boundary=None, flags=re.IGNORECASE):
        vals = sorted([x for x in items if x], key=len, reverse=True)
        if not vals:
            return
        body = "|".join(re.escape(x) for x in vals)
        if boundary == "alnum_us":
            pat = r"(?<![A-Za-z0-9_])(?:" + body + r")(?![A-Za-z0-9_])"
        elif boundary == "alnum":
            pat = r"(?<![A-Za-z0-9])(?:" + body + r")(?![A-Za-z0-9])"
        else:
            pat = "(?:" + body + ")"
        rules.append((kind, re.compile(pat, flags)))

    add_group("USERNAME", cfg.get("usernames", []), boundary="alnum_us")
    hds = [x for x in cfg.get("home_dirs", []) if x]
    cc_hds = [x.replace("/", "-") + "-" for x in hds if x.startswith("/")]
    add_group("HOME_DIR", hds + cc_hds)
    add_group("HOST", cfg.get("hosts", []), boundary="alnum_us")
    add_group("PRIVATE_PROJECT", cfg.get("private_projects", []), boundary="alnum")
    add_group("PRIVATE_DOMAIN", cfg.get("private_domains", []))
    add_group("KANDER_HASH", cfg.get("kander_worktree_hashes", []))
    add_group("OTHER_HASH", cfg.get("other_worktree_hashes", []))
    add_group("EXTRA_SECRET", cfg.get("extra_secret_literals", []), flags=0)
    return rules


def scan_text_file(path, rel, blacklist_rules, errors, max_hits_per_file=5):
    hits = 0
    with path.open("r", encoding="utf-8", errors="strict") as fh:
        for lineno, line in enumerate(fh, 1):
            for kind, rx in SECRET_PATTERNS:
                if rx.search(line):
                    errors.append(f"[SECRET:{kind}] {rel}:{lineno}")
                    hits += 1
                    if hits >= max_hits_per_file:
                        return
            for kind, rx in blacklist_rules:
                if rx.search(line):
                    errors.append(f"[BLACKLIST:{kind}] {rel}:{lineno}")
                    hits += 1
                    if hits >= max_hits_per_file:
                        return


_V_BLACKLIST = None
_V_REPO_ROOT = None


def _init_verify_worker(cfg_path_str, repo_root_str):
    global _V_BLACKLIST, _V_REPO_ROOT
    _V_REPO_ROOT = pathlib.Path(repo_root_str)
    _V_BLACKLIST = load_blacklist(pathlib.Path(cfg_path_str)) if cfg_path_str else []


def _verify_session(meta_path_str):
    meta_path = pathlib.Path(meta_path_str)
    rel_meta = meta_path.relative_to(_V_REPO_ROOT).as_posix()
    errors = []
    warnings = []
    files_cnt = 0
    meta_entry = None
    try:
        meta = json.loads(meta_path.read_text(encoding="utf-8"))
    except Exception as e:
        return (None, 0, [f"[JSON_INVALID] {rel_meta}: {e}"], [])

    missing = REQUIRED_META_KEYS - set(meta.keys())
    if missing:
        return (None, 0, [f"[META_MISSING_KEYS] {rel_meta}: {sorted(missing)}"], [])
    if meta["id"] != meta_path.parent.name:
        return (None, 0, [f"[META_ID_MISMATCH] {rel_meta}: id={meta['id']} dir={meta_path.parent.name}"], [])
    if not isinstance(meta["files"], list) or not meta["files"]:
        return (None, 0, [f"[META_FILES_EMPTY] {rel_meta}"], [])

    meta_entry = (meta["id"], meta_path.parent.relative_to(_V_REPO_ROOT).as_posix())
    scan_text_file(meta_path, rel_meta, _V_BLACKLIST, errors)
    files_cnt += 1

    expected_files = list(meta["files"]) + [s["file"] for s in (meta.get("subagents") or [])]
    for frel in expected_files:
        fpath = meta_path.parent / frel
        rel_f = fpath.relative_to(_V_REPO_ROOT).as_posix()
        if not fpath.is_file():
            errors.append(f"[MISSING_FILE] {rel_f}")
            continue
        sz = fpath.stat().st_size
        if sz > HARD_FILE_LIMIT:
            errors.append(f"[FILE_TOO_LARGE] {rel_f}: {sz / (1024 * 1024):.1f} MiB > 95 MiB")
        elif sz > SOFT_FILE_LIMIT:
            warnings.append(f"[FILE_WARN_SIZE] {rel_f}: {sz / (1024 * 1024):.1f} MiB > 50 MiB")

        with fpath.open("r", encoding="utf-8", errors="strict") as fh:
            for lineno, line in enumerate(fh, 1):
                s = line.strip()
                if not s:
                    continue
                try:
                    json.loads(s)
                except json.JSONDecodeError as e:
                    errors.append(f"[JSONL_INVALID] {rel_f}:{lineno}: {e}")
                    break
        scan_text_file(fpath, rel_f, _V_BLACKLIST, errors)
        files_cnt += 1

    return (meta_entry, files_cnt, errors, warnings)


def main():
    parser = argparse.ArgumentParser(description="Verify kander-transcripts schema, JSONL validity, and redaction gates.")
    parser.add_argument("--config", default="redaction.local.json")
    parser.add_argument("--require-config", action="store_true")
    parser.add_argument("--workers", type=int, default=min(16, os.cpu_count() or 4))
    args = parser.parse_args()

    repo_root = pathlib.Path(__file__).resolve().parent.parent
    cfg_path = pathlib.Path(args.config)
    if not cfg_path.is_absolute():
        cfg_path = repo_root / cfg_path

    if args.require_config and not cfg_path.is_file():
        print(f"ERROR: required local blacklist config not found: {cfg_path}", file=sys.stderr)
        sys.exit(1)

    blacklist_rules = load_blacklist(cfg_path)
    errors = []
    warnings = []
    checked_sessions = 0
    checked_files = 0

    transcripts_root = repo_root / "transcripts"
    meta_paths = [str(p) for p in sorted(transcripts_root.rglob("meta.json"))] if transcripts_root.exists() else []
    meta_ids = {}
    if meta_paths:
        cfg_arg = str(cfg_path) if cfg_path.is_file() else ""
        workers = max(1, min(args.workers, len(meta_paths)))
        with ProcessPoolExecutor(max_workers=workers, initializer=_init_verify_worker, initargs=(cfg_arg, str(repo_root))) as ex:
            for meta_entry, fcnt, errs, warns in ex.map(_verify_session, meta_paths, chunksize=4):
                checked_sessions += 1
                checked_files += fcnt
                errors.extend(errs)
                warnings.extend(warns)
                if meta_entry:
                    meta_ids[meta_entry[0]] = meta_entry[1]

    idx_path = repo_root / "index.jsonl"
    if idx_path.is_file():
        idx_ids = {}
        with idx_path.open("r", encoding="utf-8") as fh:
            for lineno, line in enumerate(fh, 1):
                s = line.strip()
                if not s:
                    continue
                try:
                    row = json.loads(s)
                    idx_ids[row["id"]] = row["path"]
                except Exception as e:
                    errors.append(f"[INDEX_INVALID] index.jsonl:{lineno}: {e}")
        if idx_ids != meta_ids:
            only_meta = set(meta_ids) - set(idx_ids)
            only_idx = set(idx_ids) - set(meta_ids)
            errors.append(f"[INDEX_DRIFT] only_in_meta={len(only_meta)} only_in_index={len(only_idx)}")
        scan_text_file(idx_path, "index.jsonl", blacklist_rules, errors)
        checked_files += 1
    elif checked_sessions > 0:
        errors.append("[INDEX_MISSING] index.jsonl not found while transcripts exist")

    for doc_file in [repo_root / "README.md", repo_root / "AGENTS.md"] + list((repo_root / "docs").glob("*.md")):
        if doc_file.is_file():
            scan_text_file(doc_file, doc_file.relative_to(repo_root).as_posix(), blacklist_rules, errors)
            checked_files += 1

    print(
        f"Verified sessions={checked_sessions}, files={checked_files}, "
        f"blacklist_rules={len(blacklist_rules)}, warnings={len(warnings)}, errors={len(errors)}"
    )
    for w in warnings[:20]:
        print("WARN:", w)
    for e in errors[:50]:
        print("ERR:", e)
    if len(errors) > 50:
        print(f"... and {len(errors) - 50} more errors")
    sys.exit(1 if errors else 0)


if __name__ == "__main__":
    main()
