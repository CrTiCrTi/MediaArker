# 技术架构与详细解决方案：MediaArker（轻量级跨平台影音重命名与归档工具）

> 本文档基于 [PRD.md](./PRD.md) 进行需求深度拆解，输出可直接指导编码落地的系统架构、核心算法、数据模型、API 契约、前端交互与跨平台部署方案。

---

## 1. 需求深度分析与核心难点拆解

### 1.1 场景与核心约束映射

| 维度 | 核心需求 | 架构约束 |
| :--- | :--- | :--- |
| **纯净无污染** | 绝不生成 `.nfo` / `.jpg` / `.mp3` 等刮削附件 | 仅执行目录/文件重命名、字幕转码对齐、文件移动/复制/硬链接；不引入任何媒体刮削写盘逻辑 |
| **安全优先** | 强制 Dry Run 预览、禁止静默覆盖、一键 Undo、断电不丢源 | 先生成不可变 `ExecutionPlan` 做全量冲突/长度/权限预检；所有变更落盘审计表；跨盘移动走临时文件 + 校验 + 原子提交 |
| **Jellyfin 原生兼容** | `.zh-Hans` / `.zh-Hant`（可选 `.default`）、防 Linux 255 字节截断、多季规范目录 | 严格采用 BCP 47 字幕标签；按 UTF-8 字节数而非字符数做协同截断；支持同番多季合并 |
| **双端一套代码** | Win11 本机/SMB + 绿联 NAS Docker（`amd64`/`arm64`） | 后端 FastAPI 托管前端静态构建产物（单端口 `8787`）；避免强依赖 C++ 编译扩展；处理 Win 长路径与 Linux `PUID/PGID` |

### 1.2 六大核心技术难点与破局方案

1. **难点一：TMDB 与 Bangumi 数据模型不对称**
   - **问题**：TMDB 将多季番剧聚合在同一个 `TV ID` 下（天然拥有第一季首播年份与 `Season 1/2/3` 结构）；而 Bangumi 每季/分割放送的下半季通常是独立的 `Subject ID`（如 Part 1 和 Part 2 为两个条目），且字幕组常按绝对集数（13~24）或独立编号（01~12）命名。
   - **破局**：设计统一的内部领域模型 `MediaMetadata`，支持三种元数据融合模式：
     - **TMDB 主导（默认）**：取总剧名、首季年份、标准季/集结构；当 TMDB 缺少中文单集名或搜索不到冷门日漫时，自动以 Bangumi 补齐。
     - **Bangumi 主导**：取 Bangumi 中文译名与单集名，并自动沿 Bangumi `前传` 关系链向上追溯首季年份（同时允许用户在工作台手动覆写「总剧年份」和「目标季号」）。
     - **精准纠偏**：支持直填 `TMDB ID` / `Bangumi ID`，并提供「批量改季号」与「集数偏移（如 `-12`）」实时重算预览。

2. **难点二：UTF-8 220 字节上限与“视频-字幕基名协同截断”**
   - **问题**：中文/日文在 UTF-8 下每字占 3 字节。若仅按视频文件名截断到 220 字节，那么关联字幕加上 `.zh-Hans.default.ass`（20 字节）后，比 `.mkv`（4 字节）多出 16 字节，极易突破 220~255 字节上限；若单独截断字幕，又会导致字幕基名与视频基名不一致，Jellyfin 无法挂载！
   - **破局**：**基名预算协同算法**。对同一集（视频 + 全部关联字幕）统一计算最大扩展后缀字节数 `max_suffix_bytes = max(len(ext_with_lang.encode('utf-8')))`，将公共基名预算定为 `budget = max_filename_bytes - max_suffix_bytes`。优先从末尾按 UTF-8 字符边界截断 `{episode_title}`，保护 `S01E01` 标识，保证视频与所有关联字幕共享完全一致的截断后基名。

3. **难点三：字幕组括号规范化不能误伤番剧本身标题**
   - **问题**：例如 `【我推的孩子】`、`[C] THE MONEY OF SOUL...` 的括号本身属于正式片名，不能在渲染最终文件名时被误当成字幕组清洗掉。
   - **破局**：职责严格分离——`【】 -> []` 的字幕组提取**仅作用于原文件名解析阶段**的头部 tag；而模板中的 `{title}` 来自元数据（或用户编辑），两者独立拼装。提取到的 `subgroup` 经标准化后统一按 `[{subgroup}]` 输出；若 `subgroup` 为空，AST 模板渲染器自动消除紧邻的 `[]` 与多余空格。

4. **难点四：BD 附带目录保护与非正片文件处理**
   - **问题**：BD 合集常在根目录或季目录下混杂 `CDs/`、`Scans/`、`Fonts/`、`Extras/`、`NCOP/`、`BDMV/` 等目录及散落的 `PV.mkv`/`Menu.mkv`/`README.txt`。既不能把花絮误识别为第 01 集，又不能在跨盘归档时把 `Fonts/` 和 `Extras/` 丢在源盘。
   - **破局**：扫描器将目录内条目明确分为 5 类：`MAIN_VIDEO`、`SUBTITLE`、`EXTRA_VIDEO`、`PROTECTED_DIR`、`OTHER_ATTACHMENT`。命中排除正则的子目录整体标记为 `PROTECTED_DIR`（停止向下扫描正片），但在执行重命名/跨盘迁移时生成 `MoveDirOp` 完整随行迁移；根目录的 `NCOP/PV/CM` 视频自动归入 `EXTRA_VIDEO`（默认跳过重命名，界面支持一键「移入 Extras」或「忽略」）。

5. **难点五：大小写不敏感文件系统与链式原地重命名冲突**
   - **问题**：Windows NTFS 与部分 SMB 挂载大小写不敏感，`season 1 -> Season 1` 直接判断目标存在会误报冲突；批量做集数偏移（如 `E02 -> E01` 且 `E03 -> E02`，或两集互换）时顺序执行会导致覆盖。
   - **破局**：引入 **两阶段安全重命名（Two-Phase Rename）**。检测路径冲突时结合 `os.path.samefile` 排除同一文件仅大小写变更的情况；对存在目标依赖链或循环的批次，先将冲突集合统一重命名为同目录下的临时名（`.__ma_tmp_<uuid>__`），再原子落位到最终目标名，彻底杜绝覆盖风险。

6. **难点六：跨盘大文件迁移的数据安全与多季智能合并**
   - **问题**：绿联 NAS 中 SSD -> HDD RAID 5 或 Win11 -> NAS SMB 动辄几十 GB，中途断电、网络抖动不能损毁源文件；新番第 2 季归档时目标 HDD 上已存在第 1 季主目录。
   - **破局**：采用 **五阶段原子安全移动状态机**（写入 `.mediaarker.tmp` -> 大小/Hash 校验 -> 原子 `os.replace` 提交 -> 保留 `mtime` -> 删除源文件），搭配 **多季合并策略**（目标主目录存在时按子目录/文件粒度增量合并，绝不覆盖已有季目录）。

