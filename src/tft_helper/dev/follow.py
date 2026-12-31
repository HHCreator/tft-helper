"""选路：手里的东西指着哪条路，就先照哪条走（开发者功能）。小窗的“选路”页和命令行 route 都用它。

原来的选路（routes.py 的 Planner.advise）先拿装备筛，再按预计名次排，手里的装备一时接不上的路就看不到了；
它留着对照（命令行加 --old）。这里一样都不拿来筛，每条路按这几样东西（FACTORS）打分，照 WEIGHTS 加起来，高的排前面：

1. 过渡：走这条路的人，这个等级时场上是不是也是手里这几个（场上的加上备战席上的）。四费的路前期全靠打工的人，
   光看最后用不用得上看不出来。
2. 手里的人：最后的阵容里用得上几个。
3. 装备用得上几件，关键牌凑齐几成，海克斯和纹章指着它几样，主要英雄解锁了没有。
4. 海克斯偏向：没点名羁绊、英雄的海克斯也挑路。给经验、给高费棋子的更合打到后期的，给钱、装备来得慢的也偏后期，只算一半；
   给刷新、给低费棋子的偏低费追三星的（赌狗），也算一半。马上给装备、给战力的走哪种路都用得上，不算（见 lean）。
5. 同行：主 C、主坦这些关键牌有人抢，差几名扣几分，没人抢加一点（Planner.contest）。追三星的多一家同行差得多，找四费的差得少，
   是 MetaTFT 实测的；打到后期的几条路要的四费差不多，搜到谁还能换着走，再打个折（LATE_CROWD）。
   不知道别人在用谁的时候按平时算，不加不扣。
6. 神器：有了手里的神器、光明装备，这个阵容比它平时好几名（Planner.lift）。有的阵容就靠某一件，拿到了强很多，平时没什么人玩的也列；
   用不上的扣一点，只算几成（HURTS）：拿别的神器多半也差不多。
7. 用不上的装备：合好的成装，走这条路的人几乎不出（Planner.wasted），扣分，越多扣得越快。物理的装备合了几件，法系的路就很难转了，
   反过来也一样；哪种阵容都出的（肉装、回蓝的）不扣。

强度只看一眼：太差的、两家网站数据对不上的不列；分数差不多的几条里，挑预计名次（只算同行、神器，不算手里几张牌）好的先走。
二阶段拿到的指路海克斯、纹章，多半一直跟到最后：它指的那条提到最前。
"""

from __future__ import annotations

import math
import re
from dataclasses import dataclass, replace
from functools import lru_cache
from typing import Collection, Iterable, Mapping, Sequence

from tft_helper.data.augtags import ECON, GEAR
from tft_helper.data.models import Augment, Comp
from tft_helper.data.snapshot import Snapshot
from tft_helper.dev.routes import DOUBT, MAX_AVG, Advice, Hand, Planner, Round, Route, round_text

