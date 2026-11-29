# 视觉设计、装帧素材说明（08_art）

本目录用于存放封面视觉参考、章节插图（如有）及装帧设计说明文档。

- 成书正文导出默认输出至项目根目录下的 `dist/`（可通过 `python 06_system/tools/export_book.py --out-dir <目录>` 自定义），避免与静态视觉素材混杂，且 `dist/` 已纳入 `.gitignore`。
- 封面渐变（`sky_top`、`sky_mid`、`sky_low`、`paper`、`accent_glow`）、封底暗调（`dark_top`、`dark_bottom`）及分部强调色均在 `00_bible/project_config.json` 中统一配置。
- `export_book.py` 默认仅导出 `status: done` 的已定稿场次（预审草稿可加 `--include-drafts`），会自动把孤立的 `***`/`* * *`/`---` 渲染为居中场景分隔符、去除 `*强调*` 符号，并输出含封面、扉页、版权页、无页码目录、分部页、正文与封底的 **阅读 / 打样级** A5 PDF 与 UTF-8 全书 TXT。
