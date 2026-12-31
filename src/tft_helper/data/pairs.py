"""棋子搭配：两个英雄一起上、一个英雄配某档羁绊、一个英雄带某件装备，平均名次比平时好多少。

两份数据，都是打完时的棋盘：

- 全部（final）：tactics.tools 的 Explorer，不管最后几级，局数最多；
- 低人口（early）：MetaTFT 的 Explorer 里最后停在 5 到 7 级的，还分一星和两星以上。看过渡时的搭配用它，更像那时候的棋盘。

怎么读：gain 是“一起在场时的平均名次 − 这个英雄自己的平均名次”，负数 = 更好。高费、高档的羁绊多半只有发育好的人才凑得出来，
和谁一起看都好，所以另外给 beyond：再减去对方本身好多少，剩下的才是两个人合不合。局数少的靠不住，用的时候看 count。

load_pairs 只读本机存好的，不联网；fetch_pairs 去取一整份存下来（两个网站各一两百个小请求，约 40 秒）；
around_tactics、around_metatft 只取一个英雄（或者几个条件）的。不碰界面。
"""

from __future__ import annotations

import time
from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Callable, Mapping, NamedTuple, Sequence

from tft_helper.data.metatft import API, MetaTftClient, MetaTftError
from tft_helper.data.snapshot import Snapshot
from tft_helper.data.tactics import Ids, SiteError, TacticsClient, rank_group, trait_filter, unit_filter
from tft_helper.kit.cache import cache_dir, cache_path, read_cache, write_cache

EVERYONE = 4.5                 # 所有人的平均名次
EARLY_LEVELS = (5, 6, 7)       # 低人口：最后停在这几级的
LEAST = 100                    # 一起出现不到这么多局的不留：平均名次的误差就有 0.2 以上
LEAST_UNIT = 1000              # 一个英雄总共不到这么多局的，不去取
WORKERS = 4                    # 对一个网站最多同时几个请求
SPOILED = 0.1                  # 超过这么多请求没成，这一份就不要了
KEEP = 2 * 86400               # 存好的一份用这么久，再取新的

Stat = tuple[int, float]       # (局数, 平均名次)
TraitAt = tuple[str, int]      # (羁绊, 第几档，从 1 数)


class Link(NamedTuple):
    """一个英雄和另一样东西（英雄、某档羁绊、装备）一起出现时怎么样。"""

    gain: float        # 平均名次比这个英雄自己的平均好多少，负数 = 更好
    count: int         # 多少局
    beyond: float      # 再减去对方本身好多少：负数 = 两个凑一起比各自该有的更好。装备没有这一项，和 gain 一样
    avg: float         # 一起出现时的平均名次
    share: float       # 这个英雄在场的局里，有多少是这样


@dataclass(frozen=True)
class Around:
    """满足某个条件（多半是有某个英雄在场）的棋盘：一共多少局，还有谁、开了什么羁绊、他带什么装备。"""

    base: Stat
    mates: Mapping[str, Stat] = field(default_factory=dict)
    traits: Mapping[TraitAt, Stat] = field(default_factory=dict)
    items: Mapping[str, Stat] = field(default_factory=dict)


@dataclass(frozen=True)
class Totals:
    """不加条件时：每个英雄、每档羁绊一共多少局、平均名次。"""

    base: Stat = (0, EVERYONE)
    units: Mapping[str, Stat] = field(default_factory=dict)
    traits: Mapping[TraitAt, Stat] = field(default_factory=dict)


