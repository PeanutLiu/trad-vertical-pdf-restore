"""通用古籍与民国繁体竖排文献高精度繁简转换引擎。

特性：
1. 基于 OpenCC (t2s) 叠加通用古籍/民国异体字前置标准化表（覆盖 鬪/鬭/闘、砲/礮、僞/爲、眞/衆/羣 等）；
2. 内置通用汉语一对多繁简消歧词组保护（如 瞭望、覆灭/答复/反复、慰藉/借口、祇→只、沉着/显著、乾坤/干燥、系/联系 等），
   绝不硬编码特定书目专名；
3. 支持通过 glossary_patch（JSON 字典文件）为每本书外挂专属语境校订补丁；
4. 自动处理民国文献正文中的尊称挪抬空格（简体阅读版自然闭合，标题及繁体原貌版保留）。
"""

from __future__ import annotations

import json
import re
from pathlib import Path
from typing import Any, Dict, List, Optional, Tuple

import opencc

_CC = opencc.OpenCC("t2s")

# 1. 通用古籍/民国印刷常见异体字与旧字形前置标准化
PRE_VARIANT_MAP: Dict[str, str] = {
    "砲": "炮",
    "礮": "炮",
    "鬪": "鬥",
    "鬭": "鬥",
    "闘": "鬥",
    "僞": "偽",
    "爲": "為",
    "眞": "真",
    "衆": "眾",
    "峯": "峰",
    "羣": "群",
    "綫": "線",
    "邨": "村",
    "牀": "床",
    "衞": "衛",
    "强": "強",
    "敎": "教",
    "叙": "敘",
    "啓": "啟",
    "喫": "吃",
    "汙": "污",
    "滙": "匯",
    "祕": "秘",
    "册": "冊",
    "畧": "略",
    "麪": "麵",
    "凢": "凡",
    "囘": "回",
    "刼": "劫",
    "効": "效",
    "欵": "款",
    "恊": "協",
    "聨": "聯",
    "庻": "庶",
    "叅": "參",
    "偹": "備",
    "逺": "遠",
    "縂": "總",
    "纇": "類",
    "臺": "台",
}

