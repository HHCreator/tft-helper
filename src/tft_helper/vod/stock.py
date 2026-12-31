"""每回合开始时手里有什么：合好的装备、还没合的散件、各有几张牌。

装备：画面上看不到装备带在谁身上，只看得到装备栏里少了什么、多了什么。看到证据就算合成：

- 两个散件在同一眼里从装备栏里没了（game.ItemEvent 的 craft）；
- 成装从英雄身上回到装备栏（卖了英雄，或者用了拆卸器），它的两个散件以前都带上去了；
- 结算页上写着最后有哪些成装。

后两种是事后才知道的，算在后一个散件带上去的那一刻合成。还没有证据的，一个英雄身上最多一个散件，再带一个就合成了，
所以 TOGETHER 秒里先后带上去的两个散件先猜是合成了；隔得更久的多半在两个英雄身上，还算散件。
猜错了的，成装的散件不够的时候、刚卖了英雄（或者用了拆卸器）散件自己回到装备栏的时候看得出来，再拆开；
拆开以后，那件成装几秒里自己又露面了，就是拆错了，再装回去：回来的那个散件是新得到的。
"""

from __future__ import annotations

import math
from collections import Counter
from dataclasses import dataclass, field
from itertools import combinations, groupby
from typing import Iterable, Mapping, Sequence

from tft_helper.data.snapshot import Snapshot
from tft_helper.vod.game import STAGE_LAG, Game, ItemEvent, Round, Sale, stage_key

REFORGER, REMOVER = "reforger", "remover"
TOOL_TIME = 3.0               # 用了重铸器、拆卸器以后这么多秒内回到装备栏的，就是换来的、拆下来的
TOGETHER = 6.0                # 这么多秒里先后带上去的两个散件，猜是带到同一个英雄身上合成了
FREED = 2.0                   # 卖了英雄前后这么多秒里回到装备栏的，才是他身上的：单独多出来的散件多半是新得到的，猜好的合成不拆
AGAIN = 8.0                   # 刚拆开的成装，这么多秒里自己又露面，就是拆错了
REMADE = 30.0                 # 重铸器用掉这么多秒以后才来的成装，不是它换来的（换来的是散件，后来才合成的除外）
WHOLE = ("craftable", "emblem", "artifact", "radiant")
KEPT = 2                      # 没看出他卖了，但是过了这么多回合没上场、没再买，以后也一直没有的，也当卖了


@dataclass(frozen=True)
class Stock:
    built: tuple[str, ...] = ()          # 合好的装备（装备栏里的和英雄身上的）
    parts: tuple[str, ...] = ()          # 还没合的散件（同上）
    copies: Mapping[str, int] = field(default_factory=dict)    # 英雄 → 手里几张：买过的，再照看到的星级改；没见他买过、但在场上的算 1 张；多半卖了的不算
    coming: tuple[str, ...] = ()         # 上回合棋盘定下来以后、这回合定下来以前新得到的装备（拆下来的、合成的、重铸换来的不算）


@dataclass
class _Piece:
    """一件装备或者一个散件。"""

    item: str
    t0: float                    # 什么时候有的
    t1: float = math.inf         # 什么时候没了：合成了别的，或者重铸掉了
    worn: float | None = None    # 什么时候带到英雄身上的；在装备栏里是 None
    new: bool = True             # 新得到的
    guess: tuple[_Piece, ...] = ()        # 猜它是这两个散件合成的，没看到证据