@dataclass(frozen=True)
class PairSet:
    """一份搭配数据。查不到、局数太少的都返回 None。"""

    source: str = ""                                                       # 哪个网站
    patch: str = ""                                                        # 19.2b
    made: float = 0.0                                                      # 什么时候取的（时间戳）
    totals: Totals = field(default_factory=Totals)
    units: Mapping[str, Around] = field(default_factory=dict)              # 英雄 → 他在场的棋盘，不管几星
    ones: Mapping[str, Around] = field(default_factory=dict)               # 他是一星的（只有低人口那份有，只有羁绊）
    twos: Mapping[str, Around] = field(default_factory=dict)               # 他是两星以上的

    def __bool__(self) -> bool:
        return bool(self.units)

    def mate(self, unit: str, other: str) -> Link | None:
        """和另一个英雄一起上。"""
        around = self.units.get(unit)
        return link(around, around.mates.get(other), self.totals.units.get(other), self.totals) if around else None

    def trait(self, unit: str, trait: str, level: int, star: int = 0) -> Link | None:
        """这档羁绊开着时。star：0 不管几星，1 一星，2 两星以上；这份数据不分星级时，写了几星也按不管几星的给。"""
        around = {1: self.ones, 2: self.twos}.get(star, {}).get(unit) or self.units.get(unit)
        return link(around, around.traits.get((trait, level)), self.totals.traits.get((trait, level)), self.totals) if around else None

    def item(self, unit: str, item: str) -> Link | None:
        """带着这件装备时。"""
        around = self.units.get(unit)
        return link(around, around.items.get(item), None, self.totals) if around else None


@dataclass(frozen=True)
class Pairs:
    """两份搭配数据。early=True 用低人口的；不写就用全部的。"""

    final: PairSet = field(default_factory=PairSet)
    early: PairSet = field(default_factory=PairSet)

    def __bool__(self) -> bool:
        return bool(self.final or self.early)

    def mate(self, unit: str, other: str, early: bool = False) -> Link | None:
        return (self.early if early else self.final).mate(unit, other)

    def trait(self, unit: str, trait: str, level: int, star: int = 0, early: bool = False) -> Link | None:
        return (self.early if early else self.final).trait(unit, trait, level, star)

    def item(self, unit: str, item: str) -> Link | None:
        """装备只有全部的那份有。"""
        return self.final.item(unit, item)


@dataclass(frozen=True)
class Partners:
    """一个英雄和谁、和哪档羁绊最合得来（beyond 小的在前），小窗的阵容详情用。"""

    unit: str
    mates: tuple[tuple[str, Link], ...]
    traits: tuple[tuple[TraitAt, Link], ...]


def partners(client: TacticsClient, snap: Snapshot, unit: str, least: float = 0.05) -> Partners:
    """只列他在场时有 least 以上的局这样的：再少的多半是发育好了才凑得出来。"""
    totals, around = tactics_totals(client, snap), around_tactics(client, snap, [unit])

    def ranked(rows: Mapping[Any, Stat], alone: Mapping[Any, Stat]) -> tuple[tuple[Any, Link], ...]:
        links = ((key, link(around, stat, alone.get(key), totals)) for key, stat in rows.items())
        return tuple(sorted(((k, x) for k, x in links if x and x.share >= least), key=lambda r: r[1].beyond))

    return Partners(unit, ranked(around.mates, totals.units), ranked(around.traits, totals.traits))


def link(around: Around, both: Stat | None, other: Stat | None, totals: Totals) -> Link | None:
    """both 是一起出现的，other 是对方不加条件时的（没有就不算 beyond）。"""
    if both is None or both[0] < LEAST or not around.base[0]:
        return None
    gain = both[1] - around.base[1]
    beyond = gain - (other[1] - totals.base[1]) if other else gain
    return Link(gain, both[0], beyond, both[1], min(1.0, both[0] / around.base[0]))


# ---------------------------------------------------------------------------
# tactics.tools
# ---------------------------------------------------------------------------

def tactics_totals(client: TacticsClient, snap: Snapshot) -> Totals:
    ids, raw = Ids(snap), client.overview(rank_group(snap.ranks_used or snap.ranks)[0])
    return Totals(
        (raw["count"], EVERYONE),
        {ids.unit(u): _stat(row) for u, row in raw["units"].items()},
        _traits(snap, raw["traits"]),
    )


