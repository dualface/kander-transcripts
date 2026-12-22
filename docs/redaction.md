# Transcript 脱敏规范（Policy v1）

本规范旨在同时满足两个目标：**零敏感信息泄漏**与**最大化保留工程研究价值**。所有进入 `transcripts/` 目录的日志与元数据均须满足本规范。

## 1. 三级处理策略

### Level 1：不可逆彻底替换（凭据、密钥与个人隐私）

以下内容绝对禁止以原文、明文片段或可关联哈希形式出现，统一替换为语义化不可逆占位符：

| 类别 | 覆盖范围 | 占位符 |
| --- | --- | --- |
| 通用密钥与凭据 | API Key、Access Key、Secret Key、OAuth Secret、Webhook Secret、License Key | `[REDACTED:SECRET]` |
| 令牌与会话凭据 | Bearer Token、JWT、PAT（如 GitHub/GitLab/npm/PyPI Token）、Session Cookie、CSRF Token | `[REDACTED:TOKEN]` |
| 私钥与证书私钥块 | PEM 格式 SSH/TLS/PGP 私钥全文（含起止标记内的全部内容） | `[REDACTED:PRIVATE_KEY]` |
| 密码与连接串鉴权 | 明文密码、Basic Auth、`user:pass@host` 中的鉴权段 | `[REDACTED:PASSWORD]` |
| HTTP 敏感头 | `Authorization`、`Proxy-Authorization`、`Cookie`、`Set-Cookie`、`X-Api-Key` 等头值 | `[REDACTED:AUTH_HEADER]` |
| 个人隐私（PII） | 个人邮箱（非明确公开白名单）、手机号、身份证号、真实姓名、住址、个人社交账号 | `[REDACTED:EMAIL]` / `[REDACTED:PHONE]` / `[REDACTED:PII]` |
| 账单与支付信息 | 支付订单号、卡号、账单密钥、内部计费凭据 | `[REDACTED:BILLING]` |
| 账号与租户标识 | Agent 平台账号/组织 UUID（如 `accountUuid`、`organizationUuid`） | `[REDACTED:ACCOUNT_ID]`（或整行剔除 `session-owner` 记录） |
| 公网/私密外部地址 | 个人服务器公网 IP、非公开内部域名、带凭据的远程 URL | `[REDACTED:IP]` / `[REDACTED:PRIVATE_DOMAIN]` |

规则要求：

- 占位符**不保留原值前缀、后缀或精确长度**（例如不得保留 `sk-proj-xxxx...abcd`）。
- 同一密钥在不同位置出现时均替换为相同类别的静态占位符，不做跨会话指纹关联。

### Level 2：确定性假名映射（保留拓扑与跨会话关联）

以下环境与上下文实体在不暴露真实身份的前提下，采用**仓库级确定性假名**替换，使研究者仍可分析多机协作、目录结构与跨会话因果链路：

| 类别 | 识别范围 | 替换格式 | 示例 |
| --- | --- | --- | --- |
| 本机家目录 | `/home/<user>`、`/Users/<user>`、`C:\Users\<user>` | `<HOME>` | `/home/alice/works/kander` → `<HOME>/works/kander` |
| 系统用户名 | 独立出现的本机登录用户名 | `DEV_USER` | `chown alice:alice` → `chown DEV_USER:DEV_USER` |
| 主机与节点名 | 本地开发机、远程构建机、SSH Host 别名、内网节点名 | `HOST_A`、`HOST_B`、... | `ssh dev-box-01` → `ssh HOST_B` |
| 内网保留 IP | RFC1918（`10.x`、`172.16-31.x`、`192.168.x`）与 CGNAT（`100.64-127.x`） | `LAN_IP_1`、`LAN_IP_2`、... | `192.168.1.42` → `LAN_IP_1` |
| 非公开项目与仓库 | 非 Kander 开源范围的私有/商业项目名、私密仓库名、内部产品代号 | `PRIVATE_PROJECT_1`、`PRIVATE_REPO_1`、... | `acme-internal` → `PRIVATE_PROJECT_1` |
| 私有记忆/外部 URI | 含真实用户名或私有目录的内部记忆/对象存储 URI | 仅替换用户名与私有段 | `viking://user/alice/...` → `viking://user/DEV_USER/...` |

映射表管理规则：

- 确定性映射表保存在本机（如 `redaction-map.local.json`），已被 `.gitignore` 忽略，**严禁提交到仓库或复制到任何公开位置**。
- 编号按首次收录顺序递增且在全仓库复用，确保 `HOST_A`、`PRIVATE_PROJECT_1` 在不同时间点的会话中指向同一抽象实体。
- 若某段对话、系统注入或工具输出**完全属于非公开私有项目且与 Kander 开发无关**，不应只替换名称而暴露业务细节，应整块裁剪为 `[OMITTED:OFF_TOPIC_PRIVATE]`，并在 `meta.json` 的 `redaction.counts.omitted_blocks` 中计数。

