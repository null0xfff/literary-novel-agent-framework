#!/usr/bin/env python3
"""
泛用整书装帧与导出工具（Book Exporter）。
完全依据 `00_bible/project_config.json` 中的书名、英文副题、年份、分部定义与完整配色方案生成：
1. 纯净排版 UTF-8 全书 TXT（自动将孤立 `***`/`---` 渲染为场景分隔符、去除 `*强调*` 符号）；
2. 若环境装有 Chromium/Edge 与 PyMuPDF (`pymupdf`)，生成 A5 阅读 / 打样级 PDF
   （含封面、扉页、版权与说明页、无页码目录页、分部页、正文页与封底；页眉页码自动跳过非正文页）。

默认仅导出场景卡 `status: done` 的已定稿场次；如需预览未定稿草稿请显式加 `--include-drafts`。

用法:
  python 06_system/tools/export_book.py [--out-dir dist] [--include-drafts] [--txt-only]
"""
from __future__ import annotations

import argparse
import html
import os
import re
import shutil
import subprocess
import sys
from pathlib import Path

TOOLS_DIR = Path(__file__).resolve().parent
if str(TOOLS_DIR) not in sys.path:
    sys.path.insert(0, str(TOOLS_DIR))

import _common  # noqa: E402

SCENE_BREAK_RE = re.compile(r"^\s*(?:\*{3,}|\*\s+\*\s+\*|-{3,})\s*$")
EMPHASIS_RE = re.compile(r"(?<!\*)\*([^*\n]+)\*(?!\*)")


def num_to_cn(n: int) -> str:
    digits = ["零", "一", "二", "三", "四", "五", "六", "七", "八", "九"]
    if n <= 0 or n >= 100:
        return str(n)
    if n < 10:
        return digits[n]
    tens, ones = divmod(n, 10)
    prefix = "十" if tens == 1 else f"{digits[tens]}十"
    return prefix if ones == 0 else f"{prefix}{digits[ones]}"


def strip_draft(raw: str) -> str:
    return _common.strip_frontmatter(_common.strip_comments(raw)).strip()


def find_browser() -> str | None:
    candidates = [
        shutil.which("chrome"),
        shutil.which("google-chrome"),
        shutil.which("msedge"),
        r"C:\Program Files\Google\Chrome\Application\chrome.exe",
        r"C:\Program Files (x86)\Google\Chrome\Application\chrome.exe",
        r"C:\Program Files (x86)\Microsoft\Edge\Application\msedge.exe",
        r"C:\Program Files\Microsoft\Edge\Application\msedge.exe",
        "/Applications/Google Chrome.app/Contents/MacOS/Google Chrome",
        "/usr/bin/chromium",
        "/usr/bin/google-chrome",
    ]
    for c in candidates:
        if c and os.path.exists(c):
            return c
    return None


def find_cjk_header_font() -> str | None:
    local = Path.home() / "AppData" / "Local" / "Microsoft" / "Windows" / "Fonts"
    candidates = [
        r"C:\Windows\Fonts\Dengl.ttf",
        str(local / "NotoSansSC-Light.otf"),
        str(local / "NotoSerifSC-Regular.otf"),
        "/System/Library/Fonts/PingFang.ttc",
        "/usr/share/fonts/opentype/noto/NotoSansCJK-Light.ttc",
    ]
    for c in candidates:
        if os.path.exists(c):
            return c
    return None


def render_paragraph_txt(block: str) -> str:
    if SCENE_BREAK_RE.match(block):
        return "        ＊　＊　＊"
    return EMPHASIS_RE.sub(r"\1", block.strip())


def render_paragraph_html(block: str) -> str:
    if SCENE_BREAK_RE.match(block):
        return '<div class="scene-break">＊　＊　＊</div>'
    escaped = html.escape(block.strip())
    rendered = EMPHASIS_RE.sub(r"<em>\1</em>", escaped)
    return f"<p>{rendered}</p>"