def around_tactics(client: TacticsClient, snap: Snapshot, units: Sequence[str] = (), traits: Sequence[TraitAt] = ()) -> Around:
    """这几个英雄都在场、这几档羁绊都开着的棋盘，加起来最多 3 个条件。装备是第一个英雄带的。"""
    ids, group = Ids(snap), rank_group(snap.ranks_used or snap.ranks)[0]
    theirs = {ids.unit(u): u for u in client.overview(group)["units"]}        # 它自己的大小写
    raw = client.explore(group, [*(unit_filter(theirs.get(u, u)) for u in units), *(trait_filter(t, n) for t, n in traits)])
    worn = {}
    for key, row in raw["items"].items():
        holder, _, item = key.partition(" ")
        if units and ids.unit(holder) == units[0] and row[0] >= LEAST:
            worn[ids.item(item)] = _stat(row)
    return Around(_stat(raw["base"]), _mates(ids, raw["units"], units), _traits(snap, raw["traits"]), worn)


# ---------------------------------------------------------------------------
# MetaTFT 的 Explorer
# ---------------------------------------------------------------------------

def _explore(client: MetaTftClient, what: str, levels: Sequence[int], conditions: Sequence[tuple[str, str]] = ()) -> dict[str, Stat]:
    """tft-explorer-api 的一张表：名字 → (局数, 平均名次)。同一种条件写几个就是都要满足。"""
    params: dict[str, Any] = {"formatnoarray": "true", "compact": "true", **client.stat_params()}
    if levels:
        params["level"] = ",".join(map(str, levels))
    for key, value in conditions:
        params[key] = [*params.get(key, []), value]
    raw, out = client.get(f"{API}/tft-explorer-api/{what}", params), {}
    try:
        for row in raw.get("data") or []:
            places = row.get("placement_count") or []
            if count := sum(places):
                out[str(row.get(what) or "")] = (count, sum(n * place for place, n in enumerate(places, 1)) / count)
    except (AttributeError, TypeError) as exc:
        raise MetaTftError(f"MetaTFT 的数据格式变了（{what}，{type(exc).__name__}: {exc}）") from exc
    return out


def metatft_totals(client: MetaTftClient, snap: Snapshot, levels: Sequence[int] = EARLY_LEVELS) -> tuple[Totals, dict[tuple[str, int], Stat]]:
    """(不加条件时的, (英雄, 几星) → 一共多少局、平均名次)。"""
    ids = Ids(snap)
    base = _explore(client, "total", levels).get("") or (0, EVERYONE)
    stars = {}
    for key, stat in _explore(client, "unit_tier", levels).items():
        unit, _, star = key.rpartition("_")
        if unit and star.isdigit():
            stars[ids.unit(unit), int(star)] = stat
    units = _first_copies(ids, _explore(client, "units_unique", levels))
    return Totals(base, units, _traits(snap, _explore(client, "traits", levels))), stars


def around_metatft(
    client: MetaTftClient, snap: Snapshot, units: Sequence[str] = (), traits: Sequence[TraitAt] = (),
    levels: Sequence[int] = EARLY_LEVELS, base: Stat | None = None,
) -> Around:
    """和 around_tactics 一样，只是只看最后停在这几级的，也没有装备。base 是已经知道的一共多少局，省一个请求。"""
    ids = Ids(snap)
    conditions = [*(("unit_unique", f"{u}-1") for u in units), *(("trait", f"{t}_{n}") for t, n in traits)]
    base = base or _explore(client, "total", levels, conditions).get("") or (0, EVERYONE)
    mates = _first_copies(ids, _explore(client, "units_unique", levels, conditions))
    return Around(
        base, {u: s for u, s in mates.items() if u not in units and s[0] >= LEAST},
        _traits(snap, _explore(client, "traits", levels, conditions)),
    )


def _by_star(client: MetaTftClient, snap: Snapshot, unit: str, around: Around, one: Stat | None, levels: Sequence[int]) -> tuple[Around, Around]:
    """(他是一星时的羁绊, 两星以上时的)。两星以上的是全部的减掉一星的。"""
    if one is None:
        return Around((0, EVERYONE)), Around(around.base, {}, around.traits)
    ones = _traits(snap, _explore(client, "traits", levels, [("unit_tier_numitems_unique", f"{unit}-1_1_.*")]), least=1)
    zero = (0, 0.0)
    return Around(one, {}, ones), Around(minus(around.base, one), {}, {t: minus(s, ones.get(t, zero)) for t, s in around.traits.items()})


