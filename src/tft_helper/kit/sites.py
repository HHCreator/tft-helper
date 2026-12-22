"""别的阵容网站：tactics.tools（自动统计，和 MetaTFT 一个类型）和 TFT Academy（高手排的档）。

给 `tools/mtft.py check` 和 MetaTFT 互相核对用（kit/check.py），公开版不打包（packaging/TftHelper.spec）。
接口是两个网站的网页自己在用的，不是公开 API，网站改版时可能变。条款、robots.txt 和字段说明见
docs/METATFT-KIT.md 的“和别的网站核对”。

只留核对要用的数字和 id：tactics.tools 里别的玩家的名字、TFT Academy 的攻略原文都不存。
"""

from __future__ import annotations

import re
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Callable

import httpx

from tft_helper.data import ranks as rank_filter
from tft_helper.data.snapshot import Snapshot
from tft_helper.kit.cache import cache_dir, cache_path, read_cache, write_cache

TACTICS = "tactics.tools"
ACADEMY = "TFT Academy"
TACTICS_PAGE = "https://tactics.tools/team-compositions"
TACTICS_API = "https://api.tft.tools/team-compositions"
ACADEMY_API = "https://tftacademy.com/api/tierlist/comps"
ACADEMY_PAGE = "https://tftacademy.com/tierlist/comps/"

TTL = 6 * 3600   # 核对用不着最新的，少打扰别人的网站

# tactics.tools 的段位编号，都是“这个段位及以上”，从高到低。
# 网页上还有一档宗师以上（4），2026-12-22 试过，给的就是大师以上的那份数据（每组局数都一样），所以不用
RANK_GROUPS = (("MASTER", 0), ("DIAMOND", 1), ("EMERALD", 2), ("PLATINUM", 3))

# 平均带这么多件装备以上的英雄算主力（主 C、主坦）
CARRY_ITEMS = 1.5
# TFT Academy 的 displayIndex 从 1000 开始的，是没排进网页榜单、只能直接打开的变体
UNLISTED_FROM = 1000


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


@dataclass(frozen=True, eq=False)
class Guide:
    """TFT Academy 的一篇阵容攻略。"""

    title: str                          # 如 JAXDD
    subtitle: str                       # 说明性的名字，如 Bodyguard Jax EDM Reroll
    tier: str                           # S / A / B / C / X；X = 要特定的海克斯或装备才玩
    style: str                          # 如 4-Cost Fast 8
    listed: bool                        # 在网页榜单上；False 是没上榜的变体
    units: tuple[str, ...]
    carries: tuple[str, ...]
    main: str                           # 主角英雄，没有时是空
    items: dict[str, tuple[str, ...]]   # 英雄 → 推荐的装备
    url: str
    updated: str                        # 2026-12-21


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

class SiteClient:
    """两个网站共用的客户端。请求里不带 MetaTFT 的 Origin / Referer，也不带用户和项目的信息。"""

    def __init__(
        self,
        *,
        transport: httpx.BaseTransport | None = None,
        timeout: float = 40.0,
        fresh: bool = False,
        directory: Path | None = None,
    ) -> None:
        self.fresh = fresh
        self.directory = directory or cache_dir()
        self._http = httpx.Client(timeout=timeout, transport=transport, follow_redirects=True)

    def close(self) -> None:
        self._http.close()

    def tactics(self, group: int) -> dict[str, Any]:
        """一个段位的阵容统计（trim_tactics 整理过的）。"""

        def load() -> dict[str, Any]:
            page = self._get(TACTICS, TACTICS_PAGE).text
            version = re.search(r'"aperture":\{"patch":\{"_0":(\d+)\}', page)
            if not version:
                raise SiteError(f"{TACTICS} 的网页改版了，找不到版本号")
            title = re.search(r"<title>[^<]*?(\d+\.\d+[a-z]?)[^<]*</title>", page)
            raw = self._json(TACTICS, f"{TACTICS_API}/{group}/{version.group(1)}")
            return _trim(TACTICS, trim_tactics, raw) | {"patch": title.group(1) if title else version.group(1)}

        return self._cached(f"{TACTICS} v1 {group}", load)

    def academy(self, set_number: int) -> list[dict[str, Any]]:
        """这个赛季公开的攻略（trim_academy 整理过的）。"""

        def load() -> list[dict[str, Any]]:
            return _trim(ACADEMY, trim_academy, self._json(ACADEMY, ACADEMY_API, {"set": set_number}))

        return self._cached(f"{ACADEMY} v1 {set_number}", load)

    def _cached(self, key: str, load: Callable[[], Any]) -> Any:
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


def _trim(site: str, trim: Callable[[Any], Any], raw: Any) -> Any:
    try:
        return trim(raw)
    except (KeyError, IndexError, TypeError, ValueError, AttributeError) as exc:
        raise SiteError(f"{site} 的数据格式变了（{type(exc).__name__}: {exc}）") from exc


def trim_tactics(raw: dict[str, Any]) -> dict[str, Any]:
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


def trim_academy(raw: dict[str, Any]) -> list[dict[str, Any]]:
    """只留公开的攻略，不留攻略原文（tips 等）。"""
    return [
        {
            "title": g["title"].strip(),
            "subtitle": (g.get("metaTitle") or "").strip(),
            "slug": g["compSlug"],
            "tier": (g.get("tier") or "").strip().upper(),
            "style": g.get("style") or "",
            "listed": int(g.get("displayIndex") or 0) < UNLISTED_FROM,
            "main": (g.get("mainChampion") or {}).get("apiName") or "",
            "units": [[u["apiName"], u.get("items") or []] for u in g["finalComp"]],
            "updated": (g.get("updated") or "")[:10],
        }
        for g in raw["guides"]
        if g.get("isPublic") and g.get("finalComp")
    ]


# ---------------------------------------------------------------------------
# 换成 MetaTFT 的 id
# ---------------------------------------------------------------------------

class _Ids:
    """三个网站用的是同一套 id，只有个别大小写不一样（DA_KaiSa19 / DA_Kaisa19）。"""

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


def parse_tactics(data: dict[str, Any], ranks: str, snapshot: Snapshot) -> StatSite:
    ids = _Ids(snapshot)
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


def parse_academy(data: list[dict[str, Any]], snapshot: Snapshot) -> tuple[Guide, ...]:
    ids = _Ids(snapshot)
    out = []
    for g in data:
        items = {ids.unit(u): tuple(ids.item(i) for i in worn) for u, worn in g["units"] if worn}
        out.append(Guide(
            title=g["title"], subtitle=g["subtitle"], tier=g["tier"], style=g["style"], listed=g["listed"],
            units=ids.board([u for u, _ in g["units"]]),
            carries=tuple(u for u, worn in items.items() if len(worn) >= CARRY_ITEMS),
            main=ids.unit(g["main"]) if g["main"] else "",
            items=items, url=ACADEMY_PAGE + g["slug"], updated=g["updated"],
        ))
    return tuple(out)
