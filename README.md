# MediaArker

> [!NOTE]
> **声明**：本项目（包括需求文档、技术架构、前后端代码、测试用例及部署脚本）**均由 AI 纯自动生成**。虽然已内置 Dry Run 预览、冲突拦截与一键 Undo 回滚机制并通过自动化测试，但在对重要影音资料执行批量操作前，仍建议先用小目录试跑确认。

轻量级跨平台影音重命名、外挂字幕对齐与跨盘安全归档工具，原生适配 **Jellyfin**，支持 **Windows** 与 **NAS (Docker)**。

## 核心特性

- **Zero Clutter（纯粹干净）**：只做元数据查询、目录/文件重命名、字幕转码对齐与文件归档，绝不生成 `.nfo` / `.jpg` / `theme.mp3` 等杂文件。
- **Safety First（安全优先）**：强制 Dry Run 预览、禁止静默覆盖、操作审计与一键回滚（Undo）；跨盘归档采用流式复制 + 校验 + 原子提交后删源机制。
- **原生适配 Jellyfin**：BCP 47 简繁字幕标签（`.zh-Hans` / `.zh-Hant` / `.default`）、自动 UTF-8 转码、UTF-8 220 字节上限保护、多季番剧智能合并与 BD 附带目录/伴随文件灵活策略（随行 / 移入 `Extras/<原目录名>/` / 跳过）。
- **双源元数据与人工纠偏**：支持 TMDB + Bangumi（含 HTTP/SOCKS5 代理），支持手动搜索、直填 ID、批量改季号与集数偏移。

## 快速启动

- **Windows**：安装 Python 3.11+（构建前端需 Node.js 20+）后，双击运行 [scripts/start_win.bat](./scripts/start_win.bat)，服务就绪后自动打开 `http://127.0.0.1:8787`。
- **NAS / Docker**：参考 [docker/docker-compose.yml](./docker/docker-compose.yml)，使用 GitHub Actions 自动构建的多架构镜像 `ghcr.io/crticrti/mediaarker:latest`（支持 `linux/amd64` 与 `linux/arm64`）。

## 项目文档

- 需求文档：[md/PRD.md](./md/PRD.md)
- 技术架构与详细解决方案：[md/SOLUTION.md](./md/SOLUTION.md)
