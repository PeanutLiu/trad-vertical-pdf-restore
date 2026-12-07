# trad-vertical-pdf-restore

[![License: MIT](https://img.shields.io/badge/License-MIT-blue.svg)](LICENSE)
[![Python 3.10+](https://img.shields.io/badge/Python-3.10%2B-3776AB.svg)](https://www.python.org/)
[![Zero OpenBLAS](https://img.shields.io/badge/Dependencies-PyMuPDF%20%2B%20Pillow%20%2B%20OpenCC-10B981.svg)](requirements.txt)

面向 **繁体竖排古籍、民国文献、史志与超长扫描版专著 PDF（500+ 页）** 的高精度多模态视觉精读、原貌重构、简体出版级精排与三遍复查闭环工具链，同时可直接作为标准 **AI Agent Skill** 安装使用。

---

## 核心特性

- **极低内存零解码抽页**：优先 `PyMuPDF.xref_stream_raw()` 零解码直拷原始扫描 JPEG，彻底去除 OpenBLAS / NumPy / OpenCV 依赖，在 16 GB 内存普通主机上也能稳定处理 500+ 页大书。
- **繁体竖排严格原貌重构（`render-trad`）**：
  - 1:1 严格继承源 PDF 每页物理尺寸（兼容异形大画布与标准页混排）；
  - 基于页高自动换算同比标尺 `--u`，精确还原 14/22 列字号、列距、竖排右起左行（`vertical-rl`）、低格缩进、民国挪抬空格、引导点线目录、左下角中文印刷页码与竖排合并单元格表格；
  - 打印前内置 28 步防溢版 JS 校正，消除孤行溢出与截字；
  - 封面书法、题词、系统图、路线图纯 Pillow 无损等比原位截取 + 隐形可检索文字层。
- **简体中文现代出版级精排（`render-simp`）**：
  - 通用古籍/民国繁简高精度转换引擎（`OpenCC t2s` + 异体字前置标准化 + 一对多语境保护词表 + 可外挂单书专属 `glossary_patch.json`）；
  - 标准 A4 纵向排版，宽幅图（`宽 > 高 × 1.15`）自动切出独立 **A4 横向页**；
  - 横拍（90°/270°）与倒置（180°）大幅地图按整数像素无损旋转扶正；
  - 跨页续段自然闭合衔接 + 自动检测相邻 100% 重拍扫描页并去重溯源；
  - 轻量化出版字体栈与分块增量交替落盘合并，杜绝长书 `realloc` / OOM。
- **同源繁简双 Markdown + 共享高清图库（`export-md`）**：
  - 一份结构化 JSON 同源导出繁体/简体两份 Markdown 与共享净边 `assets/` 图库，可选一键打包无损 `ZIP`，零断链。
- **三遍独立复查与量化硬断言闭环**：
  - **第一遍（`audit-r1`）**：缺页、表格矩阵闭合、印页连续性、相邻重拍页、`[?]` 疑难字明细清单；
  - **第二遍（`audit-r2`）**：全书所有插图实际裁切扶正后的 **6×6 可视化全检拼图** + 全书一对多繁简词频审计 + 残留硬繁体字检测；
  - **第三遍（`verify`）**：双 PDF 页数/物理尺寸/书签/文字层/0 残留硬繁体字 + **全部内嵌图像纵横比误差 `< 1.5%` 数学硬断言** + 左右并排对比图 + 双 MD 0 断链核验。
- **云端断点校验归档（`upload-gdrive`）**：
  - Windows 下自动优先解析 `gdrive.cmd` shim 防撞同名旧版 `gdrive.exe`；强制 `GOMAXPROCS=1` 单线程顺序上传、幂等断点跳过与远端逐字节大小复验。
- **发布前纯标准库脱密审计（`audit-sanitize`）**：
  - 零第三方依赖静态扫描绝对路径、Token/密钥、隐私邮箱、UUID、硬编码云盘 ID、UTF-8 BOM 与动态禁用词。

---

## 目录结构

```text
trad-vertical-pdf-restore/
├── SKILL.md                  # 标准 AI Agent Skill 触发与 SOP 规范
├── AGENT_GUIDE.md            # AI Agent 执行速查与低内存防踩坑手册
├── README.md                 # 项目说明文档
├── LICENSE                   # MIT License
├── requirements.txt          # Python 依赖（PyMuPDF / Pillow / opencc）
├── scripts/
│   ├── cli.py                # 统一命令行总入口（12 个子命令 + selftest）
│   ├── extract_pages.py      # 零解码低内存抽页与 manifest 生成
│   ├── validate_page.py      # 逐页/全量 JSON 门禁校验与表格网格闭合检查
│   ├── zoom_roi.py           # 纯 Pillow 局部高倍无损显微放大（双栏对比）
│   ├── convert_t2s.py        # 通用古籍/民国繁简高精度语境转换引擎
│   ├── audit_pipeline.py     # 第一遍与第二遍审计（含 6x6 插图全检拼图）
│   ├── render_trad_pdf.py    # 繁体竖排严格原貌全矢量 PDF 渲染引擎
│   ├── render_simp_pdf.py    # 简体出版级精排 PDF 渲染引擎（自动横向宽图）
│   ├── export_dual_md.py     # 同源繁简双 Markdown 导出与 assets ZIP 打包
│   ├── verify_deliverables.py# 第三遍量化硬断言验收与并排视觉对比图
│   ├── upload_gdrive.py      # Google Drive 低内存单线程断点校验归档
│   └── audit_sanitize.py     # 纯标准库脱密与仓库纯净度审计器
├── references/
│   ├── json_schema.md        # 逐页结构化 JSON 协议规范
│   ├── ocr_protocol.md       # 繁体竖排多模态精读规则
│   └── review_protocol.md    # 三遍独立复查闭环 SOP
├── examples/                 # 完全虚构的通用古籍结构化示例与补丁样例
└── tests/
    └── test_pipeline.py      # 端到端单元测试套件
```

---

## 环境要求与安装

- **Python**: `>= 3.10`
- **浏览器**: 已安装 Google Chrome、Microsoft Edge 或 Chromium（用于 Headless HTML→PDF 全矢量排版打印，可通过 `--browser` 或环境变量 `PDF_RESTORE_BROWSER` 指定路径）
- **可选**: 若需使用 `upload-gdrive`，需先配置好本地 `gdrive` CLI。

安装 Python 依赖：

```bash
pip install -r requirements.txt
```

运行内置合成端到端自检（自动生成 5 页虚构繁体竖排扫描 PDF，完整跑通抽页 → 校验 → 一/二审 → 双 PDF → 双 MD → 第三遍硬断言，并自动清理临时目录）：

```bash
python scripts/cli.py selftest
```

运行完整单元测试：

```bash
python -m unittest discover -s tests -v
```

---

## 快速开始（CLI 全链路）

```bash
# 1. 零解码提取扫描页
python scripts/cli.py extract --pdf ./book.pdf --work-dir ./work --title-trad "山海輿圖考略" --title-simp "山海舆图考略"

# 2. 按 references/json_schema.md 完成逐页多模态精读写入 ./work/json/page_XXXX.json
#    遇到模糊字可用 zoom 显微放大复核，并用 validate 分批门禁校验
python scripts/cli.py zoom --work-dir ./work --page 3 --bbox "0.10,0.20,0.40,0.50" --scale 4
python scripts/cli.py validate --work-dir ./work --pages 1-20 --partial

# 3. 第一遍与第二遍审计（生成 6x6 全书插图裁切扶正总检拼图 + 繁简一对多词频报告）
python scripts/cli.py audit-r1 --work-dir ./work
python scripts/cli.py audit-r2 --work-dir ./work --glossary-patch ./examples/glossary_patch.example.json

# 4. 生成繁体原貌 PDF、简体精排 PDF、双语 Markdown 与插图包
python scripts/cli.py render-trad --work-dir ./work --out-pdf ./output/book_trad.pdf
python scripts/cli.py render-simp --work-dir ./work --out-pdf ./output/book_simp.pdf --glossary-patch ./examples/glossary_patch.example.json
python scripts/cli.py export-md --work-dir ./work --out-dir ./output --prefix book --pack-zip

# 5. 第三遍量化硬断言验收（尺寸/书签/文字层/0硬繁体/全部图像纵横比误差<1.5%）
python scripts/cli.py verify \
  --work-dir ./work \
  --trad-pdf ./output/book_trad.pdf \
  --simp-pdf ./output/book_simp.pdf \
  --trad-md ./output/book_繁体原貌版.md \
  --simp-md ./output/book_简体精校版.md

# 6. （可选）单线程断点归档至 Google Drive 并逐字节核验
python scripts/cli.py upload-gdrive \
  --parent-id "<YOUR_GDRIVE_PARENT_FOLDER_ID>" \
  --folder-name "书名_OCR精校版" \
  --files ./output/book_trad.pdf ./output/book_simp.pdf ./output/book_繁体原貌版.md ./output/book_简体精校版.md \
  --assets-dir ./output/assets
```

---

## 作为 AI Agent Skill 安装

支持 Antigravity、Claude Code、Codex、Gemini CLI 等兼容标准 `SKILL.md` 的 AI Agent 客户端。将本仓库克隆或复制到对应客户端的技能目录即可自动发现：

```bash
# 通用用户级技能目录示例
git clone https://github.com/PeanutLiu/trad-vertical-pdf-restore.git ~/.agents/skills/trad-vertical-pdf-restore
```

---

## License

本项目采用 [MIT License](LICENSE) 开源。