---

## 2. 系统总体架构设计

### 2.1 分层架构图

```mermaid
flowchart TD
    subgraph Client["前端层 (Vue 3 + TypeScript + Tailwind CSS)"]
        UI_Work["工作台 (扫描 / 纠偏 / 字幕对齐 / Dry Run)"]
        UI_Task["任务队列中心 (SSE 实时进度)"]
        UI_Hist["历史与一键回滚 (Undo)"]
        UI_Set["系统设置 (API / 代理 / 模板 / 路径预设)"]
    end

    subgraph API["接口层 (FastAPI 单端口 8787)"]
        REST["RESTful API (/api/v1/*)"]
        SSE["SSE 事件流 (/api/v1/jobs/stream)"]
        Static["静态资源托管 (frontend/dist)"]
    end

    subgraph Core["核心业务引擎层 (Python 3.11+)"]
        Scanner["扫描与分类引擎 (Scanner)"]
        Parser["文件名解析流水线 (anitopy + guessit + Regex)"]
        Meta["双源元数据服务 (TMDB + Bangumi + 缓存)"]
        Sub["字幕引擎 (匹配 / 解压 / 简繁 / UTF-8转码)"]
        Renamer["模板渲染与 Dry Run 规划引擎"]
        Migrator["跨盘安全迁移与两阶段执行器"]
        Undo["审计与回滚引擎 (Undo Manager)"]
        JF["Jellyfin 联动通知器"]
    end

    subgraph Infra["基础设施与存储层"]
        SQLite[("SQLite (元数据缓存 / 批次审计 / 任务状态)")]
        YAML[("config.yaml (系统配置 / 模板预设)")]
        FS["跨平台文件系统抽象 (Win32 长路径 / POSIX / SMB)"]
        Net["异步网络客户端 (httpx + HTTP/SOCKS5 代理)"]
    end

    Client -->|"HTTP / SSE"| API
    REST --> Core
    SSE --> Migrator
    Scanner --> FS
    Parser --> Scanner
    Meta --> Net
    Meta --> SQLite
    Sub --> FS
    Renamer --> Meta
    Renamer --> Sub
    Migrator --> FS
    Migrator --> SQLite
    Migrator --> JF
    Undo --> SQLite
    Undo --> FS
    JF --> Net
    Core --> YAML
```

### 2.2 技术栈精确选型

| 层级 | 技术组件 | 选型理由与避坑考量 |
| :--- | :--- | :--- |
| **后端框架** | `Python 3.11+` + `FastAPI` + `Uvicorn` | 原生异步、OpenAPI 文档自动生成、支持 SSE 与静态文件单端口托管 |
| **配置与校验** | `Pydantic v2` + `PyYAML` | 强类型 Schema 校验，自动补齐缺失默认字段，配置变更即刻生效 |
| **数据库** | `SQLite`（WAL 模式）+ `aiosqlite` | 零部署成本，开启 WAL 模式支持任务进度写入与前端并发读取不锁库 |
| **网络请求** | `httpx[socks]` + `tenacity` | 原生异步，无缝支持 HTTP/HTTPS/SOCKS5 代理及指数退避重试 |
| **文件名解析** | `anitopy` + `guessit` + 自定义正则 | `anitopy` 专精日漫字幕组/集数，`guessit` 专精欧美剧/电影，互补覆盖全场景 |
| **字幕处理** | `charset-normalizer` + 纯 Python 简繁特征库 + `py7zr` + `zipfile` | 全部纯 Python 或有完善 manylinux/arm64 wheel，规避 ARM64 NAS 上 C++ 扩展编译失败问题 |
| **快速校验** | Python 内置 `hashlib`（头尾中采样 / 全量 SHA-256） | 零外部依赖，兼顾大文件速度与完整性校验 |
| **前端框架** | `Vue 3` + `TypeScript` + `Vite` + `Tailwind CSS` + `Pinia` | 轻量高效，组合式 API 适合复杂表格预览与拖拽交互，构建产物极小 |
| **图标与交互** | `lucide-vue-next` + `@vueuse/core` | 现代化极简风格，内置 SSE (`useEventSource`)、本地存储等实用 Hook |

### 2.3 代码仓库目录结构（Monorepo）

```text
MediaRenamer/
├── backend/
│   ├── app/
│   │   ├── main.py                  # FastAPI 入口、生命周期、静态资源挂载
│   │   ├── config.py                # Pydantic 配置模型与 config.yaml 读写
│   │   ├── db/
│   │   │   ├── database.py          # SQLite WAL 初始化与连接管理
│   │   │   └── migrations.py        # 轻量级 Schema 版本迁移
│   │   ├── api/                     # REST & SSE 路由层
│   │   │   ├── settings.py          # 配置读写、代理连通性测试、路径预设
│   │   │   ├── fs.py                # 目录树浏览、盘符/白名单枚举
│   │   │   ├── workspace.py         # 扫描、解析、元数据搜索、字幕对齐、Dry Run
│   │   │   ├── jobs.py              # 提交执行、任务列表、取消、SSE 进度流
│   │   │   └── history.py           # 批次历史、明细查看、一键 Undo
│   │   ├── core/
│   │   │   ├── path_utils.py        # 跨平台路径、Win \\?\ 长路径、samefile 判定
│   │   │   ├── scanner.py           # 目录递归扫描、BD 排除与资源分类
│   │   │   ├── parser.py            # anitopy + guessit + 自定义正则解析流水线
│   │   │   ├── metadata/
│   │   │   │   ├── base.py          # 统一 MediaMetadata 领域模型
│   │   │   │   ├── tmdb.py          # TMDB v3 异步客户端
│   │   │   │   ├── bangumi.py       # Bangumi v0 异步客户端
│   │   │   │   └── resolver.py      # 双源调度、缓存与置信度排序
│   │   │   ├── renamer/
│   │   │   │   ├── template.py      # 安全模板渲染与空值清理引擎
│   │   │   │   ├── sanitizer.py     # 非法字符映射、UTF-8 220B 协同截断
│   │   │   │   └── planner.py       # Dry Run 计划生成、冲突/告警检测
│   │   │   ├── subtitle/
│   │   │   │   ├── archive.py       # zip/7z 安全解压 (防 Zip Slip)
│   │   │   │   ├── matcher.py       # 视频-字幕关联与集号匹配算法
│   │   │   │   ├── detector.py      # 编码探测、简繁双级判定、UTF-8 无损转码
│   │   │   │   └── zh_dict.py       # 精选高频独有简/繁字符集合
│   │   │   ├── migrator/
│   │   │   │   ├── executor.py      # 两阶段原地重命名 + Safe Move 跨盘状态机
│   │   │   │   ├── merger.py        # 同番剧多季智能合并逻辑
│   │   │   │   └── job_manager.py   # 后台异步队列、线程池调度、SSE 广播
│   │   │   ├── undo.py              # 四类操作精准回滚引擎
│   │   │   └── jellyfin.py          # Jellyfin 媒体库刷新客户端
│   │   └── models/                  # API 请求/响应 Pydantic Schema
│   ├── tests/                       # 单元测试与真实目录样例夹具 (fixtures)
│   └── pyproject.toml
├── frontend/
│   ├── src/
│   │   ├── api/                     # Axios/Fetch 封装与类型定义
│   │   ├── stores/                  # Pinia 状态管理 (workspace, jobs, settings)
│   │   ├── views/
│   │   │   ├── WorkspaceView.vue    # 核心 4 步工作台
│   │   │   ├── JobsView.vue         # 后台迁移任务监控台
│   │   │   ├── HistoryView.vue      # 历史审计与一键回滚
│   │   │   └── SettingsView.vue     # 系统配置、模板管理、代理测试
│   │   └── components/              # 目录树、DryRun 对比树、字幕拖拽对齐器等
│   └── package.json
├── docker/
│   ├── Dockerfile                   # 多阶段多架构构建 (Node -> Python slim + gosu)
│   ├── entrypoint.sh                # PUID / PGID / TZ 权限映射脚本
│   └── docker-compose.yml           # 绿联 NAS 标准编排模板
├── scripts/
│   └── start_win.bat                # Windows 11 一键初始化与启动脚本
└── md/
    ├── PRD.md
    └── SOLUTION.md
```

