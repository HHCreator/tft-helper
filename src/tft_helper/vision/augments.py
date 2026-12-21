"""从文字识别结果里认出海克斯三选一界面上的几张卡。

不靠固定坐标：截游戏画面中间一条横带（卡片标题所在的高度，上下留了余量），把每行文字和 MetaTFT 的
海克斯名称比对。至少认出两张、而且标题在同一排，才算选择界面真的打开了，这样平时画面上偶然出现的
文字（棋子名、羁绊名、聊天）不会误报。卡片按从左到右的顺序返回。

位置参考 1920×1080 的画面：三张卡左右对称地排在画面正中，相邻两张的中心相距约 406 像素
（画面高度的 0.376 倍），卡片标题大约在画面高度的 51%~54% 处。别的分辨率下卡片跟着画面高度缩放，
带鱼屏两边多出来的地方没有卡片，所以横带的左右范围也按画面高度算。
认出两张时，按“左右对称”推算第三张在哪（missing_slots），给它标上“没认出”。

OCR 会出现错字、漏字、多出标点或空格，所以名称先归一化再精确匹配，匹配不上再用编辑相似度找最接近的。
两个字以内的名称只接受完全一致：界面上的短词和很多名称只差一两个字，模糊匹配会误认。
一次三选一的几张卡品质一样（都是银、金或彩）：OCR 漏掉名字末尾的级别时（“电火花 II”读成“电火花”，
两张是不同品质、不同强度档的卡），按另外几张的品质换成同名的那个版本（same_rarity）。
"""

from __future__ import annotations

import re
import unicodedata
from collections import Counter
from dataclasses import dataclass
from difflib import SequenceMatcher
from statistics import median
from typing import Iterable

from tft_helper.data.models import Augment
from tft_helper.vision.ocr import OcrLine

# 截取的横带：上下占游戏画面高度的比例；左右是画面中心往两边各多少（占画面高度的比例）
BAND_TOP, BAND_BOTTOM = 0.40, 0.64
BAND_HALF_WIDTH = 0.62
# 同一排标题的高度差不能超过画面高度的这个比例
SAME_ROW_TOLERANCE = 0.02
MIN_CARDS = 2
MAX_CARDS = 4
LAYOUT_CARDS = 3
# 相邻两张卡中心的距离（占画面高度的比例）：可以接受的范围、最常见的值
SLOT_SPACING = (0.25, 0.5)
TYPICAL_SPACING = 0.376
# 两个认出的标题离得太近（不到这个距离）就是同一张卡上的字，只算分数高的那个
MIN_CARD_GAP = 0.15
# 认出的标题中心离推算的卡片中心最多差多少（占间距的比例）
SLOT_FIT = 0.25
# 分辨率低于 1080p 时，先把截图放大到相当于 1080p 的大小再识别（字太小会认错）
REFERENCE_HEIGHT = 1080
MAX_UPSCALE = 2.0

# 归一化时去掉的字符：空白和常见中英文标点（名称里的“！”“：”有时被 OCR 漏掉）。“+”不去：认知税 和 认知税+ 是两张卡
_DROP = set(" \t\r\n　:：·・!！?？,，.。、-—–_'\"“”‘’()（）[]【】「」《》")
MIN_SCORE = 0.6
EXACT_ONLY_MAX_LEN = 2
_MEMO_SIZE = 4096
# 名称末尾的级别：电火花 II、珠光莲花 Ⅱ、认知税+（同一张卡不同品质的几个版本）
_LEVEL_SUFFIX = re.compile(r"(?:\s+[IVX]+|\s*[\u2160-\u216b]|\s*\+)$")


def normalize_name(text: str) -> str:
    text = unicodedata.normalize("NFKC", text or "")
    return "".join(ch for ch in text if ch not in _DROP).lower()


def base_name(name: str) -> str:
    """去掉名称末尾的级别（II、Ⅲ、+）再归一化：同一张卡的几个版本得到同一个名字。"""
    return normalize_name(_LEVEL_SUFFIX.sub("", (name or "").strip()))


