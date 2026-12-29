"""购买框的假画面：测试和效果图用。真实的主播画面不能放进仓库，这里全是画出来的，
位置、大小、泛白的幅度和节奏照 2026-12-28 从录像上量的来（见 dev/shop.py 开头），英雄的画是随机色块。
"""

from __future__ import annotations

from dataclasses import dataclass, replace
from typing import Sequence

import numpy as np
from PIL import Image, ImageDraw

from pick_fake import cjk_font, font
from tft_fake import raw_data
from tft_helper.data.snapshot import Snapshot, build_snapshot
from tft_helper.dev import shopbar as B
from tft_helper.dev.shop import CARD_BOTTOM, CARD_TOP, ROWS, ShopIndex, ShopView, ShopWatcher
from tft_helper.vision.ocr import OcrEngine
from tft_helper.vision.screen import GameWindow, Rect

COLLAB, SONA = "DA_Collab19", "DA_Sona19"
BRIGHT_S, FADE_S, PULSE_S = 1.5, 0.25, 3.3       # 泛白：亮多久、变化多久、多久一次
SEVEN_COLOR, SEVEN_FLOW = (101, 93, 179), 18     # 7 费的名字条：流动的蓝紫色，自己就会变这么多
SELL_COLOR = (21, 44, 48)                        # 拖着棋子、道具时盖在商店上的那一条，和 1 费的名字条差不多


def collab_raw() -> dict:
    """tft_fake 的那份数据里没有合奏：补上羁绊、娑娜和意外之礼（2026-12-28 从 MetaTFT 取的，只留用得着的几项）。"""
    raw = raw_data()
    zh, en = raw["lookup"], raw["lookup_en"]
    zh["traits"].append({
        "apiName": COLLAB, "name": "合奏", "type": "class", "units": [{"unit": SONA, "unit_cost": 7}],
        "desc": "【娑娜】与其他音乐艺术家携手合作演出。【合奏】弈子在受到或造成<TFTCurveTable row=\"CollabDamageInstancesToTrigger\"/>次伤害后，"
                "会【灵光一闪】，获得物理加成和法术加成。\r\n\r\n在玩家对战期间每【灵光一闪】<TFTCurveTable row=\"CollabInspirationToCashNum\"/>次，"
                "就会获得【合奏】弈子的若干复制体。(<TFTAttribute attributeID=\"TFTTraitAttributes.Stack\" precision=\"0\"/>"
                "/<TFTCurveTable row=\"CollabInspirationToCashNum\" precision=\"0\"/>)",
        "curveValues": {"CollabDamageInstancesToTrigger": [[1, 8], [2, 8]], "CollabInspirationToCashNum": [[1, 7], [2, 7]]},
        "effects": [{"minUnits": 3}, {"minUnits": 5}],
    })
    zh["traits"].append({"apiName": "DA_Sona19_UniqueTrait", "name": "音乐总监", "type": "unique",
                         "units": [{"unit": SONA, "unit_cost": 7}], "effects": [{"minUnits": 1}]})
    zh["units"].append({
        "apiName": SONA, "name": "娑娜", "cost": 7, "role": "DA_Role_MagicSpecialist", "traitApiNames": ["DA_Sona19_UniqueTrait", COLLAB],
        "unlock": {"levelRequired": 10, "manual_conditions": "【合奏】弈子在玩家对战期间【灵光一闪】20次。"},
    })
    zh["augments"].append({
        "apiName": "DA_BonusGift", "name": "意外之礼", "rarity": "Gold", "manual_tags": ["econ"],
        "desc": "每当你开启1个战利品法球时，你都有<TFTCurveTable row=\"Chance\" format=\"Percent\"/>几率获得1个灰色战利品法球。"
                "获得<TFTCurveTable row=\"StartingOrbs\"/>个灰色战利品法球。\r\n\r\n<rules>非野怪掉落的战利品法球触发几率会降低。</>",
        "curveValues": {"Chance": [[1, 0.35]], "StartingOrbs": [[1, 1]]},
    })
    en["traits"] += [{"apiName": COLLAB, "name": "Collab"}, {"apiName": "DA_Sona19_UniqueTrait", "name": "Music Director"}]
    en["units"].append({"apiName": SONA, "name": "Sona"})
    return raw


def collab_snapshot() -> Snapshot:
    return build_snapshot(collab_raw())


@dataclass(frozen=True)
class Card:
    unit: str
    collab: bool = False
    owned: bool = False
    planned: bool = False      # 在阵容规划器里：左上角有绿方块，没有它也泛白
    pair: bool = False         # 正好有两张，再买一张就升星：左上角是两颗银星，规划器的绿方块也让位给它
    grey: bool = False         # 金币不够
    spot: bool = False         # 画上有个亮点，正好在多出来的那行图标的位置
    smudge: bool = False       # 最下面那行的字看不清


def white(t: float) -> float:
    """新的一批牌出现 t 秒以后泛白到几成：一开始是亮的。"""
    t %= PULSE_S
    if t < BRIGHT_S:
        return 1.0
    if t < BRIGHT_S + FADE_S:
        return 1 - (t - BRIGHT_S) / FADE_S
    return max(0.0, (t - PULSE_S + FADE_S) / FADE_S)


