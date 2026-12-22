# AGENTS.md

本仓库用于归档脱敏后的 Kander 开发相关 Agent Transcript。所有参与采集、脱敏、校验或文档维护的 Agent 必须遵守以下硬约束。

## 硬约束

1. **禁止提交未脱敏内容**：严禁将原始 transcript、本地映射表（如 `redaction-map.local.json`）、私密黑名单文件或 `.env` 纳入 Git 追踪或写入任何文档示例。
2. **文档示例禁止使用真实隐私**：在 README、规范文档、测试样例和提交信息中，示例用户名、主机名、路径与私有项目名一律使用虚构占位（如 `alice`、`dev-box-01`、`acme-internal`）。
3. **单一数据源**：`index.jsonl` 必须由各会话目录下的 `meta.json` 确定性生成，不得手工单独修改 `index.jsonl` 导致与 `meta.json` 漂移。
4. **先过门禁再提交**：任何新增或更新的 transcript 在提交前必须通过 [docs/redaction.md](docs/redaction.md) 中的全部校验项（格式合法、高熵与正则扫描、敏感词零命中、高风险段人工复核）。
5. **保持结构完整**：脱敏替换必须保持原始 JSON / JSONL 的语法与转义合法，禁止破坏换行结构或截断 JSON 记录。

## 按需阅读

- 设计或校验目录命名、`meta.json` 与 `index.jsonl` 字段时，阅读 [docs/schema.md](docs/schema.md)。
- 编写脱敏脚本、处理高风险上下文或执行入库前防泄漏检查时，阅读 [docs/redaction.md](docs/redaction.md)。
