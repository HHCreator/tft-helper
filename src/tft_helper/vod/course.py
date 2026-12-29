"""一局里的起伏：每回合输赢，连胜连败断在哪；前期拿谁过渡，哪些牌好几条路都用得上、先拿着；不顺了以后改不改；血多血少时贪还是稳。

还核对两样选路用的数：大搜凑没凑齐，和算出来的机会（routes.hit_chance）差多少；商店里各费出现的比例，和 routes.ODDS 差多少。
每个定阵点、每次大搜也各写成一行（rows），以后教模型用：只留在自己电脑上，选手用代号。
"""

from __future__ import annotations

import zlib
from collections import Counter
from dataclasses import asdict, dataclass, replace
from statistics import mean, median, median_low
from typing import TYPE_CHECKING, Any, Collection, Iterable, Mapping, Sequence

from tft_helper.data.snapshot import Snapshot
from tft_helper.dev.follow import follow, held, joined
from tft_helper.dev.routes import ODDS, POOL, Hand, Planner, Route, hit_chance, slot_chance
from tft_helper.vod.game import Game, Round, carousel, stage_key
from tft_helper.vod.prep import FITS
from tft_helper.vod.stock import Stock

if TYPE_CHECKING:
    from tft_helper.vod.digest import Digest

RUN = 3                       # 连着赢（输）这么多回合才算连胜（连败）
DOWN = 5                      # 一回合花钱搜这么多次以上算大搜
DRY = 10                      # 一回合搜了这么多次还没凑齐，算没搜到
AHEAD = 3                     # 出事以后看接下来几回合
BEHIND = 6                    # 血量排到这么后面算落后
SPOTS = ("2-2", "2-5", "3-2", "3-5", "4-2")       # 每个定阵点一行，写这几个
FLEXED = ("2-5", "3-2", "3-5")                    # 看手里哪些牌好几条路都用得上
AFTER_CREEPS = ("2-2", "3-2", "4-2")              # 野怪掉的装备这时都捡完了
RANKED = ("3-2", "3-5", "4-2")                    # 看血量排第几
SPLIT = "4-2"                                     # 到这回合按血量分成两半，看贪还是稳
ROLLED_AT = ("4-1", "4-2", "4-3")
CHANCES = (("四成以下", 0.0, 0.4), ("四到七成", 0.4, 0.7), ("七成以上", 0.7, 1.01))
LEAST = 8                                         # 至少这么多次才分开写
LEAST_CARDS = 100                                 # 一级里看到这么多张牌才写各费的比例
BARE, DRIED, SNAPPED, LOW = MISHAPS = (
    "野怪轮以后，最像的那条路一件主要装备都合不出", f"一回合搜了 {DRY} 次以上没凑齐", f"连着 {RUN} 回合以上的胜（败）断了", f"定阵点上血量排第 {BEHIND} 以后")
ROUTED = (BARE, DRIED)                            # 照选路才看得出来的：旧版本的录像不和选路比，没有
USES = {3: "三条都用得上", 2: "两条", 1: "一条", 0: "都用不上"}


@dataclass(frozen=True)
class Beat:
    """一回合的样子。"""

    stage: str
    level: int | None                   # 回合开始时的
    gold: int | None
    health: int | None
    rank: int | None
    streak: int = 0                     # 开打以前连着赢了几回合，负的是连着输
    won: bool | None = None             # 打赢没有。选秀、野怪、最后一回合和没看清血量的是 None
    lost: int = 0                       # 掉了几血


@dataclass(frozen=True)
class Down:
    """一次大搜。追的是谁照搜之前的局面定：新选路列的几条里，哪条的主 C 手里最接近凑齐。不看他后来走了哪条，不然会显得比真的准。"""

    stage: str
    level: int
    gold: int | None                    # 回合开始、结束时几块
    left: int | None
    paid: int                           # 花钱搜了几次
    shops: int                          # 一共看了几批，算上自动刷的
    unit: str
    have: int                           # 搜之前几张
    after: int                          # 搜完几张
    need: int
    chance: float                       # 看这么多批，凑得齐的机会
    most: float                         # 剩下的钱也都拿来搜的话。凑齐了就停手的，真的机会在这两个数中间
    seen: int                           # 商店里见到它几张
    due: float                          # 照概率该见到几张：什么时候停手都不影响这个数

    @property
    def done(self) -> bool:
        return self.after >= self.need


