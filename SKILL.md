---
name: trad-vertical-pdf-restore
description: >
  繁体竖排古籍与民国超长扫描版 PDF 多模态视觉精读、严格原貌繁体竖排全矢量重构、
  简体中文现代出版级精排（宽图自动切 A4 横向 + 横拍/倒置图无损扶正 + 跨页续段拼接 + 重拍页去重）、
  同源繁简双 Markdown 导出、三遍复查硬断言闭环与 Google Drive 低内存断点归档流水线。
  当用户要求「用最强多模态 OCR 精读繁体竖排/民国扫描 PDF」「严格按原排版字号还原繁体竖排 PDF」
  「生成简体精排阅读版且图像绝不扭曲变形」「同步输出繁简双 Markdown 并复查三遍上传 Google Drive」时触发本技能。
---

# `trad-vertical-pdf-restore` — 繁体竖排/民国超长扫描 PDF 全链路精校重构技能

> 本技能面向 **数百页级繁体竖排古籍、民国文献、史志与扫描版专著 PDF**，提供从零解码低内存抽页、多模态视觉逐页精读、三遍独立审计复查、繁简双版可检索全矢量 PDF 渲染、同源双语 Markdown 导出，到 Google Drive 断点逐字节归档的完整工业级工程工具链。

---

## 一、核心工程铁律（必须严格遵守）

1. **视觉精读优先，严禁低质 OCR 凑数**：
   - 使用当前可用的最强多模态视觉模型逐页精读原书高清扫描页，按 [json_schema.md](references/json_schema.md) 写出每页独立结构化 JSON（UTF-8 无 BOM）。
   - 无法直接转换为矢量文字的书法封面、题词、组织系统图、路线图、地形地图与插图，必须记录精确归一化裁切框 `orig_crop_bbox`（或内嵌图 `image_crop_bbox`）与扶正角度 `rotate_for_reading`，由纯 Pillow 无损等比原位截取，并补充 `extracted_text` 生成隐形可检索层。
2. **双版严格分轨，图像零扭曲硬断言**：
   - **繁体原貌版 PDF**：1:1 严格继承源 PDF 每页物理尺寸，按同比标尺 `--u` 精准复刻原书字号、列数、竖排右起左行、低格缩进、挪抬空格、引导点线目录与原页码，绝不破坏原书版面。
   - **简体精排阅读版 PDF**：自动转为现代横排出版级 A4 版式；宽幅图（宽高比 `> 1.15`）自动切出独立 **A4 横向页**；横拍/倒置图自动按整数 90/180/270° 无损扶正；跨页续段自然闭合衔接；自动检测相邻 100% 重拍页并去重溯源。
   - **双版全部图像纵横比误差必须 `< 1.5%`**（由 `verify` 自动数学硬断言拦截）。
3. **极低内存安全设计（适配 16 GB 等普通主机处理 500+ 页大书）**：
   - 全套脚本**彻底零 OpenBLAS / NumPy / OpenCV 依赖**，仅依赖 `PyMuPDF + Pillow + opencc-python-reimplemented`。
   - 抽页采用 `xref_stream_raw` 零解码拷贝；长书渲染采用分块 Headless Chrome 打印 + **增量交替落盘合并** + `pymupdf.TOOLS.store_shrink(100)`，严禁一次性将数十个分块 PDF 塞入内存。
4. **先过三遍复查，再上传归档**：
   - 必须完整执行第一遍结构/连续性/疑难字审计（`audit-r1`）、第二遍全书 6×6 插图全检拼图 + 繁简一对多语境审计（`audit-r2`）、第三遍成品量化硬断言与并排视觉对比（`verify`），全部绿灯通过后方可执行云端归档。

---

## 二、标准全链路执行流程（SOP）

### 阶段 0：零解码抽页建库

```bash
python scripts/cli.py extract \
  --pdf "<源扫描PDF路径>" \
  --work-dir "<工作目录>" \
  --title-trad "<繁体书名>" \
  --title-simp "<简体书名>"
```

输出 `<work_dir>/pages_raw/page_XXXX.jpg` 与相对路径索引 `<work_dir>/manifest.json`。

### 阶段 1：分批多模态视觉精读与门禁校验

- 详见 [ocr_protocol.md](references/ocr_protocol.md) 与 [json_schema.md](references/json_schema.md)。
- 建议每次分批精读 10–25 页，每页写入 `<work_dir>/json/page_XXXX.json`（UTF-8 无 BOM）。
- 凡模糊、断墨、印章压字处绝不瞎猜，先标 `[?]`，再调用显微放大裁剪查看原彩 + 对比度增强灰度双栏图消歧：

```bash
python scripts/cli.py zoom --work-dir "<工作目录>" --page 12 --bbox "0.18,0.32,0.42,0.50" --scale 4
```

