# 逐页结构化 JSON 协议规范（`json_schema.md`）

每页扫描图经多模态视觉精读后，必须输出独立的 UTF-8 无 BOM JSON 文件：`<work_dir>/json/page_XXXX.json`（四位零填充，例如 `page_0001.json`）。

---

## 一、顶层通用字段

| 字段名 | 类型 | 必填 | 说明 |
|---|---|---|---|
| `pdf_page` | `int` | 是 | 源 PDF 1-based 页码，必须与文件名序号严格一致 |
| `page_type` | `string` | 是 | 取值限定为以下 7 种之一：`cover`、`toc`、`vertical_single`、`horizontal_single`、`diagram_or_map`、`wide_html_table`、`blank` |
| `source_language` | `string` | 推荐 | 原文语种标识，繁体古籍/民国文献固定为 `"zh-Hant"` |
| `page_number_label` | `string \| null` | 可选 | 原书印刷页码文字（如 `"一"`、`"二十五"`、`"目一"`、`"12"`），缺省或无印页码填 `""` 或 `null` |
| `running_header` | `string \| null` | 可选 | 页眉/书口/中缝文字（若有） |
| `columns_count` | `int` | 可选 | 竖排页每页标准列数（常见 14 或 22），供繁体原貌版自动校准列宽与字号 |
| `handwritten_notes` | `array` | 可选 | 原书旁批/眉批/朱批记录，每项含 `location` 与 `content` |

---

## 二、7 种 `page_type` 专属字段规范

### 1. `cover`（原书封面/封底/书法题页）
- `cover_title` (`string`): 封面主书名（繁体）
- `subtitle` (`string`, 可选): 副题或丛书名
- `author` (`string`, 可选): 编著者/出版机关
- `orig_crop_bbox` (`[x0, y0, x1, y1]`): 归一化裁切框（`0.0 <= x0 < x1 <= 1.0`，`0.0 <= y0 < y1 <= 1.0`），去除扫描外黑边与装订孔
- `extracted_text` (`string`): 封面全部可辨识文字，用于写入隐形可检索文字层

### 2. `diagram_or_map`（整页书法题词、组织系统图、路线图、态势地图、照片页）
- `subtype` (`string`, 可选): 如 `"calligraphy"`、`"org_chart"`、`"map"`、`"photo"`、`"diagram"`
- `title` (`string`): 图表名称
- `caption` (`string`, 可选): 图注/比例尺/方向说明
- `orig_crop_bbox` (`[x0, y0, x1, y1]`): 净边归一化裁切框
- `rotate_for_reading` (`int`, 必填或默认 `0`): 简体阅读版正常正向阅读所需**顺时针旋转角度**，仅允许 `0`、`90`、`180`、`270`。繁体原貌版仍保持原书装订方向，简体版自动据此无损扶正并在宽图时切换独立 A4 横向页
- `extracted_text` (`string`): 图内可辨识地名、图例、标题与注释文字（供全文检索与 Markdown 摘录）

### 3. `toc`（目录页）
- `blocks` (`array`): 含 `title` 与若干 `toc_entry`
- `toc_entry` 块字段：`kind: "toc_entry"`, `level: 1..4`, `text: "..."`, `page_ref: "一"`

### 4. `vertical_single` / `horizontal_single`（竖排或横排正文/序跋/附表混合页）
- `blocks` (`array`): 按原书真实阅读顺序排列的内容块数组（竖排为**自右向左、自上而下**）
- 合法 `block.kind`（共 16 种）：
  - 标题类：`title`、`chapter_title`、`section_title`、`heading`（可选 `level: 1..4`）
  - 正文类：`paragraph`（可带 `indent_chars`: `0` 表示承接上页跨页续段，`2` 表示常规低二格首行缩进；可带 `is_continuation: true`）、`list_item`（可选 `marker`）、`quote`、`footnote`、`small_note`、`signature`（序跋落款，繁体竖排自动靠底对齐）
  - 目录类：`toc_entry`
  - 表格类：`html_table`、`table`
  - 内嵌插图类：`figure`、`diagram_or_map`（须提供 `image_crop_bbox` 或 `orig_crop_bbox`，以及 `caption`、`extracted_text`）
  - 公式类：`equation`

### 5. `wide_html_table`（整页独立复杂合并表格）
- 直接在顶层提供 `table_number`、`table_title`、`thead_rows`、`tbody_rows`、`tfoot_rows`、`table_notes`

### 6. `blank`（纯空白衬页）
- 仅需顶层 `pdf_page` 与 `page_type: "blank"`。

---

## 三、合并单元格表格矩阵规则（强制门禁）

无论是顶层 `wide_html_table` 还是块级 `html_table` / `table`，均采用统一结构：

```json
{
  "table_number": "附表一",
  "table_title": "示例統計表",
  "thead_rows": [
    [
      {"text": "地區", "rowspan": 2, "colspan": 1},
      {"text": "數值", "rowspan": 1, "colspan": 2}
    ],
    [
      {"text": "甲項", "rowspan": 1, "colspan": 1},
      {"text": "乙項", "rowspan": 1, "colspan": 1}
    ]
  ],
  "tbody_rows": [
    [{"text": "東區"}, {"text": "12"}, {"text": "34"}]
  ],
  "tfoot_rows": [],
  "table_notes": "註：本表數據僅為示例。"
}
```

**硬门禁约束（`validate_page.py` 强制拦截）**：
1. 任意单元格 `rowspan >= 1`、`colspan >= 1`；
2. 展开全部 `rowspan` / `colspan` 后，不能越界超出总行数，不能发生单元格坐标重叠，且所有行的有效列宽必须严格相等，形成完全闭合矩形矩阵。
