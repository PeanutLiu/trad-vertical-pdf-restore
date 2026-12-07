"""逐页与全量结构化 JSON 门禁校验器。

校验项目：
1. JSON 语法合法性、UTF-8 无 BOM 编码、pdf_page 与文件名一致、缺页检查；
2. page_type / block.kind 合法性与必填字段完整性；
3. HTML 表格（thead_rows / tbody_rows / tfoot_rows）rowspan/colspan 矩形网格严格闭合；
4. orig_crop_bbox / image_crop_bbox 归一化坐标越界与最小面积检查；
5. rotate_for_reading 角度合法性（0 / 90 / 180 / 270）；
6. 疑难字 [?] 定位汇总与繁体原文疑似混入大陆简化字预警。
"""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any, Dict, List, Optional, Tuple

VALID_PAGE_TYPES = {
    "cover",
    "toc",
    "vertical_single",
    "horizontal_single",
    "diagram_or_map",
    "wide_html_table",
    "blank",
}
VALID_BLOCK_KINDS = {
    "title",
    "chapter_title",
    "section_title",
    "heading",
    "paragraph",
    "signature",
    "list_item",
    "quote",
    "footnote",
    "small_note",
    "toc_entry",
    "html_table",
    "table",
    "figure",
    "diagram_or_map",
    "equation",
}

# 繁体竖排文献原文中不应出现的典型单向大陆简化特征字（已排除繁简同形及民国实印常用字）
STRICT_SIMP_SENTINELS = set(
    "战国军机飞击伤阵营团师总处长关卫厂广汉庆陕"
    "发这进还过对说请让时实业东车马鸟鱼龙凤"
    "轰袭联队御计统编织构设备检视报讯弹药敌伪华历载录书图页节条项类种别据约仅虽"
)


def parse_pages_arg(spec: str, total: int) -> List[int]:
    if not spec or spec.strip().lower() == "all":
        return list(range(1, total + 1))
    out: List[int] = []
    for part in spec.split(","):
        part = part.strip()
        if not part:
            continue
        if "-" in part:
            a, b = part.split("-", 1)
            out.extend(range(int(a), int(b) + 1))
        else:
            out.append(int(part))
    return sorted(set(p for p in out if 1 <= p <= total))


def validate_bbox(bbox: Any, label: str) -> List[str]:
    errs: List[str] = []
    if not isinstance(bbox, list) or len(bbox) != 4:
        return [f"{label}: bbox 必须为长度为 4 的列表，实为 {bbox!r}"]
    if not all(isinstance(v, (int, float)) and not isinstance(v, bool) for v in bbox):
        return [f"{label}: bbox 元素必须为数值，实为 {bbox!r}"]
    x0, y0, x1, y1 = [float(v) for v in bbox]
    if not (0.0 <= x0 < x1 <= 1.0 and 0.0 <= y0 < y1 <= 1.0):
        errs.append(f"{label}: bbox 越界或倒置 {bbox}")
    elif (x1 - x0) < 0.04 or (y1 - y0) < 0.04:
        errs.append(f"{label}: bbox 尺寸过小 {bbox}")
    return errs


def validate_table_grid(tbl: Dict[str, Any], label: str) -> List[str]:
    """校验合并单元格表格是否严格构成等宽闭合矩形网格。"""
    errs: List[str] = []
    all_rows = (
        list(tbl.get("thead_rows") or [])
        + list(tbl.get("tbody_rows") or [])
        + list(tbl.get("tfoot_rows") or [])
    )
    if not all_rows:
        return [f"{label}: 表格无任何行"]

    occupied: Dict[Tuple[int, int], bool] = {}
    row_widths: List[int] = []
    max_r = len(all_rows)

    for r_idx, row in enumerate(all_rows):
        if not isinstance(row, list):
            errs.append(f"{label} 第 {r_idx + 1} 行不是列表")
            continue
        c_idx = 0
        for cell in row:
            while occupied.get((r_idx, c_idx)):
                c_idx += 1
            if isinstance(cell, dict):
                rs = int(cell.get("rowspan", 1) or 1)
                cs = int(cell.get("colspan", 1) or 1)
            else:
                rs, cs = 1, 1
            if rs < 1 or cs < 1:
                errs.append(f"{label} 第 {r_idx + 1} 行 rowspan/colspan < 1")
                rs, cs = max(1, rs), max(1, cs)
            if r_idx + rs > max_r:
                errs.append(f"{label} 第 {r_idx + 1} 行单元格 rowspan={rs} 超出总行数 {max_r}")
            for dr in range(rs):
                for dc in range(cs):
                    pos = (r_idx + dr, c_idx + dc)
                    if occupied.get(pos):
                        errs.append(f"{label} 第 {r_idx + 1} 行第 {c_idx + 1} 列单元格与先前 rowspan 重叠")
                    occupied[pos] = True
            c_idx += cs
        while occupied.get((r_idx, c_idx)):
            c_idx += 1
        row_widths.append(c_idx)

    if len(set(row_widths)) > 1:
        errs.append(f"{label}: 各行列数不一致（非闭合矩形网格），各行列宽={row_widths[:12]}")
    return errs