def collect_chapters(cfg: dict, include_drafts: bool = False) -> tuple[list[dict], list[str]]:
    if not _common.DRAFTS.exists():
        return [], []
    card_status = {
        sc: meta.get("status", "pending").strip().lower()
        for sc, _, meta in _common.iter_scene_cards()
    }
    files = sorted(
        [
            p
            for p in _common.DRAFTS.glob("S*.md")
            if _common.SCENE_CODE_RE.match(p.stem) and not _common.is_derivative(p)
        ],
        key=lambda p: _common.scene_sort_key(p.stem),
    )
    parts = cfg.get("parts", [])
    ep = cfg.get("epilogue", {})
    ep_code = ep.get("scene_code", "") if ep.get("enabled") else ""

    chapters: list[dict] = []
    skipped: list[str] = []
    for p in files:
        code = p.stem
        st = card_status.get(code, "pending")
        if not include_drafts and st != "done":
            skipped.append(f"{code}({st})")
            continue
        num, suffix = _common.scene_sort_key(code)
        body = strip_draft(p.read_text(encoding="utf-8"))
        matched_part = None
        for pt in parts:
            if pt.get("scene_start", 1) <= num <= pt.get("scene_end", 999):
                matched_part = pt
                break
        if ep_code and code.upper() == ep_code.upper():
            label = ep.get("title", "尾声")
            part_key = "epilogue"
        else:
            label = f"第{num_to_cn(num)}场{suffix}" if suffix else f"第{num_to_cn(num)}场"
            part_key = matched_part.get("key", "") if matched_part else ""
        chapters.append(
            {
                "code": code,
                "num": num,
                "label": label,
                "part_key": part_key,
                "part_meta": matched_part,
                "body": body,
                "words": len(re.sub(r"\s+", "", body)),
            }
        )
    return chapters, skipped


def export_txt(cfg: dict, chapters: list[dict], out_txt: Path) -> None:
    title = cfg.get("title", "未命名小说")
    lines: list[str] = [title, "=" * max(8, len(title) * 2), ""]
    seen_parts: set[str] = set()
    for ch in chapters:
        pm = ch["part_meta"]
        if pm and pm["key"] not in seen_parts:
            seen_parts.add(pm["key"])
            lines.extend(["", f"【{pm.get('part_num', '')} · {pm.get('title', '')}】", ""])
        elif ch["part_key"] == "epilogue" and "epilogue" not in seen_parts:
            seen_parts.add("epilogue")
            lines.extend(["", f"【{ch['label']}】", ""])
        lines.append(f"## {ch['label']}")
        lines.append("")
        paras = [render_paragraph_txt(b) for b in re.split(r"\r?\n\s*\r?\n", ch["body"]) if b.strip()]
        lines.append("\n\n".join(paras))
        lines.extend(["", ""])
    out_txt.write_text("\n".join(lines), encoding="utf-8")