class Ledger:
    """照着装备栏的变化一件件记。pieces 里是出现过的每一件，各有从什么时候到什么时候。"""

    def __init__(self, snap: Snapshot, together: float = TOGETHER, sold: Sequence[float] = ()) -> None:
        self.together, self.sold = together, sold        # sold：什么时候卖过英雄（金币自己多了）
        self.recipe = {i.id: tuple(i.composition) for i in snap.items.values() if len(i.composition) == 2}
        self.made = {tuple(sorted(parts)): item for item, parts in self.recipe.items()}
        self.pick = {item: snap.item_stats[item].pick if item in snap.item_stats else 0.0 for item in self.recipe}
        self.whole = {i.id for i in snap.items.values() if i.kind in WHOLE}
        self.single = {i.id for i in snap.items.values() if i.kind == "component"}
        self.pieces: list[_Piece] = []
        self._used = {REFORGER: -math.inf, REMOVER: -math.inf}
        self._waiting = False              # 用了重铸器，还没见到换来的是什么
        self._carousel = ""                # 选秀拿的那件已经见过了：哪个阶段的
        self._reforged: list[tuple[_Piece, float]] = []     # 重铸出来的，和重铸的时间
        self._undone: list[tuple[_Piece, _Piece, float]] = []         # 因为散件自己回来拆开的：(成装, 回来的那个散件, 什么时候)

    # ---- 一次变化 ----

    def change(self, t: float, events: Sequence[ItemEvent], stage: str) -> None:
        """同一时刻装备栏里的变化。"""
        fresh = []                         # 这一眼里带上去的散件：先互相配，再和前面几秒里带上去的配
        for e in events:
            if e.kind == "craft":
                for part in e.parts:
                    self._bench(part, t).t1 = t
                self.pieces.append(_Piece(e.item, t, worn=None if e.kept else t, new=False))
            elif e.kind == "turn":
                self._bench(e.parts[0], t).t1 = t
                self.pieces.append(_Piece(e.item, t, new=False))
            elif e.kind == "use":
                piece = self._bench(e.item, t)
                if e.item in self.whole or e.item in self.single:
                    piece.worn = t
                    fresh.append(piece)
                else:                      # 重铸器、拆卸器、英雄合约：用掉就没了
                    piece.t1 = t
                    if _tool(e.item):
                        self._used[_tool(e.item)] = t
                        self._waiting |= _tool(e.item) == REFORGER
        for piece in fresh:
            if piece.t1 == math.inf:
                self._join(piece)
        gained = [e.item for e in events if e.kind == "gain"]
        whole = [i for i in gained if i in self.whole]
        unknown = len(whole)
        for item in [i for i in whole if self._take_off(i, t) or self._redo(i, t)]:
            whole.remove(item)
        self._formed(whole, t)
        sold = len(whole) < unknown        # 有成装从英雄身上回来了：同时回来的散件也是
        for item in whole:
            self._new(item, t)
        remade = t - self._used[REFORGER] <= TOOL_TIME          # 刚重铸过：多出来的散件是换来的，不是拿回来的
        for item in gained:
            if item in self.whole:
                continue
            if item not in self.single or remade or not (sold or self._back(t, stage, len(gained))) or not self._take_off(item, t, sold or self._freed(t)):
                self._new(item, t)

    def _bench(self, item: str, t: float) -> _Piece:
        """装备栏里的这一件。没见它来过的（那几秒没看清）就当刚有。"""
        found = next((p for p in self.pieces if p.item == item and p.worn is None and p.t1 == math.inf), None)
        if found is None:
            found = _Piece(item, t, new=False)
            self.pieces.append(found)
        return found

    def _worn(self, item: str) -> list[_Piece]:
        """英雄身上的这种装备，早带上的在前。"""
        return sorted((p for p in self.pieces if p.item == item and p.worn is not None and p.t1 == math.inf), key=lambda p: p.worn)

    def _join(self, piece: _Piece) -> None:
        """刚带上去的散件，和前面几秒里带上去的那个合成了什么。先看挨得最近的；一样近的，看平时合得多的。"""
        near = [p for p in self.pieces if p is not piece and p.item in self.single and p.worn is not None and p.t1 == math.inf
                and piece.worn - p.worn <= self.together and tuple(sorted((p.item, piece.item))) in self.made]
        if piece.item in self.single and near:
            other = max(near, key=lambda p: (p.worn, self.pick[self._with(p, piece)]))
            other.t1 = piece.t1 = piece.worn
            self.pieces.append(_Piece(self._with(other, piece), piece.worn, worn=piece.worn, new=False, guess=(other, piece)))

    def _with(self, a: _Piece, b: _Piece) -> str:
        """这两个散件合出来是什么。"""
        return self.made[tuple(sorted((a.item, b.item)))]

    def _part(self, whole: _Piece) -> None:
        """猜错了：它没合成过，两个散件还在。"""
        whole.t1 = whole.t0
        for part in whole.guess:
            part.t1 = math.inf

    def _guessed(self, item: str) -> list[_Piece]:
        """猜出来的成装里，用着这种散件的，晚合的在后。"""
        return sorted((p for p in self.pieces if p.guess and p.worn is not None and p.t1 == math.inf and any(x.item == item for x in p.guess)), key=lambda p: p.worn)

    def _freed(self, t: float) -> bool:
        """刚卖了英雄，或者刚用了拆卸器：英雄身上的装备这时才会回到装备栏。"""
        return t - self._used[REMOVER] <= TOOL_TIME or any(abs(t - s) <= FREED for s in self.sold)

    def _take_off(self, item: str, t: float, freed: bool = False) -> bool:
        """英雄身上的这一件回到装备栏了。身上没有的是 False。freed：真有英雄身上的装备回来，猜成合成了的散件也算数。"""
        if freed and not self._worn(item) and self._guessed(item):          # 散件自己回来了：没合成，还是散件
            whole = self._guessed(item)[-1]
            self._part(whole)
            self._undone.append((whole, self._worn(item)[-1], t))
        worn = self._worn(item)
        if worn:
            worn[-1].worn, worn[-1].guess = None, ()
        return bool(worn)

    def _redo(self, item: str, t: float) -> bool:
        """刚拆开的这件成装自己露面了：拆错了，装回去。那时回来的散件是新得到的，后来拿它做了什么照旧。"""
        found = next((x for x in reversed(self._undone) if x[0].item == item and t - x[2] <= AGAIN), None)
        if found is None:
            return False
        whole, part, when = found
        other = next(p for p in whole.guess if p is not part)
        if other.t1 < math.inf:            # 另一个散件后来又合了别的
            return False
        self._undone.remove(found)
        fresh = _Piece(part.item, when, part.t1, part.worn)
        for piece in self.pieces:
            if piece is not whole:
                piece.guess = tuple(fresh if p is part else p for p in piece.guess)
        self.pieces.append(fresh)
        part.worn = whole.t0
        part.t1 = other.t1 = whole.t0
        whole.t1, whole.worn, whole.guess = math.inf, None, ()
        return True

    def _formed(self, items: list[str], t: float | None) -> None:
        """这些成装是英雄身上的散件合成的：从 items 里去掉说得通的。t 是回到装备栏的时间，还在英雄身上是 None。

        几件一起回来时，两个散件哪件先凑齐，就先认哪件。"""
        while items:
            found = [(bool(way[1]), max(p.worn for p in way[0]), item, way) for item in dict.fromkeys(items) if (way := self._pair(item))]
            if not found:
                return
            _, since, item, (pair, wrong) = min(found, key=lambda x: x[:2])
            for whole in wrong:
                self._part(whole)
            for part in pair:
                part.t1 = since
            self.pieces.append(_Piece(item, since, worn=since if t is None else None, new=False))
            items.remove(item)

    def _pair(self, item: str) -> tuple[list[_Piece], list[_Piece]] | None:
        """英雄身上能合成它的两个散件，和为了凑出它们要拆开的、猜错了的成装。"""
        pair: list[_Piece] = []
        wrong: list[_Piece] = []
        for part, n in Counter(self.recipe.get(item, ())).items():
            found = self._worn(part)[:n]
            for whole in self._guessed(part):
                if len(found) < n and whole not in wrong:
                    wrong.append(whole)
                    found.append(next(x for x in whole.guess if x.item == part))
            if len(found) < n:
                return None
            pair += found
        return (pair, wrong) if pair else None

    def _new(self, item: str, t: float) -> None:
        when = self._used[REFORGER]
        piece, waited = _Piece(item, t), item in self.recipe and self._waiting
        part = waited and self._remade_part(item, when)
        if part or waited and t - when <= REMADE:
            # 用过重铸器、又不是英雄身上的散件合得出来的成装：多半就是重铸来的
            piece.t0, piece.new, self._waiting = when, False, False
            if not part:
                self._reforged.append((piece, when))
        elif item in self.single and t - when <= TOOL_TIME:
            piece.new = self._waiting = False
            turned = self._just_worn(when)
            if turned:
                self._turn_in(turned[-1], when)
            else:
                self._reforged.append((piece, when))
        self.pieces.append(piece)

    def _just_worn(self, when: float) -> list[_Piece]:
        """when 那一刻前后从装备栏里没了的散件，其中一件是拿去重铸的，时间越近的越靠后。刚猜成合成了别的，也可能是它。"""
        guessed = {id(part) for whole in self.pieces if whole.guess and whole.t1 == math.inf for part in whole.guess}
        near = [p for p in self.pieces if p.item in self.single and p.worn is not None and abs(p.worn - when) <= TOOL_TIME and (p.t1 == math.inf or id(p) in guessed)]
        return sorted(near, key=lambda p: (-abs(p.worn - when), p.worn))

    def _turn_in(self, piece: _Piece, when: float) -> None:
        """它拿去重铸了。"""
        for whole in [w for w in self.pieces if w.t1 == math.inf and any(part is piece for part in w.guess)]:
            self._part(whole)
        piece.t1 = when

    def _remade_part(self, item: str, when: float) -> bool:
        """重铸的是一个散件，正好换来合 item 缺的那一个，另一个早就带在英雄身上了。"""
        for have in self.recipe[item]:
            other = self._worn(have)[:1]
            turned = [p for p in self._just_worn(when) if p not in other]
            if other and turned:
                other[0].t1 = max(when, other[0].worn)
                self._turn_in(turned[-1], when)
                return True
        return False

    def _back(self, t: float, stage: str, together: int) -> bool:
        """装备栏里多了一个散件，英雄身上也有同样的：是拿回来的，还是又得到一个？together：同时多了几件。"""
        if t - max(self._used.values()) <= TOOL_TIME:
            return True
        a, b = stage_key(stage)
        if a == 1 or b in (7, 1):              # 野怪掉的，没捡完的下回合开头才捡
            return False
        if b in (4, 5) and self._carousel != str(a):      # 选秀拿的，这阶段的还没见过
            return together > 1
        return True

    def see(self, stage: str, item: str) -> None:
        """选秀拿的那件见过了，后面再多出来的就是拿回来的。"""
        a, b = stage_key(stage)
        if b in (4, 5) and item in self.single | self.whole:
            self._carousel = str(a)

    # ---- 打完了 ----

    def finish(self, final: Iterable[str]) -> None:
        """final：结算页上看到的成装。"""
        final = [i for i in final if i in self.whole]
        alive = Counter(p.item for p in self.pieces if p.t1 == math.inf)
        if final:                          # 猜出来的、结算页上又没有的，不是合成了；有的就不用再猜了
            more = alive - Counter(final)
            for whole in reversed([p for p in self.pieces if p.guess and p.t1 == math.inf]):
                if more[whole.item] > 0:
                    more[whole.item] -= 1
                    self._part(whole)
                whole.guess = ()
        self._formed(list((Counter(final) - alive).elements()), None)
        for piece, when in self._reforged:
            for lost in self._source(piece, when, final):
                lost.t1 = when

    def _source(self, piece: _Piece, when: float, final: Sequence[str]) -> list[_Piece]:
        """piece 是 when 那一刻拿哪件重铸出来的：那时带着、后来再没下落的成装；没有的话，就是没见它合起来的两个散件。散件是散件换来的。"""
        def worn(kinds: Iterable[str]) -> list[_Piece]:
            return sorted((p for p in self.pieces if p.item in kinds and p is not piece and p.t1 == math.inf
                           and p.worn is not None and p.worn <= when), key=lambda p: -p.worn)

        if piece.item in self.single:
            return worn(self.single)[:1]
        alive, end = Counter(p.item for p in self.pieces if p.t1 == math.inf), Counter(final)
        whole = [p for p in worn(self.recipe) if not final or alive[p.item] > end[p.item]]
        return whole[:1] or worn(self.single)[:2]

    def held(self, t: float) -> tuple[tuple[str, ...], tuple[str, ...]]:
        """t 那一刻的 (成装, 散件)。"""
        now = [p.item for p in self.pieces if p.t0 < t <= p.t1]
        return tuple(sorted(i for i in now if i in self.whole)), tuple(sorted(i for i in now if i in self.single))


