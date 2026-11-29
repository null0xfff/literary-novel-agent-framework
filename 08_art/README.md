# 视觉设计、装帧与成书导出目录（08_art）

本目录用于存放封面底图参考、章节插图（如有）以及由 `06_system/tools/export_book.py` 导出的精装排版 PDF 与纯文本 TXT。

- 封面色调与分部配色请在 `00_bible/project_config.json` 的 `cover_palette` 与 `parts` 中配置。
- `export_book.py` 会读取本地字库与 Chromium/Edge 无头渲染引擎生成 A5 双面印刷级 PDF，避免直接暴露未处理的 Markdown 符号。
