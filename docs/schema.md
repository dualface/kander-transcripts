# 目录结构、元数据与索引规范

本文定义 `kander-transcripts` 的目录命名、`meta.json` 元数据格式、`index.jsonl` 索引格式以及大文件与子代理归档约定。

## 1. 会话目录命名

所有脱敏会话统一存放在 `transcripts/` 下，按会话开始时间的年月分层：

```text
transcripts/<YYYY>/<MM>/<YYYYMMDD>-<agent>-<short-id>/
```

各组成部分约定：

- `<YYYY>/<MM>`：取 `meta.json` 中 `started_at` 对应的年份与两位月份（统一使用 `+08:00` 或原会话时区，且目录日期必须与 `started_at` 的日期部分一致）。
- `<YYYYMMDD>`：与 `started_at` 一致的 8 位日期。
- `<agent>`：小写连字符格式的工具标识，推荐取值：
  - `claude-code`
  - `codex`
  - `antigravity`
  - `cursor`
  - `kander-worker`
  - 其他工具按小写字母与连字符扩展（例如 `opencode`、`aider`）。
- `<short-id>`：6~12 位小写字母与数字组成的唯一短标识（如会话 ID 前 8 位或脱敏确定性哈希前 8 位）。目录名不编码主题词，避免分类调整导致路径失效；同一天同工具发生冲突时延长哈希位数。

目录内文件约定：

```text
<YYYYMMDD>-<agent>-<short-id>/
├── meta.json               # 必填：轻量元数据
├── transcript.jsonl        # 必填：主会话脱敏纯文本日志（单文件 <= 45 MiB）
│                           # 若超过 45 MiB，按行切分为 transcript.part001.jsonl, transcript.part002.jsonl, ...
└── subagents/              # 可选：独立的子代理脱敏日志文件
    └── <sub-id>.jsonl
```

### 大文件纯文本分片（不压缩）

- 全部日志均以**未压缩纯文本 `.jsonl`** 存储，便于持续向末尾追加记录、`rg`/`jq` 直接检索以及 Git 增量 delta 压缩。
- 当单个脱敏后的日志超过 **45 MiB**（低于 GitHub 50 MiB 警告线）时，按完整 JSONL 行边界切分为 `transcript.part001.jsonl`、`transcript.part002.jsonl`、...（每片不超过 45 MiB）；追加新记录时只需向最后一个分片末尾写入，不改动历史分片。
- `meta.json` 使用 `files` 数组按顺序列出主日志分片路径（常规单文件时为 `["transcript.jsonl"]`）。

### 收录与格式细则

- **收录范围**：仅收录开源 `kander` 仓库及其关联的 Kander 客户端外部 worktree 会话，排除商业版及其他使用 Kander 编排的外部项目。
- **噪音过滤**：跳过无实际用户输入的空会话与自动化后台工具调用（如记忆压缩器单轮调用）。
- **Claude Code**：剔除内部传输/调试与账号绑定记录（`api-request-blob`、`api-request-shape`、`api-request`、`data-flow-records`、`atis-latch`、`session-owner`），完整保留对话、思考、工具调用、附件与独立子代理日志。
- **Antigravity**：优先归档未截断的 `transcript_full.jsonl`。

### 子代理日志归档

- 若原工具将子代理记录内联在主日志中，保持原样，不需要拆分。
- 若原工具将子代理记录存为独立文件，将其脱敏后放入同目录 `subagents/<sub-id>.<ext>`，并在 `meta.json` 的 `subagents` 字段登记关联关系。

## 2. `meta.json` 规范

`meta.json` 采用 UTF-8 编码、2 空格缩进的 JSON 对象。

### 字段定义

