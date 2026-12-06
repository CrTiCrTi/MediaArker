# 项目需求文档（PRD）：轻量级跨平台影音重命名与归档工具（MediaArker）

## 1. 项目背景与痛点

### 1.1 使用场景与基础设施
- **PC 端（Windows 11）**：本地硬盘存有大量历史积累的日本动漫（含多季番、BD 合集、BD 花絮、命名混乱的外挂字幕）、电影和电视剧，需要先完成规范整理和改名，再迁移至 NAS。
- **NAS 端（绿联 NAS + Docker）**：
  - 已部署 `qBittorrent` + `ani-rss` 用于追更当季新番（不使用 `ani-rss` 的完结自动迁移）。
  - **存储分层**：
    - **SSD 单盘**：存放当季追更中的新番（热数据）。
    - **HDD RAID 5**：存放已看完/整理好的动漫、电影、电视剧（冷归档）。
  - **媒体服务器**：**Jellyfin**。
  - **核心归档动作**：新番完结后，用户手动触发将 SSD 上的番剧归档迁移至 HDD RAID 5，同时支持后续新下载的电影/电视剧/老番在 NAS 上直接改名归档。

### 1.2 现有工具痛点（本项目明确规避的反模式）
1. **tinyMediaManager (TMM)**：过于臃肿，会生成大量不需要的本地杂文件（`.nfo`、`-thumb.jpg`、`theme.mp3` 等）；字幕语言按严格 ISO 639 强制转换，导致 `.sc`/`.chs` 变成撒丁语 `.srd`、`.zh-Hans` 被洗成 `.zho`；自定义正则配置繁琐。
2. **MoviePilot**：强绑定 PT 生态（用户不使用 PT，不希望大量上传导致运营商限速），仅做本地改名整理过重。
3. **单一开源小工具**（`nuthx/bangumi-renamer`、`Nriver/Episode-ReName`、`nuthx/subtitle-renamer` 等）：功能割裂，需要在多个工具间反复拖拽切换，且缺乏跨盘安全迁移能力。

---

## 2. 核心设计原则与非目标（Non-Goals）

### 2.1 设计原则
- **纯粹干净（Zero Clutter）**：只做**文本信息查询、文件/目录重命名、字幕对齐转码、文件迁移**，**绝对不生成** `.nfo`、海报图片、缩略图、主题曲 `theme.mp3` 等任何额外元数据文件。
- **安全第一（Safety First）**：所有重命名与迁移操作**必须先预览（Dry Run）后执行**；支持**操作日志记录与一键撤销（Undo）**；跨盘迁移采用「复制 -> 校验 -> 确认后删除源」机制防止数据损坏。
- **原生适配 Jellyfin**：外挂字幕规范支持 BCP 47 简繁代码（`.zh-Hans` / `.zh-Hant`，可选 `.default`），避免文件名超出 Linux 255 字节上限。
- **跨平台一套代码**：同时无缝运行于 **Windows 11** 与 **Linux Docker（绿联 NAS）**。

### 2.2 明确不做的事情（Non-Goals）
- 不内置 BT/PT 下载、不做 RSS 追番订阅（由现有 `ani-rss` + `qBittorrent` 负责）。
- 不做视频转码、不做海报墙播放（由 `Jellyfin` 负责）。
- 不写入任何 `.nfo` / `.jpg` / `.mp3` 刮削附件。

---

## 3. 架构方案与开源参考

### 3.1 架构决策：统一架构参考重写（而非脆弱的 CLI 拼装）
采用 **B/S 轻量架构（前后端一体）**：
- **后端**：**Python 3.11+ (FastAPI)**
  - 理由：跨平台文件处理成熟，代理与异步 HTTP 支持完善（`httpx`），文件名解析、字幕编码探测与简繁识别生态最全。
