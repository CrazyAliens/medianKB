# medianKB

> 轻量、可本地运行的 RAG 知识库与智能体工作台 —— FastAPI + SQLite 后端，Vue 3 + Vite 管理台。

![Python](https://img.shields.io/badge/Python-3.11%2B-3776AB?logo=python&logoColor=white)
![FastAPI](https://img.shields.io/badge/FastAPI-0.115%2B-009688?logo=fastapi&logoColor=white)
![Vue](https://img.shields.io/badge/Vue-3.5-4FC08D?logo=vuedotjs&logoColor=white)
![SQLite](https://img.shields.io/badge/SQLite-3-003B57?logo=sqlite&logoColor=white)
![Tests](https://img.shields.io/badge/tests-169%20passed-brightgreen)
![Version](https://img.shields.io/badge/version-v0.17.0-blue)

medianKB 是一个面向中文场景的轻量级 RAG（检索增强生成）工作台：把 Markdown / 纯文本知识库切分成段落，建立 BM25 倒排与向量索引，提供关键词、语义向量、RRF 混合检索，以及带引用的问答和简易智能体。项目采用前后端分离结构，默认不依赖任何外部服务即可启动演示；在「模型配置」接入大语言模型与向量模型后即可用于真实知识库。

> 信息架构与交互参考 了Dify，不包含上游源码。

## ✨ 功能特性

### 知识库与文档

- 多知识库管理；文档支持 UTF-8 的 `.md` / `.markdown` / `.txt`，按 Markdown 标题结构切分段落并保留标题路径。
- **上传与向量化分离**：上传只做切分与 BM25 倒排；在文档工具栏点「向量化」后再生成/替换所选文档或全部待向量化文档的向量。失败不影响已上传文档，可重试。
- 每个知识库可从已启用的模型配置中选择自己的**向量模型**；切换模型时自动重新向量化全部段落。
- 文档管理：多选上传、搜索、按名称/更新时间排序、分页、批量删除、重命名、启停、每个知识库独立的文件数量与单文件大小上限。
- **分段详情与编辑**：Markdown 渲染、左侧段落列表、关键词过滤；编辑分段标题与正文（保存后重建倒排、旧向量失效并提示重新「向量化」）；关联问题支持手动增删。

### 检索与问答

- 三种检索模式：**关键词 BM25**、**语义向量**、**RRF 混合**；支持 `top_k` 与证据上下文预算。
- **命中测试**：结果卡片展示主分数（关键词 = BM25、语义 = 余弦相似度、混合 = RRF 得分）、分数解释、分路评分与名次；点击卡片查看分段详情。
- **问答**：检索证据 → 构造提示词 → 调用 LLM → 返回带引用的回答；无证据时诚实返回 `no_evidence`，不编造。问答记录可查。
- **简易智能体**：文件夹管理、创建 / 编辑 / 发布、调试预览、对话日志；可配置模型、系统与用户提示词、历史记录轮数（0–20）、多知识库关联、开场白等。支持 `{data}` / `{question}` 模板变量。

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
- **工作流知识库**：可将知识库转换为工作流画布，拖拽节点、连线并保存画布定义（4 节点模板：基本信息 → 文档内容提取 → 智能分段 → 知识库写入）。当前仅做编排与持久化，不执行节点。
- 可选 `MEDIANKB_ADMIN_TOKEN` 为 `/api` 启用管理令牌鉴权；默认仅监听本机，需显式开放时再配置。

## 🧱 技术栈


| 层            | 技术                                                                   |
| ------------- | ---------------------------------------------------------------------- |
| 后端          | Python 3.11+、FastAPI、SQLAlchemy 2、Pydantic v2                       |
| 数据库 / 索引 | SQLite：段落、向量（float32）、BM25 倒排、模型配置与密文密钥           |
| 检索          | 中文 BM25、向量余弦相似度、RRF 名次融合                                |
| 前端          | Vue 3、Vite 6、markdown-it、原生 CSS（Liquid Glass 主题，浅色 / 深色） |
| 测试          | Python `unittest`，169 个用例，不访问外部网络                           |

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

- API 交互式文档（中文）：[http://127.0.0.1:8770/docs](http://127.0.0.1:8770/docs)（如用其他端口启动，把 `8770` 换成实际端口）
- 首次启动会在 `data/mediankb.db` 自动建表；默认是空数据库。
- 想直接看演示数据，可以加载 `mediankb/sample_docs/` 下的 4 篇合成示例文档（差旅报销、售后服务、信息安全、入职办公）：

```powershell
$env:MEDIANKB_SEED_DEMO = '1'
python -m uvicorn mediankb.main:app --host 127.0.0.1 --port 8770
```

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

1. 打开「**模型配置**」→ 添加并启用**大语言模型**与**向量模型**（不配置时仍可用内置 `hash` 向量演示，但语义效果较弱）。
2. 打开「**知识库**」→ 新建知识库 → 上传 `.md` / `.txt`，或点击「**快速创建空白文档**」手动录入文本 → 勾选文档并点击「**向量化**」。
3. 切到「**命中测试**」验证关键词 / 语义 / 混合检索；在文档行点击进入分段详情，在分段卡片上点 ✎ 编辑分段。
4. 需要自动生成 FAQ 关联问题时，在文档工具栏点「**生成问题**」。
5. 打开「**智能体**」→ 创建简易智能体 → 关联知识库并设置提示词 → 调试预览 / 发布。

### 5. 运行测试

```powershell
python -m unittest discover -s tests -v
```

- 共 **169** 个用例；使用内存 / 临时文件 SQLite、确定性 hash 向量器和本机临时端口模拟服务，不访问真实模型或外网（含 KB 向量模型绑定与向量化并发冲突回归测试）。
- 覆盖知识库 / 文档 / 分段、检索与 RRF、向量化与重嵌入、模型配置、凭据加密、智能体、工具与 Skills ZIP、工作流、问题生成、审计修复等。
- 前端检查：`cd web && npm run build`；`cd web && npm test` 运行前端纯函数测试（5 个）。

## ⚙️ 配置

多数场景直接在「模型配置」界面操作即可；以下环境变量用于部署或命令行接入。完整列表可参考 `mediankb/config.py`。


| 变量                                                     | 默认值                      | 说明                                                                                                   |
| -------------------------------------------------------- | --------------------------- | ------------------------------------------------------------------------------------------------------ |
| `MEDIANKB_DB_PATH`                                       | `<项目>/data/mediankb.db`   | SQLite 数据库路径                                                                                      |
| `MEDIANKB_SEED_DEMO`                                     | `false`                     | 启动时为空库写入示例知识库（4 篇合成文档）                                                             |
| `MEDIANKB_ADMIN_TOKEN`                                   | 未设置                      | 设置后除`/api/health`、`/api/meta` 外，所有 `/api` 请求需带 `X-Admin-Token` 或 `Authorization: Bearer` |
| `MEDIANKB_CREDENTIAL_SECRET`                             | 自动生成                    | 密钥加密主密钥；未设置时自动生成`data/.credential.key`（**不要提交该文件**）                           |
| `MEDIANKB_CORS_ORIGINS`                                  | 空                          | 逗号分隔的允许来源；默认不启用跨域                                                                     |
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

> 模型 API Key 优先使用界面保存的加密配置；没有保存时回退到环境变量。**不要把 API Key、`data/`、`.env` 或 `data/.credential.key` 提交到 Git。**

## 🗂 项目结构

```text
medianKB/
├─ mediankb/                 FastAPI 后端
│  ├─ main.py                应用工厂、生命周期、鉴权中间件、Vue 构建产物挂载
│  ├─ config.py              Settings 与环境变量
│  ├─ models.py / database.py / schemas.py   ORM 模型、SQLite 初始化与迁移、Pydantic 模型
│  ├─ core/                  纯算法层：切分、分词、BM25、向量、RRF、上下文、厂商客户端
│  ├─ services/              业务编排：ingest / retrieval / chat / agents / questions / model_configs / tools / credentials
│  ├─ api/                   REST 路由：apps、chat、document、knowledge、paragraph、retrieval、tools、model_configs 等
│  └─ sample_docs/           4 篇合成示例文档（星图协作品牌为虚构）
├─ web/                      Vue 3 + Vite 管理台
│  ├─ src/components/        TopBar、KnowledgeView、DocumentPanel、ParagraphDetail、SearchPanel、AgentView / AgentEditor、ModelConfigPanel、ToolPanel、ModalDialog 等
│  ├─ src/assets/provider-icons/   厂商图标（见目录内 README，来源与许可）
│  ├─ src/styles/            Liquid Glass 主题令牌与组件样式
│  ├─ vite.config.js         开发服务器 5173，`/api` 代理到 8770
│  └─ dist/                  `npm run build` 产物（不入库；后端 `/` 自动挂载）
├─ tests/                    169 个 unittest 用例
├─ requirements.txt          后端依赖（纯 Python，CPU 可装）
├─ .gitignore
└─ README.md
```

## 🔌 API 文档

- 交互式文档（Swagger UI）：启动后端后访问 [http://127.0.0.1:8770/docs](http://127.0.0.1:8770/docs)（默认端口示例；换端口时请替换为实际端口）。所有接口均提供**中文分组、摘要与说明**；路径 / 查询参数、响应模型字段均有中文描述，POST / PUT / PATCH 的 Request body 顶部还直接列出了**字段说明（必填 / 可选）**。
- 所有业务接口前缀为 `/api`，工作区固定为 `default`；错误统一返回：

```json
{ "error": { "code": "document_not_found", "message": "文档不存在：…" } }
```

主要接口分组：


| 分组          | 代表接口                                                                                                                                                                            |
| ------------- | ----------------------------------------------------------------------------------------------------------------------------------------------------------------------------------- |
| 元信息 / 模型 | `GET /api/meta`、`GET /api/providers`、`GET /api/model-categories`、`GET/POST /api/model-configs`、`GET/PATCH/DELETE /api/model-configs/{id}`                                       |
| 知识库与文档  | `GET/POST /api/workspace/default/knowledge`、`GET/PUT/DELETE /api/workspace/default/knowledge/{kb}`、`POST .../document/upload`、`POST .../documents/vectorize`、`POST .../reembed` |
| 分段          | `GET .../document/{doc}/paragraph`、`GET/PATCH .../paragraph/{paragraph_id}`、`POST .../generate-questions`                                                                         |
| 检索与问答    | `POST .../hit_test`、`POST .../chat`、`GET /api/workspace/default/chat/record`                                                                                                      |
| 智能体        | `GET/POST /api/apps`、`GET/PATCH/DELETE /api/apps/{app}`、`POST /api/apps/{app}/chat`、`GET /api/apps/{app}/chat/records`、`GET/POST /api/app-folders`                              |
| 工具          | `GET/POST /api/tools`、`GET/PATCH/DELETE /api/tools/{id}`、`GET/POST /api/tool-folders`、`POST /api/tools/import`、`POST /api/tools/import-skills-zip`                              |
| 凭据          | `GET /api/credentials`、`PUT/DELETE /api/credentials/{provider}`（兼容旧版厂商级密钥；新版使用模型配置）                                                                            |

## 🔒 安全与隐私

- 默认仅监听 `127.0.0.1` 且不启用接口鉴权，适合本机 / 受信网络演示；暴露到非 loopback 网络前，请设置 `MEDIANKB_ADMIN_TOKEN` 并使用反向代理、TLS 与网络访问控制。
- API Key 只写入后端：数据库中以密文保存（主密钥来自 `MEDIANKB_CREDENTIAL_SECRET` 或自动生成的 `data/.credential.key`），接口只返回脱敏提示。`.gitignore` 已排除 `data/`、`.env`、`models/` 等敏感目录。
- 上传的文档内容与嵌入向量仅保存在本地 SQLite；本仓库的示例文档为合成内容，不含真实公司资料。
- 当前为单工作区、单管理员模型，没有多租户 / 细粒度权限 / 速率限制。

## ⚠️ 已知限制与 Roadmap

- **单进程 SQLite**：写入用进程内 `RLock` 串行化，适合演示和单机小规模；多实例部署需换 PostgreSQL 等数据库。
- **无 ANN 索引与重排模型**：稠密检索为全表向量点积，适合千级段落；混合模式使用 RRF 名次融合，重排（rerank）尚未接入。
- **上传格式**：仅支持 UTF-8 的 `.md` / `.markdown` / `.txt`；不解析 PDF / Word，也不保存原始文件。
- **模型调用范围**：9 类模型配置中只有 LLM 与 Embedding 实际执行；重排 / 语音 / 视觉 / 图像视频等目前仅登记配置。
- **工具与工作流**：工具模块目前只做登记与加密凭据管理，不发起 MCP / HTTP 调用；工作流画布可编辑保存，但节点执行引擎尚未接入。
- **部分占位功能**：高级智能体 / 导入智能体 / 模板中心、独立 FAQ 管理栏、自定义分词为占位；简单智能体、AI 关联问题生成与编辑已经可用。
- **后续方向**：PostgreSQL + pgvector / HNSW、rerank、工作流与工具运行时、更多模型协议与流式输出、权限与审计增强。

## 🤝 贡献

欢迎提交 Issue 或 Pull Request。提交前请：

1. 运行 `python -m unittest discover -s tests -v` 并确保测试通过；
2. 前端改动运行 `cd web && npm run build`；
3. 不要提交 `data/`、`*.db`、`.env`、密钥文件或任何真实文档 / 个人信息。

## 🙏 致谢

- 信息架构与交互设计参考了 Dify 的公开设计。
- 模型厂商品牌图标来自 **@lobehub/icons-static-svg 1.107.0**（MIT 许可；品牌标识归各自权利人所有，仅用于标识所配置的模型提供方）。详见 `web/src/assets/provider-icons/README.md`。
- 其余代码、界面与文档为本项目独立实现。
