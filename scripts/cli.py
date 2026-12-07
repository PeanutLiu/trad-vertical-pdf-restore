"""trad-vertical-pdf-restore 统一命令行总入口（CLI）。

聚合全链路子命令：
  extract         极低内存零解码提取源 PDF 扫描页并生成 manifest.json
  validate        逐页与全量结构化 JSON 门禁校验
  zoom            纯 Pillow 局部高倍无损显微放大（原彩 + 增强灰度双栏）
  audit-r1        第一遍复查（缺页/校验/页码连续性/重拍页/[?]清单）
  audit-r2        第二遍复查（全书插图 6x6 裁切扶正拼图 + 一对多繁简语境审计）
  render-trad     生成严格原貌繁体竖排全矢量重构 PDF
  render-simp     生成简体中文现代出版级精排全矢量 PDF（自动 A4 横向宽图 + 扶正）
  export-md       导出同源繁体 & 简体 Markdown 与共享净边 assets/ 图库（可选 ZIP）
  verify          第三遍复查硬断言验收（尺寸/文字层/书签/0硬繁体/图像纵横比<1.5%）
  upload-gdrive   Google Drive 低内存单线程断点上传与远端逐字节校验
  audit-sanitize  纯标准库脱密与仓库纯净度静态扫描
  selftest        内置合成迷你繁体竖排扫描 PDF 端到端全链路一键自检
"""

from __future__ import annotations

import argparse
import json
import shutil
import sys
import tempfile
from pathlib import Path
from typing import Any, Dict, List, Optional, Sequence

SCRIPT_DIR = Path(__file__).resolve().parent
if str(SCRIPT_DIR) not in sys.path:
    sys.path.insert(0, str(SCRIPT_DIR))


def _print_json(data: Dict[str, Any]) -> None:
    print(json.dumps(data, ensure_ascii=False, indent=2))