def _tool(ident: str) -> str:
    """是不是重铸器、拆卸器（每个赛季编号不太一样）。"""
    plain = ident.lower()
    return REFORGER if "reforger" in plain else REMOVER if "remover" in plain else ""


def stocks(game: Game, snap: Snapshot, kept: int = KEPT, together: float = TOGETHER) -> list[Stock]:
    """每回合开始时的家底。kept 见 hands()，together 见 TOGETHER。"""
    ledger = Ledger(snap, together, [sale.t for r in game.rounds for sale in r.sales if not sale.early])
    for r in game.rounds:
        for t, events in groupby(r.items, key=lambda e: e.t):
            events = list(events)
            before = len(ledger.pieces)
            ledger.change(t, events, r.stage)
            for piece in ledger.pieces[before:]:
                if piece.new:
                    ledger.see(r.stage, piece.item)
    ledger.finish(game.final_items)

    out: list[Stock] = []
    since = -math.inf
    for r, copies in zip(game.rounds, hands(game, snap, kept)[0]):
        until = min(r.set_at, r.t1)
        coming = tuple(p.item for p in ledger.pieces if p.new and since <= p.t0 < until and p.item in ledger.whole | ledger.single)
        out.append(Stock(*ledger.held(r.t0 + STAGE_LAG), copies, coming))         # 选秀拿的，回合刚开始那一下才到装备栏
        since = until
    return out