- **前端**：**Vue 3 + TypeScript + Tailwind CSS**（构建为静态资源由 FastAPI 直接托管，单端口访问）。
- **数据库/存储**：**SQLite**（存储操作历史用于 Undo、元数据缓存）+ **YAML/JSON 配置文件**（存储 API Key、代理、命名模板、排除规则）。
- **交付形态**：
  - **Windows 11**：一键启动脚本（或打包便携包），本地浏览器访问 `http://127.0.0.1:8787`。
  - **绿联 NAS**：标准 `Dockerfile` + `docker-compose.yml`，浏览器访问 `http://<NAS-IP>:8787`。

### 3.2 核心参考的开源项目与能力借鉴
1. `Nriver/Episode-ReName`：参考其日漫/剧集集数解析正则与防覆盖保护思路。
2. `nuthx/bangumi-renamer`：参考其对接 Bangumi API 识别多季番剧与合集目录的思路。
3. `nuthx/subtitle-renamer`：参考其外挂字幕与视频集数匹配、简繁自动识别、压缩包直拖解压、UTF-8 自动转码的交互体验。
4. `RuochenLyu/bangumi-renamer`：参考其预览（Dry Run）与一键撤销（Undo）清单机制。
5. Python 成熟解析库参考：`anitopy`（日漫文件名解析，提取字幕组/片名/集数/分辨率）、`guessit`（电影/美剧解析）、`charset-normalizer`（字幕编码识别）、`opencc` 或简繁特征库（简繁识别）。

---

## 4. 目标命名规范示例

### 4.1 动漫 / 电视剧（默认模板）

    86-不存在的战区- (2021)
    └── Season 1
        ├── [UHA-WINGS&VCB-Studio] 86-不存在的战区- S01E01.mkv
        ├── [UHA-WINGS&VCB-Studio] 86-不存在的战区- S01E01.zh-Hans.ass
        ├── [UHA-WINGS&VCB-Studio] 86-不存在的战区- S01E02.mkv
        └── [UHA-WINGS&VCB-Studio] 86-不存在的战区- S01E02.zh-Hans.ass

- **字幕组括号规范化**：原文件开头的 `[...]` 或 `【...】` 均自动提取并统一输出为英文方括号 `[...]`；若原文件无字幕组前缀，则自动省略前缀且不产生多余前导空格。
- **多季番年份**：总目录年份取第一季首播年份；支持 `Season 0` 或 `Specials` 可配置。
- **单集标题（可选变量）**：模板支持 `{episode_title}`，用户可自由决定是否在文件名末尾追加单集标题。

### 4.2 电影（默认模板）

    铃芽之旅 (2022)
    ├── 铃芽之旅 (2022).mkv
    └── 铃芽之旅 (2022).zh-Hans.ass

*(同样支持用户在模板中按需加入 `[{subgroup}]` 等变量。)*

---

## 5. 功能模块详细需求

### 5.1 系统配置模块（Settings）
1. **数据源 API 配置**：
   - **TMDB**：配置 API Key / Access Token，首选语言（默认 `zh-CN`，支持回退策略如 `zh-CN -> zh-TW -> ja -> en`）。
   - **Bangumi**：配置 Access Token（可选，提高限额），支持在识别日漫时选择优先级（如「TMDB 为主、Bangumi 补充/备选」或「Bangumi 优先」）。
2. **网络代理配置**：
   - 支持配置 **HTTP / HTTPS / SOCKS5 代理**（如 `http://127.0.0.1:7890` 或局域网代理）。
   - 提供「测试连接」按钮，分别验证 TMDB 和 Bangumi 连通性。
3. **路径预设管理**：
   - 支持预设常用源路径与归档目标路径（例如 NAS 上配置：`SSD 追番目录` -> `HDD 动漫归档` / `HDD 电影归档` / `HDD 剧集归档`）。
4. **Jellyfin 联动（可选）**：
   - 配置 Jellyfin URL 与 API Key，迁移/改名完成后可一键（或自动）触发对应媒体库刷新。