def _run_selftest(browser_path: Optional[str] = None, keep_tmp: bool = False) -> Dict[str, Any]:
    """构建 5 页虚构合成繁体竖排扫描 PDF，端到端跑完提取→校验→双审计→双PDF→双MD→第三遍硬断言。"""
    import pymupdf
    from PIL import Image, ImageDraw

    from audit_pipeline import run_audit_r1, run_audit_r2
    from export_dual_md import export_one_md, pack_assets_zip
    from extract_pages import extract_pdf_pages
    from render_simp_pdf import build_simp_pdf
    from render_trad_pdf import build_trad_pdf
    from validate_page import validate_work_dir
    from verify_deliverables import verify_deliverables
    from zoom_roi import zoom_crop

    tmp_root = Path(tempfile.mkdtemp(prefix="tvpr_selftest_"))
    try:
        src_pdf = tmp_root / "synthetic_trad_sample.pdf"
        work_dir = tmp_root / "work"
        out_dir = tmp_root / "output"
        out_dir.mkdir(parents=True, exist_ok=True)

        # 生成 5 页带真实内嵌 JPEG 的合成扫描 PDF（封面、目录、竖排正文、竖排合并表、倒置/横拍地图）
        doc = pymupdf.open()
        page_specs = [
            (600, 860, (244, 238, 224), (120, 40, 40), "COVER"),
            (600, 860, (248, 245, 236), (40, 60, 100), "TOC"),
            (600, 860, (250, 248, 240), (30, 30, 30), "TEXT"),
            (600, 860, (250, 248, 240), (30, 80, 60), "TABLE"),
            (600, 860, (242, 245, 240), (20, 70, 120), "MAP_ROT90"),
        ]
        for idx, (pw, ph, bg, fg, tag) in enumerate(page_specs, start=1):
            img_p = tmp_root / f"syn_{idx}.jpg"
            im = Image.new("RGB", (pw * 2, ph * 2), bg)
            dr = ImageDraw.Draw(im)
            dr.rectangle([80, 80, pw * 2 - 80, ph * 2 - 80], outline=fg, width=8)
            dr.line([120, 120, pw * 2 - 120, ph * 2 - 120], fill=fg, width=4)
            dr.text((160, 160), f"SYNTHETIC PAGE {idx} {tag}", fill=fg)
            im.save(img_p, format="JPEG", quality=90)
            pg = doc.new_page(width=pw, height=ph)
            pg.insert_image(pg.rect, filename=str(img_p))
        doc.save(str(src_pdf))
        doc.close()

        # 1. 提取页面
        r_ext = extract_pdf_pages(src_pdf, work_dir, title_trad="山海輿圖考略", title_simp="山海舆图考略")

        # 2. 写入 5 页符合协议的结构化繁体 JSON（完全虚构古籍示例，涵盖所有核心版式）
        pages_json = [
            {
                "pdf_page": 1,
                "page_type": "cover",
                "source_language": "zh-Hant",
                "cover_title": "山海輿圖考略",
                "subtitle": "清代方志輯校叢編",
                "author": "佚名 纂輯",
                "orig_crop_bbox": [0.05, 0.05, 0.95, 0.95],
                "extracted_text": "山海輿圖考略 清代方志輯校叢編 佚名纂輯",
            },
            {
                "pdf_page": 2,
                "page_type": "toc",
                "source_language": "zh-Hant",
                "page_number_label": "目一",
                "blocks": [
                    {"kind": "title", "level": 1, "text": "目錄"},
                    {"kind": "toc_entry", "level": 1, "text": "第一章 山川形勢考", "page_ref": "一"},
                    {"kind": "toc_entry", "level": 2, "text": "第一節 關隘瞭望哨所與道路", "page_ref": "一"},
                    {"kind": "toc_entry", "level": 1, "text": "附錄 郡縣里程表及輿圖", "page_ref": "二"},
                ],
            },
            {
                "pdf_page": 3,
                "page_type": "vertical_single",
                "source_language": "zh-Hant",
                "page_number_label": "一",
                "columns_count": 14,
                "blocks": [
                    {"kind": "chapter_title", "level": 1, "text": "第一章 山川形勢考"},
                    {"kind": "section_title", "level": 2, "text": "第一節 關隘瞭望哨所與道路"},
                    {
                        "kind": "paragraph",
                        "indent_chars": 2,
                        "text": "郡境崇山峻嶺，歷代均於要隘設置瞭望哨與烽臺，祇須登高遠眺，即可辨明谷口動向，藉以防範傾覆之患。",
                    },
                    {
                        "kind": "paragraph",
                        "indent_chars": 2,
                        "text": "乾隆年間重修石道，沈著籌劃，反覆勘察，其功績顯著；凡砲臺與關隘舊址，皆詳細載錄於本篇。",
                    },
                    {"kind": "signature", "text": "丙戌仲秋校記"},
                ],
            },
            {
                "pdf_page": 4,
                "page_type": "vertical_single",
                "source_language": "zh-Hant",
                "page_number_label": "二",
                "columns_count": 14,
                "blocks": [
                    {
                        "kind": "html_table",
                        "table_number": "附表一",
                        "table_title": "郡縣里程及瞭望所一覽表",
                        "thead_rows": [
                            [
                                {"text": "地區", "rowspan": 2, "colspan": 1},
                                {"text": "里程統計", "rowspan": 1, "colspan": 2},
                            ],
                            [
                                {"text": "官道（里）", "rowspan": 1, "colspan": 1},
                                {"text": "哨所數", "rowspan": 1, "colspan": 1},
                            ],
                        ],
                        "tbody_rows": [
                            [{"text": "東關"}, {"text": "45"}, {"text": "3"}],
                            [{"text": "北嶺"}, {"text": "62"}, {"text": "5"}],
                        ],
                        "table_notes": "註：本表係據古刻本核校。",
                    }
                ],
            },
            {
                "pdf_page": 5,
                "page_type": "diagram_or_map",
                "subtype": "map",
                "source_language": "zh-Hant",
                "title": "附圖一 郡境山川輿圖",
                "caption": "原圖橫排裝訂，閱讀時順時針旋轉九十度",
                "orig_crop_bbox": [0.06, 0.06, 0.94, 0.94],
                "rotate_for_reading": 90,
                "extracted_text": "附圖一 郡境山川輿圖 東關 北嶺 瞭望所 官道",
            },
        ]
        for pj in pages_json:
            p = work_dir / "json" / f"page_{pj['pdf_page']:04d}.json"
            p.write_text(json.dumps(pj, ensure_ascii=False, indent=2), encoding="utf-8")

        # 3. 门禁校验 + 显微放大 + 一/二审
        r_val = validate_work_dir(work_dir)
        z_img = zoom_crop(work_dir, 3, "0.1,0.1,0.4,0.4", scale=2)
        r_a1 = run_audit_r1(work_dir)
        r_a2 = run_audit_r2(work_dir)

        # 4. 渲染繁体 PDF + 简体 PDF + 双 Markdown + assets ZIP
        trad_pdf = out_dir / "sample_trad.pdf"
        simp_pdf = out_dir / "sample_simp.pdf"
        trad_md = out_dir / "sample_trad.md"
        simp_md = out_dir / "sample_simp.md"
        assets_dir = out_dir / "assets"

        r_tp = build_trad_pdf(work_dir, trad_pdf, title="山海輿圖考略", chunk_size=5, browser_path=browser_path)
        r_sp = build_simp_pdf(work_dir, simp_pdf, title="山海舆图考略", chunk_size=5, browser_path=browser_path)
        r_tm = export_one_md(work_dir, "trad", trad_md, assets_dir, title="山海輿圖考略")
        r_sm = export_one_md(work_dir, "simp", simp_md, assets_dir, title="山海舆图考略")
        r_zip = pack_assets_zip(assets_dir, out_dir / "assets.zip")

        # 5. 第三遍复查硬断言
        r_ver = verify_deliverables(
            work_dir=work_dir,
            trad_pdf=trad_pdf,
            simp_pdf=simp_pdf,
            trad_md=trad_md,
            simp_md=simp_md,
        )

        # 额外验证简体 PDF 自动为旋转后宽图切出至少 1 页 A4 横向页
        simp_land_ok = r_ver["checks"]["simp_pdf"]["landscape_a4_pages"] >= 1
        simp_md_txt = simp_md.read_text(encoding="utf-8")
        t2s_phrase_ok = all(w in simp_md_txt for w in ("瞭望哨", "只须", "借以", "倾覆", "沉着", "反复", "显著", "炮台"))

        all_ok = (
            r_ext["ok"]
            and r_val["ok"]
            and z_img.exists()
            and r_a1["ok"]
            and r_a2["ok"]
            and r_tp["ok"]
            and r_sp["ok"]
            and r_tm["ok"]
            and r_sm["ok"]
            and r_zip["ok"]
            and r_ver["ok"]
            and simp_land_ok
            and t2s_phrase_ok
        )
        return {
            "ok": all_ok,
            "extract": r_ext,
            "validate_errors": r_val["error_count"],
            "audit_r1_ok": r_a1["ok"],
            "audit_r2_ok": r_a2["ok"],
            "trad_pdf_pages": r_tp["pages"],
            "simp_pdf_pages": r_sp["pages"],
            "simp_landscape_a4_pages": r_ver["checks"]["simp_pdf"]["landscape_a4_pages"],
            "t2s_phrase_disambiguation_ok": t2s_phrase_ok,
            "verify_ok": r_ver["ok"],
            "trad_max_aspect_err": r_ver["checks"]["trad_pdf"]["image_aspect"]["max_aspect_rel_err"],
            "simp_max_aspect_err": r_ver["checks"]["simp_pdf"]["image_aspect"]["max_aspect_rel_err"],
        }
    finally:
        if not keep_tmp:
            shutil.rmtree(tmp_root, ignore_errors=True)