---

## 3. 核心模块详细设计

### 3.1 跨平台文件系统抽象与安全边界（`path_utils.py`）

1. **Windows 长路径自动适配**：
   - 封装 `to_os_path(path: Path) -> str`：当 `os.name == "nt"` 且规范化绝对路径长度 ≥ 240 时，普通本地盘符路径自动转为 `\\?\F:\...`，UNC 路径（`\\NAS\Media\...`）自动转为 `\\?\UNC\NAS\Media\...`。
   - 对前端展示与 SQLite 持久化始终保持人类可读的标准路径（不存 `\\?\` 前缀）。
2. **路径浏览权限边界（Path Jail）**：
   - Docker 环境下读取环境变量 `ALLOWED_ROOTS`（如 `/ssd,/hdd`），若配置了白名单，`/api/v1/fs/list` 仅允许浏览白名单内的目录树，杜绝越权误操作容器系统目录。
   - Windows 环境下自动枚举本地及已映射 SMB 盘符（`A:\`~`Z:\`），过滤不可访问驱动器。
3. **跨文件系统判定**：
   - 优先比较源路径与目标父目录的 `st_dev`（Linux/POSIX）或盘符/UNC 根（Windows）。
   - 执行原子移动时始终捕获 `OSError`（`errno.EXDEV` 或 WinError 17），自动降级走跨盘安全流式复制，兼容 Docker 跨 bind mount 挂载。

### 3.2 智能扫描与文件名解析引擎（`scanner.py` & `parser.py`）

#### A. 目录扫描与资源分类规则
当用户选择一个或多个源目录（支持单部番剧目录、包含多部番剧的合集根目录、电影目录）时，扫描器执行以下分类：
- **命中 `exclude_folder_regex` 的子目录**：立即标记为 `PROTECTED_DIR`，**不再向下递归**，记录其相对于剧集根或季目录的相对路径（以便后续整目录随行迁移）。
- **视频文件**（`.mkv`, `.mp4`, `.avi`, `.mov`, `.m2ts`, `.ts`, `.wmv`, `.flv`, `.rmvb`）：
  - 若文件名命中特典正则（如 `(?i)\b(NCOP|NCED|PV|CM|Menu|Trailer|Preview|Teaser|IV|Interview)\b` 或 `SP\d*`），标注为 `EXTRA_VIDEO`（可一键勾选划为 `Season 0/Specials` 或移入 `Extras/` 或忽略）。
  - 其余标注为 `MAIN_VIDEO`。
- **外挂字幕**（`.ass`, `.ssa`, `.srt`, `.sup`, `.vtt`, `.sub`, `.idx`）：标注为 `SUBTITLE`。
- **其余伴随文件**（如压制组说明 `.txt`、字体 `.ttf`/`.otf`、校验 `.sfv`）：标注为 `OTHER_ATTACHMENT`（默认原地保留/跨盘随行，绝不静默删除）。

#### B. 三层文件名解析流水线

```mermaid
flowchart LR
    Input["原始路径 (目录名 + 季目录名 + 文件名)"] --> L1["L1: 预处理与自定义正则提取"]
    L1 -->|"提取字幕组 【】/[]、过滤分辨率与编码噪声"| L2["L2: 主解析器分流"]
    L2 -->|"动漫 / 含日漫特征"| Anitopy["anitopy 解析"]
    L2 -->|"欧美剧 / 电影"| Guessit["guessit 解析"]
    Anitopy --> L3["L3: 上下文融合与补齐"]
    Guessit --> L3
    L3 -->|"从父目录补季号 / 从根目录补番名与年份 / 解析 01v2、第01话"| Out["ParsedMediaItem"]
```

- **字幕组提取优先级**：
  1. 若用户配置了自定义字幕组正则，优先应用。
  2. 否则检测文件名起始位置是否存在 `[...]` 或 `【...】`（排除纯集数如 `[01]`、分辨率如 `[1080p]`、编码如 `[HEVC]`），提取并去除外侧括号保存为纯文本 `subgroup`。
- **季号推断优先级**：
  1. 文件名显式季号（`S02E01`, `Season 2`, `2nd Season`, `第二季`）
  2. 父目录名季号（`Season 2`, `S2`, `Specials`, `SP` -> `Season 0`）
  3. 默认归为 `Season 1`。
- **集号增强正则（兜底 `anitopy` 未识别的国产/日漫命名）**：
  - 支持：`S01E01`、`EP01`、`E01`、`第01话`/`第01集`/`第1話`、`- 01 [1080p]`、`[01v2]`、`01.mkv`、多集合集 `S01E01-E02`、小数集（总集篇 `12.5` 标记提示用户归入 Specials）。
- **媒体类型推断**：
  - 目录内有多个主视频文件、或解析出季号/集号 -> `TV/ANIME`；
  - 目录内仅 1 个主视频文件且无集号/季目录特征 -> `MOVIE`（前端支持用户一键切换类型）。

### 3.3 双源元数据适配与人工纠偏（`metadata/`）

#### A. 统一领域模型 `MediaMetadata`
```python
class EpisodeInfo(BaseModel):
    season: int
    episode: int
    title: str | None = None          # 按语言回退后的单集标题
    air_date: str | None = None

