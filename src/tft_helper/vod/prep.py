"""高手什么时候在铺垫、什么时候决定。

“定下来”（digest.settled_at）是场上一直有一半以上是最后那套的人的第一个回合。这里看它前面发生了什么：

- 手里：最后那套的人到手了几个、场上有几个，多出来的就是放在备战席上铺垫的；买牌的钱有几成花在他们身上。
- 来路：每个英雄是商店自动刷到的、花钱搜到的，还是没见他买就有了（选秀、野怪、海克斯给的；选完秀马上上场的算选秀拿到）。
  换人的那回合才到手，是当场变；早就在手里，是备好了再变。
- 线索：每回合开始时手里的东西，能不能把他最后走的那条排进前三（choice.pointing）。从哪回合起一直排得进，就是从那时起看得出来。
- 时候：还没定的时候，每个阶段的第几回合最常大变阵、定下来。
- 起因：还没定的回合里，只发生了一件事（野怪掉了装备、自动刷到四五费……）的，有几成就此大变阵、定下来，和什么都没发生的比。
- 早早见到的四费五费：买没买，最后用没用上，和没见到的比。
"""

from __future__ import annotations

from collections import Counter
from dataclasses import dataclass
from statistics import mean, median
from typing import TYPE_CHECKING, Callable, Collection, Iterable, Sequence

from tft_helper.data.snapshot import Snapshot
from tft_helper.vod.game import Game, position, stage_key
from tft_helper.vod.stock import Stock

if TYPE_CHECKING:
    from tft_helper.vod.digest import Digest, Turn

SHOP, ROLL, DRAFT, GIFT = HOWS = "自动刷到", "搜到", "选秀拿到", "白拿"      # 英雄是怎么到手的。后两种都是没见他买，场上就有了
OFFERS = {"refresh": SHOP, "roll": ROLL}
DEAR = 4                      # 四费起算贵的牌
SOON = "4-1"                  # 这回合以前见到的四费五费算早
BEFORE = (-6, -4, -2, 0, 1)   # 看定下来的前后几回合
SPENT = (("前 6 回合以前", -99, -6), ("前 5 到 3 回合", -5, -3), ("前 2 回合", -2, -1), ("那回合", 0, 0), ("以后", 1, 99))
COSTS = (("三费以下", 0, 3), ("四费", 4, 4), ("五费以上", 5, 99))
FITS = 0.25                   # 装备用得上几件，差这么多以内算一样
AFTER_DRAFT = 5               # 几-4 选秀，几-5 第一次看到选的人上场
MARKED = {1: "野怪刚掉装备", 2: "3-2、4-2 选海克斯", 5: "刚选完秀", 7: "打野怪"}      # 一个阶段里不一样的几个回合


@dataclass(frozen=True)
class Arrival:
    """手里多了一个原来没有的英雄。"""

    unit: str
    at: int                             # 第几个回合
    t: float
    how: str


@dataclass(frozen=True)
class Piece:
    """最后场上的一个英雄：哪回合到手（中间卖过的算最后一次），怎么来的，哪回合上场。"""

    unit: str
    came: str
    how: str
    on: str


@dataclass(frozen=True)
class Step:
    """一个回合：开始时手里、场上各有几个最后那套的人，这回合买牌花了多少。"""

    stage: str
    hand: int
    board: int
    spent: int
    mine: int                           # spent 里花在最后那套的人身上的
    clues: tuple[str, ...] = ()         # 开始时单看哪几样，就能把他最后走的那条排进前三


@dataclass(frozen=True)
class Dear:
    """4-1 以前见到的一张四费、五费。"""

    unit: str
    stage: str                          # 第一次见到，买了、白拿了的是到手的回合
    how: str                            # 怎么到手的；在商店里见到、没买的是空
    kept: bool                          # 最后在场上
    loaded: bool                        # 最后带着两件以上装备


@dataclass(frozen=True)
class Prep:
    """一局的铺垫。"""

    pieces: tuple[Piece, ...] = ()
    steps: tuple[Step, ...] = ()
    dears: tuple[Dear, ...] = ()
    rest: tuple[int, int, int] = (0, 0, 0)      # 4-1 以前没见到的四费五费：一共几种，最后在场上的几个，带着两件以上装备的几个


# ---- 一局 ----------------------------------------------------------------------


