"""一局压成几行，很多局再汇总成一张表（summary.py）。分析大量录像时先看这些，有疑问的回合再去看画面。

每局只留四个定阵点（3-2、3-5、4-2、5-1）：这回合开始时手里有什么装备、几张牌，选路的思路（dev/routes.py）会选哪条，
他最后走了哪条。他最后走的只按装备、只按关键牌各能排第几也写上：不管阵容强弱，
看得出他是跟着装备定的还是跟着牌定的。另外写上名次、哪回合升几级、搜了几次牌、从哪一回合起定下最后的阵容；
每次大变阵和定下来的那回合，从什么换成什么、换之前刚升级、刚选海克斯、刚得到装备还是刚凑够两星；每次三选一没选的是哪几张；
和程序自己查出来的疑点（回合缺了、血量变多……）、哪些回合的棋盘没把握：这些多的局先别拿来下结论。
"""

from __future__ import annotations

import re
from collections import Counter
from dataclasses import asdict, dataclass, replace
from typing import Any, Iterable, Sequence

from tft_helper.data.models import Comp, Unit
from tft_helper.data.snapshot import Snapshot
from tft_helper.dev.follow import follow, same_line
from tft_helper.dev.routes import LOCK, TIE, Advice, Hand, Planner, round_text, strong_comps
from tft_helper.vod.choice import SHOWN_ROUTES, Choice, Lead, choice, leads, pointing
from tft_helper.vod.course import Course, course
from tft_helper.vod.game import MIN_TURN, Game, Round, carousel, likely_comp, position, stage_key
from tft_helper.vod.nudge import Nudge, fields, nudge_text, nudges, used_from
from tft_helper.vod.prep import Prep, arrivals, came, pieces_text, prepare, windfalls
from tft_helper.vod.stock import Stock, stocks
from tft_helper.vod.truth import Check
from tft_helper.vod.truth import text as check_text

POINTS = tuple(round_text(start) for start, _ in LOCK.values())    # 3-2、3-5、4-2、5-1
EARLY = ("2-2", "2-5")        # 有的路二阶段就定了，这时也给选路打两次分：只在汇总里写猜中几成，不列手里有什么
SETTLED = 0.5                 # 场上一半以上是最后那一套的英雄，而且有 LEAST_SHARED 个，就算已经在走它
LEAST_SHARED = 3
MANY_DOUBTS, MANY_UNSURE = 4, 0.3     # 疑点到这么多处、或者棋盘没把握的回合到这么大比例的局，汇总时单独列出来
FIRST_LEVEL = 5               # 从升 5 开始写：前面的都是自动升的
LATEST_FIRST = "3-1"          # 从这回合以后才看到的，算只录到半局：定阵点看不全
BIG_ROLL = 3                  # 一回合搜这么多次以上才单独写出来
UNLOCK_SOON = 2               # 换上来以后这么多回合里解锁了谁，就算这次变阵凑了它的条件
XP_GIFT = 10                  # 一次给这么多经验的海克斯（时间跳跃给 32），一回合升两三级不奇怪
PICKS = {"augment": "三选一", "item": "选装备"}


# ---- 一局 ----------------------------------------------------------------------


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
    choice: Choice | None = None                     # 所有的路按几样东西各打几分，第一条是他最后走的
    guided: int | None = None                        # 他最后走的在不在新选路里：1 就是首选，2 是列出来的别的，0 没列；没比过是 None
    kept: tuple[int, int] = (0, 0)                   # 这回合场上有几个留到了最后、一共几个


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
class Rolls:
    """一回合里花钱搜了几次。"""

    stage: str
    times: int
    level: int | None = None            # 这回合打的时候几级
    gold: int | None = None             # 回合开始时有几块
    left: int | None = None             # 回合结束时剩几块
    health: int | None = None