class MediaMetadata(BaseModel):
    source: Literal["tmdb", "bangumi"]
    source_id: str
    media_type: Literal["tv", "movie"]
    title: str                        # 首选语言标题 (如 zh-CN)
    original_title: str               # 原名 (日文/英文)
    year: int | None                  # 剧集取第一季首播年份；电影取上映年份
    overview: str | None = None       # 仅在前端搜索候选卡片展示，绝不写盘
    poster_url: str | None = None     # 仅前端内存预览缩略图，绝不下载落盘
    seasons: list[int] = []
    episodes: dict[tuple[int, int], EpisodeInfo] = {}
```

#### B. 双源调度与语言回退
- **TMDB 语言回退链**：配置如 `["zh-CN", "zh-TW", "ja", "en"]`，单次查询使用 `zh-CN` 并附带 `translations` 或按需回退，确保无简体译名时平滑降级到繁中/日文/英文。
- **Bangumi 多季首年追溯**：
  - 当选择 Bangumi 作为主数据源时，调用 `GET /v0/subjects/{id}/relations` 递归查找 `relation == "前传"` 的 TV 动画条目（最多追溯 6 层防环），自动取最早一季的开播年份作为总目录 `{year}`，避免第 2 季建出错误的新年份文件夹导致与第 1 季分裂。
- **元数据缓存**：所有搜索结果与详情存入 SQLite `metadata_cache` 表（TTL 默认 7 天，手动点“强制刷新”可绕过缓存），避免反复请求触发 API 限流。
- **人工纠偏能力**：
  - 关键词重搜（支持切换 `TMDB` / `Bangumi` 标签页）或直填 `ID` 锁定。
  - **批量季号修改（Bulk Season）**：勾选多集一键设为 `Season N` 或 `Specials (Season 0)`。
  - **集数偏移（Episode Offset）**：输入偏移量（如 `-12`、`+12`），实时将原集号 `13~24` 映射为 `S02E01~S02E12`，并自动重新拉取匹配对应单集标题。

### 3.4 自定义重命名引擎与 Dry Run 规划（`renamer/`）

#### A. 安全模板与空值清理算法
不使用危险的 `eval` 或脆弱的 `str.format` 直接拼接，而是实现**词法分段模板渲染器**：
1. 识别可选修饰包裹组，例如 `[{subgroup}]`、`({year})`、`- {episode_title}`。
2. 当某变量为空（如 `subgroup == ""` 或 `episode_title == ""`）时，自动丢弃该包裹组及其紧邻的冗余连接符，随后执行连续空格折叠与首尾空白/连字符修剪：
   - 模板：`[{subgroup}] {title} S{season:02d}E{episode:02d}`
   - 有字幕组 `UHA-WINGS&VCB-Studio` -> `[UHA-WINGS&VCB-Studio] 86-不存在的战区- S01E01`
   - 无字幕组 `""` -> `86-不存在的战区- S01E01`（无残留 `[] ` 和前导空格）。
3. 支持多套命名预设（Profile），并支持用户配置的「自定义正则替换规则链」（按优先级在渲染前后做清洗，如去掉多余版本标识）。

#### B. 跨平台字符清洗与 UTF-8 220 字节协同截断
- **非法字符映射表（`forbidden_char_mode: unicode`）**：
  - `:` -> `：`、`?` -> `？`、`*` -> `＊`、`"` -> `”`、`<` -> `＜`、`>` -> `＞`、`|` -> `｜`、`/` -> `／`、`\` -> `＼`
  - 额外清洗：移除 ASCII 控制字符（`0x00~0x1F`），去除末尾点 `.` 与空格，规避 Windows 保留名（如 `CON`、`AUX`）。
- **协同字节截断伪代码**：
```python
def truncate_utf8_bytes(text: str, max_bytes: int) -> str:
    encoded = text.encode("utf-8")
    if len(encoded) <= max_bytes:
        return text
    # 从 max_bytes 回退，直到遇到合法 UTF-8 字符边界
    cut = encoded[:max_bytes]
    while True:
        try:
            return cut.decode("utf-8").rstrip(" .-")
        except UnicodeDecodeError:
            cut = cut[:-1]

def build_safe_stem(parts, max_bytes: int, max_related_suffix_bytes: int) -> tuple[str, bool]:
    """
    优先级保留：SxxExx 编号 > 标题主体 > 字幕组 > 单集标题
    返回: (最终安全基名, 是否发生截断告警)
    """
    budget = max_bytes - max_related_suffix_bytes
    full_stem = render_stem(parts)
    if len(full_stem.encode("utf-8")) <= budget:
        return full_stem, False

    # 1. 优先截断 episode_title
    if parts.episode_title:
        without_ep = render_stem(parts.without("episode_title"))
        remain = budget - len(without_ep.encode("utf-8")) - 1
        if remain >= 6:
            ep_trunc = truncate_utf8_bytes(parts.episode_title, remain)
            return render_stem(parts.with_episode_title(ep_trunc)), True
        # 空间不足则直接省略 episode_title
        if len(without_ep.encode("utf-8")) <= budget:
            return without_ep, True
        parts = parts.without("episode_title")

    # 2. 仍超长则截断 title，绝不截断 SxxExx 锚点
    anchor = parts.episode_anchor  # e.g. " S01E01"
    prefix_budget = budget - len(anchor.encode("utf-8"))
    safe_prefix = truncate_utf8_bytes(render_prefix(parts), prefix_budget)
    return f"{safe_prefix}{anchor}", True
```

#### C. Dry Run 预检与冲突等级
执行任何写盘前，Planner 必须生成完整 `ExecutionPlan`，并执行 4 项静态预检：
- **ERROR（阻断执行，必须用户解决）**：
  - 批内两个不同源文件映射到同一个目标路径（批次内部冲突）。
  - 目标路径在磁盘上已存在且并非本次批处理的源文件之一（外部文件覆盖冲突）。
  - 目标磁盘权限不可写或剩余空间不足（跨盘模式校验 `shutil.disk_usage`）。
- **WARNING（高亮提醒，允许确认后执行）**：
  - 触发了 220 字节自动截断。
  - 存在未匹配到元数据的视频或未配对成功的孤立字幕。
  - 存在同集多条相同语言字幕已自动附加序号消歧。