@dataclass(frozen=True)
class Kept:
    """定阵点上手里的一个英雄。"""

    stage: str
    uses: int                           # 新选路列的几条里，几条最后用得上他
    rounds: int                         # 后来又留了几回合
    ended: bool                         # 最后在场上


@dataclass(frozen=True)
class Course:
    beats: tuple[Beat, ...] = ()
    downs: tuple[Down, ...] = ()
    shops: tuple[tuple[int, int, int], ...] = ()                 # (几级, 几费, 商店里抽出来几张)
    bridges: tuple[tuple[int, tuple[str, ...]], ...] = ()        # 每级的最后一个棋盘
    kept: tuple[Kept, ...] = ()
    mishaps: tuple[tuple[str, int], ...] = ()                    # (哪种不顺, 从第几个回合起能改)
    spots: tuple[Mapping[str, Any], ...] = ()                    # 每个定阵点手里有什么，新选路列的几条各多大机会


# ---- 一局 ----------------------------------------------------------------------


def course(game: Game, stock: Sequence[Stock], hands: Sequence[Hand], final: Collection[str], snap: Snapshot, planner: Planner | None) -> Course:
    """planner 是 None（旧版本的录像、没取到阵容详情）时，和选路有关的都没有。"""
    beats = beats_of(game)
    shops = Counter((level, snap.unit_cost(u)) for level, u in _drawn(game, snap))
    out = Course(beats, shops=tuple((*key, n) for key, n in sorted(shops.items())),
                 bridges=tuple({r.level: r.board.units for r in game.rounds if r.board and r.level}.items()))
    if planner is None:
        return replace(out, mishaps=tuple(_mishaps(game, beats, (), hands, snap, None)))
    advice = [follow(planner, hand).routes for hand in hands]
    likes = _likes(game)
    downs = tuple(d for k, r in enumerate(game.rounds) if (d := _down(r, hands[k], stock[min(k + 1, len(stock) - 1)], advice[k], planner)))
    return replace(
        out, downs=downs, kept=tuple(_kept(game, stock, hands, advice, final)), mishaps=tuple(_mishaps(game, beats, downs, hands, snap, planner)),
        spots=tuple(_spot(beats[k], hands[k], likes[k], advice[k], planner) for k, r in enumerate(game.rounds) if r.stage in SPOTS))


def _drawn(game: Game, snap: Snapshot) -> Iterable[tuple[int, str]]:
    """商店里照概率抽出来的牌：(那时几级, 谁)。刚解锁的英雄，第一张固定来在下一批最右一格，不是抽的，不算。"""
    seen: set[str] = set()
    for o in (o for r in game.rounds for o in r.offers):
        units = [u for u in o.units if u]
        if o.level and o.kind != "still":
            yield from ((o.level, u) for u in units if u in seen or not snap.units[u].unlockable)
        seen.update(units)


def beats_of(game: Game) -> tuple[Beat, ...]:
    """每回合的样子，和开打以前连着赢（输）了几回合。"""
    out, streak = [], 0
    for r, after in zip(game.rounds, (*game.rounds[1:], None)):
        now = Beat(r.stage, r.level_start, r.gold_start, r.health, r.rank, streak)
        stage, number = stage_key(r.stage)
        if stage > 1 and number != 7 and not carousel(r.stage) and after is not None:       # 第一阶段和几-7 打的是野怪
            if None in (r.health, after.health):
                streak = 0
            else:
                now = replace(now, won=after.health >= r.health, lost=max(0, r.health - after.health))
                streak = max(streak, 0) + 1 if now.won else min(streak, 0) - 1
        out.append(now)
    return tuple(out)


def _likes(game: Game) -> list[str]:
    """每回合开始时，场上那些人最像哪个阵容：最近一个认得出阵容的棋盘。"""
    out, last = [], ""
    for r in game.rounds:
        out.append(last)
        last = r.comp or last
    return out