def collect_all_text(data: Dict[str, Any]) -> str:
    """提取单页 JSON 中的全部有效文本字段。"""
    parts: List[str] = []
    for k in (
        "cover_title",
        "subtitle",
        "author",
        "title",
        "caption",
        "extracted_text",
        "running_header",
        "table_number",
        "table_title",
        "table_notes",
    ):
        v = data.get(k)
        if isinstance(v, str) and v.strip():
            parts.append(v)

    for blk in data.get("blocks") or []:
        if not isinstance(blk, dict):
            continue
        for k in ("text", "caption", "title", "extracted_text", "table_title", "table_number", "table_notes"):
            v = blk.get(k)
            if isinstance(v, str) and v.strip():
                parts.append(v)
        for sec in ("thead_rows", "tbody_rows", "tfoot_rows"):
            for row in blk.get(sec) or []:
                if isinstance(row, list):
                    for cell in row:
                        t = cell.get("text", "") if isinstance(cell, dict) else str(cell or "")
                        if t:
                            parts.append(t)

    for sec in ("thead_rows", "tbody_rows", "tfoot_rows"):
        for row in data.get(sec) or []:
            if isinstance(row, list):
                for cell in row:
                    t = cell.get("text", "") if isinstance(cell, dict) else str(cell or "")
                    if t:
                        parts.append(t)
    return "\n".join(parts)


def validate_single_page(work_dir: Path, pno: int) -> Tuple[List[str], List[str], Dict[str, Any]]:
    """校验单个 page_XXXX.json，返回 (errors, warnings, metadata)。"""
    errs: List[str] = []
    warns: List[str] = []
    jf = work_dir / "json" / f"page_{pno:04d}.json"
    if not jf.exists():
        return [f"P{pno:04d}: 缺失 JSON 文件"], [], {}

    raw_bytes = jf.read_bytes()
    if raw_bytes.startswith(b"\xef\xbb\xbf"):
        errs.append(f"P{pno:04d}: 文件包含 UTF-8 BOM，必须为无 BOM UTF-8")

    try:
        data = json.loads(raw_bytes.decode("utf-8-sig"))
    except Exception as exc:
        return [f"P{pno:04d}: JSON 解析失败: {exc}"], [], {}

    if data.get("pdf_page") != pno:
        errs.append(f"P{pno:04d}: pdf_page={data.get('pdf_page')} 与文件名不符")

    ptype = data.get("page_type")
    if ptype not in VALID_PAGE_TYPES:
        errs.append(f"P{pno:04d}: 非法 page_type={ptype!r}")

    if ptype == "cover":
        if not data.get("cover_title"):
            errs.append(f"P{pno:04d}: cover 缺少 cover_title")
        if data.get("orig_crop_bbox") is not None:
            errs.extend(validate_bbox(data["orig_crop_bbox"], f"P{pno:04d}.orig_crop_bbox"))
    elif ptype == "diagram_or_map":
        if not str(data.get("title") or "").strip():
            warns.append(f"P{pno:04d}: diagram_or_map 缺少 title")
        if data.get("orig_crop_bbox") is not None:
            errs.extend(validate_bbox(data["orig_crop_bbox"], f"P{pno:04d}.orig_crop_bbox"))
        rot = data.get("rotate_for_reading", 0)
        if rot not in (0, 90, 180, 270):
            errs.append(f"P{pno:04d}: rotate_for_reading={rot!r} 必须为 0/90/180/270")
        if not str(data.get("extracted_text") or "").strip():
            warns.append(f"P{pno:04d}: diagram_or_map 的 extracted_text 为空")
    elif ptype in ("vertical_single", "horizontal_single", "toc"):
        blocks = data.get("blocks")
        if not isinstance(blocks, list) or len(blocks) == 0:
            errs.append(f"P{pno:04d}: {ptype} 缺少非空 blocks")
        else:
            for bi, blk in enumerate(blocks):
                if not isinstance(blk, dict):
                    errs.append(f"P{pno:04d}.blocks[{bi}] 不是对象")
                    continue
                kind = blk.get("kind")
                if kind not in VALID_BLOCK_KINDS:
                    errs.append(f"P{pno:04d}.blocks[{bi}]: 非法 kind={kind!r}")
                if kind in ("html_table", "table"):
                    errs.extend(validate_table_grid(blk, f"P{pno:04d}.blocks[{bi}]"))
                elif kind in ("figure", "diagram_or_map"):
                    bbox = (
                        blk.get("image_crop_bbox")
                        if blk.get("image_crop_bbox") is not None
                        else blk.get("orig_crop_bbox")
                    )
                    errs.extend(validate_bbox(bbox, f"P{pno:04d}.blocks[{bi}].image_crop_bbox"))
    elif ptype == "wide_html_table":
        errs.extend(validate_table_grid(data, f"P{pno:04d}.wide_html_table"))

    all_txt = collect_all_text(data)
    q_count = all_txt.count("[?]")
    if q_count > 0:
        warns.append(f"P{pno:04d}: 含 {q_count} 处疑难字 [?] 需显微复核")

    simp_hits = sorted({ch for ch in all_txt if ch in STRICT_SIMP_SENTINELS})
    if len(simp_hits) >= 2:
        warns.append(f"P{pno:04d}: 繁体原文疑似混入简体字: {''.join(simp_hits[:15])}")

    if ptype != "blank" and len(all_txt.strip()) < 8:
        warns.append(f"P{pno:04d}: 非空白页文本极短（{len(all_txt.strip())} 字）")

    meta = {
        "page_type": ptype,
        "page_number_label": data.get("page_number_label"),
        "chars": len(all_txt),
        "q_count": q_count,
        "simp_hits": simp_hits,
    }
    return errs, warns, meta


