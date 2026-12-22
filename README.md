# kander-transcripts

本仓库归档参与 **Kander** 设计与开发过程的脱敏 Agent Transcript，供开发者和研究者分析多 Agent 协作、长程任务编排、工具调用模式、调试与重构演进以及人机交互实践。

## 设计原则

- **收录范围**：仅收录开源 **Kander** 仓库及其外部工作树产生的有效开发会话，排除商业版及其他非开源项目，并过滤自动记忆压缩等机械后台单轮调用。
- **保留原貌**：以纯文本 `.jsonl` 保留脱敏后的各 Agent 原始结构化日志（Antigravity 使用完整版 `transcript_full.jsonl`；Claude Code 剔除仅用于传输调试与账号绑定的内部冗余行），便于随时追加、增量 diff 与 `rg`/`jq` 直接分析。
- **统一检索**：每个会话附带轻量 `meta.json`，根目录通过 `index.jsonl` 提供跨工具、跨阶段的统一索引。
- **安全且可研究**：凭据与个人隐私彻底不可逆脱敏；本地路径、主机拓扑与非公开项目名采用确定性假名映射，在守住隐私边界的同时保留跨会话的协作关联。

## 数据集统计

当前共收录 **820 个主会话**与 **803 个子代理会话**（合计 **1,623 条记录**），时间跨度 `2026-09-04` 至 `2026-12-22`。

> 统计口径：从各会话脱敏日志中提取模型与推理等级（Claude Code 取 `assistant.effort`、Codex 取 `turn_context.effort`、Antigravity 取模型后缀、pi 取 `thinking_level_change.thinkingLevel`）；少数中途切换过模型或推理等级的会话（28 个主会话）按该会话中调用频次最高的主配置归类；Cursor 原始日志未记录模型与推理等级，部分仅含初始化元数据的空会话记为 `未记录`。

| Agent | 模型 | 推理等级 | 主会话 | 子代理 | 合计 |
| --- | --- | --- | ---: | ---: | ---: |
| `antigravity` | `gemini-4-hydrogen-tiered` | `high` | 0 | 146 | 146 |
| `antigravity` | `gemini-4-neon` | `xhigh` | 45 | 62 | 107 |
| `antigravity` | `gemini-4-neon` | `high` | 63 | 6 | 69 |
| `antigravity` | `gemini-4-neon` | `medium` | 43 | 9 | 52 |
| `antigravity` | `claude-sonnet-5-5` | `high` | 2 | 5 | 7 |
| `antigravity` | 未记录 | 未记录 | 1 | 1 | 2 |
| `claude-code` | `claude-haiku-5-5` | `medium` | 1 | 224 | 225 |
| `claude-code` | `claude-opus-5-5` | `high` | 87 | 121 | 208 |
| `claude-code` | `claude-opus-5-5` | `xhigh` | 13 | 162 | 175 |
| `claude-code` | `claude-opus-5-5` | `medium` | 87 | 6 | 93 |
| `claude-code` | `claude-sonnet-5-5` | `high` | 29 | 1 | 30 |
| `claude-code` | `claude-sonnet-5-5` | `medium` | 0 | 28 | 28 |
| `claude-code` | `claude-haiku-5-5` | `low` | 0 | 18 | 18 |
| `claude-code` | `claude-fable-5-2` | `medium` | 0 | 9 | 9 |
| `claude-code` | `claude-opus-5-6` | `high` | 7 | 1 | 8 |
| `claude-code` | `claude-opus-5-6` | `xhigh` | 5 | 0 | 5 |
| `claude-code` | `claude-fable-5-2` | `xhigh` | 1 | 4 | 5 |
| `claude-code` | 未记录 | 未记录 | 4 | 0 | 4 |
| `claude-code` | `claude-opus-5-6` | `medium` | 2 | 0 | 2 |
| `codex` | `gpt-6.2-astra` | `high` | 90 | 0 | 90 |
| `codex` | `gpt-6.2-sol` | `high` | 76 | 0 | 76 |
| `codex` | `gpt-6.2-astra` | `xhigh` | 33 | 0 | 33 |
| `codex` | `gpt-6.1-sol` | `high` | 29 | 0 | 29 |
| `codex` | `gpt-6.3-astra` | `high` | 15 | 0 | 15 |
| `codex` | 未记录 | 未记录 | 14 | 0 | 14 |
| `codex` | `gpt-6.3-astra` | `medium` | 13 | 0 | 13 |
| `codex` | `gpt-6.3-astra` | `xhigh` | 10 | 0 | 10 |
| `codex` | `gpt-6-astra` | `xhigh` | 7 | 0 | 7 |
| `codex` | `gpt-6.2-sol` | `medium` | 2 | 0 | 2 |
| `codex` | `gpt-6.2-sol` | `xhigh` | 2 | 0 | 2 |
| `cursor` | 未记录 | 未记录 | 83 | 0 | 83 |
| `pi` | `swe-2` | `max` | 29 | 0 | 29 |
| `pi` | `deepseek-v4-flash` | `max` | 12 | 0 | 12 |
| `pi` | `deepseek-v4.1-flash` | `max` | 6 | 0 | 6 |
| `pi` | `gemini-3.8-flash` | `high` | 2 | 0 | 2 |
| `pi` | `gemini-4-neon` | `high` | 2 | 0 | 2 |
| `pi` | `claude-sonnet-5-5` | `high` | 1 | 0 | 1 |
| `pi` | `deepseek-v4.1-flash` | `high` | 1 | 0 | 1 |
| `pi` | `gemini-4-neon` | `xhigh` | 1 | 0 | 1 |
| `pi` | `gpt-5.6-sol` | `medium` | 1 | 0 | 1 |
| `pi` | `grok-4.6` | `xhigh` | 1 | 0 | 1 |
| **合计** | — | — | **820** | **803** | **1,623** |

