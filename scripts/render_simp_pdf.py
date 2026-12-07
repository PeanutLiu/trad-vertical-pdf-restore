"""繁体竖排文献→简体精排出版级阅读版全矢量 PDF 渲染引擎（零硬编码通用版）。

核心特性：
1. 与繁体原貌版同源读取逐页 JSON，经高精度古籍/民国繁简语境转换引擎（支持外挂补丁词典）转为规范简体；
2. 现代横排出版版式：标准 A4 纵向（华文宋体正文 + 微软雅黑标题层级），对宽幅图（宽 > 高 × 1.15）
   自动切换独立 A4 横向页，既充分展现地图/系统图细节，又 100% 保持原始纵横比零扭曲；
3. 横拍（90°/270°）与倒置（180°）大图经 Pillow 无损整数像素旋转自动扶正；
4. 跨页续段（indent_chars == 0）自动与前段自然连贯拼接，辅以轻量淡灰原书页码溯源标；
5. 自动检测或传入原扫描件 100% 重复拍摄页并去重溯源；
6. 增量交替落盘合并，杜绝长书低内存主机 realloc 失败。
"""

from __future__ import annotations

import difflib
import gc
import html
import json
import re
import shutil
import tempfile
from pathlib import Path
from typing import Any, Dict, List, Optional, Tuple

import pymupdf
from PIL import Image

from convert_t2s import convert_page_to_simp, load_glossary_patch
from extract_pages import resolve_page_image
from render_trad_pdf import crop_image_lossless, find_browser, normalize_toc, print_chunk_pdf
from validate_page import collect_all_text

FONT_SANS = '"Microsoft YaHei", "Noto Sans CJK SC", "PingFang SC", "WenQuanYi Micro Hei", sans-serif'
FONT_SERIF = '"STSong", "SimSun", "Noto Serif CJK SC", "Songti SC", "WenQuanYi Micro Hei", serif'


def esc(s: Any) -> str:
    return html.escape(str(s or ""), quote=True)


