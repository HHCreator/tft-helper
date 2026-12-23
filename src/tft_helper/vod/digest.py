"""一局压成几行，很多局汇总成一张表。分析大量录像时先看这些，有疑问的回合再去看画面。

每局只留四个定阵点（3-2、3-5、4-2、5-1）：这回合开始时手里有什么装备、几张牌，选路的思路（dev/routes.py）会选哪条，
他最后走了哪条。选得一样的只计数，不一样的才列出来。另外写上名次、哪回合升几级、搜了几次牌、从哪一回合起定下最后的阵容；
每次大变阵从什么换成什么、换之前刚升级、刚选海克斯、刚得到装备还是刚凑够两星；
和程序自己查出来的疑点（回合缺了、血量变多……）、哪些回合的棋盘没把握：这些多的局先别拿来下结论。
"""

from __future__ import annotations

from collections import Counter
from dataclasses import dataclass, field
from statistics import mean, median, median_low
from typing import Any, Iterable, Mapping, Sequence

from tft_helper.data.snapshot import Snapshot
from tft_helper.dev.routes import LOCK, START, TIE, Hand, Planner, round_text
from tft_helper.vod.game import Game, ItemEvent, Round, likely_comp, position, stage_at, stage_key

POINTS = tuple(round_text(start) for start, _ in LOCK.values())    # 3-2、3-5、4-2、5-1
SHOWN_ROUTES = 3
SETTLED = 0.5                 # 场上一半以上是最后那个阵容的英雄，就算已经在走它
MANY_DOUBTS, MANY_UNSURE = 4, 0.3     # 疑点到这么多处、或者棋盘没把握的回合到这么大比例的局，汇总时单独列出来
FIRST_LEVEL = 5               # 从升 5 开始写：前面的都是自动升的
BIG_ROLL = 3                  # 一回合搜这么多次以上才单独写出来
REFORGER = "DA_Reforger"      # 装备重铸器：英雄身上的装备换成别的
REFORGED = 3.0                # 用了重铸器以后这么多秒内得到的，就是换来的


# ---- 每回合开始时手里有什么 ------------------------------------------------------


@dataclass(frozen=True)
class Stock:
    built: tuple[str, ...] = ()          # 合好的装备（装备栏里的和英雄身上的）
    parts: tuple[str, ...] = ()          # 还没合的散件
    copies: Mapping[str, int] = field(default_factory=dict)    # 英雄 → 买过几张；没见他买过、但在场上的算 1 张
    coming: tuple[str, ...] = ()         # 这回合里新得到的装备（拆下来的、重铸换来的不算）


class _Items:
    """装备栏里和英雄身上各有什么，照着“得到、用掉、合成”一件件记。

    画面上看不到装备带在谁身上，只看得到装备栏里少了什么、多了什么，所以要猜两件事：
    先后用掉的两个散件能合成的，算合成了一件；英雄身上有的成装又出现在装备栏里，算拆下来或者卖了英雄，不是又得到一件。"""

    def __init__(self, snap: Snapshot) -> None:
        self.made = {tuple(sorted(i.composition)): i.id for i in snap.items.values() if len(i.composition) == 2}
        self.whole = {i.id for i in snap.items.values() if i.kind in ("craftable", "emblem", "artifact", "radiant")}
        self.single = {i.id for i in snap.items.values() if i.kind == "component"}
        self.bench: Counter[str] = Counter()
        self.worn: list[str] = []         # 英雄身上的成装，后带的在后面
        self.loose: list[str] = []        # 英雄身上还差一半的散件
        self.coming: list[str] = []       # 新得到的
        self._reforged = float("-inf")

    @property
    def built(self) -> list[str]:
        return [i for i in self.bench.elements() if i in self.whole] + self.worn

    @property
    def parts(self) -> list[str]:
        return [i for i in self.bench.elements() if i in self.single] + self.loose

    def add(self, e: ItemEvent, together: int) -> None:
        """together：同一时间一共得到几件。"""
        if e.kind == "gain":
            self._gain(e, together)
            return
        for item in e.parts if e.kind == "craft" else (e.item,):
            self.bench[item] = max(0, self.bench[item] - 1)
        if e.item == REFORGER:
            self._reforged = e.t
        elif e.kept:
            self.bench[e.item] += 1
        elif e.kind == "craft" or e.item in self.whole:
            self.worn.append(e.item)
        elif e.item in self.single:
            pair = next((p for p in self.loose if tuple(sorted((p, e.item))) in self.made), None)
            if pair is None:
                self.loose.append(e.item)
            else:
                self.loose.remove(pair)
                self.worn.append(self.made[tuple(sorted((pair, e.item)))])

    def _gain(self, e: ItemEvent, together: int) -> None:
        self.bench[e.item] += 1
        held = self.worn if e.item in self.whole else self.loose
        if 0 <= e.t - self._reforged <= REFORGED and held:
            held.pop()                    # 重铸出来的，换掉了原来那件
        elif e.item in held and (held is self.worn or together > 1):
            held.remove(e.item)
        else:
            self.coming.append(e.item)


