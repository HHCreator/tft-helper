"""棋子搭配的假网站：给几种编出来的棋盘，tactics.tools 和 MetaTFT 的 Explorer 都照它们现算，两边的数对得上。"""

from __future__ import annotations

from typing import Any, NamedTuple

import httpx

from test_tft_check import units_page

ZIGGS, KENNEN, LUCIAN, JHIN, THRESH = "DA_Ziggs19", "DA_Kennen19", "DA_Lucian19", "DA_Jhin19", "DA_Thresh19"
SWIFT, ARCANIST, EMO = "DA_Swiftstriker19", "DA_Arcanist19", "DA_Amumu19_UniqueTrait"


class Played(NamedTuple):
    """一种棋盘：打了几局，都是第几名，最后几级，英雄 → 几星，羁绊 → 第几档，谁带什么。"""

    count: int
    place: int
    level: int
    units: dict[str, int]
    traits: dict[str, int]
    items: dict[str, str] = {}


BOARDS = (
    Played(1000, 3, 8, {ZIGGS: 2, KENNEN: 2, JHIN: 2}, {SWIFT: 2, ARCANIST: 1, EMO: 1}, {ZIGGS: "DA_InfinityEdge"}),
    Played(2000, 5, 8, {ZIGGS: 2, LUCIAN: 1}, {SWIFT: 1}, {ZIGGS: "DA_LastWhisper"}),
    Played(1000, 4, 9, {JHIN: 2, THRESH: 2}, {ARCANIST: 1}),
    Played(600, 5, 6, {ZIGGS: 2, KENNEN: 1}, {SWIFT: 1}),
    Played(1400, 7, 6, {ZIGGS: 1, KENNEN: 1}, {SWIFT: 1}),
    Played(1000, 8, 7, {ZIGGS: 1, LUCIAN: 2}, {ARCANIST: 1}),
    Played(50, 1, 7, {ZIGGS: 2, JHIN: 1}, {ARCANIST: 2}),          # 只有 50 局：太少，不算
)


class FakeExplorers:
    """down 里的网址返回 503；broken 里的英雄单独取不到。"""

    def __init__(self) -> None:
        self.boards = BOARDS
        self.patch = "19.2b"
        self.down: set[str] = set()
        self.broken: set[str] = set()
        self.requests: list[httpx.Request] = []

    def handler(self, request: httpx.Request) -> httpx.Response:
        self.requests.append(request)
        host, path = request.url.host, request.url.path
        if host in self.down or any(u in str(request.url) for u in self.broken):
            return httpx.Response(503)
        if host == "tactics.tools" and path == "/units/all":
            units, traits = self._count(self.boards, lambda b: b.units), self._count(self.boards, lambda b: [f"{t}__{n}" for t, n in b.traits.items()])
            return httpx.Response(200, text=units_page(self.patch, 3, units, traits, sum(b.count for b in self.boards)))
        if host == "d3.tft.tools" and path.startswith("/explorer-data/16251/3/"):
            return httpx.Response(200, json=self._tactics(path.split("/")[4:]))
        if "/tft-explorer-api/" in path:
            return httpx.Response(200, json={"data": self._metatft(path.rpartition("/")[2], request.url.params)})
        return httpx.Response(404)

    @staticmethod
    def _count(boards: Any, keys: Any) -> dict[Any, tuple[int, float]]:
        total: dict[Any, tuple[int, int]] = {}
        for b in boards:
            for key in keys(b):
                n, places = total.get(key, (0, 0))
                total[key] = (n + b.count, places + b.count * b.place)
        return {key: (n, places / n) for key, (n, places) in total.items()}

    def _tactics(self, filters: list[str]) -> dict[str, Any]:
        boards = self.boards
        for kind, name, number in (f.split("-") for f in filters):
            of = {"u": lambda b: b.units, "t": lambda b: b.traits}[kind]
            boards = [b for b in boards if name in of(b) and (number == "0" or of(b)[name] == int(number))]
        picked = {f.split("-")[1] for f in filters}

        def rows(keys: Any) -> list[list[Any]]:
            found = self._count(boards, keys)
            return [[*(k if isinstance(k, tuple) else (k,)), {"count": n, "place": round(n * avg), "top4": 0, "won": 0}] for k, (n, avg) in found.items()]

        base = rows(lambda b: ["all"])
        return {
            "base": base[0][1] if base else {"count": 0, "place": 0, "top4": 0, "won": 0},
            "units": rows(lambda b: b.units), "traits": rows(lambda b: b.traits.items()),
            "items": rows(lambda b: [(u, i) for u, i in b.items.items() if u in picked]),
        }

    def _metatft(self, what: str, params: httpx.QueryParams) -> list[dict[str, Any]]:
        levels = {int(n) for n in params["level"].split(",")}
        boards = [b for b in self.boards if b.level in levels]
        for wanted in params.get_list("unit_unique"):
            boards = [b for b in boards if wanted.removesuffix("-1") in b.units]
        for wanted in params.get_list("trait"):
            name, _, tier = wanted.rpartition("_")
            boards = [b for b in boards if b.traits.get(name) == int(tier)]
        for wanted in params.get_list("unit_tier_numitems_unique"):
            name, _, rest = wanted.partition("-1_")            # DA_Ziggs19-1_1_.*：第一个炸弹人、一星、装备不管
            boards = [b for b in boards if b.units.get(name) == int(rest[0])]
        keys = {
            "total": lambda b: [""],
            "units_unique": lambda b: [f"{u}-1" for u in b.units],
            "unit_tier": lambda b: [f"{u}_{star}" for u, star in b.units.items()],
            "traits": lambda b: [f"{t}_{n}" for t, n in b.traits.items()],
        }[what]
        places: dict[str, list[int]] = {}
        for b in boards:
            for key in keys(b):
                places.setdefault(key, [0] * 8)[b.place - 1] += b.count
        return [{what: key, "placement_count": counts} for key, counts in places.items()]