def build_html_for_pdf(cfg: dict, chapters: list[dict]) -> str:
    pal = cfg.get("cover_palette", {})
    sky_top = pal.get("sky_top", "#85A7BC")
    sky_mid = pal.get("sky_mid", "#B0C9D9")
    sky_low = pal.get("sky_low", "#DCE6EC")
    paper = pal.get("paper", "#F4F1EA")
    dark_top = pal.get("dark_top", "#20252C")
    dark_bottom = pal.get("dark_bottom", "#14181D")
    accent_glow = pal.get("accent_glow", "#F7FAFC")

    title = html.escape(cfg.get("title", "未命名小说"))
    sub = html.escape(cfg.get("english_subtitle", "LITERARY FICTION"))
    year = html.escape(str(cfg.get("year", "2026")))
    total_chars = sum(c["words"] for c in chapters)

    # 目录条目（无页码版）
    toc_items: list[str] = []
    toc_seen_parts: set[str] = set()
    for ch in chapters:
        pm = ch["part_meta"]
        if pm and pm["key"] not in toc_seen_parts:
            toc_seen_parts.add(pm["key"])
            toc_items.append(
                f'<li class="toc-part">{html.escape(pm.get("part_num", ""))} · {html.escape(pm.get("title", ""))}</li>'
            )
        toc_items.append(f'<li class="toc-ch">{html.escape(ch["label"])}</li>')

    blocks: list[str] = [
        # 1. 封面
        f"""
        <section class="page cover">
          <div class="cover-inner">
            <div class="subtitle">{sub}</div>
            <h1>{title}</h1>
            <div class="cover-rule"></div>
            <div class="cover-meta">{len(chapters)} 场 · 约 {total_chars:,} 字 · {year}</div>
          </div>
        </section>
        """,
        # 2. 扉页
        f"""
        <section class="page half-title">
          <div class="ht-title">{title}</div>
          <div class="ht-sub">{sub}</div>
        </section>
        """,
        # 3. 版权与说明页
        f"""
        <section class="page colophon">
          <div class="colophon-box">
            <div class="col-title">{title}</div>
            <p>版本性质：阅读 / 打样级电子版（A5 规格）</p>
            <p>收录场次：{len(chapters)} 场 | 正文统计：约 {total_chars:,} 字</p>
            <p>年份：{year}</p>
          </div>
        </section>
        """,
        # 4. 目录页（无页码）
        f"""
        <section class="page toc-page">
          <h2>目　录</h2>
          <ul class="toc-list">
            {"".join(toc_items)}
          </ul>
        </section>
        """,
    ]

    seen_parts: set[str] = set()
    for ch in chapters:
        pm = ch["part_meta"]
        if pm and pm.get("has_part_page") and pm["key"] not in seen_parts:
            seen_parts.add(pm["key"])
            accent = html.escape(pm.get("accent", "#6D899C"))
            blocks.append(
                f"""
                <section class="page part-page" style="border-left: 6px solid {accent};">
                  <div class="part-num">{html.escape(pm.get('part_num', ''))}</div>
                  <div class="part-title">{html.escape(pm.get('title', ''))}</div>
                  <div class="part-range">{html.escape(pm.get('range_label', ''))}</div>
                </section>
                """
            )
        paras_html = "".join(
            render_paragraph_html(b)
            for b in re.split(r"\r?\n\s*\r?\n", ch["body"])
            if b.strip()
        )
        blocks.append(
            f"""
            <article class="chapter">
              <h2>{html.escape(ch['label'])}</h2>
              {paras_html}
            </article>
            """
        )

    # 封底页（使用 dark_top / dark_bottom / accent_glow）
    blocks.append(
        f"""
        <section class="page back-cover">
          <div class="back-inner">
            <div class="back-title">{title}</div>
            <div class="back-sub">{sub} · {year}</div>
          </div>
        </section>
        """
    )

    return f"""<!DOCTYPE html>
<html lang="zh-CN">
<head>
<meta charset="utf-8">
<style>
  @page {{ size: 148mm 210mm; margin: 22mm 18mm 22mm 18mm; }}
  body {{
    font-family: "Noto Serif SC", "Source Han Serif SC", "SimSun", Georgia, serif;
    color: #1F2328;
    font-size: 10.2pt;
    line-height: 1.75;
    background: #FFFFFF;
  }}
  .page {{ page-break-after: always; }}
  .page.cover {{
    height: 164mm;
    display: flex;
    align-items: center;
    justify-content: center;
    background: linear-gradient(180deg, {sky_top} 0%, {sky_mid} 38%, {sky_low} 72%, {paper} 100%);
    text-align: center;
    padding: 16mm;
  }}
  .cover h1 {{ font-size: 26pt; letter-spacing: 0.14em; margin: 10pt 0; }}
  .cover-rule {{ width: 42mm; height: 1pt; margin: 14pt auto; background: {accent_glow}; }}
  .subtitle {{ font-size: 9pt; letter-spacing: 0.25em; color: #3D4A54; }}
  .cover-meta {{ margin-top: 20pt; font-size: 9pt; color: #52606B; }}
  .page.half-title {{ padding: 55mm 10mm; text-align: center; }}
  .ht-title {{ font-size: 20pt; letter-spacing: 0.16em; }}
  .ht-sub {{ font-size: 8.5pt; letter-spacing: 0.22em; color: #6E7781; margin-top: 8pt; }}
  .page.colophon {{ padding: 105mm 8mm 10mm 8mm; font-size: 8.8pt; color: #57606A; }}
  .col-title {{ font-size: 11pt; color: #1F2328; margin-bottom: 8pt; }}
  .page.toc-page {{ padding: 8mm 6mm; }}
  .toc-page h2 {{ font-size: 14pt; letter-spacing: 0.2em; border-bottom: 0.5pt solid #D4D8DD; padding-bottom: 6pt; }}
  .toc-list {{ list-style: none; padding: 0; margin: 12pt 0 0 0; }}
  .toc-part {{ font-weight: 600; margin-top: 10pt; font-size: 10.5pt; color: #24292F; }}
  .toc-ch {{ margin: 3pt 0 3pt 14pt; font-size: 9.8pt; color: #485058; }}
  .page.part-page {{ page-break-before: always; padding: 45mm 14mm; }}
  .part-num {{ font-size: 10pt; letter-spacing: 0.2em; color: #5E6B75; }}
  .part-title {{ font-size: 20pt; margin: 10pt 0; }}
  .part-range {{ font-size: 9.5pt; color: #7C8791; }}
  .chapter {{ page-break-before: always; }}
  .chapter h2 {{
    font-size: 13pt;
    font-weight: 600;
    letter-spacing: 0.12em;
    margin: 0 0 14pt 0;
    border-bottom: 0.5pt solid #D4D8DD;
    padding-bottom: 5pt;
  }}
  .chapter p {{ text-indent: 2em; margin: 0 0 0.55em 0; text-align: justify; }}
  .scene-break {{ text-align: center; margin: 1.2em 0; letter-spacing: 0.3em; color: #6E7781; }}
  .page.back-cover {{
    page-break-before: always;
    page-break-after: auto;
    height: 164mm;
    display: flex;
    align-items: flex-end;
    justify-content: center;
    background: linear-gradient(180deg, {dark_top} 0%, {dark_bottom} 100%);
    color: {accent_glow};
    padding: 16mm;
    text-align: center;
  }}
  .back-title {{ font-size: 13pt; letter-spacing: 0.18em; }}
  .back-sub {{ font-size: 8.5pt; opacity: 0.75; margin-top: 6pt; }}
</style>
</head>
<body>
{"".join(blocks)}
</body>
</html>"""


