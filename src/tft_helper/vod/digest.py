"""一局压成几行，很多局汇总成一张表。分析大量录像时先看这些，有疑问的回合再去看画面。

每局只留四个定阵点（3-2、3-5、4-2、5-1）：这回合开始时手里有什么装备、几张牌，选路的思路（dev/routes.py）会选哪条，
他最后走了哪条。选得一样的只计数，不一样的才列出来。他最后走的只按装备、只按关键牌各能排第几也写上：不管阵容强弱，
看得出他是跟着装备定的还是跟着牌定的。另外写上名次、哪回合升几级、搜了几次牌、从哪一回合起定下最后的阵容；
每次大变阵和定下来的那回合，从什么换成什么、换之前刚升级、刚选海克斯、刚得到装备还是刚凑够两星；每次三选一没选的是哪几张；
和程序自己查出来的疑点（回合缺了、血量变多……）、哪些回合的棋盘没把握：这些多的局先别拿来下结论。
"""

from __future__ import annotations

import re
from collections import Counter
from dataclasses import asdict, dataclass, replace
from statistics import mean, median, median_low
from typing import Any, Iterable, Sequence

from tft_helper.data.models import Comp, Unit
from tft_helper.data.snapshot import Snapshot
from tft_helper.dev.routes import LOCK, START, TIE, Advice, Hand, Planner, round_text, strong_comps
from tft_helper.vod.game import MIN_TURN, Game, Round, likely_comp, position, same_line, stage_at, stage_key
from tft_helper.vod.stock import Stock, stocks

POINTS = tuple(round_text(start) for start, _ in LOCK.values())    # 3-2、3-5、4-2、5-1
SHOWN_ROUTES = 3
SETTLED = 0.5                 # 场上一半以上是最后那个阵容的英雄，就算已经在走它
MANY_DOUBTS, MANY_UNSURE = 4, 0.3     # 疑点到这么多处、或者棋盘没把握的回合到这么大比例的局，汇总时单独列出来
FIRST_LEVEL = 5               # 从升 5 开始写：前面的都是自动升的
LATEST_FIRST = "3-1"          # 从这回合以后才看到的，算只录到半局：定阵点看不全
BIG_ROLL = 3                  # 一回合搜这么多次以上才单独写出来
UNLOCK_SOON = 2               # 换上来以后这么多回合里解锁了谁，就算这次变阵凑了它的条件
TIERS = "SABCD"               # 海克斯、装备的档位，从高到低
PICKS = {"augment": "三选一", "item": "选装备"}
ANYTIME = ("升级", "刚选完海克斯", "刚得到装备")     # 没换人的回合也会有的事：变阵的回合比平时多见得多，才像是它引起的
EVEN = 0.1                    # 装备用得上几件、关键牌凑齐几成，差这么点的算一样


# ---- 一局 ----------------------------------------------------------------------


@dataclass(frozen=True)
class Lead:
    """不管阵容强弱，只看手里的一样东西，他最后走的那条路排第几。"""

    name: str                                        # 看什么：装备、关键牌
    rank: int                                        # 比它好的有几条，加一
    ties: int                                        # 和它差不多的一共几条，算上它自己
    hit: float                                       # 差不多的里面随便排，它排进前几条（SHOWN_ROUTES）的机会
    luck: float                                      # 随便换一条路，这个机会平均是多少


@dataclass(frozen=True)
class Point:
    """一个定阵点：这回合开始时手里有什么，选路的思路会怎么选。"""

    stage: str
    level: int | None                                # 都是这回合开始时的，升级、搜牌之前
    gold: int | None
    health: int | None
    stock: Stock
    like: str                                        # 这回合打的时候棋盘最像哪个阵容（id）
    routes: tuple[tuple[str, float], ...] = ()       # 选路排的前几条：(阵容, 预计名次)
    pick: str = ""                                   # 选路的首选
    went: float | None = None                        # 他最后走的那条路在选路里的预计名次；接不上装备时没有
    verdict: str = ""                                # 选路和他：same 一样，near 差不多一样好，other 不一样；没法比是空
    listed: bool = False                             # 他最后走的在不在选路的前几条（SHOWN_ROUTES）里
    top: str = ""                                    # 上一次打完时伤害最高的英雄
    locked: tuple[str, ...] = ()                     # 选路首选的关键牌里，这时还没解锁的
    sealed: tuple[str, ...] = ()                     # 到了定阵的回合、主要英雄还没解锁，选路没列的阵容
    asked: bool = False                              # 和选路比过没有
    leads: tuple[Lead, ...] = ()                     # 不管强弱，只看手里的一样东西，他最后走的排第几


def leads(planner: Planner, hand: Hand, comp: Comp) -> tuple[Lead, ...]:
    """不管阵容强弱，他最后走的 comp 只看手里的装备、只看手里的关键牌各排第几。阵容强弱变了的旧录像也能算。

    手里还没有能定方向的装备，或者还没有哪条路的关键牌，就没有那一样。"""
    if comp.id not in planner.stats:
        return ()
    lines = [[comp]]
    for c in planner.comps:
        line = next((x for x in lines if same_line(x[0], c)), None)
        if line is None:
            lines.append([c])
        else:
            line.append(c)

    def items(c: Comp) -> float:
        return sum(min(1.0, rate) for _, rate in planner.items(c, hand))

    def cards(c: Comp) -> float:
        keys = planner.keys(c)
        return sum(k.weight * min(1.0, (hand.copies or {}).get(k.unit, 0) / k.need) for k in keys) / (sum(k.weight for k in keys) or 1)

    out = []
    for name, score in (("装备", items), ("关键牌", cards)):
        scores = [max(map(score, line)) for line in lines]
        if max(scores) <= EVEN:
            continue
        places = [(sum(x > mine + EVEN for x in scores), sum(abs(x - mine) <= EVEN for x in scores)) for mine in scores]
        hits = [min(1.0, max(0.0, (SHOWN_ROUTES - better) / ties)) for better, ties in places]
        out.append(Lead(name, places[0][0] + 1, places[0][1], round(hits[0], 3), round(mean(hits), 3)))
    return tuple(out)


