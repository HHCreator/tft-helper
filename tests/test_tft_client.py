"""下载：请求头、出错时的说明、并行下载整份数据、可选数据失败只记警告。"""

from __future__ import annotations

import httpx
import pytest

from tft_helper.data.metatft import MetaTftClient, MetaTftError
from tft_helper.data.snapshot import build_snapshot, load_raw, load_snapshot
from tft_fake import HYDRA, fake  # noqa: F401  （fake 是 fixture）


def test_requests_carry_metatft_origin_and_filters(fake):
    with fake.client() as client:
        client.comps_stats()
    request = fake.requests[-1]
    assert request.headers["Origin"] == "https://www.metatft.com"
    assert request.url.host == "api-hc.metatft.com"
    params = request.url.params
    assert params["queue"] == "1100" and params["patch"] == "current" and params["days"] == "3"
    assert "PLATINUM" in params["rank"] and "IRON" not in params["rank"]


def test_rank_filter_goes_into_comps_stats_and_snapshot(fake):
    with fake.client(ranks="CHALLENGER,GRANDMASTER") as client:
        snap = load_snapshot(client)
    stats = [r for r in fake.requests if r.url.path.endswith("comps_stats")]
    assert stats[-1].url.params["rank"] == "CHALLENGER,GRANDMASTER"
    assert snap.ranks == "CHALLENGER,GRANDMASTER" and snap.ranks_used == ""
    # 详情不分段位，不带 rank
    with fake.client() as client:
        client.comp_details("431004", 431)
    assert "rank" not in fake.requests[-1].url.params


def test_load_snapshot_downloads_everything(fake):
    with fake.client() as client:
        snap = load_snapshot(client)
    assert len(snap.comps) == 5 and snap.patch == "19.2b"
    paths = {r.url.path for r in fake.requests}
    assert "/lookups/TFTSet19_latest_zh_cn.json" in paths
    assert "/tft-comps-api/comp_augment_tiers" in paths
    cluster = next(r for r in fake.requests if r.url.path == "/tft-comps-api/comp_augment_tiers")
    assert cluster.url.params["cluster_id"] == "431"


def test_english_names_are_downloaded_only_when_asked(fake):
    path = "/lookups/TFTSet19_latest_en_us.json"
    with fake.client() as client:
        assert load_snapshot(client).en_names == {}
        assert path not in {r.url.path for r in fake.requests}
        raw = load_raw(client, en_names=True)
    snap = build_snapshot(raw)
    assert snap.en_names[HYDRA] == "Titanic Hydra" and snap.name(HYDRA) == "巨型九头蛇"
    assert snap.en_names["DA_Expedition"] and raw["warnings"] == []


def test_item_stats_use_the_same_filters_as_comps(fake):
    with fake.client(ranks="CHALLENGER") as client:
        client.items_matches()
        client.item_detail(HYDRA)
    ratings, detail = (r.url for r in fake.requests)
    assert ratings.path == "/tft-stat-api/items_matches" and detail.path == "/tft-stat-api/item_detail"
    assert detail.params["itemName"] == HYDRA
    for params in (ratings.params, detail.params):
        assert (params["rank"], params["queue"], params["days"], params["patch"]) == ("CHALLENGER", "1100", "3", "current")


def test_optional_failures_become_warnings(fake):
    fake.fail.add("/tft-stat-api/augments_tiers")
    with fake.client() as client:
        snap = load_snapshot(client)
    assert snap.augment_tiers == {}
    assert len(snap.warnings) == 1 and "augment_tiers" in snap.warnings[0]


def test_required_failure_raises(fake):
    fake.fail.add("/tft-comps-api/comps_stats")
    with fake.client() as client, pytest.raises(MetaTftError, match="HTTP 500"):
        load_snapshot(client)


def test_error_json_and_network_errors_raise():
    def handler(request: httpx.Request) -> httpx.Response:
        if request.url.path.endswith("comp_details"):
            return httpx.Response(200, json={"error": "Please request details for a single comp"})
        raise httpx.ConnectError("refused", request=request)

    with MetaTftClient(transport=httpx.MockTransport(handler)) as client:
        with pytest.raises(MetaTftError, match="single comp"):
            client.comp_details("1", 431)
        with pytest.raises(MetaTftError, match="连不上 MetaTFT"):
            client.patch()


def test_lookup_rejects_unknown_language(fake):
    with fake.client() as client, pytest.raises(ValueError):
        client.lookup("TFTSet19", "ko_kr")
