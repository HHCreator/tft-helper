"""段位筛选：MetaTFT 的 rank 参数和中文说明。"""

from __future__ import annotations

import pytest

from tft_helper.data import ranks


def test_default_is_platinum_and_above_like_the_website():
    assert ranks.DEFAULT_RANKS == "CHALLENGER,DIAMOND,EMERALD,GRANDMASTER,MASTER,PLATINUM"
    assert ranks.and_above("PLATINUM") == ranks.DEFAULT_RANKS
    assert ranks.label(ranks.DEFAULT_RANKS) == "铂金以上"
    assert ranks.short_label(ranks.DEFAULT_RANKS) == "铂金+"


def test_normalize_dedupes_sorts_and_falls_back():
    assert ranks.normalize("master, challenger,MASTER") == "CHALLENGER,MASTER"
    assert ranks.normalize(["GOLD", "nonsense"]) == "GOLD"
    assert ranks.normalize("") == ranks.DEFAULT_RANKS
    assert ranks.normalize([]) == ranks.DEFAULT_RANKS


@pytest.mark.parametrize("value, text, short", [
    ("CHALLENGER", "王者", "王者"),
    ("CHALLENGER,GRANDMASTER,MASTER", "大师以上", "大师+"),
    ("GOLD,PLATINUM", "黄金~铂金", "黄金~铂金"),
    ("GOLD,MASTER", "2 个段位", "2 个段位"),
    (",".join(ranks.RANK_IDS), "全部段位", "全部"),
])
def test_labels(value, text, short):
    assert ranks.label(value) == text
    assert ranks.short_label(value) == short


@pytest.mark.parametrize("arg, expected", [
    ("铂金+", ranks.DEFAULT_RANKS),
    ("白金以上", ranks.DEFAULT_RANKS),
    ("platinum+", ranks.DEFAULT_RANKS),
    ("大师+", "CHALLENGER,GRANDMASTER,MASTER"),
    ("王者", "CHALLENGER"),
    ("黄金 铂金", "GOLD,PLATINUM"),
    ("MASTER,GRANDMASTER", "GRANDMASTER,MASTER"),
    ("全部", ",".join(sorted(ranks.RANK_IDS))),
    ("青铜", "BRONZE"),
])
def test_parse(arg, expected):
    assert ranks.parse(arg) == expected


def test_parse_rejects_unknown():
    with pytest.raises(ValueError, match="不认识的段位"):
        ranks.parse("钻石二")