def stocks(game: Game, snap: Snapshot) -> list[Stock]:
    """每回合开始时的家底。"""
    items = _Items(snap)
    copies: Counter[str] = Counter()
    out: list[Stock] = []
    board: tuple[str, ...] = ()
    for r in game.rounds:
        seen = {u: max(copies[u], 1) for u in {*copies, *board}}
        built, parts, items.coming = tuple(sorted(items.built)), tuple(sorted(items.parts)), []
        gained = Counter(e.t for e in r.items if e.kind == "gain")
        for e in r.items:
            items.add(e, gained[e.t])
        out.append(Stock(built, parts, seen, tuple(items.coming)))
        copies.update(e.unit for e in r.bought)
        board = r.board.units if r.board else board
    return out


# ---- 一局 ----------------------------------------------------------------------


@dataclass(frozen=True)
class Point:
    """一个定阵点：这回合开始时手里有什么，选路的思路会怎么选。"""

    stage: str
    level: int | None
    gold: int | None
    health: int | None
    stock: Stock
    like: str                                        # 这时棋盘最像哪个阵容（id）
    routes: tuple[tuple[str, float], ...] = ()       # 选路排的前几条：(阵容, 预计名次)
    pick: str = ""                                   # 选路的首选
    went: float | None = None                        # 他最后走的阵容在选路里的预计名次；接不上装备时没有

    def verdict(self, final: str) -> str:
        """same 选得一样，near 差不多一样好，other 不一样；没法比时是空。"""
        if not self.pick or not final:
            return ""
        if self.pick == final:
            return "same"
        best = min(place for _, place in self.routes)
        return "near" if self.went is not None and self.went <= best + TIE else "other"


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
    """一次大变阵：从什么换成什么，换之前刚发生了什么（这回合和上一回合里）。"""

    stage: str
    level: int | None
    gold: int | None
    health: int | None
    before: str                         # 换之前最像哪个阵容（id），没成型是空
    after: str
    entered: tuple[str, ...]
    left: tuple[str, ...]
    leveled: bool                       # 这回合升级了
    augments: tuple[str, ...]           # 刚选的海克斯
    items: tuple[str, ...]              # 刚得到的装备
    ready: tuple[str, ...]              # 新上场的里面已经够两星的

    @property
    def reasons(self) -> tuple[str, ...]:
        """换之前刚发生的事，汇总时计数用。"""
        found = (("升级", self.leveled), ("刚选完海克斯", self.augments), ("刚得到装备", self.items), ("新上场的够两星", self.ready))
        return tuple(name for name, yes in found if yes)


def big_turns(game: Game, held: Sequence[Stock]) -> tuple[Turn, ...]:
    out = []
    like = ""                 # 上一个推出来的棋盘最像哪个阵容
    for k, r in enumerate(game.rounds):
        if r.turn:
            recent = {x.stage for x in game.rounds[max(0, k - 1):k + 1]}
            copies = held[k + 1].copies if k + 1 < len(held) else held[k].copies
            out.append(Turn(
                r.stage, r.level, r.gold_start, r.health, like, r.comp, r.entered, r.left,
                leveled=k > 0 and None not in (r.level, game.rounds[k - 1].level) and r.level > game.rounds[k - 1].level,
                augments=tuple(p.picked for p in game.picks if p.kind == "augment" and p.picked and p.stage in recent),
                items=tuple(i for s in held[max(0, k - 1):k + 1] for i in s.coming),
                ready=tuple(u for u in r.entered if copies.get(u, 0) >= 3),
            ))
        if r.board is not None:
            like = r.comp
    return tuple(out)


@dataclass(frozen=True)
class Digest:
    label: str
    place: int | None                   # 最后第几
    comp: str                           # 最后的阵容（MetaTFT 的 id）
    hits: int                           # 最后场上几个英雄是它的
    size: int
    settled: str                        # 从哪一回合起一直在走它
    last: str                           # 最后一回合
    augments: tuple[str, ...]
    points: tuple[Point, ...]
    turns: tuple[Turn, ...]             # 每次大变阵
    doubts: tuple[str, ...]             # 前后对不上的地方：“回合 原因”
    unsure: tuple[str, ...]             # 棋盘没推出来、没推全、或者有两个以上英雄拿不准的回合
    rounds: int                         # 一共几回合
    tempo: Tempo = Tempo()

    @property
    def shaky(self) -> bool:
        return len(self.doubts) >= MANY_DOUBTS or len(self.unsure) >= MANY_UNSURE * self.rounds