# ---- 手里几张牌 ----------------------------------------------------------------


def sale_value(cost: int, stars: int) -> int:
    """卖掉能拿几块：一费的两星卖 3 块，别的两星、三星比买的时候少 1 块。"""
    return cost * 3 ** (stars - 1) - (stars > 1 and cost > 1)


def hands(game: Game, snap: Snapshot, kept: int = KEPT) -> tuple[list[dict[str, int]], list[tuple[Sale, tuple[tuple[str, int], ...]]]]:
    """(每回合开始时手里各有几张, 每次卖的多半是谁)：买了加，卖了减，再照看到的星级改。

    野怪掉的、选秀拿的看不到，在场上才知道有。看得到金币变多了多少，看不到卖的是谁：按卖的价钱对，先猜这回合从场上下来的、
    以后再没上过场也没再买的。kept：没看出他卖了的，过几回合没上场、没再买就当卖了。"""
    rounds = game.rounds
    active = [{*(r.board.units if r.board else ()), *r.fought, *(e.unit for e in r.bought)} for r in rounds]
    last = {u: k for k, units in enumerate(active) for u in units}            # 最后一次上场或者买它是第几回合
    copies: Counter[str] = Counter()
    out: list[dict[str, int]] = []
    sold: list[tuple[Sale, tuple[tuple[str, int], ...]]] = []
    board: tuple[str, ...] = ()
    for k, r in enumerate(rounds):
        held = {}
        for u in dict.fromkeys((*copies, *board)):
            if last[u] >= k - kept and (copies[u] > 0 or u in board):
                held[u] = min(max(copies[u], u in board), 3 ** _stars(rounds, u, k) - 1)
        out.append(held)
        # 三张一定会合起来：打的时候是一星，回合开始时最多两张（多的是卖了）；两星至少三张（没见他买的，是野怪掉的、海克斯给的）
        for u, stars in r.fought.items():
            copies[u] = min(copies[u], 3 ** stars - 1)
        now = r.board.units if r.board else board
        down, later, early = set(board) - set(now), {u for u, j in last.items() if j > k}, []
        for event in sorted((*r.bought, *r.sales), key=lambda e: e.t):
            if not isinstance(event, Sale):
                copies[event.unit] += 1
                continue
            if event.early:                 # 多半是捡到的：别的卖牌都对完了，还有下场的对得上才算
                early.append(event)
                continue
            gone = _sold(event.gold, copies, snap, down, {*now, *_kept(rounds, k, event.t)}, later)
            if r.key[0] == 1 and any(u in later and u not in down for u, _ in gone):
                gone = ()                   # 打野怪白拿的英雄看不到，第一阶段卖的多半是它们，别猜备战席上后面还要用的
            sold.append((event, gone))
            for u, n in gone:
                copies[u] -= n
        for event in early:
            gone = _sold(event.gold, copies, snap, down, {*now, *_kept(rounds, k, event.t)}, later)
            if len(gone) == 1 and gone[0][0] in down:
                sold.append((event, gone))
                copies[gone[0][0]] -= gone[0][1]
        for u in now:
            copies[u] = max(copies[u], 3 ** (r.fought.get(u, 1) - 1))
        board = now
    return out, sold


