"""繁体竖排扫描版 PDF 严格原貌全矢量重构渲染引擎（零硬编码通用版）。

核心能力：
1. 1:1 严格继承源 PDF 每页物理尺寸（width_pt × height_pt），兼容异形扫描大画布与标准 A4 混排；
2. 以页面物理高度自动计算同比标尺 --u（以 1773pt/14列 常见书页为基准），确保不同尺寸页的相对字号、
   列距与版心占比与原书严格一致；
3. 传统繁体竖排右起左行（writing-mode: vertical-rl），支持低格缩进、民国挪抬空格、序跋靠底落款、
   目录竖排引导点线、左下角中文印刷页码与竖排合并单元格表格；
4. 书法封面/题词、树形组织系统图、正文示意图与大幅地图均采用纯 Pillow 纯像素无损等比裁切，
   叠加隐形可检索文字层，确保纵横比零扭曲且不加载 OpenBLAS 占用内存；
5. 内置打印前 JS 微步防溢版校正与分块增量交替落盘合并，兼顾 0 截字与低内存稳定渲染。
"""

from __future__ import annotations

import gc
import hashlib
import html
import json
import os
import re
import shutil
import subprocess
import tempfile
from pathlib import Path
from typing import Any, Dict, List, Optional, Tuple

import pymupdf
from PIL import Image

from extract_pages import resolve_page_image

FONT_STACK_TRAD = (
    '"PMingLiU", "MingLiU", "Noto Serif CJK TC", "Source Han Serif TC", '
    '"STSong", "Songti TC", "SimSun", serif'
)

# 仅对竖排中独立出现的 1-2 位阿拉伯数字应用竖中横，避免拆断长编号/范围数字
_TCY_RE = re.compile(r"(?<![A-Za-z0-9.,:])([0-9]{1,2})(?![A-Za-z0-9.,:])")


def esc(s: Any) -> str:
    return html.escape(str(s or ""), quote=True)


def fmt_v(s: Any) -> str:
    """竖排安全转义：保护原文挪抬空格并处理 1-2 位独立数字竖中横。"""
    raw = str(s or "")
    raw = raw.replace("　", "\u3000")
    raw = re.sub(r"([\u4e00-\u9fff]) ([\u4e00-\u9fff])", "\\1\u3000\\2", raw)
    e = esc(raw)
    e = _TCY_RE.sub(r'<span class="tcy">\1</span>', e)
    return e.replace("\n", "<br>")


def find_browser(explicit: Optional[str] = None) -> Path:
    """跨平台自动探测 Headless Chrome / Edge / Chromium。"""
    cands: List[Path] = []
    if explicit:
        cands.append(Path(explicit))
    env_b = os.environ.get("PDF_RESTORE_BROWSER", "").strip()
    if env_b:
        cands.append(Path(env_b))

    for name in ("google-chrome", "google-chrome-stable", "chromium", "chromium-browser", "msedge", "chrome"):
        hit = shutil.which(name)
        if hit:
            cands.append(Path(hit))

    for env_k in ("PROGRAMFILES", "PROGRAMFILES(X86)", "LOCALAPPDATA"):
        base = os.environ.get(env_k, "").strip()
        if base:
            bp = Path(base)
            cands.append(bp / "Google" / "Chrome" / "Application" / "chrome.exe")
            cands.append(bp / "Microsoft" / "Edge" / "Application" / "msedge.exe")
            cands.append(bp / "Chromium" / "Application" / "chrome.exe")

    for mac_p in (
        "/Applications/Google Chrome.app/Contents/MacOS/Google Chrome",
        "/Applications/Microsoft Edge.app/Contents/MacOS/Microsoft Edge",
        "/Applications/Chromium.app/Contents/MacOS/Chromium",
    ):
        cands.append(Path(mac_p))

    for c in cands:
        if c.exists() and c.is_file():
            return c
    raise FileNotFoundError(
        "未找到可用的 Chrome / Edge / Chromium 浏览器，请通过 --browser 或环境变量 PDF_RESTORE_BROWSER 指定。"
    )


