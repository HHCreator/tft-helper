"""录像画面上的文字和数字识别，以及拿读出来的字去对名字表。

界面上的字位置固定，所以大多数地方不用先“找字在哪”，直接把裁好的一小块交给识别模型，一块几毫秒。
模型对单独一个数字（尤其是“1”）认不准，numbers() 另外用笔画帮忙：先数有几个亮的连通块，
又细又高的就是 1；其余的把小图左右拼两份再认，两半读出来一样就算数，不一样再看单独一份读出来的位数对不对。
"""

from __future__ import annotations

import re
import unicodedata
from dataclasses import dataclass
from difflib import SequenceMatcher
from typing import Any, Collection, Iterable, Sequence

import numpy as np
from PIL import Image

from tft_helper.vision.augments import normalize_name
from tft_helper.vision.ocr import OcrEngine, OcrLine, create_engine

# 数字的高度（1080p 像素）：太矮的是标点、杂点，太高的是边框
DIGIT_HEIGHT = (9, 30)
ONE_MAX_ASPECT = 0.42
MARGIN = 5                # 识别前把小图裁到离数字这么近（像素）：留太多空，6 会认成 5


class TextReader:
    """lines()：先找字再认（一大块里有好几行字时用）；texts()：每张小图正好一行字，只认不找，快很多。"""

    def __init__(self, engine: OcrEngine | None = None) -> None:
        self.engine = engine or create_engine()
        rapid: Any = getattr(self.engine, "_ocr", None)
        # RapidOCR 1.4.x 叫 text_rec，1.2.x 叫 text_recognizer
        self._rec = getattr(rapid, "text_rec", None) or getattr(rapid, "text_recognizer", None)

    def lines(self, image: np.ndarray) -> list[OcrLine]:
        return self.engine.recognize(Image.fromarray(image))

    def texts(self, crops: Sequence[np.ndarray]) -> list[tuple[str, float]]:
        if not crops:
            return []
        if self._rec is None:   # 别的识别引擎：退回“先找再认”
            return [max(((l.text, l.score) for l in self.lines(c)), key=lambda x: x[1], default=("", 0.0)) for c in crops]
        result = self._rec([np.ascontiguousarray(c) for c in crops])[0]
        # 字隔得开时会认成全角的“１０／１０”，一律换成半角
        return [(unicodedata.normalize("NFKC", str(r[0])), float(r[1])) for r in result]

    def numbers(self, crops: Sequence[np.ndarray]) -> list[int | None]:
        """每张小图里的一个整数。"""
        out: list[int | None] = [None] * len(crops)
        ask: list[tuple[int, int]] = []
        images: list[np.ndarray] = []
        for i, crop in enumerate(crops):
            shapes = glyphs(crop)
            if not shapes or len(shapes) > 3:
                continue
            if all(w <= ONE_MAX_ASPECT * h for _, _, w, h in shapes):
                out[i] = int("1" * len(shapes))
                continue
            x0, x1 = min(x for x, _, _, _ in shapes) - MARGIN, max(x + w for x, _, w, _ in shapes) + MARGIN
            y0, y1 = min(y for _, y, _, _ in shapes) - MARGIN, max(y + h for _, y, _, h in shapes) + MARGIN
            tight = crop[max(0, y0):y1, max(0, x0):x1]
            ask.append((i, len(shapes)))
            images += [np.concatenate([tight, tight], axis=1), tight]
        texts = [re.sub(r"\D", "", text) for text, _ in self.texts(images)]
        for k, (i, count) in enumerate(ask):
            double, single = texts[2 * k], texts[2 * k + 1]
            if len(double) == 2 * count and double[:count] == double[count:]:
                out[i] = int(double[:count])
            elif len(single) == count:
                out[i] = int(single)
        return out