def judge(point: Point, advice: Advice, comp: Comp | None) -> Point:
    """把选路给的建议写进定阵点，和他最后走的阵容 comp 比。"""
    point = replace(point, routes=tuple((r.comp.id, round(r.place, 2)) for r in advice.routes[:SHOWN_ROUTES]),
                    pick=advice.pick.comp.id if advice.pick else "", asked=True)
    if comp is None or advice.pick is None:
        return point
    k = next((k for k, r in enumerate(advice.routes) if same_line(r.comp, comp)), None)
    went = None if k is None else advice.routes[k].place
    if same_line(advice.pick.comp, comp):
        verdict = "same"
    else:
        verdict = "near" if went is not None and went <= advice.routes[0].place + TIE else "other"
    return replace(point, went=None if went is None else round(went, 2), verdict=verdict, listed=k is not None and k < SHOWN_ROUTES)


def ladder(planner: Planner) -> list[Comp]:
    """不看手里有什么，只按平均名次推荐的话是哪几条路：拿来比选路有没有用。同一条路只算一次。"""
    out: list[Comp] = []
    for comp in [c for _, c in strong_comps(planner)] or sorted(planner.comps, key=lambda c: c.avg):
        if not any(same_line(comp, c) for c in out):
            out.append(comp)
    return out[:SHOWN_ROUTES]


@dataclass(frozen=True)
class Tempo:
    """升级、搜牌、存钱的节奏。"""

    levels: tuple[tuple[str, int], ...] = ()     # (回合, 这回合升到几级)
    rolls: tuple[tuple[str, int], ...] = ()      # (回合, 花钱搜了几次)
    richest: tuple[str, int] | None = None       # 哪回合开始时金币最多、有多少

    @property
    def rolled(self) -> int:
        return sum(n for _, n in self.rolls)

    def reached(self, level: int) -> str:
        """哪回合升到 level 级以上；没升到、没看到是空。"""
        return next((stage for stage, now in self.levels if now >= level), "")

    @property
    def rises(self) -> dict[int, str]:
        """每级是哪回合升到的。第一次看到升级之前是几级不知道，跳过的不算。"""
        out: dict[int, str] = {}
        before = None
        for stage, now in self.levels:
            out |= dict.fromkeys(range(now if before is None else before + 1, now + 1), stage)
            before = now
        return out


def tempo(game: Game) -> Tempo:
    levels: list[tuple[str, int]] = []
    now = None
    for r in game.rounds:
        if r.level is not None and (now is None or r.level > now):
            if now is not None and r.level >= FIRST_LEVEL:      # 录像一开始就有的等级，不知道是哪回合升的
                levels.append((r.stage, r.level))
            now = r.level
    gold = [(r.stage, r.gold_start) for r in game.rounds if r.gold_start is not None]
    return Tempo(tuple(levels), tuple((r.stage, r.rolls) for r in game.rounds if r.rolls), max(gold, key=lambda x: x[1], default=None))


@dataclass(frozen=True)
class Turn:
    """一回合的棋盘比上一个推出来的换了谁，换之前刚发生了什么（上一个棋盘定下来以后）。"""

    stage: str
    level: int | None                   # 回合开始时的
    gold: int | None
    health: int | None
    before: str                         # 换之前最像哪个阵容（id），没成型是空
    after: str
    entered: tuple[str, ...]
    left: tuple[str, ...]
    leveled: int | None                 # 这回合升到几级，没升是 None
    augments: tuple[str, ...]           # 刚选的海克斯
    items: tuple[str, ...]              # 刚得到的装备
    ready: tuple[str, ...]              # 新上场的里面已经够两星的
    unlocked: tuple[str, ...] = ()      # 新上场的里面刚解锁的
    toward: tuple[tuple[str, tuple[str, ...]], ...] = ()     # 随后解锁了谁 → 新上场的里面谁凑了它的条件
    big: bool = True                    # 是不是大变阵
    early: bool = False                 # 上一个棋盘人太少，换得再多也不算大变阵

    @property
    def reasons(self) -> tuple[str, ...]:
        """换之前刚发生的事，汇总时计数用。"""
        found = (("升级", self.leveled), ("刚选完海克斯", self.augments), ("刚得到装备", self.items), ("新上场的够两星", self.ready),
                 ("刚解锁、凑解锁条件", self.unlocked or self.toward))
        return tuple(name for name, yes in found if yes)