FACTORS = ("装备", "关键牌", "手里的人", "过渡", "海克斯和纹章", "解锁了", "海克斯偏向", "同行", "神器", "用不上的装备")
SHOWN = 3                     # 列几条路
# 从哪一回合起 → 每多一件装备、每多用得上一个人……各加几分。2026-12-25 照当时的录像定死：
# 以后的新录像只拿来给它打分，打过分的不能再拿来改它。ALWAYS 里的几样是 2026-12-30、31 照玩家的经验加的，加多少拿录像核对过
ALWAYS = {"海克斯偏向": 0.5, "同行": 2.5, "神器": 2.5, "用不上的装备": 1.2}
LATE_CROWD = 0.4              # 打到后期的路，同行只算这么多；追三星的全算
HURTS = 0.4                   # 神器帮不上忙的，只算这么多
MORE = 0.35                   # 用不上的装备：第二件起，每件和前面的每一件各再多扣这么多
ARTIFACTS = ("artifact", "radiant")      # 纹章已经算在“海克斯和纹章”里
WEIGHTS: tuple[tuple[Round, dict[str, float]], ...] = (
    ((1, 1), {"装备": 1.3, "手里的人": 0.2, "过渡": 0.35, "海克斯和纹章": 1.3, "解锁了": 0.3, **ALWAYS}),
    ((3, 5), {"装备": 1.3, "手里的人": 0.2, "过渡": 0.35, "海克斯和纹章": 1.3, "解锁了": 0.5, "关键牌": 3.0, **ALWAYS}),
    ((4, 2), {"装备": 1.3, "手里的人": 0.2, "过渡": 0.35, "海克斯和纹章": 0.5, "解锁了": 2.0, "关键牌": 3.0, **ALWAYS}),
)
# 在几级大搜 → 从哪一回合起就照它搭、最晚哪一回合
OPEN: dict[int, tuple[Round, Round]] = {6: ((2, 1), (3, 1)), 7: ((3, 5), (4, 1)), 8: ((3, 5), (5, 1)), 9: ((5, 1), (9, 9))}
JOINED, LEAST = 0.5, 3        # 手里有一半以上、至少 3 个是它的人，就是已经在走这条路了：过了最晚的回合也列
CLOSE = 0.5                   # 分数差这么多以内算差不多，挑预计名次好的
SPREAD = 1.5                  # 分数差这么多，走成的机会差 e 倍（chances）
UNLIKELY = 0.02               # 机会比这还小的路不算
RARE = 0.05                   # 过渡阵容里没见过的英雄，当有这么多人上过
LEVELS: tuple[tuple[Round, int], ...] = (((5, 1), 8), ((4, 2), 7), ((3, 5), 6), ((2, 5), 5))     # 没写场上有谁时，这回合大概几级
SAME_LINE = 0.65              # 主 C 一样、英雄重合到这个程度的两个阵容算同一条路


@dataclass(frozen=True)
class Line:
    """一条路：同一套牌 MetaTFT 常常拆成好几个阵容，合成一条。"""

    comps: tuple[Comp, ...]             # 玩的人多的在前
    each: tuple[tuple[float, ...], ...]      # 每个阵容按 FACTORS 各打几分

    @property
    def scores(self) -> tuple[float, ...]:
        """每样取这几个阵容里最好的。"""
        return tuple(max(column) for column in zip(*self.each))


def same_line(a: Comp, b: Comp) -> bool:
    """是不是同一条路：主 C 一样，而且名字里的羁绊一样，或者大部分英雄一样。"""
    if a.id == b.id:
        return True
    if a.units[0] != b.units[0]:
        return False
    one, two = set(a.units), set(b.units)
    return bool((set(a.name_ids) - one) & (set(b.name_ids) - two)) or len(one & two) >= SAME_LINE * min(len(one), len(two))


def lines(planner: Planner, hand: Hand, comps: Iterable[Comp] | None = None) -> list[Line]:
    """所有的路，玩的人多的在前，每条按手里的东西打分。"""
    groups: list[list[Comp]] = []
    for c in sorted(planner.within(hand) if comps is None else comps, key=lambda c: (-c.share, c.id)):
        group = next((g for g in groups if same_line(g[0], c)), None)
        if group is None:
            groups.append([c])
        else:
            group.append(c)
    usual, tilt = _usual(planner, _level(hand)), leaning(planner.snap, hand.augments)
    return [Line(tuple(g), tuple(_scores(planner, hand, c, usual, tilt) for c in g)) for g in groups]


def _scores(planner: Planner, hand: Hand, comp: Comp, usual: dict[str, float], tilt: float) -> tuple[float, ...]:
    """按 FACTORS 的顺序，越高越好。"""
    keys, mine, seen = planner.keys(comp), held(hand), _seen(planner, comp, _level(hand))
    return (
        sum(min(1.0, rate) for _, rate in planner.items(comp, hand)),
        sum(k.weight * min(1.0, (hand.copies or {}).get(k.unit, 0) / k.need) for k in keys) / (sum(k.weight for k in keys) or 1),
        float(len(mine & set(comp.units))),
        sum(math.log((seen.get(u, 0.0) + RARE) / (usual.get(u, 0.0) + RARE)) for u in sorted(mine)),
        float(len(hand.toward & _named(comp)) + len(hand.augments & {a.id for a in comp.augments})),
        float(not any(u in hand.sealed for u in planner.main(comp))),
        tilt * side(planner, comp),
        -planner.contest(comp, hand) * (LATE_CROWD if side(planner, comp) == LATE else 1.0),
        sum(lifting(planner, comp, i) * n for i, n in hand.built.items() if i in planner.snap.items and planner.snap.items[i].kind in ARTIFACTS),
        -_burden(planner, comp, hand),
    )


