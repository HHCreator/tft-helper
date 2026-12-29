"""对局里什么时候提醒什么（开发者功能）：看现在的局面和选路列的几条路，每条规矩出一两句话。

只管“现在该说什么”，上一次说过什么、换没换首选是 coach.py 的事。不联网、不碰界面。规矩和为什么这样定，写在模型计划书里（只有自己看得到）；
这里只有规矩本身：

- 商店里来了前三条用得上的四费五费、首选的关键牌，马上说；四阶段起多半定下来了，只说首选用得上的；
- 选秀前一回合（几-3）和选秀时，列最想要的散件和英雄，各给哪条路；
- 首选的主要英雄还没解锁的，写条件、凑到多少、谁凑得上，赶在打野怪的几-7；别的路要的，手里的人已经够凑齐条件时才说。
  解锁了，只为凑条件上的可以换下来；
- 装备栏里合得出、列出来的路要的装备才说，有几件就列几件，挑哪件自己定；二阶段连着输的时候不说，连赢三回合以上时说能多拿几块；
- 到了 4-2，血多就攒钱升 9，血少就说现在搜有几成；
- 掉了散件、选完海克斯，只说合什么，不催换路。
"""

from __future__ import annotations

import re
from collections import Counter
from dataclasses import dataclass, replace
from functools import cached_property
from typing import Iterable, Iterator, Sequence

from tft_helper import itemplan
from tft_helper.advisor import unlock_text
from tft_helper.dev.follow import OPEN, fillers, held
from tft_helper.dev.routes import ODDS, Hand, Planner, Round, Route, hit_chance, round_text
from tft_helper.vod.game import star_guess
from tft_helper.vod.now import Now
from tft_helper.vod.unlock import wanted

DEAR = 4                      # 四费五费：不多见，来了就说
PAIR = 3                      # 四费五费凑到两星就够了
SETTLED = (4, 1)              # 从这回合起，只有别的路用得上的牌不喊买了
CRAFTS = 3                    # 能合的装备最多列几件
CAROUSEL, CREEPS = 4, 7       # 每阶段第几回合选秀、打野怪
WISHES, HEROES = 3, 3         # 选秀的愿望单列几件散件、几个英雄
STREAK = ((6, 3), (5, 2), (3, 1))        # 连着赢（输）这么多回合以上，每回合多给几块。S19 和以前一样
HOT = 3                       # 连赢这么多回合以上，值得为它早点合装备
STEADY = 55                   # 到了 4-2，血比这多就攒钱升 9
DECIDE = ((4, 1), (4, 3))     # 从哪回合到哪回合说攒钱还是搜牌
ROLL, XP = 2, 4               # 刷新一次几块；一次买几点经验（也是几块）
LOCKED = 2                    # 没解锁的最多说几个
LEVEL_SOON = 1                # 解锁条件要几级起才算的，差这么多级以内才说
BEFORE_CAROUSEL = re.compile(r"第\s*(\d)\s*阶段选秀前")       # 过了就再也解锁不了
COUNTED = re.compile(r"(\d+)(个不同的|独特星级总数的)((?:【.+?】或?)+)")      # 要几个不同的人、几颗星加起来
MOST = 5                      # 一次最多说几句


@dataclass(frozen=True)
class Tip:
    """一句提醒。"""

    kind: str                            # 买 / 换下 / 解锁 / 选秀 / 合装备 / 攒钱 / 搜牌 / 先拿着
    text: str
    units: tuple[str, ...] = ()          # 说的是哪几个英雄、装备：画图标用，也看得出是不是同一件事
    items: tuple[str, ...] = ()

    @property
    def about(self) -> tuple[str, ...]:
        return (self.kind, *self.units, *self.items)