def moves(game: Game, held: Sequence[Stock], snap: Snapshot) -> tuple[Turn, ...]:
    """每个推出来了棋盘的回合换了什么。没有大变阵的也要：看得出升级、选海克斯这些事平时有多常见。"""
    out: list[Turn] = []
    last, like, size = 0, "", 0        # 上一个推出来的棋盘：第几回合的，最像哪个阵容，几个人
    used = {u for r in game.rounds for u in (*(e.unit for e in r.bought), *(r.board.units if r.board else ()))}
    # 解锁了但是从来没买的，只是碰巧凑够了条件
    opened = {u: k for u, k in first_seen(game).items() if u in used and u in snap.units and snap.units[u].unlockable}
    for k, r in enumerate(game.rounds):
        if r.board is None:
            continue
        since = game.rounds[last].set_at
        before = game.rounds[k - 1].level if k else None
        helpers = ((u, _helpers(snap.units[u], r.entered, snap)) for u, j in opened.items() if k <= j <= k + UNLOCK_SOON and u not in r.entered)
        out.append(Turn(
            r.stage, r.level_start, r.gold_start, r.health, like, r.comp, r.entered, r.left,
            leveled=r.level if None not in (r.level, before) and r.level > before else None,
            augments=tuple(p.picked for p in game.picks if p.kind == "augment" and p.picked and since < p.t1 <= r.set_at),
            items=tuple(i for s in held[last + 1:k + 1] for i in s.coming),
            ready=tuple(u for u in r.entered if r.stars.get(u, 1) >= 2),
            unlocked=tuple(u for u in r.entered if k - 1 <= opened.get(u, -9) <= k),
            toward=tuple((u, who) for u, who in helpers if who),
            big=r.turn, early=size < MIN_TURN,
        ))
        last, like, size = k, r.comp, len(r.board.units)
    return tuple(out)


def first_seen(game: Game) -> dict[str, int]:
    """每个英雄第一次出现（商店里、买的、场上）是第几个回合。要解锁的英雄，解锁了才会出现。"""
    out: dict[str, int] = {}
    for k, r in enumerate(game.rounds):
        for u in (*(u for o in r.offers for u in o.units if u), *(e.unit for e in r.bought), *(r.board.units if r.board else ())):
            out.setdefault(u, k)
    return out


def _helpers(locked: Unit, entered: Iterable[str], snap: Snapshot) -> tuple[str, ...]:
    """新上场的里面，谁在 locked 的解锁条件里。只看靠上场凑的条件：“4个不同的【心之钢】或【天才】弈子”“在登场了【霞】的状态下……”。"""
    if not any(word in locked.unlock for word in ("不同的", "独特星级", "登场")):
        return ()
    named = set(re.findall("【(.+?)】", locked.unlock))
    return tuple(u for u in entered if named & {snap.name(u), *(snap.name(t) for t in snap.units[u].traits)}) if named else ()


@dataclass(frozen=True)
class Card:
    """一张关键牌：在商店里见过几张、买了几张。"""

    unit: str
    seen: int
    since: str                          # 第一次见是哪回合，没见过是空
    bought: int
    first: str                          # 第一次买是哪回合


def key_cards(game: Game, comps: Iterable[Comp], planner: Planner) -> tuple[Card, ...]:
    """这几条路的四费、五费关键牌，在商店里什么时候出现过、买没买：看得出是先定了方向再找牌，还是来了什么牌走什么。"""
    units = list(dict.fromkeys(k.unit for comp in comps for k in planner.keys(comp) if k.cost >= 4))
    seen: dict[str, list[str]] = {u: [] for u in units}
    bought: dict[str, list[str]] = {u: [] for u in units}
    for k, r in enumerate(game.rounds):
        for offer in r.offers:
            if offer.kind != "still" or k == 0:          # 没换过的那一批上回合已经数过了
                for u in offer.units:
                    if u in seen:
                        seen[u].append(r.stage)
        for e in r.bought:
            if e.unit in bought:
                bought[e.unit].append(r.stage)
    return tuple(Card(u, len(seen[u]), next(iter(seen[u]), ""), len(bought[u]), next(iter(bought[u]), "")) for u in units)


@dataclass(frozen=True)
class Pick:
    """选了一次海克斯，或者选了一件装备。"""

    stage: str
    cards: tuple[str, ...]              # 最后摆着的几张
    picked: str                         # 选了哪张，没看清是空
    rerolls: int                        # 换过几张
    kind: str = "augment"               # augment / item


@dataclass(frozen=True)
class Digest:
    label: str
    place: int | None                   # 最后第几，没看到是 None
    comp: str                           # 最后的阵容（MetaTFT 的 id）
    hits: int                           # 最后场上几个英雄是它的
    size: int
    settled: str                        # 从哪一回合起一直在走它
    last: str                           # 最后一回合
    augments: tuple[str, ...]
    points: tuple[Point, ...]
    moves: tuple[Turn, ...]             # 每个推出来了棋盘的回合换了谁
    doubts: tuple[str, ...]             # 前后对不上的地方：“回合 原因”
    unsure: tuple[str, ...]             # 棋盘没推出来、没推全、或者有两个以上英雄拿不准的回合
    rounds: int                         # 一共几回合
    tempo: Tempo = Tempo()
    faces: tuple[int, int] = (0, 0)     # 自查：几回合在伤害统计里看到了自己的英雄，其中几回合和羁绊栏对得上
    final: tuple[tuple[str, int, tuple[str, ...]], ...] = ()     # 结算页上：(英雄, 几星, 带着什么)
    ladder: bool = False                # 他最后走的在不在榜单前几名里
    cards: tuple[Card, ...] = ()        # 他走的、选路推荐的那几条路的关键牌
    first: str = ""                     # 从哪一回合开始看到的
    over: bool = True                   # 看到打完了
    old: str = ""                       # 录像是哪天的，早于现在的版本才写：阵容强弱变了，不和选路比
    picks: tuple[Pick, ...] = ()        # 每次选海克斯、选装备
    rank: int | None = None             # 玩家列表里最后一眼排第几：没看到最后第几名时写出来，不当成名次

    @property
    def turns(self) -> tuple[Turn, ...]:
        """每次大变阵。"""
        return tuple(t for t in self.moves if t.big)

    @property
    def landed(self) -> Turn | None:
        """定下来的那回合。一开始看到就在走最后的阵容的，不知道是哪回合定的。"""
        return next((t for t in self.moves if t.stage == self.settled != self.first), None)

    @property
    def half(self) -> bool:
        """只录到半局：前面没看到，或者没打完就断了。直播回放的头尾常有，不拿来算平均、比较思路。"""
        late = bool(self.first) and position(self.first) > position(LATEST_FIRST)
        return late or (not self.over and position(self.last) < position(POINTS[-1]))

    @property
    def shaky(self) -> bool:
        return len(self.doubts) >= MANY_DOUBTS or len(self.unsure) >= MANY_UNSURE * self.rounds