def lifting(planner: Planner, comp: Comp, item: str) -> float:
    """有了这件神器，排路时当这个阵容好几名。"""
    lift = planner.lift(comp, item)
    return lift if lift > 0 else HURTS * lift


def _burden(planner: Planner, comp: Comp, hand: Hand) -> float:
    """合好的装备里用不上的，一共扣几分：两件比一件的两倍还多。"""
    wasted = sum(part for _, part in planner.wasted(comp, hand.built))
    return wasted + MORE * wasted * max(0.0, wasted - 1)


def weights_at(now: Round) -> dict[str, float]:
    """这回合每样东西各加几分。"""
    return next(w for since, w in reversed(WEIGHTS) if now >= since)


def points(planner: Planner, hand: Hand, comp: Comp) -> dict[str, float]:
    """这个阵容各样东西各加了几分：看得出为什么指着它。"""
    weights = weights_at(hand.now)
    scores = _scores(planner, hand, comp, _usual(planner, _level(hand)), leaning(planner.snap, hand.augments))
    return {name: weights.get(name, 0.0) * x for name, x in zip(FACTORS, scores)}


def held(hand: Hand) -> frozenset[str]:
    """手里有谁：场上的，加上写了有几张的（备战席上的也说明想走哪条路）。"""
    return hand.on | {u for u, n in (hand.copies or {}).items() if n}


def _named(comp: Comp) -> set[str]:
    return {*comp.name_ids, *comp.units, *(t.id for t in comp.traits)}


def _level(hand: Hand) -> int:
    """按几级的过渡阵容比：场上几个人就是几级。MetaTFT 只有 4 到 7 级的，再往上就和最后的阵容比。"""
    return max(4, len(hand.on) or next((level for since, level in LEVELS if hand.now >= since), 4))


def _seen(planner: Planner, comp: Comp, level: int) -> dict[str, float]:
    """走这条路的人，这个等级时场上有谁：英雄 → 出场率。"""
    stats = planner.stats[comp.id]
    return stats.early.get(level) or stats.rates


def fillers(planner: Planner, hand: Hand, comp: Comp) -> tuple[str, ...]:
    """走这条路的人，这个等级时场上最常是哪几个（几级就几个）：过渡先上他们。"""
    level = _level(hand)
    return _most(planner, _seen(planner, comp, level), level)


def telling(planner: Planner, hand: Hand, comp: Comp) -> tuple[str, ...]:
    """手里哪几个最像走这条路的人：走它的人这时常有、别人不常有的，最像的在前。"""
    seen, usual = _seen(planner, comp, _level(hand)), _usual(planner, _level(hand))
    lift = {u: (seen.get(u, 0.0) + RARE) / (usual.get(u, 0.0) + RARE) for u in held(hand)}
    return tuple(sorted((u for u, x in lift.items() if x > 1), key=lambda u: (-lift[u], u)))


def common(planner: Planner, hand: Hand, count: int) -> tuple[str, ...]:
    """不管走哪条路，这个等级时场上最常见的几个英雄。"""
    return _most(planner, _usual(planner, _level(hand)), count)


def _most(planner: Planner, rates: dict[str, float], count: int) -> tuple[str, ...]:
    return tuple(sorted((u for u in rates if u in planner.snap.units), key=lambda u: (-rates[u], u))[:count])


def _usual(planner: Planner, level: int) -> dict[str, float]:
    """不管走哪条路，这个等级时场上有谁：英雄 → 出场率。谁都会上的打工英雄看不出方向。"""
    out: dict[str, float] = {}
    total = sum(c.share for c in planner.comps) or 1.0
    for c in planner.comps:
        for unit, rate in _seen(planner, c, level).items():
            out[unit] = out.get(unit, 0.0) + rate * c.share / total
    return out


