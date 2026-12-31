"""一串读数 → 一局一局、一回合一回合的数据：花了多少钱、刷了几次、买了谁、用了哪些装备、海克斯怎么选、棋盘怎么变。

读数难免有认错的，所以这里处处留余地：只闪了一下又变回来的不算；回合只往前走，跳得太远的要停留够久才信；
买牌既看“格子变空”，也用金币的变化补上“买完立刻刷新”漏掉的那一张。
"""

from __future__ import annotations

import math
import re
from bisect import bisect_right
from collections import Counter
from dataclasses import dataclass, field, replace
from itertools import combinations, groupby
from typing import Any, Callable, Collection, Iterable, Mapping, Sequence

from tft_helper.data.snapshot import Snapshot
from tft_helper.dev.follow import emblem_traits
from tft_helper.vod.board import BoardGuess, Clue, TraitCount, TraitPanel, TraitTable, solve_game
from tft_helper.vod.hud import TEAM_ROWS, TRAIT_ROWS
from tft_helper.vod.icons import ALIKE, UNSURE
from tft_helper.vod.reader import Reading, clearness
from tft_helper.vod.unlock import Errand, errands

BLIP = 1.6                    # 秒：只出现这么一会儿、前后又一样的读数当成认错
COVERED = 60.0                # 秒：血量被英雄的说明盖住，最多这么久
HEALED, FEW = 10, 3           # 有的海克斯会回几点血：一下多出来的比 HEALED 还多，是刚才认错了；一般只回 FEW 点以内
JUMP, JUMP_MORE = 60.0, 10.0  # 秒：血量一下多回来不止 HEALED，要多看到这么久才信；每再多一点，再加这么久
STROKES = (1, 11)             # 星星、名字的笔画最像这两个数：看到一秒只当 FAINT 秒，后面还有两次以上更多的血，就是认错的
FAINT = 0.25
QUIET = 60.0                  # 秒：自己的商店不见了、这么久没再出现，就是打完了。看别人、选秀没这么久，再排一局至少要两三分钟
AFTERMATH = 15.0              # 秒：打完以后玩家列表还看得到这么久（真实录像里十几秒后离开对局）
FAR_STAGE = 3                 # 一下跳过这么多回合以上时，要停留 LONG_ENOUGH 秒才信
LONG_ENOUGH = 6.0
SHORTEST_ROUND = 20.0         # 秒：一回合再快也要这么久
REFRESH_BEFORE, REFRESH_AFTER = 3.0, 4.0   # 回合开始前后这么多秒里换的那一次商店是自动刷新，不是搜牌
PAID_AFTER = 2.5              # 回合开始后这么多秒里金币变多是发钱，再往后是卖牌
SETTLE = 0.5                  # 秒：从选海克斯、选秀回来，界面出全要这么久。这时金币变了是走开时变的
TOO_SOON = 1.0                # 秒：刚发完钱就又多了一两块，人来不及卖牌，多半是捡到的（真实录像里捡钱隔 0.7 秒，卖牌隔 1 秒以上）
COINS = 2                     # 捡钱是一枚一枚捡的：一眼里多的比这还多，不是捡到的
SAME_MOMENT = 0.3             # 秒：商店变和金币变隔这么短，就是同一次买牌、搜牌
PEEK = 60.0                   # 秒：三选一收起来看棋盘，看不了这么久；隔得更久又打开的是另一次
TAKEN = 10.0                  # 秒：选好的装备这么久以内会出现在装备栏里
GRADE = re.compile(r"\s*(?:I{1,3}|IV|V)?\s*\+*$")     # 海克斯名字最后说明强弱的记号：“纵深 III”“弈子配送+”
PLANNING = 30.0               # 备战时间大约这么长
STAGE_LAG = 1.5               # 回合号一秒才看一次：别的读数可能比回合号早这么久换成下一回合的
LEVEL_LAG = 1.2               # 等级也一秒才看一次：升完级马上搜的，那一刻记着的还是升级以前的，要往后看这么久
SURE_AFTER = 2.0              # 秒：装备栏里没把握的图标，连着看到这么久才算
SHUFFLER, SHUFFLED = "PandorasItems", 6.0      # “潘朵拉的装备”：每回合开始时，装备栏里的随机变成别的，这么多秒以内变完
PUT_BACK = 8.0                # 装备从装备栏里拖起来，这么多秒内又放回去的，当成没动过（实测拖着看最长 7 秒）
WON = 1.0                     # 秒：伤害统计弹出来的前后这么久里多了 1 块，是打赢给的（真实录像里最多差 0.6 秒）
MAX_MISSING = 2               # 羁绊栏里没认出名字的行比这多，就不拿来推棋盘
MOST_HIDDEN = 12              # 羁绊栏 9 行以外写着还有这么多个以上的，是认错了
FULL_PANELS = 4               # 满 9 行的羁绊栏看到过这么多种，读到过还有几个的不到 BOTTOM_READ，就是栏底一直被挡住
BOTTOM_READ = 0.37            # 聊天有空档时也读得到几次：挡住的录像里 12% 到 32%，没挡住的都在 42% 以上
CUT_OFF = 20.0                # 秒：羁绊栏最底下几行没认出来，看着就像没有这几行：前后这么久里看到过更全的，照全的算
BESIDE = 1.0                  # 秒：两份羁绊栏挨着的那一头，场上人数一样才算没换过人。换人时两样差不多同时变，往里让开这么多再看
MIN_TURN = 3                  # 一回合换上或换下这么多个算一次大变阵（为解锁临时换的人不算）
MIN_FOREIGN = 4               # 伤害统计里至少认出这么多个英雄，才看是不是别人的
MINE_FITS, AWAY_FITS = 0.5, 0.7     # 里面英雄的羁绊有这么多对得上自己的羁绊栏才是自己的；看不见自己的底栏时多半在看别人，要多一些
MIN_PAGED = 5                 # 场上至少这么多人，羁绊才可能多到要翻页
MIN_FOR_COMP = 5              # 场上至少这么多英雄才去找最像的阵容
COMP_LIKENESS = 0.5
CARRY_COUNTS = 0.3            # 装备、伤害都在它的主 C、主坦身上时，像的程度多算这么多
ROLL_COST = 2
LEAST_PAY = 5                 # 2-2 起每回合至少发这么多钱：回合开头多的比这少，就不是发的钱


@dataclass(frozen=True)
class Span:
    """一个值从 t0 到 t1 一直没变。"""

    t0: float
    t1: float
    value: Any

    @property
    def seconds(self) -> float:
        return self.t1 - self.t0


@dataclass(frozen=True)
class ShopEvent:
    t: float
    kind: str                        # roll 搜牌 / refresh 回合开始的自动刷新 / buy 买了一张 / maybe 买了其中一张，不知道是哪张
    unit: str = ""
    guessed: bool = False            # 没看到格子变空，是按金币推出来的
    options: tuple[str, ...] = ()    # maybe：可能是哪几张


@dataclass(frozen=True)
class Offer:
    """商店里换上来的一批牌。"""

    t: float
    kind: str                        # roll 花钱搜的 / refresh 回合开头自动换的 / still 没换：商店锁着，或者回合开头没看到
    units: tuple[str | None, ...]    # None 是没认出来，空字符串是空格子
    level: int | None = None         # 换上来的那一刻几级：各费出现的机会照它算。回合打到一半升了级的，前后几批不一样


@dataclass(frozen=True)
class Sale:
    """金币自己变多了：卖了牌（不知道是哪张），也可能是捡到了钱。

    early：刚发完钱就又多了一两块，多半是捡到的。这回合真有人下场、价钱又对得上才算卖牌。"""

    t: float
    gold: int
    early: bool = False


@dataclass(frozen=True)
class ItemEvent:
    t: float
    kind: str                        # gain 得到 / use 用掉 / craft 两个散件合成（在装备栏里合，或者同一眼里带到一个英雄身上）/ turn 随机变成了它
    item: str
    parts: tuple[str, ...] = ()      # craft：哪两个散件；turn：原来是什么
    dim: bool = False                # use：那一眼里有格子刚被挡住，说不准是不是这时候没的
    kept: bool = False               # craft：合好的还放在装备栏里


@dataclass
class AugmentPick:
    """一次三选一（海克斯，或者几件装备）。"""

    kind: str
    t0: float
    t1: float
    offered: tuple[tuple[str, ...], ...]     # 每一格依次出现过哪些（换过的在后面）
    picked: str | None = None
    stage: str = ""

    @property
    def last(self) -> tuple[str, ...]:
        return tuple(slot[-1] for slot in self.offered if slot)

    @property
    def rerolls(self) -> int:
        return sum(len(slot) - 1 for slot in self.offered)


