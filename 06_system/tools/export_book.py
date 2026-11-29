#!/usr/bin/env python3
"""
泛用整书装帧与导出工具（Book Exporter）。
特性：
1. 先从场景卡生成应收录清单再核对正文：正式导出遇到 `status: done` 缺稿或空稿时直接中止（退出码 1），
   点名缺稿场号并保留上一版成书；`--include-drafts` 预览模式跳过无稿场次并导出已有稿件；
2. 保留正文合法 `---` / `***` 分场符，仅剥离经校验的元数据块；
3. PDF 分段渲染采用 `tempfile.TemporaryDirectory` 独占临时目录，绝不误删已有 `.export_tmp` 目录，
   且支持多导出任务并发运行；所有成书文件采用原子替换写入。

用法:
  python 06_system/tools/export_book.py [--out-dir dist] [--include-drafts] [--txt-only]
"""
from __future__ import annotations

import html
import os
import re
import shutil
import subprocess
import sys
import tempfile
import time
from pathlib import Path

TOOLS_DIR = Path(__file__).resolve().parent
if str(TOOLS_DIR) not in sys.path:
    sys.path.insert(0, str(TOOLS_DIR))

import _common  # noqa: E402

SCENE_BREAK_RE = _common.SCENE_BREAK_LINE_RE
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
    return _common.strip_prose_body(raw)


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


def _make_chapter_entry(code: str, body: str, raw_for_words: str, cfg: dict) -> dict:
    parts = cfg.get("parts", [])
    ep = cfg.get("epilogue", {})
    ep_code = ep.get("scene_code", "") if ep.get("enabled") else ""
    num, suffix = _common.scene_sort_key(code)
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
    return {
        "code": code,
        "num": num,
        "label": label,
        "part_key": part_key,
        "part_meta": matched_part,
        "body": body,
        "words": _common.count_prose_chars(raw_for_words),
    }


def collect_chapters(cfg: dict, include_drafts: bool = False) -> tuple[list[dict], list[str], list[str]]:
    """
    先从场景卡生成应收录清单，再核对每场正文（#02）。
    返回 (chapters, skipped, missing_done)。
    """
    cards = _common.iter_scene_cards()
    card_codes_upper = {sc.upper() for sc, _, _ in cards}

    chapters: list[dict] = []
    skipped: list[str] = []
    missing_done: list[str] = []

    for code, _, meta in cards:
        st = meta.get("status", "").strip().lower()
        dpath = _common.DRAFTS / f"{code}.md"
        if not st and not include_drafts:
            raise ValueError(f"场景卡 {code} 缺少可识别的 status；请检查文件头，再导出定稿。")
        if st != "done" and not include_drafts:
            if dpath.exists():
                skipped.append(f"{code}({st})")
            continue
        has_valid_draft = False
        raw = ""
        body = ""
        if dpath.exists() and not _common.is_derivative(dpath):
            raw = dpath.read_text(encoding="utf-8-sig")
            body = strip_draft(raw)
            has_valid_draft = _common.count_prose_chars(raw) > 0

        if st == "done":
            if not has_valid_draft:
                missing_done.append(code)
                continue
            chapters.append(_make_chapter_entry(code, body, raw, cfg))
        elif has_valid_draft:
            chapters.append(_make_chapter_entry(code, body, raw, cfg))
        else:
            skipped.append(f"{code}({st or '状态未知'},无稿)")

    # 预览模式下也兼容没有任何场卡但存在于 03_drafts/ 的孤立草稿
    if include_drafts and _common.DRAFTS.exists():
        orphan_files = sorted(
            [
                p
                for p in _common.DRAFTS.glob("S*.md")
                if _common.SCENE_CODE_RE.match(p.stem)
                and not _common.is_derivative(p)
                and p.stem.upper() not in card_codes_upper
            ],
            key=lambda p: _common.scene_sort_key(p.stem),
        )
        for p in orphan_files:
            raw = p.read_text(encoding="utf-8-sig")
            if _common.count_prose_chars(raw) > 0:
                chapters.append(_make_chapter_entry(p.stem, strip_draft(raw), raw, cfg))
        chapters.sort(key=lambda ch: _common.scene_sort_key(ch["code"]))

    return chapters, skipped, missing_done


def _replace_with_retry(src: Path, dst: Path, retries: int = 12, delay: float = 0.05) -> None:
    """Windows 上两进程同时 replace 同一输出文件时可能短暂触发 WinError 5，短暂退避重试保证并发安全。"""
    for attempt in range(retries):
        try:
            src.replace(dst)
            return
        except PermissionError:
            if attempt == retries - 1:
                raise
            time.sleep(delay * (attempt + 1))


