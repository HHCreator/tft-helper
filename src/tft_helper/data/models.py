"""整理后的数据结构。id 都是 MetaTFT 的 apiName（如 DA_Thresh19、DA_InfinityEdge）。"""

from __future__ import annotations

import re
from dataclasses import dataclass, field

TIERS = ("S", "A", "B", "C", "D")

# 阵容 tier 按平均名次分档。MetaTFT 网页没有写规则，这是 2026-12-20 对照网页（19.2b，53 个阵容）
# 得出的分界：S < 4.25 ≤ A < 4.5 ≤ B < 4.75 ≤ C < 5.0 ≤ D
TIER_BOUNDS = ((4.25, "S"), (4.5, "A"), (4.75, "B"), (5.0, "C"))

RARITY_LABELS = {"Silver": "银", "Gold": "金", "Prismatic": "彩"}


def comp_tier(avg: float) -> str:
    for bound, tier in TIER_BOUNDS:
        if avg < bound:
            return tier
    return "D"


def pretty_id(api_name: str) -> str:
    """没有名字时的兜底：DA_Thresh19 → Thresh，DA_Component_BFSword → BFSword。"""
    name = re.sub(r"^(DA|TFT\d*)_(Component_|Item_|Artifact_)?", "", api_name)
    name = re.sub(r"_?\d+$", "", name)
    return name.replace("_", " ") or api_name


@dataclass(frozen=True)
class Unit:
    id: str
    name: str
    cost: int
    traits: tuple[str, ...] = ()   # 羁绊 id
    role: str = ""                 # 定位，如“魔法坦克”


@dataclass(frozen=True)
class Trait:
    id: str
    name: str
    breakpoints: tuple[int, ...] = (1,)   # 激活需要的人数，如 (2, 4, 6)
    unique: bool = False                   # 独特羁绊：只有一个英雄有

    def needed(self, level: int) -> int | None:
        """第 level 档（从 1 数）需要几个人。"""
        if 1 <= level <= len(self.breakpoints):
            return self.breakpoints[level - 1]
        return None


ITEM_KINDS = ("component", "craftable", "emblem", "radiant", "artifact", "other")


@dataclass(frozen=True)
class Item:
    id: str
    name: str
    kind: str                              # ITEM_KINDS 之一
    composition: tuple[str, ...] = ()      # 合成用的两个散件
    desc: str = ""


@dataclass(frozen=True)
class Augment:
    id: str
    name: str
    rarity: str = ""     # Silver / Gold / Prismatic
    desc: str = ""
    tier: str = ""       # MetaTFT 海克斯强度榜的档位（S/A/B/C），不在榜上是空

    @property
    def rarity_label(self) -> str:
        return RARITY_LABELS.get(self.rarity, "")


@dataclass(frozen=True)
class UnitBuild:
    """一个英雄在这个阵容里的一套三件装备。"""

    unit: str
    items: tuple[str, ...]
    count: int
    avg: float              # 出这套时的平均名次
    place_change: float     # 比这个英雄在阵容里的平均名次好多少（负数 = 更好）


@dataclass(frozen=True)
class CompAugment:
    id: str
    tier: str


@dataclass(frozen=True)
class CompTrait:
    id: str
    level: int            # 激活到第几档
    needed: int | None    # 这一档要几个人（查不到时 None）


@dataclass
class Comp:
    id: str                         # MetaTFT 的聚类 id，如 "431004"
    name: str                       # 本地化的名字，如“古典乐 锤石”
    tier: str
    avg: float                      # 平均名次
    top4: float | None              # 前四率 0~1
    win: float | None               # 吃鸡率 0~1
    share: float                    # 选取率：所有玩家里玩这个阵容的比例 0~1
    count: int                      # 样本（盘数）
    units: tuple[str, ...]          # 最终阵容，主 C 在前，其余按费用从高到低
    carries: tuple[str, ...] = ()   # 有推荐出装的英雄（主 C、主坦）
    three_stars: tuple[str, ...] = ()   # 常追三星的英雄
    traits: tuple[CompTrait, ...] = ()
    levelling: str = ""             # MetaTFT 原文：Fast 8 / lvl 6 / Standard
    builds: tuple[UnitBuild, ...] = ()
    top_items: tuple[tuple[str, int, float], ...] = ()   # (装备, 次数, 平均名次)
    augments: tuple[CompAugment, ...] = ()
    name_ids: tuple[str, ...] = ()

    def best_build(self, unit: str) -> UnitBuild | None:
        for build in self.builds:
            if build.unit == unit:
                return build
        return None

    def wanted_items(self) -> list[str]:
        """这个阵容想要的成装：推荐出装里的，加上阵容里最常出的几件，去重保序。"""
        out: list[str] = []
        for build in self.builds:
            for item in build.items:
                if item not in out:
                    out.append(item)
        for item, _count, _avg in self.top_items[:8]:
            if item not in out:
                out.append(item)
        return out


@dataclass(frozen=True)
class UnitStat:
    unit: str
    count: int
    avg: float
    pick: float                     # 每局有多少比例的玩家用了它
    items: tuple[str, ...] = ()     # 最常出的装备


@dataclass(frozen=True)
class ItemStat:
    item: str
    count: int
    avg: float
    pick: float
    units: tuple[str, ...] = ()     # 最常带它的英雄


@dataclass(frozen=True)
class Board:
    """某个等级时的一套阵容。"""

    level: int
    units: tuple[str, ...]
    count: int
    avg: float


@dataclass
class CompDetail:
    """单个阵容的详情（comp_details 接口，打开阵容时才下载）。"""

    comp_id: str
    level_timings: tuple[tuple[int, str], ...] = ()   # (等级, 阶段)，如 (8, "4-2")
    early_boards: tuple[Board, ...] = ()               # 前期过渡（4~6 级）
    boards: tuple[Board, ...] = ()                     # 7 级以后每个等级最好的一套
    builds: tuple[UnitBuild, ...] = ()
    three_star_rates: dict[str, float] = field(default_factory=dict)   # 英雄 → 三星的比例
    final_levels: tuple[tuple[int, float], ...] = ()   # (最终等级, 比例)