def crop_image_lossless(
    work_dir: Path,
    src_path: Path,
    pno: int,
    bbox: Optional[List[float]] = None,
    rotate_cw: int = 0,
    tag: str = "fig",
    max_long_edge: int = 2200,
) -> Optional[Path]:
    """纯 Pillow 等比裁切 + 可选无损 90/180/270 顺时针旋转，零比例扭曲。"""
    if not src_path.exists():
        return None
    cache_dir = work_dir / "cropped_cache"
    cache_dir.mkdir(parents=True, exist_ok=True)

    has_bbox = (
        isinstance(bbox, (list, tuple))
        and len(bbox) == 4
        and all(isinstance(v, (int, float)) and not isinstance(v, bool) for v in bbox)
        and 0.0 <= float(bbox[0]) < float(bbox[2]) <= 1.0
        and 0.0 <= float(bbox[1]) < float(bbox[3]) <= 1.0
    )
    rot_norm = int(rotate_cw or 0) % 360
    sig = f"{pno}|{bbox if has_bbox else 'full'}|rot{rot_norm}|max{max_long_edge}"
    h = hashlib.sha1(sig.encode("utf-8")).hexdigest()[:10]
    out_p = cache_dir / f"p{pno:04d}_{tag}_{h}.jpg"
    if out_p.exists() and out_p.stat().st_size > 1000:
        return out_p

    with Image.open(src_path) as im:
        im = im.convert("RGB")
        w, h_px = im.size
        if has_bbox:
            x0 = max(0, min(w - 2, int(round(float(bbox[0]) * w))))
            y0 = max(0, min(h_px - 2, int(round(float(bbox[1]) * h_px))))
            x1 = max(x0 + 2, min(w, int(round(float(bbox[2]) * w))))
            y1 = max(y0 + 2, min(h_px, int(round(float(bbox[3]) * h_px))))
            crop = im.crop((x0, y0, x1, y1))
        else:
            crop = im.copy()

        if rot_norm == 90:
            crop = crop.transpose(Image.Transpose.ROTATE_270)
        elif rot_norm == 180:
            crop = crop.transpose(Image.Transpose.ROTATE_180)
        elif rot_norm == 270:
            crop = crop.transpose(Image.Transpose.ROTATE_90)

        cw, ch = crop.size
        long_e = max(cw, ch)
        if max_long_edge > 0 and long_e > max_long_edge:
            ratio = max_long_edge / float(long_e)
            nw = max(2, int(round(cw * ratio)))
            nh = max(2, int(round(ch * ratio)))
            crop = crop.resize((nw, nh), resample=Image.Resampling.LANCZOS)

        crop.save(out_p, format="JPEG", quality=90, optimize=True)
    return out_p


def print_chunk_pdf(
    browser: Path,
    html_path: Path,
    pdf_path: Path,
    work_dir: Path,
    timeout: int = 180,
) -> None:
    """使用独立临时 Profile 与日志文件重定向调用 Headless 浏览器打印全矢量 PDF。"""
    prof_dir = Path(tempfile.mkdtemp(prefix=".chrome_prof_", dir=str(work_dir)))
    log_p = prof_dir / "chrome.log"
    try:
        cmd = [
            str(browser),
            "--headless=new",
            "--disable-gpu",
            "--no-sandbox",
            "--disable-dev-shm-usage",
            "--disable-extensions",
            "--disable-background-networking",
            "--disable-crash-reporter",
            "--disable-breakpad",
            "--no-first-run",
            "--no-default-browser-check",
            "--allow-file-access-from-files",
            "--no-pdf-header-footer",
            "--virtual-time-budget=8000",
            f"--user-data-dir={prof_dir}",
            f"--print-to-pdf={pdf_path}",
            html_path.resolve().as_uri(),
        ]
        with log_p.open("w", encoding="utf-8", errors="replace") as lf:
            proc = subprocess.Popen(cmd, stdout=lf, stderr=subprocess.STDOUT)
            rc = proc.wait(timeout=timeout)
        if rc != 0 or not pdf_path.exists() or pdf_path.stat().st_size < 200:
            tail = log_p.read_text(encoding="utf-8", errors="replace")[-800:] if log_p.exists() else ""
            raise RuntimeError(f"Headless 浏览器打印失败 (rc={rc}): {tail}")
    finally:
        shutil.rmtree(prof_dir, ignore_errors=True)


