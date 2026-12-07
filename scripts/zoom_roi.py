"""局部高倍无损显微放大裁剪工具（纯 Pillow 零 OpenBLAS 内存负担）。

将指定归一化区域 [x0, y0, x1, y1] 按最近邻插值（INTER_NEAREST）无损放大，
并输出「左侧原彩 + 右侧自动对比度增强灰度」双栏对比图，专供疑难字 [?] 与细小数字二审消歧。
"""

from __future__ import annotations

from pathlib import Path
from typing import Optional

from PIL import Image, ImageOps


def zoom_crop(
    work_dir: Path,
    page: int,
    bbox_str: str,
    scale: int = 4,
    out_path: Optional[Path] = None,
    enhance: bool = True,
) -> Path:
    work_dir = work_dir.resolve()
    src = work_dir / "pages_raw" / f"page_{page:04d}.jpg"
    if not src.exists():
        raise FileNotFoundError(f"未找到第 {page} 页原图: {src}")

    parts = [float(v.strip()) for v in bbox_str.split(",")]
    if len(parts) != 4:
        raise ValueError(f"bbox 必须为 4 个逗号分隔的归一化浮点数: {bbox_str}")
    x0, y0, x1, y1 = parts
    if not (0.0 <= x0 < x1 <= 1.0 and 0.0 <= y0 < y1 <= 1.0):
        raise ValueError(f"bbox 坐标越界或倒置: {bbox_str}")

    with Image.open(src) as im:
        im = im.convert("RGB")
        w, h = im.size
        px0 = max(0, min(w - 2, int(round(x0 * w))))
        py0 = max(0, min(h - 2, int(round(y0 * h))))
        px1 = max(px0 + 2, min(w, int(round(x1 * w))))
        py1 = max(py0 + 2, min(h, int(round(y1 * h))))
        roi = im.crop((px0, py0, px1, py1))

    s = max(1, int(scale))
    nw, nh = roi.width * s, roi.height * s
    up_color = roi.resize((nw, nh), resample=Image.Resampling.NEAREST)

    if enhance:
        gray = ImageOps.autocontrast(roi.convert("L"), cutoff=2)
        up_enh = gray.resize((nw, nh), resample=Image.Resampling.NEAREST).convert("RGB")
        canvas = Image.new("RGB", (nw * 2 + 6, nh), (0, 120, 255))
        canvas.paste(up_color, (0, 0))
        canvas.paste(up_enh, (nw + 6, 0))
        out_img = canvas
    else:
        out_img = up_color

    dst = out_path.resolve() if out_path else (work_dir / "zoom_check" / f"p{page:04d}_{bbox_str.replace(',', '_')}.png")
    dst.parent.mkdir(parents=True, exist_ok=True)
    out_img.save(dst, format="PNG")
    return dst
