"""散件怎么用（开发者功能）：合哪件、还缺什么效果、选秀和锻造器里拿哪种散件。

不只看首选：首选只是现在最合的一条，后面牌和装备来了还会变，所以照每条路走成的机会（follow.py 的 chances）一起算：

- 一件成装值多少（worth）：最后用得上的机会占大头，走那些路的人出得多不多、是不是主 C 推荐出装里还缺的，再各加一点。
  哪条路都出的（肉装、回蓝的）自然排在专用的输出装前面；路快定下来了，主 C 要的那几件又会排回前面；
- 破甲、破魔抗、重伤不叠加（itemplan.EFFECTS）。走这些路的人大多带一件、你还没有的，先补上；已经有了，再合一件就算 0；
- 纹章看走那些路的人带着它好不好；冠冕走哪条路都要：场上多一个位置；
- 几件抢同样的散件，挑加起来最值的一组（best）；
- 一个散件值不值得拿：先看消化不消化得了（digest）。后面还会随机掉几个同样的，走这些路最后一共用得上几个，多拿的这一个轮得到用的机会有多大。
  有的物理阵容用不上几个大棒，为了一件鬼索先拿一个，后面再掉两个就全剩在手里了。消化得了，再看现在能不能马上合出值钱的。

不联网、不碰界面。
"""

from __future__ import annotations

import math
from collections import Counter
from dataclasses import dataclass
from functools import cached_property
from typing import Iterable, Mapping, Sequence

from tft_helper import itemplan
from tft_helper.data.models import Comp
from tft_helper.dev.follow import SPREAD, lifting, weights_at
from tft_helper.dev.routes import MOST_PARTS, Planner, Round

RELY, RATE, MAIN = 0.6, 0.4, 0.3      # 一件成装值多少分：最后用得上的机会，平均每局出几件，主 C 推荐出装里还缺它的机会
LACKING = {2: 0.15, 3: 0.3}           # 补上少不了的效果，多算这么多：越往后越急，没写的阶段算 LATE
LATE = 0.5
NEEDED = 0.5                          # 走这些路的人有这么多带着这种效果，才算少不了
EMBLEM, CROWN = 0.7, 2.0              # 不好不坏的纹章；冠冕
SPARE = 0.5                           # 铲子和锅当有这么多机会用得上：合什么要看另一个散件
PAIRED = 9                            # 一次最多拿这么多个散件来配
TOTAL, DROPPED = 21.5, 17.0           # 一局平均一共几个散件，其中几个是随机掉的，别的是自己挑的
SO_FAR = {1: 0.0, 2: 3.0, 3: 7.0, 4: 11.0, 5: 15.5, 6: 19.5, 7: 21.5}         # 每个阶段开始时，平均已经拿到几个
ROUNDS = 7                            # 一个阶段几回合
POOR, FEW = 0.45, 0.3                 # 消化得了的机会不到最好的那种的几成、又不到这么多，就叫人别拿


@dataclass(frozen=True)
class Worth:
    """一件成装现在合出来值多少。"""

    item: str
    value: float
    fits: float                       # 最后用得上的机会
    lacks: str = ""                   # 补上哪种少不了的效果
    spare: str = ""                   # 哪种效果已经有了，再合一件白费


@dataclass(frozen=True)
class Want:
    """一种散件，再拿一个好不好。"""

    part: str
    item: str                         # 拿它合哪件：现在就合得出的，合不出是最值的那件
    score: float
    digest: float                     # 消化得了的机会