@dataclass(frozen=True)
class Tempo:
    """升级、搜牌、存钱的节奏。"""

    levels: tuple[tuple[str, int], ...] = ()     # (回合, 这回合升到几级)
    rolls: tuple[Rolls, ...] = ()
    richest: tuple[str, int] | None = None       # 哪回合开始时金币最多、有多少

    @property
    def rolled(self) -> int:
        return sum(r.times for r in self.rolls)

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
    rolls = tuple(Rolls(r.stage, r.rolls, r.level, r.gold_start, r.gold_end, r.health) for r in game.rounds if r.rolls)
    return Tempo(tuple(levels), rolls, max(gold, key=lambda x: x[1], default=None))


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
    stayed: int = 0                     # 留下几个原来的人
    came: tuple[tuple[str, str, int], ...] = ()      # 新上场的各是怎么到手的、在备战席上放了几回合（当场到手的是 0）
    windfall: tuple[str, ...] = ()      # 商店刚自动刷出来、买下的四费五费
    rolled: int = 0                     # 花钱搜了几次
    gear: tuple[float, float] | None = None          # 换了一条路的：手里的装备，原来那条用得上几件、新的那条用得上几件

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
    got = arrivals(game, held)
    for k, r in enumerate(game.rounds):
        if r.board is None:
            continue
        since, until = game.rounds[last].set_at, min(r.set_at, r.t1)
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
            big=r.turn, early=size < MIN_TURN, stayed=len(r.board.units) - len(r.entered),
            came=tuple((u, *how) for u in r.entered if (how := came(got, u, k, since, until))),
            windfall=windfalls(got, snap, since, until),
            rolled=sum(o.kind == "roll" and since < o.t <= until for x in game.rounds[last:k + 1] for o in x.offers),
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
    player: str = ""                    # 谁的录像
    carry: tuple[str, int, int] | None = None     # (主 C, 定下来那回合开始时手里几张, 打完时几张)
    checks: tuple[Check, ...] = ()      # 有 MetaTFT 的记录时，和它比对上几个
    fields: tuple[tuple[str, frozenset[str]], ...] = ()          # 每个推出来了棋盘的回合：场上有谁、激活了哪些羁绊
    nudges: tuple[Nudge, ...] = ()      # 拿到的指着一个羁绊、英雄的海克斯和纹章
    until: str = ""                     # 最后的阵容是哪回合的棋盘：后面还有棋盘、可是什么阵容都不像时才写，那几回合不算变阵
    early: tuple[Point, ...] = ()       # 二阶段的两个点（EARLY），只拿来给选路打分
    prep: Prep | None = None            # 最后那套的人什么时候到手、怎么来的，什么时候开始看得出来
    course: Course | None = None        # 每回合输赢、过渡、大搜、不顺以后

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


def final_comp(game: Game, snap: Snapshot) -> tuple[str, int, tuple[str, ...], int]:
    """(最后的阵容, 对上几个, 场上有谁, 是第几个回合)：从后往前找第一个像某个阵容的棋盘，看装备最后给了谁。
    棋盘没推出来时，用结算页上看到的那几个。都不像时阵容是空的，场上是最后那个棋盘。"""
    boards = [(k, r.board.units) for k, r in enumerate(game.rounds) if r.board]
    end = len(game.rounds) - 1
    if game.rounds[-1].board is None and game.final:
        boards.append((end, game.final))
    for k, units in reversed(boards):
        comp, hits = likely_comp(units, snap, game.carriers)
        if comp:
            return comp, hits, units, k
    return "", 0, boards[-1][1] if boards else (), end


def settled_at(rounds: Sequence[Round], units: Iterable[str]) -> str:
    """从哪一回合起，场上一直有一半以上是这一套的英雄。中间只断一回合的不算换过路。"""
    mine, since, slipped = set(units), "", False
    for r in rounds:
        if r.board and (on := set(r.board.units)):
            if len(mine & on) >= max(LEAST_SHARED, SETTLED * len(on)):
                since, slipped = since or r.stage, False
            elif slipped or not since:
                since, slipped = "", False
            else:
                slipped = True
    return "" if slipped else since


