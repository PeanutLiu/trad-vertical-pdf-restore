"""同源繁体 & 简体双语 Markdown 导出器与共享高清插图包打包器（零硬编码通用版）。"""

from __future__ import annotations

import html
import json
import shutil
import zipfile
from pathlib import Path
from typing import Any, Dict, List, Optional
from urllib.parse import quote

from convert_t2s import convert_page_to_simp, load_glossary_patch
from extract_pages import resolve_page_image
from render_simp_pdf import detect_duplicate_adjacent_pages
from render_trad_pdf import crop_image_lossless


def _has_spans(rows: List[List[Any]]) -> bool:
    for row in rows:
        for cell in row:
            if isinstance(cell, dict):
                if int(cell.get("rowspan", 1) or 1) > 1 or int(cell.get("colspan", 1) or 1) > 1:
                    return True
    return False


def render_table_md(tbl: Dict[str, Any]) -> str:
    thead = list(tbl.get("thead_rows") or [])
    tbody = list(tbl.get("tbody_rows") or [])
    tfoot = list(tbl.get("tfoot_rows") or [])
    all_rows = thead + tbody + tfoot
    if not all_rows:
        return ""
    lines: List[str] = []
    title_str = " ".join(
        x for x in (str(tbl.get("table_number") or "").strip(), str(tbl.get("table_title") or "").strip()) if x
    )
    if title_str:
        lines.append(f"**{title_str}**\n")
    if _has_spans(all_rows) or len(thead) > 1:
        hl = ["<table>"]
        for stag, rows in (("thead", thead), ("tbody", tbody), ("tfoot", tfoot)):
            if not rows:
                continue
            ctag = "th" if stag == "thead" else "td"
            hl.append(f"  <{stag}>")
            for row in rows:
                cs = []
                for cell in row:
                    if isinstance(cell, dict):
                        t = html.escape(str(cell.get("text") or ""), quote=True).replace("\n", "<br>")
                        rs = int(cell.get("rowspan", 1) or 1)
                        cl = int(cell.get("colspan", 1) or 1)
                        at = (f' rowspan="{rs}"' if rs > 1 else "") + (f' colspan="{cl}"' if cl > 1 else "")
                        cs.append(f"<{ctag}{at}>{t}</{ctag}>")
                    else:
                        t = html.escape(str(cell or ""), quote=True).replace("\n", "<br>")
                        cs.append(f"<{ctag}>{t}</{ctag}>")
                hl.append("    <tr>" + "".join(cs) + "</tr>")
            hl.append(f"  </{stag}>")
        hl.append("</table>")
        lines.append("\n".join(hl))
    else:
        def row_vals(r: List[Any]) -> List[str]:
            return [
                str(c.get("text", "") if isinstance(c, dict) else (c or "")).replace("|", "\\|").replace("\n", "<br>").strip()
                for c in r
            ]

        hdr = row_vals(all_rows[0])
        brows = [row_vals(r) for r in all_rows[1:]]
        nc = max([len(hdr)] + [len(r) for r in brows])
        hdr += [""] * (nc - len(hdr))
        lines.append("| " + " | ".join(hdr) + " |")
        lines.append("| " + " | ".join(["---"] * nc) + " |")
        for r in brows:
            lines.append("| " + " | ".join(r + [""] * (nc - len(r))) + " |")
    tnotes = str(tbl.get("table_notes") or "").strip()
    if tnotes:
        lines.append(f"\n> {tnotes}")
    return "\n".join(lines)


def _export_asset(
    work_dir: Path,
    src_img: Path,
    pno: int,
    bbox: Optional[List[float]],
    rot_cw: int,
    assets_dir: Path,
    fname: str,
) -> Optional[str]:
    cached = crop_image_lossless(work_dir, src_img, pno, bbox, rotate_cw=rot_cw, tag=Path(fname).stem)
    if not cached or not cached.exists():
        return None
    assets_dir.mkdir(parents=True, exist_ok=True)
    dst = assets_dir / fname
    shutil.copy2(cached, dst)
    return f"{assets_dir.name}/{quote(fname)}"


