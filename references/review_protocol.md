# 三遍独立复查与验收闭环协议（`review_protocol.md`）

为确保数百页超长扫描文献交付质量达到“出版级零硬伤”标准，所有项目交付前必须依次通过以下三遍独立复查。

---

## 第一遍复查：全书结构完整性、连续性与疑难字清零（`audit-r1`）

执行命令：

```bash
python scripts/cli.py audit-r1 --work-dir "<工作目录>"
```

逐项核查 `audit_r1_report.json`：
1. **0 缺页、0 语法错误、0 表格不闭合**：`error_count == 0`、`missing_pages == []`。
2. **印页连续性核查**：查看 `page_label_jumps`，确认是否为章节换码/插图跨页，排查有无误漏页或页码录错。
3. **相邻重复扫描页核实**：查看 `duplicate_adjacent_pages`，核对原图确认确实为扫描件重拍页（简体版与简体 MD 将自动去重并保留溯源注记，繁体原貌版严格保持总页数 1:1 不删页）。
4. **繁体原文防混简体检查**：若 `simp_warn_pages` 非空，逐页复核是否误把繁体原文录成简体字。
5. **`[?]` 显微复核清零**：逐条查看 `q_mark_details`，配合 `cli.py zoom` 放大 4 倍双栏对比图逐一辨识定稿；确系原件物理破损缺字处方保留 `[?]` 并说明。

---

## 第二遍复查：全书插图 6×6 视觉全检 + 繁简一对多语境精校（`audit-r2`）

执行命令：

```bash
python scripts/cli.py audit-r2 --work-dir "<工作目录>" --glossary-patch "<可选专名补丁JSON>"
```

核查要点：
1. **全书插图 6×6 可视化拼图全检（无死角）**：
   - 逐张查阅 `<work_dir>/audit_r2/r2_diag_sheet_XX.jpg`；
   - 核验每张图顶栏标注的 `PXXXX rot=... LAND/PORT WxH` 与缩略图实际视觉效果：
     - 有无把地图/表头切缺（`orig_crop_bbox` 偏小）或带进大片黑边（偏大）；
     - 扶正后的图片是否文字正向可读（确认 `rotate_for_reading` 0/90/180/270 无误）；
     - 宽幅横向地图是否被正确归类为 `LAND`（简体版自动切独立 A4 横向页）。
2. **繁简一对多高频词审计**：
   - 检查 `audit_r2_report.json` 中的 `ambiguous_term_audit`（重点关注 `瞭、覆、復、藉、祇、著、乾、係、臺、餘、準、發/髮、歷/曆、徵/症、鬥/斗` 等一对多高发字）；
   - 如发现特定人名、地名、机构名或典故存在歧义，将其补充至外挂 `glossary_patch.json`（参考 `examples/glossary_patch.example.json`），重新运行 `audit-r2` 复验。
3. **硬繁体残留清零**：确认 `hard_trad_residual_count == 0`。

---

## 第三遍复查：成品量化硬断言 + 视觉抽检验收（`verify`）

在全部 4 份成品（繁体 PDF、简体 PDF、繁体 MD、简体 MD）及共享 `assets/` 图库生成后执行：

```bash
python scripts/cli.py verify \
  --work-dir "<工作目录>" \
  --trad-pdf "<繁体PDF>" \
  --simp-pdf "<简体PDF>" \
  --trad-md "<繁体MD>" \
  --simp-md "<简体MD>"
```

硬门槛验收项（全部必须为真）：
1. **繁体原貌版 PDF**：
   - 页数严格等于源 PDF 页数（或指定页段数）；
   - 逐页物理尺寸与 `manifest.json` 源尺寸误差 `<= 2.0 pt`；
   - 具备可检索文字层与有效书签目录；
   - 全部内嵌图像纵横比误差 `< 1.5%`（`max_aspect_rel_err < 0.015`）；
   - 视觉核对 `verify_previews/trad_sbs/sbs_pXXXX.jpg` 左右并排对比图，确认字号、列数、排向与原书高度吻合、无截字溢版。
2. **简体精排阅读版 PDF**：
   - 全部页面均为标准 A4 纵向或标准 A4 横向（误差 `<= 2.5 pt`）；
   - 具备多级中文书签与可检索文字层；
   - 全文 `hard_trad_residuals == []`（0 残留硬繁体字）；
   - 全部内嵌图像纵横比误差 `< 1.5%`；
   - 视觉核对 `verify_previews/simp_samples/simp_pXXXX.jpg`（含封面、正文、宽幅横向地图页），确认版面疏朗美观、图像清晰无变形。
3. **双语 Markdown 与插图包**：
   - 均为 UTF-8 无 BOM；
   - 全部图片链接 0 断链（`broken_links == []`）；
   - 简体 MD `hard_trad_residuals == []`。
