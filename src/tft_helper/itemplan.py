"""按手里的散件和已经合好的装备推荐阵容，并说清楚散件怎么分（不联网、不碰界面；小窗的“装备”页和
tools/mtft.py craft 共用）。

新手最常见的问题是散件随手合，到后面主 C、主坦的核心装备反而凑不出来。所以这里这样推荐：

1. 每个阵容想要的装备（Need）：MetaTFT 给 **主 C、主坦** 推荐的三件是 **核心**；其他带装备的英雄的推荐出装、
   阵容里常出的装备是 **常出**。权重 = 这件装备在这个阵容里的出场率（平均每局几件，阵容详情“装备优先级”里的百分比），
   越高越该先做。主坦 = 推荐出装一半以上是肉装的英雄里盘数最多的，主 C = 其余英雄里盘数最多的
   （不看英雄定位：有的“坦克”英雄在阵容里其实是带输出装的主 C）。
2. 已经合好的装备先对上阵容想要的；手里的散件在剩下想要的装备（核心的，或出场率 30% 以上的）里挑一个组合，
   让合得出的装备权重加起来最大（散件一般不到十个，直接搜）。
3. 合得出（或已经有）一件 **关键装备** 才推荐这个阵容：不是通用装备，而且是主 C / 主坦的核心装备，
   或者出场率很高（装备优先级前几）。只合得出通用装备（几乎每个阵容都要的肉装、重伤）看不出该玩什么，不推荐，
   改为提示先合过渡装。合得多、权重大的排前面，差不多时平均名次好的阵容在前。
4. 主 C / 主坦的核心装备（和出场率特别高的装备）还差一个散件的：手里那个散件 **留着**；剩下用不上的散件
   能合 **过渡装** 就先合（通用装备：重伤、通用肉装，大部分阵容都会合，先给前排带着不浪费）。
5. 已经合好、这个阵容用不上的装备：通用装备算过渡装，先给前排带着；其他的写“这个阵容用不上”。
"""

from __future__ import annotations

from collections import Counter
from dataclasses import dataclass
from typing import Callable, Iterable, Mapping, Sequence

from tft_helper.data.models import Comp
from tft_helper.data.snapshot import Snapshot

# 推荐出装里有、但阵容常出装备里没有的（纹章、出得少的）：给个小权重
CORE_DEFAULT_WEIGHT = 0.25
OTHER_DEFAULT_WEIGHT = 0.15
# 同一件装备想要第二件时，权重 = 出场率 − 1（常做两件的出场率会超过 100%），至少这么多
EXTRA_COPY_WEIGHT = 0.15
# 阵容常出、但推荐出装里没写的装备，出场率到这么多才算想要
COMMON_MIN_RATE = 0.3
# 通用装备排推荐时只算一半（几乎每个阵容都要，看不出方向）
GENERIC_FACTOR = 0.5
# 差一个散件的核心装备，排推荐时算这么多
KEEP_FACTOR = 0.3
# 关键装备：出场率这么高的非通用核心装备，或者出场率更高的非通用常出装备
KEY_MIN_WEIGHT = 0.3
KEY_OTHER_WEIGHT = 0.6
# 排推荐时阵容强弱的加分：(4.5 − 平均名次) × 这个数，最多 ±STRENGTH_CAP
STRENGTH_FACTOR = 0.5
STRENGTH_CAP = 0.5
# 现在就合：核心装备，或者出场率这么高的常出装备（出得少的不急着合，散件留给过渡装）
CRAFT_MIN_WEIGHT = 0.3
# 留散件：核心装备，或者出场率这么高的常出装备（比如副 C 的头一件）
KEEP_MIN_WEIGHT = 0.9
# 肉装：推荐出装里带这件装备的，有这么多（按盘数）是坦克
TANK_SHARE = 0.7

ANTI_HEAL = "重伤"
TANK = "肉装"


@dataclass(frozen=True)
class Need:
    """阵容想要的一件成装。"""

    item: str
    unit: str = ""          # 推荐给谁带；阵容常出、但没写谁带时是空
    weight: float = 0.0     # 出场率：平均每局几件
    core: bool = False      # 主 C / 主坦的推荐出装
    generic: bool = False   # 通用装备（过渡装）

    @property
    def value(self) -> float:
        return self.weight * (GENERIC_FACTOR if self.generic else 1.0)

    @property
    def key(self) -> bool:
        """决定玩不玩这个阵容的装备：不是通用装备，而且是主 C / 主坦的核心装备，或者在这个阵容里出场率很高。"""
        if self.generic:
            return False
        return self.weight >= (KEY_MIN_WEIGHT if self.core else KEY_OTHER_WEIGHT)


