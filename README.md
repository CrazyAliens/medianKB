# medianKB

> 轻量、可本地运行的 RAG 知识库与智能体工作台 —— FastAPI + SQLite 后端，Vue 3 + Vite 管理台。

![Python](https://img.shields.io/badge/Python-3.11%2B-3776AB?logo=python&logoColor=white)
![FastAPI](https://img.shields.io/badge/FastAPI-0.115%2B-009688?logo=fastapi&logoColor=white)
![Vue](https://img.shields.io/badge/Vue-3.5-4FC08D?logo=vuedotjs&logoColor=white)
![SQLite](https://img.shields.io/badge/SQLite-3-003B57?logo=sqlite&logoColor=white)
![Tests](https://img.shields.io/badge/tests-242%20passed-brightgreen)
![Version](https://img.shields.io/badge/version-v0.25.0-blue)

medianKB 是一个面向中文场景的轻量级 RAG（检索增强生成）工作台：把 Markdown / 纯文本知识库切分成段落，建立 BM25 倒排与向量索引，提供关键词、语义向量、RRF 混合检索，以及带引用的问答、简易 / 高级（工作流）智能体、对外智能体 API。项目采用前后端分离结构，默认不依赖任何外部服务即可启动演示；在「模型配置」接入大语言模型与向量模型后即可用于真实知识库。

从 v0.19 起还提供可选的 **用户 / 角色权限 / 资源授权 / 审计** 体系（`MEDIANKB_AUTH_ENABLED=1` 开启），适合多人共用或对内网开放；默认关闭时仍是单用户本地模式。

> 信息架构与交互参考了 Dify，不包含上游源码。

## ✨ 功能特性

### 知识库与文档

- 多知识库管理；文档支持 UTF-8 的 `.md` / `.markdown` / `.txt`，按 Markdown 标题结构切分段落并保留标题路径。
- **上传与向量化分离**：上传只做切分与 BM25 倒排；在文档工具栏点「向量化」后再生成/替换所选文档或全部待向量化文档的向量。失败不影响已上传文档，可重试。
- 每个知识库可从已启用的模型配置中选择自己的**向量模型**；切换模型时自动重新向量化全部段落。
- 文档管理：多选上传、搜索、按名称/更新时间排序、分页、批量删除、重命名、启停、每个知识库独立的文件数量与单文件大小上限。
- **分段详情与编辑**：Markdown 渲染、左侧段落列表、关键词过滤；编辑分段标题与正文（保存后重建倒排、旧向量失效并提示重新「向量化」）；关联问题支持手动增删。
- **工作流知识库**：可将知识库单向转换为工作流画布（4 节点模板：基本信息 → 文档内容提取 → 智能分段 → 知识库写入），拖拽节点、连线并保存画布定义；当前只做编排与持久化，不执行节点。

### 检索与问答

- 三种检索模式：**关键词 BM25**、**语义向量**、**RRF 混合**；支持 `top_k` 与证据上下文预算。
- **命中测试**：结果卡片展示主分数（关键词 = BM25、语义 = 余弦相似度、混合 = RRF 得分）、分数解释、分路评分与名次；点击卡片查看分段详情。
- **问答**：检索证据 → 构造提示词 → 调用 LLM → 返回带引用的回答；无证据时诚实返回 `no_evidence`，不编造。问答记录可查。
- 命中测试在「知识库」详情页完成，问答记录与智能体对话记录在「记录」页查看。

### 智能体

- **简易智能体**：文件夹管理、创建 / 编辑 / 发布、调试预览、对话日志；可配置模型、系统与用户提示词、历史记录轮数（0–20）、多知识库关联、开场白等。支持 `{data}` / `{question}` 模板变量。
- **高级智能体（工作流）**：低代码拖拽画布（节点 / 连线 / 视口）保存与发布；调试 / 对话时由内置轻量运行时执行已保存画布，支持 `start → 知识检索 → 条件 → LLM → 回复` 线性编排与 `{node_id:output_key}` 变量插值；尚未实现的占位节点（TTS / 图像 / 视频 / 工具等）会明确返回 422，而不是静默给出错误答案。
- **独立对话窗口**：智能体可开启独立聊天页（`/chat/{app_id}`），会话按标题 / 消息数 / 最近更新时间管理，支持新建、查看历史与删除。
- **对外智能体 API**：已发布智能体可在「API 访问」中生成 / 重置 / 撤销 API Key（密文入库，接口只回显给控制台配置用）；外部应用通过 `POST /api/open/agents/{app_id}/chat` 调用，请求头 `Authorization: Bearer <API Key>` 或 `X-API-Key`，请求体 `{"query": "…"}`。未发布、停用或 Key 无效会被拒绝；该接口不要求全局管理令牌。
- 高级 / 工作流 / 模板中心等其余 `app_type` 目前仅有数据模型占位，控制台开放的是**简易**与**高级**两类智能体。

### AI 生成关联问题

- 文档工具栏「**生成问题**」：对勾选的文档（未勾选则本库全部文档）逐段调用 LLM，自动生成关联问题。
- 提示词必须包含 `{data}` 占位符；系统解析模型输出中的 `<question>…</question>` 标签并写入对应段落。
- 支持「全部分段」或「仅执行未成功分段」；并发调用模型，个别段落失败不影响其他段落，可重试。
- 生成的问题显示在分段详情、编辑分段弹窗以及命中测试的「分段详情」中；也可在编辑分段时手动添加 / 移除。

### 模型配置

- **17 个厂商 / 端点模板**：OpenAI、Anthropic、Gemini、DeepSeek、Kimi、智谱 GLM、阿里云百炼（Qwen）、硅基流动、MiniMax、腾讯云 TokenHub、火山方舟、Regolo、Docker Model Runner、vLLM、Xinference、自定义 OpenAI 兼容端点、内置 hash 基线。
- **9 类模型配置**：大语言模型 / 向量模型 / 重排模型 / 语音识别 / 语音合成 / 视觉模型 / 图片生成 / 图生视频 / 文生视频。目前实际执行 **LLM 与 Embedding**，其余类型先登记配置。
- 逐配置填写厂商、模型名、API URL、API Key 与显示名称；密钥**加密入库**，接口只返回脱敏提示。支持编辑、启停、设为当前、清除 Key。
- 支持 OpenAI 兼容协议、Anthropic、Gemini；向量端点支持普通 `/embeddings` 与多模态嵌入接口。
- 也可以接入任意自托管 / 代理服务：选择「自定义」并填入 API URL 即可（只要兼容 OpenAI 协议）。

### 工具、工作流与扩展

- 工具目录按六类入口登记：工具、工作流、Skills、MCP、数据源、导入创建；支持文件夹分组与搜索。
- 导入创建：解析 OpenAPI / MCP / 通用 JSON；支持上传含 `SKILL.md` 的 `.zip` 导入为 Skills（读取 frontmatter 与正文，其它文件仅记录清单，不解压执行）。
- 工具模块目前只做登记与加密凭据管理，不发起 MCP / HTTP 调用。

### 用户、角色与权限（v0.19+，需开启登录）

`MEDIANKB_AUTH_ENABLED=1` 时启用控制台登录。在「系统管理」（仅管理员可见）里有 4 个页签：

- **用户管理**：创建 / 编辑 / 停用 / 删除用户、重置密码、分配角色。用户密码用 PBKDF2 哈希保存；密码至少 8 位，字母 / 数字 / 符号至少两类，并拒绝常见弱密码。**用户修改自己的密码必须先验证旧密码**（右上角「修改密码」或「编辑用户」改自己时）；管理员重置他人密码后，对方下次登录会被强制改密；新密码不能与旧密码相同。
- **角色权限**：**48 个原子权限点**（智能体 10、知识库 13、模型配置 4、工具 5、记录 1、用户管理 7、角色与授权 7、审计 1），按 8 个模块分组勾选；也可用「智能体 / 知识库 / 模型配置 / 工具 / 记录 / 用户 / 角色」7 个旧粗粒度 key 作为 API 简写。内置「系统管理员」（全部 48 项）与「普通成员」（默认 29 项）两个角色，其余可自定义名称、描述与权限点。
- **资源授权**：在角色拥有的模块权限之外，再按**具体智能体 / 知识库**做「资源 × 动作」授权——每个资源可单独勾选允许的原子动作（动作必须属于该资源类型且角色本身拥有）；支持「全部智能体 / 全部知识库」通配（`*`，含以后新建的资源）。一个弹窗里可同时选择多个智能体与多个知识库并分别设置各自的动作，保存为多条授权；任何非空授权都会自动包含「查看」动作作为基线。
- **审计日志**：记录登录 / 登录失败 / 退出 / 改密 / 用户增删改 / 角色增删改（含权限变更前后值）/ 资源授权增删改 / 更换系统管理员（含失败）/ **越权尝试被拒**（403：`permission_denied`、`resource_forbidden`、`route_unmapped`）；可按动作过滤，启动时清理 90 天前的旧审计。

**系统管理员保护**：

- 「系统管理员」角色**只能有一个账号持有**，不可编辑、不可删除，不能通过用户接口直接创建 / 分配 / 移除该角色。
- 只能通过「**更换管理员**」进行变更：选择一位已启用的用户作为新的系统管理员，并**验证当前系统管理员的登录密码**；确认后原管理员（及其它旧持有者）降为「普通成员」，新管理员立即生效。启动时还会对历史数据做一次去重 / 自愈（多持有者保留最早的启用账号；一个持有者都没有时提升最早启用的用户）。
- 用默认口令（`admin123`）首次启动创建的 `admin` 账号带 `must_change_password` 标志：登录后弹**不可取消**的改密框，改完密码才能继续使用其它功能。

### 安全加固

- 响应头：CSP（应用严格 / `/docs` 单独放行 cdn.jsdelivr.net）、`X-Content-Type-Options: nosniff`、`X-Frame-Options: DENY`、`Referrer-Policy: no-referrer`、`Permissions-Policy`、`Cross-Origin-Opener-Policy` / `Cross-Origin-Resource-Policy`，HTTPS（反代 `X-Forwarded-Proto: https`）时加 HSTS；`/api/auth/*` 响应不缓存。
- 前端 Markdown 用 `markdown-it`（`html:false`）+ `DOMPurify` 消毒。
- 登录：JWT access token（HS256，默认 30 分钟，带 `iss` / `aud` / `sid` / `jti`）+ 轮换 refresh token（默认 14 天，只存 sha256）；退出 / 停用 / 重置密码即吊销；多标签页刷新用 `navigator.locks` 串行协调并处理 localStorage 跨渲染进程同步延迟。
- 登录限速：同一「客户端 IP + 用户名」15 分钟内失败 5 次锁 15 分钟；另加同一 IP 全局失败上限 30 次 / 15 分钟。仅当 TCP 对端属于 `MEDIANKB_TRUSTED_PROXIES`（默认 `127.0.0.1,::1`）时才采信 `X-Forwarded-For` / `X-Real-IP`，避免伪造头绕过或反代下全员共用代理 IP 被锁。更换管理员密码确认失败同样限速（5 次 / 15 分钟）。
- 出站地址校验（SSRF guard）：`http(s)` 模型 / 工具端点解析到内网、链路本地、保留、组播地址会被拒绝；重定向目标重新校验；**在建立 socket 时对实际解析出的 IP 再次校验**（封堵 DNS rebinding）。回环默认放行以便接本地 LLM（Ollama / vLLM 等），可用 `MEDIANKB_SSRF_ALLOW_LOOPBACK=0` 关闭；`MEDIANKB_SSRF_ALLOW_HOSTS` / `MEDIANKB_SSRF_ALLOW_PRIVATE` 可放宽。
- 开启登录后：`/api/meta` 不再公开；`/docs`、`/redoc`、`/openapi.json` 默认关闭（`MEDIANKB_EXPOSE_DOCS=1` 可重新打开）。
- 权限默认拒绝：`/api` 下未登记权限映射的路由会返回 `403 route_unmapped`（并有契约测试枚举所有路由，防止新路由忘记登记权限）。

## 🧱 技术栈


| 层            | 技术                                                                                      |
| ------------- | ----------------------------------------------------------------------------------------- |
| 后端          | Python 3.11+、FastAPI、SQLAlchemy 2、Pydantic v2、PyJWT、PBKDF2（hashlib）               |
| 数据库 / 索引 | SQLite：段落、向量（float32）、BM25 倒排、模型配置与密文密钥、用户 / 角色 / 会话 / 审计 / 资源授权 |
| 检索          | 中文 BM25、向量余弦相似度、RRF 名次融合                                                   |
| 前端          | Vue 3、Vite 6、markdown-it、DOMPurify、原生 CSS（Liquid Glass 主题，浅色 / 深色）         |
| 测试          | Python `unittest` 242 个用例 + 前端 `node --test` 14 个用例，均不访问外部网络              |

## 🚀 快速开始

### 1. 环境要求

- Python 3.11+（开发使用 3.13）
- Node.js 18+ 与 npm（仅前端需要）
- SQLite 为 Python 内置，无需单独安装

### 2. 启动后端

```powershell
git clone https://github.com/CrazyAliens/medianKB.git
cd medianKB
python -m venv .venv
.\.venv\Scripts\Activate.ps1        # macOS / Linux: source .venv/bin/activate
python -m pip install -r requirements.txt
python -m uvicorn mediankb.main:app --host 127.0.0.1 --port 8770
```

- 首次启动会在 `data/mediankb.db` 自动建表；默认是空数据库。
- 想直接看演示数据，可以加载 `mediankb/sample_docs/` 下的 4 篇合成示例文档（差旅报销、售后服务、信息安全、入职办公）：

```powershell
$env:MEDIANKB_SEED_DEMO = '1'
python -m uvicorn mediankb.main:app --host 127.0.0.1 --port 8770
```

**开启登录与权限（推荐对内网 / 多人使用时开启）**：

```powershell
$env:MEDIANKB_AUTH_ENABLED = '1'
$env:MEDIANKB_ADMIN_PASSWORD = '请换成足够强的初始密码'   # 不设置时默认 admin123（首次登录会被强制改密）
$env:MEDIANKB_JWT_SECRET = '请换成随机长字符串'           # 不设置时自动生成 data/<数据库名>.jwt-secret
python -m uvicorn mediankb.main:app --host 127.0.0.1 --port 8770
```

- 首次启动会创建 `admin` 账号和两个内置角色（系统管理员 / 普通成员）。若使用默认口令 `admin123`，登录后必须先改密才能操作其它功能；若通过 `MEDIANKB_ADMIN_PASSWORD` 指定了密码则直接可用（仍建议尽快修改）。
- 登录页地址就是管理台地址 `http://127.0.0.1:8770/`；登录后右上角用户菜单可「修改密码」/「退出登录」，「系统管理」入口仅管理员可见。
- 开启登录后 API 文档默认关闭；调试接口时可加 `$env:MEDIANKB_EXPOSE_DOCS = '1'` 重新打开 `/docs`（仅建议本机）。
- 反向代理部署：把代理的出口 IP 填进 `MEDIANKB_TRUSTED_PROXIES`（逗号分隔，默认 `127.0.0.1,::1` 已覆盖本机 nginx），否则登录限速会把所有请求当成同一个代理 IP。

### 3. 启动前端

**开发模式（推荐调试时使用）**：

```powershell
cd web
npm install
npm run dev
```

打开 [http://127.0.0.1:5173/](http://127.0.0.1:5173/)。Vite 会把 `/api` 代理到 `http://127.0.0.1:8770`；如后端端口不同，启动前设置 `VITE_API_TARGET`。

**生产 / 单服务模式**：`cd web && npm run build` 后重启后端。后端会自动把 `web/dist/` 挂载到 `/`，直接打开后端地址即可使用新版 Vue 管理台（如 `http://127.0.0.1:8770/`），无需再启动 Vite。也可以把 `web/dist/` 部署到任意静态服务器；若前后端不同源，构建时设置 `VITE_API_BASE`，后端设置 `MEDIANKB_CORS_ORIGINS`。

### 4. 首次使用流程

0. （开启登录时）用 `admin` 登录并改掉初始密码；在「系统管理」里创建用户 / 角色 / 资源授权（可选）。
1. 打开「**模型配置**」→ 添加并启用**大语言模型**与**向量模型**（不配置时仍可用内置 `hash` 向量演示，但语义效果较弱）。
2. 打开「**知识库**」→ 新建知识库 → 上传 `.md` / `.txt`，或点击「**快速创建空白文档**」手动录入文本 → 勾选文档并点击「**向量化**」。
3. 切到「**命中测试**」验证关键词 / 语义 / 混合检索；在文档行点击进入分段详情，在分段卡片上点 ✎ 编辑分段。
4. 需要自动生成 FAQ 关联问题时，在文档工具栏点「**生成问题**」。
5. 打开「**智能体**」→ 创建简易智能体（或高级智能体画工作流）→ 关联知识库并设置提示词 → 调试预览 / 发布。发布后可在「API 访问」生成 Key 供外部应用调用，或打开独立对话窗口 `/#/chat/{app_id}` 分享使用。
6. 打开「**工具**」登记工具 / 工作流 / Skills / MCP / 数据源（支持 JSON 导入、Skills ZIP 导入）；「**记录**」查看问答与智能体对话记录。

### 5. 运行测试

```powershell
python -m unittest discover -s tests
```

- 共 **242** 个用例；使用内存 / 临时文件 SQLite、确定性 hash 向量器和本机临时端口模拟服务，不访问真实模型或外网。
- 覆盖知识库 / 文档 / 分段、检索与 RRF、向量化与重嵌入、模型配置、凭据加密、智能体与对外 API / 会话 / 工作流、工具与 Skills ZIP、问题生成，以及用户登录 / JWT、RBAC 原子权限、资源×动作授权、系统管理员保护与更换、强迫改密、审计、SSRF / CSP 等安全回归。
- 前端：`cd web && npm test` 运行 14 个纯函数测试；`cd web && npm run build` 构建产物。
- 历史代码审计报告见 `docs/code-review-v0.19.0.md`、`docs/code-review-v0.23.0.md`。

## ⚙️ 配置

多数场景直接在「模型配置」界面操作即可；以下环境变量用于部署或命令行接入。完整列表可参考 `mediankb/config.py`。

### 账号、安全与文档


| 变量 | 默认值 | 说明 |
| ---- | ------ | ---- |
| `MEDIANKB_AUTH_ENABLED` | `false` | 开启控制台登录 + 用户 / 角色 / 权限 / 资源授权 / 审计 |
| `MEDIANKB_ADMIN_PASSWORD` | `admin123` | 首次启动创建 `admin` 的密码（用默认值时首次登录会被强制改密） |
| `MEDIANKB_JWT_SECRET` | 自动生成 | access / refresh 的签名密钥；未设置时生成 `data/<数据库名>.jwt-secret`（**不要提交**） |
| `MEDIANKB_ACCESS_TOKEN_TTL_MINUTES` | `30` | access token 有效期（分钟） |
| `MEDIANKB_REFRESH_TOKEN_TTL_DAYS` | `14` | refresh token 有效期（天），每次刷新轮换 |
| `MEDIANKB_TRUSTED_PROXIES` | `127.0.0.1,::1` | 允许采信 `X-Forwarded-For` / `X-Real-IP` 的代理 IP，逗号分隔 |
| `MEDIANKB_EXPOSE_DOCS` | 开启登录时 `false`，否则 `true` | 是否暴露 `/docs`、`/redoc`、`/openapi.json` |
| `MEDIANKB_SSRF_ALLOW_PRIVATE` | `false` | 设为 `1` 可完全关闭出站内网地址拦截（不推荐） |
| `MEDIANKB_SSRF_ALLOW_HOSTS` | 空 | 逗号分隔的额外放行主机名 / IP 字面量 |
| `MEDIANKB_SSRF_ALLOW_LOOPBACK` | `1`（放行） | 设为 `0` 后连 `localhost` / `127.0.0.1` 也拒绝（本地 LLM 场景保持默认即可） |
| `MEDIANKB_ADMIN_TOKEN` | 未设置 | 兼容旧版的全局管理令牌：设置后 `X-Admin-Token` 或 `Authorization: Bearer` 可免登录访问（视为第一个启用的全权限管理员）；未开启登录时则是唯一的访问凭证 |
| `MEDIANKB_CORS_ORIGINS` | 空 | 逗号分隔的允许来源；默认不启用跨域 |

### 存储、模型与其他


| 变量                                                     | 默认值                      | 说明                                                                                                   |
| -------------------------------------------------------- | --------------------------- | ------------------------------------------------------------------------------------------------------ |
| `MEDIANKB_DB_PATH`                                       | `<项目>/data/mediankb.db`   | SQLite 数据库路径                                                                                      |
| `MEDIANKB_SEED_DEMO`                                     | `false`                     | 启动时为空库写入示例知识库（4 篇合成文档）                                                             |
| `MEDIANKB_CREDENTIAL_SECRET`                             | 自动生成                    | 密钥加密主密钥；未设置时自动生成`data/.credential.key`（**不要提交该文件**）                           |
| `MEDIANKB_MAX_UPLOAD_MB`                                 | `20`                        | 上传文件默认大小上限（知识库可单独覆盖）                                                               |
| `MEDIANKB_HASH_DIM`                                      | `512`                       | 内置 hash 向量维度（≥16）                                                                             |
| `MEDIANKB_EMBEDDER`                                      | `hash`                      | 全局回退向量后端：`hash`（离线）或 `openai`（OpenAI 兼容 `/embeddings`）；通常由模型配置覆盖           |
| `MEDIANKB_OPENAI_BASE_URL`                               | `https://api.openai.com/v1` | `openai` 向量后端默认地址                                                                              |
| `MEDIANKB_OPENAI_API_KEY_ENV`                            | `OPENAI_API_KEY`            | 存放向量密钥的环境变量名                                                                               |
| `MEDIANKB_EMBEDDING_MODEL`                               | 随后端                      | `openai` 默认 `text-embedding-3-small`                                                                 |
| `MEDIANKB_EMBED_BASE_URL` / `MEDIANKB_EMBED_API_KEY_ENV` | 未设置                      | 覆盖向量后端地址 / 密钥环境变量名                                                                      |
| `MEDIANKB_LLM_PROVIDER`                                  | 未设置                      | 不经过数据库模型配置时的问答厂商 id（如`deepseek`、`anthropic`、`gemini`、`custom`）                   |
| `MEDIANKB_LLM_BASE_URL` / `MEDIANKB_LLM_MODEL`           | 未设置                      | 成对出现；同时设置才启用命令行 LLM                                                                     |
| `MEDIANKB_LLM_API_KEY_ENV`                               | `MEDIANKB_LLM_API_KEY`      | 存放 LLM 密钥的环境变量名                                                                              |

> 模型 API Key 优先使用界面保存的加密配置；没有保存时回退到环境变量。**不要把 API Key、`data/`、`.env`、`data/.credential.key`、`data/*.jwt-secret` 提交到 Git。**

## 🗂 项目结构

```text
medianKB/
├─ mediankb/                 FastAPI 后端
│  ├─ main.py                应用工厂、生命周期、鉴权中间件、安全响应头、Vue 构建产物挂载
│  ├─ config.py              Settings 与环境变量
│  ├─ models.py / database.py / schemas.py   ORM 模型、SQLite 初始化与迁移、Pydantic 模型
│  ├─ openapi_docs.py        OpenAPI 中文摘要 / 参数与字段说明
│  ├─ core/                  纯算法层：切分、分词、BM25、向量、RRF、上下文、厂商客户端、url_safety（SSRF）
│  ├─ services/              ingest / retrieval / chat / agents / agent_runtime / agent_workflows /
│  │                         agent_conversations / agent_api_keys / questions / model_configs / tools /
│  │                         credentials / auth / resource_grants / audit
│  ├─ api/                   REST 路由：apps、chat、document、knowledge、paragraph、retrieval、tools、
│  │                         model_configs、credentials、system（登录/用户/角色/授权/审计）、resource_grants
│  └─ sample_docs/           4 篇合成示例文档（星图协作品牌为虚构）
├─ web/                      Vue 3 + Vite 管理台
│  ├─ src/components/        TopBar、LoginView、PasswordDialog、SystemAdmin（用户/角色/资源授权/审计）、
│  │                         KnowledgeView、DocumentPanel、ParagraphDetail、SearchPanel、AgentView / AgentEditor /
│  │                         AdvancedAgentEditor、AgentChatPage、AgentApiDialog、ModelConfigPanel、ToolPanel、
│  │                         StudioHome、ModalDialog、ToastStack 等
│  ├─ src/assets/            登录插画、厂商图标（见 provider-icons/README，来源与许可）
│  ├─ src/styles/            Liquid Glass 主题令牌与组件样式
│  ├─ src/api.js             请求封装：JWT、401 自动刷新（单标签 single-flight + 跨标签锁）
│  ├─ tests/                 14 个前端纯函数测试（node --test）
│  ├─ vite.config.js         开发服务器 5173，`/api` 代理到 8770
│  └─ dist/                  `npm run build` 产物（不入库；后端 `/` 自动挂载）
├─ tests/                    242 个 unittest 用例
├─ docs/                     代码审计报告（v0.19.0、v0.23.0）
├─ requirements.txt          后端依赖（纯 Python，CPU 可装）
├─ .gitignore
└─ README.md
```

## 🔌 API 文档

- 未开启登录（默认本地模式）时，交互式文档在 `http://127.0.0.1:8770/docs`。**开启登录后默认关闭** `/docs`、`/redoc`、`/openapi.json`（`MEDIANKB_EXPOSE_DOCS=1` 可临时打开）。
- 文档共 **88** 个操作，全部提供**中文分组、摘要与说明**；路径 / 查询参数、响应模型字段均有中文描述，POST / PUT / PATCH 的 Request body 顶部还直接列出了**字段说明（必填 / 可选）**。
- 所有业务接口前缀为 `/api`，工作区固定为 `default`；错误统一返回：

```json
{ "error": { "code": "document_not_found", "message": "文档不存在：…" } }
```

- 开启登录后：除 `/api/health`、`/api/auth/status`、`/api/auth/login`、`/api/auth/refresh` 与对外智能体 `POST /api/open/agents/{app_id}/chat` 外，其余 `/api` 都需要 `Authorization: Bearer <access token>`（通过 `/api/auth/login` 获取；`/api/auth/refresh` 轮换）。每个接口都对应 48 个原子权限点之一（或按 payload 在 handler 内判定），并在有资源作用域的路由（`/api/apps/{id}/*`、`/api/workspace/{ws}/knowledge/{kid}/*`）上再校验资源授权。

主要接口分组：


| 分组 | 代表接口 |
| ---- | -------- |
| 元信息 / 模型 | `GET /api/meta`、`GET /api/providers`、`GET /api/health`、`GET/POST /api/model-configs`、`GET/PATCH/DELETE /api/model-configs/{id}` |
| 知识库与文档 | `GET/POST /api/workspace/default/knowledge`、`POST .../documents/vectorize`、`POST .../reembed`、`.../workflow`、`POST .../convert-workflow`、`POST .../document/upload` |
| 分段 | `GET .../document/{doc}/paragraph`、`GET/PATCH .../paragraph/{paragraph_id}`、`POST .../generate-questions` |
| 检索与问答 | `POST .../hit_test`、`POST .../chat`、`GET /api/workspace/default/chat/record` |
| 智能体 | `GET/POST /api/apps`、`GET/PATCH/DELETE /api/apps/{app}`、`POST /api/apps/{app}/chat`、`GET/PUT /api/apps/{app}/workflow`、`GET/POST/DELETE /api/apps/{app}/conversations...`、`GET /api/apps/{app}/api-access`、`POST/DELETE /api/apps/{app}/api-key`、`POST /api/open/agents/{app}/chat` |
| 工具 | `GET/POST /api/tools`、`GET/PATCH/DELETE /api/tools/{id}`、`GET/POST /api/tool-folders`、`POST /api/tools/import`、`POST /api/tools/import-skills-zip` |
| 凭据 | `GET /api/credentials`、`PUT/DELETE /api/credentials/{provider}`（兼容旧版厂商级密钥；新版使用模型配置） |
| 系统管理 | `POST /api/auth/login` / `refresh` / `logout` / `change-password`、`GET /api/auth/me`、`GET/POST/PATCH/DELETE /api/users...`、`GET/POST/PATCH/DELETE /api/roles...`、`GET/POST/PATCH/DELETE /api/resource-grants...`、`GET /api/audit-logs`、`POST /api/system-admin/transfer` |

## 🔒 安全与隐私

- **默认姿态**：仅监听 `127.0.0.1` 且默认不开启登录（单用户本地模式）。暴露到非 loopback 网络前，请设置 `MEDIANKB_AUTH_ENABLED=1` + 强 `MEDIANKB_ADMIN_PASSWORD` + `MEDIANKB_JWT_SECRET`，并配合反向代理、TLS 与网络访问控制。
- **凭据加密**：模型 API Key、智能体 API Key 只写入后端：数据库中以密文保存（主密钥来自 `MEDIANKB_CREDENTIAL_SECRET` 或自动生成的 `data/.credential.key`），接口只返回脱敏提示（智能体 api-access 仅面向控制台配置回显）。`.gitignore` 已排除 `data/`、`*.db`、`.env`、`models/` 等敏感文件；`README_本机.md` 为不提交的本机笔记。
- **访问控制**：开启登录后是 48 个原子权限点 + 资源 × 动作授权 + 角色 / 用户 / 审计；系统管理员唯一账号且受保护，只能凭密码验证更换；越权尝试会写审计。
- **会话与口令**：PBKDF2 口令哈希 + 强度与弱口令黑名单；改密 / 重置需符合策略且不能与原口令相同；JWT access（30 分钟）+ 轮换 refresh（14 天）；退出 / 停用 / 重置密码立即吊销会话；登录与更换管理员都有失败限速。
- **浏览器侧**：严格 CSP 等安全头；Markdown 经 `markdown-it` + DOMPurify 消毒；登录令牌存在 localStorage（同源脚本可读，请配合 CSP 与 XSS 防护）。
- **出站请求**：SSRF 校验 + 重定向校验 + 连接时 IP 校验；默认仅放行公网与回环地址（本地 LLM），内网 / 元数据地址被拒。
- **数据范围**：上传的文档内容与嵌入向量仅保存在本地 SQLite；本仓库的示例文档与审计报告为合成内容，不含真实公司资料。审计日志默认保留 90 天。

## ⚠️ 已知限制与 Roadmap

- **单进程 SQLite**：写入用进程内 `RLock` 串行化，适合演示和单机小规模；多实例部署需换 PostgreSQL 等数据库。登录失败计数也在进程内存中（重启清零；多 worker 不共享）。
- **单工作区 / 可选用户体系**：工作区固定为 `default`；开启登录后提供用户 / 角色 / 资源级授权，但不是多租户强隔离，也不支持按知识库内部文档再细分权限。
- **无 ANN 索引与重排模型**：稠密检索为全表向量点积，适合千级段落；混合模式使用 RRF 名次融合，重排（rerank）尚未接入。
- **上传格式**：仅支持 UTF-8 的 `.md` / `.markdown` / `.txt`；不解析 PDF / Word，也不保存原始文件。
- **模型调用范围**：9 类模型配置中只有 LLM 与 Embedding 实际执行；重排 / 语音 / 视觉 / 图像视频等目前仅登记配置。
- **工具与部分工作流**：工具模块目前只做登记与加密凭据管理，不发起 MCP / HTTP 调用；高级智能体工作流支持 `start / 知识检索 / 条件 / LLM / 回复` 运行，但 TTS / 图像 / 视频 / 工具节点等仍是占位（返回 422）；知识库工作流画布只保存不执行。
- **部分占位功能**：除简易 / 高级以外的智能体类型（chat / workflow / chatflow / text_generator 等）、模板中心、自定义分词等为占位；AI 关联问题生成与分段编辑已经可用。
- **后续方向**：PostgreSQL + pgvector / HNSW、rerank、工作流与工具运行时、更多模型协议与流式输出、权限与审计进一步细化。

### 版本要点（v0.17.0 → v0.25.0）

- 高级智能体与工作流运行时、独立对话会话、对外智能体 API Key / `POST /api/open/agents/{app_id}/chat`。
- 用户登录（JWT access + 轮换 refresh）、用户 / 角色管理、48 个原子权限点、资源 × 动作授权、审计日志。
- 系统管理员保护：唯一账号、不可编辑 / 删除，仅能凭当前密码「更换管理员」；默认口令首次登录强制改密；自助改密需验证旧密码。
- 安全加固：CSP 等安全响应头、XSS 消毒、SSRF 连接时校验、登录 / 换管理员限速（受信代理感知）、路由默认拒绝、`/docs` 与 `/api/meta` 收口、JWT aud。
- 旧审计报告的 F-01~F-12 与 N-01~N-06 已全部修复（详见 `docs/` 两份审计报告与本 README 安全部分）。

## 🤝 贡献

欢迎提交 Issue 或 Pull Request。提交前请：

1. 运行 `python -m unittest discover -s tests` 并确保 242 个用例通过；
2. 前端改动运行 `cd web && npm test`（14 个用例）与 `cd web && npm run build`；
3. 不要提交 `data/`、`*.db`、`.env`、`data/.credential.key`、`data/*.jwt-secret`、真实文档 / 个人信息或本机的 `README_本机.md`。

## 🙏 致谢

- 信息架构与交互设计参考了 Dify 的公开设计。
- 模型厂商品牌图标来自 **@lobehub/icons-static-svg 1.107.0**（MIT 许可；品牌标识归各自权利人所有，仅用于标识所配置的模型提供方）。详见 `web/src/assets/provider-icons/README.md`。
- 其余代码、界面与文档为本项目独立实现。