| 字段 | 类型 | 必填 | 说明 |
| --- | --- | --- | --- |
| `schema_version` | integer | 是 | 元数据规范版本，当前为 `1` |
| `id` | string | 是 | 全局唯一会话 ID，必须与目录名 `<YYYYMMDD>-<agent>-<short-id>` 一致 |
| `agent` | string | 是 | Agent 工具标识，与目录名中的 `<agent>` 一致 |
| `agent_version` | string \| null | 否 | Agent 工具版本（无法获取时为 `null`） |
| `models` | string[] | 是 | 会话中使用的模型名称列表（去重；未知时为空数组） |
| `started_at` | string | 是 | 会话开始时间，ISO-8601 带时区格式（如 `2026-12-15T10:20:00+08:00`） |
| `ended_at` | string \| null | 否 | 会话结束时间，ISO-8601 带时区格式 |
| `source_format` | string | 是 | 原始日志格式标识（如 `claude-code-jsonl`、`codex-jsonl`、`antigravity-jsonl`、`cursor-json`） |
| `files` | string[] | 是 | 主日志文件列表（相对当前会话目录，常规为 `["transcript.jsonl"]`，分片时按顺序排列） |
| `subagents` | object[] | 否 | 独立子代理文件列表；无独立文件时省略或为空数组 |
| `project_scope` | string | 是 | 所属项目范围，本仓库默认为 `"kander"` |
| `phase` | string \| null | 否 | Kander 开发阶段（如 `"v1"`、`"v2"`、`"formal"`、`"refactor"`、`"ops"`） |
| `role` | string \| null | 否 | 会话角色（如 `"architect"`、`"leader"`、`"worker"`、`"reviewer"`、`"research"`） |
| `title` | string | 是 | 简短中文标题，概括本次会话目标（不包含敏感信息） |
| `summary` | string | 是 | 1~3 句中文摘要，说明背景、关键动作与结果 |
| `tags` | string[] | 是 | 小写英文/数字/连字符标签，便于多维筛选（如 `["orchestration", "go", "bugfix"]`） |
| `stats` | object | 是 | 统计信息对象（见下表） |
| `redaction` | object | 是 | 脱敏元数据对象（见下表） |

#### `subagents[]` 元素结构

| 字段 | 类型 | 必填 | 说明 |
| --- | --- | --- | --- |
| `id` | string | 是 | 子代理脱敏短 ID |
| `file` | string | 是 | 相对当前会话目录的路径（如 `subagents/sub-a1b2c3d4.jsonl`） |
| `role` | string \| null | 否 | 子代理角色或类型（如 `research`、`reviewer`、`worker`） |
| `models` | string[] | 否 | 子代理使用的模型列表 |

#### `stats` 对象

| 字段 | 类型 | 必填 | 说明 |
| --- | --- | --- | --- |
| `turns` | integer \| null | 否 | 用户/助手交互轮数 |
| `tool_calls` | integer \| null | 否 | 工具调用总次数 |
| `bytes` | integer | 是 | 脱敏后主日志全部文件总字节数 |

#### `redaction` 对象

| 字段 | 类型 | 必填 | 说明 |
| --- | --- | --- | --- |
| `policy_version` | integer | 是 | 所依据的脱敏规范版本，当前为 `1` |
| `redacted_at` | string | 是 | 执行脱敏的 ISO-8601 时间戳 |
| `counts` | object | 是 | 各类替换计数（键至少包含 `secrets`、`pii`、`paths`、`hosts`、`private_projects`、`omitted_blocks`） |

### 示例

```json
{
  "schema_version": 1,
  "id": "20261215-codex-a1b2c3d4",
  "agent": "codex",
  "agent_version": "0.72.0",
  "models": ["gpt-5.2-codex"],
  "started_at": "2026-12-15T10:20:00+08:00",
  "ended_at": "2026-12-15T11:45:00+08:00",
  "source_format": "codex-jsonl",
  "files": ["transcript.jsonl"],
  "subagents": [
    {
      "id": "sub-9f8e7d6c",
      "file": "subagents/sub-9f8e7d6c.jsonl",
      "role": "reviewer",
      "models": ["gpt-5.2-codex"]
    }
  ],
  "project_scope": "kander",
  "phase": "v2",
  "role": "leader",
  "title": "Kander v2 派发与审核流重构",
  "summary": "排查多卡并行派发时的状态竞争问题，完成状态机收口与回归测试验证。",
  "tags": ["orchestration", "state-machine", "go"],
  "stats": {
    "turns": 38,
    "tool_calls": 112,
    "bytes": 482910
  },
  "redaction": {
    "policy_version": 1,
    "redacted_at": "2026-12-22T21:00:00+08:00",
    "counts": {
      "secrets": 2,
      "pii": 0,
      "paths": 54,
      "hosts": 8,
      "private_projects": 1,
      "omitted_blocks": 1
    }
  }
}
```

## 3. `index.jsonl` 规范

- 位置：仓库根目录 `index.jsonl`。
- 格式：JSON Lines（每行一条紧凑 JSON，UTF-8，LF 换行，文件末尾保留换行符）。
- 排序：严格按 `started_at` 升序排列；时间相同时按 `id` 字典序升序排列，保证 diff 最小化。
- 生成方式：由脚本扫描全部 `transcripts/*/*/*/meta.json` 确定性生成，不手工编辑。
- 单行包含字段：
  - `id`
  - `path`（相对仓库根目录的会话目录路径，如 `transcripts/2026/12/20261215-codex-a1b2c3d4`）
  - `files`（主日志文件列表）
  - `agent`
  - `models`
  - `started_at`
  - `ended_at`
  - `phase`
  - `role`
  - `title`
  - `tags`
  - `stats`
  - `subagent_count`（`subagents` 长度）