SIMP_CSS = f"""
@page {{
  size: A4 portrait;
  margin: 22mm 21mm 22mm 21mm;
}}
@page land_pg {{
  size: A4 landscape;
  margin: 15mm 16mm 18mm 16mm;
}}
* {{ box-sizing: border-box; }}
html, body {{
  margin: 0;
  padding: 0;
  color: #1e293b;
  background: #ffffff;
  font-family: {FONT_SERIF};
  font-size: 10.5pt;
  line-height: 1.74;
  -webkit-print-color-adjust: exact;
  print-color-adjust: exact;
}}
.cover-page {{
  height: 248mm;
  display: flex;
  flex-direction: column;
  justify-content: center;
  align-items: center;
  text-align: center;
  padding: 12mm 10mm;
}}
.cover-rule {{
  width: 68mm;
  height: 2.2pt;
  background: #1b365d;
  margin: 12pt auto;
}}
.cover-title {{
  font-family: {FONT_SANS};
  font-size: 28pt;
  font-weight: 700;
  color: #0f172a;
  letter-spacing: 3pt;
  line-height: 1.35;
}}
.cover-sub {{
  font-family: {FONT_SANS};
  font-size: 12pt;
  color: #475569;
  margin-top: 8pt;
  letter-spacing: 1pt;
}}
.cover-orig-thumb {{
  margin: 18pt auto 14pt auto;
  padding: 6pt;
  border: 0.8pt solid #cbd5e1;
  background: #f8fafc;
}}
.cover-orig-thumb img {{
  display: block;
  width: auto;
  height: auto;
  max-width: 96mm;
  max-height: 128mm;
  object-fit: contain;
}}
.cover-badge {{
  margin-top: 14pt;
  font-family: {FONT_SANS};
  font-size: 9.5pt;
  color: #64748b;
  letter-spacing: 1.5pt;
}}
.pg-marker {{
  font-family: {FONT_SANS};
  font-size: 7.8pt;
  color: #94a3b8;
  margin: 10pt 0 3pt 0;
  letter-spacing: 0.4pt;
  border-top: 0.4pt dashed #e2e8f0;
  padding-top: 3pt;
  break-after: avoid;
  page-break-after: avoid;
}}
.inline-pg {{
  font-family: {FONT_SANS};
  font-size: 7.5pt;
  color: #94a3b8;
  margin: 0 3pt;
  user-select: none;
}}
h1.sh1 {{
  font-family: {FONT_SANS};
  font-size: 16.5pt;
  font-weight: 700;
  color: #0f172a;
  margin: 20pt 0 10pt 0;
  padding-bottom: 5pt;
  border-bottom: 1.4pt solid #1b365d;
  break-after: avoid;
  page-break-after: avoid;
}}
h2.sh2 {{
  font-family: {FONT_SANS};
  font-size: 13.5pt;
  font-weight: 700;
  color: #1b365d;
  margin: 15pt 0 7pt 0;
  break-after: avoid;
  page-break-after: avoid;
}}
h3.sh3 {{
  font-family: {FONT_SANS};
  font-size: 11.5pt;
  font-weight: 700;
  color: #334155;
  margin: 11pt 0 5pt 0;
  break-after: avoid;
  page-break-after: avoid;
}}
h4.sh4 {{
  font-family: {FONT_SANS};
  font-size: 10.8pt;
  font-weight: 700;
  color: #475569;
  margin: 9pt 0 4pt 0;
  break-after: avoid;
  page-break-after: avoid;
}}
p.sp {{
  margin: 0 0 7pt 0;
  text-indent: 2em;
  text-align: justify;
  orphans: 3;
  widows: 3;
}}
.s-sig {{
  text-align: right;
  margin: 10pt 8pt 4pt 0;
  font-family: {FONT_SERIF};
  color: #334155;
  letter-spacing: 0.8pt;
}}
.s-list {{
  margin: 0 0 4.5pt 1.8em;
  text-indent: -1.6em;
  text-align: justify;
}}
.s-quote {{
  margin: 9pt 0;
  padding: 8pt 12pt;
  border-left: 3pt solid #1b365d;
  background: #f8fafc;
  color: #334155;
  font-size: 9.8pt;
  line-height: 1.65;
}}
.s-note {{
  margin: 6pt 0;
  padding: 5pt 9pt;
  background: #f8fafc;
  border-radius: 3pt;
  font-size: 8.8pt;
  color: #475569;
  line-height: 1.55;
}}
.s-toc-row {{
  display: flex;
  align-items: baseline;
  margin: 2pt 0;
  font-size: 9.8pt;
  line-height: 1.55;
}}
.s-toc-dots {{
  flex: 1;
  border-bottom: 0.7pt dotted #94a3b8;
  margin: 0 6pt;
}}
.s-toc-pg {{
  font-family: {FONT_SANS};
  font-size: 9pt;
  color: #475569;
}}
figure.s-fig {{
  position: relative;
  margin: 11pt auto;
  padding: 0;
  text-align: center;
  break-inside: avoid;
  page-break-inside: avoid;
}}
figure.s-fig img {{
  display: block;
  margin: 0 auto;
  width: auto;
  height: auto;
  max-width: 100%;
  max-height: 185mm;
  object-fit: contain;
}}
figure.s-fig.full-port img {{
  max-height: 215mm;
}}
.land-wrap {{
  page: land_pg;
  break-before: page;
  break-after: page;
  display: flex;
  flex-direction: column;
  align-items: center;
  justify-content: center;
  height: 173mm;
  position: relative;
}}
.land-wrap img {{
  display: block;
  margin: 0 auto;
  width: auto;
  height: auto;
  max-width: 100%;
  max-height: 152mm;
  object-fit: contain;
}}
figcaption.s-cap {{
  font-family: {FONT_SANS};
  font-size: 8.8pt;
  color: #475569;
  margin-top: 5pt;
  line-height: 1.45;
  text-align: center;
}}
.hidden-ocr {{
  position: absolute;
  left: 0;
  top: 0;
  width: 100%;
  max-height: 100%;
  overflow: hidden;
  font-size: 5pt;
  line-height: 1.1;
  color: rgba(0, 0, 0, 0.002);
  pointer-events: none;
}}
.tbl-wrap {{
  margin: 11pt 0;
  width: 100%;
}}
.tbl-cap {{
  font-family: {FONT_SANS};
  font-size: 9.8pt;
  font-weight: 700;
  color: #0f172a;
  text-align: center;
  margin-bottom: 5pt;
  break-after: avoid;
}}
table.s-table {{
  width: 100%;
  border-collapse: collapse;
  font-size: var(--tfs, 8.8pt);
  line-height: 1.42;
}}
table.s-table thead {{
  display: table-header-group;
}}
table.s-table tr {{
  break-inside: avoid;
}}
table.s-table th, table.s-table td {{
  border: 0.6pt solid #cbd5e1;
  padding: var(--tpad, 4pt 5pt);
  vertical-align: middle;
  word-break: break-word;
}}
table.s-table th {{
  background: #f1f5f9;
  color: #0f172a;
  font-family: {FONT_SANS};
  font-weight: 700;
  text-align: center;
}}
.tbl-note {{
  font-size: 8.5pt;
  color: #475569;
  margin-top: 4pt;
  line-height: 1.5;
}}
"""


