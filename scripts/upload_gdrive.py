"""Google Drive 断点校验归档工具（支持 Windows gdrive.cmd shim 优先解析与低内存单线程上传）。

核心防翻车机制：
1. Windows 下自动优先解析 Antigravity 官方插件 shim `gdrive.cmd`，防止 `PATH` 中同名第三方旧版
   `gdrive.exe` 截胡导致 `readonly` / `mutate` 子命令报错；
2. 强制设置 `GOMAXPROCS=1` 并严格顺序单文件上传，杜绝低内存 / 小页面文件主机触发 Go runtime OOM；
3. 自动查询目标文件夹内已有文件，若远端存在同名且逐字节大小完全一致的文件则幂等跳过，否则安全续传；
4. 上传结束后统一执行远端 `readonly ls --json` 逐字节核验，仅当全部交付物远端字节数 100% 匹配时返回成功。
"""

from __future__ import annotations

import json
import os
import re
import shutil
import subprocess
import time
from pathlib import Path
from typing import Any, Dict, List, Optional

from export_dual_md import pack_assets_zip

_ID_PATTERNS = (
    re.compile(r'"id"\s*:\s*"([A-Za-z0-9_-]{12,})"'),
    re.compile(r"\bID[:\s=]+([A-Za-z0-9_-]{15,})\b", re.IGNORECASE),
    re.compile(r"/folders/([A-Za-z0-9_-]{15,})"),
    re.compile(r"/file/d/([A-Za-z0-9_-]{15,})"),
)


def resolve_gdrive_bin(explicit: Optional[str] = None) -> str:
    """跨平台定位 gdrive CLI，Windows 优先返回 gdrive.cmd shim。"""
    if explicit:
        return explicit
    if os.name == "nt":
        hit = shutil.which("gdrive.cmd")
        if hit:
            return hit
    hit = shutil.which("gdrive")
    if hit:
        return hit
    raise FileNotFoundError("未在 PATH 中找到 gdrive CLI（Windows 需确认 gdrive.cmd 可用）。")


def _run_gdrive(gdrive_bin: str, args: List[str], timeout: int = 300) -> subprocess.CompletedProcess:
    env = os.environ.copy()
    env["GOMAXPROCS"] = "1"
    cmd = [gdrive_bin] + args
    if os.name == "nt" and gdrive_bin.lower().endswith((".cmd", ".bat")):
        cmd = ["cmd.exe", "/c", gdrive_bin] + args
    return subprocess.run(
        cmd,
        capture_output=True,
        text=True,
        encoding="utf-8",
        errors="replace",
        timeout=timeout,
        env=env,
    )


def _extract_id(text: str) -> Optional[str]:
    for pat in _ID_PATTERNS:
        m = pat.search(text or "")
        if m:
            return m.group(1)
    return None


def list_remote_children(gdrive_bin: str, folder_id: str) -> List[Dict[str, Any]]:
    """查询 Google Drive 文件夹内一级子项列表（仅 readonly 使用 --json）。"""
    proc = _run_gdrive(gdrive_bin, ["readonly", "ls", "--parent", folder_id, "--json"])
    if proc.returncode != 0:
        raise RuntimeError(f"gdrive readonly ls 失败: {proc.stderr or proc.stdout}")
    raw = (proc.stdout or "").strip()
    if not raw:
        return []
    data = json.loads(raw)
    if isinstance(data, list):
        return data
    if isinstance(data, dict):
        for k in ("files", "items", "entries", "data"):
            if isinstance(data.get(k), list):
                return data[k]
    return []