def _carried(game: Game, held: Sequence[Stock], comp: Comp, settled: str, planner: Planner) -> tuple[str, int, int] | None:
    """定下来那回合，主 C 手里从几张变成几张：看得出是先有了主 C 才定，还是先定下来再去找。"""
    k = next((k for k, r in enumerate(game.rounds) if r.stage == settled), None)
    if k is None or comp.id not in planner.stats:
        return None
    carry = planner.carry(comp)
    unit = carry.unit if carry else comp.units[0]             # 主 C 是五费的，不用追，不在关键牌里
    return unit, held[k].copies.get(unit, 0), held[min(k + 1, len(held) - 1)].copies.get(unit, 0)


def digest(game: Game, snap: Snapshot, planner: Planner | None = None, label: str = "", old: str = "") -> Digest:
    comp_id, hits, on_board, at = final_comp(game, snap)
    comp = snap.comp(comp_id) if comp_id else None
    rounds, later = game.rounds[:at + 1], any(r.board for r in game.rounds[at + 1:])       # 赢定以后有人会乱摆着玩：后面的不算变阵
    points, early, held, top, since, before_on = [], [], stocks(game, snap), "", first_seen(game), ()
    in_hand: list[Hand] = []            # 每回合开始时手里有什么
    clues: list[tuple[str, ...]] = []
    pointed = nudges(game, held, snap)
    ended = set(on_board) | (set() if later else set(game.final))
    for k, (r, stock) in enumerate(zip(game.rounds, held)):
        before, top = top, next(iter(r.fought), top)         # 选秀那回合不打，看再前一回合的
        on = r.board.units if r.board else ()
        had, before_on = before_on, on or before_on          # 这回合开始时场上还是上回合那些人
        # 解锁了就会出现在商店里：到这回合还一次都没见过的，当还没解锁
        sealed = frozenset(u for u, unit in snap.units.items() if unit.unlockable and since.get(u, k + 1) > k)
        by_now = [n for n in pointed if position(n.stage) <= position(r.stage)]
        hand = Hand(
            Counter(stock.built), Counter(stock.parts), stock.copies, {}, stage_key(r.stage), sealed, frozenset(had),
            frozenset(p.picked for p in game.picks if p.kind == "augment" and p.picked and position(p.stage) <= position(r.stage)),
            frozenset(t for n in by_now for t in n.toward), frozenset(t for n in by_now if stage_key(n.stage)[0] <= 2 for t in n.toward),
        )
        in_hand.append(hand)
        found = choice(planner, hand, comp) if planner is not None and comp is not None else None
        clues.append(pointing(found, hand.now))
        if r.stage not in (*EARLY, *POINTS):
            continue
        point = Point(r.stage, r.level_start, r.gold_start, r.health, stock, r.comp, top=before, kept=(len(ended & set(on)), len(on)))
        if found is not None:
            point = replace(point, choice=found, leads=leads(found))
        if planner is not None and not old:
            advice = planner.advise(hand)
            locked = tuple(u for u in planner.locked(advice.pick.comp) if u in sealed) if advice.pick else ()
            point = replace(judge(point, advice, comp), locked=locked, sealed=tuple(c.id for c in advice.sealed))
            if comp is not None:
                newer = follow(planner, hand)
                point = replace(point, guided=0 if not any(same_line(x.comp, comp) for x in newer.routes) else 1 if same_line(newer.pick.comp, comp) else 2)
        (points if r.stage in POINTS else early).append(point)
    seen = [r.board for r in game.rounds if r.board and r.board.seen]
    line = {*comp.units, *on_board} if comp else set()       # 加上他自己最后的棋盘：阵容榜隔几小时更新一次，光看榜上的会跟着变
    settled = settled_at(rounds, line) if comp else ""
    turns = moves(game, held, snap)[:sum(r.board is not None for r in rounds)]
    if planner is not None and not old:
        turns = _geared(turns, game, held, in_hand, planner, snap)
    return Digest(
        label, game.place, comp_id, hits, len(on_board) if comp else 0, settled, game.rounds[-1].stage,
        game.augments, tuple(points), turns, tuple(doubts(game, snap)),
        tuple(r.stage for r in game.rounds if _unsure(r)), len(game.rounds), tempo(game),
        (len(seen), sum(b.agrees for b in seen)),
        game.final_board,
        planner is not None and not old and comp is not None and any(same_line(c, comp) for c in ladder(planner)),
        key_cards(game, [c for c in (comp, *(snap.comp(p.pick) for p in points if p.pick)) if c], planner) if planner else (),
        game.rounds[0].stage, game.over, old,
        tuple(Pick(p.stage, p.last, p.picked or "", p.rerolls, p.kind) for p in game.picks), game.last_rank,
        carry=_carried(game, held, comp, settled, planner) if planner and comp else None,
        fields=fields(rounds, snap), nudges=pointed, until=rounds[-1].stage if later else "", early=tuple(early),
        prep=prepare(game, held, snap, line, on_board, clues) if comp else None,
        course=course(game, held, in_hand, on_board, snap, None if old else planner),
    )


