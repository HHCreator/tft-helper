"""tactics.tools：另一家自动统计的阵容网站，拿来和 MetaTFT 对照（阵容的平均名次、选取率），也是棋子搭配数据的一个来源。

小窗的阵容页、命令行的 check 和 pair（kit/check.py、kit/pair_cli.py）、搭配数据（data/pairs.py）都从这里取。
接口是网页自己在用的，不是公开 API，网站改版时可能变。条款、robots.txt 和字段说明见 docs/METATFT-KIT.md 的“和别的网站核对”。

别的玩家的名字不存。Explorer 免费的是最多 3 个条件，按等级、人数筛的高级版要赞助才有：不去试那些接口。
"""

from __future__ import annotations

import json
import math
import re
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Callable, Protocol, Sequence, TypeVar

import httpx

from tft_helper.data import ranks as rank_filter
from tft_helper.data.models import Comp
from tft_helper.data.snapshot import MIN_SHARE, Snapshot
from tft_helper.kit.cache import cache_dir, cache_path, read_cache, write_cache

SITE = "tactics.tools"
PAGE = "https://tactics.tools/units"
COMPS = "https://api.tft.tools/team-compositions"
EXPLORER = "https://d3.tft.tools/explorer-data"
MAX_FILTERS = 3        # Explorer 免费的最多几个条件

TTL = 6 * 3600         # 核对用不着最新的，少打扰别人的网站

# 段位编号，都是“这个段位及以上”，从高到低。
# 网页上还有一档宗师以上（4），2026-12-22 试过，给的就是大师以上的那份数据（每组局数都一样），所以不用
RANK_GROUPS = (("MASTER", 0), ("DIAMOND", 1), ("EMERALD", 2), ("PLATINUM", 3))
# 段位编号 → 网页地址的最后一段（钻石以上是默认的，没有）
SLUGS = {0: "/top", 1: "", 2: "/plat", 3: "/all"}

# 平均带这么多件装备以上的英雄算主力（主 C、主坦）
CARRY_ITEMS = 1.5
# 相似度到这个数才算同一个阵容。2026-12-22 用 19.2b 的真实数据逐个看过：0.7 以上的都对，0.6~0.67 的有对有错
MATCH = 0.7
# 选取率差一倍扣（或加）这么多：一样像时大组对大组，别让选取率 0.2% 的变体抢走 5% 的那一组
SIZE_STEP = 0.04
# 两家平均名次差这么多才算有分歧（差一档是 0.25）
GAP = 0.2
# 名次 1~8 的标准差，用来估平均名次的误差
PLACE_SD = 2.3

T = TypeVar("T")


class SiteError(RuntimeError):
    """别的网站连不上或者改版了；消息是给人看的中文说明。"""


@dataclass(frozen=True, eq=False)
class StatComp:
    """tactics.tools 的一组阵容。"""

    units: tuple[str, ...]              # 最常见的棋盘
    carries: tuple[str, ...]
    avg: float
    top4: float
    win: float
    share: float                        # 选取率 0~1，和 MetaTFT 的算法一样
    count: int
    unit_rates: dict[str, float]        # 英雄 → 这一组里有多少局有它
    levels: tuple[tuple[int, float, float], ...]      # (最终等级, 比例, 平均名次)
    items: dict[str, tuple[tuple[str, float], ...]]   # 英雄 → ((装备, 它上场时带着的比例), …)，多的在前


@dataclass(frozen=True)
class StatSite:
    patch: str                          # 如 19.2b
    ranks: str                          # 实际用的段位，MetaTFT 的写法（rank_filter.label 能认）
    dates: tuple[str, str]              # 数据从哪天到哪天
    count: int
    comps: tuple[StatComp, ...]


def rank_group(ranks: str) -> tuple[int, str]:
    """MetaTFT 的段位筛选 → (tactics.tools 的编号, 这个编号对应的 MetaTFT 写法)。

    tactics.tools 只有“某段位及以上”几档；没有一样的时取最接近的，调用的地方要告诉用户实际用了哪一档。
    """
    picked = set(rank_filter.normalize(ranks).split(","))
    lowest = max(rank_filter.RANK_IDS.index(r) for r in picked)
    for floor, number in RANK_GROUPS:
        if rank_filter.RANK_IDS.index(floor) >= lowest:
            return number, rank_filter.and_above(floor)
    floor, number = RANK_GROUPS[-1]
    return number, rank_filter.and_above(floor)