@dataclass(frozen=True)
class Scene:
    """现在的局面和列出来的几条路，首选在最前。"""

    planner: Planner
    now: Now
    routes: tuple[Route, ...]

    @property
    def hand(self) -> Hand:
        return self.now.hand

    @property
    def at(self) -> Round:
        return self.hand.now

    def have(self, unit: str) -> int:
        """手里几张。"""
        return (self.hand.copies or {}).get(unit, 0)

    def name(self, ident: str) -> str:
        return self.planner.snap.short_name(ident) if ident in self.planner.snap.units else self.planner.snap.name(ident)

    def names(self, idents: Iterable[str]) -> str:
        return "、".join(self.name(i) for i in idents)

    def using(self, unit: str) -> tuple[Route, ...]:
        """哪几条路最后用得上他。"""
        return tuple(r for r in self.routes if unit in r.comp.units)

    def called(self, routes: Sequence[Route]) -> str:
        """这几条路怎么叫：首选就叫首选，别的叫主要英雄那条，列出来的都是就说“几条路都”。"""
        if len(routes) == len(self.routes) > 1:
            return "几条路都"
        return "、".join("首选" if r is self.routes[0] else f"{self.titles[r.comp.id]}那条" for r in routes)

    @cached_property
    def titles(self) -> dict[str, str]:
        """每条路的短名字：只写主要英雄，两条重了就写全名。"""
        short = {r.comp.id: r.comp.name.split()[-1] for r in self.routes}
        return {r.comp.id: short[r.comp.id] if Counter(short.values())[short[r.comp.id]] == 1 else r.comp.name for r in self.routes}

    @cached_property
    def plans(self) -> tuple[itemplan.CompPlan, ...]:
        """每条路里散件怎么分，带在英雄身上的也算。"""
        return tuple(self.plan(r, self.hand.parts) for r in self.routes)

    @cached_property
    def loose(self) -> Counter[str]:
        """装备栏里的散件。叫人合什么只看这些：带到英雄身上的多半已经和别的合成了，画面上看不到。"""
        items = self.planner.snap.items
        return Counter(i for i in self.now.bench if i in items and items[i].kind == "component")

    @cached_property
    def ready(self) -> tuple[itemplan.CompPlan, ...]:
        """只拿装备栏里的散件，每条路里怎么分。"""
        return tuple(self.plan(r, self.loose) for r in self.routes)

    def plan(self, route: Route, parts) -> itemplan.CompPlan:
        return itemplan.plan_comp(self.planner.snap, route.comp, parts, self.hand.built, self.planner.generic)


def streak_gold(streak: int) -> int:
    """连着赢（输）了这么多回合，每回合多给几块。"""
    return next((gold for least, gold in STREAK if abs(streak) >= least), 0)


def closed(planner: Planner, unit: str, now: Round) -> bool:
    """解锁的时机已经过了：再也不会出现在商店里。"""
    found = BEFORE_CAROUSEL.search(planner.snap.units[unit].unlock)
    return bool(found) and now >= (int(found[1]), CAROUSEL)


# ---- 规矩 ----------------------------------------------------------------------


def buying(s: Scene) -> Iterator[Tip]:
    """商店里来了用得上的四费五费，或者首选的关键牌。"""
    keys = {k.key.unit: k.key for r in s.routes[:1] for k in r.keys}
    for unit in sorted(dict.fromkeys(u for u in s.now.shop if u), key=lambda u: s.routes[0] not in s.using(u)):
        routes, have, key = s.using(unit), s.have(unit), keys.get(unit)
        cost = s.planner.snap.unit_cost(unit)
        if not routes or have >= max(PAIR if cost >= DEAR else 0, key.need if key else 0) or (s.at >= SETTLED and s.routes[0] not in routes):
            continue
        short = "" if s.now.gold is None or s.now.gold >= cost else f"，还差 {cost - s.now.gold} 块"
        yield Tip("买", f"{s.name(unit)}（{cost} 费）：{s.called(routes)}用得上" + (f"，手里 {have} 张" if have else "") + short, units=(unit,))