# 2. 通用一对多繁简词组保护表（按长度降序应用，仅含通用汉语词汇，不含特定私有名词）
PROTECTED_PHRASES: List[Tuple[str, str]] = [
    ("瞭望監視哨", "瞭望监视哨"),
    ("瞭望哨", "瞭望哨"),
    ("瞭望臺", "瞭望台"),
    ("瞭望台", "瞭望台"),
    ("瞭望所", "瞭望所"),
    ("瞭望", "瞭望"),
    ("一覽表", "一览表"),
    ("傾覆", "倾覆"),
    ("覆滅", "覆灭"),
    ("覆沒", "覆没"),
    ("覆蓋", "覆盖"),
    ("顛覆", "颠覆"),
    ("重蹈覆轍", "重蹈覆辙"),
    ("全軍覆沒", "全军覆没"),
    ("翻覆", "翻覆"),
    ("答覆", "答复"),
    ("批覆", "批复"),
    ("回覆", "回复"),
    ("反覆", "反复"),
    ("往復", "往复"),
    ("收復", "收复"),
    ("光復", "光复"),
    ("恢復", "恢复"),
    ("報復", "报复"),
    ("克復", "克复"),
    ("慰藉", "慰藉"),
    ("狼藉", "狼藉"),
    ("枕藉", "枕藉"),
    ("藉口", "借口"),
    ("藉以", "借以"),
    ("藉此", "借此"),
    ("藉助", "借助"),
    ("藉機", "借机"),
    ("藉故", "借故"),
    ("藉為", "借为"),
    ("藉爲", "借为"),
    ("憑藉", "凭借"),
    ("依藉", "依借"),
    ("乾坤", "乾坤"),
    ("乾隆", "乾隆"),
    ("沈著", "沉着"),
    ("沉著", "沉着"),
    ("執著", "执着"),
    ("附著", "附着"),
    ("著陸", "着陆"),
    ("著彈", "着弹"),
    ("著火", "着火"),
    ("著手", "着手"),
    ("著重", "着重"),
    ("著眼", "着眼"),
    ("著想", "着想"),
    ("著急", "着急"),
    ("著名", "著名"),
    ("著稱", "著称"),
    ("顯著", "显著"),
    ("卓著", "卓著"),
    ("昭著", "昭著"),
    ("編著", "编著"),
    ("著作", "著作"),
    ("專著", "专著"),
    ("名著", "名著"),
    ("原著", "原著"),
    ("土著", "土著"),
    ("祇有", "只有"),
    ("祇要", "只要"),
    ("祇須", "只须"),
    ("祇因", "只因"),
    ("祇是", "只是"),
    ("祇能", "只能"),
    ("祇得", "只得"),
    ("祇見", "只见"),
    ("祇剩", "只剩"),
    ("祇在", "只在"),
    ("祇求", "只求"),
    ("祇為", "只为"),
    ("祇限", "只限"),
    ("祇計", "只计"),
    ("祇具", "只具"),
    ("祇餘", "只余"),
    ("祇就", "只就"),
    ("祇顧", "只顾"),
    ("祇知", "只知"),
    ("祇可", "只可"),
    ("祇好", "只好"),
    ("祇憑", "只凭"),
    ("祇怕", "只怕"),
    ("祇圖", "只图"),
    ("祇惜", "只惜"),
    ("祇宜", "只宜"),
    ("祇待", "只待"),
    ("祇屬", "只属"),
    ("祇作", "只作"),
    ("祇佔", "只占"),
    ("祇以", "只以"),
    ("祇留", "只留"),
    ("祇靠", "只靠"),
    ("祇供", "只供"),
    ("祇及", "只及"),
    ("祇用", "只用"),
    ("祇令", "只令"),
    ("祇派", "只派"),
    ("祇許", "只许"),
    ("祇負", "只负"),
    ("祇將", "只将"),
    ("祇於", "只于"),
    ("祇對", "只对"),
    ("不祇", "不只"),
    ("豈祇", "岂只"),
    ("淞滬", "淞沪"),
    ("松滬", "淞沪"),
    ("瀋陽", "沈阳"),
    ("乾脆", "干脆"),
    ("乾燥", "干燥"),
    ("乾旱", "干旱"),
    ("乾涸", "干涸"),
    ("乾糧", "干粮"),
    ("乾電池", "干电池"),
    ("幹部", "干部"),
    ("骨幹", "骨干"),
    ("主幹", "主干"),
    ("幹線", "干线"),
    ("樹幹", "树干"),
    ("才幹", "才干"),
    ("強幹", "强干"),
    ("精幹", "精干"),
    ("徵募", "征募"),
    ("徵集", "征集"),
    ("徵用", "征用"),
    ("徵調", "征调"),
    ("徵兵", "征兵"),
    ("徵發", "征发"),
    ("徵兆", "征兆"),
    ("徵候", "征候"),
    ("特徵", "特征"),
    ("象徵", "象征"),
    ("鬆懈", "松懈"),
    ("鬆弛", "松弛"),
    ("鬆動", "松动"),
    ("寬鬆", "宽松"),
    ("疏鬆", "疏松"),
    ("聯繫", "联系"),
    ("聯絡", "联络"),
    ("聯隊", "联队"),
    ("聯合", "联合"),
    ("聯盟", "联盟"),
    ("關聯", "关联"),
    ("系統", "系统"),
    ("係數", "系数"),
    ("關係", "关系"),
    ("體系", "体系"),
    ("係由", "系由"),
    ("係屬", "系属"),
    ("係以", "系以"),
    ("係於", "系于"),
    ("係在", "系在"),
    ("係為", "系为"),
    ("係指", "系指"),
    ("係依", "系依"),
    ("係採", "系采"),
    ("係因", "系因"),
    ("確係", "确系"),
    ("實係", "实系"),
    ("原係", "原系"),
    ("均係", "均系"),
    ("皆係", "皆系"),
    ("多係", "多系"),
    ("全係", "全系"),
    ("純係", "纯系"),
    ("本係", "本系"),
    ("蓋係", "盖系"),
    ("乃係", "乃系"),
    ("亦係", "亦系"),
    ("並係", "并系"),
    ("祇係", "只系"),
    ("只係", "只系"),
    ("砲臺", "炮台"),
    ("炮臺", "炮台"),
    ("高射砲", "高射炮"),
]
PROTECTED_PHRASES.sort(key=lambda x: len(x[0]), reverse=True)

POST_FIXES: List[Tuple[str, str]] = [
    ("了望", "瞭望"),
    ("炮臺", "炮台"),
    ("砲台", "炮台"),
    ("砲臺", "炮台"),
    ("沈着", "沉着"),
    ("沉著", "沉着"),
    ("执著", "执着"),
    ("附著", "附着"),
    ("著陆", "着陆"),
    ("著弹", "着弹"),
    ("著火", "着火"),
    ("著手", "着手"),
    ("著重", "着重"),
    ("著眼", "着眼"),
    ("著想", "着想"),
    ("祇有", "只有"),
    ("祇要", "只要"),
    ("祇是", "只是"),
    ("祇能", "只能"),
    ("祇因", "只因"),
    ("祇得", "只得"),
    ("祇须", "只须"),
    ("祇见", "只见"),
    ("祇剩", "只剩"),
    ("祇在", "只在"),
    ("祇余", "只余"),
    ("祇可", "只可"),
    ("祇好", "只好"),
    ("祇为", "只为"),
    ("祇限", "只限"),
    ("祇属", "只属"),
    ("祇占", "只占"),
    ("祇留", "只留"),
    ("祇供", "只供"),
    ("祇用", "只用"),
    ("祇及", "只及"),
    ("祇靠", "只靠"),
    ("祇作", "只作"),
    ("祇顾", "只顾"),
    ("祇知", "只知"),
    ("祇凭", "只凭"),
    ("不祇", "不只"),
    ("岂祇", "岂只"),
]

