"""trad-vertical-pdf-restore 端到端单元测试与回归校验套件。"""

from __future__ import annotations

import json
import shutil
import sys
import tempfile
import unittest
from pathlib import Path

import pymupdf
from PIL import Image, ImageDraw

REPO_ROOT = Path(__file__).resolve().parent.parent
SCRIPTS_DIR = REPO_ROOT / "scripts"
if str(SCRIPTS_DIR) not in sys.path:
    sys.path.insert(0, str(SCRIPTS_DIR))

from audit_pipeline import run_audit_r1, run_audit_r2
from audit_sanitize import scan_directory
from convert_t2s import convert_page_to_simp, load_glossary_patch, trad_to_simp
from export_dual_md import export_one_md, pack_assets_zip
from extract_pages import extract_pdf_pages
from render_simp_pdf import build_simp_pdf
from render_trad_pdf import build_trad_pdf
from upload_gdrive import _extract_id, upload_deliverables
from validate_page import validate_single_page, validate_work_dir
from verify_deliverables import verify_deliverables
from zoom_roi import zoom_crop


def _build_synthetic_pdf(dst_pdf: Path, tmp_dir: Path, n_pages: int = 6) -> None:
    """生成带真实内嵌 JPEG 的合成扫描 PDF（含 1 组相邻重复扫描页用于测试去重）。"""
    doc = pymupdf.open()
    specs = [
        (600, 860, (244, 238, 224), (120, 40, 40), "COVER"),
        (600, 860, (248, 245, 236), (40, 60, 100), "TOC"),
        (600, 860, (250, 248, 240), (30, 30, 30), "TEXT"),
        (600, 860, (250, 248, 240), (30, 30, 30), "TEXT_DUP"),
        (600, 860, (250, 248, 240), (30, 80, 60), "TABLE"),
        (600, 860, (242, 245, 240), (20, 70, 120), "MAP_ROT90"),
    ][:n_pages]
    for idx, (pw, ph, bg, fg, tag) in enumerate(specs, start=1):
        img_p = tmp_dir / f"syn_{idx}.jpg"
        im = Image.new("RGB", (pw * 2, ph * 2), bg)
        dr = ImageDraw.Draw(im)
        dr.rectangle([80, 80, pw * 2 - 80, ph * 2 - 80], outline=fg, width=8)
        dr.line([120, 120, pw * 2 - 120, ph * 2 - 120], fill=fg, width=4)
        dr.text((160, 160), f"SYN PAGE {idx} {tag}", fill=fg)
        im.save(img_p, format="JPEG", quality=90)
        pg = doc.new_page(width=pw, height=ph)
        pg.insert_image(pg.rect, filename=str(img_p))
    doc.save(str(dst_pdf))
    doc.close()


