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
    code: str = ""                 # 阵容代码里的编号（3 位十六进制，如 "432"）
    unlock: str = ""               # 要解锁才会出现在商店的英雄：解锁条件；普通英雄是空
    unlock_level: int = 0          # 解锁条件要求的等级（没有要求是 0）
    range: int = 0                 # 攻击距离（格），近战是 1
    tank: bool = False             # 定位是坦克（物理 / 魔法 / 混伤坦克）

    @property
    def unlockable(self) -> bool:
        return bool(self.unlock)

    @property
    def short_name(self) -> str:
        """头像下面放得下的名字：烈娜塔·戈拉斯克 → 烈娜塔。"""
        return self.name.split("·")[0].strip() or self.name


@dataclass(frozen=True)
class Trait:
    id: str
    name: str
    breakpoints: tuple[int, ...] = (1,)   # 激活需要的人数，如 (2, 4, 6)
    unique: bool = False                   # 独特羁绊：只有一个英雄有
    desc: str = ""

    def needed(self, level: int) -> int | None:
        """第 level 档（从 1 数）需要几个人。"""
        if 1 <= level <= len(self.breakpoints):
            return self.breakpoints[level - 1]
        return None


ITEM_KINDS = ("component", "craftable", "emblem", "radiant", "artifact", "other")
ITEM_KIND_LABELS = {"component": "散件", "craftable": "成装", "emblem": "纹章", "radiant": "光明装备", "artifact": "神器"}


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
    kinds: tuple[str, ...] = ()     # 主类：装备、经济、战力、特殊，最主要的在前（见 augtags.py）
    details: tuple[str, ...] = ()   # 细标注：大量经济、延迟战力、优质装备……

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
    place_change: float     # 比整个阵容的平均名次好多少（负数 = 更好；MetaTFT 的 place_change，所有英雄的基准都是阵容平均）
    share: float = 0.0      # 出场率：这个英雄带满 3 件时，用的是这一套的比例（阵容详情里才有）


@dataclass(frozen=True)
class ItemHolder:
    """阵容里谁带这件装备（MetaTFT comp_details 的 itemNames[].units）。"""

    unit: str
    share: float        # 这件装备有多少比例在这个英雄身上（item_pick）
    unit_rate: float    # 这个英雄上场时带着它的比例（unit_pick）
    avg: float
    count: int


@dataclass(frozen=True)
class CompItem:
    """阵容里的一件装备。"""

    item: str
    count: int
    avg: float              # 带着它时的平均名次
    rate: float             # 出场率：平均每局有几件（MetaTFT 的 pcnt，1.0 = 每局一件，两件算 2）
    holders: tuple[ItemHolder, ...] = ()   # 最常带它的英雄，多的在前（阵容详情里才有）


@dataclass(frozen=True)
class ItemCarrier:
    """一个英雄在阵容里带几件装备（comp_details 的 unit_stats[].num_items）。"""

    unit: str
    count: int                          # 上场盘数
    avg: float
    rate: float                         # 出场率：这个阵容有多少比例的对局有它
    item_shares: tuple[float, ...] = ()   # 上场时带 0 / 1 / 2 / 3 件装备的比例

    @property
    def full_rate(self) -> float:
        """上场时带满 3 件的比例。"""
        return self.item_shares[3] if len(self.item_shares) > 3 else 0.0

    @property
    def avg_items(self) -> float:
        return sum(k * share for k, share in enumerate(self.item_shares))

    @property
    def priority(self) -> float:
        """整个阵容里它带满 3 件的比例：越大越该优先给它装备。"""
        return self.rate * self.full_rate

    @property
    def full_count(self) -> int:
        return round(self.count * self.full_rate)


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
    builds: tuple[UnitBuild, ...] = ()   # MetaTFT 推荐的主 C / 主坦出装（网页阵容卡片上的那几套）
    top_items: tuple[CompItem, ...] = ()   # 阵容里最常出的装备（不带“谁带”）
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
        for top in self.top_items[:8]:
            if top.item not in out:
                out.append(top.item)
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
class ItemRating:
    """一件装备的评级（MetaTFT 网页“装备”榜的档位，算法见 ratings.py）。"""

    item: str
    tier: str
    avg: float      # 带着它的平均名次
    rate: float     # 出场率：多少比例的玩家最后带着它
    count: int
    score: float    # 越大越好，档位就是按它分的


