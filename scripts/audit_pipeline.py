"""第一遍（结构/连续性/重拍页/疑难字）与第二遍（全书图文 6x6 可视化拼图 + 繁简一对多语境）审计引擎。

设计原则：
1. 纯 Pillow + PyMuPDF + 标准库，零 OpenBLAS/NumPy/OpenCV，低内存主机也能一次全检数百页；
2. 第一遍审计输出逐页结构完整性、印页编号连续性、相邻 100% 重拍页检测、以及所有 [?] 疑难字明细清单；
3. 第二遍审计将全书所有 cover、diagram_or_map 与正文内嵌 figure 按 orig_crop_bbox / image_crop_bbox
   和 rotate_for_reading 实际裁切扶正后，拼合为带红标角标的 6×6 可视化全检大图（r2_diag_sheet_XX.jpg），
   供多模态模型或人工一眼核验无误裁、无倒置、无漏图；
4. 第二遍审计同步对全书简体转换结果执行“一对多敏感字词频 + 残留硬繁体字”扫描，协助制定或验证
   外挂 glossary_patch.json。
"""

from __future__ import annotations

import json
import re
from collections import Counter
from pathlib import Path
from typing import Any, Dict, List, Optional, Tuple

from PIL import Image, ImageDraw, ImageFont

from convert_t2s import convert_page_to_simp, load_glossary_patch
from extract_pages import resolve_page_image
from render_simp_pdf import detect_duplicate_adjacent_pages
from render_trad_pdf import crop_image_lossless
from validate_page import collect_all_text, validate_work_dir

# 简体输出中不应残留的典型严格繁体字（已排除繁简同形字及 瞭/乾/藉/覆 等合法多音/特定简体保留字）
HARD_TRAD_RESIDUALS = set(
    "戰國軍機飛擊傷陣營團師總處長關衛廠廣漢慶陝"
    "發這進還過對說請讓時實業東車馬鳥魚龍鳳"
    "轟襲聯隊禦計統編織構設備檢視報訊彈藥敵偽華歷載錄書圖頁節條項類種別據約僅雖"
    "砲礮鬪鬭闘僞爲眞衆羣綫衞敎啓喫汙滙祕畧麪凢囘刼効欵恊聨庻叅偹逺縂纇"
    "體從與無來會個們經為國學點現發進動種對樣開關過後頭間題問書畫電氣車馬門長見貝頁風飛食首香"
)

# 繁简一对多高发消歧字，便于二审按高频双字词排查专名/多音字误转
AMBIGUOUS_TRAD_CHARS = ("瞭", "覆", "復", "藉", "祇", "著", "乾", "係", "臺", "餘", "準", "並", "發", "髮", "歷", "曆", "徵", "症", "鬥", "斗", "松", "鬆", "鍾", "鐘")

_CN_DIGITS = {"〇": 0, "零": 0, "一": 1, "二": 2, "三": 3, "四": 4, "五": 5, "六": 6, "七": 7, "八": 8, "九": 9}


def _parse_page_label_num(label: str) -> Optional[int]:
    """尽力将阿拉伯或中文印刷页码解析为正整数，用于连续性参考。"""
    s = str(label or "").strip()
    if not s:
        return None
    m = re.search(r"\d+", s)
    if m:
        return int(m.group(0))
    # 简易中文数字解析（一 ~ 九百九十九）
    clean = re.sub(r"[^〇零一二三四五六七八九十百千]", "", s)
    if not clean:
        return None
    if all(ch in _CN_DIGITS for ch in clean):
        val = 0
        for ch in clean:
            val = val * 10 + _CN_DIGITS[ch]
        return val if val > 0 else None
    val = 0
    cur = 0
    for ch in clean:
        if ch in _CN_DIGITS:
            cur = _CN_DIGITS[ch]
        elif ch == "十":
            val += (cur if cur > 0 else 1) * 10
            cur = 0
        elif ch == "百":
            val += (cur if cur > 0 else 1) * 100
            cur = 0
        elif ch == "千":
            val += (cur if cur > 0 else 1) * 1000
            cur = 0
    val += cur
    return val if val > 0 else None