def final_comp(game: Game, snap: Snapshot) -> tuple[str, int, int]:
    """(最后的阵容, 对上几个, 场上几个)：从后往前找第一个像某个阵容的棋盘。棋盘没推出来时，用结算页上看到的那几个。"""
    boards = [r.board.units for r in reversed(game.rounds) if r.board]
    if game.rounds[-1].board is None and game.final:
        boards.insert(0, game.final)
    for units in boards:
        comp, hits = likely_comp(units, snap)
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


def digest(game: Game, snap: Snapshot, planner: Planner | None = None, label: str = "") -> Digest:
    comp_id, hits, size = final_comp(game, snap)
    comp = snap.comp(comp_id) if comp_id else None
    points, held = [], stocks(game, snap)
    for r, stock in zip(game.rounds, held):
        if r.stage not in POINTS:
            continue
        routes: tuple[tuple[str, float], ...] = ()
        pick, went = "", None
        if planner is not None:
            advice = planner.advise(Hand(Counter(stock.built), Counter(stock.parts), stock.copies, {}, stage_key(r.stage)))
            routes = tuple((x.comp.id, round(x.place, 2)) for x in advice.routes[:SHOWN_ROUTES])
            pick = advice.pick.comp.id if advice.pick else ""
            went = next((round(x.place, 2) for x in advice.routes if x.comp.id == comp_id), None)
        points.append(Point(r.stage, r.level, r.gold_start, r.health, stock, r.comp, routes, pick, went))
    return Digest(
        label, game.place or game.last_rank, comp_id, hits, size, settled_at(game.rounds, comp.units) if comp else "",
        game.rounds[-1].stage,
        game.augments, tuple(points), big_turns(game, held), tuple(doubts(game)),
        tuple(r.stage for r in game.rounds if _unsure(r)), len(game.rounds), tempo(game),
    )


def _unsure(r: Round) -> bool:
    return r.key >= (2, 1) and (r.board is None or r.unseen > 0 or len(r.board.doubtful()) >= 2)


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
    """定阵点那回合开始时手里有什么：等级、金币、血量、装备、三张以上的牌。"""
    items = "、".join(snap.name(i) for i in p.stock.built) or "没有成装"
    if p.stock.parts:
        items += "，散件 " + "、".join(snap.name(i) for i in p.stock.parts)
    many = sorted(((n, u) for u, n in p.stock.copies.items() if n >= 3), key=lambda x: (-x[0], x[1]))[:names]
    hand = "、".join(f"{snap.short_name(u)} {n}" for n, u in many)
    head = f"{p.stage} {p.level or '?'} 级 {'?' if p.gold is None else p.gold} 金 {'?' if p.health is None else p.health} 血"
    return f"{head}｜{items}" + (f"｜{hand}" if hand else "")


def point_text(p: Point, final: str, snap: Snapshot) -> str:
    """一个定阵点一行。"""
    text = hand_text(p, snap)
    comp = lambda i: snap.comp(i).name if snap.comp(i) else "?"  # noqa: E731
    if p.like and p.like != final:
        text += f"｜这时场上像 {comp(p.like)}"
    if not p.pick:
        return text + "｜选路：装备还定不了方向"
    routes = "、".join(f"{comp(i)} {place:.2f}" for i, place in p.routes)
    verdict = {"same": "和他一样", "near": "他走的差不多一样好", "other": "和他不一样"}.get(p.verdict(final), "")
    went = f"（他走的预计 {p.went:.2f}）" if p.went is not None and p.verdict(final) != "same" else ""
    return f"{text}｜选路首选 {comp(p.pick)}：{routes}｜{verdict}{went}"


def line(d: Digest, snap: Snapshot) -> str:
    """一局一行。"""
    comp = snap.comp(d.comp) if d.comp else None
    head = f"{d.label}：{f'第 {d.place}' if d.place else '没看到名次'}，到 {d.last}"
    if comp:
        head += f"，最后是 {comp.name}（{d.size} 个里对上 {d.hits} 个）" + (f"，{d.settled} 起就在走" if d.settled else "")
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
    parts = [f"升 {t.level}"] if t.leveled else []
    if t.augments:
        parts.append("选了 " + "、".join(map(snap.name, t.augments)))
    if t.items:
        parts.append("得到 " + "、".join(map(snap.name, t.items)))
    if t.ready:
        parts.append("、".join(map(snap.short_name, t.ready)) + " 够两星")
    return "，".join(parts)


def turn_text(t: Turn, snap: Snapshot) -> str:
    """一次大变阵一行。"""
    comp = lambda i: snap.comp(i).name if i and snap.comp(i) else "没成型"  # noqa: E731
    kind = comp(t.after) if t.before == t.after else f"{comp(t.before)} → {comp(t.after)}"
    moves = "，".join(f"{word} {'、'.join(map(snap.short_name, who))}" for word, who in (("上", t.entered), ("下", t.left)) if who)
    return (f"{t.stage} 大变阵 {kind}（{t.level or '?'} 级 {'?' if t.gold is None else t.gold} 金 {'?' if t.health is None else t.health} 血）"
            f"{moves}｜{why_text(t, snap) or '前后没看到升级、海克斯、装备或者两星'}")


