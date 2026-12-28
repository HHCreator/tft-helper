"""选装备面板的假画面：测试和效果图用。真实的主播画面不能放进仓库，这里全是画出来的，
位置照 2026-12-24 从录像上量的来（见 vision/items.py 开头），图标是色块。
"""

from __future__ import annotations

import os
from functools import lru_cache
from pathlib import Path
from typing import Sequence

from PIL import Image, ImageDraw, ImageFont

from tft_helper.vision import items as I

CJK_FONTS = ["/usr/share/fonts/opentype/noto/NotoSansCJK-Regular.ttc", "/usr/share/fonts/truetype/wqy/wqy-zenhei.ttc",
             os.path.join(os.environ.get("WINDIR", r"C:\Windows"), "Fonts", "msyh.ttc")]
PANEL_TOP, CARD_TOP, CARD_BOTTOM, CARD_HALF = 0.800, 0.845, 0.978, 0.103
ICON_Y, ICON_SIDE = 0.861, 0.065
TRAIT_X = 0.043      # 商店的卡上羁绊名离卡片左边多远


def cjk_font() -> str | None:
    """这台机器上的中文字体，没有时是 None。"""
    return next((f for f in CJK_FONTS if Path(f).exists()), None)


@lru_cache(maxsize=None)
def font(px: float, path: str | None = None) -> ImageFont.FreeTypeFont:
    return ImageFont.truetype(path, round(px)) if path else ImageFont.load_default(round(px))


def _path(texts: Sequence[str]) -> str | None:
    return None if all(t.isascii() for t in texts) else cjk_font()


def arena(size: tuple[int, int] = (1920, 1080)) -> Image.Image:
    """没有面板的画面：上面是棋盘，底下是商店（五张卡，左边写着羁绊名，下面是名字和价钱）。"""
    w, h = size
    image = Image.new("RGB", size, (52, 60, 70))
    d = ImageDraw.Draw(image)
    d.rectangle((0, 0.852 * h, w, h), fill=(14, 18, 24))
    for i in range(5):
        left = w / 2 + (-0.4417 + 0.1873 * i) * h
        d.rectangle((left, 0.862 * h, left + 0.177 * h, 0.993 * h), fill=(60 + 25 * i, 90, 140 - 20 * i))
    return image


def write_shop(image: Image.Image, traits: Sequence[str], units: Sequence[str] = ()) -> Image.Image:
    """在商店的五张卡上写羁绊名（每张最多一个，正好写在选装备的名字那么高的地方）和英雄名。
    羁绊名从哪开始写是照录像里误报的那几次定的：第三、第四张都是 Ionic Spark 时，离面板上卡片的位置只差 0.018 左右。"""
    w, h = image.size
    d = ImageDraw.Draw(image)
    face = font(0.0165 * h, _path([*traits, *units]))
    for i, text in enumerate(traits):
        d.text((w / 2 + (-0.4417 + 0.1873 * i + TRAIT_X) * h, I.NAME_Y * h), text, font=face, fill=(235, 235, 235), anchor="lm")
    for i, text in enumerate(units):
        d.text((w / 2 + (-0.4417 + 0.1873 * i + 0.006) * h, 0.98 * h), text, font=face, fill=(235, 235, 235), anchor="lm")
    return image


def panel(names: Sequence[str], *, size: tuple[int, int] = (1920, 1080), slide: float = 0.0, title: str = "Choose One",
          image: Image.Image | None = None, icons: Sequence[Image.Image | None] = (), fill: tuple[int, int, int] = (20, 32, 44)) -> Image.Image:
    """选装备的面板。slide 是还差多少没滑到位（占画面高度的比例）；名字是空的那张没有字；fill 是面板的底色。"""
    w, h = size
    image = image if image is not None else arena(size)
    d = ImageDraw.Draw(image)
    dy = slide * h
    path = _path([*names, title])
    face = font((0.0165 if path else 0.014) * h, path)   # 英文按录像里量到的名字宽度定的字号
    d.rounded_rectangle((w / 2 - 0.187 * h, 0.763 * h + dy, w / 2 + 0.187 * h, 0.86 * h + dy), 0.01 * h, fill=fill)
    d.rectangle((w / 2 - 0.583 * h, PANEL_TOP * h + dy, w / 2 + 0.583 * h, h + dy), fill=fill)
    d.text((w / 2, 0.784 * h + dy), title, font=font(0.021 * h, path), fill=(232, 222, 196), anchor="mm")
    for i, name in enumerate(names):
        cx = w / 2 + (i - (len(names) - 1) / 2) * I.SPACING * h
        d.rounded_rectangle((cx - CARD_HALF * h, CARD_TOP * h + dy, cx + CARD_HALF * h, CARD_BOTTOM * h + dy), 0.004 * h,
                            fill=(31, 45, 60), outline=(120, 108, 74), width=max(1, round(0.0015 * h)))
        side = ICON_SIDE * h
        box = (round(cx - side / 2), round(ICON_Y * h + dy - side / 2), round(cx + side / 2), round(ICON_Y * h + dy + side / 2))
        icon = icons[i] if i < len(icons) else None
        d.rectangle(box, fill=(6, 8, 12))
        if icon is not None:
            edge = round(0.003 * h)
            image.paste(icon.convert("RGB").resize((box[2] - box[0] - 2 * edge, box[3] - box[1] - 2 * edge), Image.LANCZOS),
                        (box[0] + edge, box[1] + edge))
        else:
            d.rectangle((box[0] + 4, box[1] + 4, box[2] - 4, box[3] - 4), fill=(90 + 30 * i, 70, 160 - 25 * i))
        d.text((cx, I.NAME_Y * h + dy), name, font=face, fill=(238, 232, 216), anchor="mm")
    return image
