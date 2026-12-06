# MediaArker

轻量级跨平台影音重命名、外挂字幕对齐与跨盘安全归档工具，原生适配 **Jellyfin**，支持 **Windows 11** 与 **绿联 NAS (Docker)**。

## 核心特性

- **Zero Clutter（纯粹干净）**：只做元数据查询、目录/文件重命名、字幕转码对齐与文件归档，绝不生成 `.nfo` / `.jpg` / `theme.mp3` 等杂文件。
- **Safety First（安全优先）**：强制 Dry Run 预览、禁止静默覆盖、操作审计与一键回滚（Undo）；跨盘归档采用流式复制 + 校验 + 原子提交后删源机制。
- **原生适配 Jellyfin**：BCP 47 简繁字幕标签（`.zh-Hans` / `.zh-Hant` / `.default`）、自动 UTF-8 转码、UTF-8 220 字节上限保护、多季番剧智能合并与 BD 附带目录（`CDs`/`Fonts`/`Extras` 等）完整随行。
- **双源元数据与人工纠偏**：支持 TMDB + Bangumi（含 HTTP/SOCKS5 代理），支持手动搜索、直填 ID、批量改季号与集数偏移。

## 项目文档

- 需求文档：[md/PRD.md](./md/PRD.md)
- 技术架构与详细解决方案：[md/SOLUTION.md](./md/SOLUTION.md)