### 5.2 智能扫描与识别模块（Scanner & Parser）
1. **目录浏览与选择**：
   - Web 界面内置本地/容器目录树选择器，支持单选或多选番剧/电影/电视剧目录进行任务队列处理。
2. **BD 附带资源保护（Exclude Rules）**：
   - 内置默认正则排除列表（用户可在界面自定义编辑）：
     `(?i)^(CDs?|Scans?|Fonts?|Menus?|Extras?|Bonus|SPs?|NCOP.*|NCED.*|PV.*|CM.*|Trailers?|Booklets?|OST|BDMV)$`
   - 被排除的子目录**不参与正片集数扫描与改名**，但在目录重命名和跨盘迁移时**完整保留并随主目录一同移动**。
3. **自动文件名解析**：
   - 结合 `anitopy` + 自定义正则规则，自动从原文件夹名和文件名中提取：
     - 媒体类型推断（动漫/剧集 vs 电影）
     - 候选标题（中文/日文/罗马音/英文）
     - 字幕组名（兼容 `[...]` 与 `【...】`）
     - 季号（优先从子目录如 `Season 2`/`S2` 或文件名 `S02` 推断，支持多季识别）
     - 集号（兼容 `S01E01`、`- 01`、`[01]`、`第01话`、`EP01`、`01v2` 等日漫常见格式）
4. **元数据自动匹配与人工介入**：
   - 自动调用 TMDB / Bangumi 搜索匹配，展示置信度最高的候选结果。
   - **人工纠偏能力（关键）**：
     - 支持在界面手动输入关键词重新搜索 TMDB / Bangumi，或直接粘贴 TMDB ID / Bangumi ID 精准锁定。
     - 支持**批量修改季号（Bulk Edit Season）**与**集数偏移（Episode Offset，如将 13~24 集映射为 S02E01~S02E12）**，解决 TMDB 分季与日漫字幕组编号不一致的问题。
     - 支持手动排除误扫进来的单个花絮视频（一键标记为「忽略」或「移入 Extras」）。

### 5.3 自定义重命名引擎（Renamer Engine）
1. **模板变量系统**：
   - 剧集/动漫支持变量：`{title}`、`{original_title}`、`{year}`、`{season}`、`{season:02d}`、`{episode}`、`{episode:02d}`、`{episode_title}`、`{subgroup}`、`{ext}`。
   - 电影支持变量：`{title}`、`{original_title}`、`{year}`、`{subgroup}`、`{ext}`。
2. **自定义正则提取与替换规则**：
   - 支持用户自定义正则规则用于「字幕组提取」「文件名清洗」「前缀/后缀替换」。
   - 支持创建多套命名预设（Profile），例如「标准无集标题（默认）」「带单集标题」「超长番名精简版」。
3. **跨平台文件系统安全处理**：
   - **非法字符处理**：Windows/Linux 禁用字符（`\/:*?"<>|`）支持配置替换为全角/Unicode 字符（如 `：`、`？`）或空格/下划线。
   - **文件名长度保护（UTF-8 字节感知）**：可配置最大字节数上限（默认 220 字节，预留扩展名空间，彻底防止 Linux/NAS 255 字节报错），超长时优先截断末尾的 `{episode_title}`，绝不破坏 `S01E01` 和扩展名。
   - **空值与空格清理**：某变量为空时自动清理相邻多余分隔符与首尾空格（如无字幕组时不出现 `[] `）。

### 5.4 外挂字幕智能对齐与清洗模块（Subtitle Engine）
1. **自动绑定与独立对齐双模式**：
   - **随视频联动**：已在同目录且能通过集号或前缀关联的外挂字幕（`.ass` / `.ssa` / `.srt` / `.sup`），重命名视频时自动同步改名。
   - **独立乱字幕整理**：支持指定一个散乱的字幕目录或 `.zip`/`.7z` 字幕压缩包，自动解压并按集号与目标季的视频列表进行一一配对，允许用户在界面拖拽/删减多余项（如删掉多出来的 SP 字幕）手动微调对应关系。