def detect_duplicate_adjacent_pages(
    work_dir: Path,
    start_page: int,
    end_page: int,
    threshold: float = 0.995,
) -> Dict[int, int]:
    """自动识别相邻且文本完全一致（默认相似度 >= 0.995）的重复扫描页，返回 {dup_page: orig_page}。"""
    json_dir = work_dir / "json"
    dups: Dict[int, int] = {}
    prev_p: Optional[int] = None
    prev_txt = ""
    for pno in range(start_page, end_page + 1):
        jf = json_dir / f"page_{pno:04d}.json"
        if not jf.exists():
            continue
        data = json.loads(jf.read_text(encoding="utf-8"))
        txt = re.sub(r"\s+", "", collect_all_text(data))
        if prev_p is not None and len(txt) >= 60 and len(prev_txt) >= 60:
            if txt == prev_txt or (
                abs(len(txt) - len(prev_txt)) / float(max(len(txt), len(prev_txt))) < 0.02
                and difflib.SequenceMatcher(None, prev_txt, txt).ratio() >= threshold
            ):
                dups[pno] = prev_p
                continue
        prev_p = pno
        prev_txt = txt
    return dups


def _simp_table_style(tbl: Dict[str, Any]) -> str:
    rows = (
        list(tbl.get("thead_rows") or [])
        + list(tbl.get("tbody_rows") or [])
        + list(tbl.get("tfoot_rows") or [])
    )
    n_cols = max((sum(max(1, int(c.get("colspan", 1) or 1)) if isinstance(c, dict) else 1 for c in r) for r in rows), default=1)
    if n_cols >= 16:
        return "--tfs:6.6pt; --tpad:2pt 2.5pt;"
    if n_cols >= 11:
        return "--tfs:7.4pt; --tpad:2.5pt 3.5pt;"
    if n_cols >= 8:
        return "--tfs:8.0pt; --tpad:3pt 4pt;"
    return "--tfs:8.8pt; --tpad:4pt 5.5pt;"


def render_simp_table(tbl: Dict[str, Any]) -> str:
    thead = list(tbl.get("thead_rows") or [])
    tbody = list(tbl.get("tbody_rows") or [])
    tfoot = list(tbl.get("tfoot_rows") or [])
    if not (thead or tbody or tfoot):
        return ""
    title_str = " ".join(
        x for x in (str(tbl.get("table_number") or "").strip(), str(tbl.get("table_title") or "").strip()) if x
    )
    cap_html = f'<div class="tbl-cap">{esc(title_str)}</div>' if title_str else ""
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
                    txt = esc(cell.get("text") or "").replace("\n", "<br>")
                    rs = int(cell.get("rowspan", 1) or 1)
                    cs = int(cell.get("colspan", 1) or 1)
                    align = str(cell.get("align") or "").strip().lower()
                    attrs = (f' rowspan="{rs}"' if rs > 1 else "") + (f' colspan="{cs}"' if cs > 1 else "")
                    if align in ("left", "center", "right"):
                        attrs += f' style="text-align:{align};"'
                    tds.append(f"<{ctag}{attrs}>{txt}</{ctag}>")
                else:
                    tds.append(f"<{ctag}>{esc(cell or '').replace(chr(10), '<br>')}</{ctag}>")
            trs.append("<tr>" + "".join(tds) + "</tr>")
        secs.append(f"<{stag}>" + "".join(trs) + f"</{stag}>")
    tnotes = str(tbl.get("table_notes") or "").strip()
    n_html = f'<div class="tbl-note">{esc(tnotes).replace(chr(10), "<br>")}</div>' if tnotes else ""
    return f'<div class="tbl-wrap" style="{_simp_table_style(tbl)}">{cap_html}<table class="s-table">{"".join(secs)}</table>{n_html}</div>'