class TestTradVerticalPipeline(unittest.TestCase):
    def setUp(self) -> None:
        self.tmp = Path(tempfile.mkdtemp(prefix="tvpr_test_"))

    def tearDown(self) -> None:
        shutil.rmtree(self.tmp, ignore_errors=True)

    def test_convert_t2s_and_glossary_patch(self) -> None:
        src = (
            "歷代於要隘設瞭望哨，祇須登高即可辨明動向，藉以防範傾覆之患；"
            "凡答覆、反覆勘察與沈著籌劃皆顯著有效，舊存砲臺與鬪爭遺蹟亦載入。"
            "乾隆年間慰藉百姓，恭迎 總統視察，亦記祇園古跡。"
        )
        patch_p = self.tmp / "patch.json"
        patch_p.write_text(json.dumps({"祇園": "祇园", "鍾山": "钟山"}, ensure_ascii=False), encoding="utf-8")
        extra = load_glossary_patch(patch_p)
        out = trad_to_simp(src, collapse_nuotai=True, extra_patch=extra)

        for expected in ("瞭望哨", "只须", "借以", "倾覆", "答复", "反复", "沉着", "显著", "炮台", "斗争", "乾隆", "慰藉", "恭迎总统", "祇园"):
            self.assertIn(expected, out)

        # 确认转换整页 JSON 保留字段结构
        pg = {
            "pdf_page": 1,
            "page_type": "vertical_single",
            "blocks": [{"kind": "paragraph", "text": "祇須藉助瞭望臺與鍾山砲臺"}],
        }
        simp_pg = convert_page_to_simp(pg, extra_patch=extra)
        self.assertEqual(simp_pg["source_language"], "zh-Hans")
        self.assertEqual(simp_pg["blocks"][0]["text"], "只须借助瞭望台与钟山炮台")

    def test_validate_page_rejects_bad_inputs(self) -> None:
        work = self.tmp / "w_bad"
        (work / "json").mkdir(parents=True)

        # 1. BOM 编码拦截
        p1 = work / "json" / "page_0001.json"
        p1.write_bytes(
            b"\xef\xbb\xbf"
            + json.dumps({"pdf_page": 1, "page_type": "blank"}, ensure_ascii=False).encode("utf-8")
        )
        errs, _, _ = validate_single_page(work, 1)
        self.assertTrue(any("BOM" in e for e in errs))

        # 2. 合并表格矩阵不闭合拦截
        p2 = work / "json" / "page_0002.json"
        p2.write_text(
            json.dumps(
                {
                    "pdf_page": 2,
                    "page_type": "wide_html_table",
                    "thead_rows": [[{"text": "甲", "rowspan": 2}, {"text": "乙"}]],
                    "tbody_rows": [[{"text": "1"}, {"text": "2"}]],
                },
                ensure_ascii=False,
            ),
            encoding="utf-8",
        )
        errs2, _, _ = validate_single_page(work, 2)
        self.assertTrue(len(errs2) > 0)

        # 3. 非法 rotate_for_reading 与越界 bbox 拦截
        p3 = work / "json" / "page_0003.json"
        p3.write_text(
            json.dumps(
                {
                    "pdf_page": 3,
                    "page_type": "diagram_or_map",
                    "orig_crop_bbox": [0.9, 0.2, 0.4, 0.8],
                    "rotate_for_reading": 45,
                },
                ensure_ascii=False,
            ),
            encoding="utf-8",
        )
        errs3, _, _ = validate_single_page(work, 3)
        self.assertTrue(any("bbox" in e for e in errs3))
        self.assertTrue(any("rotate_for_reading" in e for e in errs3))

    def test_zoom_roi_dual_panel_dimensions(self) -> None:
        pdf_p = self.tmp / "z.pdf"
        _build_synthetic_pdf(pdf_p, self.tmp, n_pages=1)
        work = self.tmp / "w_zoom"
        extract_pdf_pages(pdf_p, work)

        out_png = zoom_crop(work, page=1, bbox_str="0.1,0.1,0.3,0.3", scale=2, enhance=True)
        self.assertTrue(out_png.exists())
        with Image.open(out_png) as im:
            # 原图 1200x1720，0.2 宽 -> 240px，放大2倍=480px，双栏+6px分隔=966px
            self.assertEqual(im.width, 480 * 2 + 6)
            self.assertEqual(im.height, 344 * 2)

    def test_end_to_end_pipeline_and_verify(self) -> None:
        pdf_p = self.tmp / "sample.pdf"
        _build_synthetic_pdf(pdf_p, self.tmp, n_pages=6)
        work = self.tmp / "work"
        out_dir = self.tmp / "output"
        out_dir.mkdir(parents=True)

        ext = extract_pdf_pages(pdf_p, work, title_trad="山海輿圖考略", title_simp="山海舆图考略")
        self.assertTrue(ext["ok"])
        self.assertEqual(ext["total_pages"], 6)
        self.assertEqual(ext["extracted_direct"], 6)

        text_body = {
            "page_type": "vertical_single",
            "source_language": "zh-Hant",
            "page_number_label": "一",
            "columns_count": 14,
            "blocks": [
                {"kind": "chapter_title", "level": 1, "text": "第一章 山川形勢考"},
                {
                    "kind": "paragraph",
                    "indent_chars": 2,
                    "text": "郡境崇山峻嶺，歷代均於要隘設置瞭望哨與烽臺，祇須登高遠眺，即可辨明谷口動向，藉以防範傾覆之患。",
                },
                {
                    "kind": "paragraph",
                    "indent_chars": 2,
                    "text": "乾隆年間重修石道，沈著籌劃，反覆勘察，其功績顯著；凡舊存砲臺遺址皆載錄於篇。",
                },
            ],
        }
        pages = [
            {
                "pdf_page": 1,
                "page_type": "cover",
                "source_language": "zh-Hant",
                "cover_title": "山海輿圖考略",
                "subtitle": "清代方志輯校叢編",
                "author": "佚名 纂輯",
                "orig_crop_bbox": [0.05, 0.05, 0.95, 0.95],
                "extracted_text": "山海輿圖考略",
            },
            {
                "pdf_page": 2,
                "page_type": "toc",
                "source_language": "zh-Hant",
                "page_number_label": "目一",
                "blocks": [
                    {"kind": "title", "level": 1, "text": "目錄"},
                    {"kind": "toc_entry", "level": 1, "text": "第一章 山川形勢考", "page_ref": "一"},
                ],
            },
            {"pdf_page": 3, **text_body},
            {"pdf_page": 4, **text_body},  # 相邻 100% 重复扫描页
            {
                "pdf_page": 5,
                "page_type": "vertical_single",
                "source_language": "zh-Hant",
                "page_number_label": "二",
                "columns_count": 14,
                "blocks": [
                    {
                        "kind": "html_table",
                        "table_number": "附表一",
                        "table_title": "郡縣里程一覽表",
                        "thead_rows": [
                            [{"text": "地區", "rowspan": 2}, {"text": "統計", "colspan": 2}],
                            [{"text": "里程"}, {"text": "哨所"}],
                        ],
                        "tbody_rows": [[{"text": "東關"}, {"text": "45"}, {"text": "3"}]],
                    }
                ],
            },
            {
                "pdf_page": 6,
                "page_type": "diagram_or_map",
                "subtype": "map",
                "source_language": "zh-Hant",
                "title": "附圖一 郡境輿圖",
                "caption": "順時針旋轉九十度橫向閱覽",
                "orig_crop_bbox": [0.06, 0.06, 0.94, 0.94],
                "rotate_for_reading": 90,
                "extracted_text": "郡境輿圖 東關 北嶺",
            },
        ]
        for pj in pages:
            (work / "json" / f"page_{pj['pdf_page']:04d}.json").write_text(
                json.dumps(pj, ensure_ascii=False, indent=2), encoding="utf-8"
            )

        val = validate_work_dir(work)
        self.assertTrue(val["ok"], msg=val["errors"])

        r1 = run_audit_r1(work)
        self.assertTrue(r1["ok"])
        self.assertIn("4", r1["duplicate_adjacent_pages"])

        r2 = run_audit_r2(work)
        self.assertTrue(r2["ok"])
        self.assertEqual(r2["hard_trad_residual_count"], 0)
        self.assertEqual(len(r2["contact_sheets"]), 1)
        self.assertTrue(Path(r2["contact_sheets"][0]).exists())

        trad_pdf = out_dir / "trad.pdf"
        simp_pdf = out_dir / "simp.pdf"
        trad_md = out_dir / "trad.md"
        simp_md = out_dir / "simp.md"
        assets_dir = out_dir / "assets"

        tp = build_trad_pdf(work, trad_pdf, title="山海輿圖考略", chunk_size=3)
        self.assertTrue(tp["ok"])
        self.assertEqual(tp["pages"], 6)

        sp = build_simp_pdf(work, simp_pdf, title="山海舆图考略", chunk_size=3)
        self.assertTrue(sp["ok"])
        self.assertIn(4, sp["deduped_pages"])

        tm = export_one_md(work, "trad", trad_md, assets_dir, title="山海輿圖考略")
        sm = export_one_md(work, "simp", simp_md, assets_dir, title="山海舆图考略")
        self.assertTrue(tm["ok"] and sm["ok"])
        zres = pack_assets_zip(assets_dir, out_dir / "assets.zip")
        self.assertTrue(zres["ok"] and zres["file_count"] >= 2)

        ver = verify_deliverables(
            work_dir=work,
            trad_pdf=trad_pdf,
            simp_pdf=simp_pdf,
            trad_md=trad_md,
            simp_md=simp_md,
        )
        self.assertTrue(ver["ok"], msg=json.dumps(ver, ensure_ascii=False))
        self.assertEqual(ver["checks"]["trad_pdf"]["size_mismatches"], [])
        self.assertLess(ver["checks"]["trad_pdf"]["image_aspect"]["max_aspect_rel_err"], 0.015)
        self.assertGreaterEqual(ver["checks"]["simp_pdf"]["landscape_a4_pages"], 1)
        self.assertEqual(ver["checks"]["simp_pdf"]["hard_trad_residuals"], [])
        self.assertLess(ver["checks"]["simp_pdf"]["image_aspect"]["max_aspect_rel_err"], 0.015)
        self.assertEqual(ver["checks"]["simp_md"]["broken_links"], [])
        self.assertEqual(ver["checks"]["simp_md"]["hard_trad_residuals"], [])

        # 测试 upload-gdrive dry_run 与 ID 解析
        dry = upload_deliverables(
            parent_id="EXAMPLE_PARENT_ID",
            folder_name="test_archive",
            files=[trad_pdf, simp_pdf, trad_md, simp_md],
            assets_dir=assets_dir,
            dry_run=True,
        )
        self.assertTrue(dry["ok"] and dry["dry_run"])
        self.assertEqual(len(dry["files"]), 5)
        self.assertEqual(_extract_id('Created folder ID: 1a2b3c4d5e6f7g8h9i0j'), "1a2b3c4d5e6f7g8h9i0j")

    def test_audit_sanitize_scanner(self) -> None:
        sandbox = self.tmp / "san_repo"
        sandbox.mkdir()
        # 干净文件（含安全占位邮箱）应 0 命中
        (sandbox / "clean.md").write_text(
            "Contact: user@example.com or dev@users.noreply.github.com\n"
            "Use --parent-id <YOUR_FOLDER_ID_HERE>\n",
            encoding="utf-8",
        )
        clean_res = scan_directory(sandbox, forbid_words=["SECRETWORD"])
        self.assertTrue(clean_res["ok"], msg=clean_res["findings"])

        # 含隐私泄露文件应全部被精准捕获（运行期动态拼接，避免静态扫描器或 GitHub Secret Scanning 误报）
        dirty = sandbox / "dirty.txt"
        sample_lines = [
            "path = " + "C:" + "\\Users\\alice\\docs\\file.txt",
            "unix = " + "/ho" + "me/bob/secret",
            "token = " + "gh" + "p_" + ("1234567890abcdef" * 2),
            "mail = " + "alice" + "@" + "private-corp.cn",
            "uuid = " + "123e4567-" + "e89b-12d3-a456-426614174000",
            "folder_" + "id = \"" + "1AbCdEfGhIjKlMnOpQrStUvWxYz012345" + "\"",
            "custom = my_" + "SECRETWORD" + "_here",
        ]
        dirty.write_bytes(b"\xef\xbb\xbf" + ("\n".join(sample_lines) + "\n").encode("utf-8"))
        dirty_res = scan_directory(sandbox, forbid_words=["SECRETWORD"])
        self.assertFalse(dirty_res["ok"])
        rules_hit = {f["rule"] for f in dirty_res["findings"]}
        for must_hit in (
            "utf8_bom",
            "win_user_path",
            "unix_home_path",
            "github_token",
            "email_literal",
            "uuid_literal",
            "gdrive_id_assignment",
            "forbid_word",
        ):
            self.assertIn(must_hit, rules_hit)


if __name__ == "__main__":
    unittest.main()