def _blobs(crop: np.ndarray) -> list[tuple[int, int, int, int, int]]:
    """亮的连通块 (x, y, 宽, 高, 面积)。"""
    import cv2

    gray = crop.min(axis=2) if crop.ndim == 3 else crop   # 白字三个通道都高；彩色的底和图标最小通道低
    if int(gray.max()) - int(gray.min()) < 40:
        return []
    _, mask = cv2.threshold(gray.astype(np.uint8), 0, 255, cv2.THRESH_BINARY + cv2.THRESH_OTSU)
    count, _, stats, _ = cv2.connectedComponentsWithStats(mask, connectivity=8)
    return [tuple(int(v) for v in stats[i]) for i in range(1, count)]


def glyphs(crop: np.ndarray) -> list[tuple[int, int, int, int]]:
    """亮字的连通块 (x, y, 宽, 高)，从左到右；只留高度像数字的。"""
    height, width = crop.shape[:2]
    found = []
    for x, y, w, h, area in _blobs(crop):
        touches = x == 0 or x + w == width
        if DIGIT_HEIGHT[0] <= h <= DIGIT_HEIGHT[1] and h < height and w <= 1.3 * h and area >= 10 and not touches:
            found.append((x, y, w, h))
    if not found:
        return []
    tallest = max(h for _, _, _, h in found)
    return sorted(g for g in found if g[3] >= 0.75 * tallest)


def negative(crop: np.ndarray) -> bool:
    """数字左边紧挨着有没有负号：一小条横的，和数字的中间一样高。"""
    digits = glyphs(crop)
    if not digits:
        return False
    x0, y0, _, tall = digits[0]
    return any(w >= 1.5 * h and w >= 4 and h <= 0.35 * tall and 0 <= x0 - (x + w) <= 0.6 * tall
               and abs(y + h / 2 - (y0 + tall / 2)) <= 0.2 * tall for x, y, w, h, _ in _blobs(crop))


@dataclass(frozen=True)
class NameMatch:
    id: str
    score: float   # 1.0 = 归一化后完全一样
    text: str


class NameIndex:
    """名字 → id。认错一两个字也能对上；allow 限定只在这些 id 里找（比如商店里已经知道是几费）。

    两个字的中文名认错一个字，相似度只剩 0.5：short 是这种名字的最低要求（默认和别的一样，认错就不算）。"""

    def __init__(self, names: Iterable[tuple[str, str]], floor: float = 0.6, short: float | None = None) -> None:
        self.floor = floor
        self.short = floor if short is None else short
        self._names: dict[str, list[str]] = {}
        for name, ident in names:
            key = normalize_name(name)
            if key and ident not in self._names.setdefault(key, []):
                self._names[key].append(ident)
        self._memo: dict[tuple[str, frozenset[str] | None], NameMatch | None] = {}

    def __len__(self) -> int:
        return len(self._names)

    def match(self, text: str, allow: Collection[str] | None = None) -> NameMatch | None:
        limit = frozenset(allow) if allow is not None else None
        key = (text, limit)
        if key not in self._memo:
            if len(self._memo) > 20000:
                self._memo.clear()
            self._memo[key] = self._match(text, limit)
        return self._memo[key]

    def _match(self, text: str, allow: frozenset[str] | None) -> NameMatch | None:
        wanted = normalize_name(text)
        if not wanted:
            return None
        scored: list[tuple[float, str, str]] = []
        for name, idents in self._names.items():
            usable = [i for i in idents if allow is None or i in allow]
            if not usable:
                continue
            if name == wanted:
                return NameMatch(usable[0], 1.0, text)
            scored.append((SequenceMatcher(None, wanted, name, autojunk=False).ratio(), usable[0], name))
        if not scored:
            return None
        scored.sort(reverse=True)
        score, ident, name = scored[0]
        if score < (self.short if len(name) <= 2 and not name.isascii() else self.floor):
            return None
        # 差一点就分不清的不猜
        if len(scored) > 1 and score - scored[1][0] < 0.08:
            return None
        return NameMatch(ident, round(score, 3), text)