2. **简繁自动识别**：
   - 先基于原文件名特征（`sc`/`chs`/`gb`/`简` vs `tc`/`cht`/`big5`/`繁`）判断；
   - 文件名无标识时，自动抽样读取字幕文本内容，通过简繁特征字算法判断简体/繁体。
3. **Jellyfin 标准后缀输出**：
   - 支持自定义简繁后缀，默认值：
     - 简体：`.zh-Hans`（可一键勾选是否追加 `.default` -> `.zh-Hans.default`）
     - 繁体：`.zh-Hant`
   - 支持同一集保留多条字幕（简+繁同时存在时不冲突）。
   - 支持过滤选项（例如「仅保留简体，忽略繁体」）。
4. **自动 UTF-8 转码**：
   - 对文本字幕（`.ass`/`.ssa`/`.srt`）自动检测原编码（GBK/GB18030/Big5/UTF-16 等），自动转换为 **UTF-8**（防止 Jellyfin 乱码）。

### 5.5 安全预览（Dry Run）与一键回滚（Undo）
1. **强制预览界面**：
   - 执行任何修改前，清晰展示树状/表格对比视图：`原路径/文件名` -> `目标路径/文件名`、`操作类型（重命名/移动/转码/保留BD目录）`、`状态检查（冲突告警/超长告警/未匹配告警）`。
   - 存在**目标文件名冲突**时禁止直接覆盖，高亮标红要求用户解决。
2. **操作审计与一键撤销**：
   - 每次执行批处理生成唯一 `Batch ID`，在 SQLite 中记录每条文件的原始绝对路径与新绝对路径。
   - 提供历史记录页面，支持一键 **Undo（回滚）**，将文件与目录还原至修改前状态。

### 5.6 跨盘安全迁移与归档模块（Migrator）
专门针对 **Win11 PC -> NAS** 以及 **NAS SSD（当季）-> NAS HDD RAID 5（归档）** 场景：
1. **支持操作模式**：
   - **原地重命名（Rename In-Place）**
   - **安全移动归档（Safe Move）**：
     - 同文件系统：直接原子移动（`os.rename`，0 秒完成）。
     - 跨文件系统（如 SSD -> HDD，或本地盘 -> SMB）：执行 **流式复制（带实时进度条与速率显示）-> 校验文件大小（可选开启快速头尾/全量 Hash 校验）-> 校验通过后删除源文件**；中途断电或中断绝不删除源文件。
   - **仅复制（Copy）** / **硬链接（Hardlink，仅限同盘）**。
2. **完整目录随行**：
   - 迁移某部番剧时，已重命名的正片、外挂字幕、以及被排除保护的 BD 子目录（`Extras`、`CDs`、`Scans`、`Fonts`）**一起完整迁移至目标归档目录**。
3. **目标已存在番剧合并（重要！）**：
   - 当 SSD 上完结了《葬送的芙莉莲 Season 2》，归档到 HDD 时 HDD 上已存在 `葬送的芙莉莲 (2023)/Season 1`：工具应自动识别并**智能合并**，将 `Season 2` 归入已有的 `葬送的芙莉莲 (2023)/` 下，而不是报错或覆盖 `Season 1`。
4. **任务队列与后台执行**：
   - 大文件跨盘迁移（几十 GB 的 BD 合集）放入异步后台任务队列执行，前端通过 WebSocket / SSE 展示实时进度、当前文件、传输速度，关掉浏览器不中断任务。

---