def wishes(s: Scene) -> Iterator[Tip]:
    """选秀想要什么：再拿到哪种散件，能合的装备最值钱；哪几个英雄最缺。"""
    choosing = s.at[1] == CAROUSEL and not s.now.last.get("bar")          # 正在选：自己的购买框看不见。选完回来就不说了
    if s.at[0] < 2 or not (s.at[1] == CAROUSEL - 1 or choosing):
        return
    parts, heroes = wanted_parts(s), wanted_heroes(s)
    if parts:
        yield Tip("选秀", "散件想要 " + "、".join(f"{s.name(part)}（合 {s.name(item)}{_whose(s, routes)}）" for part, item, routes in parts[:WISHES]),
                  items=tuple(p for p, _, _ in parts[:WISHES]))
    if heroes:
        yield Tip("选秀", "英雄想要 " + "、".join(s.name(u) + (f"（有 {s.have(u)} 张）" if s.have(u) else "") for u in heroes[:HEROES]), units=tuple(heroes[:HEROES]))


def _whose(s: Scene, routes: Sequence[Route]) -> str:
    """首选要的不用说；几条路都要的、首选不要的才写。"""
    return "" if s.routes[0] in routes and len(routes) < max(2, len(s.routes)) else f"，{s.called(routes)}要"


def wanted_parts(s: Scene) -> list[tuple[str, str, tuple[Route, ...]]]:
    """[(散件, 拿它合什么, 哪几条路要)]：多拿一个以后，各条路装备的分数加起来涨得最多的在前。首选的算双份。

    拿了马上合得出的涨得多；装备栏空着时，是最想要的那件要用、先留着的。"""
    out = []
    for part in (i.id for i in s.planner.snap.components()):
        gains, items = {}, Counter()
        for k, (route, before) in enumerate(zip(s.routes, s.ready)):
            after = s.plan(route, s.loose + Counter([part]))
            gain = (after.score - before.score) * (2 if k == 0 else 1)
            made = Counter(n.item for n in after.craft if not n.generic) - Counter(n.item for n in before.craft)
            saved = Counter(r.need.item for r in after.keep if r.have == part and not r.need.generic) - Counter(r.need.item for r in before.keep)
            item = next((i for new in (made, saved) for i in new.elements() if part in s.planner.snap.items[i].composition), "")
            if gain > 0 and item:
                gains[route.comp.id] = gain
                items[item] += gain
        if gains:
            best = items.most_common(1)[0][0]
            out.append((sum(gains.values()), part, best, tuple(r for r in s.routes if r.comp.id in gains)))
    return [x[1:] for x in sorted(out, key=lambda x: (-x[0], x[1]))]


def wanted_heroes(s: Scene) -> list[str]:
    """最缺的英雄：首选的主 C、主要英雄在前，然后是几条路都用得上的四费五费。凑够了的、还没解锁的不算。"""
    score: Counter[str] = Counter()
    for k, route in enumerate(s.routes):
        needs = {key.key.unit: (key.key.need, key.key.weight) for key in route.keys}
        for unit in route.comp.units:
            need, weight = needs.get(unit, (PAIR if s.planner.snap.unit_cost(unit) >= DEAR else 0, 0.5))
            if s.have(unit) < need and unit in s.planner.snap.units and unit not in s.hand.sealed:
                score[unit] += (weight + (unit in s.planner.main(route.comp))) * (2 if k == 0 else 1)
    return [u for u, _ in sorted(score.items(), key=lambda x: (-x[1], x[0]))]


def unlocking(s: Scene) -> Iterator[Tip]:
    """主要英雄还没解锁：条件、现在凑到多少，备战席上和商店里谁凑得上。首选的都说，别的路要的，手里的人够凑齐了才说。最多说 LOCKED 个。"""
    level, snap = s.now.level or 0, s.planner.snap
    locked = [u for r in s.routes for u in s.planner.locked(r.comp) if u in s.hand.sealed and u in s.planner.main(r.comp) and level >= snap.units[u].unlock_level - LEVEL_SOON]
    told = 0
    for unit in dict.fromkeys(locked):
        info, counted = snap.units[unit], progress(s, snap.units[unit].unlock)
        others = () if unit in s.planner.main(s.routes[0].comp) else tuple(r for r in s.routes if unit in s.planner.main(r.comp))
        if told == LOCKED or (others and (counted is None or counted[1] < counted[2])):
            continue
        others = () if any(s.name(unit) in s.titles[r.comp.id] for r in others) else others          # “薇恩那条”要薇恩，不用说
        mine = wanted(info, sorted(held(s.hand) - (set() if counted is None else set(s.now.board))), snap)
        shop = wanted(info, [u for u in dict.fromkeys(s.now.shop) if u and u not in held(s.hand)], snap)
        text = f"{s.name(unit)}还没解锁" + (f"（{s.called(others)}要）" if others else "") + f"：{unlock_text(snap, unit).rstrip('。')}"
        text += "" if counted is None else f"，场上现在 {counted[0]}"
        text += (f"；{'手里' if counted is None else '备战席上'}能凑的有 {s.names(mine)}" if mine else "") + (f"；商店里有 {s.names(shop)}" if shop else "")
        told += 1
        yield Tip("解锁", f"{text}。最好赶在 {round_text((s.at[0], CREEPS))}", units=(unit, *mine, *shop))


