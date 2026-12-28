"""文字识别读到的字 → 名称表里的条目（海克斯、装备共用）。

OCR 会出现错字、漏字、多出标点或空格，所以名称先归一化再精确匹配，匹配不上再用编辑相似度找最接近的。
两个字以内的名称只接受完全一致：界面上的短词和很多名称只差一两个字，模糊匹配会误认。
中文和英文的名称可以放在同一张表里（玩英文客户端时认英文名）：中文的字只和中文名比，英文的只和英文名比。
英文只有二十几个字母，不相干的两个词也有不少字母一样，局内识别时要更像才算（MIN_SCORE_EN：
2026-12-24 拿全部英文名试，认错两个字母还有九成以上对得上，界面上别的英文词基本够不着）。

NameIndex 是另一种比法，录像识别和开发者功能的购买框标记用：已经知道这里写的一定是个英雄名（甚至知道是几费），
只差是哪一个，所以两个字的名字认错一个也能对上，两个名字差不多像时宁可不认。
"""

from __future__ import annotations

import unicodedata
from dataclasses import dataclass
from difflib import SequenceMatcher
from typing import Callable, Collection, Generic, Iterable, TypeVar

# 归一化时去掉的字符：空白和常见中英文标点（名称里的“！”“：”有时被 OCR 漏掉）。“+”不去：认知税 和 认知税+ 是两张卡
_DROP = set(" \t\r\n　:：·・!！?？,，.。、-—–_'\"“”‘’()（）[]【】「」《》")
MIN_SCORE = 0.6
MIN_SCORE_EN = 0.75
EXACT_ONLY_MAX_LEN = 2
_MEMO_SIZE = 4096
# 识别文字的模型不认识“烬”：名字条上单独这一个字，读出来总是别的火字旁的字（烟、烧、焗、煜……），从来没对过
EMBER, FIRE_FIRST, FIRE_LAST = "烬", "火", "爩"      # 火字旁的字在 Unicode 里是连着的

T = TypeVar("T")


def normalize_name(text: str) -> str:
    # 带重音的英文字母 OCR 只认得出不带的：Piñata → pinata
    text = "".join(ch for ch in unicodedata.normalize("NFKD", text or "") if not unicodedata.combining(ch))
    return "".join(ch for ch in unicodedata.normalize("NFKC", text) if ch not in _DROP).lower()


class NameTable(Generic[T]):
    """名称 → 条目。better(新的, 原来的) 决定同名的几个用哪个，默认用先放进来的。
    min_score_en 是英文名至少要多像。"""

    def __init__(self, entries: Iterable[tuple[str, T]], better: Callable[[T, T], bool] | None = None,
                 min_score_en: float = MIN_SCORE_EN) -> None:
        self._min_score = {True: min_score_en, False: MIN_SCORE}   # 是不是纯英文 → 至少多像
        self._by_norm: dict[str, T] = {}
        for name, entry in entries:
            key = normalize_name(name)
            if key and (key not in self._by_norm or (better is not None and better(entry, self._by_norm[key]))):
                self._by_norm[key] = entry
        self._matchers: dict[bool, dict[str, SequenceMatcher]] = {True: {}, False: {}}
        for key in self._by_norm:
            self._matchers[key.isascii()][key] = SequenceMatcher(None, "", key, autojunk=False)
        self._memo: dict[str, tuple[T, float] | None] = {}

    def __len__(self) -> int:
        return len(self._by_norm)

    def values(self) -> Iterable[T]:
        return self._by_norm.values()

    def match(self, text: str) -> tuple[T, float] | None:
        """最像的条目和相似度（1.0 是归一化后完全一样），都不够像时是 None。"""
        if text not in self._memo:
            if len(self._memo) >= _MEMO_SIZE:
                self._memo.clear()
            self._memo[text] = self._match(normalize_name(text))
        return self._memo[text]

    def _match(self, key: str) -> tuple[T, float] | None:
        if not key:
            return None
        if key in self._by_norm:
            return self._by_norm[key], 1.0
        if len(key) <= EXACT_ONLY_MAX_LEN:
            return None
        lowest = self._min_score[key.isascii()]
        best: tuple[float, int, str] | None = None
        for norm, matcher in self._matchers[key.isascii()].items():
            matcher.set_seq1(key)
            floor = lowest if best is None else max(lowest, best[0])
            # 先用两个便宜的上限筛掉不可能更像的名称，只给剩下的算准确的相似度（结果和挨个算一样）
            if matcher.real_quick_ratio() < floor or matcher.quick_ratio() < floor:
                continue
            score = matcher.ratio()
            tie = -abs(len(norm) - len(key))   # 分数一样时选长度更接近的
            if best is None or (score, tie) > (best[0], best[1]):
                best = (score, tie, norm)
        if best is None or best[0] < lowest:
            return None
        return self._by_norm[best[2]], round(best[0], 3)


@dataclass(frozen=True)
class NameMatch:
    id: str
    score: float   # 1.0 = 归一化后完全一样
    text: str


class NameIndex:
    """名字 → id。认错一两个字也能对上；allow 限定只在这些 id 里找（比如商店里已经知道是几费）。

    两个字的中文名认错一个字，相似度只剩 0.5：short 是这种名字的最低要求（默认和别的一样，认错就不算）。
    只读出一个火字旁的字、又不是谁的名字，就是烬。"""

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
        if len(wanted) == 1 and FIRE_FIRST <= wanted <= FIRE_LAST and wanted not in self._names:
            ember = [i for i in self._names.get(EMBER, ()) if allow is None or i in allow]
            if ember:
                return NameMatch(ember[0], 0.9, text)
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
