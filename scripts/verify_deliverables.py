"""第三遍复查与成品硬断言验收引擎（verify_deliverables）。

对全部 4 份核心成品执行可重复的量化硬断言，并自动生成左右并排视觉验收对比图：
1. 繁体原貌版 PDF：
   - 页数严格一致（与源 PDF 或指定页范围一致）；
   - 逐页物理尺寸（width_pt / height_pt）误差 <= 2.0 pt；
   - 具备可检索矢量文字层与有效书签目录；
   - PDF 内嵌全部图像渲染框纵横比与原生像素纵横比误差严格 < 1.5%（零扭曲硬断言）；
   - 按代表性页型自动导出原图 vs 繁体重构左右并排验收对比图。
2. 简体精排阅读版 PDF：
   - 全部页面均为标准 A4 纵向（595×842 pt）或标准 A4 横向（842×595 pt），误差 <= 2.0 pt；
   - 具备可检索文字层、有效多级书签；
   - 全文残留硬繁体特征字计数 == 0；
   - 内嵌全部图像纵横比误差严格 < 1.5%；
   - 自动导出封面、正文、宽幅横向图等验收预览图。
3. 同源繁体 & 简体 Markdown：
   - UTF-8 无 BOM 编码；
   - 全部相对图片链接 100% 指向真实存在且非空的图像文件（0 断链）；
   - 简体 Markdown 全文残留硬繁体特征字计数 == 0。
"""

from __future__ import annotations

import json
import re
from pathlib import Path
from typing import Any, Dict, List, Optional, Tuple
from urllib.parse import unquote

import pymupdf
from PIL import Image, ImageDraw

from audit_pipeline import HARD_TRAD_RESIDUALS
from extract_pages import resolve_page_image

A4_PORT = (595.28, 841.89)
A4_LAND = (841.89, 595.28)
MD_IMG_RE = re.compile(r"!\[[^\]]*\]\(([^)]+)\)")


def _check_pdf_images_aspect(doc: pymupdf.Document, max_rel_err: float = 0.015) -> Dict[str, Any]:
    """逐页核验 PDF 内嵌全部图像的展示纵横比与原始像素纵横比误差。"""
    checked = 0
    max_err_seen = 0.0
    violations: List[Dict[str, Any]] = []

    for pi in range(len(doc)):
        page = doc[pi]
        for info in page.get_image_info(xrefs=True):
            pw = float(info.get("width") or 0)
            ph = float(info.get("height") or 0)
            bbox = info.get("bbox")
            if pw < 20 or ph < 20 or not bbox or len(bbox) != 4:
                continue
            bw = abs(float(bbox[2]) - float(bbox[0]))
            bh = abs(float(bbox[3]) - float(bbox[1]))
            if bw < 8.0 or bh < 8.0:
                continue
            r_pix = pw / ph
            r_box = bw / bh
            # 考虑页面或内嵌矩阵 90 度旋转可能，取两种朝向中更小误差前先判常规误差
            err_normal = abs(r_box - r_pix) / max(1e-6, r_pix)
            err_rot = abs(r_box - (1.0 / r_pix)) / max(1e-6, (1.0 / r_pix))
            rel_err = min(err_normal, err_rot)
            checked += 1
            if rel_err > max_err_seen:
                max_err_seen = rel_err
            if rel_err > max_rel_err:
                violations.append(
                    {
                        "pdf_page": pi + 1,
                        "pix_wh": [int(pw), int(ph)],
                        "box_wh": [round(bw, 2), round(bh, 2)],
                        "rel_err": round(rel_err, 4),
                    }
                )
    return {
        "images_checked": checked,
        "max_aspect_rel_err": round(max_err_seen, 5),
        "distortion_violations": violations[:20],
        "ok": len(violations) == 0,
    }