def follow(planner: Planner, hand: Hand, found: Sequence[Line] | None = None, stay: Sequence[tuple[Comp, float]] = (), going: Collection[str] = ()) -> Advice:
    """手里的东西最指着哪几条路，最合的在前。found 是算好的 lines（省得再算一遍）。

    后面两样跟着一局一直排（coach.py）时用。stay：已经列着的几条，别的要比它高出多少分才顶得掉，免得差一点点的几条轮流进出；
    going：以前看到过已经在走的阵容（id），过了最晚的回合也算来得及。"""
    found = lines(planner, hand) if found is None else found
    if not found or not (held(hand) or hand.toward or hand.augments or not hand.empty):
        return Advice((), None, ())
    known, weights = {c.id for c in planner.within(hand)}, weights_at(hand.now)

    def total(scores: Sequence[float]) -> float:
        return sum(weights.get(name, 0.0) * x for name, x in zip(FACTORS, scores))

    listed, doubted = [], []
    for line in found:
        led = any(hand.led & set(c.name_ids) for c in line.comps)
        fits = [(total(own), c.share, c) for c, own in zip(line.comps, line.each)
                if c.id in known and (c.avg - planner.lifted(c, hand) <= MAX_AVG or led) and (c.id in going or in_time(planner, hand, c))]
        trusted = [x for x in fits if planner.gaps.get(x[-1].id, 0.0) < DOUBT]
        if trusted:                      # 同一条路里的几个阵容，列手里的东西最合的那个
            listed.append((led, total(line.scores), max(trusted, key=lambda x: x[:2])[-1], line.scores))
        elif fits:
            doubted.append((total(line.scores), fits[0][-1]))
    listed.sort(key=lambda x: (-x[1], x[2].avg))
    ranked = [(x[2], x[1]) for x in listed]
    held_on = {x[2].id: x[1] + next((more for c, more in stay if same_line(c, x[2])), 0.0) for x in listed}
    led = max((x for x in listed if x[0]), key=lambda x: held_on[x[2].id], default=None)       # 几条都被指着的，也要高出那么多才换
    if led is not None:
        listed.remove(led)
        listed.insert(0, led)
        ranked = [(c, max(score, ranked[0][1] + SPREAD) if c is led[2] else score) for c, score in ranked]
    if stay:
        kept = sorted(range(len(listed)), key=lambda k: (listed[k] is not led, -held_on[listed[k][2].id], k))[:SHOWN]
        listed = [listed[k] for k in sorted(kept)]
    routes = []
    for _, score, comp, clues in listed[:SHOWN]:
        items = planner.items(comp, hand)
        route = planner.route(comp, hand, items, planner.fit(comp, items), ready=hand.now >= OPEN[planner.level(comp)][0])
        # 手里几张不算进预计名次：大搜以前本来就没几张
        crowd = planner.contest(comp, hand)
        routes.append(replace(route, place=comp.avg + crowd - planner.lifted(comp, hand), cards=0.0, crowd=crowd, score=score, clues=clues))
    pick = (best(routes) if led is None else routes[0]) if routes else None
    least = min((r.score for r in routes), default=-math.inf)
    return Advice(tuple(routes), pick, tuple(c for score, c in doubted if score >= least), ranked=tuple(ranked))


def chances(ranked: Sequence[tuple[Comp, float]], spread: float = SPREAD) -> tuple[tuple[Comp, float], ...]:
    """最后走成每条路的机会，加起来是 1，大的在前。ranked 是 Advice.ranked：每条路几分。

    首选只是现在最合的一条，后面还会变：合装备、选秀拿散件要照所有还可能的路算，不能只看列出来的三条。"""
    top = max((score for _, score in ranked), default=0.0)
    odds = [(comp, math.exp((score - top) / spread)) for comp, score in ranked]
    total = sum(x for _, x in odds)
    likely = [(comp, x) for comp, x in odds if x >= UNLIKELY * total]
    total = sum(x for _, x in likely)
    return tuple(sorted(((comp, x / total) for comp, x in likely), key=lambda x: -x[1]))