### 3.5 外挂字幕智能对齐与清洗引擎（`subtitle/`）

#### A. 双模式配对流程
1. **随视频联动模式（同目录 / 同季目录）**：
   - 第一轮：基名剥离语言标签后精确匹配（如 `Show_01.sc.ass` 与 `Show_01.mkv` 剥离后均为 `Show_01`，置信度 100%）。
   - 第二轮：按解析出的 `(season, episode)` 匹配（兼容同目录下视频与字幕压制组名不同的情况）。
2. **独立乱字幕 / 压缩包导入模式**：
   - 支持指定散乱目录或上传/选中 `.zip` / `.7z` 压缩包。
   - **安全解压（防 Zip Slip）**：逐个校验归档内成员路径 `resolved_path.is_relative_to(temp_extract_dir)`，拒绝任何 `../` 越界成员；仅提取合法字幕扩展名文件。
   - 按集号自动配对目标季视频列表，输出配对草稿给前端「字幕对齐工作台」，用户可拖拽调整对应关系、一键删除多余的 SP/繁中条目、或批量应用集号偏移。

#### B. 两级简繁自动识别算法
```mermaid
flowchart TD
    Sub["待检测字幕文件"] --> CheckBin{"是否为二进制字幕<br/>(.sup / .sub / .idx)?"}
    CheckBin -->|"是"| FNameOnly["仅凭文件名正则判断简繁<br/>跳过编码探测与转码"]
    CheckBin -->|"否 (文本字幕)"| Decode["编码探测与解码<br/>(BOM -> UTF-8 -> GB18030/Big5/UTF-16)"]
    Decode --> FName["L1: 文件名边界正则匹配<br/>(sc/chs/gb/简 vs tc/cht/big5/繁)"]
    FName -->|"明确命中"| Tag["确定简/繁标签"]
    FName -->|"未命中或模糊"| Content["L2: 内容抽样特征识别"]
    Content --> Clean["剔除 ASS 样式头、{\\...} 特效标签、<br/>时间轴、注释及非 CJK 字符"]
    Clean --> Count["抽样前 200 行有效对白<br/>统计独有简体字 S 与独有繁体字 T"]
    Count -->|"S >= T * 1.5"| Hans["判定为简体 (.zh-Hans)"]
    Count -->|"T >= S * 1.5"| Hant["判定为繁体 (.zh-Hant)"]
    Count -->|"无法判定"| Unknown["标记为未知 (供用户在界面指定或保留原标签)"]
```

- **文件名词边界正则（防误判 `disc`/`school`/`scan`）**：
  - 简体：`(?i)(?:^|[\s._\-\[\]()【】&])(sc|chs|gb|zh[-_]?hans|zh[-_]?cn|simp|简体?|简中|简日|简英)(?:$|[\s._\-\[\]()【】&])`
  - 繁体：`(?i)(?:^|[\s._\-\[\]()【】&])(tc|cht|big5|zh[-_]?hant|zh[-_]?tw|zh[-_]?hk|trad|繁體?|繁体?|繁中|繁日|繁英)(?:$|[\s._\-\[\]()【】&])`
- **编码转码与无损备份**：
  - 仅当源编码不是 UTF-8（或含需清理的编码问题）且 `convert_to_utf8: true` 时转码输出 UTF-8（无 BOM，兼容所有 Linux/Jellyfin 渲染器，保留原换行符习惯或统一 LF）。
  - 执行前，将该字幕原始字节备份至 `<config_dir>/undo_backups/<batch_id>/<item_id>.bak`（可在配置中设定最多保留最近 30 批自动滚动清理），确保 Undo 时连编码也能 100% 还原。
- **同集多字幕命名冲突消歧**：
  - 简 + 繁同存：`S01E01.zh-Hans.ass` + `S01E01.zh-Hant.ass`（天然无冲突）。
  - 若配置了 `add_default_to_simplified: true`：简体输出 `S01E01.zh-Hans.default.ass`。
  - 若同集存在两条同语言字幕（如同时有简中与简日双语）：自动检测辅助语义词（如 `jpn`/`eng`/`双语`）或编号区分（如 `S01E01.zh-Hans.default.ass` 与 `S01E01.zh-Hans.2.ass`），并在预览页提示用户可一键剔除多余条目。

### 3.6 跨盘安全迁移与后台任务引擎（`migrator/`）

#### A. Safe Move 五阶段原子状态机

```mermaid
stateDiagram-v2
    [*] --> PENDING
    PENDING --> ATOMIC_MOVE: 同文件系统 (In-Place / Same-FS)
    PENDING --> COPYING: 跨文件系统 (SSD -> HDD / SMB)

    ATOMIC_MOVE --> COMPLETED: os.rename 成功

    COPYING --> VERIFYING: 流式写入 .mediaarker.tmp 完成
    COPYING --> FAILED: I/O 错误 / 用户取消 (清理 .tmp，保留源)

    VERIFYING --> COMMITTING: 大小或 Hash 校验通过
    VERIFYING --> FAILED: 校验不匹配 (删除 .tmp，绝不删源)

    COMMITTING --> CLEANING_SOURCE: os.replace(.tmp -> 目标) + 同步 mtime
    CLEANING_SOURCE --> COMPLETED: 删除源文件成功
    CLEANING_SOURCE --> COMPLETED_WITH_WARN: 删源失败 (目标完整，记告警)

    COMPLETED --> [*]
    FAILED --> [*]
```

- **流式复制细节**：
  - 读写块大小设为 `4 MiB`（对 NAS RAID 5 与 SMB 顺序读写最友好），每写完一个块更新内存进度指标（`bytes_copied`、滑动窗口瞬时速率 `MB/s`、ETA）并检查 `cancel_event`。
  - **校验模式（可配置）**：
    - `size`（默认，极速）：对比源与目标临时文件字节数。
    - `fast_hash`（推荐高安全平衡）：计算头 1MB + 中段 1MB + 尾 1MB + 文件大小的 SHA-256。
    - `full_hash`（极致安全）：流式复制时**边读边算源 SHA-256**（零额外读源盘开销），落盘后重读目标临时文件校验 SHA-256。

#### B. 同番剧多季智能合并策略（`merger.py`）
以 `SSD/葬送的芙莉莲 S2` 归档到 `HDD/动漫/`（已有 `葬送的芙莉莲 (2023)/Season 1`）为例：
1. 目标根路径计算为 `HDD/动漫/葬送的芙莉莲 (2023)`。
2. 检测到目录已存在且 `merge_existing_show_folder: true`：
   - **不报目录冲突**，自动切入合并模式。
   - 仅创建缺失的子目录（如 `Season 2`）。
   - 对每个正片、字幕、BD 保护子目录内的文件逐一检查目标路径是否已存在：
     - 不存在 -> 正常迁入。
     - 已存在（例如两个季都包含同名 `Extras/Credits.txt` 或误把 S1 重传了一遍）-> Dry Run 中标红冲突，由用户决定「跳过」或「单独改名」，绝不静默覆盖 `Season 1` 数据。