def validate_work_dir(
    work_dir: Path,
    pages_spec: str = "all",
    partial: bool = False,
    report_path: Optional[Path] = None,
) -> Dict[str, Any]:
    """校验工作目录下指定范围或全部页面，返回结构化汇总。"""
    work_dir = work_dir.resolve()
    manifest_p = work_dir / "manifest.json"
    if manifest_p.exists():
        manifest = json.loads(manifest_p.read_text(encoding="utf-8"))
        total = int(manifest.get("total_pages") or 0)
    else:
        existing = sorted((work_dir / "json").glob("page_*.json"))
        total = max((int(p.stem.split("_")[1]) for p in existing), default=0)

    pages = parse_pages_arg(pages_spec, total) if total > 0 else []
    all_errs: List[str] = []
    all_warns: List[str] = []
    q_pages: List[int] = []
    simp_warn_pages: List[int] = []
    missing_pages: List[int] = []
    total_chars = 0

    for pno in pages:
        jf = work_dir / "json" / f"page_{pno:04d}.json"
        if not jf.exists():
            missing_pages.append(pno)
            if not partial:
                all_errs.append(f"P{pno:04d}: 缺失 JSON 文件")
            continue
        errs, warns, meta = validate_single_page(work_dir, pno)
        all_errs.extend(errs)
        all_warns.extend(warns)
        if meta:
            total_chars += meta["chars"]
            if meta["q_count"] > 0:
                q_pages.append(pno)
            if len(meta["simp_hits"]) >= 2:
                simp_warn_pages.append(pno)

    summary = {
        "ok": len(all_errs) == 0,
        "checked_pages": len(pages),
        "existing_pages": len(pages) - len(missing_pages),
        "missing_pages": missing_pages,
        "error_count": len(all_errs),
        "warning_count": len(all_warns),
        "total_chars": total_chars,
        "q_mark_pages": q_pages,
        "simp_warn_pages": simp_warn_pages,
        "errors": all_errs,
        "warnings": all_warns,
    }
    if report_path:
        report_path.parent.mkdir(parents=True, exist_ok=True)
        report_path.write_text(json.dumps(summary, ensure_ascii=False, indent=2), encoding="utf-8")
    return summary
