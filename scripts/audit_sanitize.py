"""纯标准库零依赖脱密与仓库纯净度静态审计器。

发布到公开仓库前强制执行，检查项目根目录内全部文本文件是否残留：
1. 本机绝对路径（Windows 盘符路径、Users/<name>、/home/<name>、/Users/<name>）；
2. API Key / Token / 私钥（GitHub PAT、OpenAI/xAI/Google AIza/AWS/PEM 私钥等）；
3. 真实邮箱地址（排除 example.com / users.noreply.github.com 等标准占位或公开 noreply 邮箱）；
4. 标准 UUID 与疑似硬编码的真实云盘 Folder/File ID；
5. UTF-8 BOM 头；
6. 命令行通过 --forbid-words 动态传入的自定义禁用词（本脚本自身绝不硬编码任何私有敏感词）。
"""

from __future__ import annotations

import json
import re
from pathlib import Path
from typing import Any, Dict, List, Optional, Sequence, Tuple

SKIP_DIRS = {
    ".git",
    "__pycache__",
    ".pytest_cache",
    ".mypy_cache",
    "node_modules",
    ".venv",
    "venv",
    "dist",
    "build",
}
SKIP_EXTS = {
    ".png",
    ".jpg",
    ".jpeg",
    ".webp",
    ".gif",
    ".bmp",
    ".ico",
    ".pdf",
    ".zip",
    ".gz",
    ".tar",
    ".7z",
    ".ttf",
    ".otf",
    ".woff",
    ".woff2",
    ".pyc",
    ".pyo",
}

# 允许在公开文档/测试中出现的安全占位邮箱后缀
SAFE_EMAIL_DOMAINS = (
    "example.com",
    "example.org",
    "example.net",
    "users.noreply.github.com",
    "localhost",
)

# 仅在文档中允许出现的通用占位路径
SAFE_PATH_SNIPPETS = (
    "/Applications/Google Chrome.app",
    "/Applications/Microsoft Edge.app",
    "/Applications/Chromium.app",
    "/path/to/",
    "<your-",
    "<work_dir>",
)

PATTERNS: List[Tuple[str, re.Pattern[str]]] = [
    ("win_user_path", re.compile(r"[A-Za-z]:[\\/]Users[\\/][^\\/\s\"'`<>]+", re.IGNORECASE)),
    ("win_drive_path", re.compile(r"(?<![A-Za-z0-9_])[C-Zc-z]:[\\/][^\s\"'`<>]{3,}")),
    ("unix_home_path", re.compile(r"/(?:Users|home)/[A-Za-z0-9._-]+/")),
    ("wechat_dir", re.compile(r"xwechat_files|WeChat\s+Files", re.IGNORECASE)),
    ("github_token", re.compile(r"\b(?:ghp|gho|ghu|ghs|ghr)_[A-Za-z0-9]{20,}\b")),
    ("github_pat", re.compile(r"\bgithub_pat_[A-Za-z0-9_]{30,}\b")),
    ("openai_xai_key", re.compile(r"\b(?:sk|xai)-[A-Za-z0-9_-]{20,}\b")),
    ("google_api_key", re.compile(r"\bAIza[0-9A-Za-z_-]{30,}\b")),
    ("aws_key", re.compile(r"\bAKIA[0-9A-Z]{16}\b")),
    ("private_key", re.compile(r"-----BEGIN [A-Z ]*PRIVATE KEY-----")),
    ("uuid_literal", re.compile(r"\b[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}\b", re.IGNORECASE)),
    (
        "gdrive_id_assignment",
        re.compile(
            r"(?:folder[_-]?id|parent[_-]?id|drive[_-]?id)\s*[:=]\s*[\"']?(?![<A-Z_]{4,})([0-9A-Za-z_-]{25,45})[\"']?",
            re.IGNORECASE,
        ),
    ),
    ("email_literal", re.compile(r"\b[A-Za-z0-9._%+-]+@[A-Za-z0-9.-]+\.[A-Za-z]{2,}\b")),
]