class ShopPainter:
    """画一帧游戏画面。lang：en 是英文客户端，zh 是中文客户端（要有中文字体）；bar_dx：底部那一条往右挪了多少。"""

    def __init__(self, snap: Snapshot, *, lang: str = "en", bar_dx: int = 0, size: tuple[int, int] = (1920, 1080)) -> None:
        self.snap = snap
        self.lang = lang
        self.bar_dx = bar_dx
        self.size = size
        self.width = round(size[0] * B.REF_H / size[1])          # 换算成 1080 高时有多宽
        rng = np.random.default_rng(3)
        self.arena = Image.fromarray(rng.integers(50, 95, (68, 120, 3), dtype=np.uint8)).resize((self.width, B.REF_H), Image.BICUBIC)

    def name(self, ident: str) -> str:
        return self.snap.name(ident) if self.lang == "zh" else self.snap.en_names[ident]

    def _x(self, x: float) -> float:
        return x + (self.width - B.REF_W) / 2

    def _write(self, d: ImageDraw.ImageDraw, x: float, y: float, text: str, px: float, fill=(236, 230, 225), at: str = "lm") -> None:
        d.text((x, y), text, font=font(px, None if text.isascii() else cjk_font()), fill=fill, anchor=at)

    def art(self, unit: str) -> Image.Image:
        """随机色块。实际没有哪个英雄的画左上角正好是阵容规划器那种绿，所以这里也不画绿的。"""
        blocks = np.random.default_rng(sum(unit.encode())).integers(20, 235, (6, 8, 3), dtype=np.uint8)
        blocks[..., 1] = blocks.min(axis=2)
        blocks[3, 3:5] = 0                              # 英雄的画里总有几块很暗
        return Image.fromarray(blocks).resize((int(B.CARD_W), 108), Image.BICUBIC)

    def card(self, card: Card, light: float, t: float = 0.0) -> Image.Image:
        """一张牌：从 y = 920 画到 1080。light：泛白到几成；t：出现几秒了。"""
        unit = self.snap.units[card.unit]
        image = Image.new("RGB", (int(B.CARD_W), B.REF_H - 920), (3, 5, 5))
        d = ImageDraw.Draw(image)
        flow = SEVEN_FLOW * np.sin(t * 2.2)
        color = B.SHOP_COLORS.get(unit.cost) or tuple(round(c + flow) for c in SEVEN_COLOR)
        edge = tuple(round(1.2 * c) for c in color)
        d.rectangle([0, CARD_TOP - 920, B.CARD_W, 1039 - 920], fill=edge)
        art = self.art(card.unit)
        image.paste(art.convert("L").convert("RGB") if card.grey else art, (0, 932 - 920))
        d.rectangle([0, 1042 - 920, B.CARD_W, CARD_BOTTOM - 920], fill=edge)
        d.rectangle([2, 1044 - 920, B.CARD_W - 2, 1072 - 920], fill=color)
        self._write(d, 10, 1059 - 920, self.name(card.unit), 20)
        self._write(d, 172, 1059 - 920, str(unit.cost), 18)
        traits = [*unit.traits, *([COLLAB] if card.collab and COLLAB not in unit.traits else [])]
        for k, (y, trait) in enumerate(zip(ROWS, reversed(traits))):              # 合奏总在最下面
            y -= 920
            d.polygon([(19, y - 12), (29, y - 6), (29, y + 6), (19, y + 12), (9, y + 6), (9, y - 6)], fill=(18, 20, 24))
            d.ellipse([14, y - 5, 24, y + 5], outline=(235, 235, 235), width=2)   # 图标的花纹
            d.line([19, y - 6, 19, y + 6], fill=(235, 235, 235), width=2)
            self._write(d, 37, y, self.name(trait) if k or not card.smudge else "~ ~", 16)
        if card.spot:
            d.ellipse([12, ROWS[len(traits)] - 920 - 6, 26, ROWS[len(traits)] - 920 + 6], fill=(250, 250, 250))
        if light:
            image = Image.fromarray(np.clip(np.asarray(image) * (1 - 0.22 * light) + 50 * light, 0, 255).astype(np.uint8))
            ImageDraw.Draw(image).rectangle([0, 0, B.CARD_W, CARD_TOP - 921], fill=(3, 5, 5))
        if card.pair:
            for x in (12, 32):
                ImageDraw.Draw(image).regular_polygon((x, 934 - 920, 9), 5, fill=(205, 212, 222))
        elif card.planned:
            ImageDraw.Draw(image).rectangle([6, 925 - 920, 35, 955 - 920], fill=(62, 127, 88), outline=(112, 165, 136), width=2)
        return image

    def __call__(self, cards: Sequence[Card | None], *, t: float = 10.0, stage: str = "2-1", away: bool = False, selling: bool = False,
                 mouse: int | None = None, pointer: tuple[int, int, int] = (214, 186, 120), glare: int | None = None,
                 on_icon: tuple[int, int] | None = None, icon_white: bool = False) -> Image.Image:
        """cards：五格，None 是空格。t：这批牌出现几秒了。away：在看别人、三选一；selling：正拖着棋子，商店盖上了“出售”；
        mouse：鼠标停在第几格的名字条上，pointer 是它的颜色；glare：第几格的名字被一道白光盖住了；
        on_icon：鼠标停在第几格、从下往上第几行的羁绊图标上，icon_white：它在那里是白的（会被当成图标）。"""
        image = self.arena.copy()
        d = ImageDraw.Draw(image)
        d.rectangle([self._x(700), 0, self._x(1220), 36], fill=(18, 26, 30))
        box = B.STAGE_ONE if stage.startswith("1-") else B.STAGE
        self._write(d, self._x((box.x0 + box.x1) / 2), 17, stage, 22, at="mm")
        if not away:
            x = self._x(self.bar_dx)
            d.rectangle([x + 262, 872, x + B.SHOP_X0 + 5 * B.SHOP_PITCH + 6, 1080], fill=(15, 30, 30))
            d.rectangle([x + 900, 876, x + 1010, 918], fill=(22, 33, 34))
            d.rectangle([x + B.SHOP_X0 - 11, 919, x + B.SHOP_X0 + 5 * B.SHOP_PITCH, 1080], fill=(3, 5, 5))
            for k, card in enumerate(cards):
                if card is not None:
                    left = round(x + B.SHOP_X0 + k * B.SHOP_PITCH)
                    image.paste(self.card(card, white(t) if card.owned or card.planned or card.pair else 0.0, t), (left, 920))
            if mouse is not None:
                left = x + B.SHOP_X0 + mouse * B.SHOP_PITCH
                d.polygon([(left + 134, 1040), (left + 172, 1062), (left + 150, 1080), (left + 136, 1080)], fill=pointer)
            if glare is not None:
                left = x + B.SHOP_X0 + glare * B.SHOP_PITCH
                d.rectangle([left + 6, 1046, left + 100, 1070], fill=(240, 240, 240))
            if selling:
                d.rectangle([x + B.SHOP_X0 - 11, 919, x + B.SHOP_X0 + 5 * B.SHOP_PITCH, 1080], fill=SELL_COLOR)
                self._write(d, x + 990, 1000, "Sell for 3g", 40, at="mm")
            if on_icon is not None:
                left, y = x + B.SHOP_X0 + on_icon[0] * B.SHOP_PITCH, ROWS[on_icon[1]]
                d.polygon([(left + 6, y - 14), (left + 34, y + 2), (left + 20, y + 20), (left + 8, y + 20)], fill=(235, 235, 235) if icon_white else (96, 74, 40))
        return image if image.size == self.size else image.resize(self.size, Image.LANCZOS)