# ---------------------------------------------------------------------------
# 下载
# ---------------------------------------------------------------------------

class TacticsClient:
    """只取公开网页上免费看得到的数据。请求里不带 MetaTFT 的 Origin / Referer，也不带用户和项目的信息。

    directory 是下载缓存放哪；None（小窗）就不落盘。
    """

    def __init__(
        self,
        *,
        transport: httpx.BaseTransport | None = None,
        timeout: float = 40.0,
        fresh: bool = False,
        directory: Path | None = None,
    ) -> None:
        self.fresh = fresh
        self.directory = directory
        self._http = httpx.Client(timeout=timeout, transport=transport, follow_redirects=True)
        self._overviews: dict[int, dict[str, Any]] = {}

    def close(self) -> None:
        self._http.close()

    def __enter__(self) -> "TacticsClient":
        return self

    def __exit__(self, *exc: object) -> None:
        self.close()

    def overview(self, group: int) -> dict[str, Any]:
        """英雄统计网页里的：版本，每个英雄、每档羁绊一共多少局、平均名次（trim_overview 整理过的）。"""

        def load() -> dict[str, Any]:
            page = self._get(SITE, PAGE + SLUGS[group]).text
            found = re.search(r'<script id="__NEXT_DATA__"[^>]*>(.*?)</script>', page, re.S)
            if not found:
                raise SiteError(f"{SITE} 的网页改版了，找不到数据")
            title = re.search(r"<title>[^<]*?(\d+\.\d+[a-z]?)[^<]*</title>", page)
            data = trimmed(SITE, trim_overview, found[1])
            if data["group"] != group:
                raise SiteError(f"{SITE} 的网页改版了，给的不是要的段位")
            return data | {"patch": title.group(1) if title else str(data["version"])}

        if group not in self._overviews:
            self._overviews[group] = self._cached(f"{SITE} overview v1 {group}", load)
        return self._overviews[group]

    def comps(self, group: int) -> dict[str, Any]:
        """一个段位的阵容统计（trim_comps 整理过的）。"""

        def load() -> dict[str, Any]:
            now = self.overview(group)
            raw = self._json(SITE, f"{COMPS}/{group}/{now['version']}")
            return trimmed(SITE, trim_comps, raw) | {"patch": now["patch"]}

        return self._cached(f"{SITE} v2 {group}", load)

    def explore(self, group: int, filters: Sequence[str]) -> dict[str, Any]:
        """Explorer：同时满足这几个条件（unit_filter、trait_filter）的棋盘里，别的英雄、羁绊、这些英雄带的装备各多少局、平均名次。"""
        if not 1 <= len(filters) <= MAX_FILTERS:
            raise ValueError(f"Explorer 免费的是 1 到 {MAX_FILTERS} 个条件")
        version = self.overview(group)["version"]
        path = "/".join(filters)

        def load() -> dict[str, Any]:
            return trimmed(SITE, trim_explorer, self._json(SITE, f"{EXPLORER}/{version}/{group}/{path}"))

        return self._cached(f"{SITE} explorer v1 {version} {group} {path}", load)

    def _cached(self, key: str, load: Callable[[], Any]) -> Any:
        if self.directory is None:
            return load()
        path = cache_path(self.directory, key)
        if not self.fresh:
            data = read_cache(path, TTL)
            if data is not None:
                return data
        data = load()
        write_cache(path, data)
        return data

    def _get(self, site: str, url: str, params: dict[str, Any] | None = None) -> httpx.Response:
        host = httpx.URL(url).host
        try:
            resp = self._http.get(url, params=params)
        except httpx.HTTPError as exc:
            raise SiteError(f"连不上 {site}（{host}）：{type(exc).__name__}: {exc}") from exc
        if resp.status_code != 200:
            raise SiteError(f"{site} 返回 HTTP {resp.status_code}（{host}）")
        return resp

    def _json(self, site: str, url: str, params: dict[str, Any] | None = None) -> Any:
        try:
            return self._get(site, url, params).json()
        except ValueError as exc:
            raise SiteError(f"{site} 返回的不是 JSON（{httpx.URL(url).host}）") from exc


