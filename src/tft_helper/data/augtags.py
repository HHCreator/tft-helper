"""海克斯分类：主类（装备 / 经济 / 战力 / 特殊）和细标注（延迟经济、大量经济、优质装备……）。

主类用 MetaTFT 名字说明里自带的两组标签：tags 是游戏自己的分类，manual_tags 是 MetaTFT 人工标的。细标注没有现成的数据，
按说明里的字和数推算（每个回合给、几个回合后才给、一共值多少金币），推算得不对的写在 FIXES 里，以它为准。
换赛季、出了新海克斯时不改代码也有标注；用 `python tools/mtft.py augs --kind` 列出来看一遍，不对的加进 FIXES。

标注只说这张海克斯本身给什么，对谁都一样，不看玩家当前的对局（Riot 的规定，见 vision/watcher.py）。
"""

from __future__ import annotations

import re
from typing import Any, Iterable

GEAR, ECON, POWER, OTHER = KINDS = ("装备", "经济", "战力", "特殊")

# 细标注和意思。顺序就是显示的顺序：地方不够时只显示前面的
DETAILS = {
    "大量经济": "一局下来大约值 30 金币以上（1 次刷新算 2 金币，1 点经验算 1 金币，弈子按费用算）",
    "大量装备": "一局下来大约有 4 件以上基础装备（1 件成装算 2 件）",
    "优质装备": "神器、光明装备、金锅铲冠冕这些平时合不出来的装备",
    "加人口": "能多上一个弈子",
    "延迟经济": "大部分要等几个回合，或者到了某个等级、阶段才拿到",
    "延迟装备": "大部分要等几个回合，或者做完条件才拿到",
    "延迟战力": "刚拿时不强，越往后越强（永久叠加，或者到后期才有用）",
    "要连胜": "赢了才有，或者连胜时更赚",
    "要连败": "输了才有，或者连败时更赚",
    "持续经济": "每个回合、每个阶段给一点，越早拿越赚",
    "战斗后段": "每场战斗打一会儿才起作用，要撑得住",
    "纹章": "给羁绊纹章",
    "绑羁绊": "玩这个羁绊的阵容才有用",
    "绑英雄": "玩这个英雄的阵容才有用",
    "看站位": "要按它的要求摆位置",
    "做任务": "完成它的任务才拿到大头",
    "换海克斯": "换成（或者再给）一张别的海克斯，或者影响下一张",
    "给经验": "升人口更快",
    "给刷新": "免费搜牌",
    "给棋子": "直接给弈子，或者弈子的复制体",
    "随机": "给什么看运气",
}

MUCH_GOLD = 30       # 值这么多金币算“大量经济”
SOME_GOLD = 6        # 装备海克斯顺带给的金币不到这么多，不算经济
ROUNDS, STAGES = 15, 4   # “每回合”“每阶段”大约能拿到几次（按 2-1 到 3-2 拿、打到五六阶段算）

