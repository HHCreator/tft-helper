"""把 MetaTFT lookup 里的说明文字变成纯文本。

说明里夹着游戏的富文本标签，例如
``在战斗开始<TFTCurveTable row="InitialStunDelayInSeconds"/>秒后，晕眩……<Rules>2024云顶之弈澳门公开赛</>``。
数值标签按同一条目的 curveValues 换成数字，其余标签去掉、只留里面的字。
"""

from __future__ import annotations

import re
from typing import Any

_CURVE = re.compile(r"<TFTCurveTable\b([^>]*)/>", re.IGNORECASE)
_ATTR = re.compile(r'(\w+)="([^"]*)"')
_SELF_CLOSING = re.compile(r"<[A-Za-z][^<>]*/>")
_TAG = re.compile(r"</?[A-Za-z][^<>]*>|</>")
_PLACEHOLDER = re.compile(r"%i:[A-Za-z]+%")
_SPACES = re.compile(r"[ \t]+")
_BLANK_LINES = re.compile(r"\n{3,}")


def _num(value: float) -> str:
    text = f"{value:.2f}".rstrip("0").rstrip(".")
    return "0" if text in ("-0", "") else text


def _curve_value(attrs: dict[str, str], curves: dict[str, Any]) -> str:
    row = attrs.get("row", "")
    points = curves.get(row)
    if not points:
        return "?"
    values: list[float] = []
    for point in points:
        value = point[1] if isinstance(point, (list, tuple)) and len(point) > 1 else point
        if isinstance(value, (int, float)) and value not in values:
            values.append(float(value))
    if not values:
        return "?"
    fmt = attrs.get("format", "").lower()
    if fmt in ("p", "percent"):
        return "/".join(_num(v * 100) for v in values) + "%"
    if fmt == "percentminusone":
        return "/".join(_num((v - 1) * 100) for v in values) + "%"
    return "/".join(_num(v) for v in values)


def plain_text(desc: str | None, curves: dict[str, Any] | None = None) -> str:
    """富文本说明 → 纯文本。curves 是条目的 curveValues（没有时数值写成“?”）。"""
    if not desc:
        return ""
    curves = curves or {}
    text = desc.replace("\r\n", "\n").replace("<br>", "\n").replace("<br/>", "\n")
    text = _CURVE.sub(lambda m: _curve_value(dict(_ATTR.findall(m.group(1))), curves), text)
    text = _SELF_CLOSING.sub("", text)
    text = _TAG.sub("", text)
    text = _PLACEHOLDER.sub("", text)
    text = _SPACES.sub(" ", text)
    text = "\n".join(line.strip() for line in text.split("\n"))
    return _BLANK_LINES.sub("\n\n", text).strip()


def strip_markup(name: str | None) -> str:
    """名字里偶尔也有标签（如 ``<img id="Icon.Composer"/>即兴先锋``）。"""
    return plain_text(name or "")