def best(routes: Sequence[Route]) -> Route:
    """分数最高的，和差不多高的几条里，预计名次最好的那条。"""
    top = max(r.score for r in routes)
    return min((r for r in routes if r.score >= top - CLOSE), key=lambda r: r.place)


def headline(advice: Advice) -> str:
    """一两句话的结论。"""
    pick = advice.pick
    if pick is None:
        return "先写上手里有谁、手里的装备、选了的海克斯，才排得出路。"
    name, start = pick.comp.name, OPEN[pick.level][0]
    if pick.crowd > 0 and pick.place > MAX_AVG >= pick.comp.avg:
        text = f"手里的东西最指着 {name}，可是有人抢，预计只有第 {pick.place:.1f}。"
    else:
        text = f"照 {name} 搭。" if pick.ready else f"先照 {name} 走，{round_text(start)} 起认真搭架子。"
    others = "、".join(r.comp.name for r in advice.routes if r is not pick)
    return text + (f"要换路，等升级、选了海克斯或者刚解锁了谁的回合再看：{others}。" if others else "")


def joined(hand: Hand, comp: Comp) -> bool:
    """手里一半以上、至少 3 个是它的人：已经在走这条路了。"""
    mine = held(hand)
    return len(mine & set(comp.units)) >= max(LEAST, JOINED * len(mine))


def in_time(planner: Planner, hand: Hand, comp: Comp) -> bool:
    """还来不来得及走：过了最晚的回合，只有已经在走的、主 C 已经有好几张的还算。"""
    return hand.now <= OPEN[planner.level(comp)][1] or going_on(planner, hand, comp)


def going_on(planner: Planner, hand: Hand, comp: Comp) -> bool:
    """已经在走这条路了。"""
    return joined(hand, comp) or planner.started(comp, hand)


# ---- 海克斯和纹章指着谁 ----------------------------------------------------------


def emblem_traits(snap: Snapshot) -> dict[str, str]:
    """纹章 → 它给的羁绊。"""
    by_id = {t.id.lower(): t.id for t in snap.traits.values()}
    out: dict[str, str] = {}
    for item in snap.items.values():
        if item.kind != "emblem":
            continue
        base = re.sub(r"_?emblem.*$", "", item.id.lower())
        named = [t.id for t in snap.traits.values() if item.name.lower().startswith(t.name.lower())]
        trait = by_id.get(base) or (max(named, key=lambda i: len(snap.name(i))) if named else None)
        if trait:
            out[item.id] = trait
    return out


def pointed(points: Mapping[str, Sequence[str]], picked: Sequence[str], built: Iterable[str], now: Round) -> tuple[frozenset[str], frozenset[str]]:
    """(选了的海克斯、手里的纹章指着谁, 其中二阶段就有的指着谁)，对应 Hand 的 toward、led。points 是 pointers()。

    picked 按选的先后写，第一个是 2-1 选的。还没到 3-2 时，手里的纹章也都是二阶段拿到的；以后就说不准了，不算。"""
    early = [*picked, *built] if now < (3, 2) else picked[:1]
    toward, led = (frozenset(t for x in found for t in points.get(x, ())) for found in ([*picked, *built], early))
    return toward, led


def pointers(snap: Snapshot) -> dict[str, tuple[str, ...]]:
    """海克斯、纹章 → 它指着的羁绊；说明里没提到羁绊的，指着的英雄。

    只认【】里的名字：“真实伤害”不括起来时是伤害的一种。训练假人这些没有羁绊的不是英雄，不算。"""
    emblems = emblem_traits(snap)
    traits = {t.name: t.id for t in snap.traits.values()} | {snap.name(i): t for i, t in emblems.items()}
    units: dict[str, list[str]] = {}
    for u in snap.units.values():
        for name in {u.name, u.short_name} if u.traits else ():
            units.setdefault(name, []).append(u.id)
    out = {i: (t,) for i, t in emblems.items()}
    for a in snap.augments.values():
        said = re.findall("【(.+?)】", a.desc)
        toward = [traits[x] for x in said if x in traits] or [u for x in said for u in units.get(x, ())]
        if toward:
            out[a.id] = tuple(dict.fromkeys(toward))
    return out