def _stamp_headers_footers(doc: pymupdf.Document, doc_title: str) -> None:
    total = len(doc)
    clean_t = re.sub(r"\s+", " ", doc_title).strip()[:48]
    for idx in range(1, total):
        page = doc[idx]
        w = float(page.rect.width)
        h = float(page.rect.height)
        is_land = w > h
        margin_x = 46 if is_land else 60
        hdr_y = 14 if is_land else 22
        ftr_y = h - (28 if is_land else 40)

        page.insert_textbox(
            pymupdf.Rect(margin_x, hdr_y, w - margin_x, hdr_y + 18),
            clean_t,
            fontsize=8.5,
            fontname="china-s",
            color=(0.39, 0.45, 0.54),
            align=pymupdf.TEXT_ALIGN_CENTER,
        )
        page.draw_line(
            pymupdf.Point(margin_x, hdr_y + 20),
            pymupdf.Point(w - margin_x, hdr_y + 20),
            color=(0.86, 0.89, 0.93),
            width=0.5,
        )
        page.insert_textbox(
            pymupdf.Rect(margin_x, ftr_y, w - margin_x, ftr_y + 18),
            f"第 {idx + 1} 页 / 共 {total} 页",
            fontsize=8.5,
            fontname="china-s",
            color=(0.39, 0.45, 0.54),
            align=pymupdf.TEXT_ALIGN_CENTER,
        )


def _resolve_toc(doc: pymupdf.Document, headings: List[Tuple[int, str]], title: str) -> List[List[Any]]:
    page_texts: List[List[str]] = []
    for i in range(len(doc)):
        p = doc[i]
        clip = pymupdf.Rect(0, 42, p.rect.width, max(45, p.rect.height - 42))
        lines = [re.sub(r"\s+", "", ln) for ln in p.get_text("text", clip=clip).splitlines() if ln.strip()]
        page_texts.append(lines)

    resolved: List[Tuple[int, str, int]] = [(1, title, 1)]
    cursor = 1 if len(doc) > 1 else 0
    for lvl, txt in headings:
        needle = re.sub(r"\s+", "", txt)
        if not needle:
            continue
        probe = needle[:20]
        found = cursor
        hit = False
        for pi in range(cursor, len(page_texts)):
            if any(ln.startswith(probe) for ln in page_texts[pi]):
                found = pi
                cursor = pi
                hit = True
                break
        if not hit:
            for pi in range(cursor, len(page_texts)):
                if probe in "".join(page_texts[pi]):
                    found = pi
                    cursor = pi
                    break
        resolved.append((lvl, txt, found + 1))
    return normalize_toc(resolved, len(doc), default_title=title)