def _down(r: Round, hand: Hand, later: Stock, routes: Sequence[Route], planner: Planner) -> Down | None:
    """later：下回合开始时的家底。"""
    offers = [o for o in r.offers if o.kind != "still"]
    level = next((n for n, _ in Counter(o.level for o in offers if o.kind == "roll").most_common(1)), None)       # 搜到一半才升级的，照搜得最多的那一级算
    if r.rolls < DOWN or level not in ODDS:
        return None
    mine = hand.copies or {}
    keys = [k for x in routes if (k := planner.carry(x.comp)) and k.unit not in hand.sealed and mine.get(k.unit, 0) < k.need and ODDS[level][k.cost]]
    if not keys:
        return None
    key = max(keys, key=lambda k: mine.get(k.unit, 0) / k.need)          # 一样近的，照新选路的先后
    have, gone = mine.get(key.unit, 0), planner.usual[key.unit]
    others = planner.others(key.unit, sum(u.cost == key.cost and u.unlockable and u.id not in hand.sealed and u.id != key.unit for u in planner.snap.units.values()))
    bought = [e.t for e in r.bought if e.unit == key.unit]
    seen, due = 0, 0.0
    for o in (o for o in offers if o.level in ODDS):
        seen += o.units.count(key.unit)
        due += sum(map(bool, o.units)) * slot_chance(o.level, key.cost, POOL[key.cost] - gone - have - sum(t < o.t for t in bought), others)
    chance, most = (hit_chance(level, key.cost, key.need, len(offers) + more, have, round(gone, 2), others) for more in (0, (r.gold_end or 0) // 2))
    return Down(r.stage, level, r.gold_start, r.gold_end, r.rolls, len(offers), key.unit, have, max(have + len(bought), later.copies.get(key.unit, 0)),
                key.need, round(chance, 3), round(most, 3), seen, round(due, 2))


def _kept(game: Game, stock: Sequence[Stock], hands: Sequence[Hand], advice: Sequence[Sequence[Route]], final: Collection[str]) -> Iterable[Kept]:
    mine = [{u for u, n in s.copies.items() if n} for s in stock]
    for k, r in enumerate(game.rounds):
        if r.stage in FLEXED and advice[k]:
            for u in sorted(held(hands[k])):
                last = max((j for j in range(k, len(mine)) if u in mine[j]), default=k)
                yield Kept(r.stage, sum(u in x.comp.units for x in advice[k]), last - k, u in final)


def _mishaps(game: Game, beats: Sequence[Beat], downs: Sequence[Down], hands: Sequence[Hand], snap: Snapshot, planner: Planner | None) -> Iterable[tuple[str, int]]:
    dried = {d.stage for d in downs if d.paid >= DRY and not d.done}
    for k, (now, hand, like) in enumerate(zip(beats, hands, _likes(game))):
        if (planner is not None and now.stage in AFTER_CREEPS and like in planner.stats and sum((*hand.built.values(), *hand.parts.values())) >= 2
                and not any(rate >= FITS for _, rate in planner.items(snap.comp(like), hand))):
            yield BARE, k
        if now.stage in RANKED and (now.rank or 0) >= BEHIND:
            yield LOW, k
        if now.stage in dried:
            yield DRIED, k + 1
        if abs(now.streak) >= RUN and now.won is not None and now.won != (now.streak > 0):
            yield SNAPPED, k + 1


def _spot(now: Beat, hand: Hand, like: str, routes: Sequence[Route], planner: Planner) -> Mapping[str, Any]:
    """只写这回合开始时就知道的。place 是把手里几张牌算进去的预计名次，新选路列的时候不算它。"""
    known = {name: value for name, value in asdict(now).items() if name not in ("won", "lost")}
    return {
        **known, "copies": {u: n for u, n in (hand.copies or {}).items() if n}, "on": sorted(hand.on),
        "built": dict(hand.built), "parts": dict(hand.parts), "augments": sorted(hand.augments),
        "sealed": sorted({u for x in routes for u in planner.main(x.comp) if u in hand.sealed}), "like": like,
        "routes": [{"comp": x.comp.id, "name": x.comp.name, "score": round(x.score, 2), "joined": joined(hand, x.comp),
                    "place": round(planner.route(x.comp, hand, x.items, x.fit, ready=x.ready).place, 2),
                    "keys": {s.key.unit: [s.have, s.key.need, round(s.chance, 3)] for s in x.keys}} for x in routes],
    }


# ---- 存成一行一行的 --------------------------------------------------------------


def rows(digests: Sequence[Digest], snap: Snapshot) -> tuple[list[dict[str, Any]], list[dict[str, Any]]]:
    """(每个定阵点一行, 每次大搜一行)。选手写代号，同一个人在哪一批里都一样；局写是这一批的第几局。"""
    spots, downs = [], []
    for i, d in enumerate(digests, 1):
        if d.course is None or d.half:
            continue
        checked = any(c.name == "名次" for c in d.checks)
        said = {"game": i, "player": f"{zlib.crc32(d.player.encode()) & 0xffff:04x}", "patch": f"早于 {snap.patch}" if d.old else snap.patch}
        end = {"went": d.comp, "settled": d.settled, "final": d.place, "final_from": "记录" if checked else "画面" if d.place else ""}
        spots += [{**said, **spot, **end} for spot in d.course.spots]
        downs += [{**said, **asdict(down), "done": down.done, **end} for down in d.course.downs]
    return spots, downs


# ---- 很多局合起来看 --------------------------------------------------------------


def coursed(digests: Sequence[Digest], snap: Snapshot, planner: Planner | None) -> list[str]:
    """一局里的起伏，十来行。"""
    found = [d for d in digests if d.course]
    if not found:
        return []
    now = [d for d in found if not d.old]
    return ["一局里的起伏：", *_fought(found), *_streaks(found), *_bridged(now, snap, planner), *_flexible(now), *_reacted(found), *_turned(now, snap, planner),
            *_greedy(found), *_dug(now), *_stocked(found)]


def _fought(found: Sequence[Digest]) -> list[str]:
    seen: dict[int, list[Beat]] = {}
    for b in (b for d in found for b in d.course.beats if b.won is not None):
        seen.setdefault(stage_key(b.stage)[0], []).append(b)
    said = [f"{stage} 阶段赢 {mean(b.won for b in got):.0%}、输一回合掉 {mean(lost):.0f} 血" for stage, got in sorted(seen.items())
            if len(got) >= LEAST and (lost := [b.lost for b in got if not b.won])]
    return [f"  每回合输赢（看得清血量的 {sum(map(len, seen.values()))} 回合）：{'，'.join(said)}"] if said else []


def _streaks(found: Sequence[Digest]) -> list[str]:
    """连胜、连败断了以后，金币和血比没断的差多少。"""
    out = []
    for word, side in (("胜", 1), ("败", -1)):
        groups: dict[bool, list[tuple[int, int]]] = {True: [], False: []}
        stages: Counter[int] = Counter()
        for beats in (d.course.beats for d in found):
            for k, b in enumerate(beats):
                if b.streak * side < RUN or b.won is None:
                    continue
                snapped = b.won != (side > 0)
                stages[stage_key(b.stage)[0]] += snapped
                later = beats[k + AHEAD] if k + AHEAD < len(beats) else None
                if later and None not in (b.gold, b.health, later.gold, later.health):
                    groups[snapped].append((later.gold - b.gold, later.health - b.health))
        if all(len(got) >= LEAST for got in groups.values()):
            said = [f"{name}的 {len(got)} 次，{AHEAD} 回合以后金币 {mean(g for g, _ in got):+.0f}、血 {mean(h for _, h in got):+.0f}"
                    for name, got in (("断了", groups[True]), ("没断", groups[False]))]
            out.append(f"  连{word} {RUN} 回合以上：{'；'.join(said)}。断在 " + "、".join(f"{stage} 阶段 {n} 次" for stage, n in sorted(stages.items()) if n))
    return out


def _bridged(found: Sequence[Digest], snap: Snapshot, planner: Planner | None) -> list[str]:
    """每级最后一个棋盘，和 MetaTFT 里走最后那条路的人这一级常上的几个重合几个；同一个阵容有好几局的，写高手自己常拿谁过渡。"""
    if planner is None:
        return []

    def usual(comp_id: str, level: int) -> set[str]:
        rates = planner.stats[comp_id].early.get(level, {}) if comp_id in planner.stats else {}
        return set(sorted(rates, key=lambda u: (-rates[u], u))[:level])

    seen: dict[int, list[tuple[int, float]]] = {}
    used: dict[str, dict[int, list[tuple[str, ...]]]] = {}
    for d in found:
        for level, units in d.course.bridges if d.comp else ():
            used.setdefault(d.comp, {}).setdefault(level, []).append(units)
            others = [team for c in planner.comps if c.id != d.comp and (team := usual(c.id, level))]
            if others and (his := usual(d.comp, level)):
                seen.setdefault(level, []).append((len(his & set(units)), mean(len(team & set(units)) for team in others)))
    said = [f"{level} 级 {mean(n for n, _ in got):.1f} 个（和别的路 {mean(n for _, n in got):.1f} 个）" for level, got in sorted(seen.items()) if len(got) >= LEAST]
    out = [f"  每级最后一个棋盘，和 MetaTFT 里走最后那条路的人这时常上的重合几个：{'，'.join(said)}"] if said else []
    for comp_id, levels in sorted(used.items(), key=lambda x: -max(map(len, x[1].values()))):
        lines = []
        for level in (5, 6, 7):
            boards = levels.get(level, [])
            often = [(u, n) for u, n in Counter(u for units in boards for u in units).most_common() if 2 * n > len(boards)]
            if 2 * len(boards) >= LEAST and often:
                lines.append(f"{level} 级 " + "、".join(f"{snap.short_name(u)} {n}/{len(boards)}" for u, n in often))
        if lines:
            out.append(f"    {snap.comp(comp_id).name}：{'；'.join(lines)}")
    return out


def _flexible(found: Sequence[Digest]) -> list[str]:
    """手里的牌，新选路列的三条里几条用得上：好几条都用得上的，是不是真的留得更久、更常用到最后。"""
    kept = [x for d in found for x in d.course.kept]
    if not kept:
        return []
    hands = []
    for stage in FLEXED:
        spots = [s for d in found for s in d.course.spots if s["stage"] == stage and s["routes"]]
        if spots:
            counts = "、".join(f"{word} {sum(x.stage == stage and x.uses == n for x in kept) / len(spots):.1f} 个" for n, word in USES.items())
            hands.append(f"{stage} {counts}，一半以上是它的人的有 {mean(sum(x['joined'] for x in s['routes']) for s in spots):.1f} 条")
    later = [f"{word}的 {mean(x.ended for x in got):.0%}（又留了 {median(x.rounds for x in got):g} 回合）" for n, word in USES.items()
             if (got := [x for x in kept if x.uses == n])]
    return [f"  手里的牌，新选路列的三条里几条用得上（一局平均）：{'；'.join(hands)}", f"    后来最后在场上的：{'，'.join(later)}"]


def _reacted(found: Sequence[Digest]) -> list[str]:
    """不顺以后，接下来几回合里大变阵、换路的有几成，和同一回合没出事的局比。"""
    def changed(d: Digest) -> dict[int, bool]:
        """从第几个回合起的几回合里变没变。"""
        order = {b.stage: k for k, b in enumerate(d.course.beats)}
        big = {order[t.stage] for t in d.moves if t.big or t.gear}
        return {k: not big.isdisjoint(range(k, k + AHEAD)) for k in range(len(order) - AHEAD + 1)}

    out = []
    for word in MISHAPS:
        games = [(d, {k for name, k in d.course.mishaps if name == word}, changed(d)) for d in found if not (d.old and word in ROUTED)]
        clean: dict[str, list[bool]] = {}
        for d, bad, now in games:
            for k in now.keys() - bad:
                clean.setdefault(d.course.beats[k].stage, []).append(now[k])
        pairs = [(now[k], mean(clean[stage])) for d, bad, now in games for k in bad & now.keys() if (stage := d.course.beats[k].stage) in clean]
        if len(pairs) < LEAST:
            continue
        hit, spared = ([d.place for d, bad, _ in games if d.place and bool(bad) == side] for side in (True, False))
        out.append(f"    {word}（{len(pairs)} 次）：接下来 {AHEAD} 回合里大变阵或者换路的 {mean(a for a, _ in pairs):.0%}，同一回合没出这事的 {mean(b for _, b in pairs):.0%}"
                   + (f"；出过这事的局最后平均第 {mean(hit):.2f}，别的第 {mean(spared):.2f}" if hit and spared else ""))
    return ["  不顺以后变不变：", *out] if out else []


def _turned(found: Sequence[Digest], snap: Snapshot, planner: Planner | None) -> list[str]:
    """换了一条路的，新的那条是更能吃鸡还是更稳：刚出过事的，和别的时候换的。"""
    groups: dict[bool, list[tuple[float, float, int]]] = {True: [], False: []}
    for d in found if planner is not None else ():
        order = {b.stage: k for k, b in enumerate(d.course.beats)}
        for t in (t for t in d.moves if t.gear):
            a, b = snap.comp(t.before), snap.comp(t.after)
            if None not in (a.top4, a.win, b.top4, b.win):
                just = any(0 <= order[t.stage] - k < AHEAD for _, k in d.course.mishaps)
                groups[just].append((b.top4 - a.top4, b.win - a.win, planner.level(b) - planner.level(a)))
    said = [f"{word} {len(got)} 次，MetaTFT 里新的那条前四 {100 * mean(x[0] for x in got):+.1f} 点、吃鸡 {100 * mean(x[1] for x in got):+.1f} 点，"
            f"换到更晚大搜的 {sum(x[2] > 0 for x in got)} 次、更早的 {sum(x[2] < 0 for x in got)} 次"
            for word, got in (("刚出过事的", groups[True]), ("别的时候", groups[False])) if got]
    return [f"  换到另一条路的：{'；'.join(said)}"] if said else []


def _greedy(found: Sequence[Digest]) -> list[str]:
    """到 4-2 时血多的一半和少的一半：搜了几次、有几成升 9、最后前四和吃鸡各几成。"""
    got = [(b.health, d) for d in found if d.place for b in d.course.beats if b.stage == SPLIT and b.health is not None]
    if len(got) < 2 * LEAST:
        return []
    middle, said = median_low(hp for hp, _ in got), []
    for word, group in ((f"血比 {middle} 多的", [d for hp, d in got if hp > middle]), ("别的", [d for hp, d in got if hp <= middle])):
        if group:
            rolls = [sum(r.times for r in d.tempo.rolls if r.stage in ROLLED_AT) for d in group]
            said.append(f"{word} {len(group)} 局：{ROLLED_AT[0]} 到 {ROLLED_AT[-1]} 搜 {median(rolls):g} 次，{mean(bool(d.tempo.reached(9)) for d in group):.0%} 升到 9，"
                        f"前四 {mean(d.place <= 4 for d in group):.0%}，吃鸡 {mean(d.place == 1 for d in group):.0%}")
    return [f"  贪还是稳，看 {SPLIT} 的血：{'；'.join(said)}"]


def _dug(found: Sequence[Digest]) -> list[str]:
    downs = [x for d in found for x in d.course.downs]
    if not downs:
        return []
    said = [f"{word}的 {len(got)} 次凑齐 {mean(x.done for x in got):.0%}（算的是 {mean(x.chance for x in got):.0%}，剩下的钱也搜掉 {mean(x.most for x in got):.0%}）"
            for word, low, high in CHANCES if (got := [x for x in downs if low <= x.chance < high])]
    return [f"  大搜 {len(downs)} 次，追的是搜之前最接近凑齐的主 C。算出来的机会{'；'.join(said)}。"
            f"照概率一共该见到 {sum(x.due for x in downs):.0f} 张，见到了 {sum(x.seen for x in downs)} 张"]


def _stocked(found: Sequence[Digest]) -> list[str]:
    """商店里各费出现的比例，后面是选路用的。"""
    seen: dict[int, Counter[int]] = {}
    for d in found:
        for level, cost, n in d.course.shops:
            seen.setdefault(level, Counter())[cost] += n
    said = [f"{level} 级（{count.total()} 张）" + "、".join(f"{cost} 费 {count[cost] / count.total():.0%}/{ODDS[level][cost]:.0%}" for cost in ODDS[level])
            for level, count in sorted(seen.items()) if level in ODDS and count.total() >= LEAST_CARDS]
    return [f"  商店里各费的比例（见到的/选路用的）：{'；'.join(said)}"] if said else []