## 6. 配置文件示例（`config.yaml`）

    network:
      proxy: "http://127.0.0.1:7890" # 留空则直连
      timeout: 15

    metadata:
      tmdb_api_key: ""
      bangumi_token: ""
      preferred_language: "zh-CN"
      anime_source_priority: ["tmdb", "bangumi"] # 可切 ["bangumi", "tmdb"]

    renamer:
      tv_folder_template: "{title} ({year})"
      season_folder_template: "Season {season}"
      specials_folder_name: "Specials"
      episode_filename_template: "[{subgroup}] {title} S{season:02d}E{episode:02d}"
      movie_folder_template: "{title} ({year})"
      movie_filename_template: "{title} ({year})"
      normalize_brackets: true # 【】统一转为 []
      max_filename_bytes: 220 # Linux UTF-8 安全上限
      forbidden_char_mode: "unicode" # unicode | space | remove
      exclude_folder_regex: "(?i)^(CDs?|Scans?|Fonts?|Menus?|Extras?|Bonus|SPs?|NCOP.*|NCED.*|PV.*|CM.*|Trailers?|Booklets?|OST|BDMV)$"

    subtitle:
      simplified_suffix: ".zh-Hans"
      traditional_suffix: ".zh-Hant"
      add_default_to_simplified: false
      convert_to_utf8: true
      keep_languages: ["zh-Hans", "zh-Hant"]

    migration:
      verify_checksum: false # true=校验哈希, false=校验文件大小
      merge_existing_show_folder: true

    jellyfin:
      enabled: false
      url: ""
      api_key: ""

---

## 7. 跨平台部署要求

### 7.1 Windows 11
- 通过 Python 虚拟环境 + `start_win.bat` 一键启动（后续可打包为便携目录），直接访问本机盘符（如 `F:\_Amine`）及映射的 NAS SMB 盘（如 `Z:\Media`）。
- 需正确处理 Windows 路径分隔符（`\`）、盘符及长路径前缀（`\\?\` 兼容处理超过 260 字符的路径）。

### 7.2 绿联 NAS（Docker）
- 提供多架构 `Dockerfile`（`linux/amd64`、`linux/arm64`）和 `docker-compose.yml`。
- 支持 `PUID` / `PGID` / `TZ=Asia/Shanghai` 环境变量，避免移动文件后出现 NAS 文件权限归属问题。
- 典型挂载示例：

      volumes:
        - ./config:/app/config          # 配置文件与 SQLite 数据库
        - /volume1/SSD_Anime:/ssd       # SSD 单盘（当季新番源目录）
        - /volume2/Media:/hdd           # HDD RAID 5（冷归档目标目录）

---

## 8. 分阶段开发路线图（供 AI 编码工具按步执行）

为确保代码质量和可验证性，建议按以下 **4 个 Milestone** 逐步交付，每个阶段完成后都需通过单元测试与真实样例目录测试：

- **Milestone 1（核心引擎 MVP）**：
  - 搭建 FastAPI + SQLite + YAML 配置骨架。
  - 实现目录扫描、BD 排除正则、`anitopy`/正则解析器。
  - 接入 TMDB + Bangumi API（含 HTTP/SOCKS5 代理支持）。
  - 实现自定义重命名模板渲染引擎（含 `【】->[]`、非法字符、220 字节保护）+ Dry Run 预览 + 本地原地重命名 + Undo 回滚。
- **Milestone 2（字幕引擎）**：
  - 实现同目录字幕自动关联、独立字幕目录/压缩包导入对齐。
  - 实现简繁自动检测（文件名+内容）、UTF-8 自动转码、`.zh-Hans`/`.zh-Hant` 后缀规范。
- **Milestone 3（Web UI 与交互打磨）**：
  - 实现 Vue 3 前端界面：设置页（含代理测试）、工作台（目录浏览、元数据手动搜索/改季号/集数偏移、字幕配对调整、Dry Run 差异对比表）、历史回滚页。
- **Milestone 4（跨盘迁移模块 + Docker 封装）**：
  - 实现异步后台任务队列、跨盘安全移动（进度条 + 校验后删除源）、同番剧多季目录智能合并、Jellyfin 刷新通知。
  - 编写 `Dockerfile`、`docker-compose.yml` 与 Windows 启动脚本，完成双端联调测试。