def run_audit_r1(
    work_dir: Path,
    report_path: Optional[Path] = None,
    pages_spec: str = "all",
) -> Dict[str, Any]:
    """第一遍复查：全量 JSON 校验 + 页型统计 + 页码连续性 + 相邻重拍页检测 + [?] 清单。"""
    work_dir = work_dir.resolve()
    val_summary = validate_work_dir(work_dir, pages_spec=pages_spec, partial=False)
    manifest = json.loads((work_dir / "manifest.json").read_text(encoding="utf-8"))
    total = int(manifest["total_pages"])
    json_dir = work_dir / "json"

    type_counts: Counter[str] = Counter()
    q_details: List[Dict[str, Any]] = []
    label_jumps: List[Dict[str, Any]] = []
    prev_num: Optional[int] = None
    prev_pno: Optional[int] = None

    for pno in range(1, total + 1):
        jf = json_dir / f"page_{pno:04d}.json"
        if not jf.exists():
            continue
        data = json.loads(jf.read_text(encoding="utf-8"))
        ptype = str(data.get("page_type") or "unknown")
        type_counts[ptype] += 1

        txt = collect_all_text(data)
        if "[?]" in txt:
            snippets = []
            for m in re.finditer(r"\[\?\]", txt):
                s0 = max(0, m.start() - 12)
                s1 = min(len(txt), m.end() + 12)
                snippets.append(txt[s0:s1].replace("\n", " "))
            q_details.append({"pdf_page": pno, "count": len(snippets), "contexts": snippets[:10]})

        lbl = str(data.get("page_number_label") or "").strip()
        num = _parse_page_label_num(lbl)
        if num is not None:
            if prev_num is not None and prev_pno is not None and (pno - prev_pno) == 1:
                diff = num - prev_num
                if diff not in (1, 2) and num > 1:
                    label_jumps.append(
                        {
                            "from_pdf_page": prev_pno,
                            "to_pdf_page": pno,
                            "from_label": prev_num,
                            "to_label": num,
                            "delta": diff,
                        }
                    )
            prev_num = num
            prev_pno = pno

    dup_map = detect_duplicate_adjacent_pages(work_dir, 1, total)

    report = {
        "ok": val_summary["ok"],
        "total_pages": total,
        "error_count": val_summary["error_count"],
        "warning_count": val_summary["warning_count"],
        "total_chars": val_summary["total_chars"],
        "page_type_counts": dict(type_counts),
        "duplicate_adjacent_pages": {str(k): v for k, v in sorted(dup_map.items())},
        "q_mark_total": sum(item["count"] for item in q_details),
        "q_mark_details": q_details,
        "page_label_jumps": label_jumps[:50],
        "simp_warn_pages": val_summary["simp_warn_pages"],
        "errors": val_summary["errors"],
        "warnings": val_summary["warnings"][:100],
    }

    dst = report_path.resolve() if report_path else (work_dir / "audit_r1_report.json")
    dst.parent.mkdir(parents=True, exist_ok=True)
    dst.write_text(json.dumps(report, ensure_ascii=False, indent=2), encoding="utf-8")
    return report


def _make_contact_sheets(
    items: List[Tuple[str, Path]],
    out_dir: Path,
    grid_cols: int = 6,
    grid_rows: int = 6,
    cell_w: int = 340,
    cell_h: int = 260,
) -> List[str]:
    """将全书裁切扶正后的插图拼合为 6×6 可视化全检拼图。"""
    out_dir.mkdir(parents=True, exist_ok=True)
    per_sheet = max(1, grid_cols * grid_rows)
    header_h = 26
    pad = 8
    sheet_paths: List[str] = []
    font = ImageFont.load_default()

    for s_idx in range(0, len(items), per_sheet):
        batch = items[s_idx : s_idx + per_sheet]
        rows_actual = (len(batch) + grid_cols - 1) // grid_cols
        canvas = Image.new(
            "RGB",
            (grid_cols * (cell_w + pad) + pad, rows_actual * (cell_h + header_h + pad) + pad),
            (241, 245, 249),
        )
        draw = ImageDraw.Draw(canvas)
        for bi, (label, img_p) in enumerate(batch):
            r = bi // grid_cols
            c = bi % grid_cols
            x0 = pad + c * (cell_w + pad)
            y0 = pad + r * (cell_h + header_h + pad)
            draw.rectangle([x0, y0, x0 + cell_w, y0 + cell_h + header_h], fill=(255, 255, 255), outline=(148, 163, 184))
            draw.rectangle([x0, y0, x0 + cell_w, y0 + header_h], fill=(30, 41, 59))
            draw.text((x0 + 6, y0 + 6), label[:46], fill=(255, 255, 255), font=font)
            if img_p.exists():
                with Image.open(img_p) as im:
                    im = im.convert("RGB")
                    iw, ih = im.size
                    ratio = min((cell_w - 8) / max(1, iw), (cell_h - 8) / max(1, ih))
                    nw = max(1, int(round(iw * ratio)))
                    nh = max(1, int(round(ih * ratio)))
                    thumb = im.resize((nw, nh), Image.Resampling.LANCZOS)
                    px = x0 + (cell_w - nw) // 2
                    py = y0 + header_h + (cell_h - nh) // 2
                    canvas.paste(thumb, (px, py))
        out_p = out_dir / f"r2_diag_sheet_{s_idx // per_sheet + 1:02d}.jpg"
        canvas.save(out_p, format="JPEG", quality=86)
        sheet_paths.append(str(out_p))

    return sheet_paths