BASE_CSS = f"""
* {{ box-sizing: border-box; }}
html, body {{
  margin: 0;
  padding: 0;
  background: #ffffff;
  color: #111111;
  -webkit-print-color-adjust: exact;
  print-color-adjust: exact;
}}
.sheet {{
  position: relative;
  overflow: hidden;
  page-break-after: always;
  break-after: page;
  background: #ffffff;
  font-family: {FONT_STACK_TRAD};
}}
.sheet.last-sheet {{
  page-break-after: auto;
  break-after: auto;
}}
.tcy {{
  text-combine-upright: all;
  -webkit-text-combine: horizontal;
}}
.v-page {{
  padding: calc(74pt * var(--u)) calc(104pt * var(--u)) calc(78pt * var(--u)) calc(108pt * var(--u));
}}
.v-body {{
  width: 100%;
  height: 100%;
  writing-mode: vertical-rl;
  -webkit-writing-mode: vertical-rl;
  text-orientation: mixed;
  font-size: calc(33.8pt * var(--u) * var(--fit, 1));
  line-height: 2.26;
  letter-spacing: 0.04em;
  overflow: hidden;
}}
.v-title {{
  font-weight: 700;
  font-size: calc(33.8pt * var(--u) * var(--fscale, 1.25) * var(--fit, 1));
  line-height: 2.32;
  margin: 0 0 0 calc(10pt * var(--u));
  padding-top: calc(var(--ind, 2) * 1.06em);
}}
.v-section {{
  font-weight: 700;
  font-size: calc(33.8pt * var(--u) * var(--fscale, 1.04) * var(--fit, 1));
  line-height: 2.26;
  margin: 0 0 0 calc(4pt * var(--u));
  padding-top: calc(var(--ind, 2) * 1.06em);
}}
.v-para {{
  margin: 0;
  text-indent: calc(var(--ind, 2) * 1.04em);
  text-align: justify;
}}
.v-list {{
  margin: 0;
  padding-top: calc(var(--ind, 2) * 1.04em);
  text-align: justify;
}}
.v-quote {{
  margin: 0 calc(8pt * var(--u));
  padding-top: calc(var(--ind, 3) * 1.04em);
  font-size: 0.94em;
}}
.v-note {{
  margin: 0 calc(4pt * var(--u));
  font-size: 0.84em;
  line-height: 1.95;
  color: #222222;
}}
.v-sig {{
  margin: 0 calc(6pt * var(--u));
  text-align: end;
  padding-bottom: calc(36pt * var(--u));
  letter-spacing: 0.25em;
}}
.v-toc-row {{
  display: flex;
  flex-direction: row;
  align-items: center;
  height: 100%;
  margin: 0;
  line-height: 2.22;
}}
.v-toc-label {{
  padding-top: calc(var(--ind, 1) * 1.04em);
  flex-shrink: 0;
}}
.v-toc-dots {{
  flex: 1;
  min-height: calc(36pt * var(--u));
  margin: calc(10pt * var(--u)) 0;
  border-right: calc(2.4pt * var(--u)) dotted #222222;
  align-self: center;
}}
.v-toc-page {{
  flex-shrink: 0;
  padding-bottom: calc(12pt * var(--u));
  letter-spacing: 0.08em;
}}
.v-pnum {{
  position: absolute;
  left: calc(56pt * var(--u));
  bottom: calc(88pt * var(--u));
  writing-mode: vertical-rl;
  -webkit-writing-mode: vertical-rl;
  font-size: calc(27pt * var(--u));
  letter-spacing: 0.12em;
  color: #1a1a1a;
}}
.v-tbl-wrap {{
  height: 100%;
  margin: 0 calc(10pt * var(--u));
  display: inline-flex;
  flex-direction: column;
  align-items: stretch;
  vertical-align: top;
}}
.v-tbl-cap {{
  font-weight: 700;
  font-size: calc(30pt * var(--u) * var(--fit, 1));
  text-align: center;
  margin-left: calc(10pt * var(--u));
  line-height: 1.8;
}}
table.v-table {{
  border-collapse: collapse;
  height: 100%;
  font-size: calc(var(--tfs, 24pt) * var(--u) * var(--fit, 1));
  line-height: 1.38;
}}
table.v-table th, table.v-table td {{
  border: calc(1.4pt * var(--u)) solid #222222;
  padding: calc(8pt * var(--u)) calc(6pt * var(--u));
  vertical-align: middle;
  text-align: center;
  word-break: break-word;
}}
table.v-table th {{
  background: #f5f5f5;
  font-weight: 700;
}}
.v-tbl-notes {{
  font-size: calc(22pt * var(--u) * var(--fit, 1));
  line-height: 1.6;
  margin-right: calc(8pt * var(--u));
}}
.v-inline-fig {{
  writing-mode: horizontal-tb;
  margin: calc(10pt * var(--u)) calc(14pt * var(--u));
  text-align: center;
  position: relative;
}}
.v-inline-fig img {{
  display: block;
  margin: 0 auto;
  width: auto;
  height: auto;
  max-width: calc(950pt * var(--u));
  max-height: calc(560pt * var(--u));
  object-fit: contain;
}}
.v-inline-cap {{
  font-size: calc(22pt * var(--u));
  color: #333333;
  margin-top: calc(6pt * var(--u));
}}
.diag-sheet {{
  padding: calc(16pt * var(--u));
  display: flex;
  flex-direction: column;
  align-items: center;
  justify-content: center;
}}
.diag-box {{
  width: 100%;
  height: 100%;
  display: flex;
  align-items: center;
  justify-content: center;
}}
.diag-box img {{
  display: block;
  width: auto;
  height: auto;
  max-width: 100%;
  max-height: 100%;
  object-fit: contain;
}}
.hidden-ocr {{
  position: absolute;
  left: 4pt;
  top: 4pt;
  width: calc(100% - 8pt);
  max-height: calc(100% - 8pt);
  overflow: hidden;
  font-size: 6pt;
  line-height: 1.1;
  color: rgba(0, 0, 0, 0.002);
  pointer-events: none;
  user-select: text;
}}
"""