def minus(whole: Stat, part: Stat) -> Stat:
    """全部的去掉一部分，剩下的多少局、平均名次。"""
    left = whole[0] - part[0]
    return (left, (whole[0] * whole[1] - part[0] * part[1]) / left) if left > 0 else (0, 0.0)


# ---------------------------------------------------------------------------
# 取一整份、存起来、读出来
# ---------------------------------------------------------------------------

Progress = Callable[[int, int], None]


def fetch_pairs(
    snap: Snapshot, *, meta: MetaTftClient | None = None, tactics: TacticsClient | None = None,
    progress: Progress | None = None, directory: Path | None = None, early: bool = True,
) -> tuple[Pairs, list[str]]:
    """两个网站各取一整份存下来，返回 (搭配数据, 没成的说明)。哪家没取到，哪家就还用原来存着的。约 40 秒，别在界面线程里跑。

    early=False：只取全部的那份（tactics.tools），低人口的还用原来存着的。"""
    done, total = [0, 0], [0, 0]
    problems: list[str] = []

    def tell(site: int) -> Progress:
        def step(n: int, of: int) -> None:
            done[site], total[site] = n, of
            if progress:
                progress(sum(done), sum(total))
        return step

    def attempt(client: MetaTftClient | TacticsClient, load: Callable[..., PairSet], site: int, old: PairSet) -> PairSet:
        try:
            return load(client, snap, tell(site))
        except (SiteError, MetaTftError) as exc:
            problems.append(str(exc))
            return old
        finally:
            client.close()

    before = load_pairs(snap, directory)
    with ThreadPoolExecutor(2) as pool:             # 都不带下载缓存：几百个小文件没必要留
        final = pool.submit(attempt, tactics or TacticsClient(), _all_tactics, 0, before.final)
        low = pool.submit(attempt, meta or MetaTftClient(ranks=snap.ranks), _all_metatft, 1, before.early) if early else None
        pairs = Pairs(final.result(), low.result() if low else before.early)
    if pairs:
        write_cache(_path(snap, directory), {"final": _dump(pairs.final), "early": _dump(pairs.early)})
    return pairs, problems


def load_pairs(snap: Snapshot, directory: Path | None = None) -> Pairs:
    """本机存好的那一份，不联网。没取过、是别的版本的，就是空的：查什么都是 None。"""
    raw = read_cache(_path(snap, directory), float("inf"))
    try:
        found = Pairs(_load(raw["final"]), _load(raw["early"])) if raw else Pairs()
    except (KeyError, TypeError, ValueError):       # 旧格式的
        return Pairs()
    return Pairs(*(s if s.patch == snap.patch else PairSet() for s in (found.final, found.early)))


def pairs_due(pairs: Pairs, early: bool = True) -> bool:
    """该去取一份新的了：缺一家的，或者存了两天以上。early=False：只看全部的那份。"""
    used = (pairs.final, pairs.early) if early else (pairs.final,)
    return not all(used) or time.time() - min(s.made for s in used) > KEEP


def _path(snap: Snapshot, directory: Path | None) -> Path:
    return cache_path(directory or cache_dir(), f"pairs v1 {snap.tft_set} {snap.ranks_used or snap.ranks}")


def _all_tactics(client: TacticsClient, snap: Snapshot, step: Progress) -> PairSet:
    totals = tactics_totals(client, snap)
    units = _gather(_worth(snap, totals), lambda u: around_tactics(client, snap, [u]), step)
    patch = client.overview(rank_group(snap.ranks_used or snap.ranks)[0])["patch"]
    return PairSet("tactics.tools", patch, time.time(), totals, units)


def _all_metatft(client: MetaTftClient, snap: Snapshot, step: Progress) -> PairSet:
    totals, stars = metatft_totals(client, snap)

    def one(unit: str) -> tuple[Around, Around, Around]:
        around = around_metatft(client, snap, [unit], base=totals.units[unit])
        return around, *_by_star(client, snap, unit, around, stars.get((unit, 1)), EARLY_LEVELS)

    found = _gather(_worth(snap, totals), one, step)
    return PairSet("MetaTFT", snap.patch, time.time(), totals, *({u: rows[i] for u, rows in found.items()} for i in range(3)))