def _publish(staged: list[Path], out_dir: Path) -> None:
    """持锁时先备份旧文件。某项替换失败时恢复本轮已发布的文件。"""
    with _common.file_lock(out_dir / ".export.lock"):
        backup_dir = staged[0].parent / "previous"
        backup_dir.mkdir()
        for item in staged:
            target = out_dir / item.name
            if target.exists():
                shutil.copy2(target, backup_dir / item.name)
        published: list[Path] = []
        try:
            for item in staged:
                target = out_dir / item.name
                _replace_with_retry(item, target)
                published.append(target)
        except OSError as publish_error:
            recovery_errors: list[str] = []
            for target in reversed(published):
                backup = backup_dir / target.name
                try:
                    if backup.exists():
                        _replace_with_retry(backup, target)
                    else:
                        target.unlink()
                except OSError as exc:
                    recovery_errors.append(f"{target.name}：{exc}")
            if recovery_errors:
                recovery_dir = out_dir / (staged[0].parent.name + "_recovery")
                backup_dir.rename(recovery_dir)
                raise OSError(
                    f"发布中止，部分文件未能恢复（{'；'.join(recovery_errors)}）。"
                    f"可用的上版文件已保存在 {recovery_dir}"
                ) from publish_error
            raise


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
    sections, css = build_html_sections(cfg, chapters)
    return html_document(sections["front"] + sections["body"] + sections["back"], css)


def html_document(blocks: list[str], css: str) -> str:
    return f"""<!DOCTYPE html>
<html lang="zh-CN">
<head>
<meta charset="utf-8">
<style>
{css}
</style>
</head>
<body>
{"".join(blocks)}
</body>
</html>"""


def _norm_page_text(txt: str) -> str:
    return re.sub(r"\s+", "", txt)


def part_page_signatures(cfg: dict) -> set[str]:
    sigs: set[str] = set()
    for pt in cfg.get("parts", []):
        if pt.get("has_part_page"):
            sigs.add(_norm_page_text(f"{pt.get('part_num', '')}{pt.get('title', '')}{pt.get('range_label', '')}"))
    return sigs