@dataclass
class Round:
    stage: str
    t0: float
    t1: float
    set_at: float = math.inf                     # 棋盘大约什么时候定下来：在这以后买的、得到的，下回合才用得上
    level: int | None = None                     # 这回合打的时候几级
    level_start: int | None = None               # 回合开始时几级
    gold_start: int | None = None                # 发完钱、还没花的时候；开头在三选一的，是选完那一刻
    gold_end: int | None = None
    health: int | None = None
    rank: int | None = None
    fought: dict[str, int] = field(default_factory=dict)    # 打完时伤害统计里看到的英雄 → 几星，伤害高的在前
    stars: dict[str, int] = field(default_factory=dict)     # 场上每个英雄几星：看到的，没看到的按以前看到的、买过几张估
    rolls: int = 0
    offers: list[Offer] = field(default_factory=list)       # 商店里依次出现过哪几批
    bought: list[ShopEvent] = field(default_factory=list)
    sales: list[Sale] = field(default_factory=list)
    items: list[ItemEvent] = field(default_factory=list)
    bench: tuple[str, ...] | None = None         # 回合结束时装备栏里还剩什么
    size: int | None = None                      # 场上人数
    panel: TraitPanel | None = None
    board: BoardGuess | None = None
    unseen: int = 0                              # 场上人数比推出来的多几个
    entered: tuple[str, ...] = ()
    left: tuple[str, ...] = ()
    comp: str = ""                               # 最像 MetaTFT 的哪个阵容（id）
    comp_hits: int = 0                           # 场上有几个是这个阵容里的
    turn: bool = False                           # 大变阵

    @property
    def key(self) -> tuple[int, int]:
        return stage_key(self.stage)


@dataclass
class Game:
    rounds: list[Round]
    picks: list[AugmentPick] = field(default_factory=list)
    augments: tuple[str, ...] = ()               # 最后自己有哪些海克斯
    copies: dict[str, int] = field(default_factory=dict)   # 整局一共买了几张
    last_rank: int | None = None                 # 玩家列表里最后一次看到排第几
    place: int | None = None                     # 最后第几：出局画面、结算页上写的
    final_board: tuple[tuple[str, int, tuple[str, ...]], ...] = ()            # 结算页上看到的最后棋盘：(英雄, 几星, 带着什么)，最多显示 8 个，同一个英雄可以有几个
    final_items: tuple[str, ...] = ()            # 结算页上看到的全部装备，头像没认出来的也算
    over: bool = False                           # 看到打完了：血量没了，或者写着第几名
    gold: list[Span] = field(default_factory=list)                            # 金币的时间线
    errands: tuple[Errand, ...] = ()             # 为了解锁谁，临时换过哪几个人

    @property
    def final(self) -> tuple[str, ...]:
        """结算页上看到了哪几个英雄。"""
        return tuple(dict.fromkeys(u for u, _, _ in self.final_board))

    @property
    def carriers(self) -> tuple[str, ...]:
        """最后装备给了谁：结算页上带两件以上的。没看到结算页时，算最后一次伤害最高的那个。"""
        loaded = tuple(dict.fromkeys(u for u, _, worn in self.final_board if len(worn) >= 2))
        return loaded or next((tuple(r.fought)[:1] for r in reversed(self.rounds) if r.fought), ())

    @property
    def t0(self) -> float:
        return self.rounds[0].t0

    @property
    def t1(self) -> float:
        return self.rounds[-1].t1


def stage_key(stage: str) -> tuple[int, int]:
    a, b = stage.split("-")
    return int(a), int(b)


def position(stage: str) -> int:
    """从 1-1 数起的第几回合。"""
    a, b = stage_key(stage)
    return b if a == 1 else 4 + (a - 2) * 7 + b


def stage_at(place: int) -> str:
    """position 反过来：第几回合 → “4-2”。"""
    if place <= 4:
        return f"1-{place}"
    return f"{(place - 5) // 7 + 2}-{(place - 5) % 7 + 1}"


# ---- 整理读数 ----------------------------------------------------------------


def spans(readings: Iterable[Reading], kind: str, end: float, real: Callable[[Any, Span], bool] | None = None) -> list[Span]:
    points = [(r.t, r.value) for r in readings if r.kind == kind]
    out = [Span(t, points[i + 1][0] if i + 1 < len(points) else max(end, t), value) for i, (t, value) in enumerate(points)]
    return steady(out, real)


def steady(found: list[Span], real: Callable[[Any, Span], bool] | None = None) -> list[Span]:
    """去掉“闪了一下又变回来”的，把前后一样的接起来。real(前面的值, 这一段)：说得出原因，不是认错的，留着。"""
    out: list[Span] = []
    for i, span in enumerate(found):
        after = found[i + 1].value if i + 1 < len(found) else None
        blip = out and span.seconds <= BLIP and after is not None and after == out[-1].value
        if blip and not (real and span.value != after and real(after, span)):
            out[-1] = Span(out[-1].t0, span.t1, out[-1].value)
        elif out and out[-1].value == span.value:
            out[-1] = Span(out[-1].t0, span.t1, span.value)
        else:
            out.append(span)
    return out


def levels(readings: Iterable[Reading], end: float) -> list[Span]:
    """等级的时间线。"""
    return _climbing(spans(readings, "level", end), end, lambda level: level)


def owned_augments(readings: Iterable[Reading], end: float) -> list[Span]:
    """自己已选的海克斯的时间线。还没选海克斯时，那个位置的草地偶尔也会认成一个。"""
    return _climbing(spans(readings, "augments", end), end, len)


def _climbing(found: Sequence[Span], end: float, size: Callable[[Any], int]) -> list[Span]:
    """等级、海克斯的个数只增不减：留下前后说得通、加起来时间最长的那几段，夹在中间的是认错了。"""
    best: list[tuple[float, int]] = []          # 到这一段为止加起来多久，前面接的是哪一段（没有是 -1）
    for span in found:
        k = max((k for k, s in enumerate(found[:len(best)]) if size(s.value) <= size(span.value)), key=lambda k: best[k][0], default=-1)
        best.append((span.seconds + (best[k][0] if k >= 0 else 0.0), k))
    out: list[Span] = []
    k = max(range(len(found)), key=lambda k: best[k][0], default=-1)
    while k >= 0:
        until = out[-1].t0 if out else end
        if out and out[-1].value == found[k].value:
            until = out.pop().t1
        out.append(Span(found[k].t0, until, found[k].value))
        k = best[k][1]
    return out[::-1]


def at(found: Sequence[Span], t: float) -> Any:
    """t 这一刻的值（还没有过读数时是 None）。"""
    value = None
    for span in found:
        if span.t0 > t:
            break
        value = span.value
    return value


def longest(found: Sequence[Span], t0: float, t1: float) -> Any:
    """t0 到 t1 之间占时间最长的值。"""
    total: dict[str, float] = {}
    values: dict[str, Any] = {}
    for span in found:
        overlap = min(span.t1, t1) - max(span.t0, t0)
        if overlap > 0:
            key = repr(span.value)
            total[key] = total.get(key, 0.0) + overlap
            values[key] = span.value
    return values[max(total, key=lambda k: total[k])] if total else None


def healths(readings: Sequence[Reading], end: float) -> list[Span]:
    """血量的时间线。点开英雄看说明时，自己的血量会被盖住，说明上的两颗星还会认成 11：过一会儿又变回原来那个数的，
    中间那几段不算。盖住的时候正好掉了血，回来是比原来少一点的数：血不会一下多回来那么多，中间的也不算。"""
    out: list[Span] = []
    found = _last_digit(spans(readings, "health", end))
    real = _downhill(found)
    for i, span in enumerate(found):
        value, now = span.value[0], out[-1].value[0] if out else span.value[0]
        soon = [s.value[0] for k, s in enumerate(found[i + 1:], i + 1) if k in real and s.t0 <= span.t0 + COVERED]
        if i in real and not (value != now and any(back == now or value + HEALED < back < now for back in soon)):
            out.append(span)
        elif out:
            out[-1] = Span(out[-1].t0, span.t1, out[-1].value)
    return out


def _last_digit(found: Sequence[Span]) -> list[Span]:
    """只剩一位数的血时，那个数时不时会认成 1。这时候再输一次就出局了，不会真的又掉到 1：
    最后一次看到两位数以后，2 到 9 里有哪个看到过两次以上，或者比 1 看到得久，那些 1 就都是它。
    出局那一下画面在变，会闪过 131 这种数：100 以上的不算两位数。"""
    start = max((i + 1 for i, s in enumerate(found) if max(STROKES) < s.value[0] <= 100), default=0)
    times: Counter[int] = Counter(s.value[0] for s in found[start:] if 0 < s.value[0] < 10)
    long = {hp: sum(s.seconds for s in found[start:] if s.value[0] == hp) for hp in times}
    digit = max((hp for hp in times if hp > 1), key=lambda hp: (times[hp], long[hp]), default=None)
    if digit is None or 1 not in times or (times[digit] < 2 and long[digit] <= long[1]):
        return list(found)
    return [Span(s.t0, s.t1, [digit, *s.value[1:]]) if i >= start and s.value[0] == 1 else s for i, s in enumerate(found)]


def _downhill(found: Sequence[Span]) -> set[int]:
    """血只往下掉，偶尔回几点：挑一串前后说得通、加起来看到最久的，返回是哪几段。
    玩家列表里有的名字笔画又高又直，隔一会儿就认成一次 11，每次都跳回来几十点，就都不要。"""
    best: list[float] = []
    came: list[int | None] = []
    for i, span in enumerate(found):
        value = span.value[0]
        up = [value - s.value[0] - (FEW if s.value[0] in STROKES else HEALED) for s in found[:i]]
        score, before = max(((so_far - (JUMP + JUMP_MORE * up[k] if up[k] > 0 else 0.0), k) for k, so_far in enumerate(best)), default=(0.0, None))
        wrong = value in STROKES and sum(s.value[0] > value + FEW for s in found[i + 1:]) >= 2
        best.append(-math.inf if wrong else span.seconds * (FAINT if value in STROKES else 1.0) + max(0.0, score))
        came.append(before if score > 0 else None)
    k, out = max(range(len(best)), key=best.__getitem__, default=None), set()
    while k is not None:
        out.add(k)
        k = came[k]
    return out