def final_comp(game: Game, snap: Snapshot) -> tuple[str, int, int]:
    """(最后的阵容, 对上几个, 场上几个)：从后往前找第一个像某个阵容的棋盘，看装备最后给了谁。
    棋盘没推出来时，用结算页上看到的那几个。"""
    boards = [r.board.units for r in reversed(game.rounds) if r.board]
    if game.rounds[-1].board is None and game.final:
        boards.insert(0, game.final)
    for units in boards:
        comp, hits = likely_comp(units, snap, game.carriers)
        if comp:
            return comp, hits, len(units)
    return "", 0, 0


def settled_at(rounds: Sequence[Round], units: Iterable[str]) -> str:
    """从哪一回合起，场上一直有一半以上是这个阵容的英雄。"""
    mine, since = set(units), ""
    for r in rounds:
        if r.board and r.board.units:
            on = r.board.units
            if len(mine & set(on)) < SETTLED * len(on):
                since = ""
            elif not since:
                since = r.stage
    return since


def digest(game: Game, snap: Snapshot, planner: Planner | None = None, label: str = "", old: str = "") -> Digest:
    comp_id, hits, size = final_comp(game, snap)
    comp = snap.comp(comp_id) if comp_id else None
    points, held, top, since = [], stocks(game, snap), "", first_seen(game)
    for k, (r, stock) in enumerate(zip(game.rounds, held)):
        before, top = top, next(iter(r.fought), top)         # 选秀那回合不打，看再前一回合的
        if r.stage not in POINTS:
            continue
        point = Point(r.stage, r.level_start, r.gold_start, r.health, stock, r.comp, top=before)
        # 解锁了就会出现在商店里：到这回合还一次都没见过的，当还没解锁
        sealed = frozenset(u for u, unit in snap.units.items() if unit.unlockable and since.get(u, k + 1) > k)
        hand = Hand(Counter(stock.built), Counter(stock.parts), stock.copies, {}, stage_key(r.stage), sealed)
        if planner is not None and comp is not None:
            point = replace(point, leads=leads(planner, hand, comp))
        if planner is not None and not old:
            advice = planner.advise(hand)
            locked = tuple(u for u in planner.locked(advice.pick.comp) if u in sealed) if advice.pick else ()
            point = replace(judge(point, advice, comp), locked=locked, sealed=tuple(c.id for c in advice.sealed))
        points.append(point)
    seen = [r.board for r in game.rounds if r.board and r.board.seen]
    settled = settled_at(game.rounds, comp.units) if comp else ""
    return Digest(
        label, game.place, comp_id, hits, size, settled, game.rounds[-1].stage,
        game.augments, tuple(points), moves(game, held, snap), tuple(doubts(game)),
        tuple(r.stage for r in game.rounds if _unsure(r)), len(game.rounds), tempo(game),
        (len(seen), sum(b.agrees for b in seen)),
        tuple((u, game.final_stars.get(u, 1), game.final_worn.get(u, ())) for u in game.final),
        planner is not None and not old and comp is not None and any(same_line(c, comp) for c in ladder(planner)),
        key_cards(game, [c for c in (comp, *(snap.comp(p.pick) for p in points if p.pick)) if c], planner) if planner else (),
        game.rounds[0].stage, game.over, old,
        tuple(Pick(p.stage, p.last, p.picked or "", p.rerolls, p.kind) for p in game.picks), game.last_rank,
    )


def _unsure(r: Round) -> bool:
    return r.key >= (2, 1) and (r.board is None or not r.board.agrees or r.unseen > 0 or len(r.board.doubtful()) >= 2)


def doubts(game: Game) -> list[str]:
    """前后对不上的地方。只列回合和原因，画面上再去核对。"""
    out: list[str] = []
    before: Round | None = None
    for r in game.rounds:
        why = []
        if before is not None:
            missed = _gap(before.stage, r.stage)
            if missed:
                why.append(f"前面缺 {missed} 回合")
            if None not in (before.health, r.health) and r.health > before.health:
                why.append(f"血量从 {before.health} 变成 {r.health}")
            if None not in (before.level, r.level) and r.level > before.level + 1:
                why.append(f"一回合升了 {r.level - before.level} 级")
        if len(r.items) > 2 * len({(e.kind, e.item) for e in r.items}):
            why.append("装备栏来回跳")
        if why:
            out.append(f"{r.stage} {'、'.join(why)}")
        before = r
    if game.place is None:
        out.append("没看到最后第几名")
    return out