def trimmed(site: str, trim: Callable[[Any], Any], raw: Any) -> Any:
    try:
        return trim(raw)
    except (KeyError, IndexError, TypeError, ValueError, AttributeError) as exc:
        raise SiteError(f"{site} 的数据格式变了（{type(exc).__name__}: {exc}）") from exc


def unit_filter(unit: str, star: int = 0) -> str:
    """Explorer 的条件：场上有这个英雄；star 是正好几星，0 不管几星。"""
    return f"u-{unit}-{star}"


def trait_filter(trait: str, level: int) -> str:
    """Explorer 的条件：这个羁绊正好开到第几档（从 1 数，和 MetaTFT 一样）。"""
    return f"t-{trait}-{level}"


def trim_overview(text: str) -> dict[str, Any]:
    page = json.loads(text)["props"]["pageProps"]
    stats = page["statsData"]
    return {
        "version": int(page["aperture"]["patch"]["_0"]),
        "group": int(page["aperture"]["rankGroup"]),
        "count": int(stats["totalEntries"]),
        "units": {unit: [int(row["count"]), float(row["place"])] for unit, row in stats["units"].items()},
        "traits": {name.replace("__", " "): [int(row["count"]), float(row["place"])] for name, row in stats["traits"].items()},
    }


def trim_explorer(raw: dict[str, Any]) -> dict[str, Any]:
    """局数和平均名次；海克斯、每个星级的不留。羁绊写成“id 第几档”，装备写成“谁带 装备”（只有条件里的英雄）。"""

    def stat(row: dict[str, Any]) -> list[float]:
        return [int(row["count"]), row["place"] / row["count"] if row["count"] else 0.0]

    return {
        "base": stat(raw["base"]),
        "units": {unit: stat(row) for unit, row in raw["units"]},
        "traits": {f"{trait} {level}": stat(row) for trait, level, row in raw["traits"]},
        "items": {f"{unit} {item}": stat(row) for unit, item, row in raw["items"]},
    }


def trim_comps(raw: dict[str, Any]) -> dict[str, Any]:
    """3 MB 的原始数据只留核对要用的。

    大组里有子组（children）时，子组才是一个个阵容：2026-12-22 离子火花金克丝和爵士乐金克丝就合在一个大组里。
    """
    groups = []
    dates: set[str] = set()
    for group in raw["groups"]:
        dates.update(row[0] for row in group["full"].get("dateStats") or [])
        for comp in group.get("children") or [group["full"]]:
            count = int(comp["count"])
            if not count or not comp["comps"]:
                continue
            units: dict[str, int] = {}
            for unit, _star, n, _place in comp["units"]:   # 每个星级一行
                units[unit] = units.get(unit, 0) + n
            groups.append({
                "board": comp["comps"][0]["units"],
                "carries": [u for u, n in comp["carryUnits"] if n >= CARRY_ITEMS],
                "count": count,
                "place": comp["place"],
                "top4": comp["top4"],
                "win": comp["win"],
                "units": units,
                "levels": sorted([lvl, n, total / n] for lvl, n, total in comp.get("levels") or [] if n),
                "items": [[i["unitId"], i["itemId"], i["count"]] for i in comp.get("unitItems") or []],
            })
    return {"count": int(raw["count"]), "dates": [min(dates, default=""), max(dates, default="")], "groups": groups}


# ---------------------------------------------------------------------------
# 整理
# ---------------------------------------------------------------------------

class Ids:
    """换成 MetaTFT 的 id。几个网站用的是同一套，只有个别大小写不一样（DA_KaiSa19 / DA_Kaisa19）。"""

    def __init__(self, snapshot: Snapshot) -> None:
        self._units = {u.lower(): u for u in snapshot.units}
        self._items = {i.lower(): i for i in snapshot.items}
        # 0 费的是召唤物（砂槌、地狱偶像……），MetaTFT 的阵容里不列
        self._summons = {u for u, unit in snapshot.units.items() if unit.cost == 0}

    def unit(self, api_name: str) -> str:
        return self._units.get(api_name.lower(), api_name)

    def item(self, api_name: str) -> str:
        return self._items.get(api_name.lower(), api_name)

    def board(self, api_names: list[str]) -> tuple[str, ...]:
        units = dict.fromkeys(self.unit(u) for u in api_names)
        return tuple(u for u in units if u not in self._summons)