## 目录结构

```text
kander-transcripts/
├── README.md                  # 仓库说明与快速上手
├── AGENTS.md                  # 面向整理与脱敏 Agent 的操作规范入口
├── index.jsonl                # 全仓库会话总索引（每行一条 JSON，由 meta.json 生成）
├── docs/
│   ├── schema.md              # 目录命名、meta.json 与 index.jsonl 字段规范
│   └── redaction.md           # 三级脱敏规范、占位符约定与入库门禁清单
├── scripts/                   # 脱敏采集、索引生成与防泄漏校验脚本
└── transcripts/
    └── <YYYY>/
        └── <MM>/
            └── <YYYYMMDD>-<agent>-<short-id>/
                ├── meta.json          # 会话元数据与脱敏统计
                ├── transcript.jsonl   # 脱敏后的纯文本结构化日志（超 45 MiB 按行分片为 transcript.part001.jsonl 等）
                └── subagents/         # 可选：主会话派生的子代理脱敏日志
```

## 快速检索

所有已入库会话均汇总在根目录 `index.jsonl`（按 `started_at` 与 `id` 升序排列），可直接使用 `jq`、Python 或 DuckDB 检索。

```bash
# 查看按 agent 分布的会话数量
jq -s 'group_by(.agent) | map({agent: .[0].agent, count: length})' index.jsonl

# 筛选指定阶段与标签的会话
jq -r 'select(.phase == "v2" and (.tags | index("orchestration"))) | "\(.started_at)  \(.path)  \(.title)"' index.jsonl

# 按工具调用次数降序查看前 10 个长会话
jq -s 'sort_by(-(.stats.tool_calls // 0)) | .[:10][] | "\(.stats.tool_calls)\t\(.id)\t\(.title)"' index.jsonl
```

## 文档索引

- [docs/schema.md](docs/schema.md)：目录命名规则、`meta.json` 字段定义、`index.jsonl` 格式、大文件与子代理归档约定。
- [docs/redaction.md](docs/redaction.md)：脱敏分级策略、不可逆占位符与确定性假名约定、Transcript 高风险泄漏点与入库前强制校验清单。

## 脱敏与隐私声明

本仓库中的 transcript 在入库前均经过自动化脱敏、黑名单扫描与抽检：

- 所有密钥、Token、私钥、Cookie、邮箱、手机号、公网 IP 等均被不可逆替换为 `[REDACTED:<TYPE>]`。
- 本机路径、主机节点与非公开项目名使用确定性假名（如 `<HOME>`、`HOST_A`、`PRIVATE_PROJECT_1`），映射表仅保存在本地且永不入库。
- 内嵌的二进制截图默认剥离为占位标记；与 Kander 开发无关的私有上下文按段裁剪为 `[OMITTED:OFF_TOPIC_PRIVATE]`。

如果你在任何已公开文件中发现疑似遗漏的敏感信息，请勿公开转发细节，请直接通过仓库安全渠道或联系维护者及时清理并重写历史。

## 许可协议

本仓库基于 [MIT License](LICENSE) 开源。