def game_over(readings: Sequence[Reading], last: float, end: float) -> float | None:
    """这一局什么时候结束的，没看到是 None。last 是最后一回合从几秒开始，end 是下一局开始或者录像结束的时候。

    看到写着第几名，或者血量扣到 0 以下、自己的商店再也没回来。前两名打完，整局就结束了，“第几名”的大字只闪一下或者没有：
    自己的商店不见了、很久没再出现，也算结束。"""
    mine = [s for s in spans(readings, "bar", end) if s.value and s.t0 < end - 2 * STAGE_LAG]      # 最后那一下是下一局的
    ends = [r.t for r in readings if r.kind == "result"
            or (r.kind == "health" and r.value[0] <= 0 and r.t > (mine[-1].t0 if mine else -math.inf))]
    if ends:
        return min(ends)
    gone = max(mine[-1].t1, last + PLANNING) if mine else end
    return gone if end - gone >= QUIET else None


def top_two(left: int, rank: int | None) -> int | None:
    """打完了却没看到写着第几名：只剩两个人时才会这样，血量没了的是第二，还有的是第一。
    最后排在第二以后的，是没等大字出来就走了，不知道第几。"""
    return None if rank not in (1, 2) else 2 if left <= 0 else 1


def _glance(value: str) -> float:
    """比这么多秒还短的，才会是认错的那一眼。第一阶段还没什么可回放的，退回来的都是认错了，所以待得久一点也算。"""
    return SHORTEST_ROUND if position(value) <= 4 else LONG_ENOUGH


def _switch_once(found: list[Span]) -> list[Span]:
    """两个回合号来回闪的（“1-2”“1-3”“1-2”“1-3”），其实只换过一次：从哪儿换认错的秒数最少，就算从哪儿换的。"""
    out, i = list(found), 0
    while i < len(out):
        run = out[i:i + 1]
        for span in out[i + 1:]:
            if span.value != run[-2].value if len(run) > 1 else position(span.value) < position(run[0].value):
                break
            run.append(span)
        wrong = {k: [*run[1:k:2], *run[k + k % 2::2]] for k in range(1, len(run) + 1)}          # 从第 k 段换的话，认错的是哪几段
        k = min(wrong, key=lambda k: sum(s.seconds for s in wrong[k]))
        if len(run) > 2 and all(s.seconds < _glance(run[1].value) for s in wrong[k]):
            out[i:i + len(run)] = [Span(part[0].t0, part[-1].t1, value) for part, value in ((run[:k], run[0].value), (run[k:], run[1].value)) if part]
            i += k < len(run)      # 换成的那个，后面还可能和再下一个来回闪
        else:
            i += 1
    return out


def stages(readings: Iterable[Reading], end: float) -> list[Span]:
    """回合号的时间线，去掉认错的那一眼。鼠标挡住一半，“1-2”会读成“1-3”：要么来回闪，要么只待了几秒又退回来，退到的接得上更早的那个。"""
    out: list[Span] = []
    for span in _switch_once(spans(readings, "stage", end)):
        if (len(out) > 1 and out[-1].seconds < _glance(out[-1].value)
                and position(out[-2].value) <= position(span.value) < position(out[-1].value)):
            wrong = out.pop()
            out[-1] = Span(out[-1].t0, wrong.t1, out[-1].value)
        if out and out[-1].value == span.value:
            out[-1] = Span(out[-1].t0, span.t1, span.value)
        else:
            out.append(span)
    return out


def split_rounds(readings: Sequence[Reading], end: float) -> list[list[Span]]:
    """每局的回合时间线。回合号变小就是新的一局。"""
    games: list[list[Span]] = []
    for span in stages(readings, end):
        current = games[-1] if games else None
        if current:
            step = position(span.value) - position(current[-1].value)
            if step == 0:
                current[-1] = Span(current[-1].t0, span.t1, span.value)
                continue
            trusted = 0 < step <= FAR_STAGE or span.seconds >= LONG_ENOUGH
            if not trusted:
                current[-1] = Span(current[-1].t0, span.t1, current[-1].value)
                continue
            if step > 0:
                current.append(span)
                continue
            if position(span.value) >= position(current[-1].value) - FAR_STAGE and position(span.value) > 4:
                continue      # 往回退一两个回合：认错了，或者主播在回放刚才那一段
        games.append([span])
    return [g for g in games if len(g) > 1 or g[0].seconds >= LONG_ENOUGH]


# ---- 商店 --------------------------------------------------------------------


def shop_events(readings: Sequence[Reading], starts: Sequence[float], cost: dict[str, int]) -> list[ShopEvent]:
    """搜牌、自动刷新、买牌。starts 是每个回合开始的时间。"""
    out: list[ShopEvent] = []
    shop: list[str | None] | None = None
    gold: int | None = None
    waiting = list(starts)            # 还没见到自动刷新的回合
    away_until = -1.0                 # 刚看完别人、选完海克斯回来
    back = -math.inf                  # 什么时候回来的。一回来就看到换了一批：金币少了是海克斯扣的，不是搜牌
    ticks: dict[float, dict[str, Any]] = {}
    for r in readings:
        if r.kind in ("shop", "gold", "bar", "seam"):
            ticks.setdefault(r.t, {})[r.kind] = r.value
    for t in sorted(ticks):
        tick = ticks[t]
        if "seam" in tick:                # 换了一个文件（tape.py）：中间少了一截，前后不能比
            shop = gold = None
            continue
        if tick.get("bar"):
            away_until, back = t + REFRESH_AFTER, t
        # 下一回合都开始了，或者回合开始已经很久、自己的界面也一直看得到，却没有刷新：商店锁着，不用再等
        while len(waiting) > 1 and waiting[1] - REFRESH_BEFORE <= t:
            waiting.pop(0)
        if waiting and t > waiting[0] + REFRESH_AFTER and t > away_until:
            waiting.pop(0)
        now = tick.get("shop")
        gold_now = tick.get("gold", gold)
        if now is not None:
            if shop is not None:
                out += _shop_change(t, shop, now, gold, gold_now, waiting, cost, out, t <= back + STAGE_LAG)
            shop, back = [n if n is not None else (shop[k] if shop else None) for k, n in enumerate(now)], -math.inf
        gold = gold_now
    return out


def _shop_change(t: float, old: list[str | None], new: list[str | None], gold: int | None, gold_now: int | None,
                 waiting: list[float], cost: dict[str, int], sofar: list[ShopEvent], back: bool) -> list[ShopEvent]:
    seen = [k for k in range(len(new)) if new[k] is not None and old[k] is not None]
    emptied = [k for k in seen if old[k] and new[k] == ""]
    filled = [k for k in seen if new[k] and new[k] != old[k]]
    if not filled:
        return [ShopEvent(t, "buy", old[k]) for k in emptied]
    if len(filled) == 1 and len(seen) >= 4 and not emptied:
        k = filled[0]
        if old[k] == "" and sofar and sofar[-1].kind == "buy" and sofar[-1].unit == new[k]:
            sofar.pop()             # 刚才那格不是真的空，是被挡了一下
        return []                   # 只有一格变了：认错的改过来了，不是换了一批
    paid = gold is not None and gold_now is not None and gold_now < gold
    if waiting and t >= waiting[0] - REFRESH_BEFORE and (back or not paid):     # 自动刷新不花钱，同时还会发钱
        waiting.pop(0)
        return [ShopEvent(t, "refresh")]
    events: list[ShopEvent] = []
    if gold is not None and gold_now is not None:
        events = _missed(t, gold - gold_now - ROLL_COST, [u for u in old if u], cost)
    return [*events, ShopEvent(t, "roll")]


def _missed(t: float, extra: int, shop: Sequence[str], cost: dict[str, int]) -> list[ShopEvent]:
    """刷新时多花了这些钱：正好能买旧商店里的哪一两张，就是买完立刻刷新、没拍到格子变空的那几张。"""
    if extra <= 0:
        return []
    for n in (1, 2):
        ways = {tuple(sorted(c)) for c in combinations(shop, n) if sum(cost.get(u, 99) for u in c) == extra}
        if len(ways) == 1:
            return [ShopEvent(t, "buy", u, guessed=True) for u in next(iter(ways))]
        if ways:
            return [ShopEvent(t, "maybe", options=tuple(sorted(set().union(*ways))))]
    return []


def offers(events: Sequence[ShopEvent], shops: Sequence[Reading], level: Sequence[Span], t0: float, t1: float) -> list[Offer]:
    """t0 到 t1 这一回合里，商店依次出现过哪几批牌，那一刻各是几级。"""
    turns = [(e.t, e.kind) for e in events if e.kind in ("roll", "refresh") and t0 - STAGE_LAG <= e.t < t1 - STAGE_LAG]
    if not turns or turns[0][0] > t0 + REFRESH_AFTER:
        turns.insert(0, (t0, "still"))
    return [Offer(t, kind, tuple(next((r.value for r in reversed(shops) if r.t <= t + 1e-6), ())), at(level, t + LEVEL_LAG)) for t, kind in turns]