def progress(s: Scene, condition: str) -> tuple[int, int, int] | None:
    """解锁条件要的是几个不同的人、加起来几颗星时，(场上现在凑到多少, 加上备战席上的有多少, 要多少)。别的条件数不出来，是 None。"""
    found = COUNTED.match(condition)
    if not found:
        return None
    snap, named = s.planner.snap, set(re.findall("【(.+?)】", found[3]))

    def count(units: Iterable[str]) -> int:
        mine = {u for u in units if u in snap.units and named & {snap.name(t) for t in snap.units[u].traits}}
        return len(mine) if found[2].startswith("个") else sum(star_guess(max(1, s.have(u))) for u in mine)

    return count(s.now.board), count({*s.now.board, *held(s.hand)}), int(found[1])


def swapping(s: Scene) -> Iterator[Tip]:
    """刚解锁了的：场上只为凑它的条件、首选又用不上的，可以换下来了。"""
    if not s.routes:
        return
    snap, pick = s.planner.snap, s.routes[0]
    staying = {*pick.comp.units, *fillers(s.planner, s.hand, pick.comp)}
    for unit in s.now.opened:
        if unit in s.planner.main(pick.comp):
            passing = [u for u in wanted(snap.units[unit], s.now.board, snap) if u not in staying]
            if passing:
                yield Tip("换下", f"{s.name(unit)}解锁了，场上的 {s.names(passing)} 首选用不上，可以换下来", units=(unit, *passing))


def crafting(s: Scene) -> Iterator[Tip]:
    """装备栏里合得出的里面，这几条路要哪几件、先给谁带。二阶段连着输的时候不急着合。"""
    streak = s.now.streak
    if not s.routes or (s.at[0] == 2 and streak < 0):
        return
    worth: Counter[str] = Counter()
    users: dict[str, list[Route]] = {}
    for route, plan in zip(s.routes, s.ready):
        for need in {n.item: n for n in plan.craft}.values():
            worth[need.item] += need.value
            users.setdefault(need.item, []).append(route)
    if not worth:
        return
    items = sorted(worth, key=lambda i: (users[i][0] is s.routes[0], len(users[i]), worth[i], i), reverse=True)[:CRAFTS]
    who = [bearer(s, i) for i in items]
    text = "能合 " + "、".join(f"{s.name(i)}（{s.called(tuple(users[i]))}要{f'，先给 {s.name(w)} 带' if w else ''}）" for i, w in zip(items, who))
    if streak >= HOT:
        text = f"连赢 {streak} 回合，" + text
        if s.at[1] not in (CAROUSEL, CREEPS):            # 选秀不打，打野怪不算连胜
            text += f"。这回合再赢，下回合多拿 {streak_gold(streak + 1)} 块"
    yield Tip("合装备", text, items=tuple(items))


def bearer(s: Scene, item: str) -> str:
    """场上谁先带这件：平时最常带它的在前。都不常带是空。"""
    snap = s.planner.snap
    usual = snap.item_stats[item].units if item in snap.item_stats else ()
    on = [u for u in s.now.board if item in (snap.unit_stats[u].items if u in snap.unit_stats else ())]
    return next((u for u in usual if u in s.now.board), on[0] if on else "")