def _worth(snap: Snapshot, totals: Totals) -> list[str]:
    """值得去取的英雄：商店里买得到、局数够的。"""
    return sorted(u for u, (count, _) in totals.units.items() if count >= LEAST_UNIT and u in snap.units and snap.units[u].cost)


def _gather(units: Sequence[str], load: Callable[[str], Any], step: Progress) -> dict[str, Any]:
    """一个个英雄去取。个别没取到的跳过；太多没取到，说明网站有问题，抛第一个错。"""
    out, failed = {}, []

    def attempt(unit: str) -> Any:
        try:
            return load(unit)
        except (SiteError, MetaTftError) as exc:
            return exc

    with ThreadPoolExecutor(WORKERS) as pool:
        for i, (unit, result) in enumerate(zip(units, pool.map(attempt, units)), 1):
            if isinstance(result, Exception):
                failed.append(result)
                if len(failed) > SPOILED * len(units):
                    pool.shutdown(wait=False, cancel_futures=True)
                    raise failed[0]
            else:
                out[unit] = result
            step(i, len(units))
    return out


# ---- 整理 ----

def _stat(row: Sequence[float]) -> Stat:
    return int(row[0]), float(row[1])


def _mates(ids: Ids, rows: Mapping[str, Sequence[float]], own: Sequence[str]) -> dict[str, Stat]:
    """自己那一行是场上有两个自己，不算。"""
    return {unit: _stat(row) for name, row in rows.items() if row[0] >= LEAST and (unit := ids.unit(name)) not in own}


def _traits(snap: Snapshot, rows: Mapping[str, Sequence[float]], least: int = LEAST) -> dict[TraitAt, Stat]:
    """“id 第几档”或者“id_第几档”。独特羁绊只有一个英雄有，和看那个英雄一样，不要。"""
    out = {}
    for key, row in rows.items():
        trait, _, level = key.replace(" ", "_").rpartition("_")
        if row[0] >= least and level.isdigit() and trait in snap.traits and not snap.traits[trait].unique:
            out[trait, int(level)] = _stat(row)
    return out


def _first_copies(ids: Ids, rows: Mapping[str, Stat]) -> dict[str, Stat]:
    """units_unique 把同名的第几个分开写（DA_Bard19-2 是场上第二个巴德），第一个就是“有没有”。"""
    return {ids.unit(name[:-2]): stat for name, stat in rows.items() if name.endswith("-1")}


# ---- 存成 JSON ----

def _dump(found: PairSet) -> dict[str, Any]:
    def table(rows: Mapping[Any, Stat]) -> dict[str, list[float]]:
        return {k if isinstance(k, str) else f"{k[0]} {k[1]}": [n, round(avg, 3)] for k, (n, avg) in rows.items()}

    def arounds(rows: Mapping[str, Around]) -> dict[str, list[Any]]:
        return {u: [list(a.base), table(a.mates), table(a.traits), table(a.items)] for u, a in rows.items()}

    return {
        "source": found.source, "patch": found.patch, "made": found.made,
        "totals": [list(found.totals.base), table(found.totals.units), table(found.totals.traits)],
        "units": arounds(found.units), "ones": arounds(found.ones), "twos": arounds(found.twos),
    }


def _load(raw: dict[str, Any]) -> PairSet:
    def table(rows: dict[str, list[float]]) -> dict[str, Stat]:
        return {k: _stat(row) for k, row in rows.items()}

    def levels(rows: dict[str, list[float]]) -> dict[TraitAt, Stat]:
        return {(k.partition(" ")[0], int(k.partition(" ")[2])): _stat(row) for k, row in rows.items()}

    def arounds(rows: dict[str, list[Any]]) -> dict[str, Around]:
        return {u: Around(_stat(base), table(mates), levels(traits), table(items)) for u, (base, mates, traits, items) in rows.items()}

    base, units, traits = raw["totals"]
    return PairSet(raw["source"], raw["patch"], float(raw["made"]), Totals(_stat(base), table(units), levels(traits)),
                   arounds(raw["units"]), arounds(raw["ones"]), arounds(raw["twos"]))