@dataclass(frozen=True)
class AugmentMatch:
    augment: Augment
    score: float   # 1.0 表示归一化后完全一致
    text: str      # OCR 读出来的原文


class AugmentIndex:
    """海克斯名称 → 海克斯。同名的几张（比如两个“盲盒”）优先用在强度榜上的那张。"""

    def __init__(self, augments: Iterable[Augment]) -> None:
        self._by_norm: dict[str, Augment] = {}
        for aug in augments:
            key = normalize_name(aug.name)
            if not key:
                continue
            existing = self._by_norm.get(key)
            if existing is None or (aug.tier and not existing.tier):
                self._by_norm[key] = aug
        self._matchers = {k: SequenceMatcher(None, "", k, autojunk=False) for k in self._by_norm}
        self._memo: dict[str, AugmentMatch | None] = {}
        self._families: dict[str, list[Augment]] = {}
        for aug in self._by_norm.values():
            self._families.setdefault(base_name(aug.name), []).append(aug)

    def sibling(self, augment: Augment, rarity: str) -> Augment | None:
        """同一张卡另一个品质的版本（电火花 → 电火花 II），没有时返回 None。"""
        for other in self._families.get(base_name(augment.name), ()):
            if other.rarity == rarity and other.id != augment.id:
                return other
        return None

    def __len__(self) -> int:
        return len(self._by_norm)

    def match(self, text: str) -> AugmentMatch | None:
        if text in self._memo:
            return self._memo[text]
        result = self._match(text)
        if len(self._memo) >= _MEMO_SIZE:
            self._memo.clear()
        self._memo[text] = result
        return result

    def _match(self, text: str) -> AugmentMatch | None:
        key = normalize_name(text)
        if not key:
            return None
        if key in self._by_norm:
            return AugmentMatch(self._by_norm[key], 1.0, text)
        if len(key) <= EXACT_ONLY_MAX_LEN:
            return None
        best: tuple[float, int, str] | None = None
        for norm, matcher in self._matchers.items():
            matcher.set_seq1(key)
            floor = MIN_SCORE if best is None else max(MIN_SCORE, best[0])
            # 先用两个便宜的上限筛掉不可能更像的名称，只给剩下的算准确的相似度（结果和挨个算一样）
            if matcher.real_quick_ratio() < floor or matcher.quick_ratio() < floor:
                continue
            score = matcher.ratio()
            tie = -abs(len(norm) - len(key))   # 分数一样时选长度更接近的
            if best is None or (score, tie) > (best[0], best[1]):
                best = (score, tie, norm)
        if best is None or best[0] < MIN_SCORE:
            return None
        return AugmentMatch(self._by_norm[best[2]], round(best[0], 3), text)


@dataclass(frozen=True)
class Band:
    """横带在游戏画面里的位置（像素，相对游戏画面左上角）。"""

    left: int
    top: int
    width: int
    height: int


def title_band(game_width: int, game_height: int) -> Band:
    half = round(game_height * BAND_HALF_WIDTH)
    center = game_width // 2
    left = max(0, center - half)
    right = min(game_width, center + half)
    top = round(game_height * BAND_TOP)
    bottom = round(game_height * BAND_BOTTOM)
    return Band(left, top, right - left, bottom - top)


def ocr_scale(game_height: int) -> float:
    """识别前截图要放大几倍。"""
    return min(MAX_UPSCALE, max(1.0, REFERENCE_HEIGHT / max(1, game_height)))


def unscale_lines(lines: Iterable[OcrLine], scale: float) -> list[OcrLine]:
    """把放大后图片上的坐标换回原截图的坐标。"""
    if scale == 1.0:
        return list(lines)
    return [OcrLine(l.text, l.x / scale, l.y / scale, l.w / scale, l.h / scale, l.score) for l in lines]