- 每完成一批立即跑增量门禁校验：

```bash
python scripts/cli.py validate --work-dir "<工作目录>" --pages 1-25 --partial
```

### 阶段 2：第一遍复查与第二遍复查

详见 [review_protocol.md](references/review_protocol.md)：

```bash
# 第一遍复查：全量缺页、表格网格闭合、印页连续性、相邻重拍页、[?] 清单
python scripts/cli.py audit-r1 --work-dir "<工作目录>"

# 第二遍复查：全书插图 6x6 裁切扶正全检拼图 + 繁简一对多语境词频 + 硬繁体残留审计
python scripts/cli.py audit-r2 --work-dir "<工作目录>" --glossary-patch "<可选专名补丁JSON>"
```

人工/视觉模型浏览 `<work_dir>/audit_r2/r2_diag_sheet_*.jpg`，确认全部图表无误裁、无倒置、无漏图；检查 `audit_r2_report.json` 中的一对多高频词（如 `瞭/覆/藉/祇/著/乾/係`），必要时补充外挂 `glossary_patch.json`。

### 阶段 3：四份同源成品生成（双 PDF + 双 Markdown + 共享图库）

```bash
# 1. 繁体原貌严格排版全矢量 PDF
python scripts/cli.py render-trad \
  --work-dir "<工作目录>" \
  --out-pdf "<输出目录>/<书名>_繁体原貌版.pdf" \
  --title "<繁体书名>" --chunk-size 12

# 2. 简体中文现代出版级精排全矢量 PDF
python scripts/cli.py render-simp \
  --work-dir "<工作目录>" \
  --out-pdf "<输出目录>/<书名>_简体精排阅读版.pdf" \
  --title "<简体书名>" --chunk-size 20 \
  --glossary-patch "<可选专名补丁JSON>"

# 3. 同源繁体 & 简体双 Markdown + 共享净边 assets/ 图库（可选同步打无损 ZIP）
python scripts/cli.py export-md \
  --work-dir "<工作目录>" \
  --out-dir "<输出目录>" \
  --prefix "<书名>" \
  --title-trad "<繁体书名>" \
  --title-simp "<简体书名>" \
  --glossary-patch "<可选专名补丁JSON>" \
  --pack-zip
```

### 阶段 4：第三遍复查（量化硬断言 + 并排视觉抽检）

```bash
python scripts/cli.py verify \
  --work-dir "<工作目录>" \
  --trad-pdf "<输出目录>/<书名>_繁体原貌版.pdf" \
  --simp-pdf "<输出目录>/<书名>_简体精排阅读版.pdf" \
  --trad-md "<输出目录>/<书名>_繁体原貌版.md" \
  --simp-md "<输出目录>/<书名>_简体精校版.md"
```

验收通过标准：
- `verify_report.json` 顶层 `"ok": true`；
- 繁体 PDF 页数 100% 匹配、尺寸误差 `<= 2.0pt`、全部图像纵横比误差 `< 1.5%`；
- 简体 PDF 全部为标准 A4 纵/横向页、残留硬繁体字 `== 0`、全部图像纵横比误差 `< 1.5%`；
- 双 Markdown 为 UTF-8 无 BOM、`broken_links == 0`、简体 MD 残留硬繁体字 `== 0`；
- 视觉抽查 `<work_dir>/verify_previews/trad_sbs/` 与 `simp_samples/` 确认排版美观清晰。

### 阶段 5：Google Drive 单线程断点归档（可选）

```bash
python scripts/cli.py upload-gdrive \
  --parent-id "<YOUR_GDRIVE_PARENT_FOLDER_ID>" \
  --folder-name "<书名>_OCR精校版" \
  --files \
    "<输出目录>/<书名>_繁体原貌版.pdf" \
    "<输出目录>/<书名>_简体精排阅读版.pdf" \
    "<输出目录>/<书名>_繁体原貌版.md" \
    "<输出目录>/<书名>_简体精校版.md" \
  --assets-dir "<输出目录>/assets"
```

---

## 三、关联参考文档与示例

- JSON 协议规范：[references/json_schema.md](references/json_schema.md)
- 多模态竖排精读协议：[references/ocr_protocol.md](references/ocr_protocol.md)
- 三遍独立复查闭环：[references/review_protocol.md](references/review_protocol.md)
- AI Agent 执行与防翻车手册：[AGENT_GUIDE.md](AGENT_GUIDE.md)
- 虚构示例文件：[examples/sample_page_vertical.example.json](examples/sample_page_vertical.example.json)、[examples/sample_page_table.example.json](examples/sample_page_table.example.json)、[examples/sample_page_map.example.json](examples/sample_page_map.example.json)、[examples/glossary_patch.example.json](examples/glossary_patch.example.json)