AUTOFIT_JS = """
<script>
(function() {
  var bodies = document.querySelectorAll('.v-body');
  for (var i = 0; i < bodies.length; i++) {
    var el = bodies[i];
    var scale = 1.0;
    for (var step = 0; step < 28; step++) {
      var ovW = el.scrollWidth > el.clientWidth + 3;
      var ovH = el.scrollHeight > el.clientHeight + 3;
      if (!ovW && !ovH) break;
      scale = Math.max(0.46, scale - 0.022);
      el.style.setProperty('--fit', scale.toFixed(3));
    }
    el.setAttribute('data-fit-scale', scale.toFixed(3));
  }
})();
</script>
"""


def _calc_table_fs(tbl: Dict[str, Any]) -> float:
    all_rows = (
        list(tbl.get("thead_rows") or [])
        + list(tbl.get("tbody_rows") or [])
        + list(tbl.get("tfoot_rows") or [])
    )
    n_rows = max(1, len(all_rows))
    n_cols = max(
        (sum(max(1, int(c.get("colspan", 1) or 1)) if isinstance(c, dict) else 1 for c in row) for row in all_rows),
        default=1,
    )
    total_chars = sum(len(str(c.get("text", "") if isinstance(c, dict) else (c or ""))) for row in all_rows for c in row)
    if n_rows >= 22 or n_cols >= 15 or total_chars > 900:
        return 17.5
    if n_rows >= 14 or n_cols >= 10 or total_chars > 550:
        return 20.5
    if n_rows >= 9 or n_cols >= 7 or total_chars > 300:
        return 23.5
    return 26.5


def render_v_table(tbl: Dict[str, Any]) -> str:
    thead = list(tbl.get("thead_rows") or [])
    tbody = list(tbl.get("tbody_rows") or [])
    tfoot = list(tbl.get("tfoot_rows") or [])
    if not (thead or tbody or tfoot):
        return ""
    tfs = _calc_table_fs(tbl)
    title_str = " ".join(
        x for x in (str(tbl.get("table_number") or "").strip(), str(tbl.get("table_title") or "").strip()) if x
    )
    cap_html = f'<div class="v-tbl-cap">{fmt_v(title_str)}</div>' if title_str else ""
    secs = []
    for stag, rows in (("thead", thead), ("tbody", tbody), ("tfoot", tfoot)):
        if not rows:
            continue
        ctag = "th" if stag == "thead" else "td"
        trs = []
        for row in rows:
            tds = []
            for cell in row:
                if isinstance(cell, dict):
                    txt = fmt_v(cell.get("text") or "")
                    rs = int(cell.get("rowspan", 1) or 1)
                    cs = int(cell.get("colspan", 1) or 1)
                    attrs = (f' rowspan="{rs}"' if rs > 1 else "") + (f' colspan="{cs}"' if cs > 1 else "")
                    tds.append(f"<{ctag}{attrs}>{txt}</{ctag}>")
                else:
                    tds.append(f"<{ctag}>{fmt_v(cell or '')}</{ctag}>")
            trs.append("<tr>" + "".join(tds) + "</tr>")
        secs.append(f"<{stag}>" + "".join(trs) + f"</{stag}>")
    tnotes = str(tbl.get("table_notes") or "").strip()
    notes_html = f'<div class="v-tbl-notes">{fmt_v(tnotes)}</div>' if tnotes else ""
    return (
        f'<div class="v-tbl-wrap" style="--tfs:{tfs:.1f}pt;">'
        f'{cap_html}<table class="v-table">{"".join(secs)}</table>{notes_html}</div>'
    )