3. 迁移完成后，自底向上检查源目录：仅移除已完全清空的目录（若用户忽略了某些文件，保留源目录及被忽略文件）。

#### C. 后台异步队列与 SSE 实时推送（`job_manager.py`）
- 使用单工作队列（串行执行跨盘重 I/O 任务，避免多个几十 GB 任务同时读写把 HDD RAID 5 磁头打爆导致掉速；同一任务内的纯元数据/原地重命名毫秒级完成）。
- 文件复制/哈希计算运行在独立 `ThreadPoolExecutor(max_workers=2)` 中，通过 `loop.call_soon_threadsafe` 推送进度事件给所有订阅了 `/api/v1/jobs/stream` 的 SSE 客户端。
- 浏览器关闭或刷新后，后台任务照常执行，重新打开页面即可从 `/api/v1/jobs` 与 SSE 恢复实时进度展示。
- **意外重启恢复**：服务启动时扫描 SQLite 中状态为 `RUNNING` 的任务，自动标记为 `INTERRUPTED`，并清理未提交的 `.mediaarker.tmp` 残留文件，支持用户一键「续跑剩余文件」。

### 3.7 审计与一键回滚引擎（`undo.py`）

每次执行（无论原地重命名还是迁移）都会生成一个唯一的 `batch_id`，按操作类型采用不同回滚策略：

| 原始操作类型 | Undo 回滚行为 | 边界与安全检查 |
| :--- | :--- | :--- |
| **原地重命名（`RENAME`）** | 按执行逆序（先文件，后清理新建空目录，再还原目录名）执行两阶段安全重命名 | 检查当前目标文件仍在且原路径未被新文件占用；若字幕做过 UTF-8 转码，同时从 `undo_backups` 恢复原始字节 |
| **跨盘安全移动（`SAFE_MOVE`）** | 提交一个反向异步任务（走 Safe Move 状态机将文件迁回原路径，并在确认后删除归档端文件与新建空目录） | 前端弹窗明确提示“涉及跨盘回迁，将在后台队列安全执行”，同样走先校验后删策略 |
| **复制 / 硬链接（`COPY` / `HARDLINK`）** | 验证源文件依然存在且大小一致后，仅删除新生成的副本/硬链接及空目录 | 若源文件已被用户手动删除，拒绝删除副本并报错保护数据 |

### 3.8 Jellyfin 联动模块（`jellyfin.py`）
- 任务成功完成（无 Error）后，若 `jellyfin.enabled == true`：
  - 优先调用 `POST {url}/Library/Media/Updated`（传入变更的目录路径列表，触发 Jellyfin 增量局部扫描，几乎零开销）。
  - 若局部通知失败或用户点击“全库刷新”，回退调用 `POST {url}/Library/Refresh`。
  - 认证头使用标准 `X-Emby-Token: {api_key}`，超时设为 10 秒，失败仅记录为任务通知警告，不影响已完成的文件状态。

---

## 4. 数据库设计与配置文件规范

### 4.1 SQLite 数据模型（ER 图）

```mermaid
erDiagram
    task_batches ||--o{ task_items : "contains"
    task_batches ||--o{ subtitle_backups : "stores"

    task_batches {
        string batch_id PK
        string mode "rename | safe_move | copy | hardlink | undo"
        string status "pending | running | completed | partial_failed | failed | cancelled | undone | interrupted"
        string summary_title "展示标题 (如 葬送的芙莉莲 S2)"
        int total_files
        int completed_files
        int total_bytes
        int processed_bytes
        string plan_json "完整执行计划快照"
        datetime created_at
        datetime finished_at
    }

    task_items {
        int id PK
        string batch_id FK
        string item_type "video | subtitle | protected_dir_file | attachment | mkdir"
        string action "rename | safe_move | copy | hardlink | transcode_subtitle"
        string src_path
        string dst_path
        int file_size
        string checksum "可选校验值"
        string status "pending | copying | verifying | completed | skipped | failed | undone"
        string error_message
        int seq_order "执行顺序 (Undo 按此逆序)"
    }

    subtitle_backups {
        int id PK
        string batch_id FK
        int task_item_id FK
        string original_encoding
        string backup_rel_path "相对 undo_backups 的路径"
        datetime created_at
    }

    metadata_cache {
        string cache_key PK "source:type:id_or_query:lang"
        string source "tmdb | bangumi"
        string payload_json
        datetime updated_at
        datetime expires_at
    }
```

### 4.2 配置文件规范（`config.yaml`）

完全兼容 PRD 第 6 节的字段，并补充路径预设、多命名 Profile 与自定义正则规则：

```yaml
network:
  proxy: "http://127.0.0.1:7890"   # 支持 http://, https://, socks5://，留空直连
  timeout: 15

metadata:
  tmdb_api_key: ""
  bangumi_token: ""
  preferred_language: "zh-CN"
  language_fallback: ["zh-CN", "zh-TW", "ja", "en"]
  anime_source_priority: ["tmdb", "bangumi"]
  cache_ttl_days: 7

paths:
  # 常用源目录与归档目标预设，工作台一键切换
  presets:
    - name: "SSD 追番目录"
      path: "/ssd"
      role: "source"
    - name: "HDD 动漫归档"
      path: "/hdd/Anime"
      role: "target"
    - name: "HDD 电影归档"
      path: "/hdd/Movies"
      role: "target"
    - name: "HDD 剧集归档"
      path: "/hdd/TV"
      role: "target"

renamer:
  active_profile: "default"
  profiles:
    default:
      label: "标准无集标题（默认）"
      tv_folder_template: "{title} ({year})"
      season_folder_template: "Season {season}"
      specials_folder_name: "Specials"
      episode_filename_template: "[{subgroup}] {title} S{season:02d}E{episode:02d}"
      movie_folder_template: "{title} ({year})"
      movie_filename_template: "{title} ({year})"
    with_ep_title:
      label: "带单集标题"
      tv_folder_template: "{title} ({year})"
      season_folder_template: "Season {season}"
      specials_folder_name: "Specials"
      episode_filename_template: "[{subgroup}] {title} S{season:02d}E{episode:02d} - {episode_title}"
      movie_folder_template: "{title} ({year})"
      movie_filename_template: "{title} ({year})"
  normalize_brackets: true
  max_filename_bytes: 220
  forbidden_char_mode: "unicode"    # unicode | space | remove
  exclude_folder_regex: "(?i)^(CDs?|Scans?|Fonts?|Menus?|Extras?|Bonus|SPs?|NCOP.*|NCED.*|PV.*|CM.*|Trailers?|Booklets?|OST|BDMV)$"
  custom_regex_rules: []            # [{name, scope: subgroup|title|filename, pattern, replacement, enabled}]

subtitle:
  simplified_suffix: ".zh-Hans"
  traditional_suffix: ".zh-Hant"
  add_default_to_simplified: false
  convert_to_utf8: true
  keep_languages: ["zh-Hans", "zh-Hant"]
  keep_undo_backups_batches: 30

migration:
  verify_mode: "size"               # size | fast_hash | full_hash
  merge_existing_show_folder: true
  clean_empty_source_dirs: true
  ignore_junk_when_cleaning: [".DS_Store", "Thumbs.db", "desktop.ini"]

jellyfin:
  enabled: false
  url: ""
  api_key: ""
  auto_refresh_after_job: true
```