# 推算得不对的：海克斯 id（去掉 DA_）→ 主类和细标注，空格分开，第一个是最主要的
FIXES: dict[str, str] = {
    # 经济
    "18_WeightTheWorth": "经济 延迟经济 给棋子",   # 等待得值
    "BirthdayPresent": "经济 大量经济 延迟经济 给棋子",   # 生日礼物
    "BonusGift": "经济 持续经济 随机",   # 意外之礼
    "BonusGiftPlus": "经济 持续经济 随机",   # 意外之礼+
    "BoosterBox": "经济 大量经济 延迟经济 给棋子",   # 强化宝盒
    "BundleOShrooms": "经济 给经验 给刷新 随机",   # 蘑菇大礼包
    "CalculatedLoss": "经济 大量经济 持续经济 要连败 给刷新",   # 存心失利
    "CalledShot": "经济 要连胜",   # 进攻宣告
    "ChampDelivery": "经济 延迟经济 给棋子",   # 弈子配送
    "ChampDeliveryPlus": "经济 延迟经济 给棋子",   # 弈子配送+
    "ChampDeliveryPlusPlus": "经济 延迟经济 给棋子",   # 弈子配送++
    "Choreographer19_DanceParty": "经济 持续经济 要连胜 绑羁绊",   # 舞蹈派对
    "ClearMind": "经济 大量经济 持续经济 给经验",   # 清晰头脑
    "Cloning": "经济 大量经济 持续经济 给棋子",   # 克隆
    "ClutteredMind": "经济 大量经济 持续经济 给经验 给棋子",   # 纷乱头脑
    "ConstructACompanion": "经济 给棋子",   # 挑个好伙计！
    "ForgeAFriend": "经济 给棋子",   # 锻造挚友
    "CraftedCrafting": "经济 持续经济 给刷新",   # 精心打造
    "CritQuintessence": "经济",   # 暴击符文+
    "Expedition": "经济 延迟经济 做任务",   # 远征
    "ExplosiveGrowth": "经济 给经验",   # 爆炸式增长
    "ExplosiveGrowthPlus": "经济 大量经济 给经验",   # 爆炸式增长+
    "FourFourTime": "经济 给刷新 给棋子",   # 四分之四拍
    "ThreeFourTime": "经济 给刷新 给棋子",   # 四分之三拍
    "Glitterbomb19_RerollExe": "经济 持续经济 绑羁绊 给刷新 给棋子",   # 刷新.exe
    "GoldenEgg": "经济 装备 大量经济 延迟经济 延迟装备",   # 金蛋
    "GoodForSomethingI": "经济 持续经济",   # 有用之材
    "GoodFOURtune": "经济 给棋子",   # 四喜临门
    "HardBargain": "经济 持续经济",   # 砍价高手
    "HedgeFund": "经济 大量经济 持续经济",   # 对冲基金
    "Hustler": "经济 持续经济",   # 花到上头
    "Kingslayer": "经济 持续经济 要连胜",   # 弑君突刺
    "LevelUp": "经济 大量经济 持续经济 给经验",   # 升级咯！
    "LuxurySubscription": "经济 大量经济 延迟经济 给棋子",   # 奢侈品订购
    "MaliciousMonetization": "经济 大量经济",   # 恶意货币化
    "Oceansong19_EconAugment": "经济 持续经济 绑羁绊 随机",   # 赶海
    "PandorasBench": "经济 持续经济 随机",   # 潘朵拉的备战席
    "ExpectedUnexpectedness": "经济 持续经济 随机",   # 意料之中的意外
    "PatientStudy": "经济 大量经济 持续经济 给经验",   # 耐心学习
    "Pilfer": "经济 装备 持续经济 延迟装备 给棋子",   # 挖角
    "PrismaticTicket": "经济 大量经济 持续经济 给刷新",   # 棱彩门票
    "QuickStreaks": "经济 持续经济 要连胜 要连败",   # 连败连胜才能连鸡
    "Recombobulator": "经济 给刷新 给棋子",   # 变形重组器
    "Renegade19_HighRolling": "经济 持续经济 绑羁绊 随机",   # 丶掷骰犭王人灬
    "ShoppingSpree": "经济 大量经济 持续经济 给刷新",   # 大买特买
    "Slammin": "经济 大量经济 持续经济 给经验",   # 物尽其用
    "SlamminPlus": "经济 大量经济 持续经济 给经验",   # 物尽其用+
    "SoloLeveling": "经济 装备 延迟装备 给经验",   # 独自升级
    "Steamroll": "经济 持续经济 要连胜 给刷新",   # 跟上节奏
    "TimeSkip": "经济 大量经济 延迟经济 给经验",   # 时间跳跃
    "UpwardMobility": "经济 大量经济 持续经济 给经验 给刷新",   # 上进心
    "WorththeWaitII": "经济 大量经济 持续经济 给棋子",   # 值得等待 II
    # 装备
    "19_AimHigh": "装备 经济 延迟装备 延迟经济",   # 志存高远
    "AllThatShimmers": "装备 经济 优质装备 持续经济",   # 闪若金鳞
    "AllThatShimmers+": "装备 经济 优质装备 持续经济",   # 闪若金鳞+
    "ShimmerscaleEssence": "装备 经济 优质装备 持续经济",   # 金鳞精萃
    "TheGoldenDragon": "装备 经济 优质装备 持续经济",   # 金霖龙
    "Augment19_Manager_ManagementTrack": "装备 经济 大量经济 持续经济 延迟装备 纹章 绑羁绊",   # 生涯规划
    "Augment19_Manager_ManagementTrackPlus": "装备 经济 持续经济 延迟装备 纹章 绑羁绊",   # 生涯规划+
    "BandOfThievesII": "装备 大量装备",   # 窃贼帮派 II
    "BandOfThievesIIPlus": "装备 大量装备",   # 窃贼帮派 II+
    "BandOfThievesIIPlusPlus": "装备 大量装备",   # 窃贼帮派 II++
    "BeltSmith2": "装备 大量装备",   # 带之工匠 II
    "Staffsmith": "装备 大量装备",   # 杖之工匠 II
    "Swordsmith": "装备 大量装备",   # 剑之工匠 II
    "BirthdayReunion": "经济 装备 延迟经济 延迟装备 给棋子",   # 生日聚会
    "BuriedTreasuresIII": "装备 大量装备 延迟装备",   # 珍藏财宝 III
    "CaretakersFavor": "装备 大量装备 延迟装备",   # 游神的眷顾
    "ComponentQuest": "装备 大量装备 延迟装备 要连胜",   # 基础装备大冒险
    "DeadlierBlades": "装备 战力 延迟战力",   # 更要命的战刃
    "DeadlierCaps": "装备 战力 延迟战力",   # 更要命的帽子
    "Flexible": "装备 大量装备 延迟装备 纹章",   # 灵活摇摆
    "Heavenscale19_TheImmortalJourney": "装备 经济 优质装备 绑英雄",   # 我欲成仙
    "LuckyGlovesPlus": "装备",   # 幸运手套+
    "OneBuffTwoBuff": "装备 经济 大量装备 给棋子",   # 1个霸符，2个霸符
    "PandorasItemsI": "装备 随机",   # 潘朵拉的装备
    "PandorasItemsIIMinus": "装备 随机",   # 潘朵拉的装备 II
    "PandorasItemsIIPlus": "装备 随机",   # 潘朵拉的装备 II+
    "PandorasItemsIIPlusPlus": "装备 随机",   # 潘朵拉的装备 II++
    "PandorasItemsIII": "装备 优质装备 随机",   # 潘朵拉的装备 III
    "Pinata": "装备 经济 持续经济",   # 皮纳塔
    "Replication": "装备",   # 反响
    "Retribution": "装备 战力 大量装备",   # 正义报复
    "Royalties": "装备 经济 大量经济 优质装备 持续经济 加人口",   # 版税
    "SalvageBin": "装备",   # 打捞桶
    "SalvageBinPlus": "装备",   # 打捞桶+
    "SpeedyDoubleKill": "装备 经济 大量经济 延迟经济",   # 一波带走俩
    "StarOfTheShow": "装备 经济 纹章 给棋子",   # 大明星
    "Swiftstriker19_DeathByAThousandCuts": "装备 经济 大量装备 延迟经济 延迟装备 绑羁绊",   # 千刀万剐
    "TacticiansKitchen": "装备 优质装备 延迟装备 加人口 纹章",   # 锅铲厨房
    "TheTraitTree": "装备 大量装备 纹章",   # 羁绊树
    "TheTraitTreePlus": "装备 大量装备 纹章",   # 羁绊树+
    "ThreeStepsAhead": "装备 经济 大量装备 延迟装备 要连败 给棋子",   # 武者之心，灭而后生
    "TraitLadder": "装备 延迟装备 纹章 做任务",   # 羁绊天梯
    "Warpath": "经济 装备 延迟经济 延迟装备 做任务 给棋子",   # 征战之路
    "WeStickTogether": "装备 战力 大量装备 纹章",   # 水乳交融
    "WorldTour": "装备 延迟装备",   # 世界巡演
    "WovenMagic": "装备 大量装备 延迟装备",   # 纺织魔法
    # 战力
    "18_FOURcing": "战力 给棋子",   # 四之力
    "19_HundredPercentChanceOfSlay": "战力 绑英雄",   # 100%的风头归我
    "19_RareCollection": "战力 延迟战力",   # 稀有珍藏
    "BodyguardTraining": "战力 延迟战力",   # 利落保镖
    "CursedCrown": "战力 加人口",   # 诅咒冠冕
    "ItsMeBaby": "战力 看站位",   # 是我，宝贝！
    "TwinGuardians": "战力 看站位",   # 双子守护神
    "SoloPlate": "装备 战力 看站位",   # 单身板甲
    "MadScience": "战力 随机",   # 科学狂人
    "TrueDamage19_PainIntoPassion": "战力 经济 持续经济 延迟战力 要连败 绑羁绊",   # 化痛苦为激情
    "InvestmentStrategy": "战力 经济 持续经济 延迟战力",   # 投资策略 II
    # 特殊
    "CheatCode": "特殊 做任务 随机",   # 作弊码
    "CheatCodeGold": "特殊 做任务 随机",   # 作弊码 II
    "CheatCodePrismatic": "特殊 做任务 随机",   # 作弊码 III
    "PandorasBox": "特殊 装备 给棋子 换海克斯 随机",   # 超级变形重组器
}