def arrivals(game: Game, held: Sequence[Stock]) -> tuple[Arrival, ...]:
    """每次手里多了一个原来没有的英雄：哪回合，怎么来的。卖了又买的算两次。"""
    out: list[Arrival] = []
    source = SHOP                       # 现在商店里这批牌是怎么来的
    for k, (r, stock) in enumerate(zip(game.rounds, held)):
        mine = {u for u, n in stock.copies.items() if n}
        # 买牌和搜牌写在同一刻的，买的是搜之前那批（game._missed）
        for t, turned, what in sorted([*((e.t, 0, e.unit) for e in r.bought), *((o.t, 1, OFFERS.get(o.kind, "")) for o in r.offers)]):
            if turned:
                source = what or source
            elif what and what not in mine:
                mine.add(what)
                out.append(Arrival(what, k, t, source))
        if r.board and k:                # 第一回合本来就有的，不知道怎么来的
            unsure = set(r.board.doubtful())
            how = DRAFT if stage_key(r.stage)[1] == AFTER_DRAFT else GIFT
            out += [Arrival(u, k, min(r.set_at, r.t1), how) for u in r.board.units if u not in mine and u not in unsure]
    return tuple(out)


def came(got: Sequence[Arrival], unit: str, k: int, since: float, until: float) -> tuple[str, int] | None:
    """第 k 回合换上来的 unit：(怎么到手的, 在备战席上放了几回合)。since（上一个棋盘定下来）以后才到手的是当场换，放了 0 回合。"""
    a = next((a for a in reversed(got) if a.unit == unit and a.t <= until), None)
    return None if a is None else (a.how, 0 if a.t > since else k - a.at)


def windfalls(got: Iterable[Arrival], snap: Snapshot, since: float, until: float) -> tuple[str, ...]:
    """这段时间里商店自动刷出来、买下的四费五费。白拿的上了场才看得到，算进来就成了“换人的回合总有人是白拿的”，不算。"""
    return tuple(a.unit for a in got if since < a.t <= until and a.how == SHOP and snap.unit_cost(a.unit) >= DEAR)


def prepare(game: Game, held: Sequence[Stock], snap: Snapshot, line: Collection[str], final: Collection[str],
            clues: Sequence[tuple[str, ...]]) -> Prep:
    """line：最后那套的人（榜上那个阵容的，加上他自己最后的棋盘），和 settled_at 用的一样。final：他自己最后的棋盘。clues：每回合开始时的线索。"""
    got = arrivals(game, held)
    on = [set(r.board.units) if r.board else set() for r in game.rounds]
    stages = [r.stage for r in game.rounds]

    pieces = []
    for u in final:
        a = next((a for a in reversed(got) if a.unit == u), None)
        if a is not None:
            pieces.append(Piece(u, stages[a.at], a.how, next((stages[k] for k in range(a.at, len(on)) if u in on[k]), "")))

    steps, board = [], set()
    for k, (r, stock) in enumerate(zip(game.rounds, held)):
        hand = {u for u, n in stock.copies.items() if n} | board
        paid = [(snap.unit_cost(e.unit), e.unit in line) for e in r.bought]
        steps.append(Step(r.stage, len(hand & set(line)), len(board & set(line)), sum(c for c, _ in paid), sum(c for c, mine in paid if mine),
                          clues[k] if k < len(clues) else ()))
        board = on[k] or board

    dear = {u.id for u in snap.units.values() if u.cost >= DEAR and u.traits and not u.unlockable}
    seen: dict[str, Dear] = {}
    loaded = set(game.carriers)
    for k, r in enumerate(game.rounds):
        if position(r.stage) >= position(SOON):
            break
        for a in got:
            if a.at == k and a.unit in dear and not (a.unit in seen and seen[a.unit].how):
                seen[a.unit] = Dear(a.unit, r.stage, a.how, a.unit in final, a.unit in loaded)
        for u in {u for o in r.offers if o.kind in OFFERS for u in o.units if u in dear}:
            seen.setdefault(u, Dear(u, r.stage, "", u in final, u in loaded))
    rest = dear - set(seen)
    return Prep(tuple(pieces), tuple(steps), tuple(seen.values()), (len(rest), len(rest & set(final)), len(rest & loaded)))


def pieces_text(prep: Prep, snap: Snapshot) -> str:
    """一局一行：最后场上的人各是哪回合、怎么到手的。放了几回合才上场的写上。"""
    order = sorted(prep.pieces, key=lambda p: position(p.came))
    return "、".join(f"{snap.short_name(p.unit)} {p.came} {p.how}" + (f"（{p.on} 上场）" if p.on and p.on != p.came else "") for p in order)


# ---- 很多局合起来看 --------------------------------------------------------------


