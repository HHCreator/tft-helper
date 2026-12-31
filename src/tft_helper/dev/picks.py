"""几选一（开发者功能）：三选一时哪张海克斯合哪条路，锻造器里选哪件装备，和每条路平时要哪些海克斯。

海克斯和走哪条路分不开，一张一张这样比：

- 先看它本身的强度档（MetaTFT 的海克斯榜）；
- 列着的几条路里，首选算足，别的比它低多少分就少算多少，最少算 OTHERS：MetaTFT 给那个阵容推荐过的、点名了那个阵容的羁绊和英雄的，加分；
  没点名的看它偏哪种路（follow.py 的 lean）：给经验、给高费棋子、给钱的合打到后期的，给刷新、给低费棋子的合追三星的；马上给装备、
  给战力的哪种路都用得上，不加不扣：追三星的路里，排在给 D 的后面、给钱给经验的前面；
- 点名的羁绊几条路都不玩，扣分。二阶段还没定，扣得少，说清楚选了要改走哪个阵容；
- 看现在的局面：4-2 才拿、要攒好多回合的赚不到多少；血不多了，先要马上能打的；正在连赢，要输才给的用不上。

选装备不只看列着的几条路，照每条路走成的机会一起比（forge.py），再看一点装备本身的档位：神器、光明装备看有了它这条路强多少、
多半给谁带（gear.py），有的阵容就靠某一件，拿了就值得改走；成装看用不用得上、补不补得上还没有的破甲重伤；散件看消化不消化得了、
再拿一个能合出什么。

只写档位、分类和理由，不写胜率、平均名次。不联网、不碰界面。
"""

from __future__ import annotations

import re
from dataclasses import dataclass
from typing import Mapping, Sequence

from tft_helper.data.augtags import ECON, GEAR, POWER
from tft_helper.data.models import Augment, Comp
from tft_helper.dev import gear
from tft_helper.dev.economy import WEAK, lives
from tft_helper.dev.follow import LATE, lean, pointers, same_line, side
from tft_helper.dev.forge import Want, crown
from tft_helper.dev.routes import MAX_AVG, SPECIAL, Planner, Route
from tft_helper.dev.tips import Scene, too_many

TIERS = {"S": 1.2, "A": 0.8, "B": 0.4, "C": 0.0, "D": -0.4}
UNKNOWN = 0.4                 # 不在榜上的
PLAIN = 0.25                  # 装备的档位只算这么多成：带在谁身上比它本身要紧
BETTER = 2.0                  # 神器、光明装备、纹章：有了它每好一名
RESCUES = 0.4                 # 让没列出来的路好这么多名，才说可以改走
ROOM = 3.0                    # 金铲铲冠冕这几件：场上能多上一个人
OTHERS, FAR = 0.4, 1.5        # 不是首选的路：比首选低 FAR 分的话一点都不算，可是最少算这么多
LISTED, NAMED, LEANING = 1.5, 1.2, 1.0        # MetaTFT 给那个阵容推荐的，点名了那个阵容的，偏那种路的
STRANGE, TURNING = -1.5, -0.7                 # 点名的几条路都不玩；二阶段，还来得及改走别的
TOO_LATE, WASTED = -0.6, -1.0                 # 来不及攒了；条件凑不上
URGENT = 0.6                  # 血不多了：马上能打的加这么多，攒钱的扣这么多
LAST = (4, 2)                 # 最后一次选海克斯
STREAK = 2                    # 连着赢（输）这么多回合以上，算正在连赢（连输）
SLOW = {"持续经济", "延迟经济", "延迟装备", "延迟战力"}
MOST_NAMES = 4                # 每条路最多列几张推荐的
GRADE = re.compile(r"\s*(?:I{1,3}|IV|V|\++)$")           # 海克斯名字最后的“II”“+”：同一张的几种大小


@dataclass(frozen=True)
class Card:
    """几选一里的一张。"""

    id: str                              # 海克斯或者装备
    score: float
    text: str                            # 一句话：好在哪、不好在哪


@dataclass(frozen=True)
class Choice:
    """正在几选一。"""

    cards: tuple[Card, ...]              # 从左到右
    best: str
    swap: tuple[str, ...] = ()           # 海克斯里可以先换掉看看的：不打算选、又还没换过
    kind: str = "海克斯"                  # 海克斯 / 装备

    @property
    def about(self) -> tuple[str, ...]:
        return (self.kind, *(c.id for c in self.cards))