def _geared(turns: Sequence[Turn], game: Game, held: Sequence[Stock], in_hand: Sequence[Hand], planner: Planner, snap: Snapshot) -> tuple[Turn, ...]:
    """换了一条路的回合，写上手里的装备（算上这回合得到的）原来那条、新的那条各用得上几件。"""
    order = {r.stage: k for k, r in enumerate(game.rounds)}
    out = []
    for t in turns:
        pair = [snap.comp(i) if i in planner.stats else None for i in (t.before, t.after)]
        if None not in pair and not same_line(*pair):
            k = order[t.stage]
            stock = held[min(k + 1, len(held) - 1)]
            hand = replace(in_hand[k], built=Counter(stock.built), parts=Counter(stock.parts))
            t = replace(t, gear=tuple(round(sum(min(1.0, rate) for _, rate in planner.items(c, hand)), 2) for c in pair))
        out.append(t)
    return tuple(out)


def _unsure(r: Round) -> bool:
    if r.key < (2, 1) or carousel(r.stage):
        return False
    return r.board is None or not r.board.agrees or r.unseen > 0 or len(r.board.doubtful()) >= 2


def doubts(game: Game, snap: Snapshot) -> list[str]:
    """前后对不上的地方。只列回合和原因，画面上再去核对。"""
    out: list[str] = []
    before: Round | None = None
    gift = any(int(n) >= XP_GIFT for a in game.augments if a in snap.augments for n in re.findall(r"(\d+)\s*经验", snap.augments[a].desc))
    for r in game.rounds:
        why = []
        if before is not None:
            missed = _gap(before.stage, r.stage)
            if missed:
                why.append(f"前面缺 {missed} 回合")
            if None not in (before.health, r.health) and r.health > before.health:
                why.append(f"血量从 {before.health} 变成 {r.health}")
            if None not in (before.level, r.level) and r.level > before.level + 1 and not gift:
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
        head += f"，最后是 {comp.name}（{f'{d.until} 的棋盘，后面的什么阵容都不像，' if d.until else ''}{d.size} 个里对上 {d.hits} 个）"
        head += f"，{d.settled} 起就在走" if d.settled else ""
    if d.landed and d.carry:
        head += "（那回合 {} 从 {} 张到 {} 张）".format(snap.short_name(d.carry[0]), *d.carry[1:])
    if d.half:
        head += f"，只录到半局（{d.first} 起）"
    if d.doubts:
        head += f"，疑点 {len(d.doubts)} 处"
    return head + (f"，{len(d.unsure)} 回合棋盘没把握" if d.unsure else "")