_COMPONENTS = "暴风大剑|反曲之弓|无用大棒|女神之泪|锁子甲|负极斗篷|巨人腰带|拳套|金铲铲|金锅锅"
_EACH_ROUND = re.compile(r"每(?:个)?回合|回合开始时|每场玩家对战|每次玩家对战")
_EACH_STAGE = re.compile(r"每(?:个)?阶段|每次升级|每当你升级")
_LATER = re.compile(r"(?:在|过|每)\s*\d+(?:个|场)[^。，]{0,8}(?:之)?后|到达[\d、和]+级|在\d-\d回合|接下来|\d+[^\d秒。，]{0,7}后，|次后|下\s*\d+\s*次|淘汰后|降至|完成|收集到")
_IN_FIGHT = re.compile(r"战斗(?:开始)?\s*\d+秒后|每过\s*\d+秒|每秒|停留\d+秒|每(?:存活)?\s*\d+秒[^。]{0,8}(?:额外|再|损失)")
_LASTING = re.compile(r"永久")
_NEXT_ROUNDS = re.compile(r"接下来的?\s*(\d+)个(?:回合|阶段)|下\s*(\d+)个阶段")


def _sum(pattern: str, text: str) -> float:
    return sum(float(x) for x in re.findall(pattern, text))


def _worth(sentence: str) -> float:
    """一句话里给的东西大约值多少金币。"""
    gold = _sum(r"(?<![\d~])(\d+)金币", sentence) + _sum(r"(\d+)(?:点)?(?:额外)?经验", sentence)
    gold += 2 * (_sum(r"(\d+)次(?:免费)?(?:的)?(?:商店)?刷新", sentence))
    for count, star, cost in re.findall(r"(\d+)个(?:相同的)?(?:随机)?(?:(\d)星)?(?:随机)?(\d)费", sentence):
        gold += float(count) * float(cost) * 3 ** (int(star or 1) - 1)
    return gold