def build_simp_pdf(
    work_dir: Path,
    out_pdf: Path,
    title: Optional[str] = None,
    author: str = "",
    start_page: int = 1,
    end_page: Optional[int] = None,
    chunk_size: int = 20,
    glossary_patch: Optional[Path] = None,
    dedup_scans: bool = True,
    browser_path: Optional[str] = None,
) -> Dict[str, Any]:
    """生成简体中文现代出版级精排全矢量 PDF。"""
    work_dir = work_dir.resolve()
    out_pdf = out_pdf.resolve()
    manifest = json.loads((work_dir / "manifest.json").read_text(encoding="utf-8"))
    total = int(manifest["total_pages"])
    end_p = min(total, end_page or total)
    browser = find_browser(browser_path)
    extra_patch = load_glossary_patch(glossary_patch)

    dup_map = detect_duplicate_adjacent_pages(work_dir, start_page, end_p) if dedup_scans else {}
    json_dir = work_dir / "json"

    doc_title = title or str(manifest.get("book_title_simp") or "简体精排阅读版")
    cover_sub = ""
    cover_auth = author
    cover_img_uri = ""

    flow_units: List[Dict[str, Any]] = []
    headings: List[Tuple[int, str]] = []

    for pno in range(start_page, end_p + 1):
        mp = manifest["pages"][str(pno)]
        jf = json_dir / f"page_{pno:04d}.json"
        if not jf.exists():
            raise FileNotFoundError(f"缺少第 {pno} 页 JSON: {jf}")
        trad_data = json.loads(jf.read_text(encoding="utf-8"))
        data = convert_page_to_simp(trad_data, extra_patch=extra_patch)
        ptype = str(data.get("page_type") or "vertical_single")
        src_img = resolve_page_image(work_dir, mp)
        pnum = str(data.get("page_number_label") or "").strip()
        p_tag = f"原书 P{pno}" + (f" · 印页 {pnum}" if pnum else "")

        if ptype == "cover":
            if not title and data.get("cover_title"):
                doc_title = str(data["cover_title"])
            cover_sub = str(data.get("subtitle") or "")
            if not cover_auth and data.get("author"):
                cover_auth = str(data["author"])
            img_p = crop_image_lossless(work_dir, src_img, pno, data.get("orig_crop_bbox"), rotate_cw=0, tag="cover_s")
            if img_p:
                cover_img_uri = img_p.as_uri()
            continue

        if ptype == "blank":
            continue

        if pno in dup_map:
            orig_p = dup_map[pno]
            flow_units.append(
                {
                    "type": "html",
                    "html": f'<div class="pg-marker">〔注：原扫描件 P{pno} 与前页 P{orig_p} 为同一书页重复拍摄，简体阅读版已自动去重〕</div>',
                    "is_para": False,
                }
            )
            continue

        if ptype == "diagram_or_map":
            rot = int(data.get("rotate_for_reading") or 0)
            img_p = crop_image_lossless(work_dir, src_img, pno, data.get("orig_crop_bbox"), rotate_cw=rot, tag="diag_s")
            title_t = str(data.get("title") or f"附图（{p_tag}）").strip()
            cap_t = str(data.get("caption") or "").strip()
            ext_t = str(data.get("extracted_text") or "").strip()
            subt = str(data.get("subtype") or "")
            full_cap = f"{title_t}" + (f" —— {cap_t}" if cap_t else "") + f" 〔{p_tag}〕"
            headings.append((1 if subt == "calligraphy" else 2, title_t))

            is_wide_img = False
            if img_p and img_p.exists():
                with Image.open(img_p) as im_chk:
                    iw, ih = im_chk.size
                    is_wide_img = iw > ih * 1.15

            hid = f'<div class="hidden-ocr">{esc(title_t)} {esc(cap_t)} {esc(ext_t)}</div>'
            if img_p:
                if is_wide_img:
                    frag = (
                        f'<div class="land-wrap">{hid}'
                        f'<img src="{img_p.as_uri()}" alt="{esc(title_t)}">'
                        f'<figcaption class="s-cap">{esc(full_cap)}</figcaption></div>'
                    )
                else:
                    frag = (
                        f'<div class="pg-marker">〔{esc(p_tag)}〕</div>'
                        f'<figure class="s-fig full-port">{hid}'
                        f'<img src="{img_p.as_uri()}" alt="{esc(title_t)}">'
                        f'<figcaption class="s-cap">{esc(full_cap)}</figcaption></figure>'
                    )
                flow_units.append({"type": "html", "html": frag, "is_para": False})
            continue

        if ptype == "wide_html_table":
            t_title = str(data.get("table_title") or data.get("table_number") or f"附表（{p_tag}）").strip()
            headings.append((2, t_title))
            frag = f'<div class="pg-marker">〔{esc(p_tag)}〕</div>' + render_simp_table(data)
            flow_units.append({"type": "html", "html": frag, "is_para": False})
            continue

        blocks = list(data.get("blocks") or [])
        first_is_cont = (
            bool(blocks)
            and isinstance(blocks[0], dict)
            and blocks[0].get("kind") == "paragraph"
            and blocks[0].get("indent_chars") == 0
            and bool(flow_units)
            and flow_units[-1].get("is_para") is True
        )
        if not first_is_cont:
            flow_units.append({"type": "html", "html": f'<div class="pg-marker">〔{esc(p_tag)}〕</div>', "is_para": False})

        fig_i = 0
        for bi, blk in enumerate(blocks):
            if not isinstance(blk, dict):
                continue
            kind = str(blk.get("kind") or "paragraph")
            txt = str(blk.get("text") or "").strip()

            if kind in ("title", "chapter_title"):
                lvl = max(1, min(3, int(blk.get("level", 1) or 1)))
                if txt:
                    headings.append((lvl, txt))
                    flow_units.append({"type": "html", "html": f'<h{lvl} class="sh{lvl}">{esc(txt)}</h{lvl}>', "is_para": False})
            elif kind in ("section_title", "heading"):
                lvl = max(2, min(4, int(blk.get("level", 2) or 2)))
                if txt:
                    headings.append((lvl, txt))
                    flow_units.append({"type": "html", "html": f'<h{lvl} class="sh{lvl}">{esc(txt)}</h{lvl}>', "is_para": False})
            elif kind == "toc_entry":
                lvl = max(1, min(4, int(blk.get("level", 1) or 1)))
                pad = (lvl - 1) * 14
                pref = str(blk.get("page_ref") or "").strip()
                dots = '<span class="s-toc-dots"></span>' if pref else ""
                pg_s = f'<span class="s-toc-pg">{esc(pref)}</span>' if pref else ""
                wt = "font-weight:700;" if lvl == 1 else ""
                flow_units.append(
                    {
                        "type": "html",
                        "html": f'<div class="s-toc-row" style="padding-left:{pad}pt; {wt}"><span>{esc(txt)}</span>{dots}{pg_s}</div>',
                        "is_para": False,
                    }
                )
            elif kind == "signature":
                if txt:
                    flow_units.append({"type": "html", "html": f'<div class="s-sig">{esc(txt)}</div>', "is_para": False})
            elif kind == "list_item":
                mk = str(blk.get("marker") or "•").strip()
                full_t = f"{mk} {txt}" if mk and not txt.startswith(mk) else txt
                if full_t:
                    flow_units.append({"type": "html", "html": f'<div class="s-list">{esc(full_t)}</div>', "is_para": False})
            elif kind == "quote":
                if txt:
                    flow_units.append({"type": "html", "html": f'<div class="s-quote">{esc(txt).replace(chr(10), "<br>")}</div>', "is_para": False})
            elif kind in ("footnote", "small_note"):
                if txt:
                    flow_units.append({"type": "html", "html": f'<div class="s-note">{esc(txt).replace(chr(10), "<br>")}</div>', "is_para": False})
            elif kind in ("html_table", "table"):
                t_t = str(blk.get("table_title") or blk.get("table_number") or "").strip()
                if t_t:
                    headings.append((3, t_t))
                flow_units.append({"type": "html", "html": render_simp_table(blk), "is_para": False})
            elif kind in ("figure", "diagram_or_map"):
                fig_i += 1
                bbox = blk.get("image_crop_bbox") if blk.get("image_crop_bbox") is not None else blk.get("orig_crop_bbox")
                img_p = crop_image_lossless(work_dir, src_img, pno, bbox, rotate_cw=0, tag=f"inls{fig_i}")
                cap = str(blk.get("caption") or blk.get("title") or f"插图（{p_tag}）").strip()
                ext = str(blk.get("extracted_text") or "").strip()
                if img_p:
                    hid = f'<div class="hidden-ocr">{esc(ext)}</div>' if ext else ""
                    flow_units.append(
                        {
                            "type": "html",
                            "html": (
                                f'<figure class="s-fig">{hid}'
                                f'<img src="{img_p.as_uri()}" alt="{esc(cap)}">'
                                f'<figcaption class="s-cap">{esc(cap)}</figcaption></figure>'
                            ),
                            "is_para": False,
                        }
                    )
            else:
                if not txt:
                    continue
                if bi == 0 and first_is_cont:
                    flow_units[-1]["text"] += f'<span class="inline-pg">〔{esc(p_tag)}〕</span>' + esc(txt).replace("\n", "<br>")
                else:
                    flow_units.append({"type": "para", "text": esc(txt).replace("\n", "<br>"), "is_para": True})

    frags: List[str] = [f'<p class="sp">{u["text"]}</p>' if u["type"] == "para" else u["html"] for u in flow_units]

    sub_line = " · ".join(x for x in (cover_sub, cover_auth) if x)
    thumb_html = f'<div class="cover-orig-thumb"><img src="{cover_img_uri}" alt="原书封面"></div>' if cover_img_uri else ""
    cover_html = (
        '<section class="cover-page">'
        '<div class="cover-rule"></div>'
        f'<div class="cover-title">{esc(doc_title)}</div>'
        + (f'<div class="cover-sub">{esc(sub_line)}</div>' if sub_line else "")
        + '<div class="cover-rule"></div>'
        + thumb_html
        + '<div class="cover-badge">简体中文精校出版排版版 · 高清等比插图 · 全文可检索</div>'
        + "</section>"
    )

    out_pdf.parent.mkdir(parents=True, exist_ok=True)
    tmp_dir = Path(tempfile.mkdtemp(prefix=".chunks_simp_", dir=str(work_dir)))
    part_pdfs: List[Path] = []
    try:
        def _render_part(name: str, body_html: str) -> Path:
            hp = tmp_dir / f"{name}.html"
            pp = tmp_dir / f"{name}.pdf"
            hp.write_text(
                f"<!DOCTYPE html><html lang='zh-CN'><head><meta charset='utf-8'><style>{SIMP_CSS}</style></head>"
                f"<body>{body_html}</body></html>",
                encoding="utf-8",
            )
            print_chunk_pdf(browser, hp, pp, work_dir)
            gc.collect()
            return pp

        part_pdfs.append(_render_part("part_000_cover", cover_html))
        step = max(200, int(chunk_size) * 12)
        for ci, st in enumerate(range(0, len(frags), step), start=1):
            part_pdfs.append(_render_part(f"part_{ci:03d}", "\n".join(frags[st : st + step])))

        prev_acc: Optional[Path] = None
        merged = pymupdf.open()
        try:
            for idx_cp, cp in enumerate(part_pdfs):
                sub = pymupdf.open(str(cp))
                merged.insert_pdf(sub)
                sub.close()
                pymupdf.TOOLS.store_shrink(100)
                if (idx_cp + 1) % 5 == 0 and (idx_cp + 1) < len(part_pdfs):
                    next_acc = tmp_dir / f"acc_{idx_cp:03d}.pdf"
                    merged.save(str(next_acc), deflate=True, garbage=2)
                    merged.close()
                    if prev_acc and prev_acc.exists():
                        prev_acc.unlink(missing_ok=True)
                    prev_acc = next_acc
                    gc.collect()
                    merged = pymupdf.open(str(next_acc))

            _stamp_headers_footers(merged, doc_title)
            toc = _resolve_toc(merged, headings, doc_title)
            merged.set_toc(toc)
            merged.set_metadata(
                {
                    "title": f"{doc_title}（简体精排阅读版）",
                    "author": cover_auth,
                    "subject": "高精度多模态视觉精读简体精排出版版",
                }
            )
            merged.save(str(out_pdf), deflate=True, garbage=3)
            out_pages = len(merged)
        finally:
            merged.close()
    finally:
        shutil.rmtree(tmp_dir, ignore_errors=True)

    return {
        "ok": True,
        "out_pdf": str(out_pdf),
        "pages": out_pages,
        "bytes": out_pdf.stat().st_size,
        "toc_entries": len(toc),
        "deduped_pages": sorted(dup_map.keys()),
    }
