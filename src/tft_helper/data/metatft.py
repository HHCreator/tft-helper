"""MetaTFT 数据接口。

这些地址是 www.metatft.com/comps 网页自己用的接口（2026-12，S19 / 19.2b 时确认），不是公开 API，
MetaTFT 改版时可能变。字段说明见 docs/METATFT-DATA.md。

- api-hc.metatft.com/tft-comps-api/comps_data      阵容（聚类）：最终阵容、名字、升级节奏、主 C 出装
- api-hc.metatft.com/tft-comps-api/comps_stats     每个阵容的名次分布（算平均名次、前四率、吃鸡率、选取率）
- api-hc.metatft.com/tft-comps-api/comp_augment_tiers  每个阵容推荐的海克斯（人工整理的 S/A 档）
- api-hc.metatft.com/tft-comps-api/comp_details    单个阵容的详情（升级时间、前期过渡、各人口阵容……，约 300 KB）
- api-hc.metatft.com/tft-stat-api/augments_tiers   海克斯强度榜（S/A/B/C）
- api-hc.metatft.com/tft-comps-api/unit_items_processed  每个英雄常出的装备、每件装备谁用
- api-hc.metatft.com/tft-stat-api/items_matches    每件装备的名次分布（算装备评级，约 14 KB）
- api-hc.metatft.com/tft-stat-api/item_detail      一件装备在每个英雄身上的名次分布（算适配英雄，约 15 KB）
- api-hc.metatft.com/tft-stat-api/patch            当前版本号
- data.metatft.com/lookups/<赛季>_latest_<语言>.json  英雄、羁绊、装备、海克斯的名字和说明（约 1.3 MB）
"""

from __future__ import annotations

from typing import Any

import httpx

from tft_helper import __version__

API = "https://api-hc.metatft.com"
DATA = "https://data.metatft.com"

# 排位赛。1090 = 匹配，1130 = 狂暴模式，1160 = 双人作战
QUEUE_RANKED = 1100
# MetaTFT 网页默认的分段：白金及以上
DEFAULT_RANKS = "CHALLENGER,DIAMOND,EMERALD,GRANDMASTER,MASTER,PLATINUM"
DEFAULT_DAYS = 3
LANGS = ("zh_cn", "en_us")

HEADERS = {
    # 接口按网页的来源放行跨域请求，带上和网页一样的 Origin / Referer
    "Origin": "https://www.metatft.com",
    "Referer": "https://www.metatft.com/",
    "User-Agent": f"tft-helper-prototype/{__version__}",
    "Accept": "application/json",
}


class MetaTftError(RuntimeError):
    """下载或解析失败；消息是给人看的中文说明。"""


class MetaTftClient:
    """同步客户端。每个方法返回接口的原始 JSON（dict），整理交给 snapshot.py。"""

    def __init__(
        self,
        *,
        transport: httpx.BaseTransport | None = None,
        timeout: float = 25.0,
        queue: int = QUEUE_RANKED,
        ranks: str = DEFAULT_RANKS,
        days: int = DEFAULT_DAYS,
    ) -> None:
        self.queue = queue
        self.ranks = ranks
        self.days = days
        self._http = httpx.Client(
            headers=HEADERS, timeout=timeout, transport=transport, follow_redirects=True
        )

    # ---- 通用 ----
    def get(self, url: str, params: dict[str, Any] | None = None) -> Any:
        try:
            resp = self._http.get(url, params=params)
        except httpx.HTTPError as exc:
            raise MetaTftError(f"连不上 MetaTFT（{_host(url)}）：{type(exc).__name__}: {exc}") from exc
        if resp.status_code != 200:
            raise MetaTftError(f"MetaTFT 返回 HTTP {resp.status_code}（{_host(url)}{_path(url)}）")
        try:
            data = resp.json()
        except ValueError as exc:
            raise MetaTftError(f"MetaTFT 返回的不是 JSON（{_path(url)}）") from exc
        if isinstance(data, dict) and "error" in data and len(data) <= 2:
            raise MetaTftError(f"MetaTFT 报错（{_path(url)}）：{data['error']}")
        return data

    def close(self) -> None:
        self._http.close()

    def __enter__(self) -> "MetaTftClient":
        return self

    def __exit__(self, *exc: object) -> None:
        self.close()

    # ---- 各接口 ----
    def patch(self) -> dict[str, Any]:
        """{"patch": "19.2", "b_patch_version": "b", "start": ...}"""
        return self.get(f"{API}/tft-stat-api/patch")

    def comps_data(self) -> dict[str, Any]:
        return self.get(f"{API}/tft-comps-api/comps_data", {"queue": self.queue})

    def comps_stats(self, patch: str = "current") -> dict[str, Any]:
        return self.get(f"{API}/tft-comps-api/comps_stats", self.stat_params(patch))

    def stat_params(self, patch: str = "current") -> dict[str, Any]:
        """名次统计的几个接口共用的筛选：排位、版本、最近几天、段位（样本太少时允许 MetaTFT 自己放宽）。"""
        return {
            "queue": self.queue,
            "patch": patch,
            "days": self.days,
            "rank": self.ranks,
            "permit_filter_adjustment": "true",
        }

    def comp_augment_tiers(self, cluster_id: int) -> dict[str, Any]:
        return self.get(f"{API}/tft-comps-api/comp_augment_tiers", {"cluster_id": cluster_id})

    def comp_details(self, comp_id: str, cluster_id: int) -> dict[str, Any]:
        return self.get(f"{API}/tft-comps-api/comp_details", {"comp": comp_id, "cluster_id": cluster_id})

    def augment_tiers(self) -> dict[str, Any]:
        return self.get(f"{API}/tft-stat-api/augments_tiers")

    def unit_items(self) -> dict[str, Any]:
        return self.get(f"{API}/tft-comps-api/unit_items_processed")

    def items_matches(self, patch: str = "current") -> dict[str, Any]:
        return self.get(f"{API}/tft-stat-api/items_matches", self.stat_params(patch))

    def item_detail(self, item_id: str, patch: str = "current") -> dict[str, Any]:
        return self.get(f"{API}/tft-stat-api/item_detail", {**self.stat_params(patch), "itemName": item_id})

    def lookup(self, tft_set: str, lang: str = "zh_cn") -> dict[str, Any]:
        if lang not in LANGS:
            raise ValueError(f"不支持的语言 {lang}，可选 {LANGS}")
        return self.get(f"{DATA}/lookups/{tft_set}_latest_{lang}.json")


def _host(url: str) -> str:
    return httpx.URL(url).host


def _path(url: str) -> str:
    return httpx.URL(url).path