def build_parser() -> argparse.ArgumentParser:
    ap = argparse.ArgumentParser(
        prog="trad-vertical-pdf-restore",
        description="繁体竖排/民国古籍超长扫描版 PDF 多模态精读原貌重构与简体精排工具链",
    )
    sub = ap.add_subparsers(dest="cmd", required=True)

    # extract
    p = sub.add_parser("extract", help="极低内存提取扫描 PDF 全部页面并生成 manifest.json")
    p.add_argument("--pdf", required=True, help="源扫描 PDF 路径")
    p.add_argument("--work-dir", required=True, help="工作目录路径")
    p.add_argument("--title-trad", default=None, help="繁体书名")
    p.add_argument("--title-simp", default=None, help="简体书名")
    p.add_argument("--fallback-long-edge", type=int, default=2200, help="回退渲染长边像素（默认 2200）")

    # validate
    p = sub.add_parser("validate", help="校验逐页 JSON 结构完整性、表格网格闭合与疑难字汇总")
    p.add_argument("--work-dir", required=True)
    p.add_argument("--pages", default="all", help="页码范围，例如 1-20,35 或 all")
    p.add_argument("--partial", action="store_true", help="允许缺页（批次增量校验）")
    p.add_argument("--report", default=None, help="可选输出 JSON 报告路径")

    # zoom
    p = sub.add_parser("zoom", help="纯 Pillow 局部高倍无损放大（原彩 + 对比度增强灰度双栏）")
    p.add_argument("--work-dir", required=True)
    p.add_argument("--page", type=int, required=True)
    p.add_argument("--bbox", required=True, help="归一化坐标 x0,y0,x1,y1")
    p.add_argument("--scale", type=int, default=4)
    p.add_argument("--out", default=None)
    p.add_argument("--no-enhance", action="store_true")

    # audit-r1
    p = sub.add_parser("audit-r1", help="第一遍复查：结构/页码连续性/重拍页/[?]清单")
    p.add_argument("--work-dir", required=True)
    p.add_argument("--pages", default="all")
    p.add_argument("--report", default=None)

    # audit-r2
    p = sub.add_parser("audit-r2", help="第二遍复查：全书图文 6x6 裁切扶正拼图 + 一对多繁简语境审计")
    p.add_argument("--work-dir", required=True)
    p.add_argument("--out-dir", default=None, help="6x6 拼图输出目录")
    p.add_argument("--glossary-patch", default=None, help="可选外挂专名补丁 JSON")
    p.add_argument("--report", default=None)

    # render-trad
    p = sub.add_parser("render-trad", help="渲染繁体竖排严格原貌全矢量重构 PDF")
    p.add_argument("--work-dir", required=True)
    p.add_argument("--out-pdf", required=True)
    p.add_argument("--title", default=None)
    p.add_argument("--author", default="")
    p.add_argument("--start-page", type=int, default=1)
    p.add_argument("--end-page", type=int, default=None)
    p.add_argument("--chunk-size", type=int, default=12)
    p.add_argument("--browser", default=None)

    # render-simp
    p = sub.add_parser("render-simp", help="渲染简体中文出版级精排全矢量 PDF")
    p.add_argument("--work-dir", required=True)
    p.add_argument("--out-pdf", required=True)
    p.add_argument("--title", default=None)
    p.add_argument("--author", default="")
    p.add_argument("--start-page", type=int, default=1)
    p.add_argument("--end-page", type=int, default=None)
    p.add_argument("--chunk-size", type=int, default=20)
    p.add_argument("--glossary-patch", default=None)
    p.add_argument("--no-dedup", action="store_true", help="禁用相邻重复扫描页自动去重")
    p.add_argument("--browser", default=None)

    # export-md
    p = sub.add_parser("export-md", help="导出同源繁体 & 简体 Markdown 与共享高清插图目录")
    p.add_argument("--work-dir", required=True)
    p.add_argument("--out-dir", required=True)
    p.add_argument("--prefix", default="book", help="输出文件名前缀")
    p.add_argument("--title-trad", default=None)
    p.add_argument("--title-simp", default=None)
    p.add_argument("--start-page", type=int, default=1)
    p.add_argument("--end-page", type=int, default=None)
    p.add_argument("--glossary-patch", default=None)
    p.add_argument("--no-dedup", action="store_true")
    p.add_argument("--pack-zip", action="store_true", help="同步打包 assets/ 为无损 ZIP")

    # verify
    p = sub.add_parser("verify", help="第三遍复查硬断言验收（尺寸/书签/文字层/0硬繁体/零扭曲）")
    p.add_argument("--work-dir", required=True)
    p.add_argument("--trad-pdf", default=None)
    p.add_argument("--simp-pdf", default=None)
    p.add_argument("--trad-md", default=None)
    p.add_argument("--simp-md", default=None)
    p.add_argument("--start-page", type=int, default=1)
    p.add_argument("--end-page", type=int, default=None)
    p.add_argument("--max-aspect-err", type=float, default=0.015)
    p.add_argument("--preview-dir", default=None)
    p.add_argument("--report", default=None)

    # upload-gdrive
    p = sub.add_parser("upload-gdrive", help="Google Drive 单线程断点上传并逐字节核验")
    p.add_argument("--parent-id", required=True, help="Google Drive 目标父文件夹 ID")
    p.add_argument("--folder-name", required=True, help="归档子文件夹名称")
    p.add_argument("--files", nargs="+", required=True, help="待上传文件路径列表")
    p.add_argument("--assets-dir", default=None, help="可选共享 assets/ 目录（自动打包 ZIP 后一并上传）")
    p.add_argument("--assets-zip-name", default="assets_高清原位插图包.zip")
    p.add_argument("--gdrive-bin", default=None)
    p.add_argument("--dry-run", action="store_true")

    # audit-sanitize
    p = sub.add_parser("audit-sanitize", help="纯标准库脱密与仓库纯净度静态扫描")
    p.add_argument("--root", default=".")
    p.add_argument("--forbid-words", default="", help="逗号分隔的动态禁用词列表")
    p.add_argument("--no-bom-check", action="store_true")

    # selftest
    p = sub.add_parser("selftest", help="端到端合成迷你繁体竖排 PDF 全链路自检")
    p.add_argument("--browser", default=None)
    p.add_argument("--keep-tmp", action="store_true")

    return ap


