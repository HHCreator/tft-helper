"""TFT Academy：高手（Dishsoap、Frodan 等）人工排的阵容档位。

给 `tools/mtft.py check` 和 MetaTFT、tactics.tools（data/tactics.py）互相核对用（kit/check.py），公开版不打包（packaging/TftHelper.spec）。
接口是网页自己在用的，不是公开 API，网站改版时可能变。条款、robots.txt 和字段说明见 docs/METATFT-KIT.md 的“和别的网站核对”。
攻略原文有版权，不存。
"""

from __future__ import annotations

from dataclasses import dataclass
from pathlib import Path
from typing import Any

from tft_helper.data.snapshot import Snapshot
from tft_helper.data.tactics import CARRY_ITEMS, Ids, SiteError, TacticsClient, trimmed
from tft_helper.kit.cache import cache_dir

__all__ = ["ACADEMY", "ACADEMY_API", "ACADEMY_PAGE", "UNLISTED_FROM", "Guide", "SiteClient", "SiteError", "parse_academy", "trim_academy"]

ACADEMY = "TFT Academy"
ACADEMY_API = "https://tftacademy.com/api/tierlist/comps"
ACADEMY_PAGE = "https://tftacademy.com/tierlist/comps/"

# displayIndex 从 1000 开始的，是没排进网页榜单、只能直接打开的变体
UNLISTED_FROM = 1000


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


class SiteClient(TacticsClient):
    """两个网站共用的客户端，下载都缓存在命令行工具的文件夹里。"""

    def __init__(self, *, directory: Path | None = None, **options: Any) -> None:
        super().__init__(directory=directory or cache_dir(), **options)

    def academy(self, set_number: int) -> list[dict[str, Any]]:
        """这个赛季公开的攻略（trim_academy 整理过的）。"""

        def load() -> list[dict[str, Any]]:
            return trimmed(ACADEMY, trim_academy, self._json(ACADEMY, ACADEMY_API, {"set": set_number}))

        return self._cached(f"{ACADEMY} v1 {set_number}", load)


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


def parse_academy(data: list[dict[str, Any]], snapshot: Snapshot) -> tuple[Guide, ...]:
    ids = Ids(snapshot)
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