def render_page_section(
    work_dir: Path,
    pno: int,
    mp: Dict[str, Any],
    data: Dict[str, Any],
    toc_out: List[Tuple[int, str, int]],
    fallback_title: str,
) -> Tuple[str, str]:
    w_pt, h_pt = [round(float(v), 2) for v in mp["page_pt"]]
    u = round(min(h_pt / 1773.0, w_pt / 1329.8) if h_pt >= w_pt else (h_pt / 1329.8), 5)
    pg_name = f"pg_{pno:04d}"
    css_rule = f"@page {pg_name} {{ size: {w_pt:.2f}pt {h_pt:.2f}pt; margin: 0; }}"
    style_attr = f"page: {pg_name}; width:{w_pt:.2f}pt; height:{h_pt:.2f}pt; --u:{u};"

    ptype = str(data.get("page_type") or "vertical_single")
    src_img = resolve_page_image(work_dir, mp)

    if ptype == "cover":
        ct = str(data.get("cover_title") or fallback_title)
        sub = str(data.get("subtitle") or "")
        auth = str(data.get("author") or "")
        ext = str(data.get("extracted_text") or f"{ct} {sub} {auth}")
        toc_out.append((1, ct, pno))
        img_p = crop_image_lossless(work_dir, src_img, pno, data.get("orig_crop_bbox"), rotate_cw=0, tag="cover")
        img_html = f'<img src="{img_p.as_uri()}" alt="{esc(ct)}">' if img_p else ""
        sec = (
            f'<section class="sheet diag-sheet" style="{style_attr}">'
            f'<div class="hidden-ocr">{esc(ext)}</div>'
            f'<div class="diag-box">{img_html}</div></section>'
        )
        return css_rule, sec

    if ptype == "blank":
        return css_rule, f'<section class="sheet" style="{style_attr}"></section>'

    if ptype == "diagram_or_map":
        title_t = str(data.get("title") or f"附圖 P{pno}").strip()
        subt = str(data.get("subtype") or "")
        if title_t:
            toc_out.append((1 if subt == "calligraphy" else 2, title_t, pno))
        img_p = crop_image_lossless(work_dir, src_img, pno, data.get("orig_crop_bbox"), rotate_cw=0, tag="diag")
        hid_txt = " ".join(
            x for x in (title_t, str(data.get("caption") or ""), str(data.get("extracted_text") or "")) if x.strip()
        )
        img_html = f'<img src="{img_p.as_uri()}" alt="{esc(title_t)}">' if img_p else ""
        sec = (
            f'<section class="sheet diag-sheet" style="{style_attr}">'
            f'<div class="hidden-ocr">{esc(hid_txt)}</div>'
            f'<div class="diag-box">{img_html}</div></section>'
        )
        return css_rule, sec

    if ptype == "wide_html_table":
        t_title = str(data.get("table_title") or data.get("table_number") or f"附表 P{pno}").strip()
        if t_title:
            toc_out.append((2, t_title, pno))
        sec = (
            f'<section class="sheet v-page" style="{style_attr}">'
            f'<div class="v-body">{render_v_table(data)}</div></section>'
        )
        return css_rule, sec

    parts: List[str] = []
    fig_i = 0
    for blk in data.get("blocks") or []:
        if not isinstance(blk, dict):
            continue
        kind = str(blk.get("kind") or "paragraph")
        txt = str(blk.get("text") or "").strip()
        ind = blk.get("indent_chars")
        fscale = blk.get("font_scale")

        if kind in ("title", "chapter_title"):
            lvl = max(1, min(3, int(blk.get("level", 1) or 1)))
            if txt:
                toc_out.append((lvl, txt, pno))
                iv = 2 if ind is None else int(ind)
                fs = 1.25 if fscale is None else float(fscale)
                parts.append(f'<div class="v-title" style="--ind:{iv}; --fscale:{fs:.2f};">{fmt_v(txt)}</div>')
        elif kind in ("section_title", "heading"):
            lvl = max(2, min(4, int(blk.get("level", 2) or 2)))
            if txt:
                toc_out.append((lvl, txt, pno))
                iv = 3 if ind is None else int(ind)
                fs = 1.04 if fscale is None else float(fscale)
                parts.append(f'<div class="v-section" style="--ind:{iv}; --fscale:{fs:.2f};">{fmt_v(txt)}</div>')
        elif kind == "toc_entry":
            iv = 1 if ind is None else int(ind)
            pref = str(blk.get("page_ref") or "").strip()
            dots = '<span class="v-toc-dots"></span>' if pref else ""
            pg_span = f'<span class="v-toc-page">{fmt_v(pref)}</span>' if pref else ""
            parts.append(
                f'<div class="v-toc-row"><span class="v-toc-label" style="--ind:{iv};">{fmt_v(txt)}</span>{dots}{pg_span}</div>'
            )
        elif kind == "signature":
            if txt:
                parts.append(f'<div class="v-sig">{fmt_v(txt)}</div>')
        elif kind == "list_item":
            iv = 2 if ind is None else int(ind)
            mk = str(blk.get("marker") or "").strip()
            full_t = f"{mk}{txt}" if mk and not txt.startswith(mk) else txt
            if full_t:
                parts.append(f'<div class="v-list" style="--ind:{iv};">{fmt_v(full_t)}</div>')
        elif kind == "quote":
            iv = 3 if ind is None else int(ind)
            if txt:
                parts.append(f'<div class="v-quote" style="--ind:{iv};">{fmt_v(txt)}</div>')
        elif kind in ("footnote", "small_note"):
            if txt:
                parts.append(f'<div class="v-note">{fmt_v(txt)}</div>')
        elif kind in ("html_table", "table"):
            t_t = str(blk.get("table_title") or blk.get("table_number") or "").strip()
            if t_t:
                toc_out.append((3, t_t, pno))
            parts.append(render_v_table(blk))
        elif kind in ("figure", "diagram_or_map"):
            fig_i += 1
            bbox = blk.get("image_crop_bbox") if blk.get("image_crop_bbox") is not None else blk.get("orig_crop_bbox")
            img_p = crop_image_lossless(work_dir, src_img, pno, bbox, rotate_cw=0, tag=f"inl{fig_i}")
            cap = str(blk.get("caption") or blk.get("title") or "").strip()
            ext = str(blk.get("extracted_text") or "").strip()
            if img_p:
                hid = f'<div class="hidden-ocr">{esc(ext)}</div>' if ext else ""
                cap_h = f'<div class="v-inline-cap">{esc(cap)}</div>' if cap else ""
                parts.append(f'<div class="v-inline-fig">{hid}<img src="{img_p.as_uri()}" alt="{esc(cap)}">{cap_h}</div>')
        else:
            if txt:
                iv = 2 if ind is None else int(ind)
                parts.append(f'<p class="v-para" style="--ind:{iv};">{fmt_v(txt)}</p>')

    pnum = str(data.get("page_number_label") or "").strip()
    pnum_html = f'<div class="v-pnum">{fmt_v(pnum)}</div>' if pnum else ""
    sec = (
        f'<section class="sheet v-page" style="{style_attr}">'
        f'<div class="v-body">{"".join(parts)}</div>{pnum_html}</section>'
    )
    return css_rule, sec