### Level 3：显式保留（保护研究价值）

以下信息明确保留，避免过度脱敏降低研究意义：

- **Kander 开源代码上下文**：仓库内相对路径、模块/文件/函数/类型名、CLI 子命令与参数、设计讨论、测试输出与公开 Git Commit/PR 编号。
- **公开生态信息**：公开开源依赖库、操作系统与语言工具链（`git`、`go`、`rust`、`lean`、`python` 等）、公开文档与标准协议链接。
- **Agent 行为元数据**：对话轮次结构、模型名称、思考过程（reasoning/thinking）、工具名称与参数结构、耗时与 token 统计、错误类型与堆栈（已清理其中的绝对家目录与凭据）。

## 2. Transcript 高风险泄漏点（重点审查）

在 Agent 原始日志中，以下 6 类位置最容易绕过常规正则，处理管线与人工复核必须重点覆盖：

1. **会话启动注入上下文（System Prompt / Hooks / Memory Injection）**
   - 记忆插件或全局配置常在会话开头注入用户画像、全机项目清单、主机清单或历史工作卡目录。
   - **处理原则**：与 Kander 无关的私有项目清单、设备明细与个人画像整块裁剪为 `[OMITTED:SESSION_INJECTED_PRIVATE_CONTEXT]`；保留与 Kander 相关的规则与工作流说明（同时对其中的用户名与主机名执行 Level 2 替换）。
2. **终端与工具输出（`tool_result` / `stdout` / `stderr`）**
   - `env`、`printenv`、`cat ~/.ssh/config`、`git remote -v`（可能包含带 token 的 HTTPS URL）、`curl -v`、`docker inspect`、配置文件读取、环境变量报错。
   - **处理原则**：对整段输出执行凭据正则 + 高熵扫描；对于完整打印环境变量的无关输出，优先仅保留与调试相关的非敏感键，敏感键值替换为 `[REDACTED:SECRET]`。
3. **JSON 转义与编码载荷**
   - JSONL 中的换行常编码为 `\n`、`\\n`，或以 Base64 / URL-encoded 形式出现在工具参数与输出中。
   - **处理原则**：在解析后的 JSON 字符串值层执行脱敏再重新序列化，避免因转义字符导致正则失效；对疑似 JWT、Base64 私钥或编码凭据做解码核验。
4. **内嵌二进制与媒体数据**
   - 工具截图、终端图片或文档预览可能以 Base64 `data:image/...` 嵌入日志，体积巨大且易含桌面隐私。
   - **处理原则**：默认剥离并替换为 `[OMITTED:BINARY_MEDIA mime=<type> bytes=<n>]`；仅在确有研究必要且经人工目视审查后方可保留。
5. **本地文件路径与 Git 元数据**
   - 报错堆栈、编译器输出、Worktree 路径与工具配置中常高频出现绝对路径与真实用户名。
   - **处理原则**：匹配 POSIX 与 Windows 两种路径格式（含 `\\` 双反斜杠与 URL `file:///` 形式）。
6. **子代理日志与元数据字段**
   - 子代理独立日志、会话 `title`/`summary` 以及 `meta.json` 自身同样可能残留主机名、私密项目名或邮箱，必须纳入同一脱敏与校验流程。

## 3. 入库前强制校验门禁（Gate）

每次新增或修改 `transcripts/` 内容，在 `git commit` 之前必须全部通过以下 4 项检查：

1. **结构完整性校验**
   - 所有 `.json` / `.jsonl`（含分片与子代理文件）均能被标准 JSON 解析器无错解析，且任意单文件不超过 50 MiB（硬上限 95 MiB）。
   - 所有 `meta.json` 符合 [docs/schema.md](schema.md) 必填字段与类型约束。
   - 根目录 `index.jsonl` 已重新生成且与 `transcripts/` 目录一一对应。
2. **凭据与高熵扫描**
   - 运行密钥正则与高熵字符串检测（如 `gitleaks` / 内置扫描脚本），确认无 API Key、Token、私钥、带密码 URL、敏感 HTTP 头残留。
3. **本机私有黑名单零命中校验**
   - 使用本地私有黑名单（真实用户名、已知主机名、私有/商业项目名、私人邮箱与域名、内网网段列表——黑名单文件本地保存且不入库）对全部待提交文件执行不区分大小写的全文检索，命中数必须为 **0**。
4. **高风险段落人工抽查**
   - 抽查每个会话的首轮 system/hook 注入块、包含 `ssh`/`curl`/`env`/`token`/`key`/`config` 的工具调用结果，以及所有新增的 `meta.json` 文本字段。
