"""排位段位筛选：MetaTFT 的 rank 参数（逗号分隔的段位）和中文显示。

网页上是一排勾选框（默认勾铂金及以上），只影响阵容榜的名次统计（comps_stats）；
阵容详情、出装、海克斯榜不分段位（2026-12-20 实测：带不带 rank 参数返回一样）。
样本太少时（比如只勾王者）MetaTFT 会自动放宽到更大的范围，返回里 filter_adjustment 会写明。
"""

from __future__ import annotations

import re
from typing import Iterable

# 从高到低
RANKS: tuple[tuple[str, str], ...] = (
    ("CHALLENGER", "王者"),
    ("GRANDMASTER", "宗师"),
    ("MASTER", "大师"),
    ("DIAMOND", "钻石"),
    ("EMERALD", "翡翠"),
    ("PLATINUM", "铂金"),
    ("GOLD", "黄金"),
    ("SILVER", "白银"),
    ("BRONZE", "黄铜"),
    ("IRON", "黑铁"),
)
RANK_IDS = tuple(r for r, _ in RANKS)
RANK_NAMES = dict(RANKS)
_ALIASES = {
    **{name: rid for rid, name in RANKS},
    "白金": "PLATINUM",   # 铂金的旧叫法
    "青铜": "BRONZE",
}

# 和网页默认一样：铂金及以上（网页按字母排，原样照抄，请求地址和网页相同时更容易命中 CDN 缓存）
DEFAULT_RANKS = "CHALLENGER,DIAMOND,EMERALD,GRANDMASTER,MASTER,PLATINUM"


def normalize(ranks: Iterable[str] | str) -> str:
    """去重、去掉不认识的，按字母排好，逗号连起来。空的话返回默认（铂金及以上）。"""
    if isinstance(ranks, str):
        ranks = ranks.split(",")
    picked = {r.strip().upper() for r in ranks} & set(RANK_IDS)
    return ",".join(sorted(picked)) if picked else DEFAULT_RANKS


def and_above(rank: str) -> str:
    """某个段位及以上，如 and_above("DIAMOND") → 钻石、大师、宗师、王者。"""
    rank = rank.upper()
    if rank not in RANK_IDS:
        raise ValueError(f"不认识的段位 {rank}")
    return normalize(RANK_IDS[: RANK_IDS.index(rank) + 1])


def label(ranks: str) -> str:
    """给人看的说明：铂金以上 / 全部段位 / 王者 / 黄金~铂金 / 3 个段位。"""
    picked = [r for r in RANK_IDS if r in set(normalize(ranks).split(","))]
    if len(picked) == len(RANK_IDS):
        return "全部段位"
    if len(picked) == 1:
        return RANK_NAMES[picked[0]]
    idx = [RANK_IDS.index(r) for r in picked]
    contiguous = idx == list(range(idx[0], idx[-1] + 1))
    if contiguous and idx[0] == 0:
        return f"{RANK_NAMES[picked[-1]]}以上"
    if contiguous:
        return f"{RANK_NAMES[picked[-1]]}~{RANK_NAMES[picked[0]]}"
    return f"{len(picked)} 个段位"


def short_label(ranks: str) -> str:
    """按钮上的短说明：铂金+ / 全部 / 王者 / 黄金~铂金 / 3 个段位。"""
    text = label(ranks)
    if text == "全部段位":
        return "全部"
    return text[:-2] + "+" if text.endswith("以上") else text


def parse(text: str) -> str:
    """命令行参数：铂金+ / 铂金以上 / platinum+ / 大师 / 全部 / all / MASTER,GRANDMASTER。"""
    text = text.strip()
    if not text:
        return DEFAULT_RANKS
    if text.lower() in ("all", "全部", "全部段位"):
        return normalize(RANK_IDS)
    m = re.fullmatch(r"(.+?)(\+|以上|及以上)", text)
    if m:
        return and_above(_one(m.group(1)))
    return normalize(_one(part) for part in re.split(r"[,，、\s]+", text) if part)


def _one(word: str) -> str:
    word = word.strip()
    rid = _ALIASES.get(word) or word.upper()
    if rid not in RANK_IDS:
        raise ValueError(f"不认识的段位“{word}”，可选：{'、'.join(RANK_NAMES.values())}，或英文 {', '.join(RANK_IDS)}")
    return rid