# ---- 海克斯偏哪种路 --------------------------------------------------------------

LATE, REROLL = 1.0, -1.0      # 打到后期的（8 级以上搜四费五费）、低费追三星的（6、7 级搜，赌狗）
PLENTY = 20                   # 一次给这么多金币以上的，不管还给什么，都算给钱
DEAR = 4                      # 给四费以上的棋子算高费
# 照说明里的字会看错的（S19，换赛季要看一遍）：海克斯 id（去掉 DA_）→ (偏哪边, 给什么)
LEANS: dict[str, tuple[float, str]] = {
    "EpicRolldown": (LATE, "到 8 级给 D"),                  # 8级D干的传说
    "UpwardMobility": (LATE, "升级便宜"),                   # 上进心
    "DuplicatorDeal": (LATE, "升不了 3 星"),                # 盗宗逆徒：给三个复制器，可是再也不能升 3 星
    "CalculatedLoss": (LATE / 2, "连败攒钱"),               # 存心失利
    "Expedition": (LATE / 2, "攒够了给大奖"),               # 远征
    "PandorasBench": (REROLL / 2, "换同费的，好凑低费"),    # 潘朵拉的备战席
    "Hustler": (0.0, ""),                                   # 花到上头：没有利息，每回合多给的要马上花
    "PatienceIsAVirtue": (0.0, ""),                         # 耐心是一种美德：不买牌的回合才给刷新
    "PandorasBox": (0.0, ""),                               # 超级变形重组器：场上的都换成高一费的
}
# 给什么 → 偏哪边、偏多少。马上给装备、给战力的不在里面：哪种路都用得上
WAYS = {"给经验": LATE, "给高费棋子": LATE, "给钱": LATE / 2, "装备来得慢": LATE / 2, "给 D": REROLL / 2, "给低费棋子": REROLL / 2}
_COSTS = re.compile(r"(\d)\s*费")
_AT_ONCE = re.compile(r"获得\s*(\d+)\s*金币")
_COPIES = re.compile("复制|3星")


@dataclass(frozen=True)
class Lean:
    """一张海克斯偏哪种路：1 是打到后期的，-1 是低费追三星的，0 是都行。"""

    value: float = 0.0
    why: tuple[str, ...] = ()         # 给什么


@lru_cache(maxsize=1024)
def lean(augment: Augment) -> Lean:
    """点名了羁绊、英雄的只看它点的是谁（pointers），这里不管。"""
    if fixed := LEANS.get(augment.id.removeprefix("DA_")):
        return Lean(fixed[0], (fixed[1],) if fixed[1] else ())
    kinds, details = augment.kinds, set(augment.details)
    if not kinds or details & {"绑羁绊", "绑英雄"}:
        return Lean()
    gives: list[str] = []
    if "给经验" in details:
        gives.append("给经验")
    if "给刷新" in details:
        gives.append("给 D")
    if "给棋子" in details:
        costs = [int(x) for x in _COSTS.findall(augment.desc)]
        if costs and max(costs) >= DEAR:
            gives.append("给高费棋子")
        elif costs or _COPIES.search(augment.desc):
            gives.append("给低费棋子")
    if kinds[0] == ECON and (not gives and "给棋子" not in details and details != {"随机"} or max(map(int, _AT_ONCE.findall(augment.desc)), default=0) >= PLENTY):
        gives.append("给钱")
    if kinds[0] == GEAR and not gives and "延迟装备" in details:
        gives.append("装备来得慢")
    value = sum(WAYS[what] for what in gives) / len(gives) if gives else 0.0
    return Lean(value, tuple(what for what in gives if WAYS[what] * value > 0))


def leaning(snap: Snapshot, augments: Iterable[str]) -> float:
    """选了的几张海克斯加起来偏哪边。"""
    return sum(lean(snap.augments[a]).value for a in augments if a in snap.augments)


def side(planner: Planner, comp: Comp) -> float:
    """这个阵容是哪一种。"""
    return LATE if planner.level(comp) >= 8 else REROLL