def tempo_text(t: Tempo) -> str:
    """节奏一行：哪回合升几级、哪几回合大搜、最多存到多少。"""
    parts = ["、".join(f"{stage} 升 {level}" for stage, level in t.levels)]
    if t.rolls:
        big = "、".join(f"{r.stage} {r.times} 次" for r in t.rolls if r.times >= BIG_ROLL)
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
    if d.nudges:
        lines.append("  指着一个羁绊、英雄的 " + nudge_text(d, snap))
    if tempo_text(d.tempo):
        lines.append("  节奏 " + tempo_text(d.tempo))
    lines += ["  " + point_text(p, d.comp, snap) for p in d.points]
    lines += ["  " + turn_text(t, snap) for t in d.turns]
    if d.landed and not d.landed.big:
        lines.append("  " + turn_text(d.landed, snap, landed=True))
    if d.prep and d.prep.pieces:
        lines.append("  最后那套的人 " + pieces_text(d.prep, snap))
    if d.cards:
        lines.append("  关键牌 " + "；".join(card_text(c, snap) for c in d.cards))
    if d.final:
        lines.append(f"  {'记录里最后的棋盘' if d.checks else '结算页'} " + "、".join(
            snap.short_name(u) + (f" {stars} 星" if stars > 1 else "") + (f"（{'、'.join(map(snap.name, worn))}）" if worn else "")
            for u, stars, worn in d.final))
    if d.doubts:
        lines.append("  疑点 " + "；".join(d.doubts))
    if d.unsure:
        lines.append("  棋盘没把握的回合 " + "、".join(d.unsure))
    if d.checks:
        lines.append("  和 MetaTFT 的记录比 " + check_text(d.checks))
    if d.faces[0]:
        lines.append(f"  自查 {d.faces[0]} 回合看到了伤害统计里的英雄，{d.faces[1]} 回合和羁绊栏对得上")
    return "\n".join(lines)


# ---- 存成文件 --------------------------------------------------------------------


def to_dict(d: Digest, snap: Snapshot) -> dict[str, Any]:
    comp = lambda i: {"id": i, "name": snap.comp(i).name} if i and snap.comp(i) else None  # noqa: E731
    return {
        "label": d.label, "place": d.place, "comp": comp(d.comp), "hits": d.hits, "size": d.size, "settled": d.settled,
        "first": d.first, "last": d.last, "until": d.until, "half": d.half, "old": d.old, "augments": [{"id": a, "name": snap.name(a)} for a in d.augments],
        "turns": [{
            "stage": t.stage, "level": t.level, "gold": t.gold, "health": t.health, "before": comp(t.before), "after": comp(t.after),
            "entered": [snap.name(u) for u in t.entered], "left": [snap.name(u) for u in t.left], "why": why_text(t, snap),
            "reasons": list(t.reasons), "stayed": t.stayed,
        } for t in d.turns],
        "doubts": list(d.doubts), "unsure": list(d.unsure), "rounds": d.rounds, "faces": list(d.faces),
        "checks": [asdict(c) for c in d.checks],
        "cards": [{"name": snap.name(c.unit), "seen": c.seen, "since": c.since, "bought": c.bought, "first": c.first} for c in d.cards],
        "levels": dict(d.tempo.levels), "rolls": [asdict(r) for r in d.tempo.rolls], "richest": list(d.tempo.richest or ()),
        "landed": why_text(d.landed, snap) if d.landed else "",
        "carry": [snap.name(d.carry[0]), *d.carry[1:]] if d.landed and d.carry else None,
        "calm": [list(t.reasons) for t in d.moves if not t.big and not t.early],
        "prep": asdict(d.prep) if d.prep else None,
        "picks": [{"stage": p.stage, "kind": p.kind, "cards": [snap.name(a) for a in p.cards],
                   "picked": snap.name(p.picked) if p.picked else "", "rerolls": p.rerolls} for p in d.picks],
        "nudges": [{"stage": n.stage, "kind": n.kind, "source": snap.name(n.source), "toward": [snap.name(i) for i in n.toward],
                    "used": used_from(d, n)} for n in d.nudges],
        "points": [{
            "stage": p.stage, "level": p.level, "gold": p.gold, "health": p.health,
            "built": [snap.name(i) for i in p.stock.built], "parts": [snap.name(i) for i in p.stock.parts],
            "copies": {snap.name(u): n for u, n in sorted(p.stock.copies.items(), key=lambda kv: -kv[1])},
            "top": snap.name(p.top) if p.top else None, "like": comp(p.like), "routes": [{"name": snap.comp(i).name, "place": place} for i, place in p.routes],
            "pick": comp(p.pick), "locked": [snap.name(u) for u in p.locked], "sealed": [comp(i) for i in p.sealed], "went": p.went, "verdict": p.verdict, "listed": p.listed,
            "leads": [asdict(x) for x in p.leads], "kept": list(p.kept),
        } for p in d.points],
    }