class Film:
    """一段假对局：一步一步说购买框里摆着什么、停留几秒，用假时钟跑 ShopWatcher。window 可以换成别的。"""

    def __init__(self, painter: ShopPainter, engine: OcrEngine, groups: str = "") -> None:
        """groups：合奏每局从哪几组里抽（写法和 dev/collab_groups.py 一样），默认不知道。"""
        self.painter = painter
        self.window: GameWindow | None = GameWindow(Rect(0, 0, *painter.size), True)
        self.now = 0.0
        self.image: Image.Image | None = None
        self.log: list[tuple[float, ShopView]] = []       # 每看一眼：什么时候、看到什么
        self._cards: tuple[Card | None, ...] = ()
        self._since = 0.0                                 # 这批牌什么时候摆出来的
        index = ShopIndex(painter.snap, {COLLAB: groups})
        self.watcher = ShopWatcher(lambda: index, find_window=lambda: self.window, make_grabber=lambda: self, make_engine=lambda: engine,
                                   clock=lambda: self.now)

    def grab(self, rect: Rect) -> Image.Image:
        return self.image.crop((rect.left, rect.top, rect.left + rect.width, rect.top + rect.height))

    def close(self) -> None:
        pass

    def play(self, seconds: float, *cards: Card | None, phase: float = 0.0, **paint) -> ShopView:
        """这么摆着过几秒，返回最后看到的。只是买走了几张，不算换了一批。phase：新的一批出现时，泛白已经过了几秒。"""
        if any(new is not None and (old is None or old.unit != new.unit) for old, new in zip(self._cards or (None,) * 5, cards)):
            self._since = self.now - phase
        self._cards = cards
        end = self.now + seconds
        while self.now < end - 1e-6:
            self.image = self.painter(cards, t=self.now - self._since, **paint)
            view = self.watcher.poll()
            self.log.append((self.now, view))
            self.now = round(self.now + view.next_poll, 3)
        return view


def marks(view: ShopView) -> dict[str, str]:
    """标了什么：英雄 → 已有（买过）、合奏。"""
    return {c.unit: "".join(word for on, word in ((c.owned, "买过" if c.planned else "已有"), (c.collab, "合奏")) if on) for c in view.marked}


__all__ = ["COLLAB", "SONA", "Card", "Film", "ShopPainter", "collab_raw", "collab_snapshot", "marks", "replace", "white"]