def _gap(a: str, b: str) -> int:
    """两个回合之间缺了几回合。"""
    return max(0, position(b) - position(a) - 1)


def hand_text(p: Point, snap: Snapshot, *, names: int = 5) -> str:
    """定阵点那回合开始时手里有什么：等级、金币、血量、装备、三张以上的牌（四费、五费两张就写）。"""
    items = "、".join(snap.name(i) for i in p.stock.built) or "没有成装"
    if p.stock.parts:
        items += "，散件 " + "、".join(snap.name(i) for i in p.stock.parts)
    many = sorted(((n, u) for u, n in p.stock.copies.items() if n >= (2 if snap.unit_cost(u) >= 4 else 3)), key=lambda x: (-x[0], x[1]))[:names]
    hand = "、".join(f"{snap.short_name(u)} {n}" for n, u in many)
    head = f"{p.stage} {p.level or '?'} 级 {'?' if p.gold is None else p.gold} 金 {'?' if p.health is None else p.health} 血"
    return f"{head}｜{items}" + (f"｜{hand}" if hand else "") + (f"｜上回合伤害最高 {snap.short_name(p.top)}" if p.top else "")


def point_text(p: Point, final: str, snap: Snapshot) -> str:
    """一个定阵点一行。"""
    text = hand_text(p, snap)
    comp = lambda i: snap.comp(i).name if snap.comp(i) else "?"  # noqa: E731
    if p.like and p.like != final:
        text += f"｜这时场上像 {comp(p.like)}"
    if p.leads:
        text += "｜他最后走的" + "、".join(
            f"只看{x.name}排第 {x.rank}" + (f"（{x.ties} 条差不多）" if x.ties > 1 else "") for x in p.leads)
    if not p.asked:
        return text
    sealed = "、".join(map(comp, p.sealed))
    if not p.pick:
        return text + (f"｜选路：装备只接得上 {sealed}，可是还没解锁" if sealed else "｜选路：装备还定不了方向")
    gone = f"（{sealed} 还没解锁，不算）" if sealed else ""
    routes = "、".join(f"{comp(i)} {place:.2f}" for i, place in p.routes)
    verdict = {"same": "和他一样", "near": "他走的差不多一样好", "other": "和他不一样"}.get(p.verdict, "")
    went = f"（他走的预计 {p.went:.2f}）" if p.went is not None and p.verdict != "same" else ""
    locked = f"（{'、'.join(map(snap.short_name, p.locked))} 还没解锁）" if p.locked else ""
    return f"{text}｜选路首选 {comp(p.pick)}{locked}：{routes}{gone}" + (f"｜{verdict}{went}" if verdict else "")


def line(d: Digest, snap: Snapshot) -> str:
    """一局一行。"""
    comp = snap.comp(d.comp) if d.comp else None
    place = f"第 {d.place}" if d.place else "没看到名次" + (f"（最后一眼排第 {d.rank}）" if d.rank else "")
    head = f"{d.label}：{place}，到 {d.last}"
    if comp:
        head += f"，最后是 {comp.name}（{d.size} 个里对上 {d.hits} 个）" + (f"，{d.settled} 起就在走" if d.settled else "")
    if d.half:
        head += f"，只录到半局（{d.first} 起）"
    if d.doubts:
        head += f"，疑点 {len(d.doubts)} 处"
    return head + (f"，{len(d.unsure)} 回合棋盘没把握" if d.unsure else "")


def tempo_text(t: Tempo) -> str:
    """节奏一行：哪回合升几级、哪几回合大搜、最多存到多少。"""
    parts = ["、".join(f"{stage} 升 {level}" for stage, level in t.levels)]
    if t.rolls:
        big = "、".join(f"{stage} {n} 次" for stage, n in t.rolls if n >= BIG_ROLL)
        parts.append(f"一共搜 {t.rolled} 次" + (f"（{big}）" if big else ""))
    if t.richest:
        parts.append(f"最多有 {t.richest[1]} 金（{t.richest[0]}）")
    return "，".join(x for x in parts if x)


def why_text(t: Turn, snap: Snapshot) -> str:
    """换之前刚发生了什么。"""
    names = lambda ids: "、".join(map(snap.short_name, ids))  # noqa: E731
    parts = [f"升 {t.leveled}"] if t.leveled else []
    if t.augments:
        parts.append("选了 " + "、".join(map(snap.name, t.augments)))
    if t.items:
        parts.append("得到 " + "、".join(map(snap.name, t.items)))
    if t.ready:
        parts.append(names(t.ready) + " 够两星")
    if t.unlocked:
        parts.append(names(t.unlocked) + " 刚解锁")
    parts += [f"{names(who)} 凑了 {snap.short_name(u)} 的解锁条件" for u, who in t.toward]
    return "，".join(parts)


def turn_text(t: Turn, snap: Snapshot, landed: bool = False) -> str:
    """一次大变阵一行。landed：没有大变阵、一个一个换上来的，写定下来的那回合。"""
    comp = lambda i: snap.comp(i).name if i and snap.comp(i) else "没成型"  # noqa: E731
    kind = comp(t.after) if t.before == t.after else f"{comp(t.before)} → {comp(t.after)}"
    moves = "，".join(f"{word} {'、'.join(map(snap.short_name, who))}" for word, who in (("上", t.entered), ("下", t.left)) if who)
    return (f"{t.stage} {'定下来' if landed else f'大变阵 {kind}'}（{t.level or '?'} 级 {'?' if t.gold is None else t.gold} 金 {'?' if t.health is None else t.health} 血）"
            f"{moves}｜{why_text(t, snap) or '前后没看到升级、海克斯、装备或者两星'}")