def ensure_remote_folder(gdrive_bin: str, parent_id: str, folder_name: str) -> str:
    """在 parent_id 下查找同名子文件夹；不存在则创建并返回其 Folder ID。"""
    children = list_remote_children(gdrive_bin, parent_id)
    for item in children:
        if (
            str(item.get("name") or "") == folder_name
            and "folder" in str(item.get("mimeType") or item.get("mime_type") or "").lower()
        ):
            fid = str(item.get("id") or "")
            if fid:
                return fid

    # 注意：mutate 子命令不使用 --json，直接解析输出中的 ID 并二次 ls 兜底
    proc = _run_gdrive(gdrive_bin, ["mutate", "mkdir", "--parent", parent_id, folder_name])
    if proc.returncode != 0:
        raise RuntimeError(f"gdrive mutate mkdir 失败: {proc.stderr or proc.stdout}")
    fid = _extract_id((proc.stdout or "") + "\n" + (proc.stderr or ""))
    if fid:
        return fid

    for item in list_remote_children(gdrive_bin, parent_id):
        if str(item.get("name") or "") == folder_name:
            fid = str(item.get("id") or "")
            if fid:
                return fid
    raise RuntimeError(f"创建文件夹 {folder_name!r} 后未能解析 Folder ID")


def upload_deliverables(
    parent_id: str,
    folder_name: str,
    files: List[Path],
    assets_dir: Optional[Path] = None,
    assets_zip_name: str = "assets_高清原位插图包.zip",
    gdrive_bin: Optional[str] = None,
    dry_run: bool = False,
    retries: int = 2,
) -> Dict[str, Any]:
    """顺序上传交付文件并在远端逐字节校验。"""
    resolved_files: List[Path] = []
    for f in files:
        fp = Path(f).resolve()
        if not fp.exists() or not fp.is_file():
            raise FileNotFoundError(f"待上传文件不存在: {fp}")
        resolved_files.append(fp)

    if assets_dir is not None:
        ad = Path(assets_dir).resolve()
        if ad.exists() and ad.is_dir():
            zpath = ad.parent / assets_zip_name
            pack_assets_zip(ad, zpath)
            resolved_files.append(zpath)

    if dry_run:
        return {
            "ok": True,
            "dry_run": True,
            "parent_id": parent_id,
            "folder_name": folder_name,
            "files": [{"name": f.name, "bytes": f.stat().st_size} for f in resolved_files],
        }

    gbin = resolve_gdrive_bin(gdrive_bin)
    target_folder_id = ensure_remote_folder(gbin, parent_id, folder_name)
    existing = list_remote_children(gbin, target_folder_id)
    remote_by_name = {
        str(it.get("name") or ""): int(it.get("size") or 0)
        for it in existing
        if it.get("name")
    }

    uploaded_log: List[Dict[str, Any]] = []
    for fp in resolved_files:
        local_sz = fp.stat().st_size
        if remote_by_name.get(fp.name) == local_sz and local_sz > 0:
            uploaded_log.append({"name": fp.name, "local_bytes": local_sz, "status": "skipped_verified"})
            continue

        last_err = ""
        ok_one = False
        for attempt in range(1, max(1, retries) + 1):
            proc = _run_gdrive(gbin, ["mutate", "upload", "--parent", target_folder_id, str(fp)], timeout=600)
            if proc.returncode == 0:
                ok_one = True
                break
            last_err = (proc.stderr or proc.stdout or "").strip()
            time.sleep(2 * attempt)
        if not ok_one:
            raise RuntimeError(f"上传失败 {fp.name}: {last_err}")
        uploaded_log.append({"name": fp.name, "local_bytes": local_sz, "status": "uploaded"})

    # 最终远端逐字节复验
    final_children = list_remote_children(gbin, target_folder_id)
    final_map = {str(it.get("name") or ""): {"id": it.get("id"), "size": int(it.get("size") or 0)} for it in final_children}
    mismatches: List[Dict[str, Any]] = []
    verified: List[Dict[str, Any]] = []

    for fp in resolved_files:
        local_sz = fp.stat().st_size
        rm = final_map.get(fp.name)
        if not rm or rm["size"] != local_sz:
            mismatches.append({"name": fp.name, "local_bytes": local_sz, "remote": rm})
        else:
            verified.append({"name": fp.name, "id": rm["id"], "bytes": rm["size"]})

    return {
        "ok": len(mismatches) == 0,
        "folder_id": target_folder_id,
        "folder_name": folder_name,
        "actions": uploaded_log,
        "verified": verified,
        "mismatches": mismatches,
    }