@dataclass(frozen=True)
class Reserve:
    """留着的散件：再拿一个就能合核心装备。"""

    need: Need
    have: str        # 手里留着的散件
    missing: str     # 还差的散件


@dataclass(frozen=True)
class Slam:
    """用剩下的散件先合的过渡装。"""

    item: str
    kind: str        # 重伤 / 肉装
    unit: str = ""   # 这个阵容里谁会带它（阵容想要时），没有时空


@dataclass(frozen=True)
class CompPlan:
    """一个阵容 + 你的散件、装备怎么分。"""

    comp: Comp
    carry: str                       # 主 C
    tank: str                        # 主坦
    done: tuple[Need, ...] = ()      # 已经合好、阵容要的
    craft: tuple[Need, ...] = ()     # 现在就能合的
    keep: tuple[Reserve, ...] = ()   # 留着等另一个散件的
    slam: tuple[Slam, ...] = ()      # 剩下的散件先合的过渡装
    spare: tuple[str, ...] = ()      # 剩下没用上的散件
    unused: tuple[str, ...] = ()     # 已经合好、这个阵容用不上的装备
    score: float = 0.0

    @property
    def got(self) -> tuple[Need, ...]:
        """已经有的 + 现在能合的。"""
        return self.done + self.craft

    @property
    def recommended(self) -> bool:
        return any(n.key for n in self.got)

    @property
    def close(self) -> bool:
        """还没合得出关键装备，但手里有它的一个散件。"""
        return not self.recommended and any(r.need.key for r in self.keep)

    @property
    def rank(self) -> float:
        """排推荐用：合得出的装备分数 + 阵容强弱（平均名次）的一点加分。"""
        bonus = max(-STRENGTH_CAP, min(STRENGTH_CAP, (4.5 - self.comp.avg) * STRENGTH_FACTOR))
        return self.score + bonus

    def role(self, unit: str) -> str:
        return "主 C" if unit and unit == self.carry else "主坦" if unit and unit == self.tank else ""


@dataclass(frozen=True)
class Advice:
    good: tuple[CompPlan, ...]      # 推荐：合得出关键装备
    close: tuple[CompPlan, ...]     # 差一个散件
    generic: dict[str, str]         # 通用装备 → 重伤 / 肉装
    slams: tuple[Slam, ...] = ()    # 不看阵容时，手里的散件能先合的过渡装（还看不出玩什么时提示）


# ---------------------------------------------------------------------------
# 通用装备、主 C / 主坦、阵容想要的装备
# ---------------------------------------------------------------------------

def _recipe(snap: Snapshot, item_id: str) -> tuple[str, str] | None:
    item = snap.items.get(item_id)
    if item is None or item.kind not in ("craftable", "emblem") or len(item.composition) != 2:
        return None
    return item.composition[0], item.composition[1]


def generic_items(snap: Snapshot) -> dict[str, str]:
    """通用装备（过渡装）→ 类别：说明里有重伤的是“重伤”；推荐出装里主要给坦克带的是“肉装”。"""
    tank_games: Counter[str] = Counter()
    all_games: Counter[str] = Counter()
    for comp in snap.visible_comps():
        for build in comp.builds:
            unit = snap.units.get(build.unit)
            for item in set(build.items):
                all_games[item] += build.count
                if unit is not None and unit.tank:
                    tank_games[item] += build.count
    special = {"DA_Component_Spatula", "DA_Component_FryingPan"}
    out: dict[str, str] = {}
    for item in snap.items.values():
        if item.kind != "craftable" or len(item.composition) != 2 or special & set(item.composition):
            continue
        desc = item.desc.lower()
        if "重伤" in desc or "wound" in desc:
            out[item.id] = ANTI_HEAL
        elif all_games[item.id] and tank_games[item.id] / all_games[item.id] >= TANK_SHARE:
            out[item.id] = TANK
    return out