def main(argv: Optional[Sequence[str]] = None) -> int:
    ap = build_parser()
    args = ap.parse_args(argv)

    if args.cmd == "extract":
        from extract_pages import extract_pdf_pages

        res = extract_pdf_pages(
            Path(args.pdf),
            Path(args.work_dir),
            title_trad=args.title_trad,
            title_simp=args.title_simp,
            fallback_long_edge=args.fallback_long_edge,
        )
        _print_json(res)
        return 0 if res["ok"] else 1

    if args.cmd == "validate":
        from validate_page import validate_work_dir

        res = validate_work_dir(
            Path(args.work_dir),
            pages_spec=args.pages,
            partial=args.partial,
            report_path=Path(args.report) if args.report else None,
        )
        _print_json(res)
        return 0 if res["ok"] else 1

    if args.cmd == "zoom":
        from zoom_roi import zoom_crop

        out_p = zoom_crop(
            Path(args.work_dir),
            page=args.page,
            bbox_str=args.bbox,
            scale=args.scale,
            out_path=Path(args.out) if args.out else None,
            enhance=not args.no_enhance,
        )
        _print_json({"ok": True, "out_path": str(out_p)})
        return 0

    if args.cmd == "audit-r1":
        from audit_pipeline import run_audit_r1

        res = run_audit_r1(
            Path(args.work_dir),
            report_path=Path(args.report) if args.report else None,
            pages_spec=args.pages,
        )
        _print_json(res)
        return 0 if res["ok"] else 1

    if args.cmd == "audit-r2":
        from audit_pipeline import run_audit_r2

        res = run_audit_r2(
            Path(args.work_dir),
            out_dir=Path(args.out_dir) if args.out_dir else None,
            glossary_patch=Path(args.glossary_patch) if args.glossary_patch else None,
            report_path=Path(args.report) if args.report else None,
        )
        _print_json(res)
        return 0 if res["ok"] else 1

    if args.cmd == "render-trad":
        from render_trad_pdf import build_trad_pdf

        res = build_trad_pdf(
            Path(args.work_dir),
            Path(args.out_pdf),
            title=args.title,
            author=args.author,
            start_page=args.start_page,
            end_page=args.end_page,
            chunk_size=args.chunk_size,
            browser_path=args.browser,
        )
        _print_json(res)
        return 0 if res["ok"] else 1

    if args.cmd == "render-simp":
        from render_simp_pdf import build_simp_pdf

        res = build_simp_pdf(
            Path(args.work_dir),
            Path(args.out_pdf),
            title=args.title,
            author=args.author,
            start_page=args.start_page,
            end_page=args.end_page,
            chunk_size=args.chunk_size,
            glossary_patch=Path(args.glossary_patch) if args.glossary_patch else None,
            dedup_scans=not args.no_dedup,
            browser_path=args.browser,
        )
        _print_json(res)
        return 0 if res["ok"] else 1

    if args.cmd == "export-md":
        from export_dual_md import export_one_md, pack_assets_zip

        out_dir = Path(args.out_dir).resolve()
        assets_dir = out_dir / "assets"
        gp = Path(args.glossary_patch) if args.glossary_patch else None
        r_t = export_one_md(
            Path(args.work_dir),
            "trad",
            out_dir / f"{args.prefix}_繁体原貌版.md",
            assets_dir,
            title=args.title_trad,
            start_page=args.start_page,
            end_page=args.end_page,
            glossary_patch=gp,
            dedup_scans=not args.no_dedup,
        )
        r_s = export_one_md(
            Path(args.work_dir),
            "simp",
            out_dir / f"{args.prefix}_简体精校版.md",
            assets_dir,
            title=args.title_simp,
            start_page=args.start_page,
            end_page=args.end_page,
            glossary_patch=gp,
            dedup_scans=not args.no_dedup,
        )
        res: Dict[str, Any] = {"ok": r_t["ok"] and r_s["ok"], "trad_md": r_t, "simp_md": r_s}
        if args.pack_zip:
            res["assets_zip"] = pack_assets_zip(assets_dir, out_dir / f"{args.prefix}_assets_高清原位插图包.zip")
        _print_json(res)
        return 0 if res["ok"] else 1

    if args.cmd == "verify":
        from verify_deliverables import verify_deliverables

        res = verify_deliverables(
            Path(args.work_dir),
            trad_pdf=Path(args.trad_pdf) if args.trad_pdf else None,
            simp_pdf=Path(args.simp_pdf) if args.simp_pdf else None,
            trad_md=Path(args.trad_md) if args.trad_md else None,
            simp_md=Path(args.simp_md) if args.simp_md else None,
            start_page=args.start_page,
            end_page=args.end_page,
            max_aspect_err=args.max_aspect_err,
            preview_dir=Path(args.preview_dir) if args.preview_dir else None,
            report_path=Path(args.report) if args.report else None,
        )
        _print_json(res)
        return 0 if res["ok"] else 1

    if args.cmd == "upload-gdrive":
        from upload_gdrive import upload_deliverables

        res = upload_deliverables(
            parent_id=args.parent_id,
            folder_name=args.folder_name,
            files=[Path(f) for f in args.files],
            assets_dir=Path(args.assets_dir) if args.assets_dir else None,
            assets_zip_name=args.assets_zip_name,
            gdrive_bin=args.gdrive_bin,
            dry_run=args.dry_run,
        )
        _print_json(res)
        return 0 if res["ok"] else 1

    if args.cmd == "audit-sanitize":
        from audit_sanitize import scan_directory

        words = [w.strip() for w in args.forbid_words.split(",") if w.strip()]
        res = scan_directory(Path(args.root), forbid_words=words, check_bom=not args.no_bom_check)
        _print_json(res)
        return 0 if res["ok"] else 1

    if args.cmd == "selftest":
        res = _run_selftest(browser_path=args.browser, keep_tmp=args.keep_tmp)
        _print_json(res)
        return 0 if res["ok"] else 1

    ap.error(f"未知命令: {args.cmd}")
    return 2


if __name__ == "__main__":
    raise SystemExit(main())