def build_html_sections(cfg: dict, chapters: list[dict]) -> tuple[dict[str, list[str]], str]:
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

    front: list[str] = [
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
        f"""
        <section class="page half-title">
          <div class="ht-title">{title}</div>
          <div class="ht-sub">{sub}</div>
        </section>
        """,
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
        f"""
        <section class="page toc-page">
          <h2>目　录</h2>
          <ul class="toc-list">
            {"".join(toc_items)}
          </ul>
        </section>
        """,
    ]

    body: list[str] = []
    seen_parts: set[str] = set()
    for ch in chapters:
        pm = ch["part_meta"]
        if pm and pm.get("has_part_page") and pm["key"] not in seen_parts:
            seen_parts.add(pm["key"])
            accent = html.escape(pm.get("accent", "#6D899C"))
            body.append(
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
        body.append(
            f"""
            <article class="chapter">
              <h2>{html.escape(ch['label'])}</h2>
              {paras_html}
            </article>
            """
        )

    back: list[str] = [
        f"""
        <section class="page back-cover">
          <div class="back-inner">
            <div class="back-title">{title}</div>
            <div class="back-sub">{sub} · {year}</div>
          </div>
        </section>
        """
    ]

    css = f"""
  @page {{ size: 148mm 210mm; margin: 22mm 18mm 22mm 18mm; }}
  body {{
    margin: 0;
    font-family: "Noto Serif SC", "Source Han Serif SC", "SimSun", Georgia, serif;
    color: #1F2328;
    font-size: 10.2pt;
    line-height: 1.75;
    background: #FFFFFF;
  }}
  .page {{ page-break-after: always; }}
  .page.cover {{
    box-sizing: border-box;
    height: 165mm;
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
    box-sizing: border-box;
    height: 165mm;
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
"""
    return {"front": front, "body": body, "back": back}, css


def stamp_body_pages(fitz, body_doc, title: str, part_sigs: set[str]) -> int:
    font_path = find_cjk_header_font()
    has_non_ascii = any(ord(ch) > 127 for ch in title)
    if not font_path and has_non_ascii:
        print(
            "警告：未检测到可用中文字体（Dengl/NotoSansSC/NotoSerifSC/PingFang），为防止中文书名渲染为方框，仅叠加页码并跳过天头书名。",
            file=sys.stderr,
        )
    body_page_num = 0
    for page in body_doc:
        txt = _norm_page_text(page.get_text("text"))
        if not txt or txt in part_sigs:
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
    return body_page_num


def render_pdf(browser: str, html_path: Path, pdf_path: Path) -> tuple[bool, str]:
    cmd = [
        browser,
        "--headless",
        "--disable-gpu",
        "--no-pdf-header-footer",
        f"--print-to-pdf={pdf_path}",
        str(html_path.resolve().as_uri()),
    ]
    res = subprocess.run(cmd, capture_output=True, text=True, encoding="utf-8", errors="replace")
    if res.returncode == 0 and pdf_path.is_file():
        with pdf_path.open("rb") as fh:
            if fh.read(5) == b"%PDF-":
                fh.seek(max(0, pdf_path.stat().st_size - 1024))
                if b"%%EOF" in fh.read():
                    return True, ""
    return False, (res.stderr or "浏览器未生成完整 PDF").strip()


def export_pdf_segmented(
    fitz, browser: str, cfg: dict, chapters: list[dict], out_dir: Path, out_pdf: Path
) -> tuple[bool, str, int]:
    """为每次导出创建独占临时目录（#03），互不干扰且绝不删除已有 `.export_tmp` 目录。"""
    sections, css = build_html_sections(cfg, chapters)
    with tempfile.TemporaryDirectory(prefix=".export_tmp_", dir=str(out_dir)) as td:
        tmp_dir = Path(td)
        seg_pdfs: dict[str, Path] = {}
        for key in ("front", "body", "back"):
            seg_html = tmp_dir / f"{key}.html"
            seg_html.write_text(html_document(sections[key], css), encoding="utf-8")
            seg_pdf = tmp_dir / f"{key}.pdf"
            ok, err = render_pdf(browser, seg_html, seg_pdf)
            if not ok:
                return False, err, 0
            seg_pdfs[key] = seg_pdf

        stamped = 0
        with fitz.open() as merged:
            for key in ("front", "body", "back"):
                with fitz.open(str(seg_pdfs[key])) as seg_doc:
                    if key == "body":
                        stamped = stamp_body_pages(fitz, seg_doc, cfg.get("title", ""), part_page_signatures(cfg))
                    merged.insert_pdf(seg_doc)
            merged.save(str(out_pdf), deflate=True)
        return True, "", stamped


def _export_files(cfg: dict, chapters: list[dict], out_dir: Path, title: str, txt_only: bool) -> None:
    """全部请求的文件先在独占目录生成，通过渲染后统一发布。"""
    out_dir.mkdir(parents=True, exist_ok=True)
    with tempfile.TemporaryDirectory(prefix=".export_stage_", dir=out_dir) as td:
        stage = Path(td)
        txt = stage / f"{title}_全书.txt"
        export_txt(cfg, chapters, txt)
        staged = [txt]
        details = ""
        if not txt_only:
            html_file = stage / f"{title}_print.html"
            html_file.write_text(build_html_for_pdf(cfg, chapters), encoding="utf-8")
            staged.append(html_file)
            pdf = stage / f"{title}_阅读打样A5版.pdf"
            browser = find_browser()
            if browser:
                try:
                    import pymupdf
                except ImportError:
                    ok, err = render_pdf(browser, html_file, pdf)
                    details = "未安装 pymupdf，本版 PDF 未叠加页眉页码。"
                else:
                    ok, err, stamped = export_pdf_segmented(pymupdf, browser, cfg, chapters, stage, pdf)
                    details = f"已为 {stamped} 页正文叠加页眉页码。"
                if not ok:
                    raise OSError(f"PDF 渲染失败：{err}")
                staged.insert(0, pdf)
            else:
                details = "未检测到 Chromium / Edge。本次生成 TXT 和排版 HTML，可使用浏览器另存为 PDF。"
                if (out_dir / pdf.name).exists():
                    details += "目录中已有的 PDF 保留上次版本。"
        _publish(staged, out_dir)
    for file in staged:
        print(f"已生成：{out_dir / file.name}")
    print(f"共 {len(chapters)} 场，{sum(ch['words'] for ch in chapters):,} 字。{details}")


def main() -> int:
    _common.setup_stdout()
    ap = _common.FrameworkArgumentParser(description="Export formatted TXT and A5 reading/proof PDF from drafted scenes.")
    ap.add_argument("--out-dir", default="dist", help="Output directory relative to project root")
    ap.add_argument("--include-drafts", action="store_true", help="Include unfinished scenes (status != done) for preview")
    ap.add_argument("--txt-only", action="store_true", help="Skip HTML/PDF rendering")
    args = ap.parse_args()

    try:
        cfg = _common.load_config()
    except _common.ConfigError as exc:
        print(f"错误：{exc}", file=sys.stderr)
        return 3

    try:
        chapters, skipped, missing_done = collect_chapters(cfg, include_drafts=args.include_drafts)
    except (ValueError, OSError) as exc:
        print(f"导出中止：{exc}", file=sys.stderr)
        return 1
    if missing_done:
        if not args.include_drafts:
            print(
                f"错误：以下已标记 done 的场次缺失有效正文草稿，已中止导出并保留上一版成书：{', '.join(missing_done)}",
                file=sys.stderr,
            )
            return 1
        print(f"提示（预览模式）：跳过缺失正文的已定稿场次：{', '.join(missing_done)}")

    if skipped:
        print(f"已跳过未完成场次（如需预览请加 --include-drafts）：{', '.join(skipped)}")
    if not chapters:
        print("当前暂无可导出的已定稿场次正文（status: done）。")
        return 0

    out_dir = _common.ROOT / args.out_dir
    safe_title = re.sub(r'[\\/:*?"<>|【】]', "", cfg.get("title", "Novel")).strip() or "Novel"
    try:
        _export_files(cfg, chapters, out_dir, safe_title, args.txt_only)
    except (OSError, RuntimeError) as exc:
        print(f"导出失败：{exc}", file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
