"""测试用的假 MetaTFT 和 fixture。

测试模块里 `from tft_fake import fake, snap` 就能用这两个 fixture。

tests/fixtures/metatft 里是 2026-12-20 从 MetaTFT（api-hc.metatft.com / data.metatft.com，S19 19.2b）取的真实数据，
已裁剪：阵容只留 5 个（431004 古典乐锤石、431000 主宰艾希、431010 非主流奇亚娜、431022 花式射手德莱文、
431057 舞者凯隐（选取率很低，测“冷门”）），lookup 只留这些阵容用到的英雄、羁绊和全部散件、成装，
海克斯强度榜每档只留几个，海克斯强度榜原有的整理者账号信息已删掉。
comp_details 有 431004（速 8）和 431000（6 级赌狗）两个：前期过渡每级留两套，各等级阵容每级留 score 前三套，
站位只留这些阵容用到的英雄、每人前 6 个格子。
items_matches（装备评级）、item_detail（巨型九头蛇的适配英雄，留了 30 盘以上的英雄）、lookup_en_us（只有名字）
是 2026-12-24 取的，同一个版本。
"""

from __future__ import annotations

import copy
import json
from pathlib import Path
from typing import Any

import httpx
import pytest

from tft_helper.data.metatft import MetaTftClient
from tft_helper.data.snapshot import Snapshot, build_snapshot

FIXTURES = Path(__file__).parent / "fixtures" / "metatft"

ROUTES = {
    "/tft-comps-api/comps_data": "comps_data",
    "/tft-comps-api/comps_stats": "comps_stats",
    "/tft-comps-api/comp_augment_tiers": "comp_augment_tiers",
    "/tft-stat-api/augments_tiers": "augment_tiers",
    "/tft-comps-api/unit_items_processed": "unit_items",
    "/tft-stat-api/items_matches": "items_matches",
    "/tft-stat-api/patch": "patch",
    "/lookups/TFTSet19_latest_zh_cn.json": "lookup_zh_cn",
    "/lookups/TFTSet19_latest_en_us.json": "lookup_en_us",
}
# item_detail 有 fixture 的装备
HYDRA = "DA_Artifact_TitanicHydra"


def load(name: str) -> Any:
    return json.loads((FIXTURES / f"{name}.json").read_text(encoding="utf-8"))


def raw_data() -> dict[str, Any]:
    return {
        "comps_data": load("comps_data"),
        "comps_stats": load("comps_stats"),
        "comp_augment_tiers": load("comp_augment_tiers"),
        "augment_tiers": load("augment_tiers"),
        "unit_items": load("unit_items"),
        "items_matches": load("items_matches"),
        "patch": load("patch"),
        "lookup": load("lookup_zh_cn"),
        "lookup_en": load("lookup_en_us"),
    }


class FakeMetaTft:
    """按路径返回 fixture；fail 里的路径返回 500。记下收到的请求。"""

    def __init__(self) -> None:
        details = {f.stem for pattern in ("comp_details_*.json", "item_detail_*.json") for f in FIXTURES.glob(pattern)}
        self.files = {name: load(name) for name in set(ROUTES.values()) | details}
        self.fail: set[str] = set()
        self.requests: list[httpx.Request] = []
        self.stats_by_rank: dict[str, Any] = {}   # rank 参数 → 换掉的 comps_stats（测换段位）
        self.items_by_rank: dict[str, Any] = {}   # rank 参数 → 换掉的 items_matches

    def handler(self, request: httpx.Request) -> httpx.Response:
        self.requests.append(request)
        path = request.url.path
        if path in self.fail:
            return httpx.Response(500, json={"error": "boom"})
        if path == "/tft-comps-api/comps_stats" and request.url.params.get("rank") in self.stats_by_rank:
            return httpx.Response(200, json=copy.deepcopy(self.stats_by_rank[request.url.params["rank"]]))
        if path == "/tft-stat-api/items_matches" and request.url.params.get("rank") in self.items_by_rank:
            return httpx.Response(200, json=copy.deepcopy(self.items_by_rank[request.url.params["rank"]]))
        if path == "/tft-stat-api/item_detail":
            name = f"item_detail_{request.url.params.get('itemName')}"
            if name in self.files:
                return httpx.Response(200, json=copy.deepcopy(self.files[name]))
            return httpx.Response(404, json={"error": "not found"})
        if path == "/tft-comps-api/comp_details":
            comp = request.url.params.get("comp")
            name = f"comp_details_{comp}"
            if name in self.files:
                return httpx.Response(200, json=copy.deepcopy(self.files[name]))
            return httpx.Response(200, json={"error": "Please request details for a single comp"})
        name = ROUTES.get(path)
        if name is None:
            return httpx.Response(404, json={"error": "not found"})
        return httpx.Response(200, json=copy.deepcopy(self.files[name]))

    def client(self, **kwargs: Any) -> MetaTftClient:
        return MetaTftClient(transport=httpx.MockTransport(self.handler), **kwargs)


@pytest.fixture
def fake() -> FakeMetaTft:
    return FakeMetaTft()


@pytest.fixture(scope="session")
def snap() -> Snapshot:
    return build_snapshot(raw_data())