def gold_worth(desc: str) -> tuple[float, float]:
    """这张海克斯一局下来大约值多少金币：(马上拿到的, 以后才拿到的)。只看说明里写明的数，看不懂的当 0。"""
    now = later = 0.0
    for sentence in re.split(r"[。\n]", desc):
        worth = _worth(sentence)
        few = _NEXT_ROUNDS.search(sentence)
        times = int(few[1] or few[2]) if few else ROUNDS if _EACH_ROUND.search(sentence) else STAGES if _EACH_STAGE.search(sentence) else 0
        if times:
            if re.match(r"立[刻即]以及", sentence):
                now += worth
            later += worth * times
        elif _LATER.search(sentence):
            later += worth
        else:
            now += worth
    return now, later


def classify(raw: dict[str, Any], desc: str) -> tuple[tuple[str, ...], tuple[str, ...]]:
    """一张海克斯的 (主类, 细标注)，最主要的在前。raw 是名字说明里的一条，desc 是填好数的说明。都看不出来时是空的。"""
    fixed = FIXES.get(re.sub(r"^DA_", "", str(raw.get("apiName") or "")))
    if fixed is not None:
        return split_labels(fixed.split())
    tags = {str(t).removeprefix("Augment.") for t in raw.get("tags") or ()}
    manual = set(raw.get("manual_tags") or ())
    if not tags and not manual:
        return (), ()
    now, later = gold_worth(desc)
    kinds = _kinds(tags, manual, now + later)
    return kinds, split_labels(_details(raw, tags, manual, desc, kinds, now, later))[1]