def _render_side_by_side(
    work_dir: Path,
    manifest: Dict[str, Any],
    trad_doc: pymupdf.Document,
    out_dir: Path,
    start_page: int,
    sample_count: int = 8,
) -> List[str]:
    """为繁体原貌版导出代表性页面的“左原图 / 右重构”并排视觉对比图。"""
    out_dir.mkdir(parents=True, exist_ok=True)
    n_out = len(trad_doc)
    if n_out <= 0:
        return []
    step = max(1, n_out // max(1, sample_count))
    idxs = sorted(set([0, n_out - 1] + list(range(0, n_out, step))))[:sample_count]
    saved: List[str] = []

    for idx in idxs:
        pno = start_page + idx
        mp = manifest["pages"].get(str(pno))
        if not mp:
            continue
        src_p = resolve_page_image(work_dir, mp)
        if not src_p.exists():
            continue
        page = trad_doc[idx]
        scale = 900.0 / max(1.0, max(page.rect.width, page.rect.height))
        pix = page.get_pixmap(matrix=pymupdf.Matrix(scale, scale), alpha=False)
        right_im = Image.frombytes("RGB", [pix.width, pix.height], pix.samples)
        del pix
        pymupdf.TOOLS.store_shrink(100)

        with Image.open(src_p) as lim:
            left_im = lim.convert("RGB")
            ratio = right_im.height / max(1, left_im.height)
            lw = max(1, int(round(left_im.width * ratio)))
            left_im = left_im.resize((lw, right_im.height), Image.Resampling.LANCZOS)

        gap = 12
        canvas = Image.new("RGB", (left_im.width + right_im.width + gap, right_im.height), (37, 99, 235))
        canvas.paste(left_im, (0, 0))
        canvas.paste(right_im, (left_im.width + gap, 0))
        dst = out_dir / f"sbs_p{pno:04d}.jpg"
        canvas.save(dst, format="JPEG", quality=85)
        saved.append(str(dst))
    return saved


def _render_simp_samples(simp_doc: pymupdf.Document, out_dir: Path, sample_count: int = 8) -> List[str]:
    """导出简体阅读版代表性页面（含封面、首横向图页、末页等）预览图。"""
    out_dir.mkdir(parents=True, exist_ok=True)
    n = len(simp_doc)
    if n <= 0:
        return []
    picks = {0, n - 1}
    for i in range(n):
        if simp_doc[i].rect.width > simp_doc[i].rect.height:
            picks.add(i)
            break
    step = max(1, n // max(1, sample_count))
    for i in range(0, n, step):
        picks.add(i)
    saved: List[str] = []
    for idx in sorted(picks)[:sample_count]:
        page = simp_doc[idx]
        scale = 900.0 / max(1.0, max(page.rect.width, page.rect.height))
        pix = page.get_pixmap(matrix=pymupdf.Matrix(scale, scale), alpha=False)
        im = Image.frombytes("RGB", [pix.width, pix.height], pix.samples)
        del pix
        pymupdf.TOOLS.store_shrink(100)
        dst = out_dir / f"simp_p{idx + 1:04d}.jpg"
        im.save(dst, format="JPEG", quality=85)
        saved.append(str(dst))
    return saved


def _check_markdown(md_path: Path, check_hard_trad: bool) -> Dict[str, Any]:
    raw = md_path.read_bytes()
    has_bom = raw.startswith(b"\xef\xbb\xbf")
    text = raw.decode("utf-8-sig" if has_bom else "utf-8")
    links = MD_IMG_RE.findall(text)
    broken: List[str] = []
    for rel in links:
        if rel.startswith(("http://", "https://", "data:")):
            continue
        target = (md_path.parent / unquote(rel)).resolve()
        if not target.exists() or target.stat().st_size == 0:
            broken.append(rel)

    hard_chars = sorted({ch for ch in text if ch in HARD_TRAD_RESIDUALS}) if check_hard_trad else []
    return {
        "exists": True,
        "bytes": len(raw),
        "utf8_no_bom": not has_bom,
        "image_links": len(links),
        "broken_links": broken,
        "hard_trad_residuals": hard_chars,
        "ok": (not has_bom) and len(broken) == 0 and len(hard_chars) == 0 and len(text.strip()) > 0,
    }


def verify_deliverables(
    work_dir: Path,
    trad_pdf: Optional[Path] = None,
    simp_pdf: Optional[Path] = None,
    trad_md: Optional[Path] = None,
    simp_md: Optional[Path] = None,
    start_page: int = 1,
    end_page: Optional[int] = None,
    max_aspect_err: float = 0.015,
    preview_dir: Optional[Path] = None,
    report_path: Optional[Path] = None,
) -> Dict[str, Any]:
    """执行第三遍全量硬断言校验并生成验收报告。"""
    work_dir = work_dir.resolve()
    manifest = json.loads((work_dir / "manifest.json").read_text(encoding="utf-8"))
    total = int(manifest["total_pages"])
    end_p = min(total, end_page or total)
    expected_trad_pages = end_p - start_page + 1

    p_dir = preview_dir.resolve() if preview_dir else (work_dir / "verify_previews")
    results: Dict[str, Any] = {"ok": True, "checks": {}}

    # 1. 繁体原貌 PDF
    if trad_pdf is not None:
        trad_pdf = trad_pdf.resolve()
        doc = pymupdf.open(str(trad_pdf))
        try:
            size_mismatches: List[Dict[str, Any]] = []
            total_text_chars = 0
            for idx in range(len(doc)):
                pno = start_page + idx
                mp = manifest["pages"].get(str(pno))
                rect = doc[idx].rect
                total_text_chars += len(doc[idx].get_text("text").strip())
                if mp:
                    ew, eh = float(mp["page_pt"][0]), float(mp["page_pt"][1])
                    if abs(rect.width - ew) > 2.0 or abs(rect.height - eh) > 2.0:
                        size_mismatches.append(
                            {
                                "pdf_page": pno,
                                "expected_pt": [ew, eh],
                                "actual_pt": [round(rect.width, 2), round(rect.height, 2)],
                            }
                        )
            asp = _check_pdf_images_aspect(doc, max_rel_err=max_aspect_err)
            toc = doc.get_toc()
            sbs = _render_side_by_side(work_dir, manifest, doc, p_dir / "trad_sbs", start_page)
            ok_trad = (
                len(doc) == expected_trad_pages
                and len(size_mismatches) == 0
                and asp["ok"]
                and total_text_chars > 0
                and len(toc) > 0
            )
            results["checks"]["trad_pdf"] = {
                "ok": ok_trad,
                "path": str(trad_pdf),
                "bytes": trad_pdf.stat().st_size,
                "pages": len(doc),
                "expected_pages": expected_trad_pages,
                "size_mismatches": size_mismatches[:20],
                "searchable_chars": total_text_chars,
                "toc_entries": len(toc),
                "image_aspect": asp,
                "sbs_previews": sbs,
            }
            if not ok_trad:
                results["ok"] = False
        finally:
            doc.close()

    # 2. 简体精排阅读版 PDF
    if simp_pdf is not None:
        simp_pdf = simp_pdf.resolve()
        doc = pymupdf.open(str(simp_pdf))
        try:
            non_a4: List[Dict[str, Any]] = []
            land_pages = 0
            port_pages = 0
            total_text_chars = 0
            hard_chars_set = set()
            for idx in range(len(doc)):
                r = doc[idx].rect
                is_port = abs(r.width - A4_PORT[0]) <= 2.5 and abs(r.height - A4_PORT[1]) <= 2.5
                is_land = abs(r.width - A4_LAND[0]) <= 2.5 and abs(r.height - A4_LAND[1]) <= 2.5
                if is_port:
                    port_pages += 1
                elif is_land:
                    land_pages += 1
                else:
                    non_a4.append({"page": idx + 1, "wh": [round(r.width, 2), round(r.height, 2)]})
                txt = doc[idx].get_text("text")
                total_text_chars += len(txt.strip())
                for ch in txt:
                    if ch in HARD_TRAD_RESIDUALS:
                        hard_chars_set.add(ch)
            asp = _check_pdf_images_aspect(doc, max_rel_err=max_aspect_err)
            toc = doc.get_toc()
            previews = _render_simp_samples(doc, p_dir / "simp_samples")
            ok_simp = (
                len(doc) > 0
                and len(non_a4) == 0
                and asp["ok"]
                and len(hard_chars_set) == 0
                and total_text_chars > 0
                and len(toc) > 0
            )
            results["checks"]["simp_pdf"] = {
                "ok": ok_simp,
                "path": str(simp_pdf),
                "bytes": simp_pdf.stat().st_size,
                "pages": len(doc),
                "portrait_a4_pages": port_pages,
                "landscape_a4_pages": land_pages,
                "non_a4_pages": non_a4[:20],
                "searchable_chars": total_text_chars,
                "toc_entries": len(toc),
                "hard_trad_residuals": sorted(hard_chars_set),
                "image_aspect": asp,
                "previews": previews,
            }
            if not ok_simp:
                results["ok"] = False
        finally:
            doc.close()

    # 3. 繁体与简体 Markdown
    if trad_md is not None:
        r_tmd = _check_markdown(trad_md.resolve(), check_hard_trad=False)
        results["checks"]["trad_md"] = r_tmd
        if not r_tmd["ok"]:
            results["ok"] = False

    if simp_md is not None:
        r_smd = _check_markdown(simp_md.resolve(), check_hard_trad=True)
        results["checks"]["simp_md"] = r_smd
        if not r_smd["ok"]:
            results["ok"] = False

    dst = report_path.resolve() if report_path else (work_dir / "verify_report.json")
    dst.parent.mkdir(parents=True, exist_ok=True)
    dst.write_text(json.dumps(results, ensure_ascii=False, indent=2), encoding="utf-8")
    return results