class Picks:
    """照一份数据比海克斯、比装备。"""

    def __init__(self, planner: Planner) -> None:
        self.planner, self.snap = planner, planner.snap
        self.points: Mapping[str, Sequence[str]] = pointers(planner.snap)

    def look(self, s: Scene) -> Choice | None:
        """没在选的时候是 None。"""
        choice = s.now.last.get("choice") or {}
        if choice.get("kind") == "item":
            return self._items(s, [i for i in choice.get("cards", ()) if i in self.snap.items])
        shown = [a for a in choice.get("cards", ()) if a in self.snap.augments]
        if choice.get("kind") != "augment" or not shown:
            return None
        cards = tuple(self.card(s, self.snap.augments[a]) for a in shown)
        best = max(cards, key=lambda c: c.score).id
        offered = s.now.picks[-1].offered if s.now.picks and s.now.picks[-1].kind == "augment" else ()
        fresh = {slot[-1] for slot in offered if len(slot) == 1}             # 每一格只能换一次
        return Choice(cards, best, tuple(a for a in shown if a in fresh and a != best))

    def card(self, s: Scene, a: Augment) -> Card:
        score, good, bad = TIERS.get(a.tier, UNKNOWN), [], []
        for part, liked, disliked in (self._routes(s, a), self._moment(s, a)):
            score, good, bad = score + part, good + liked, bad + disliked
        return Card(a.id, round(score, 2), "；".join("，".join(x) for x in (good, bad) if x) or "几条路都能用")

    def _routes(self, s: Scene, a: Augment) -> tuple[float, list[str], list[str]]:
        """合不合列着的几条路。"""
        score, good, target, way = 0.0, [], self.points.get(a.id, ()), lean(a)
        whose = lambda routes: s.called(routes).removesuffix("都")  # noqa: E731
        late = way.value * LATE > 0
        listed, named, leaning = [], [], []
        for share, route in shares(s.routes):
            comp = route.comp
            if a.id in {x.id for x in comp.augments}:
                listed.append(route)
                score += LISTED * share
            if set(target) & {*comp.name_ids, *comp.units, *(t.id for t in comp.traits)}:
                named.append(route)
                score += NAMED * share
            fit = way.value * side(self.planner, comp)
            score += LEANING * share * fit
            if fit > 0:
                leaning.append(route)
        if listed:
            good.append(f"MetaTFT 给{whose(listed)}推荐的")
        if named:
            good.append(f"点名 {s.names(target)}，{s.called(named)}用得上")
        if leaning and way.why:
            good.append(f"{'、'.join(way.why)}，合{'打到后期' if late else '追三星'}的{whose(leaning)}")
        elif way.why and s.routes:
            return score, good, [f"{'、'.join(way.why)}，更合{'打到后期' if late else '追三星'}的路"]
        if target and not named and s.routes:
            comp = self._turn(target) if s.at[0] == 2 else None
            return score + (TURNING if comp else STRANGE), good, [f"要玩 {s.names(target)}：{f'选了就改走 {comp.name}' if comp else '列着的几条路都不玩'}"]
        return score, good, []

    def _turn(self, target: Sequence[str]) -> Comp | None:
        """点名的这些，哪个阵容最适合：名字里有它的里面平均名次最好的。"""
        found = [c for c in self.planner.comps if set(target) & set(c.name_ids) and c.avg <= MAX_AVG]
        return min(found, key=lambda c: c.avg, default=None)

    def _moment(self, s: Scene, a: Augment) -> tuple[float, list[str], list[str]]:
        """照现在的局面，来不来得及、等不等得起。"""
        kind, details, streak, left = (a.kinds or ("",))[0], set(a.details), s.now.streak, lives(s.now.health, s.at)
        slow, weak = bool(details & SLOW), left is not None and left <= WEAK
        if "要连败" in details and "要连胜" not in details and (weak or streak >= STREAK):
            return WASTED, [], ["血不多了，输不起" if weak else "要输了才给，现在正连赢"]
        if "要连胜" in details and "要连败" not in details and streak <= -STREAK:
            return WASTED, [], ["要赢了才给，现在正连输"]
        if weak and kind in (GEAR, POWER) and not slow:
            return URGENT, ["血不多了，先要马上能打的"], []
        if weak and kind == ECON:
            return -URGENT, [], ["血不多了，等不到它赚回来"]
        if s.at >= LAST and kind == ECON and slow:
            return TOO_LATE, [], ["现在才拿，攒不了几回合"]
        return 0.0, [], []

    # ---- 选装备 ----

    def _items(self, s: Scene, shown: Sequence[str]) -> Choice | None:
        """选哪件装备。"""
        if not shown or not s.routes:
            return None
        parts = {w.part: w for w in s.forge.wants} if any(self.snap.items[i].kind == "component" for i in shown) else {}
        cards = []
        for item in shown:
            kind = self.snap.items[item].kind
            if kind == "component":
                worth, text = self._part(s, parts.get(item))
            elif crown(item):
                worth, text = ROOM, "场上多一个位置，走哪条路都要"
            else:
                worth, text = (self._special if kind in SPECIAL else self._whole)(s, item)
            cards.append(Card(item, round(worth + PLAIN * TIERS.get(self.snap.tier(item), 0.0), 2), text or "列着的几条路用不太上"))
        return Choice(tuple(cards), max(cards, key=lambda c: c.score).id, kind="装备")

    def _special(self, s: Scene, item: str) -> tuple[float, str]:
        """神器、光明装备、纹章：几条路里谁带、合不合。有的路没列出来，可是就靠这件，也说。"""
        said, turn = [], s.forge.turn(item)
        for w in gear.wearers(self.planner, s.routes, item):
            who = f"{s.called((w.route,))}的 {s.name(w.unit)}"
            said.append(f"正合{who}" if w.worth >= gear.GOOD else f"{who} 也能带" if w.worth >= gear.FINE else f"{who} 能带，不太合")
        if turn is not None and not any(same_line(turn, r.comp) for r in s.routes) and self.planner.lift(turn, item) >= RESCUES:
            said.append(f"选了可以改走 {turn.name}，它有了这件强很多")
        now = gear.opens(s, item)
        return BETTER * s.forge.boost(item), "，".join([*said, *([f"现在戴上就能开 {now}"] if now else [])])

    def _whole(self, s: Scene, item: str) -> tuple[float, str]:
        """成装：用不用得上，补不补得上还没有的破甲、重伤。已经有了的那种，再拿一件白费。"""
        worth = s.forge.worth(item)
        if worth.spare:
            return 0.0, f"已经有{worth.spare}了，再拿一件白费"
        said = [f"还没有{worth.lacks}，先补上"] if worth.lacks else []
        for route in s.wanting(item):
            unit = next((n.unit for n in self.planner.needs(route.comp) if n.item == item and n.unit), "")
            said.append(f"{s.called((route,))}{f'的 {s.name(unit)}' if unit else ''} 要")
        return worth.value, "，".join(said)

    def _part(self, s: Scene, want: Want | None) -> tuple[float, str]:
        """散件：最后用不用得上，再拿一个能合出什么。"""
        if want is None or not want.item:
            return 0.0, ""
        if want.part in s.forge.poor:
            return want.score, too_many(s, (want.part,))
        routes = s.wanting(want.item)
        return want.score, f"合 {s.name(want.item)}" + (f"，{s.called(routes)}要" if routes else "")


def shares(routes: Sequence[Route]) -> list[tuple[float, Route]]:
    """每条路算几成：首选算足，别的比它低多少分就少算多少，最少算 OTHERS。"""
    return [(1.0 if k == 0 else min(1.0, max(OTHERS, 1 - (routes[0].score - r.score) / FAR)), r) for k, r in enumerate(routes)]


def wanted(planner: Planner, route: Route) -> tuple[str, tuple[str, ...]]:
    """这条路要什么样的海克斯：(给什么的, MetaTFT 推荐的几张叫什么，强的在前)。同一张的几种大小都推荐的，只写一次。"""
    late, listed = side(planner, route.comp) == LATE, {}
    for name in (planner.snap.name(x.id) for x in route.comp.augments if x.id in planner.snap.augments):
        listed.setdefault(GRADE.sub("", name), []).append(name)
    names = tuple(same[0] if len(same) == 1 else stem for stem, same in listed.items())
    return "给经验、给高费棋子的，再是给钱的" if late else "给 D、给低费棋子的，再是给装备、给战力的", names[:MOST_NAMES]
