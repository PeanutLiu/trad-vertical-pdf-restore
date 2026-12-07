# AI Agent 执行速查与防翻车指南（AGENT_GUIDE）

本指南专供 AI Agent（Antigravity / Claude Code / Codex / Gemini CLI 等）在无人值守或长周期执行数百页繁体竖排扫描 PDF 精校重构任务时遵循。

---

## 一、推荐执行节奏（超长文献断点续跑策略）

1. **先抽页建索引**：第一步永远运行 `cli.py extract`，绝不直接把整个大 PDF 送进模型。
2. **固定批次推进**：
   - 将全书按 15–25 页切分批次，并行或顺序调用视觉能力精读原图 `pages_raw/page_XXXX.jpg`；
   - 每页严格落盘独立文件 `json/page_XXXX.json`（UTF-8 无 BOM），支持任意中断后无缝断点续跑；
   - 每完成 1 个批次立即执行 `cli.py validate --partial`，发现网格不闭合或坐标越界立刻修补，不把坏数据滚到下一批。
3. **显微放大消歧**：
   - 任何模糊、墨渍、装订阴影或压印字符严禁凭空编造，初读先标记 `[?]`；
   - 批次结束后统一用 `cli.py zoom` 导出 4 倍原彩 + 对比度增强灰度双栏图二次精读，力争把 `[?]` 清零。

---

## 二、低内存主机（≤16 GB RAM）防翻车红线

1. **绝不引入 `cv2` / `numpy` / `OpenBLAS`**：
   - 本工具链已全面替换为纯 `PyMuPDF + Pillow`，请勿在临时胶水脚本中 `import cv2` 或 `import numpy` 处理高清扫描页，否则低可用内存下极易触发 `OpenBLAS Memory allocation failed`。
2. **合理设置分块大小（`--chunk-size`）**：
   - 繁体原貌版默认 `--chunk-size 12`（每块 12 页由 Headless Chrome 打印一次，每 8 块增量交替落盘合并一次）；
   - 简体精排版默认 `--chunk-size 20`（每 5 块增量交替落盘合并一次）；
   - 若主机空闲内存低于 1.5 GB，可适当降至 `--chunk-size 8`（繁体）与 `--chunk-size 12`（简体）。
3. **PyMuPDF 合并保存禁止原地覆盖**：
   - 如自行扩展合并逻辑，切勿对当前正打开的 `acc.pdf` 调用 `save("acc.pdf", garbage=2)`（会触发 `save to original must be incremental`），必须交替写新文件名再删旧文件（本项目 `render_trad_pdf.py` / `render_simp_pdf.py` 已内置该逻辑）。

---

## 三、Windows 环境特定注意事项

1. **Google Drive CLI 冲突防范**：
   - Windows 上若 `PATH` 同时存在旧版第三方 `gdrive.exe` 与插件提供的 `gdrive.cmd` shim，`subprocess.run(["gdrive", ...])` 可能跳过 `.cmd` 调到旧版 `.exe`。
   - 务必通过 `cli.py upload-gdrive` 上传（内部自动优先解析 `gdrive.cmd`，并强制设置 `GOMAXPROCS=1` 单线程顺序执行，避免 Go runtime 并发 OOM）。
2. **`gdrive mutate` 参数注意**：
   - 仅 `gdrive readonly ls` 支持 `--json`；`gdrive mutate mkdir` / `upload` 不传 `--json`。
3. **PowerShell 脚本编写**：
   - 避免在 PowerShell 中写多层引号嵌套的 `python -c "..."`，统一调用 `scripts/cli.py` 子命令或将临时分析逻辑写入独立的 UTF-8 无 BOM `.py` 文件执行。

---

## 四、三遍复查不过关严禁交付

在汇报任务完成或执行 `upload-gdrive` 前，Agent 必须亲自核对以下全部指标：

| 复查轮次 | 执行命令 | 强制通过门槛 |
|---|---|---|
| 第一遍 | `cli.py audit-r1` | `error_count == 0`；全部缺页补齐；`q_mark_total` 经显微放大尽量清零；确认重拍页映射无误 |
| 第二遍 | `cli.py audit-r2` | 实际查看全部 `r2_diag_sheet_*.jpg` 确认无误裁/无倒置；`hard_trad_residual_count == 0`；核对 `ambiguous_term_audit` 必要时补写 `glossary_patch.json` |
| 第三遍 | `cli.py verify` | `ok == true`；双 PDF 全部图像 `max_aspect_rel_err < 0.015`；简体 PDF/MD 零硬繁体残留；双 MD 零断链；抽看 `trad_sbs/` 与 `simp_samples/` 预览图 |