def purse(readings: Sequence[Reading], events: Sequence[ShopEvent], cost: dict[str, int], end: float) -> list[Span]:
    """金币的时间线。卖一张马上又买一张，金币会闪一下又变回来：和买牌、搜牌对得上的，不当成认错。

    该付的时候少得不够，也是真的：同时捡到了钱。"""
    bills = _bills(events, cost)

    def real(before: int, span: Span) -> bool:
        much, when = abs(span.value - before), span.t1 if span.value > before else span.t0
        near = [b for b in bills if abs(b[0] - when) <= SAME_MOMENT]
        return _total(_settled(near, much)) == much or any(price > much for _, price in near)

    return spans(readings, "gold", end, real)


def _bills(events: Sequence[ShopEvent], cost: dict[str, int]) -> list[tuple[float, int]]:
    """花的每一笔：[(什么时候, 几块)]。"""
    return [(e.t, cost.get(e.unit, 0) if e.kind == "buy" else ROLL_COST) for e in events if e.kind in ("buy", "roll")]


def _total(bills: Iterable[tuple[float, int]]) -> int:
    return sum(price for _, price in bills)


def _settled(bills: Sequence[tuple[float, int]], amount: int) -> tuple[tuple[float, int], ...]:
    """金币少了 amount 块，付的是哪几笔：加起来最接近、又不超过的那几笔。"""
    ways = [way for n in range(len(bills) + 1) for way in combinations(bills, n) if _total(way) <= amount]
    return max(ways, key=lambda way: (_total(way), -len(way)))


@dataclass(frozen=True)
class Gain:
    """金币多了一次：从 before 多了 gold 块。同时花掉的已经加回来了。"""

    t: float
    before: int
    gold: int


def gains(gold: Sequence[Span], events: Sequence[ShopEvent], cost: dict[str, int]) -> list[Gain]:
    """金币每次变多。又多又花只隔一瞬间时，看到的是差价：花掉的那笔没见金币少过，就加回来。"""
    unpaid = _bills(events, cost)
    steps = [(now.t0, before.value, now.value - before.value) for before, now in zip(gold, gold[1:])]
    out: list[Gain] = []
    for k, (t, had, change) in enumerate(steps):
        near = [bill for bill in unpaid if abs(bill[0] - t) <= SAME_MOMENT]
        done = tuple(bill for bill in near if bill[0] <= t)
        if change < 0:
            settled = _settled(near, -change)
            if _total(settled) != -change and _total(done) > -change:      # 少得不够：同时又多了几块
                settled = done
                out.append(Gain(t, had, change + _total(done)))
        else:
            settled = done
            after = steps[k + 1] if k + 1 < len(steps) else None
            if after and after[2] < 0:          # 商店先变、金币晚一帧才少的，下一步才付
                settled = tuple(b for b in settled if b not in _settled([b for b in settled if after[0] - b[0] <= SAME_MOMENT], -after[2]))
            out.append(Gain(t, had, change + _total(settled)))
        for bill in settled:
            unpaid.remove(bill)
    return out


def seen_from(t0: float, t1: float, bar: Sequence[Span]) -> float | None:
    """回合开始以后，什么时候才看得到自己的界面。开头在选海克斯、选秀时看不到；整回合都没看到是 None。"""
    seen = max(t0, next((b.t0 for b in bar if b.value and b.t1 > t0), t0))
    return seen if seen < t1 - STAGE_LAG else None


def income(found: Sequence[Gain], stage: str, t0: float, seen: float | None) -> Gain | None:
    """回合开头发的钱：前后几秒里多得最多的那一次。选海克斯、选秀时发的，回来的那一刻才看到。多得太少的不是。"""
    if seen is None:
        return None
    near = [g for g in found if t0 - REFRESH_BEFORE <= g.t <= t0 + PAID_AFTER or seen - SETTLE <= g.t <= seen + STAGE_LAG]
    best = max(near, key=lambda g: g.gold, default=None)
    return best if best and (best.gold >= LEAST_PAY or position(stage) < position("2-2")) else None


def sales(found: Sequence[Gain], paid: Sequence[tuple[float, float | None, Gain | None]], bar: Sequence[Span],
          fights: Sequence[float]) -> list[Sale]:
    """金币自己多了几次：卖了牌，也可能是捡到了钱。发的钱、打赢给的 1 块、刚从三选一回来时的变化不算。

    paid：每回合 (开始, 看得到界面的时候, 发的钱)；fights：每回合什么时候打完。"""
    out = []
    for g in found:
        if g.gold == 1 and any(abs(g.t - t) <= WON for t in fights):
            continue
        if any(g is pay for _, _, pay in paid) or any(abs(g.t - b.t0) <= SETTLE for b in bar if b.value):
            continue
        start, seen, pay = next((x for x in paid if x[0] - REFRESH_BEFORE <= g.t <= (x[1] or x[0]) + PAID_AFTER), (math.inf, None, None))
        since = pay.t if pay else seen or start
        if start - REFRESH_BEFORE <= g.t <= since:          # 在发钱前面的是上一回合赢的
            continue
        out.append(Sale(g.t, g.gold, early=since < g.t <= since + TOO_SOON and g.gold <= COINS))
    return out


# ---- 装备 --------------------------------------------------------------------


def benches(readings: Sequence[Reading], end: float, live: float = math.inf) -> list[Span]:
    """装备栏的时间线，值是认出来的那些装备。

    有格子突然认不出来，多半是说明框、鼠标挡着，过几秒就好：这一眼里少了的不算，看清楚是新来的照样算。
    一直认不出来的那格就当它不存在。多出来一下又没了的是真的：拿到马上就用掉了。

    live：正在打，现在是第几秒。最后那一眼假设一直留到 end，挡了多久只能算到现在。"""
    bar = spans(readings, "bar", end)

    def seen(t0: float, t1: float) -> float:
        """其中有多少秒看得到装备栏。"""
        t1 = min(t1, live)
        return sum(max(0.0, min(t1, s.t1) - max(t0, s.t0)) for s in bar if s.value) if bar else t1 - t0

    out: list[Span] = []
    blind = 0
    found = _sure(spans(readings, "items", end, lambda *_: True), seen)
    for span in steady(found, lambda before, now: bool(Counter(filter(None, now.value)) - Counter(before))):
        unknown, known = span.value.count(""), tuple(i for i in span.value if i)
        if unknown > blind and seen(span.t0, span.t1) < LONG_ENOUGH:
            before = out[-1].value if out else ()
            known = (*before, *(Counter(known) - Counter(before)).elements())
        else:
            blind = unknown
        out.append(Span(span.t0, span.t1, known))
    return _put_back(_doubled(out))


def _sure(found: list[Span], seen: Callable[[float, float], float]) -> list[Span]:
    """没把握的图标：前后连着看到 SURE_AFTER 秒以上，其中有一眼认得清清楚楚的才算，不然当没认出来。

    鼠标压在空格子上，一眼就过去了。可是有的窗口里空格子自己就像某件装备，一像就是几分钟，只是从来没有把握；
    真的装备没被压着时都有把握（图标太像的几种除外，见 ALIKE）。"""
    plain = [[i.removeprefix(UNSURE) for i in span.value] for span in found]

    def lasts(k: int, item: str) -> bool:
        count, first, last = plain[k].count(item), k, k
        while first and plain[first - 1].count(item) >= count:
            first -= 1
        while last + 1 < len(found) and plain[last + 1].count(item) >= count:
            last += 1
        clear = ALIKE.search(item) or any(span.value.count(item) >= count for span in found[first:last + 1])
        return bool(clear) and seen(found[first].t0, found[last].t1) >= SURE_AFTER

    return [Span(span.t0, span.t1, tuple(item if raw == item or lasts(k, item) else "" for raw, item in zip(span.value, plain[k])))
            for k, span in enumerate(found)]


def _doubled(found: list[Span]) -> list[Span]:
    """拖着一件装备经过装备栏，同一件会认出两份，放下就没了：本来就有、多出来不到 SURE_AFTER 秒又没了的，不算多了一件。"""
    out: list[Span] = []
    for k, span in enumerate(found):
        before, now = Counter(out[-1].value) if out else Counter(), Counter(span.value)
        for item in [i for i, n in now.items() if n > before[i] > 0]:
            until = next((s.t0 for s in found[k + 1:] if s.value.count(item) <= before[item]), math.inf)
            if until - span.t0 < SURE_AFTER:
                now[item] = before[item]
        out.append(Span(span.t0, span.t1, tuple(now.elements())))
    return out


def _put_back(found: list[Span]) -> list[Span]:
    """拖起来又放回去的装备：中间那几秒也算它在。"""
    counts = [Counter(span.value) for span in found]
    for i in range(1, len(found)):
        for item, n in (counts[i - 1] - counts[i]).items():
            for j in range(i + 1, len(found)):
                if found[j].t0 - found[i].t0 > PUT_BACK:
                    break
                back = min(n, counts[j][item] - counts[i][item])
                if back > 0:
                    for k in range(i, j):
                        counts[k][item] += back
                    break
    return [Span(s.t0, s.t1, (*s.value, *(c - Counter(s.value)).elements())) for s, c in zip(found, counts)]