def _is_safe_match(rule: str, match_text: str, line: str) -> bool:
    if rule == "email_literal":
        domain = match_text.rsplit("@", 1)[-1].lower()
        return any(domain == d or domain.endswith("." + d) for d in SAFE_EMAIL_DOMAINS)
    if rule in ("win_drive_path", "win_user_path", "unix_home_path"):
        if any(s in line for s in SAFE_PATH_SNIPPETS):
            return True
    if rule == "gdrive_id_assignment":
        # 允许全大写占位符或示例重复字符，例如 YOUR_FOLDER_ID_HERE 或 000000...
        val = match_text.split("=")[-1].split(":")[-1].strip(" \"'")
        if val.upper() == val or len(set(val)) <= 3 or "example" in val.lower() or "placeholder" in val.lower():
            return True
    return False


def scan_directory(
    root: Path,
    forbid_words: Optional[Sequence[str]] = None,
    check_bom: bool = True,
) -> Dict[str, Any]:
    """扫描目标目录并返回脱密检查结果。"""
    root = root.resolve()
    forbidden = [w.strip() for w in (forbid_words or []) if w and w.strip()]
    findings: List[Dict[str, Any]] = []
    files_scanned = 0

    for p in sorted(root.rglob("*")):
        if not p.is_file():
            continue
        rel = p.relative_to(root)
        if any(part in SKIP_DIRS for part in rel.parts):
            continue
        if p.suffix.lower() in SKIP_EXTS:
            continue

        raw = p.read_bytes()
        if b"\x00" in raw[:4096]:
            continue
        files_scanned += 1

        if check_bom and raw.startswith(b"\xef\xbb\xbf"):
            findings.append({"file": str(rel).replace("\\", "/"), "line": 1, "rule": "utf8_bom", "snippet": "UTF-8 BOM"})

        text = raw.decode("utf-8", errors="replace")
        # 跳过自身正则定义中的模式字面量误报
        is_self_scanner = rel.as_posix().endswith("scripts/audit_sanitize.py")

        for lno, line in enumerate(text.splitlines(), start=1):
            for rule, pat in PATTERNS:
                if is_self_scanner and rule in ("wechat_dir", "private_key", "win_user_path", "unix_home_path"):
                    continue
                for m in pat.finditer(line):
                    mt = m.group(0)
                    if _is_safe_match(rule, mt, line):
                        continue
                    findings.append(
                        {
                            "file": str(rel).replace("\\", "/"),
                            "line": lno,
                            "rule": rule,
                            "match": mt[:80],
                        }
                    )

            for fw in forbidden:
                if fw.lower() in line.lower():
                    findings.append(
                        {
                            "file": str(rel).replace("\\", "/"),
                            "line": lno,
                            "rule": "forbid_word",
                            "match": f"<matched_forbid_len_{len(fw)}>",
                        }
                    )

    return {
        "ok": len(findings) == 0,
        "root": str(root),
        "files_scanned": files_scanned,
        "finding_count": len(findings),
        "findings": findings,
    }


def main(argv: Optional[Sequence[str]] = None) -> int:
    import argparse

    ap = argparse.ArgumentParser(description="纯标准库脱密与仓库纯净度审计器")
    ap.add_argument("--root", default=".", help="待扫描根目录（默认当前目录）")
    ap.add_argument("--forbid-words", default="", help="逗号分隔的动态禁用词列表（仅当次生效，不落盘）")
    ap.add_argument("--no-bom-check", action="store_true", help="禁用 UTF-8 BOM 检测")
    args = ap.parse_args(argv)

    words = [w.strip() for w in args.forbid_words.split(",") if w.strip()]
    res = scan_directory(Path(args.root), forbid_words=words, check_bom=not args.no_bom_check)
    print(json.dumps(res, ensure_ascii=False, indent=2))
    return 0 if res["ok"] else 1


if __name__ == "__main__":
    raise SystemExit(main())