@dataclass(frozen=True)
class DetectedCard:
    match: AugmentMatch
    line: OcrLine   # 坐标是相对横带的像素


def detect_cards(lines: Iterable[OcrLine], index: AugmentIndex, game_height: float) -> list[DetectedCard]:
    """认出的卡（从左到右）。认不出两张在同一排的，返回空列表。"""
    found = []
    for line in lines:
        match = index.match(line.text)
        if match is not None:
            found.append(DetectedCard(match, line))
    # 分数高的先占：一个海克斯只出现一次，离得太近的两行字只算一张卡
    found.sort(key=lambda c: c.match.score, reverse=True)
    gap = MIN_CARD_GAP * game_height
    cards: list[DetectedCard] = []
    for card in found:
        if any(c.match.augment.id == card.match.augment.id for c in cards):
            continue
        if any(abs(c.line.cx - card.line.cx) < gap and abs(c.line.cy - card.line.cy) < gap for c in cards):
            continue
        cards.append(card)
    if len(cards) < MIN_CARDS:
        return []
    row = median(c.line.cy for c in cards)
    tolerance = SAME_ROW_TOLERANCE * game_height
    cards = [c for c in cards if abs(c.line.cy - row) <= tolerance]
    if len(cards) < MIN_CARDS:
        return []
    if len(cards) > MAX_CARDS:
        cards = sorted(cards, key=lambda c: c.match.score, reverse=True)[:MAX_CARDS]
    return same_rarity(sorted(cards, key=lambda c: c.line.cx), index)


def same_rarity(cards: list[DetectedCard], index: AugmentIndex) -> list[DetectedCard]:
    """一次三选一的几张卡品质一样。有一张和另外几张（至少两张）不一样、而且它有那个品质的同名版本时，
    多半是 OCR 漏了名字末尾的级别（“电火花 II”读成“电火花”），换成那个版本。"""
    rarities = [c.match.augment.rarity for c in cards if c.match.augment.rarity]
    if not rarities:
        return cards
    common, count = Counter(rarities).most_common(1)[0]
    if count < 2 or count == len(cards):
        return cards
    used = {c.match.augment.id for c in cards}
    fixed = []
    for card in cards:
        augment = card.match.augment
        if augment.rarity and augment.rarity != common:
            other = index.sibling(augment, common)
            if other is not None and other.id not in used:
                used.add(other.id)
                card = DetectedCard(AugmentMatch(other, card.match.score, card.match.text), card.line)
        fixed.append(card)
    return fixed


@dataclass(frozen=True)
class Slot:
    """推算出来、没认出的一张卡（横带里的像素）：卡片中心的横坐标、相邻两张卡中心的距离。"""

    cx: float
    spacing: float


def missing_slots(cards: list[DetectedCard], band_width: float, game_height: float) -> list[Slot]:
    """三张卡左右对称地排在横带正中（横带本身以画面中心为中心）。认出两张时推算第三张在哪；
    认出的位置怎么排都对不上（比如认错了）时返回空列表，不瞎猜。"""
    centers = sorted(c.line.cx for c in cards)
    if len(centers) != LAYOUT_CARDS - 1:
        return []
    lo, hi = SLOT_SPACING[0] * game_height, SLOT_SPACING[1] * game_height
    d = centers[1] - centers[0]
    spacings = [s for s in (d, d / 2) if lo <= s <= hi]
    mid = band_width / 2
    for spacing in sorted(spacings, key=lambda s: abs(s - TYPICAL_SPACING * game_height)):
        slots = [mid + (i - 1) * spacing for i in range(LAYOUT_CARDS)]
        taken = set()
        for x in centers:
            i = min(range(LAYOUT_CARDS), key=lambda k: abs(slots[k] - x))
            if abs(slots[i] - x) > SLOT_FIT * spacing or i in taken:
                break
            taken.add(i)
        else:
            return [Slot(x, spacing) for i, x in enumerate(slots) if i not in taken]
    return []