def stamp_running_headers(pdf_path: Path, title: str, part_titles: set[str]) -> bool:
    try:
        import pymupdf as fitz  # type: ignore
    except ImportError:
        return False

    font_path = find_cjk_header_font()
    has_non_ascii = any(ord(ch) > 127 for ch in title)
    if not font_path and has_non_ascii:
        print(
            "警告：未检测到可用中文字体（Dengl/NotoSansSC/NotoSerifSC/PingFang），为防止中文书名渲染为方框，仅叠加页码并跳过天头书名。",
            file=sys.stderr,
        )

    doc = fitz.open(str(pdf_path))
    total_pages = len(doc)
    body_page_num = 0
    # 前 4 页为封面、扉页、版权页、目录页（目录可能超过 1 页），最后一页为封底
    for i, page in enumerate(doc):
        if i < 4 or i == total_pages - 1:
            continue
        txt = page.get_text("text").strip()
        # 跳过超长目录续页或分部隔页
        if txt.startswith("目") and "录" in txt[:10]:
            continue
        if len(txt) < 80 and any(pt and pt in txt for pt in part_titles):
            continue

        body_page_num += 1
        w, h = page.rect.width, page.rect.height
        kwargs = {"fontsize": 7.5, "color": (0.45, 0.48, 0.52)}
        if font_path:
            kwargs["fontfile"] = font_path
            kwargs["fontname"] = "hdr"
        if font_path or not has_non_ascii:
            page.insert_text((51, 38), title, **kwargs)
        page.insert_text((w - 64, h - 28), str(body_page_num), fontsize=7.5, color=(0.45, 0.48, 0.52))

    tmp = pdf_path.with_suffix(".stamped.pdf")
    doc.save(str(tmp), deflate=True)
    doc.close()
    tmp.replace(pdf_path)
    return True


def main() -> int:
    _common.setup_stdout()
    ap = argparse.ArgumentParser(description="Export formatted TXT and A5 reading/proof PDF from drafted scenes.")
    ap.add_argument("--out-dir", default="dist", help="Output directory relative to project root")
    ap.add_argument("--include-drafts", action="store_true", help="Include unfinished scenes (status != done) for preview")
    ap.add_argument("--txt-only", action="store_true", help="Skip HTML/PDF rendering")
    args = ap.parse_args()

    cfg = _common.load_config()
    chapters, skipped = collect_chapters(cfg, include_drafts=args.include_drafts)
    if skipped:
        print(f"已跳过未完成场次（如需预览请加 --include-drafts）：{', '.join(skipped)}")
    if not chapters:
        print("当前暂无可导出的已定稿场次正文（status: done）。")
        return 0

    out_dir = _common.ROOT / args.out_dir
    out_dir.mkdir(parents=True, exist_ok=True)
    safe_title = re.sub(r'[\\/:*?"<>|【】]', "", cfg.get("title", "Novel")).strip() or "Novel"

    out_txt = out_dir / f"{safe_title}_全书.txt"
    export_txt(cfg, chapters, out_txt)
    print(f"已生成纯文本全书：{out_txt}（共 {len(chapters)} 场，{sum(c['words'] for c in chapters):,} 字）")

    if args.txt_only:
        return 0

    out_html = out_dir / f"{safe_title}_print.html"
    out_html.write_text(build_html_for_pdf(cfg, chapters), encoding="utf-8")

    browser = find_browser()
    if not browser:
        print(f"提示：未检测到 Chromium / Edge，已导出排版 HTML 源件：{out_html}；可在浏览器打开后另存为 PDF。")
        return 0

    out_pdf = out_dir / f"{safe_title}_阅读打样A5版.pdf"
    cmd = [
        browser,
        "--headless",
        "--disable-gpu",
        "--no-pdf-header-footer",
        f"--print-to-pdf={out_pdf}",
        str(out_html.resolve().as_uri()),
    ]
    res = subprocess.run(cmd, capture_output=True, text=True)
    if res.returncode != 0 or not out_pdf.exists():
        print(f"PDF 渲染未成功：{res.stderr}", file=sys.stderr)
        return 1

    part_titles = {str(pt.get("title", "")).strip() for pt in cfg.get("parts", []) if pt.get("title")}
    stamped = stamp_running_headers(out_pdf, cfg.get("title", safe_title), part_titles)
    print(
        f"已生成 A5 阅读/打样级 PDF：{out_pdf}"
        + ("（正文页已叠加天头书名与页码，已跳过封面/前页/分部页/封底）" if stamped else "（未安装 pymupdf，跳过二次页眉叠加）")
    )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