def _kept(rounds: Sequence[Round], k: int, t: float) -> set[str]:
    """第 k 回合 t 那一刻以后，没再买过就又上了场的：手里一定还留着。"""
    out: set[str] = set()
    known = {e.unit for e in rounds[k].bought if e.t > t}          # 又买过的说不准
    for r in rounds[k + 1:]:
        known |= {e.unit for e in r.bought}
        played = {*(r.board.units if r.board else ()), *r.fought}
        out |= played - known
        known |= played
    return out


def _stars(rounds: Sequence[Round], unit: str, k: int) -> int:
    """第 k 回合开始时最多几星：前后离得最近的两次在伤害统计里看到它时，几星高的那个。

    没上过场的算一星：凑够三张自己就合成两星了，不会留在备战席上不用。整局都没见过伤害统计的，说不准，算三星。"""
    if not any(r.fought for r in rounds):
        return 3
    before = next((r.fought[unit] for r in reversed(rounds[:k]) if unit in r.fought), 1)
    after = next((r.fought[unit] for r in rounds[k:] if unit in r.fought), 1)
    return max(before, after)


def _sold(gold: int, copies: Mapping[str, int], snap: Snapshot, left: set[str], on: set[str], later: set[str]) -> tuple[tuple[str, int], ...]:
    """卖的是哪几张：[(英雄, 几张)]。left：这回合从场上下来的；on：打的时候在场上、或者后面还要上场的，得留一张；
    later：以后还上场或者还买的。对不上价钱是空。"""
    pieces = []
    for unit, n in copies.items():
        cost = snap.unit_cost(unit)
        for stars, count in ((2, n // 3), (1, n % 3)):
            spare = count - (unit in on and (stars == 2 or n < 3))          # 留下的那张没卖
            doubt = 2 if unit in on else 0 if unit in left else 1 if unit not in later else 3
            pieces += [(doubt, sale_value(cost, stars), unit, 3 ** (stars - 1))] * max(0, spare)
    ways = [way for size in (1, 2, 3) for way in combinations(pieces, size) if sum(p[1] for p in way) == gold]
    # 一眼里卖了两张很少见：有一张价钱正好的，说不准的也比两张凑起来的可信
    best = min(ways, key=lambda way: (sum(p[0] for p in way) + 3 * (len(way) - 1), len(way), [p[2] for p in way]), default=())
    return tuple((p[2], p[3]) for p in best)