class Forge:
    """照现在的局面算。chances：最后走成每条路的机会；parts：手里所有的散件；loose：其中还在装备栏里、能拿来合的。"""

    def __init__(self, planner: Planner, chances: Sequence[tuple[Comp, float]], built: Mapping[str, int], parts: Mapping[str, int], loose: Mapping[str, int], at: Round) -> None:
        self.planner, self.chances, self.loose, self.at = planner, tuple(chances), Counter(loose), at
        self.built = Counter(itemplan.ordinary(i) for i, n in built.items() for _ in range(n))
        self.had = itemplan.had(planner.effects, built)
        self.got = Counter(parts)                                   # 每种散件一共拿到过几个，合掉的也算
        for item, n in self.built.items():
            if item in planner.snap.items:
                self.got.update({part: n * k for part, k in Counter(planner.snap.items[item].composition).items()})
        plain = Counter(part for pair, item in planner.recipes.items() if planner.snap.items[item].kind == "craftable" for part in set(pair))
        self.parts = sorted(plain)
        self.basic = [part for part, n in sorted(plain.items()) if n > len(plain) / 2]           # 铲子和锅不算：它们合出来的多半是纹章
        self._worth: dict[tuple[str, int], Worth] = {}

    # ---- 一件成装 ----

    def needs(self, effect: str) -> float:
        """走这些路的人有几成带着这种效果。"""
        return sum(p * self.planner.having(comp, effect) for comp, p in self.chances)

    @cached_property
    def missing(self) -> tuple[str, ...]:
        """少不了、可是还没有的效果。"""
        return tuple(e for e in itemplan.EFFECTS if e not in self.had and self.needs(e) >= NEEDED)

    def use(self, comp: Comp, item: str) -> float:
        """手里已经有的除外，再来一件，这个阵容用不用得上，0 到 1。"""
        return self.planner.use(comp, item, self.built[itemplan.ordinary(item)])

    def worth(self, item: str, made: Sequence[str] = ()) -> Worth:
        """made：正要一起合的另外几件。"""
        planner, effect = self.planner, self.planner.effects.get(item, "")
        if effect and (effect in self.had or any(planner.effects.get(i) == effect for i in made)):
            return Worth(item, 0.0, 0.0, spare=effect)
        key = item, self.built[item] + list(made).count(item)
        if key not in self._worth:
            self._worth[key] = self._emblem(item) if planner.snap.items[item].kind == "emblem" else Worth(item, CROWN, 1.0) if crown(item) else self._item(*key, effect)
        return self._worth[key]

    def _item(self, item: str, copy: int, effect: str) -> Worth:
        planner, fits, value = self.planner, 0.0, 0.0
        for comp, p in self.chances:
            use, main = planner.use(comp, item, copy), sum(n.item == item and n.core and not n.generic for n in planner.needs(comp)) > copy
            fits += p * use
            value += p * (RELY * use + RATE * min(1.0, max(0.0, planner.stats[comp.id].made[item] - copy)) + MAIN * main)
        lacks = effect if effect in self.missing else ""
        return Worth(item, value + (LACKING.get(self.at[0], LATE) if lacks else 0.0), fits, lacks)

    def _emblem(self, item: str) -> Worth:
        """纹章：照走这些路的人带着它比带别的纹章好多少。没什么人带的不值得合。"""
        each = [(p, max(0.0, EMBLEM + self.planner.suits(comp, item)) if self.planner.holder(comp, item) else 0.0) for comp, p in self.chances]
        return Worth(item, sum(p * x for p, x in each), sum(p for p, x in each if x >= EMBLEM / 2))

    def best(self, parts: Mapping[str, int]) -> list[Worth]:
        """这些散件一起合，加起来最值的一组，最值的在前。"""
        pool = tuple(sorted(p for p in Counter(parts).elements() if p in self.parts))[:PAIRED]
        made = self._pair(pool, (), len(pool) % 2 == 1)[1]
        return sorted((self.worth(item, made[:k]) for k, item in enumerate(made)), key=lambda w: (-w.value, w.item))

    def _pair(self, pool: tuple[str, ...], made: tuple[str, ...], odd: bool) -> tuple[float, tuple[str, ...]]:
        """两两配起来，加起来最值多少、合的是哪几件。odd：单数个，有一个配不上。"""
        if len(pool) < 2:
            return 0.0, made
        first, rest = pool[0], pool[1:]
        ways = [self._pair(rest, made, False)] if odd else []
        for k, other in enumerate(rest):
            item = self.planner.recipes.get((first, other))
            if item and (k == 0 or other != rest[k - 1]):
                value, items = self._pair(rest[:k] + rest[k + 1:], (*made, item), odd)
                ways.append((value + self.worth(item, made).value, items))
        return max(ways, key=lambda way: way[0], default=(0.0, made))

    def short(self, effect: str) -> tuple[str, tuple[str, ...]]:
        """补上这种效果，合哪件最近：(哪件, 装备栏里还差哪几个散件)。"""
        def lack(item: str) -> tuple[str, ...]:
            return tuple((Counter(self.planner.snap.items[item].composition) - self.loose).elements())

        items = [i for i in self.planner.recipes.values() if self.planner.effects.get(i) == effect]
        item = min(items, key=lambda i: (len(lack(i)), -self.worth(i).value, i))
        return item, lack(item)

    # ---- 神器、光明装备 ----

    def boost(self, item: str) -> float:
        """拿了这件神器（光明装备、纹章），大约好几名。能改走的路也算：现在不太像、可是就靠这件吃分的，拿了就值得改走。"""
        weight = weights_at(self.at)["神器"] / SPREAD
        return math.log(sum(p * math.exp(weight * lifting(self.planner, comp, item)) for comp, p in self.chances)) / weight if self.chances else 0.0

    def turn(self, item: str) -> Comp | None:
        """拿了这件神器，最值得走的是哪条路。"""
        weight = weights_at(self.at)["神器"] / SPREAD
        return max(self.chances, key=lambda x: x[1] * math.exp(weight * lifting(self.planner, x[0], item)), default=(None, 0.0))[0]

    # ---- 一个散件 ----

    def digest(self, part: str) -> float:
        """再拿一个这种散件，最后轮得到用的机会：后面随机再掉几个同样的都算过。"""
        if part not in self.basic:
            return SPARE
        got, more = self.got[part], self._coming / len(self.basic)
        chance = [math.exp(-more) * more ** k / math.factorial(k) for k in range(MOST_PARTS)]           # 后面再掉 k 个的机会
        return sum(p * sum(x * takes[got + k] for k, x in enumerate(chance) if got + k < MOST_PARTS) for comp, p in self.chances if (takes := self.planner.takes(comp, part)))

    @property
    def _coming(self) -> float:
        """从现在起，平均还会随机掉几个散件。"""
        stage, number = self.at
        start, end = (SO_FAR.get(s, TOTAL) for s in (stage, stage + 1))
        return DROPPED * (1 - (start + (end - start) * min(1.0, (number - 1) / ROUNDS)) / TOTAL)

    @cached_property
    def wants(self) -> tuple[Want, ...]:
        """每种散件再拿一个好不好，最好的在前。"""
        before = self.best(self.loose)
        now, out = sum(w.value for w in before), []
        for part in self.parts:
            after = self.best(self.loose + Counter([part]))
            gain = max(0.0, sum(w.value for w in after) - now)
            fresh = Counter(w.item for w in after) - Counter(w.item for w in before)
            item = self._first(fresh, part) or self._first((i for i in self.planner.recipes.values() if self.planner.snap.items[i].kind == "craftable"), part)
            digest = self.digest(part)
            out.append(Want(part, item, digest ** 2 * (1 + gain), digest))
        return tuple(sorted(out, key=lambda w: (-w.score, w.part)))

    def _first(self, items: Iterable[str], part: str) -> str:
        """要用这种散件的里面最值的一件。"""
        return max((i for i in items if part in self.planner.snap.items[i].composition), key=lambda i: (self.worth(i).value, i), default="")

    @cached_property
    def poor(self) -> tuple[str, ...]:
        """消化不了、别去拿的散件，最差的在前。"""
        top = max((w.digest for w in self.wants), default=0.0)
        return tuple(w.part for w in sorted(self.wants, key=lambda w: (w.digest, w.part)) if w.digest < min(FEW, POOR * top))


def crown(item: str) -> bool:
    """金铲铲冠冕这几件：推荐出装里没有，可是走哪条路都要，场上能多上一个人。"""
    return "Tacticians" in item