def pick_text(p: Pick, snap: Snapshot) -> str:
    """选了哪张、没选哪几张，后面是 MetaTFT 现在的档位（散件没有档位）。"""
    name = lambda a: snap.name(a) + (f" {tier}" if (tier := snap.tier(a)) else "")  # noqa: E731
    left = "、".join(name(a) for a in p.cards if a != p.picked)
    return (f"{p.stage} " + (f"选 {name(p.picked)}" + (f"，没选 {left}" if left else "") if p.picked else f"没看清选了哪张：{left}")
            + (f"，换了 {p.rerolls} 张" if p.rerolls else ""))


def card_text(c: Card, snap: Snapshot) -> str:
    name = snap.short_name(c.unit)
    if not c.seen and not c.bought:
        return f"{name} 没见过" + ("（要解锁）" if snap.units[c.unit].unlockable else "")
    since = lambda n, stage: f"{n} 张（{stage}{' 起' if n > 1 else ''}）"  # noqa: E731
    return f"{name} 见过 {since(c.seen, c.since)}，" + (f"买了 {since(c.bought, c.first)}" if c.bought else "没买")


def text(d: Digest, snap: Snapshot) -> str:
    """一局几行。"""
    lines = [line(d, snap)]
    if d.old:
        lines.append(f"  录像是 {d.old} 的，早于现在的版本 {snap.patch}：阵容强弱变了，没和选路比")
    if d.augments:
        lines.append("  海克斯 " + "、".join(snap.name(a) for a in d.augments))
    for kind, word in PICKS.items():
        found = [pick_text(p, snap) for p in d.picks if p.kind == kind]
        lines += [f"  {word} " + "；".join(found)] if found else []
    if tempo_text(d.tempo):
        lines.append("  节奏 " + tempo_text(d.tempo))
    lines += ["  " + point_text(p, d.comp, snap) for p in d.points]
    lines += ["  " + turn_text(t, snap) for t in d.turns]
    if d.landed and not d.landed.big:
        lines.append("  " + turn_text(d.landed, snap, landed=True))
    if d.cards:
        lines.append("  关键牌 " + "；".join(card_text(c, snap) for c in d.cards))
    if d.final:
        lines.append("  结算页 " + "、".join(
            snap.short_name(u) + (f" {stars} 星" if stars > 1 else "") + (f"（{'、'.join(map(snap.name, worn))}）" if worn else "")
            for u, stars, worn in d.final))
    if d.doubts:
        lines.append("  疑点 " + "；".join(d.doubts))
    if d.unsure:
        lines.append("  棋盘没把握的回合 " + "、".join(d.unsure))
    if d.faces[0]:
        lines.append(f"  自查 {d.faces[0]} 回合看到了伤害统计里的英雄，{d.faces[1]} 回合和羁绊栏对得上")
    return "\n".join(lines)


# ---- 很多局 --------------------------------------------------------------------


def summary(digests: Sequence[Digest], snap: Snapshot, planner: Planner | None = None, *, most: int = 30) -> str:
    """很多局压成一张小表：名次、选得一样不一样、不一样的逐条列出、最后都是什么阵容、几张起步。"""
    half = [d for d in digests if d.half]
    digests = [d for d in digests if not d.half]
    cut = [f"只录到半局、没算进去的 {len(half)} 局：" + "、".join(f"{d.label}（{d.first} 到 {d.last}）" for d in half)] if half else []
    if not digests:
        return "\n".join(["还没有认过完整的局。", *cut]) if cut else "还没有认过的局。"
    comp = lambda i: snap.comp(i).name if i and snap.comp(i) else "没对上阵容"  # noqa: E731
    places = [d.place for d in digests if d.place]
    unknown = f"（{len(digests) - len(places)} 局没看到名次，不算）" if len(places) < len(digests) else ""
    lines = [f"{len(digests)} 局" + (f"，平均第 {mean(places):.2f}{unknown}" if places else "")]

    if old := [d for d in digests if d.old]:
        lines.append(f"  {len(old)} 局是 {snap.patch} 以前录的，阵容强弱变了，没和选路比")

    judged = [(d, p) for d in digests for p in d.points if p.verdict]
    if judged:
        count = Counter(p.verdict for _, p in judged)
        lines[0] += f"。定阵点 {len(judged)} 个：和选路一样 {count['same']}，差不多 {count['near']}，不一样 {count['other']}"
        lines.append(f"  他最后走的在选路前 {SHOWN_ROUTES} 条里：{sum(p.listed for _, p in judged)}/{len(judged)}；"
                     f"不看手牌、直接推荐榜单前 {SHOWN_ROUTES} 名：{sum(d.ladder for d, _ in judged)}/{len(judged)}")
        for verdict, words in (("same", "选得一样的"), ("other", "选得不一样的")):
            got = [d.place for d, p in judged if p.verdict == verdict and d.place]
            if got:
                lines.append(f"  {words}定阵点，最后平均第 {mean(got):.2f}（{len(got)} 个）")
        other = [(d, [p for p in d.points if p.verdict == "other"]) for d in digests]
        other = [(d, points) for d, points in other if points]
        if other:
            lines.append("选得不一样的局（写第一次不一样时手里有什么）：")
        for d, points in other[:most]:
            p, later = points[0], [x.stage for x in points[1:]]
            best = min(place for _, place in p.routes)
            went = f"他走的预计 {p.went:.2f}" if p.went is not None else "他走的接不上这些装备，或者那时已经来不及"
            lines.append(f"  {d.label}（第 {d.place or '?'}，走 {comp(d.comp)}{f'，{d.settled} 起' if d.settled else ''}）"
                         f"{hand_text(p, snap)}｜选路要 {comp(p.pick)} {dict(p.routes).get(p.pick, best):.2f}，{went}"
                         + (f"；{'、'.join(later)} 也不一样" if later else ""))
        if len(other) > most:
            lines.append(f"  还有 {len(other) - most} 局没列")

    lines += _usual(digests) + _leads(digests)
    groups: dict[str, list[Digest]] = {}
    for d in digests:
        groups.setdefault(d.comp, []).append(d)
    lines.append("最后的阵容：")
    for comp_id, group in sorted(groups.items(), key=lambda kv: -len(kv[1])):
        got = [d.place for d in group if d.place]
        since = Counter(d.settled for d in group if d.settled)
        lines.append(f"  {comp(comp_id)}：{len(group)} 局" + (f"，平均第 {mean(got):.2f}" if got else "")
                     + (f"，{'、'.join(f'{s} 起 {n} 局' if n > 1 else f'{s} 起' for s, n in since.most_common(3))}" if since else "")
                     + _pace(group, snap, planner))
    lines += _starts(digests, snap, planner) + _picked(digests, snap) + _reasons(digests)
    seen, agreed = (sum(d.faces[k] for d in digests) for k in (0, 1))
    if seen:
        lines.append(f"自查：{seen} 回合看到了伤害统计里的英雄，和羁绊栏对得上 {agreed / seen:.0%}")
    bad = [d for d in digests if d.shaky]
    if bad:
        lines.append(f"没看清的地方多、先别拿来下结论的 {len(bad)} 局：" + "、".join(
            f"{d.label}（疑点 {len(d.doubts)} 处，{d.rounds} 回合里 {len(d.unsure)} 回合棋盘没把握）" for d in bad))
    return "\n".join(lines + cut)