def run_audit_r2(
    work_dir: Path,
    out_dir: Optional[Path] = None,
    glossary_patch: Optional[Path] = None,
    report_path: Optional[Path] = None,
) -> Dict[str, Any]:
    """第二遍复查：全书图片裁切扶正 6x6 拼图总检 + 全书繁简一对多词频与硬繁体残留审计。"""
    work_dir = work_dir.resolve()
    audit_dir = out_dir.resolve() if out_dir else (work_dir / "audit_r2")
    audit_dir.mkdir(parents=True, exist_ok=True)
    manifest = json.loads((work_dir / "manifest.json").read_text(encoding="utf-8"))
    total = int(manifest["total_pages"])
    extra_patch = load_glossary_patch(glossary_patch)
    json_dir = work_dir / "json"

    diag_items: List[Tuple[str, Path]] = []
    trad_hard_hits: Counter[str] = Counter()
    hard_hit_pages: List[Dict[str, Any]] = []
    ambig_bigrams: Dict[str, Counter[str]] = {ch: Counter() for ch in AMBIGUOUS_TRAD_CHARS}
    simp_sample_diffs: List[Dict[str, Any]] = []

    for pno in range(1, total + 1):
        mp = manifest["pages"][str(pno)]
        jf = json_dir / f"page_{pno:04d}.json"
        if not jf.exists():
            continue
        trad_data = json.loads(jf.read_text(encoding="utf-8"))
        simp_data = convert_page_to_simp(trad_data, extra_patch=extra_patch)
        ptype = str(trad_data.get("page_type") or "vertical_single")
        src_img = resolve_page_image(work_dir, mp)

        # 1) 收集全书插图（封面/图表/正文内嵌图）实际裁切扶正图
        if ptype == "cover":
            crop = crop_image_lossless(work_dir, src_img, pno, trad_data.get("orig_crop_bbox"), rotate_cw=0, tag="r2_cov")
            if crop:
                diag_items.append((f"P{pno:04d} COVER rot=0", crop))
        elif ptype == "diagram_or_map":
            rot = int(trad_data.get("rotate_for_reading") or 0)
            crop = crop_image_lossless(work_dir, src_img, pno, trad_data.get("orig_crop_bbox"), rotate_cw=rot, tag="r2_dia")
            if crop:
                with Image.open(crop) as im_c:
                    iw, ih = im_c.size
                orient = "LAND" if iw > ih * 1.15 else "PORT"
                diag_items.append((f"P{pno:04d} rot={rot} {orient} {iw}x{ih}", crop))
        else:
            fi = 0
            for blk in trad_data.get("blocks") or []:
                if isinstance(blk, dict) and blk.get("kind") in ("figure", "diagram_or_map"):
                    fi += 1
                    bbox = blk.get("image_crop_bbox") if blk.get("image_crop_bbox") is not None else blk.get("orig_crop_bbox")
                    crop = crop_image_lossless(work_dir, src_img, pno, bbox, rotate_cw=0, tag=f"r2_fig{fi}")
                    if crop:
                        diag_items.append((f"P{pno:04d} FIG#{fi}", crop))

        # 2) 繁体原文中统计一对多敏感字词组分布（便于二审抽查专名）
        t_txt = collect_all_text(trad_data)
        s_txt = collect_all_text(simp_data)
        for ch in AMBIGUOUS_TRAD_CHARS:
            if ch in t_txt:
                for m in re.finditer(rf".?{re.escape(ch)}.?", t_txt):
                    tok = m.group(0).strip()
                    if len(tok) >= 2:
                        ambig_bigrams[ch][tok] += 1

        # 3) 检查简体输出是否存在硬繁体残留
        page_hard = [ch for ch in s_txt if ch in HARD_TRAD_RESIDUALS]
        if page_hard:
            for ch in page_hard:
                trad_hard_hits[ch] += 1
            hard_hit_pages.append({"pdf_page": pno, "chars": sorted(set(page_hard))})

        if len(simp_sample_diffs) < 12 and t_txt and t_txt != s_txt:
            simp_sample_diffs.append({"pdf_page": pno, "trad_head": t_txt[:60], "simp_head": s_txt[:60]})

    sheet_paths = _make_contact_sheets(diag_items, audit_dir)
    top_ambig = {
        ch: dict(cnt.most_common(12))
        for ch, cnt in ambig_bigrams.items()
        if cnt
    }

    report = {
        "ok": len(trad_hard_hits) == 0,
        "total_pages": total,
        "diagram_assets_checked": len(diag_items),
        "contact_sheets": sheet_paths,
        "hard_trad_residual_count": sum(trad_hard_hits.values()),
        "hard_trad_residuals": dict(trad_hard_hits.most_common(30)),
        "hard_trad_residual_pages": hard_hit_pages[:30],
        "ambiguous_term_audit": top_ambig,
        "sample_t2s_pairs": simp_sample_diffs,
    }

    dst = report_path.resolve() if report_path else (work_dir / "audit_r2_report.json")
    dst.parent.mkdir(parents=True, exist_ok=True)
    dst.write_text(json.dumps(report, ensure_ascii=False, indent=2), encoding="utf-8")
    return report
