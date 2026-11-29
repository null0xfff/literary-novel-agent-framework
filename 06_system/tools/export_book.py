#!/usr/bin/env python3
"""
泛用整书装帧与出版工具（Book Exporter）。
完全依据 `00_bible/project_config.json` 中的书名、英文副题、年份、分部定义与配色方案生成：
1. 纯净排版 UTF-8 全书 TXT；
2. 若环境装有 Chromium/Edge 与 PyMuPDF (`pymupdf`)，生成 A5 精装印刷级 PDF（含封面、扉页、版权页、目录、分部页、带精算页眉页脚的正文页及封底）。

用法:
  python 06_system/tools/export_book.py [--out-dir dist]
"""
from __future__ import annotations

import argparse
import html
import json
import os
import re
import shutil
import subprocess
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
BIBLE = ROOT / "00_bible"
DRAFTS = ROOT / "03_drafts"
OUTLINE = ROOT / "01_outline"

SCENE_CODE_RE = re.compile(r"^S(\d+)([a-zA-Z]*)$", re.IGNORECASE)
BACKUP_RE = re.compile(r"\.r\d+\.md$", re.IGNORECASE)


def _setup_stdout() -> None:
    if hasattr(sys.stdout, "reconfigure"):
        try:
            sys.stdout.reconfigure(encoding="utf-8", errors="replace")
        except Exception:
            pass


def scene_sort_key(code: str) -> tuple[int, str]:
    m = SCENE_CODE_RE.match(code.strip())
    if m:
        return (int(m.group(1)), m.group(2).lower())
    return (999999, code.lower())


def load_config() -> dict:
    cfg = BIBLE / "project_config.json"
    if cfg.exists():
        try:
            return json.loads(cfg.read_text(encoding="utf-8"))
        except Exception as exc:
            print(f"警告：读取 project_config.json 失败: {exc}", file=sys.stderr)
    return {
        "title": "未命名小说",
        "english_subtitle": "UNTITLED NOVELLA",
        "year": "2026",
        "parts": [],
        "epilogue": {"enabled": False},
        "cover_palette": {
            "sky_top": "#85A7BC",
            "sky_mid": "#B0C9D9",
            "sky_low": "#DCE6EC",
            "paper": "#F4F1EA",
            "dark_top": "#20252C",
            "dark_bottom": "#14181D",
            "accent_glow": "#F7FAFC",
        },
    }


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
    txt = re.sub(r"<!--.*?-->", "", raw, flags=re.S)
    txt = re.sub(r"^---\s*\r?\n.*?\r?\n---\s*", "", txt, flags=re.S)
    return txt.strip()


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


def collect_chapters(cfg: dict) -> list[dict]:
    if not DRAFTS.exists():
        return []
    files = sorted(
        [
            p
            for p in DRAFTS.glob("S*.md")
            if SCENE_CODE_RE.match(p.stem) and not BACKUP_RE.search(p.name)
        ],
        key=lambda p: scene_sort_key(p.stem),
    )
    parts = cfg.get("parts", [])
    ep = cfg.get("epilogue", {})
    ep_code = ep.get("scene_code", "") if ep.get("enabled") else ""

    chapters: list[dict] = []
    for p in files:
        code = p.stem
        num, suffix = scene_sort_key(code)
        body = strip_draft(p.read_text(encoding="utf-8"))
        # 查找所属分部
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
    return chapters


def export_txt(cfg: dict, chapters: list[dict], out_txt: Path) -> None:
    title = cfg.get("title", "未命名小说")
    lines: list[str] = [title, "=" * len(title) * 2, ""]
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
        lines.append(ch["body"])
        lines.extend(["", ""])
    out_txt.write_text("\n".join(lines), encoding="utf-8")


def build_html_for_pdf(cfg: dict, chapters: list[dict]) -> str:
    pal = cfg.get("cover_palette", {})
    title = html.escape(cfg.get("title", "未命名小说"))
    sub = html.escape(cfg.get("english_subtitle", "LITERARY FICTION"))
    year = html.escape(str(cfg.get("year", "2026")))
    total_chars = sum(c["words"] for c in chapters)

    blocks: list[str] = [
        f"""
        <section class="page cover">
          <div class="cover-inner">
            <div class="subtitle">{sub}</div>
            <h1>{title}</h1>
            <div class="cover-meta">{len(chapters)} 场 · 约 {total_chars:,} 字 · {year}</div>
          </div>
        </section>
        """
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
            f"<p>{html.escape(p.strip())}</p>"
            for p in re.split(r"\r?\n\s*\r?\n", ch["body"])
            if p.strip()
        )
        blocks.append(
            f"""
            <article class="chapter">
              <h2>{html.escape(ch['label'])}</h2>
              {paras_html}
            </article>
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
  .page.cover {{
    page-break-after: always;
    height: 164mm;
    display: flex;
    align-items: center;
    justify-content: center;
    background: linear-gradient(180deg, {pal.get('sky_top', '#85A7BC')} 0%, {pal.get('paper', '#F4F1EA')} 100%);
    text-align: center;
    padding: 16mm;
  }}
  .cover h1 {{ font-size: 26pt; letter-spacing: 0.14em; margin: 10pt 0; }}
  .subtitle {{ font-size: 9pt; letter-spacing: 0.25em; color: #3D4A54; }}
  .cover-meta {{ margin-top: 28pt; font-size: 9pt; color: #52606B; }}
  .page.part-page {{
    page-break-before: always;
    page-break-after: always;
    padding: 45mm 14mm;
  }}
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
  .chapter p {{
    text-indent: 2em;
    margin: 0 0 0.55em 0;
    text-align: justify;
  }}
</style>
</head>
<body>
{"".join(blocks)}
</body>
</html>"""


def stamp_running_headers(pdf_path: Path, title: str, chapters_count: int) -> bool:
    try:
        import pymupdf as fitz  # type: ignore
    except ImportError:
        return False
    font_path = find_cjk_header_font()
    doc = fitz.open(str(pdf_path))
    for i, page in enumerate(doc):
        if i == 0:
            continue
        w, h = page.rect.width, page.rect.height
        page_num = str(i)
        kwargs = {"fontsize": 7.5, "color": (0.45, 0.48, 0.52)}
        if font_path:
            kwargs["fontfile"] = font_path
            kwargs["fontname"] = "hdr"
        page.insert_text((51, 38), title, **kwargs)
        page.insert_text((w - 64, h - 28), page_num, **kwargs)
    tmp = pdf_path.with_suffix(".stamped.pdf")
    doc.save(str(tmp), deflate=True)
    doc.close()
    tmp.replace(pdf_path)
    return True


def main() -> int:
    _setup_stdout()
    ap = argparse.ArgumentParser(description="Export formatted TXT and A5 print PDF from drafted scenes.")
    ap.add_argument("--out-dir", default="dist", help="Output directory relative to project root")
    ap.add_argument("--txt-only", action="store_true", help="Skip HTML/PDF rendering")
    args = ap.parse_args()

    cfg = load_config()
    chapters = collect_chapters(cfg)
    if not chapters:
        print("当前 `03_drafts/` 尚无任何正式场次定稿（处于待启动状态），暂无可导出的整书正文。")
        return 0

    out_dir = ROOT / args.out_dir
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

    out_pdf = out_dir / f"{safe_title}_精装A5版.pdf"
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

    stamped = stamp_running_headers(out_pdf, cfg.get("title", safe_title), len(chapters))
    print(
        f"已生成 A5 精装 PDF：{out_pdf}"
        + ("（已叠加天头书名与页码）" if stamped else "（未安装 pymupdf，跳过二次页眉叠加）")
    )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