def item_events(readings: Sequence[Reading], snap: Snapshot, end: float, shuffles: Sequence[float] = (), live: float = math.inf) -> list[ItemEvent]:
    """装备栏的每次变化，按时间先后。shuffles：哪些时刻装备栏里的会随机变成别的（“潘朵拉的装备”，每回合开始时）。live 见 benches()。"""
    recipe = {i.id: tuple(sorted(i.composition)) for i in snap.items.values() if len(i.composition) == 2}
    single = {i.id for i in snap.items.values() if i.kind == "component"}
    looks = [(r.t, Counter(i.removeprefix(UNSURE) for i in r.value)) for r in readings if r.kind == "items"]
    out: list[ItemEvent] = []
    before: Counter[str] = Counter()
    since: dict[str, float] = {}             # 哪种装备最近一次多出来是什么时候
    for span in benches(readings, end, live):
        now = Counter(span.value)
        for item, n in (before - now).items():
            for t, dim in (_left(looks, item, before[item] - k, span.t0) for k in range(n)):
                out.append(ItemEvent(t, "use", item, dim=dim) if t >= since[item] else ItemEvent(span.t0, "use", item))
        for item, n in (now - before).items():
            since[item] = span.t0
            out += [ItemEvent(span.t0, "gain", item)] * n
        before = now
    out.sort(key=lambda e: (e.t, e.kind != "use"))
    return _at_once(_made_there(_shuffled(out, shuffles, single), recipe), recipe, single, snap)


def _left(looks: Sequence[tuple[float, Counter[str]]], item: str, count: int, t: float) -> tuple[float, bool]:
    """装备栏里第 count 件 item 什么时候没的，那一眼里是不是有格子刚被挡住。到 t 才算没了（有格子看不清时，几件一起才算，见 benches），
    先后要照原来的读数看。"""
    gone, after = t, None
    for when, found in reversed(looks):
        if when <= t:
            if found[item] >= count:
                return gone, after is not None and after[""] > found[""]
            gone, after = when, found
    return t, False


def _shuffled(events: Sequence[ItemEvent], shuffles: Sequence[float], single: Collection[str]) -> list[ItemEvent]:
    """回合一开始装备栏里的随机变成了别的：没了的和多出来的，散件对散件、成装对成装，一件换一件。"""
    out: list[ItemEvent | None] = list(events)
    for start in shuffles:
        near = [k for k, e in enumerate(events) if start - STAGE_LAG <= e.t <= start + SHUFFLED]
        for part in (True, False):
            gone, new = ([k for k in near if events[k].kind == kind and (events[k].item in single) == part] for kind in ("use", "gain"))
            for a, b in zip(gone, new):
                out[a], out[b] = None, ItemEvent(events[b].t, "turn", events[b].item, (events[a].item,))
    return [e for e in out if e is not None]


def _made_there(events: Sequence[ItemEvent], recipe: Mapping[str, tuple[str, str]]) -> list[ItemEvent]:
    """在装备栏里合的：多了一件成装，前后 PUT_BACK 秒里它的两个散件都没了。它们常常不是同一眼看清楚的。
    一眼里多出两件以上成装的，是卖了英雄，他身上的回来了，不是现合的。"""
    out: list[ItemEvent | None] = list(events)
    many = Counter(e.t for e in events if e.kind == "gain" and e.item in recipe)
    for k, e in enumerate(events):
        if e.kind != "gain" or e.item not in recipe or many[e.t] > 1:
            continue
        near = sorted((j for j, x in enumerate(out) if x is not None and x.kind == "use" and abs(x.t - e.t) <= PUT_BACK), key=lambda j: abs(out[j].t - e.t))
        used: list[int] = []
        for part in recipe[e.item]:
            used += [j for j in near if out[j].item == part and j not in used][:1]
        if len(used) == 2:
            out[k] = ItemEvent(e.t, "craft", e.item, recipe[e.item], kept=True)
            for j in used:
                out[j] = None
    return [e for e in out if e is not None]


def _at_once(events: Sequence[ItemEvent], recipe: Mapping[str, tuple[str, str]], single: Collection[str], snap: Snapshot) -> list[ItemEvent]:
    """同一眼里没了两个以上散件：带到英雄身上合成了。没了三个以上，配法不止一种的，先配平时合得多的。
    那一眼里有格子刚被挡住的，说不准是不是一起没的，这里不配：stock.py 照先后猜。"""
    often = sorted(recipe, key=lambda i: (-(snap.item_stats[i].pick if i in snap.item_stats else 0.0), i))
    out: list[ItemEvent] = []
    for t, group in groupby(events, key=lambda e: e.t):
        glance = list(group)
        parts = Counter(e.item for e in glance if e.kind == "use" and e.item in single and not e.dim)
        made: list[ItemEvent] = []
        if not any("reforger" in e.item.lower() for e in glance if e.kind == "use"):       # 刚用了重铸器：少了的散件可能是拿去重铸了
            while pair := next((i for i in often if not Counter(recipe[i]) - parts), None):
                made.append(ItemEvent(t, "craft", pair, recipe[pair]))
                parts.subtract(recipe[pair])
        spent = Counter(part for e in made for part in e.parts)
        for e in glance:
            if e.kind == "use" and not e.dim and spent[e.item] > 0:
                spent[e.item] -= 1
            else:
                made.append(e)
        out += made
    return out


# ---- 三选一 ------------------------------------------------------------------


def _goes_on(pick: AugmentPick, kind: str, cards: Sequence[str], t: float) -> bool:
    """三选一收起来看了眼棋盘，又打开的，还是刚才那一次。

    海克斯可能一打开就换掉一两张，有一张一样就算；锻造器会一个接一个地开，要件件都一样（没认出来的不管）。"""
    if pick.kind != kind or t - pick.t1 > PEEK:
        return False
    same = len({*pick.last} & {*cards})
    return same >= (1 if kind == "augment" else min(len(pick.last), len(cards)))


def choices(readings: Sequence[Reading], end: float, name: Callable[[str], str] = str) -> list[AugmentPick]:
    """每一次三选一、选装备。

    name 是 id → 名字。同一格里只差“+”“II”这些记号的是同一张，后面的记号来回认错：换牌换不出同一张的加强版。留看得最久的那种。"""
    def same(one: Counter[str], card: str) -> bool:
        return GRADE.sub("", name(card)) in {GRADE.sub("", name(c)) for c in one}

    out: list[AugmentPick] = []
    shut = True
    slots: list[list[Counter[str]]] = []          # 每一格依次是哪张：每张的几种读法各看到多久
    found = [Span(r.t, 0, r.value) for r in readings if r.kind == "choice"]
    for i, span in enumerate(found):
        t1 = found[i + 1].t0 if i + 1 < len(found) else end
        value = span.value
        if not value:
            shut = True
            continue
        cards, lasts = value["cards"], t1 - span.t0
        if not out or out[-1].kind != value["kind"] or shut and not _goes_on(out[-1], value["kind"], cards, span.t0):
            slots = [[] for _ in range(max(3, len(cards)))]
            out.append(AugmentPick(value["kind"], span.t0, t1, ()))
        current, shut = out[-1], False
        if current.kind == "item":              # 装备不能换：正拖在手里的、没认出来的那件，别的时候看到过就补上
            most, less = sorted((cards, current.last), key=len, reverse=True)
            slots = [[Counter({card: lasts})] for card in dict.fromkeys([*most, *less])]
        elif len(cards) == len(slots):
            for slot, card in zip(slots, cards):
                if not slot or not same(slot[-1], card):
                    slot.append(Counter())
                slot[-1][card] += lasts
        else:   # 有一张没认出来：能对上位置的照样更新
            for card in cards:
                if not any(same(one, card) for slot in slots for one in slot):
                    empty = next((s for s in slots if not s), None)
                    if empty is not None:
                        empty.append(Counter({card: lasts}))
        current.t1 = t1
        current.offered = tuple(tuple(one.most_common(1)[0][0] for one in slot) for slot in slots if slot)
    return out


def match_picks(picks: list[AugmentPick], readings: Sequence[Reading], end: float) -> tuple[str, ...]:
    """每次选了哪张：之后棋盘边上多出来的那个图标，和最后三张里对得上的那张。返回最后拥有的海克斯。"""
    owned = owned_augments(readings, end)
    rounds = [p for p in picks if p.kind == "augment"]
    for i, pick in enumerate(rounds):
        until = rounds[i + 1].t0 if i + 1 < len(rounds) else end + 1
        before = at(owned, pick.t0) or []
        for span in owned:
            if span.t1 <= pick.t0 or span.t0 >= until or len(span.value) <= len(before):
                continue
            hits = [c for c in pick.last if any(c in ids for ids in span.value[len(before):])]
            if len(hits) == 1:
                pick.picked = hits[0]
                break
    chosen = [p.picked for p in rounds if p.picked]
    final = max((s for s in owned if s.seconds > BLIP), key=lambda s: (len(s.value), sum(map(bool, s.value)), s.t1), default=None)
    if final is None:
        return tuple(chosen)
    seen = [next((i for i in ids if i in chosen), ids[0]) if ids else "" for ids in final.value]
    spare = iter([i for i in chosen if i not in seen])       # 图标没认出来的位置，用选的时候认出来的补上
    return tuple(i for i in (i or next(spare, "") for i in seen) if i)