def main_units(snap: Snapshot, comp: Comp, generic: Mapping[str, str] | None = None) -> tuple[str, str]:
    """(主 C, 主坦)：推荐出装一半以上是肉装的英雄里盘数最多的是主坦，其余英雄里盘数最多的是主 C；没有时是空。"""
    generic = generic_items(snap) if generic is None else generic
    carry = tank = ""
    best = {True: -1, False: -1}
    for build in comp.builds:
        tanky = sum(1 for i in build.items if generic.get(i) == TANK)
        is_tank = tanky * 2 >= len(build.items) > 0
        if build.count > best[is_tank]:
            best[is_tank] = build.count
            if is_tank:
                tank = build.unit
            else:
                carry = build.unit
    return carry, tank


def comp_needs(snap: Snapshot, comp: Comp, generic: Mapping[str, str] | None = None) -> list[Need]:
    """这个阵容想要的成装：主 C、主坦的推荐出装在前，然后是其他人的推荐出装和阵容常出的。同一件想要两件就列两次。"""
    generic = generic_items(snap) if generic is None else generic
    rates: dict[str, float] = {}
    for top in comp.top_items:
        rates.setdefault(top.item, top.rate)
    carry, tank = main_units(snap, comp, generic)
    builds = sorted(comp.builds, key=lambda b: (b.unit != carry, b.unit != tank))   # 稳定排序：其余保持 MetaTFT 的顺序
    seen: Counter[str] = Counter()
    out: list[Need] = []

    def add(item: str, unit: str, core: bool) -> None:
        if _recipe(snap, item) is None:
            return
        copy = seen[item]
        seen[item] += 1
        rate = rates.get(item)
        if rate is None:
            weight = CORE_DEFAULT_WEIGHT if core else OTHER_DEFAULT_WEIGHT
            weight = weight if copy == 0 else min(weight, EXTRA_COPY_WEIGHT)
        else:
            weight = max(rate - copy, EXTRA_COPY_WEIGHT)
        out.append(Need(item, unit, round(weight, 3), core, item in generic))

    for build in builds:
        for item in build.items:
            add(item, build.unit, build.unit in (carry, tank))
    for top in comp.top_items:
        if not seen[top.item] and top.rate >= COMMON_MIN_RATE:
            add(top.item, "", False)
    return out


# ---------------------------------------------------------------------------
# 一个阵容：散件怎么分
# ---------------------------------------------------------------------------

def _best_crafts(snap: Snapshot, needs: Sequence[Need], have: Counter[str], allowed: Callable[[Need], bool]) -> list[int]:
    """散件合哪几件（返回 needs 里的下标），让合得出的装备 value 加起来最大；同样大时重要的先到先得。"""
    order = sorted((i for i, n in enumerate(needs) if allowed(n) and _recipe(snap, n.item)), key=lambda i: -needs[i].value)
    rest = [0.0] * (len(order) + 1)
    for k in range(len(order) - 1, -1, -1):
        rest[k] = rest[k + 1] + needs[order[k]].value
    best: list[int] = []
    best_value = 0.0
    chosen: list[int] = []

    def dfs(k: int, value: float) -> None:
        nonlocal best, best_value
        if value > best_value + 1e-9:
            best, best_value = list(chosen), value
        if k == len(order) or value + rest[k] <= best_value + 1e-9:
            return
        i = order[k]
        a, b = _recipe(snap, needs[i].item) or ("", "")
        have[a] -= 1
        have[b] -= 1
        if have[a] >= 0 and have[b] >= 0:
            chosen.append(i)
            dfs(k + 1, value + needs[i].value)
            chosen.pop()
        have[a] += 1
        have[b] += 1
        dfs(k + 1, value)

    dfs(0, 0.0)
    return best