def _at(d: Digest) -> int:
    """定下来的是第几个回合。"""
    return next(k for k, s in enumerate(d.prep.steps) if s.stage == d.settled)


def _parts(names: Iterable[str], order: Sequence[str]) -> str:
    count = Counter(names)
    return "、".join(f"{name} {count[name] / count.total():.0%}" for name in order if count[name])


def prepared(digests: Sequence[Digest], snap: Snapshot) -> list[str]:
    """铺垫和决定，十来行。"""
    found = [d for d in digests if d.prep and d.landed]
    if not found:
        return []
    return [f"铺垫和决定（定下来 = 场上一直有一半以上是最后那套的人；看得到是哪回合的 {len(found)} 局）：",
            *_moments(found), *_prompted(found), *_swapped(found), *_gathered(found, snap), *_sourced(found, snap), *_pointed(found), *_dears(digests)]


def _open(found: Sequence[Digest]) -> list[tuple[Turn, bool]]:
    """还没定的每个回合（算上定下来那回合）：换了谁，是不是就此大变阵或者定下来。"""
    return [(t, t.big or t.stage == d.settled) for d in found for t in d.moves if not t.early and position(t.stage) <= position(d.settled)]


def _moments(found: Sequence[Digest]) -> list[str]:
    """定下来的都在哪回合；还没定的时候，每个阶段的第几回合最常大变阵、定下来。"""
    landed = sorted(Counter(d.settled for d in found).items(), key=lambda x: position(x[0]))
    seen: dict[int, list[bool]] = {}
    for t, changed in _open(found):
        seen.setdefault(stage_key(t.stage)[1], []).append(changed)
    said = "；".join(f"几-{n}{f'（{MARKED[n]}）' if n in MARKED else ''} {mean(got):.0%}（{len(got)} 回合）" for n, got in sorted(seen.items()))
    return [f"  定下来的回合：{'、'.join(f'{stage} {n} 局' for stage, n in landed)}", f"  还没定的回合里，就此大变阵或者定下来的，按第几回合分：{said}"]


def _gathered(found: Sequence[Digest], snap: Snapshot) -> list[str]:
    """定下来前后，手里、场上有最后那套的几个；买牌的钱有几成花在他们身上。按主 C 几费分开。"""
    out = []
    for word, low, high in COSTS:
        group = [(d.prep.steps, _at(d)) for d in found if d.carry and low <= snap.unit_cost(d.carry[0]) <= high]
        if not group:
            continue
        said = []
        for off in BEFORE:
            got = [steps[k + off] for steps, k in group if 0 <= k + off < len(steps)]
            when = f"前 {-off} 回合" if off < 0 else "那回合" if off == 0 else "下回合"
            if got:
                said.append(f"{when} {median(s.hand for s in got):g}（{median(s.board for s in got):g}）")
        out.append(f"  {word}的主 C（{len(group)} 局），回合开始时手里（场上）有最后那套的几个，中位数：{'，'.join(said)}")
        shares = []
        for when, first, last in SPENT:
            paid = [s for steps, k in group for j, s in enumerate(steps) if first <= j - k <= last]
            if total := sum(s.spent for s in paid):
                shares.append(f"{when} {sum(s.mine for s in paid) / total:.0%}")
        out.append(f"    买牌的钱花在最后那套的人身上的：{'，'.join(shares)}")
    return out


def _sourced(found: Sequence[Digest], snap: Snapshot) -> list[str]:
    """换上来的人是早就备着的还是当场到手的；最后场上的人都是怎么来的。"""
    out = []
    landed = [d.landed for d in found]
    others = [t for d in found for t in d.turns if t.stage != d.settled]
    for word, turns in (("定下来那回合", landed), ("别的大变阵", others)):
        got = [x for t in turns for x in t.came]
        waits = [wait for _, _, wait in got if wait]
        if got:
            said = _parts((f"备着的（中位放了 {median(waits):g} 回合）" if wait else f"当场{how}" for _, how, wait in got),
                          [f"备着的（中位放了 {median(waits):g} 回合）" if waits else "", *(f"当场{how}" for how in HOWS)])
            out.append(f"  {word}换上来的 {len(got)} 个人：{said}")
    pieces = [(snap.unit_cost(p.unit), p) for d in found for p in d.prep.pieces]
    said = "；".join(f"{word} {_parts((p.how for _, p in group), HOWS)}（{len(group)} 个）" for word, low, high in COSTS
                    if (group := [x for x in pieces if low <= x[0] <= high]))
    return [*out, f"  最后场上的人是怎么来的：{said}"] if said else out