def match_items(picks: Iterable[AugmentPick], readings: Iterable[Reading]) -> None:
    """选装备选了哪件：面板关上以后，装备栏里多出来的、面板上又有的那件。

    面板开着时装备栏也看得到，拿快关上时的那一眼来比：开着的时候用掉的、重铸出来的都不会弄混。只看到一眼、没把握的也算：
    有人一拿到就拖给英雄。有两种可能时先信有把握的，再信先出现的，一起出现的不猜。
    光明装备在装备栏里和普通的只差一圈金边，认成普通的也算。"""
    seen = [(r.t, r.value) for r in readings if r.kind == "items"]
    plain = lambda items: Counter(i.removeprefix(UNSURE) for i in items)  # noqa: E731
    mine = [p for p in picks if p.kind == "item"]
    for pick, then in zip(mine, [*mine[1:], None]):
        shut = pick.t1 - 1                      # 装备飞过来比面板收下去快一点
        until = min(shut + TAKEN, then.t1 - 1 if then else math.inf)
        before = next((items for t, items in reversed(seen) if t <= shut), [])
        cards = {name: card for card in pick.last for name in (card, re.sub(r"_?Radiant$", "", card))}
        new: dict[str, tuple[bool, float]] = {}         # 哪件 → (是不是一直没把握, 什么时候先看到的)
        for t, items in seen:
            if shut < t <= until and ("" not in before or len(items) > len(before)):
                for i in (plain(items) - plain(before)).keys() & cards.keys():
                    doubt, first = new.get(cards[i], (True, t))
                    new[cards[i]] = doubt and i not in items, first
        best = [card for card, rank in new.items() if rank == min(new.values())]
        if len(best) == 1:
            pick.picked = best[0]


# ---- 拼起来 ------------------------------------------------------------------


def _panel(value: dict[str, Any], covered: bool) -> TraitPanel:
    """covered：这份录像的栏底一直被挡住。读到不像话的数（盖在上面的聊天里的），也当成没看到；第 9 行的数字也常被盖住一半，不当真。"""
    rows, hidden, missing = _lit([TraitCount(t, c, bool(a)) for t, c, a in value["rows"]]), int(value["hidden"]), int(value["missing"])
    full = len(rows) + missing >= TRAIT_ROWS
    if covered and full and not missing:
        rows[-1] = replace(rows[-1], count=None)
    unknown = full and (hidden > MOST_HIDDEN or (covered and not hidden))
    return TraitPanel(tuple(rows), 0 if unknown else hidden, missing, unknown)


def _lit(rows: list[TraitCount]) -> list[TraitCount]:
    """亮着的总排在灰的上面。灰的下面还有亮的，就是有哪几行看错了（最高档的金色会看成灰的）：怎么分界看错的最少就怎么分，看错的那几行不知道是几。"""
    cut = min(range(len(rows) + 1), key=lambda k: (sum(not r.active for r in rows[:k]) + sum(r.active for r in rows[k:]), -k))
    return [r if r.active == (k < cut) else TraitCount(r.trait, None, k < cut) for k, r in enumerate(rows)]


def _covered(found: Sequence[Span]) -> bool:
    """羁绊栏底下的“3+”是不是一直被挡住（主播把聊天叠在左下角）：满 9 行的看到过好多种，却几乎没有一种读到过像样的数。"""
    read: dict[frozenset[str], bool] = {}
    for s in found:
        if len(s.value["rows"]) + s.value["missing"] >= TRAIT_ROWS:
            kind = frozenset(row[0] for row in s.value["rows"])
            read[kind] = read.get(kind, False) or 0 < s.value["hidden"] <= MOST_HIDDEN
    return len(read) >= FULL_PANELS and sum(read.values()) < BOTTOM_READ * len(read)


def _second_page(value: dict[str, Any], crew: int, table: TraitTable) -> bool:
    """羁绊超过 9 个时可以翻到第二页，只看得到最后那几行：人数加起来还没有场上的人（crew 个）多。

    拿 19.2b 的阵容凑了两万套：第一页加起来都比场上的人多，第二页 99.9% 不比场上的人多。"""
    if crew < MIN_PAGED or value["hidden"]:
        return False
    return 2 * value["missing"] + sum(n or (table.first.get(trait, 1) if active else 1) for trait, n, active in value["rows"]) <= crew


def _full_height(found: Sequence[Span], crew: Sequence[Span]) -> list[Span]:
    """最底下几行没亮，字又小又暗，有时候整行没认出来，看着就像没有。前后 CUT_OFF 秒里看到过更全的，上面几行又对得上，照全的算。

    场上人数（crew）变过的不算：换下去一个只带着那几行的人，本来就会少这几行。"""
    def beside(a: Span, b: Span) -> bool:
        """a 在前，b 在后：a 快没了的时候和 b 刚出来的时候，场上人数一样。"""
        return at(crew, max(a.t1 - BESIDE, (a.t0 + a.t1) / 2)) == at(crew, min(b.t0 + BESIDE, (b.t0 + b.t1) / 2))

    out: list[Span] = []
    for k, span in enumerate(found):
        value = span.value
        if not value["missing"] and not _unlit(value):
            near = [s for s in found[max(0, k - 8):k + 9] if s is not span and s.t0 < span.t1 + CUT_OFF and s.t1 > span.t0 - CUT_OFF
                    and _begins(s.value, value) and (beside(s, span) if s.t0 < span.t0 else beside(span, s))]
            value = max((s.value for s in near), key=lambda v: len(v["rows"]) + v["missing"], default=value)
        out.append(Span(span.t0, span.t1, value))
    return steady(out)


def _begins(whole: Mapping[str, Any], part: Mapping[str, Any]) -> bool:
    """whole 比 part 多几行，多的都在最底下、没亮，上面几行一样（数字没读出来的不管）。没认出名字的太多了，本来就不能用。"""
    n = len(part["rows"])
    return (n <= len(whole["rows"]) and n < len(whole["rows"]) + whole["missing"] and whole["missing"] <= MAX_MISSING and not any(row[2] for row in whole["rows"][n:])
            and all(a[0] == b[0] and bool(a[2]) == bool(b[2]) and (a[1] == b[1] or None in (a[1], b[1])) for a, b in zip(whole["rows"], part["rows"])))


def _unlit(value: Mapping[str, Any]) -> bool:
    """亮着的羁绊一大半没读出是几个人：整栏挪了位置之类，什么阵容都对得上，看了也白看。"""
    lit = [n for _, n, active in value["rows"] if active]
    return len(lit) > 1 and 2 * lit.count(None) > len(lit)


def _panels(found: Sequence[Span], t0: float, t1: float, crew: int, table: TraitTable, covered: bool = False) -> tuple[tuple[TraitPanel, float], ...]:
    """这回合最像“打的时候那一套”的羁绊栏：越靠后、停留越久的越可信，最多给两份。有完整的就不用缺行的，翻到第二页的、数字没读出来的不用。"""
    total: dict[TraitPanel, float] = {}
    middle = t0 + 0.4 * (t1 - t0)
    found = [s for s in found if s.t0 < t1 and s.t1 > t0 and not _second_page(s.value, crew, table) and not _unlit(s.value)]
    for whole_only in (True, False):
        for span in found:
            if span.value["missing"] > (0 if whole_only else MAX_MISSING):
                continue
            late = max(0.0, min(span.t1, t1) - max(span.t0, middle))
            early = max(0.0, min(span.t1, middle) - max(span.t0, t0))
            weight = late + 0.1 * early
            if weight > 0:
                panel = _panel(span.value, covered)
                total[panel] = total.get(panel, 0.0) + weight
        if total:
            break
    kinds: list[tuple[TraitPanel, float]] = []
    for panel, weight in sorted(total.items(), key=lambda kv: -kv[1]):
        for k, (seen, so_far) in enumerate(kinds):
            both = _together(seen, panel)
            if both:
                kinds[k] = both, so_far + weight
                break
        else:
            kinds.append((panel, weight))
    whole = sum(total.values())
    best = sorted(kinds, key=lambda kv: -kv[1])[:2]
    return tuple((panel, round(w / whole, 3)) for panel, w in best if w >= 0.1 * whole)


def _together(a: TraitPanel, b: TraitPanel) -> TraitPanel | None:
    """两份羁绊栏只差在有的数字没读出来：互相补全。哪里真的不一样就是 None。"""
    other = {row.trait: row for row in b.rows}
    if (a.hidden, a.missing, a.covered, len(a.rows)) != (b.hidden, b.missing, b.covered, len(b.rows)):
        return None
    rows = []
    for row in a.rows:
        twin = other.get(row.trait)
        if twin is None or twin.active != row.active or (None not in (row.count, twin.count) and row.count != twin.count):
            return None
        rows.append(twin if row.count is None else row)
    return TraitPanel(tuple(rows), a.hidden, a.missing, a.covered)


def likely_comp(units: Iterable[str], snap: Snapshot, core: Iterable[str] = ()) -> tuple[str, int]:
    """场上这些英雄最像 MetaTFT 的哪个阵容，有几个对得上。都不像时返回 ("", 0)。

    core：装备最多、伤害最高的英雄。前排和凑羁绊的常常好几个阵容都一样，差别在谁是主 C：
    主 C 不在场上的阵容不算，装备、伤害在它的主 C 和主坦身上的优先。"""
    board, core = set(units), set(core)
    best: tuple[float, int, str] = (0.0, 0, "")
    if len(board) < MIN_FOR_COMP:
        return "", 0
    for comp in snap.visible_comps():
        hits = len(board & set(comp.units))
        score = 0.6 * hits / len(board) + 0.4 * hits / max(1, len(set(comp.units)))
        if score < COMP_LIKENESS or comp.units[0] not in board:
            continue
        if core:
            score += CARRY_COUNTS * len(core & set(comp.carries)) / len(core)
        best = max(best, (round(score, 4), hits, comp.id))
    return best[2], best[1]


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