---

## 5. 前后端 API 契约与界面交互设计

### 5.1 核心 REST & SSE API 契约

| 模块 | 方法与路径 | 说明 |
| :--- | :--- | :--- |
| **系统设置** | `GET /api/v1/settings` / `PUT /api/v1/settings` | 获取/保存配置（敏感 Token 返回脱敏掩码，未改动时不覆盖原值） |
| | `POST /api/v1/settings/test-connection` | 分别测试 TMDB、Bangumi（走配置的代理）与 Jellyfin 连通性及延迟 |
| **文件系统** | `GET /api/v1/fs/roots` | 获取可用根目录（Win 盘符 / Docker 白名单 / 路径预设） |
| | `GET /api/v1/fs/list?path=...` | 列出指定目录下的子目录与媒体文件统计（支持懒加载目录树） |
| **工作台** | `POST /api/v1/workspace/scan` | 扫描选中目录，返回资源分类、解析结果及自动推荐的最佳元数据 |
| | `GET /api/v1/metadata/search` | 人工搜索 TMDB / Bangumi（支持关键词或直接输入 ID） |
| | `GET /api/v1/metadata/detail` | 拉取选定条目的完整分季与单集标题列表 |
| | `POST /api/v1/subtitle/import` | 导入独立字幕目录或上传/指定 `.zip`/`.7z` 压缩包，返回自动配对草稿 |
| | `POST /api/v1/workspace/preview` | 根据当前元数据、季号/偏移、模板、字幕配对与迁移模式，生成完整 **Dry Run 计划与冲突检查报告** |
| **任务队列** | `POST /api/v1/jobs/execute` | 提交已确认的 Dry Run 计划进入后台执行队列，返回 `batch_id` |
| | `GET /api/v1/jobs` / `GET /api/v1/jobs/{batch_id}` | 查询任务列表及单任务明细 |
| | `POST /api/v1/jobs/{batch_id}/cancel` | 安全取消正在运行的迁移任务（当前文件不删源并清理 `.tmp`） |
| | `POST /api/v1/jobs/{batch_id}/retry` | 仅续跑失败或中断的剩余文件 |
| | `GET /api/v1/jobs/stream` | **SSE 实时流**：推送任务进度百分比、当前文件名、瞬时速率（MB/s）、ETA、状态变化 |
| **历史回滚** | `GET /api/v1/history` | 分页获取历史批处理记录 |
| | `POST /api/v1/history/{batch_id}/undo-preview` | 预览回滚路径与潜在冲突（Undo 同样支持先看后撤） |
| | `POST /api/v1/history/{batch_id}/undo` | 执行一键回滚 |

### 5.2 前端界面与核心工作流设计

采用极简清爽的左侧导航 + 主工作区布局（暗黑/明亮主题自适应），包含 4 个一级页面：

1. **整理工作台（Workspace — 4 步渐进式流）**：
   - **Step 1 选择目录与操作模式**：左侧快捷切换路径预设（如 `SSD 追番` / `F:\_Anime`），勾选一个或多个待整理目录；右侧选择操作模式（`原地重命名` / `安全移动归档` / `仅复制` / `硬链接`）与目标归档目录。
   - **Step 2 元数据锁定与剧集微调**：
     - 顶部展示识别到的剧集卡片（剧名、首播年、来源徽章 TMDB/Bangumi），点击「换一个 / 搜 ID」打开搜索弹窗快速切换。
     - 工具栏提供一键「批量改季号」、「集数偏移（+/- N）」、「切换命名 Profile」、「按集过滤」。
     - 列表内清晰标示正片视频、BD 保护目录（绿色盾牌徽章 `随行保护`）和花絮视频（提供快捷操作按钮：`忽略` / `移入 Extras` / `作为 Specials`）。
   - **Step 3 外挂字幕对齐（按需展开）**：
     - 自动展示已随视频绑定的同目录字幕、探测到的原编码（如 `GB18030 -> UTF-8`）及简繁标签（`.zh-Hans` / `.zh-Hant`）。
     - 提供「导入外部字幕目录 / 压缩包」入口，支持拖拽调整字幕与集数的对应行、手动切换简/繁标签、勾选 `.default` 或一键「仅留简体」。
   - **Step 4 Dry Run 预览与执行**：
     - 树状 + Diff 对比表格展示：`原相对路径` -> `目标相对路径`、`动作徽章`（重命名 / 跨盘移动 / UTF-8 转码 / 目录合并 / BD 随行）、`状态检查`。
     - 顶部汇总告警条（冲突数、截断数、总迁移体积与目标盘剩余空间）。存在红色冲突时「开始执行」按钮禁用，需用户解决后方可放行。
2. **后台任务中心（Jobs）**：实时进度条、传输速率曲线/数值、当前处理文件、暂停/取消与失败续跑。
3. **历史与回滚（History & Undo）**：按时间倒序展示 `Batch ID`、处理摘要、展开查看前后路径对照表，提供「预览回滚」与「一键撤销」。
4. **系统设置（Settings）**：API Key 与代理配置（带实时测速连通按钮）、路径预设管理、命名 Profile 编辑器（带实时示例预览框）、自定义正则规则表、字幕与迁移安全选项、Jellyfin 联动配置。

---

## 6. 跨平台与 Docker 部署方案

### 6.1 Windows 11 部署方案