def _pointed(found: Sequence[Digest]) -> list[str]:
    """手里的东西从哪回合起一直把他最后走的那条排进前三。只算现在这个版本的。"""
    groups = [(d.prep.steps, _at(d)) for d in found if not d.old and any(s.clues for s in d.prep.steps)]
    if not groups:
        return []
    names = list(dict.fromkeys(c for steps, _ in groups for s in steps for c in s.clues))
    said = []
    for name in names:
        early = []
        for steps, k in groups:
            since = k + 1
            while since > 0 and name in steps[since - 1].clues:
                since -= 1
            if since <= k:
                early.append(k - since)
        said.append((len(early) / len(groups), f"{name} {len(early) / len(groups):.0%} 的局" + (f"、中位早 {median(early):g} 回合" if early else "")))
    said.sort(key=lambda x: -x[0])
    return [f"  定下来那回合开始时，已经把他最后走的那条排进前三的，和从多早起就一直排得进（{len(groups)} 局）：{'；'.join(x for _, x in said)}"]


CAUSES: tuple[tuple[str, Callable[["Turn"], bool]], ...] = (
    ("升级", lambda t: bool(t.leveled)),
    ("选海克斯", lambda t: bool(t.augments)),
    ("野怪掉装备", lambda t: bool(t.items) and stage_key(t.stage)[1] == 1),
    ("选秀拿装备", lambda t: bool(t.items) and stage_key(t.stage)[1] == 5),
    ("别处来的装备", lambda t: bool(t.items) and stage_key(t.stage)[1] not in (1, 5)),
    ("自动刷到四五费", lambda t: bool(t.windfall)),
    ("花钱搜牌", lambda t: bool(t.rolled)),
)


def _prompted(found: Sequence[Digest]) -> list[str]:
    """还没定的回合里，只发生了一件事的，有几成就此大变阵、定下来。一起发生好几件的说不清是哪件，不算。"""
    seen: dict[str, list[bool]] = {}
    for t, changed in _open(found):
        causes = [name for name, yes in CAUSES if yes(t)]
        if len(causes) <= 1:
            seen.setdefault(causes[0] if causes else "什么都没发生", []).append(changed)
    order = ["什么都没发生", *(name for name, _ in CAUSES)]
    said = "；".join(f"{'' if name == order[0] else '只有'}{name} {mean(seen[name]):.0%}（{len(seen[name])} 回合）" for name in order if name in seen)
    return [f"  按刚发生了什么分：{said}"]


def _swapped(found: Sequence[Digest]) -> list[str]:
    """从一个阵容换到另一个阵容的，新的那条是不是更用得上手里的装备。随便换的话，更用得上和更用不上应该差不多。"""
    turns = [t for d in found for t in d.moves if t.gear and position(t.stage) <= position(d.settled)]

    def counted(group: Sequence[Turn]) -> str:
        more, less = sum(t.gear[1] > t.gear[0] + FITS for t in group), sum(t.gear[1] < t.gear[0] - FITS for t in group)
        return f"更用得上 {more} 次，更用不上 {less} 次，差不多 {len(group) - more - less} 次"

    if not turns:
        return []
    fresh = [t for t in turns if t.items]
    return [f"  定下来以前从一个阵容换到另一个的 {len(turns)} 次，新的那条和手里的装备：{counted(turns)}"
            + (f"；其中刚得到装备的 {len(fresh)} 次：{counted(fresh)}" if fresh else "")]


def _dears(digests: Sequence[Digest]) -> list[str]:
    """早早见到的四费五费，最后用上了几成。"""
    dears = [x for d in digests if d.prep for x in d.prep.dears]
    if not dears:
        return []
    said = []
    for word, hows in ((f"{SHOP}买下的", (SHOP,)), (f"{ROLL}买下的", (ROLL,)), ("选秀拿到、白拿的（上了场才看得到）", (DRAFT, GIFT)), ("见到没买的", ("",))):
        if group := [x for x in dears if x.how in hows]:
            said.append(f"{word} {len(group)} 张，最后在场上 {mean(x.kept for x in group):.0%}、带两件以上装备 {mean(x.loaded for x in group):.0%}")
    total, kept, loaded = (sum(d.prep.rest[k] for d in digests if d.prep) for k in range(3))
    return [f"  {SOON} 以前的四费五费（要解锁的不算）：{'；'.join(said)}" + (f"；没见到的 {kept / total:.0%}、{loaded / total:.0%}" if total else "")]