def _usual(digests: Sequence[Digest]) -> list[str]:
    """平时的样子：每级中位哪回合升，到每个定阵点手里有什么、最后的阵容走起来了没有。"""
    middle = lambda values: f"{median(got):g}" if (got := [v for v in values if v is not None]) else "?"  # noqa: E731
    rises: dict[int, list[int]] = {}
    for d in digests:
        for level, stage in d.tempo.rises.items():
            rises.setdefault(level, []).append(position(stage))
    out = ["升级（中位数）：" + "、".join(
        f"{stage_at(median_low(when))} 升 {level}" + (f"（{len(when)} 局）" if len(when) < len(digests) else "")
        for level, when in sorted(rises.items()))] if rises else []
    for stage in POINTS:
        got = [(d, p) for d in digests for p in d.points if p.stage == stage]
        if got:
            on = sum(bool(d.settled) and position(d.settled) <= position(stage) for d, _ in got)
            out.append(f"  {stage} {middle(p.level for _, p in got)} 级 {middle(p.gold for _, p in got)} 金 {middle(p.health for _, p in got)} 血，"
                       f"成装 {middle(len(p.stock.built) for _, p in got)} 件、散件 {middle(len(p.stock.parts) for _, p in got)} 件，"
                       f"最后的阵容已经在走的 {on}/{len(got)} 局")
    return out


def _leads(digests: Sequence[Digest]) -> list[str]:
    """定下来以前，只看装备、只看关键牌，最后走的那条有多大机会排进前几条：比碰运气大得多的，才像是跟着它定的。"""
    seen: dict[str, dict[str, list[Lead]]] = {}
    for d in digests:
        for p in d.points:
            if not d.settled or position(p.stage) <= position(d.settled):
                for lead in p.leads:
                    seen.setdefault(lead.name, {}).setdefault(p.stage, []).append(lead)
    if not seen:
        return []
    said = "；".join(f"只看{name} " + "、".join(f"{stage} {mean(x.hit for x in got):.0%}（{len(got)} 局）" for stage, got in sorted(stages.items()))
                    for name, stages in seen.items())
    luck = mean(x.luck for stages in seen.values() for got in stages.values() for x in got)
    return [f"定下来以前，不管强弱，他最后走的能排进前 {SHOWN_ROUTES} 的机会：{said}；碰运气是 {luck:.0%}"]


def _picked(digests: Sequence[Digest], snap: Snapshot) -> list[str]:
    """选海克斯、选装备照不照网站的档位：选了几张里最高档的有几次，随便选大约会有几次。"""
    out = []
    for kind, word in PICKS.items():
        hits, luck, count = 0, 0.0, 0
        for p in (p for d in digests for p in d.picks if p.kind == kind and p.picked):
            ranks = {a: TIERS.index(tier) for a in p.cards if (tier := snap.tier(a)) and tier in TIERS}
            if len(ranks) < 2 or p.picked not in ranks or len(set(ranks.values())) < 2:       # 档位都一样，看不出来
                continue
            best = min(ranks.values())
            count, hits, luck = count + 1, hits + (ranks[p.picked] == best), luck + sum(r == best for r in ranks.values()) / len(ranks)
        if count:
            out.append(f"{word}里档位有高有低的 {count} 次，选了最高档的 {hits} 次（随便选大约 {luck:.0f} 次；档位是 MetaTFT 现在的）")
    return out