def text(d: Digest, snap: Snapshot) -> str:
    """一局几行。"""
    lines = [line(d, snap)]
    if d.augments:
        lines.append("  海克斯 " + "、".join(snap.name(a) for a in d.augments))
    if tempo_text(d.tempo):
        lines.append("  节奏 " + tempo_text(d.tempo))
    lines += ["  " + point_text(p, d.comp, snap) for p in d.points]
    lines += ["  " + turn_text(t, snap) for t in d.turns]
    if d.doubts:
        lines.append("  疑点 " + "；".join(d.doubts))
    if d.unsure:
        lines.append("  棋盘没把握的回合 " + "、".join(d.unsure))
    return "\n".join(lines)


# ---- 很多局 --------------------------------------------------------------------


def summary(digests: Sequence[Digest], snap: Snapshot, planner: Planner | None = None, *, most: int = 30) -> str:
    """很多局压成一张小表：名次、选得一样不一样、不一样的逐条列出、最后都是什么阵容、几张起步。"""
    if not digests:
        return "还没有认过的局。"
    comp = lambda i: snap.comp(i).name if i and snap.comp(i) else "没对上阵容"  # noqa: E731
    places = [d.place for d in digests if d.place]
    lines = [f"{len(digests)} 局" + (f"，平均第 {mean(places):.2f}" if places else "")]

    found = [(d, p, p.verdict(d.comp)) for d in digests for p in d.points]
    judged = [x for x in found if x[2]]
    if judged:
        count = Counter(v for _, _, v in judged)
        lines[0] += f"。定阵点 {len(judged)} 个：和选路一样 {count['same']}，差不多 {count['near']}，不一样 {count['other']}"
        for verdict, words in (("same", "选得一样的"), ("other", "选得不一样的")):
            got = [d.place for d, _, v in judged if v == verdict and d.place]
            if got:
                lines.append(f"  {words}定阵点，最后平均第 {mean(got):.2f}（{len(got)} 个）")
        other = [(d, [p for p in d.points if p.verdict(d.comp) == "other"]) for d in digests]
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
    lines += _starts(digests, snap, planner) + _reasons(digests)
    bad = [d for d in digests if d.shaky]
    if bad:
        lines.append(f"没看清的地方多、先别拿来下结论的 {len(bad)} 局：" + "、".join(
            f"{d.label}（疑点 {len(d.doubts)} 处，{d.rounds} 回合里 {len(d.unsure)} 回合棋盘没把握）" for d in bad))
    return "\n".join(lines)


def _reasons(digests: Sequence[Digest]) -> list[str]:
    """大变阵都在什么时候、换之前刚发生了什么。一次可以有好几样。"""
    turns = [t for d in digests for t in d.turns]
    if not turns:
        return []
    why = Counter(name for t in turns for name in t.reasons)
    none = sum(not t.reasons for t in turns)
    when = Counter(t.stage for t in turns).most_common(4)
    return [f"大变阵 {len(turns)} 次：" + "，".join([f"{name} {n} 次" for name, n in why.most_common()] + ([f"都没看到 {none} 次"] if none else []))
            + "；回合 " + "、".join(f"{stage} {n} 次" for stage, n in when)]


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
        "last": d.last, "augments": [{"id": a, "name": snap.name(a)} for a in d.augments],
        "turns": [{
            "stage": t.stage, "level": t.level, "gold": t.gold, "health": t.health, "before": comp(t.before), "after": comp(t.after),
            "entered": [snap.name(u) for u in t.entered], "left": [snap.name(u) for u in t.left], "why": why_text(t, snap),
            "reasons": list(t.reasons),
        } for t in d.turns],
        "doubts": list(d.doubts), "unsure": list(d.unsure), "rounds": d.rounds,
        "levels": dict(d.tempo.levels), "rolls": dict(d.tempo.rolls), "richest": list(d.tempo.richest or ()),
        "points": [{
            "stage": p.stage, "level": p.level, "gold": p.gold, "health": p.health,
            "built": [snap.name(i) for i in p.stock.built], "parts": [snap.name(i) for i in p.stock.parts],
            "copies": {snap.name(u): n for u, n in sorted(p.stock.copies.items(), key=lambda kv: -kv[1])},
            "like": comp(p.like), "routes": [{"name": snap.comp(i).name, "place": place} for i, place in p.routes],
            "pick": comp(p.pick), "went": p.went, "verdict": p.verdict(d.comp),
        } for p in d.points],
    }