- 提供根目录 `scripts/start_win.bat`：
  1. 检测本机 Python 3.11+ 环境。
  2. 首次运行自动创建 `.venv` 并安装依赖（支持指定国内镜像源），前端静态资源预构建随包发布或自动构建。
  3. 自动以 `--host 127.0.0.1 --port 8787` 启动 Uvicorn，并自动拉起系统默认浏览器打开 `http://127.0.0.1:8787`。
  4. 启动日志提示长路径支持状态，代码层已默认启用 `\\?\` 透明封装，直接支持访问本地盘符与已映射的 NAS SMB 网络驱动器（如 `Z:\Media`）。

### 6.2 绿联 NAS Docker 多架构方案

#### 多阶段 `Dockerfile` 核心要点
- **Stage 1 (`node:20-alpine`)**：构建 Vue 3 前端生成 `frontend/dist`。
- **Stage 2 (`python:3.11-slim`)**：
  - 安装 `gosu`（用于安全降权执行 `PUID`/`PGID`）与 `tzdata`。
  - 安装后端 Python 依赖（无 C++ 编译工具链残留，镜像体积控制在 ~220MB 以内）。
  - 拷贝后端源码与 Stage 1 的 `dist` 目录至 `/app/static`。
  - 通过 `docker buildx build --platform linux/amd64,linux/arm64` 构建双架构镜像。
- **`entrypoint.sh`**：
  - 读取 `PUID`（默认 1000）、`PGID`（默认 1000）、`UMASK`（默认 022），动态创建/修改容器内 `mediaarker` 用户组，修正 `/app/config` 属主后以 `exec gosu mediaarker uvicorn ...` 启动，彻底杜绝迁移到绿联 NAS 后的权限归属问题。

#### 绿联 NAS `docker-compose.yml` 示例
```yaml
services:
  mediaarker:
    image: mediaarker:latest
    container_name: mediaarker
    restart: unless-stopped
    ports:
      - "8787:8787"
    environment:
      - PUID=1000
      - PGID=1000
      - TZ=Asia/Shanghai
      - UMASK=022
      - ALLOWED_ROOTS=/ssd,/hdd
    volumes:
      - ./config:/app/config          # config.yaml、mediaarker.db 与字幕 Undo 备份
      - /volume1/SSD_Anime:/ssd       # SSD 单盘（当季新番源目录）
      - /volume2/Media:/hdd           # HDD RAID 5（冷归档目标目录）
    healthcheck:
      test: ["CMD", "python", "-c", "import urllib.request; urllib.request.urlopen('http://127.0.0.1:8787/api/v1/health')"]
      interval: 30s
      timeout: 5s
      retries: 3
```

---

## 7. 分阶段研发落地与测试验证矩阵

严格对齐 PRD 的 4 个 Milestone，每一阶段均包含明确的交付标准与自动化测试用例：

### Milestone 1：核心引擎 MVP（后端骨架 + 解析 + 双源元数据 + 重命名 + Undo）
- **交付物**：
  - FastAPI + SQLite (WAL) + `config.yaml` 读写骨架。
  - `path_utils`（Win 长路径 & 路径安全）、`scanner`（BD 排除与资源分类）、`parser`（`anitopy` + `guessit` + 自定义正则）。
  - `TMDB` & `Bangumi` 异步客户端（支持 HTTP/SOCKS5 代理、语言回退、Bangumi 前传首年追溯、SQLite 缓存）。
  - `renamer` 模板引擎（空值清理、非法字符映射、220 字节 UTF-8 协同截断）、Dry Run 计划生成、两阶段原地重命名与 Undo 回滚。
- **验收测试矩阵**：
  - 含 `【字幕组】`、`[VCB-Studio]`、无字幕组、`【我推的孩子】` 标题括号保留测试。
  - 超长中文番名 + 超长单集标题触发 220 字节截断，验证不劈裂 UTF-8 字符且完整保留 `S01E01`。
  - 链式集数偏移（`02->01`, `03->02`）与仅大小写变更（`season 1 -> Season 1`）无覆盖测试。
  - 原地重命名执行后一键 Undo，目录树与文件名 100% 还原。

### Milestone 2：外挂字幕智能对齐与清洗引擎
- **交付物**：
  - 同目录自动关联（基名匹配 + 集号匹配）与独立目录 / `.zip` / `.7z` 安全解压导入。
  - 两级简繁识别（词边界正则 + ASS/SRT 去标签正文抽样）、编码探测与 UTF-8 无损转码（含原始字节 Undo 备份）。
  - `.zh-Hans` / `.zh-Hant` / `.default` 规范输出、同集多字幕防冲突、二进制 `.sup` 跳过转码保护。
- **验收测试矩阵**：
  - `GBK`/`GB18030`/`Big5`/`UTF-16` 字幕自动转为 UTF-8，且 Undo 后原编码字节完全复原。
  - 无语言标识的纯数字命名字幕（`01.ass`）通过内容准确区分简/繁。
  - 含 `disc`/`school` 字样的文件名不误判为 `sc`（简体）。
  - 含 `../evil.ass` 的恶意压缩包被 Zip Slip 校验拦截。

### Milestone 3：Vue 3 Web UI 与交互打磨
- **交付物**：
  - 完成 4 大核心页面（工作台 4 步流、任务中心、历史回滚页、设置页）。
  - 人工纠偏交互（搜索切换、直填 ID、批量改季号、集数偏移、花絮标记、字幕拖拽配对）。
  - Dry Run 差异对比树与冲突高亮阻断交互；前端静态打包集成至 FastAPI 单端口托管。
- **验收测试矩阵**：
  - 端到端完整走通“浏览目录 -> 搜元数据 -> 调整偏移与字幕 -> Dry Run 确认 -> 执行 -> 历史回滚”。
  - 设置页配置代理后实测 TMDB / Bangumi 连通性提示准确。

### Milestone 4：跨盘安全迁移引擎 + Jellyfin 联动 + 双端封装
- **交付物**：
  - 异步任务队列 + 线程池 + SSE 实时进度/速率推送。
  - Safe Move 五阶段状态机（`.tmp` 流式复制 + 大小/Hash 校验 + 原子提交 + 删源 + 异常重启恢复）。
  - 多季番剧智能合并、BD 保护目录完整随行、跨盘回迁 Undo、Jellyfin 增量/全库刷新。
  - Windows `start_win.bat` 与多架构 `Dockerfile` / `docker-compose.yml`（含 `PUID`/`PGID`）。
- **验收测试矩阵**：
  - 模拟跨盘复制中途强制取消/异常抛出：验证目标 `.tmp` 被清理且源文件完好无损。
  - 模拟《葬送的芙莉莲 Season 2》归档至已存在 `Season 1` 的目录：验证平滑合并，不破坏 `Season 1`，且 `CDs`/`Fonts`/`Extras` 随行迁移完整。
  - 在 Windows 11 本地/SMB 与 Linux Docker 容器环境下完成双端实机验收。