def _reasons(digests: Sequence[Digest]) -> list[str]:
    """大变阵、定下来都在什么时候，换之前刚发生了什么。一次可以有好几样。"""
    count = lambda found, word: "，".join(  # noqa: E731
        [f"{name} {n} {word}" for name, n in Counter(name for t in found for name in t.reasons).most_common()]
        + ([f"都没看到 {none} {word}"] if (none := sum(not t.reasons for t in found)) else []))
    turns = [t for d in digests for t in d.turns]
    calm = [t for d in digests for t in d.moves if not t.big and not t.early]
    out = []
    if turns:
        when = Counter(t.stage for t in turns).most_common(4)
        out.append(f"大变阵 {len(turns)} 次：{count(turns, '次')}；回合 " + "、".join(f"{stage} {n} 次" for stage, n in when))
    if turns and calm:
        share = lambda found, name: f"{mean(name in t.reasons for t in found):.0%}"  # noqa: E731
        out.append(f"  和没有大变阵的 {len(calm)} 回合比：" + "，".join(f"{name} {share(turns, name)} 比 {share(calm, name)}" for name in ANYTIME))
    landed = [d.landed for d in digests if d.landed]
    if landed:
        out.append(f"定下来的那回合（{len(landed)} 局）：{count(landed, '局')}")
    return out


def _pace(group: Sequence[Digest], snap: Snapshot, planner: Planner | None) -> str:
    """同一个阵容的几局，中位哪回合升到大搜的等级、一局搜几次。"""
    comp = snap.comp(group[0].comp) if group[0].comp else None
    if comp is None or planner is None or comp.id not in planner.stats:
        return ""
    level = planner.level(comp)
    when = [position(stage) for d in group if (stage := d.tempo.reached(level))]
    out = f"，{'中位 ' if len(when) > 1 else ''}{stage_at(median_low(when))} 升 {level}" if when else ""
    return out + f"，一局搜 {median(d.tempo.rolled for d in group):g} 次"


def _starts(digests: Sequence[Digest], snap: Snapshot, planner: Planner | None) -> list[str]:
    """追三星的阵容，到定阵的回合主 C 手里几张：拿来校准 routes.START。"""
    if planner is None:
        return []
    seen: dict[int, list[int]] = {}
    for d in digests:
        comp = snap.comp(d.comp) if d.comp else None
        if comp is None or d.comp not in planner.stats:
            continue
        carry, start = planner.carry(comp), round_text(LOCK[planner.level(comp)][0])
        point = next((p for p in d.points if p.stage == start), None)
        if carry is not None and carry.cost < 4 and point is not None:
            seen.setdefault(carry.cost, []).append(point.stock.copies.get(carry.unit, 0))
    return [f"追{'二三'[cost - 2]}费的到定阵回合时，主 C 手里中位 {median(n):g} 张（{len(n)} 局；选路按 {START[cost]} 张算）"
            for cost, n in sorted(seen.items())]


# ---- 存成文件 --------------------------------------------------------------------


def to_dict(d: Digest, snap: Snapshot) -> dict[str, Any]:
    comp = lambda i: {"id": i, "name": snap.comp(i).name} if i and snap.comp(i) else None  # noqa: E731
    return {
        "label": d.label, "place": d.place, "comp": comp(d.comp), "hits": d.hits, "size": d.size, "settled": d.settled,
        "first": d.first, "last": d.last, "half": d.half, "old": d.old, "augments": [{"id": a, "name": snap.name(a)} for a in d.augments],
        "turns": [{
            "stage": t.stage, "level": t.level, "gold": t.gold, "health": t.health, "before": comp(t.before), "after": comp(t.after),
            "entered": [snap.name(u) for u in t.entered], "left": [snap.name(u) for u in t.left], "why": why_text(t, snap),
            "reasons": list(t.reasons),
        } for t in d.turns],
        "doubts": list(d.doubts), "unsure": list(d.unsure), "rounds": d.rounds, "faces": list(d.faces),
        "cards": [{"name": snap.name(c.unit), "seen": c.seen, "since": c.since, "bought": c.bought, "first": c.first} for c in d.cards],
        "levels": dict(d.tempo.levels), "rolls": dict(d.tempo.rolls), "richest": list(d.tempo.richest or ()),
        "landed": why_text(d.landed, snap) if d.landed else "",
        "calm": [list(t.reasons) for t in d.moves if not t.big and not t.early],
        "picks": [{"stage": p.stage, "kind": p.kind, "cards": [snap.name(a) for a in p.cards],
                   "picked": snap.name(p.picked) if p.picked else "", "rerolls": p.rerolls} for p in d.picks],
        "points": [{
            "stage": p.stage, "level": p.level, "gold": p.gold, "health": p.health,
            "built": [snap.name(i) for i in p.stock.built], "parts": [snap.name(i) for i in p.stock.parts],
            "copies": {snap.name(u): n for u, n in sorted(p.stock.copies.items(), key=lambda kv: -kv[1])},
            "top": snap.name(p.top) if p.top else None, "like": comp(p.like), "routes": [{"name": snap.comp(i).name, "place": place} for i, place in p.routes],
            "pick": comp(p.pick), "locked": [snap.name(u) for u in p.locked], "sealed": [comp(i) for i in p.sealed], "went": p.went, "verdict": p.verdict, "listed": p.listed,
            "leads": [asdict(x) for x in p.leads],
        } for p in d.points],
    }