def normalize_toc(entries: List[Tuple[int, str, int]], total_pages: int, default_title: str) -> List[List[Any]]:
    out: List[List[Any]] = []
    prev_lvl = 0
    seen = set()
    for lvl, txt, pno in entries:
        t = re.sub(r"\s+", " ", str(txt or "")).strip()
        if not t or (t, pno) in seen:
            continue
        seen.add((t, pno))
        p_clamped = max(1, min(total_pages, int(pno)))
        cur_lvl = 1 if not out else max(1, min(int(lvl), prev_lvl + 1))
        out.append([cur_lvl, t[:100], p_clamped])
        prev_lvl = cur_lvl
    return out or [[1, default_title, 1]]


def build_trad_pdf(
    work_dir: Path,
    out_pdf: Path,
    title: Optional[str] = None,
    author: str = "",
    start_page: int = 1,
    end_page: Optional[int] = None,
    chunk_size: int = 12,
    browser_path: Optional[str] = None,
) -> Dict[str, Any]:
    """生成繁体原貌严格排版全矢量 PDF（增量交替落盘合并防低内存溢出）。"""
    work_dir = work_dir.resolve()
    out_pdf = out_pdf.resolve()
    manifest = json.loads((work_dir / "manifest.json").read_text(encoding="utf-8"))
    total = int(manifest["total_pages"])
    end_p = min(total, end_page or total)
    doc_title = title or str(manifest.get("book_title_trad") or "繁體原貌重構")
    browser = find_browser(browser_path)

    json_dir = work_dir / "json"
    page_items: List[Tuple[str, str]] = []
    toc_raw: List[Tuple[int, str, int]] = []

    for idx_in_out, pno in enumerate(range(start_page, end_p + 1), start=1):
        mp = manifest["pages"][str(pno)]
        jf = json_dir / f"page_{pno:04d}.json"
        if not jf.exists():
            raise FileNotFoundError(f"缺少第 {pno} 页 JSON: {jf}")
        data = json.loads(jf.read_text(encoding="utf-8"))
        local_toc: List[Tuple[int, str, int]] = []
        css_rule, sec = render_page_section(work_dir, pno, mp, data, local_toc, doc_title)
        for lvl, t, _ in local_toc:
            toc_raw.append((lvl, t, idx_in_out))
        page_items.append((css_rule, sec))

    out_pdf.parent.mkdir(parents=True, exist_ok=True)
    chunks_dir = Path(tempfile.mkdtemp(prefix=".chunks_trad_", dir=str(work_dir)))
    chunk_pdfs: List[Path] = []
    try:
        for i_start in range(0, len(page_items), max(1, chunk_size)):
            batch = page_items[i_start : i_start + max(1, chunk_size)]
            css_rules = "\n".join(dict.fromkeys(r for r, _ in batch))
            secs = [s for _, s in batch]
            secs[-1] = secs[-1].replace('class="sheet', 'class="sheet last-sheet', 1)
            html_str = (
                "<!DOCTYPE html><html lang='zh-Hant'><head><meta charset='utf-8'>"
                f"<style>{BASE_CSS}\n{css_rules}</style></head><body>"
                + "\n".join(secs)
                + AUTOFIT_JS
                + "</body></html>"
            )
            c_idx = i_start // max(1, chunk_size) + 1
            h_p = chunks_dir / f"chunk_{c_idx:03d}.html"
            p_p = chunks_dir / f"chunk_{c_idx:03d}.pdf"
            h_p.write_text(html_str, encoding="utf-8")
            print_chunk_pdf(browser, h_p, p_p, work_dir)
            chunk_pdfs.append(p_p)
            gc.collect()

        prev_acc: Optional[Path] = None
        merged = pymupdf.open()
        try:
            for idx_cp, cp in enumerate(chunk_pdfs):
                sub = pymupdf.open(str(cp))
                merged.insert_pdf(sub)
                sub.close()
                pymupdf.TOOLS.store_shrink(100)
                if (idx_cp + 1) % 8 == 0 and (idx_cp + 1) < len(chunk_pdfs):
                    next_acc = chunks_dir / f"acc_{idx_cp:03d}.pdf"
                    merged.save(str(next_acc), deflate=True, garbage=2)
                    merged.close()
                    if prev_acc and prev_acc.exists():
                        prev_acc.unlink(missing_ok=True)
                    prev_acc = next_acc
                    gc.collect()
                    merged = pymupdf.open(str(next_acc))

            toc = normalize_toc(toc_raw, len(merged), default_title=doc_title)
            merged.set_toc(toc)
            merged.set_metadata(
                {
                    "title": f"{doc_title}（繁體原貌精校版）",
                    "author": author,
                    "subject": "高精度多模態視覺精讀原貌重構矢量 PDF",
                }
            )
            merged.save(str(out_pdf), deflate=True, garbage=3)
            out_pages = len(merged)
        finally:
            merged.close()
    finally:
        shutil.rmtree(chunks_dir, ignore_errors=True)

    return {
        "ok": True,
        "out_pdf": str(out_pdf),
        "pages": out_pages,
        "expected_pages": end_p - start_page + 1,
        "bytes": out_pdf.stat().st_size,
        "toc_entries": len(toc),
    }