def export_one_md(
    work_dir: Path,
    mode: str,
    out_md: Path,
    assets_dir: Path,
    title: Optional[str] = None,
    start_page: int = 1,
    end_page: Optional[int] = None,
    glossary_patch: Optional[Path] = None,
    dedup_scans: bool = True,
) -> Dict[str, Any]:
    """导出繁体（mode='trad'）或简体（mode='simp'）同源 Markdown。"""
    work_dir = work_dir.resolve()
    out_md = out_md.resolve()
    assets_dir = assets_dir.resolve()
    manifest = json.loads((work_dir / "manifest.json").read_text(encoding="utf-8"))
    total = int(manifest["total_pages"])
    end_p = min(total, end_page or total)
    is_simp = mode == "simp"
    extra_patch = load_glossary_patch(glossary_patch) if is_simp else []
    dup_map = detect_duplicate_adjacent_pages(work_dir, start_page, end_p) if (is_simp and dedup_scans) else {}

    base_title = title or str(manifest.get("book_title_simp" if is_simp else "book_title_trad") or "Document")
    doc_title = f"{base_title}（简体精校版）" if is_simp else f"{base_title}（繁體精校版）"
    sections: List[str] = [f"# {doc_title}"]
    img_count = 0
    json_dir = work_dir / "json"

    for pno in range(start_page, end_p + 1):
        mp = manifest["pages"][str(pno)]
        jf = json_dir / f"page_{pno:04d}.json"
        if not jf.exists():
            raise FileNotFoundError(f"缺少第 {pno} 页 JSON: {jf}")
        raw_data = json.loads(jf.read_text(encoding="utf-8"))
        data = convert_page_to_simp(raw_data, extra_patch=extra_patch) if is_simp else raw_data
        ptype = str(data.get("page_type") or "vertical_single")
        src_img = resolve_page_image(work_dir, mp)
        pnum = str(data.get("page_number_label") or "").strip()
        p_label = f"PDF P{pno}" + (
            f"｜原書頁碼 {pnum}" if (not is_simp and pnum) else (f"｜原书页码 {pnum}" if pnum else "")
        )

        if ptype == "blank":
            continue

        if is_simp and pno in dup_map:
            orig_p = dup_map[pno]
            sections.append(
                f"---\n\n<!-- PDF Page {pno} (Duplicate of P{orig_p}) -->\n"
                f"<sub>〔注：原扫描件 P{pno} 与前页 P{orig_p} 为同一书页重复拍摄，简体版已自动去重〕</sub>"
            )
            continue

        chunks: List[str] = [f"---\n\n<!-- PDF Page {pno} -->\n<sub>{p_label}</sub>"]

        if ptype == "cover":
            ct = str(data.get("cover_title") or "")
            sub = str(data.get("subtitle") or "")
            auth = str(data.get("author") or "")
            rel = _export_asset(work_dir, src_img, pno, data.get("orig_crop_bbox"), 0, assets_dir, f"p{pno:04d}_cover.jpg")
            if ct:
                chunks.append(f"## {ct}")
            if sub or auth:
                chunks.append(f"**{sub}　{auth}**".strip())
            if rel:
                img_count += 1
                chunks.append(f"![{ct or '封面'}]({rel})")
            ext = str(data.get("extracted_text") or "").strip()
            if ext:
                chunks.append(f"> {ext}")
        elif ptype == "diagram_or_map":
            t = str(data.get("title") or f"附圖 P{pno}").strip()
            cap = str(data.get("caption") or "").strip()
            ext = str(data.get("extracted_text") or "").strip()
            rot = int(data.get("rotate_for_reading") or 0) if is_simp else 0
            fname = f"p{pno:04d}_rot{rot}.jpg" if rot else f"p{pno:04d}_orig.jpg"
            rel = _export_asset(work_dir, src_img, pno, data.get("orig_crop_bbox"), rot, assets_dir, fname)
            chunks.append(f"### {t}")
            if rel:
                img_count += 1
                alt = t.replace("[", "（").replace("]", "）")
                chunks.append(f"![{alt}]({rel})")
            if cap:
                chunks.append(f"*{cap}*")
            if ext:
                lbl = "图内文字摘录" if is_simp else "圖內文字摘錄"
                chunks.append(f"> **{lbl}**：{ext}")
        elif ptype == "wide_html_table":
            tmd = render_table_md(data)
            if tmd:
                chunks.append(tmd)
        else:
            fig_i = 0
            for blk in data.get("blocks") or []:
                if not isinstance(blk, dict):
                    continue
                kind = str(blk.get("kind") or "paragraph")
                txt = str(blk.get("text") or "").strip()
                if kind in ("title", "chapter_title"):
                    lvl = max(1, min(4, int(blk.get("level", 1) or 1)))
                    if txt:
                        chunks.append(f"{'#' * (lvl + 1)} {txt}")
                elif kind in ("section_title", "heading"):
                    lvl = max(2, min(5, int(blk.get("level", 2) or 2)))
                    if txt:
                        chunks.append(f"{'#' * (lvl + 1)} {txt}")
                elif kind == "toc_entry":
                    lvl = max(1, min(4, int(blk.get("level", 1) or 1)))
                    pref = str(blk.get("page_ref") or "").strip()
                    pad = "  " * (lvl - 1)
                    chunks.append(f"{pad}- {txt}" + (f" …… {pref}" if pref else ""))
                elif kind == "signature":
                    if txt:
                        chunks.append(f"> —— {txt}")
                elif kind == "list_item":
                    mk = str(blk.get("marker") or "-").strip()
                    if txt:
                        chunks.append(f"{mk} {txt}" if not txt.startswith(mk) else txt)
                elif kind == "quote":
                    if txt:
                        chunks.append("\n".join(f"> {ln}" for ln in txt.splitlines()))
                elif kind in ("footnote", "small_note"):
                    if txt:
                        chunks.append(f"> *{txt}*")
                elif kind in ("html_table", "table"):
                    tmd = render_table_md(blk)
                    if tmd:
                        chunks.append(tmd)
                elif kind in ("figure", "diagram_or_map"):
                    fig_i += 1
                    bbox = blk.get("image_crop_bbox") if blk.get("image_crop_bbox") is not None else blk.get("orig_crop_bbox")
                    rel = _export_asset(work_dir, src_img, pno, bbox, 0, assets_dir, f"p{pno:04d}_fig{fig_i:02d}.jpg")
                    cap = str(blk.get("caption") or blk.get("title") or f"插图 P{pno}").strip()
                    ext = str(blk.get("extracted_text") or "").strip()
                    if rel:
                        img_count += 1
                        chunks.append(f"![{cap.replace('[', '（').replace(']', '）')}]({rel})\n\n*{cap}*")
                    if ext:
                        lbl = "图内文字摘录" if is_simp else "圖內文字摘錄"
                        chunks.append(f"> **{lbl}**：{ext}")
                else:
                    if txt:
                        chunks.append(txt)

        sections.append("\n\n".join(chunks))

    out_md.parent.mkdir(parents=True, exist_ok=True)
    out_md.write_text("\n\n".join(sections).strip() + "\n", encoding="utf-8")
    return {
        "ok": True,
        "mode": mode,
        "out_md": str(out_md),
        "bytes": out_md.stat().st_size,
        "images_linked": img_count,
        "assets_dir": str(assets_dir),
    }


def pack_assets_zip(assets_dir: Path, zip_path: Path) -> Dict[str, Any]:
    """将 Markdown 同级 assets/ 图库无损打包为标准 ZIP（解压至 MD 同级即可零断链浏览）。"""
    assets_dir = assets_dir.resolve()
    zip_path = zip_path.resolve()
    files = sorted(p for p in assets_dir.glob("*") if p.is_file())
    zip_path.parent.mkdir(parents=True, exist_ok=True)
    with zipfile.ZipFile(zip_path, "w", compression=zipfile.ZIP_STORED) as zf:
        for f in files:
            zf.write(f, arcname=f"{assets_dir.name}/{f.name}")
    return {
        "ok": True,
        "zip_path": str(zip_path),
        "file_count": len(files),
        "bytes": zip_path.stat().st_size,
    }