def parse_comps(data: dict[str, Any], ranks: str, snapshot: Snapshot) -> StatSite:
    ids = Ids(snapshot)
    total = data["count"] or 1
    comps = []
    for g in data["groups"]:
        n = g["count"]
        on_board = {ids.unit(u): c for u, c in g["units"].items()}
        items: dict[str, list[tuple[str, float]]] = {}
        for unit, item, c in sorted(g["items"], key=lambda row: -row[2]):
            unit = ids.unit(unit)
            items.setdefault(unit, []).append((ids.item(item), min(1.0, c / (on_board.get(unit) or n))))
        comps.append(StatComp(
            units=ids.board(g["board"]),
            carries=tuple(ids.unit(u) for u in g["carries"]),
            avg=g["place"], top4=g["top4"] / n, win=g["win"] / n, share=n / total, count=n,
            unit_rates={u: min(1.0, c / n) for u, c in on_board.items()},
            levels=tuple((lvl, c / n, avg) for lvl, c, avg in g["levels"]),
            items={u: tuple(rows) for u, rows in items.items()},
        ))
    comps.sort(key=lambda c: -c.share)
    return StatSite(data["patch"], ranks, (data["dates"][0], data["dates"][1]), data["count"], tuple(comps))


# ---------------------------------------------------------------------------
# 对阵容：和 MetaTFT 的哪个是同一个
# ---------------------------------------------------------------------------

class Board(Protocol):
    units: tuple[str, ...]
    carries: tuple[str, ...]


def similarity(a: Board, b: Board) -> float:
    """两个阵容有多像，0~1：共同的英雄占两边全部英雄的比例，带装备的主力算得更重（一边是主力算 2，两边都是算 3）。"""

    def weight(unit: str) -> int:
        return 1 + (unit in a.carries) + (unit in b.carries)

    either = set(a.units) | set(b.units)
    both = set(a.units) & set(b.units)
    return sum(map(weight, both)) / sum(map(weight, either)) if either else 0.0


def closest(board: Board, options: Sequence[T]) -> tuple[T | None, float]:
    best = max(options, key=lambda o: similarity(board, o), default=None)
    return best, similarity(board, best) if best is not None else 0.0


def pair_stats(comps: Sequence[Comp], stats: Sequence[StatComp]) -> dict[str, StatComp]:
    """MetaTFT 阵容 id → tactics.tools 的那一组，一对一，像的先配。

    选取率低于 MIN_SHARE 的小组不用：样本少，而且多半是没成型就出局的局（平均名次 6 以上）。
    """
    options = []
    for comp in comps:
        for stat in stats:
            like = similarity(comp, stat)
            if stat.share >= MIN_SHARE and like >= MATCH:
                options.append((like - SIZE_STEP * abs(doublings(comp.share, stat.share)), comp.id, stat))
    out: dict[str, StatComp] = {}
    used: set[StatComp] = set()
    for _, comp_id, stat in sorted(options, key=lambda o: -o[0]):
        if comp_id not in out and stat not in used:
            out[comp_id] = stat
            used.add(stat)
    return out


def doublings(a: float, b: float) -> float:
    """a 是 b 的 2 的几次方倍；太小的选取率按 0.01% 算。"""
    return math.log2(max(a, 1e-4) / max(b, 1e-4))


def disagree(comp: Comp, stat: StatComp) -> bool:
    """两家数据差得多，而且不是样本少造成的（超过两倍误差）。"""
    if not comp.count or not stat.count:
        return False
    noise = PLACE_SD * math.sqrt(1 / comp.count + 1 / stat.count)
    return abs(stat.avg - comp.avg) >= max(GAP, 2 * noise)


def load_site(client: TacticsClient, snap: Snapshot) -> StatSite:
    """和 snap 同一个段位（没有一样的时用最接近的）的阵容统计。连不上时抛 SiteError。"""
    group, ranks = rank_group(snap.ranks_used or snap.ranks)
    return parse_comps(client.comps(group), ranks, snap)


def place_gaps(snap: Snapshot, fresh: bool = False) -> dict[str, float]:
    """阵容 id → tactics.tools 的平均名次减 MetaTFT 的，只有两家都有的阵容（选路用）。连不上时抛 SiteError。"""
    with TacticsClient(fresh=fresh, directory=cache_dir()) as client:
        site = load_site(client, snap)
    comps = {c.id: c for c in snap.comps}
    return {comp_id: stat.avg - comps[comp_id].avg for comp_id, stat in pair_stats(snap.comps, site.comps).items()}