def build(readings: Sequence[Reading], snap: Snapshot, table: TraitTable, end: float, live: float | None = None) -> list[Game]:
    """live：正打到第几秒（now.py）。看完整局再算的不给。"""
    readings = sorted(readings, key=lambda r: r.t)
    covered = _covered(spans(readings, "traits", end))
    games = []
    timelines = split_rounds(readings, end)
    for i, timeline in enumerate(timelines):
        start = timeline[0].t0
        stop = timelines[i + 1][0].t0 if i + 1 < len(timelines) else end
        part = [r for r in readings if start - 1 <= r.t < stop]
        over = game_over(part, timeline[-1].t0, stop)
        if over is not None:       # 出局以后再跳出来的回合是别人的；回大厅、排队时乱认的，下一局刚开始的，都不算
            timeline = [s for s in timeline if s.t0 < over] or timeline[:1]
            stop = over
            part = [r for r in part if r.kind == "result" or r.t <= over + AFTERMATH]
        games.append(_build_one(timeline, part, snap, table, stop, over is not None, covered, live))
    return games


def head_count(readings: Iterable[Reading], t0: float, t1: float) -> tuple[int, int, float] | None:
    """这回合备战时棋盘上的大字“6/6”：(场上人数, 人口, 看到的时间)。没看到是 None。

    要打起来时，传送门的光会盖住前面那个数字，“8/8”读成“2/8”：人口按最后看到的，人数取同样人口里最多的。
    换人时会先多放一个上去，写成红的“7/6”：开打时最多还是 6 个。"""
    seen = [(r.value, r.t) for r in readings if r.kind == "units" and t0 <= r.t < t1 - STAGE_LAG]
    if not seen:
        return None
    cap = seen[-1][0][1]
    on, when = max((min(value[0], cap), t) for value, t in seen if value[1] == cap)
    return on, cap, when


def teams(readings: Iterable[Reading], timeline: Sequence[Span]) -> list[list[Reading]]:
    """每回合打完时看到的伤害统计。一回合可能有好几份：光标、说明框会挡住几行。

    打完时弹出来最多 5 秒，有时拖到下一回合开头；备战、选秀的时候也可以自己点开来看。所以这两种时候看到的都是上一次打的。"""
    out: list[list[Reading]] = [[] for _ in timeline]
    starts = [s.t0 for s in timeline]
    for r in readings:
        if r.kind != "team":
            continue
        k = bisect_right(starts, r.t) - 1
        if k >= 0 and (carousel(timeline[k].value) or r.t - starts[k] < min(PLANNING, timeline[k].seconds / 2)):
            k = next((j for j in range(k - 1, -1, -1) if not carousel(timeline[j].value)), -1)
        if k >= 0:
            out[k].append(r)
    return out


def carousel(stage: str) -> bool:
    """选秀的回合：2-4、3-4……不打。"""
    a, b = stage_key(stage)
    return a > 1 and b == 4


def is_mine(seen: Reading, panel: TraitPanel, table: TraitTable, away: bool = False) -> bool:
    """一份伤害统计里是不是自己的英雄。打完了去看别人的棋盘，里面就是别人的，他们的羁绊多半不在自己的羁绊栏里。
    away：那时看不见自己的底栏。选装备、切画面的时候也看不见，所以不能都当成别人的，只是卡得严一些。

    拿 19.2b 的 56 个阵容两两比过（各取 5 到 9 个英雄，自己的少认出几个）：自己的都有一半以上对得上，别人的 97% 没有。
    在真实录像里量过：看不见底栏时，自己的几乎都有七成以上，别人的几乎都没有。"""
    counts = Counter(t for u in {u for u, _ in seen.value} for t in table.units.get(u, ()))
    shown = {table.alias.get(row.trait, row.trait): row.count for row in panel.rows}
    fits = sum(min(n, shown[t] or n) for t, n in counts.items() if t in shown)
    return sum(u in table.units for u, _ in seen.value) < MIN_FOREIGN or fits >= (AWAY_FITS if away else MINE_FITS) * sum(counts.values()) - 1e-9


def _spare(found: Sequence[Reading], size: int) -> int | None:
    """场上 size 个人，伤害统计里看得最全的那一份还差几个没认出来。两个同名的是两行。没看到伤害统计是 None。

    不按行数算：有的羁绊自己也打伤害，占一行，头像的位置是羁绊的标志。"""
    seen = [sum(bool(unit) for unit, _ in r.value) for r in found]
    return min((max(0, size - known) for known in seen if known), default=None)


def fighters(found: Sequence[Reading], known: Collection[str]) -> dict[str, int]:
    """一回合的几份伤害统计合成一份：英雄 → 几星，伤害高的在前。

    星级照后看到的：刚弹出来那一下边框还在闪，一星会看成两星。上了两个同名的，照两个都看得到的那份，记星级高的。"""
    out: dict[str, int] = {}
    rows: dict[str, int] = {}
    # 顺序照看得最全的那一份，别的份里多出来的补在后面
    for r in sorted(found, key=lambda r: -sum(bool(unit) for unit, _ in r.value)):
        out |= {unit: 1 for unit, _ in r.value if unit in known and unit not in out}
    for r in found:
        for unit, stars in ((u, [s or 1 for v, s in r.value if v == u]) for u in out):
            if len(stars) >= max(1, rows.get(unit, 0)):
                rows[unit], out[unit] = len(stars), max(stars)
    return out