@dataclass(frozen=True)
class ItemFit:
    """一个英雄适不适合带某件装备（MetaTFT 网页装备页的“最佳携带者”）。"""

    unit: str
    tier: str
    change: float   # 带上它以后平均名次变化多少，负数是变好
    share: float    # 这件装备有多少比例在这个英雄身上
    count: int
    score: float


@dataclass(frozen=True)
class Board:
    """某个等级时的一套阵容。"""

    level: int
    units: tuple[str, ...]
    count: int
    avg: float                   # 用这套时的平均名次
    win: float | None = None     # 前期过渡：用这套时的回合胜率（MetaTFT 的 Round Win Rate）
    early: bool = False          # True = 前期过渡（4~7 级时场上的），False = 最终停在这一级时的阵容


@dataclass
class CompDetail:
    """单个阵容的详情（comp_details 接口，打开阵容时才下载）。"""

    comp_id: str
    level_timings: tuple[tuple[int, str], ...] = ()   # (等级, 阶段)，如 (8, "4-2")
    early_boards: tuple[Board, ...] = ()               # 前期过渡：4~7 级时最常见的阵容，每级两套
    boards: tuple[Board, ...] = ()                     # 最终停在 7~11 级时的阵容，每级三套（和网页一样）
    builds: tuple[UnitBuild, ...] = ()
    star_rates: dict[str, dict[int, float]] = field(default_factory=dict)   # 英雄 → {星级: 比例}
    final_levels: tuple[tuple[int, float], ...] = ()   # (最终等级, 比例)，比例大的在前
    rolls: tuple[tuple[int, float], ...] = ()          # (等级, 在这一级平均搜几次牌)
    positions: dict[str, tuple[tuple[int, float], ...]] = field(default_factory=dict)   # 英雄 → ((格子, 比例), …)
    items: tuple[CompItem, ...] = ()                   # 阵容里的装备，出场多的在前，带“谁带”
    carriers: tuple[ItemCarrier, ...] = ()             # 带装备的英雄，带满 3 件越多越靠前

    def item(self, item_id: str) -> CompItem | None:
        for item in self.items:
            if item.item == item_id:
                return item
        return None

    def carrier(self, unit: str) -> ItemCarrier | None:
        for carrier in self.carriers:
            if carrier.unit == unit:
                return carrier
        return None

    def builds_for(self, unit: str) -> list[UnitBuild]:
        return [b for b in self.builds if b.unit == unit]

    def items_on(self, unit: str) -> list[tuple[str, float]]:
        """这个英雄上场时常带的装备和比例（多的在前）。"""
        out = [(i.item, h.unit_rate) for i in self.items for h in i.holders if h.unit == unit]
        return sorted(out, key=lambda x: -x[1])

    @property
    def three_star_rates(self) -> dict[str, float]:
        return {u: r.get(3, 0.0) for u, r in self.star_rates.items()}

    def usual_star(self, unit: str) -> int:
        """这个英雄在这个阵容里最常见是几星（没有数据时 0）。"""
        rates = self.star_rates.get(unit)
        return max(rates, key=lambda k: rates[k]) if rates else 0

    def rolls_at(self, level: int) -> float:
        return dict(self.rolls).get(level, 0.0)

    def roll_level(self) -> int | None:
        """搜牌最多的等级（速 8 是 8，6 级赌狗是 6）。"""
        best = max(self.rolls, key=lambda x: x[1], default=None)
        return best[0] if best and best[1] >= 1 else None

    def boards_at(self, level: int) -> list[Board]:
        """这一级的阵容：前期过渡在前，然后是最终停在这一级的。"""
        return [b for b in self.early_boards if b.level == level] + [b for b in self.boards if b.level == level]

    def levels(self, min_count: int = 0) -> list[int]:
        return sorted({b.level for b in self.early_boards + self.boards if b.count >= min_count})