def plan_comp(
    snap: Snapshot,
    comp: Comp,
    components: Mapping[str, int],
    built: Mapping[str, int] | None = None,
    generic: Mapping[str, str] | None = None,
) -> CompPlan:
    """components：手里的散件（id → 个数）；built：已经合好的装备（id → 个数）。"""
    generic = generic_items(snap) if generic is None else generic
    needs = comp_needs(snap, comp, generic)
    carry, tank = main_units(snap, comp, generic)

    # 1. 已经合好的装备先对上（同一件想要几件就能对上几件，重要的先对）
    built_left = Counter({k: v for k, v in (built or {}).items() if v > 0})
    done: list[Need] = []
    open_needs: list[Need] = []
    for need in sorted(needs, key=lambda n: -n.value):
        if built_left[need.item] > 0:
            built_left[need.item] -= 1
            done.append(need)
        else:
            open_needs.append(need)

    # 2. 散件合哪几件
    have = Counter({k: v for k, v in components.items() if v > 0})
    picked = set(_best_crafts(snap, open_needs, have, lambda n: n.core or n.weight >= CRAFT_MIN_WEIGHT))
    craft = [n for i, n in enumerate(open_needs) if i in picked]
    for need in craft:
        a, b = _recipe(snap, need.item) or ("", "")
        have[a] -= 1
        have[b] -= 1
    open_needs = [n for i, n in enumerate(open_needs) if i not in picked]

    # 3. 核心装备差一个散件的：留着那个散件
    keep: list[Reserve] = []
    for need in sorted(open_needs, key=lambda n: -n.value):
        if not (need.core or need.weight >= KEEP_MIN_WEIGHT):
            continue
        a, b = _recipe(snap, need.item) or ("", "")
        for part, other in ((a, b), (b, a)):
            if have[part] > 0:
                have[part] -= 1
                keep.append(Reserve(need, part, other))
                break

    # 4. 剩下的散件能合过渡装就先合（这个阵容也想要的在前，然后按全局出场多少）
    slam = _slams(snap, have, generic, {n.item: n.unit for n in reversed(needs) if n.unit})

    spare = tuple(sorted(have.elements(), key=_component_order(snap)))
    unused = tuple(built_left.elements())
    score = sum(n.value for n in done) + sum(n.value for n in craft) + KEEP_FACTOR * sum(r.need.value for r in keep)
    return CompPlan(
        comp, carry, tank,
        done=tuple(_display_order(done)), craft=tuple(_display_order(craft)), keep=tuple(keep),
        slam=tuple(slam), spare=spare, unused=unused, score=round(score, 4),
    )


def _slams(snap: Snapshot, have: Counter[str], generic: Mapping[str, str], wanted: Mapping[str, str]) -> list[Slam]:
    """用 have 里的散件合过渡装（会从 have 里扣掉）：wanted（装备 → 谁带）里有的在前，然后按全局出场多少。"""
    candidates = sorted(
        generic,
        key=lambda i: (i not in wanted, -(snap.item_stats[i].pick if i in snap.item_stats else 0.0), i),
    )
    out: list[Slam] = []
    progress = True
    while progress:
        progress = False
        for item in candidates:
            a, b = _recipe(snap, item) or ("", "")
            if not a:
                continue
            have[a] -= 1
            have[b] -= 1
            if have[a] >= 0 and have[b] >= 0:
                out.append(Slam(item, generic[item], wanted.get(item, "")))
                progress = True
                break
            have[a] += 1
            have[b] += 1
    return out


def _display_order(needs: Iterable[Need]) -> list[Need]:
    """核心在前，重要的在前。"""
    return sorted(needs, key=lambda n: (not n.core, -n.weight))


def _component_order(snap: Snapshot):
    order = {c.id: i for i, c in enumerate(snap.components())}
    return lambda c: (order.get(c, 99), c)


# ---------------------------------------------------------------------------
# 推荐哪些阵容
# ---------------------------------------------------------------------------

def recommend(
    snap: Snapshot,
    components: Mapping[str, int],
    built: Mapping[str, int] | None = None,
    *,
    comps: Sequence[Comp] | None = None,
    top: int = 5,
    close: int = 3,
) -> Advice:
    """推荐的阵容（合得出主 C / 主坦的核心装备，合得多、权重大的在前，一样时平均名次好的在前），
    不够 close 个时再列几个只差一个散件的。"""
    generic = generic_items(snap)
    plans = [plan_comp(snap, c, components, built, generic) for c in (comps if comps is not None else snap.visible_comps())]
    good = sorted((p for p in plans if p.recommended), key=lambda p: (-p.rank, p.comp.avg))[:top]
    near = sorted((p for p in plans if p.close), key=lambda p: (-p.rank, p.comp.avg))
    slams = _slams(snap, Counter({k: v for k, v in components.items() if v > 0}), generic, {})
    return Advice(tuple(good), tuple(near[: max(0, close - len(good))]), generic, tuple(slams))