def split_labels(labels: Iterable[str]) -> tuple[tuple[str, ...], tuple[str, ...]]:
    """一串标注 → (主类, 细标注)。主类按写的顺序，细标注按 DETAILS 的顺序。"""
    labels = list(dict.fromkeys(labels))
    return tuple(x for x in labels if x in KINDS), tuple(d for d in DETAILS if d in labels)


def _kinds(tags: set[str], manual: set[str], gold: float) -> tuple[str, ...]:
    if "Category.RandomAugment" in tags or not manual & {"econ", "items", "combat"}:
        return (POWER,) if "Category.Hero" in tags else (OTHER,)
    gives_items = bool({t for t in tags if t.startswith(("Category.GrantsItems", "Category.GrantsEmblem"))})
    kinds = []
    if "Category.Economic" in tags:
        kinds.append(ECON)
    if "items" in manual and (gives_items or "combat" not in manual):
        kinds.append(GEAR)
    if "combat" in manual:
        kinds.append(POWER)
    if "items" in manual:
        kinds.append(GEAR)
    if "econ" in manual and (not kinds or gold >= SOME_GOLD):
        kinds.append(ECON)
    return tuple(dict.fromkeys(kinds))


def _details(raw: dict[str, Any], tags: set[str], manual: set[str], desc: str, kinds: tuple[str, ...], now: float, later: float) -> list[str]:
    out = []
    has = lambda pattern: bool(re.search(pattern, desc))   # noqa: E731
    if ECON in kinds:
        if now + later >= MUCH_GOLD:
            out.append("大量经济")
        if (_EACH_ROUND.search(desc) or _EACH_STAGE.search(desc)) and not _NEXT_ROUNDS.search(desc):
            out.append("持续经济")
        elif later > now or (_LATER.search(desc) and now < SOME_GOLD):
            out.append("延迟经济")
        if has(r"经验"):
            out.append("给经验")
        if has(r"刷新"):
            out.append("给刷新")
        if has(r"获得[^。]{0,24}(?:弈子|费英雄|英雄复制器|复制体)"):
            out.append("给棋子")
        if has(r"输掉[^。]{0,12}(?:后|时)"):
            out.append("要连败")
        elif has(r"赢[得下了][^。]{0,14}(?:后|时)"):
            out.append("要连胜")
    if GEAR in kinds:
        if has(r"神器|光明(?:版|武器|装备)|冠冕】|朔极之矛|大亨之铠|投机者之刃"):
            out.append("优质装备")
        parts = _sum(r"(\d+)件[^。，]{0,6}基础装备", desc) + 2 * _sum(r"(\d+)[件个](?:随机)?【?成装", desc) + _sum(rf"(\d+)个【(?:{_COMPONENTS})】", desc)
        if parts >= 4:
            out.append("大量装备")
        if _LATER.search(desc):
            out.append("延迟装备")
        if has(r"纹章(?!除外)"):
            out.append("纹章")
    if POWER in kinds:
        if "scaling" in manual or _LASTING.search(desc):
            out.append("延迟战力")
        elif _IN_FIGHT.search(desc):
            out.append("战斗后段")
        if any(t.startswith("Category.Positioning") for t in tags):
            out.append("看站位")
    if "Category.Hero" in tags:
        out.append("绑英雄")
    elif raw.get("associatedTraits") or raw.get("type") == "trait":
        out.append("绑羁绊")
    if has(r"任务"):
        out.append("做任务")
    if has(r"(?:随机\S{0,4}|下一个)强化符文"):
        out.append("换海克斯")
    if "Category.RandomAugment" in tags or has(r"骰子|硬币|随机奖励"):
        out.append("随机")
    return out