def _build_one(timeline: list[Span], readings: list[Reading], snap: Snapshot, table: TraitTable, end: float, over: bool, covered: bool, live: float | None) -> Game:
    level = levels(readings, end)
    health, bar = healths(readings, end), spans(readings, "bar", end)
    traits = _full_height(spans(readings, "traits", end), spans(readings, "units", end))
    after_fight = teams(readings, timeline)
    alive = math.inf if live is None else live
    items = benches(readings, end, alive)
    results = [r.value for r in readings if r.kind == "result"]
    last = max(reversed(results), key=clearness, default={})
    final = tuple(u for u in last.get("units", ()) if u in table.units)
    cost, starts = {u.id: u.cost for u in snap.units.values()}, [s.t0 for s in timeline]
    events, shops = shop_events(readings, starts, cost), [r for r in readings if r.kind == "shop"]
    gold = purse(readings, events, cost, end)
    more = gains(gold, events, cost)
    paid = [(s.t0, seen := seen_from(s.t0, t1, bar), income(more, s.value, s.t0, seen)) for s, t1 in zip(timeline, [*starts[1:], end])]
    sold = sales(more, paid, bar, [found[0].t for found in after_fight if found])
    picks = choices(readings, end, snap.name)
    augments = match_picks(picks, readings, end)
    changing = next((p.t1 for p in picks if SHUFFLER in (p.picked or "")), -math.inf if any(SHUFFLER in a for a in augments) else math.inf)
    shuffles = [t for t in starts if t > changing]
    used = item_events(readings, snap, end, shuffles, alive)
    emblems = emblem_traits(snap)
    rounds: list[Round] = []
    clues: list[Clue | None] = []
    counted: list[int] = []        # 看到的场上人数，没看到是 0
    pending: Counter[str] = Counter()            # 上一次推棋盘以后买的
    maybe: list[ShopEvent] = []
    worn: Counter[str] = Counter()
    top_level = extra = 0          # extra：人口比等级多几个（海克斯、金铲铲冠冕给的）
    for k, span in enumerate(timeline):
        t0, t1 = span.t0, timeline[k + 1].t0 if k + 1 < len(timeline) else end
        current, shown = longest(level, t0, t1), head_count(readings, t0, t1)
        # 选秀那回合不打，棋盘没动过
        panels = () if carousel(span.value) else _panels(traits, t0, t1, shown[0] if shown else current or 0, table, covered)
        own = [x for x in after_fight[k] if not panels or any(is_mine(x, panel, table, at(bar, x.t) is False) for panel, _ in panels)]
        r = Round(span.value, t0, t1, fought=fighters(own, table.units), panel=panels[0][0] if panels else None)
        if current is not None:
            before, top_level = top_level, max(top_level, current)       # “时间跳跃”一次能升三四级
            began = at(level, t0 + STAGE_LAG)
            r.level_start = began if began is not None and before <= began <= top_level else before
        r.level = top_level or None
        r.level_start = r.level_start or r.level
        # 发完钱、还没花也没卖的时候有几块。没看到发钱的，按刚看得到界面的时候算；整回合没看到就是不知道
        _, seen, pay = paid[k]
        if pay:
            r.gold_start = pay.before + pay.gold
        elif seen is not None:
            r.gold_start = next((g.value for g in gold if g.t1 > seen + SETTLE and g.t0 < t1 - STAGE_LAG), None)
        r.gold_end = at(gold, t1 - REFRESH_BEFORE)
        r.offers = offers(events, shops, level, t0, t1)
        r.sales = [x for x in sold if t0 <= x.t < t1]
        state = longest(health, t0, t1)
        r.health, r.rank = state if state else (None, None)
        trades = [e for e in events if t0 <= e.t < t1 or (k == 0 and e.t < t0)]
        r.rolls = sum(e.kind == "roll" for e in trades)
        r.bought = [e for e in trades if e.kind == "buy"]
        r.items = [e for e in used if t0 <= e.t < t1 or (k == 0 and e.t < t0)]
        left = at(items, t1 - 0.5)
        r.bench = left
        for event in r.items:
            trait = emblems.get(event.item)
            if trait and event.kind in ("gain", "craft"):
                worn[trait] += 1
        for item in r.bench or ():      # 从录像一半开始看时，装备栏里原来就有的
            if item in emblems and not worn[emblems[item]]:
                worn[emblems[item]] += 1

        count = 0              # 没看到就当满员
        if shown:
            count, cap, when = shown
            extra = max(0, cap - (at(level, when + STAGE_LAG) or cap))
        counted.append(count)
        r.size = max(count or (r.level + extra if r.level else 0), len(r.fought)) or None
        last_change = max((s.t0 for s in traits if t0 <= s.t0 < t1), default=t0)
        r.set_at = max(t0 + PLANNING, last_change + 1)
        placed = r.set_at
        if live is not None and t0 <= live < t0 + PLANNING:      # 这回合还在备战：羁绊栏、人数最后一次变了以后才买的，还没上场
            placed = max([last_change, *(x.t for x in readings if x.kind == "units" and t0 <= x.t < t1)]) + 1
        pending += Counter(e.unit for e in r.bought if e.t <= placed)
        maybe += [e for e in trades if e.kind == "maybe" and e.t <= placed]
        if panels and r.size:
            clues.append(Clue(panels, r.size, dict(pending), tuple(worn.elements()),
                              tuple(u for e in maybe for u in e.options),
                              tuple(dict.fromkeys((*r.fought, *(final if k + 1 == len(timeline) else ())))), _spare(own, r.size)))
            pending, maybe = Counter(), []
        else:
            clues.append(None)
        pending += Counter(e.unit for e in r.bought if e.t > placed)
        maybe += [e for e in trades if e.kind == "maybe" and e.t > placed]
        rounds.append(r)

    previous: BoardGuess | None = None
    for r, guess, count, clue in zip(rounds, solve_game(clues, table), counted, clues):
        if guess is None and r.fought and len(r.fought) >= min(r.size or 0, TEAM_ROWS):       # 没有羁绊栏，但是打完时能显示的都看到了
            seen_all = tuple(sorted(r.fought, key=lambda u: -table.cost[u]))
            guess = BoardGuess(seen_all, dict.fromkeys(seen_all, 1.0), seen=seen_all)
        r.board = guess
        if guess is None:
            continue
        r.unseen = max(0, count - len(guess.units))
        if clue is not None and clue.spare is not None:       # 伤害统计里每行都认得出谁：人数多出来的是重名的，不是没看到
            r.unseen = min(r.unseen, max(0, clue.spare - sum(u not in r.fought for u in guess.units)))
        if previous is not None:
            r.entered = tuple(u for u in guess.units if u not in previous.units)
            r.left = tuple(u for u in previous.units if u not in guess.units)
        r.comp, r.comp_hits = likely_comp(guess.units, snap, tuple(r.fought)[:1])
        previous = guess
    _settle_maybe(rounds, events)
    _settle_stars(rounds)

    game = Game(rounds, gold=gold)
    game.picks = picks
    for pick in game.picks:      # 回合号一秒才看一次，取选到一半的时候
        middle = (pick.t0 + pick.t1) / 2
        pick.stage = next((r.stage for r in reversed(rounds) if r.t0 <= middle), rounds[0].stage)
    game.augments = augments
    match_items(game.picks, readings)
    game.copies = dict(Counter(e.unit for r in rounds for e in r.bought))
    # 出局那一下只看得到一眼，后面跟着的数又常常认错，整理血量时会当成闪了一下去掉，所以照原来的读数找。
    # 血量没了以后，自己那一行还会往上跳：排第几照刚没的那一眼
    dead = next((r.value for r in readings if r.kind == "health" and r.t >= end and r.value[0] <= 0), None) if over else None
    left, rank = dead or (health[-1].value if health else (None, None))
    game.last_rank = rank
    game.place = results[-1]["place"] if results else top_two(left, rank) if over and health else None
    game.over = over
    faces = last.get("units", ())
    shown = [(u, stars, tuple(worn)) for u, stars, worn in zip(       # 早先的读数里没有星级和装备
        faces, last.get("stars", [1] * len(faces)), last.get("items", [()] * len(faces)))]
    game.final_board = tuple(x for x in shown if x[0] in final)
    game.final_items = tuple(i for _, _, worn in shown for i in worn)
    game.errands = errands(game, {*final_comp(game, snap)[2], *game.final}, snap)
    _settle_turns(game)
    return game


def _settle_turns(game: Game) -> None:
    """哪几回合是大变阵：比上一个棋盘换上或者换下 MIN_TURN 个以上。为了解锁临时换的人，来和走都不算。"""
    passing = {x for e in game.errands for x in e.passing}
    before = 0                  # 上一个棋盘有几个人
    for r in game.rounds:
        if r.board:
            changed = max(sum((u, r.stage) not in passing for u in who) for who in (r.entered, r.left))
            r.turn = before >= MIN_TURN and changed >= MIN_TURN
            before = len(r.board.units)


def _settle_stars(rounds: list[Round]) -> None:
    """场上每个英雄几星。伤害统计里看到的是准的；这回合没看到，就用以前看到的和按买过几张估的里大的那个。"""
    copies: Counter[str] = Counter()
    known: dict[str, int] = {}
    for r in rounds:
        copies.update(e.unit for e in r.bought if e.t <= r.set_at)
        for u, stars in r.fought.items():      # 够升星的会自己合起来：打的时候几星，手里的张数就不会比这多，买得多的是卖掉过
            copies[u] = min(copies[u], 3 ** stars - 1)
        copies.update(e.unit for e in r.bought if e.t > r.set_at)
        known.update(r.fought)
        r.stars = {u: r.fought.get(u) or max(known.get(u, 1), star_guess(copies[u])) for u in (r.board.units if r.board else r.fought)}


def _settle_maybe(rounds: list[Round], events: Sequence[ShopEvent]) -> None:
    """“买了其中一张”的：这回合（没有的话看下回合）新上场的正好是其中一个，就算买的是它。"""
    for event in events:
        if event.kind != "maybe":
            continue
        k = next((i for i in reversed(range(len(rounds))) if rounds[i].t0 <= event.t), 0)
        for i in range(k, min(k + 2, len(rounds))):
            board = rounds[i].board
            fresh = (board.units if board else ()) if i == 0 else rounds[i].entered
            hits = [u for u in event.options if u in fresh]
            if len(hits) == 1:
                rounds[k].bought.append(ShopEvent(event.t, "buy", hits[0], guessed=True))
                rounds[k].bought.sort(key=lambda e: e.t)
            if hits:
                break


# ---- 存成文件 ----------------------------------------------------------------


def star_guess(copies: int) -> int:
    """按买过几张估星级：3 张两星，9 张三星（野怪掉的、海克斯给的看不到，所以只会估低）。"""
    return 3 if copies >= 9 else 2 if copies >= 3 else 1


def to_dict(game: Game, snap: Snapshot) -> dict[str, Any]:
    """给程序读的结果。id 后面都配了名字，方便直接看。"""
    name = snap.name

    def named(ids: Iterable[str]) -> list[dict[str, str]]:
        return [{"id": i, "name": name(i)} for i in ids]

    rounds = []
    for r in game.rounds:
        rounds.append({
            "stage": r.stage, "t0": round(r.t0, 1), "t1": round(r.t1, 1), "level": r.level,
            "gold": [r.gold_start, r.gold_end], "health": r.health, "rank": r.rank, "rolls": r.rolls,
            "bought": [{"id": e.unit, "name": name(e.unit), "t": e.t, **({"guessed": True} if e.guessed else {})}
                       for e in r.bought],
            "items": [{"kind": e.kind, "id": e.item, "name": name(e.item), "t": e.t} for e in r.items],
            "bench": named(r.bench) if r.bench is not None else None,
            "size": r.size,
            "traits": [{"id": t.trait, "name": name(t.trait), "count": t.count, "active": t.active}
                       for t in r.panel.rows] if r.panel else None,
            "board": [{"id": u, "name": name(u), "chance": r.board.chance.get(u), "seen": u in r.board.seen,
                       "stars": r.stars.get(u, 1)} for u in r.board.units] if r.board else None,
            "damage": [name(u) for u in r.fought],
            "agrees": r.board.agrees if r.board else None,
            "unseen": r.unseen,
            "emblems": named(r.board.emblems) if r.board else [],
            "entered": named(r.entered), "left": named(r.left), "turn": r.turn,
            "comp": {"id": r.comp, "name": snap.comp(r.comp).name, "hits": r.comp_hits} if r.comp else None,
        })
    return {
        "t0": round(game.t0, 1), "t1": round(game.t1, 1), "last_rank": game.last_rank, "place": game.place,
        "final": [{"id": u, "name": name(u), "stars": stars, "items": named(worn)} for u, stars, worn in game.final_board],
        "augments": named(game.augments),
        "errands": [{"goal": {"id": e.goal, "name": name(e.goal)}, "seen": e.seen,
                     "helpers": [{"id": u, "name": name(u), "came": came, "gone": gone} for u, came, gone in e.helpers],
                     "aside": [{"id": u, "name": name(u), "gone": gone, "back": back} for u, gone, back in e.aside]} for e in game.errands],
        "picks": [{"stage": p.stage, "kind": p.kind, "t0": p.t0, "seconds": round(p.t1 - p.t0, 1),
                   "offered": [named(slot) for slot in p.offered], "rerolls": p.rerolls,
                   "picked": {"id": p.picked, "name": name(p.picked)} if p.picked else None} for p in game.picks],
        "rounds": rounds,
    }