# 民国文献常见挪抬尊称（正文简体化时闭合前面孤立挪抬空格）
_NUOTAI_TARGETS = ("领袖", "委员长", "总裁", "总统", "总司令", "主席", "钧座", "国父", "先烈")


def load_glossary_patch(patch_path: Optional[Path]) -> List[Tuple[str, str]]:
    """读取用户为特定文献外挂的繁简专名补丁词典（JSON 字典格式）。"""
    if not patch_path or not patch_path.exists():
        return []
    raw = json.loads(patch_path.read_text(encoding="utf-8"))
    if isinstance(raw, dict):
        return sorted([(str(k), str(v)) for k, v in raw.items() if k], key=lambda x: len(x[0]), reverse=True)
    return []


def trad_to_simp(
    text: str,
    collapse_nuotai: bool = True,
    extra_patch: Optional[List[Tuple[str, str]]] = None,
) -> str:
    """将繁体古籍/民国文献文本精准转换为规范简体中文。"""
    if not text:
        return ""

    s = str(text)
    placeholders: Dict[str, str] = {}
    idx = 0

    for src, dst in (extra_patch or []) + PROTECTED_PHRASES:
        if src in s:
            token = f"\uE000{idx}\uE001"
            s = s.replace(src, token)
            placeholders[token] = dst
            idx += 1

    s = "".join(PRE_VARIANT_MAP.get(ch, ch) for ch in s)
    s = _CC.convert(s)

    for token, dst in placeholders.items():
        s = s.replace(token, dst)

    for bad, good in POST_FIXES:
        if bad in s:
            s = s.replace(bad, good)

    if collapse_nuotai:
        for nt in _NUOTAI_TARGETS:
            s = re.sub(rf"([\u4e00-\u9fff])[ \u3000]+({nt})", r"\1\2", s)

    return s


def convert_page_to_simp(
    data: Dict[str, Any],
    extra_patch: Optional[List[Tuple[str, str]]] = None,
) -> Dict[str, Any]:
    """将单页繁体结构化 JSON 深度转换为等价简体结构化 JSON（完整保留坐标与合并单元格）。"""
    out = json.loads(json.dumps(data, ensure_ascii=False))
    out["source_language"] = "zh-Hans"

    def _conv(v: Any, collapse: bool = True) -> Any:
        if isinstance(v, str):
            return trad_to_simp(v, collapse_nuotai=collapse, extra_patch=extra_patch)
        return v

    for k in (
        "cover_title",
        "subtitle",
        "author",
        "title",
        "caption",
        "extracted_text",
        "running_header",
        "page_number_label",
        "table_number",
        "table_title",
        "table_notes",
    ):
        if k in out and isinstance(out[k], str):
            out[k] = _conv(out[k], collapse=(k not in ("cover_title", "title")))

    def _conv_rows(rows: Any) -> Any:
        if not isinstance(rows, list):
            return rows
        res = []
        for row in rows:
            if not isinstance(row, list):
                res.append(row)
                continue
            nrow = []
            for cell in row:
                if isinstance(cell, dict):
                    nc = dict(cell)
                    if "text" in nc:
                        nc["text"] = _conv(nc["text"], collapse=True)
                    nrow.append(nc)
                elif isinstance(cell, str):
                    nrow.append(_conv(cell, collapse=True))
                else:
                    nrow.append(cell)
            res.append(nrow)
        return res

    for sec in ("thead_rows", "tbody_rows", "tfoot_rows"):
        if sec in out:
            out[sec] = _conv_rows(out[sec])

    if isinstance(out.get("blocks"), list):
        for blk in out["blocks"]:
            if not isinstance(blk, dict):
                continue
            kind = blk.get("kind", "")
            is_heading = kind in ("title", "chapter_title", "section_title", "heading", "toc_entry", "signature")
            for k in (
                "text",
                "caption",
                "title",
                "extracted_text",
                "table_number",
                "table_title",
                "table_notes",
                "page_ref",
                "marker",
            ):
                if k in blk and isinstance(blk[k], str):
                    blk[k] = _conv(blk[k], collapse=(not is_heading))
            for sec in ("thead_rows", "tbody_rows", "tfoot_rows"):
                if sec in blk:
                    blk[sec] = _conv_rows(blk[sec])

    if isinstance(out.get("handwritten_notes"), list):
        for hn in out["handwritten_notes"]:
            if isinstance(hn, dict):
                for k in ("location", "content", "text"):
                    if k in hn and isinstance(hn[k], str):
                        hn[k] = _conv(hn[k], collapse=True)

    return out