def saving(s: Scene) -> Iterator[Tip]:
    """到了 4-2：血多攒钱升 9，血少说现在搜有几成。只有 8 级搜的路才有得选。"""
    route, health = next(iter(s.routes), None), s.now.health
    if route is None or health is None or not DECIDE[0] <= s.at <= DECIDE[1] or route.level < 8:
        return
    if health > STEADY:
        yield Tip("攒钱", f"血量 {health}，够稳：默认攒钱升 9 级，不急着把钱搜光")
        return
    level, gold, key = s.now.level or 0, s.now.gold or 0, s.planner.carry(route.comp)
    if key is None or level not in ODDS or s.have(key.unit) >= key.need or key.unit in s.hand.sealed:
        return
    cost = to_next_level(s) if level == route.level - 1 else None          # 还差一级的，先算上升级要花的
    first = f"花 {cost} 块升 {level + 1} 级，再" if cost is not None and gold - cost >= ROLL else ""
    if first:
        level, gold = level + 1, gold - cost
    chance = hit_chance(level, key.cost, key.need, gold // ROLL + 1, s.have(key.unit), round(s.planner.usual[key.unit], 2), s.planner.others(key.unit))
    yield Tip("搜牌", f"血量 {health}，偏低：{first or f'{level} 级'}把剩下的 {gold} 块都搜掉，{s.name(key.unit)}（有 {s.have(key.unit)} 张）凑到两星大约 {chance:.0%}", units=(key.unit,))


def to_next_level(s: Scene) -> int | None:
    """升到下一级还要花几块：4 块钱 4 点经验。没看清经验时是 None。"""
    have, need = s.now.last.get("xp") or (0, 0)
    return -(-(need - have) // XP) * XP if need > have else None


def holding(s: Scene) -> Iterator[Tip]:
    """还没定下来：手里哪些牌好几条路都用得上，先别卖。"""
    if len(s.routes) < 2 or s.at >= OPEN[s.routes[0].level][0]:
        return
    many = [u for u in sorted(held(s.hand), key=lambda u: (-len(s.using(u)), -s.planner.snap.unit_cost(u), u)) if len(s.using(u)) >= 2]
    if many:
        yield Tip("先拿着", f"{s.names(many)}：两条路以上用得上，先别卖", units=tuple(many))


RULES = (buying, swapping, unlocking, wishes, crafting, saving, holding)      # 急的在前


def tips(scene: Scene) -> tuple[Tip, ...]:
    """现在该说的，急的在前。"""
    return tuple(t for rule in RULES for t in rule(scene))[:MOST]


# ---- 打完野怪：留还是换 ----------------------------------------------------------


@dataclass(frozen=True)
class Weighing:
    """留和换并排比的一条路。"""

    route: Route
    items: tuple[str, ...]        # 核心装备：合好的和现在能合的
    stay: tuple[str, ...]         # 场上留得下哪几个
    on: int                       # 场上一共几个
    carry: str = ""               # 主 C；不用追的是空
    have: int = 0
    need: int = 0
    chance: float | None = None   # 照平时搜的次数，主 C 凑得齐的机会
    latest: Round = (9, 9)        # 最晚哪回合转
    sealed: tuple[str, ...] = ()  # 主要英雄里还没解锁的


def weighing(s: Scene) -> tuple[Weighing, ...]:
    """打完野怪以后的几-1：每条路比四样，能合的核心装备、场上留得下几个、主 C 还差几张、来不来得及。别的回合是空。"""
    if s.at[1] != 1 or s.at[0] < 2:
        return ()
    out = []
    for route, plan in zip(s.routes, s.plans):
        key = s.planner.carry(route.comp)
        state = next((k for k in route.keys if key and k.key.unit == key.unit), None)
        out.append(Weighing(
            route, tuple(dict.fromkeys(n.item for n in plan.got if n.core or n.key)),
            tuple(u for u in s.now.board if u in route.comp.units), len(s.now.board),
            latest=OPEN[route.level][1], sealed=tuple(u for u in s.planner.main(route.comp) if u in s.hand.sealed),
        ))
        if key and state:
            out[-1] = replace(out[-1], carry=key.unit, have=s.have(key.unit), need=key.need, chance=state.chance)
    return tuple(out)
