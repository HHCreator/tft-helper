"""颜色、样式表和拼富文本用的小工具。"""

from __future__ import annotations

import html

from tft_helper.data.snapshot import Snapshot

FONT_FAMILIES = '"Microsoft YaHei UI", "Microsoft YaHei", "PingFang SC", "WenQuanYi Zen Hei", sans-serif'

TIER_COLORS = {"S": "#ff8a3d", "A": "#c56cf0", "B": "#4da3ff", "C": "#3ec28f", "D": "#8a93a6"}
# 英雄费用的颜色，和游戏里卡牌边框一样：1 灰 2 绿 3 蓝 4 紫 5 金，特殊单位粉色
COST_COLORS = {1: "#b8bcc6", 2: "#3fc072", 3: "#3a9cff", 4: "#c46bff", 5: "#ffb93b"}
SPECIAL_COST_COLOR = "#ff7aa8"
RARITY_COLORS = {"Silver": "#c4ccd8", "Gold": "#e9c35c", "Prismatic": "#dc96ff"}
# 海克斯的主类：装备蓝、经济黄、战力红、特殊灰紫
KIND_COLORS = {"装备": "#62b0f5", "经济": "#f4c64f", "战力": "#ff7f6e", "特殊": "#b3abd6"}
TEXT = "#e8ebf2"
DIM = "#98a1b3"
GOOD = "#3ec28f"
WARN = "#ff6b6b"
LINK = "#7fb8ff"
STAR = "#ffd166"

STYLE = f"""
QWidget {{ color: {TEXT}; font-family: {FONT_FAMILIES}; font-size: 12px; }}
#panel {{ background: rgba(17, 21, 31, 238); border: 1px solid rgba(255, 255, 255, 34); border-radius: 10px; }}
#title {{ font-size: 13px; font-weight: bold; }}
#subtitle {{ color: {DIM}; font-size: 11px; }}
QPushButton {{ background: rgba(255, 255, 255, 18); border: 1px solid rgba(255, 255, 255, 26);
    border-radius: 5px; padding: 3px 8px; }}
QPushButton:hover {{ background: rgba(255, 255, 255, 34); }}
QPushButton:checked {{ background: rgba(255, 138, 61, 70); border-color: rgba(255, 138, 61, 160); }}
QPushButton#tab {{ padding: 4px 0; font-size: 12px; }}
QLabel#chip {{ background: rgba(17, 21, 31, 235); border: 1px solid rgba(255, 138, 61, 160); border-radius: 6px;
    padding: 4px 10px; font-weight: bold; }}
QPushButton#icon {{ padding: 0; min-width: 22px; max-width: 22px; min-height: 20px; max-height: 20px; }}
QToolButton#component {{ background: rgba(255, 255, 255, 18); border: 1px solid rgba(255, 255, 255, 26);
    border-radius: 5px; padding: 3px 1px 2px 1px; font-size: 11px; }}
QToolButton#component:hover {{ background: rgba(255, 255, 255, 34); }}
QToolButton#component[have="true"] {{ background: rgba(63, 192, 114, 60); border-color: rgba(63, 192, 114, 150); }}
QToolButton#built {{ background: rgba(255, 255, 255, 12); border: 1px solid rgba(255, 255, 255, 20);
    border-radius: 4px; padding: 2px 0 1px 0; font-size: 10px; }}
QToolButton#built:hover {{ background: rgba(255, 255, 255, 30); }}
QToolButton#built[have="true"] {{ background: rgba(63, 192, 114, 60); border-color: rgba(63, 192, 114, 150); }}
QLineEdit {{ background: rgba(0, 0, 0, 90); border: 1px solid rgba(255, 255, 255, 40); border-radius: 5px;
    padding: 4px 6px; selection-background-color: #ff8a3d; }}
QScrollArea, QScrollArea > QWidget > QWidget {{ background: transparent; border: none; }}
QScrollBar:vertical {{ background: transparent; width: 8px; margin: 0; }}
QScrollBar::handle:vertical {{ background: rgba(255, 255, 255, 50); border-radius: 4px; min-height: 24px; }}
QScrollBar::add-line:vertical, QScrollBar::sub-line:vertical {{ height: 0; }}
QFrame#row {{ background: rgba(255, 255, 255, 10); border: 1px solid transparent; border-radius: 6px; }}
QFrame#row:hover {{ background: rgba(255, 255, 255, 24); border-color: rgba(255, 255, 255, 40); }}
QFrame#row[target="true"] {{ border-color: rgba(255, 209, 102, 170); }}
QListWidget {{ background: transparent; border: none; outline: none; }}
QListWidget::item {{ padding: 4px 4px; border-bottom: 1px solid rgba(255, 255, 255, 14); }}
QListWidget::item:selected {{ background: rgba(255, 255, 255, 26); color: {TEXT}; }}
QCheckBox {{ color: {DIM}; font-size: 11px; }}
QToolTip {{ color: {TEXT}; background: #1b2130; border: 1px solid #3a4256; padding: 4px; }}
QPushButton#small {{ padding: 1px 6px; font-size: 11px; }}
QPushButton#rank {{ padding: 2px 8px; font-size: 11px; }}
QPushButton#rank::menu-indicator {{ subcontrol-position: right center; subcontrol-origin: padding; left: -2px; }}
QPushButton#level {{ padding: 2px 0; font-size: 11px; min-width: 38px; }}
QPushButton#level[main="true"] {{ color: {STAR}; border-color: rgba(255, 209, 102, 110); }}
QPushButton#level:disabled {{ color: rgba(255, 255, 255, 70); }}
QFrame#update {{ background: rgba(255, 209, 102, 28); border: 1px solid rgba(255, 209, 102, 110); border-radius: 6px; }}
QPushButton#update {{ background: rgba(255, 138, 61, 150); border-color: rgba(255, 138, 61, 220); padding: 2px 12px; font-weight: bold; }}
QPushButton#update:disabled {{ background: rgba(255, 255, 255, 18); border-color: rgba(255, 255, 255, 26); }}
QPushButton#update:hover {{ background: rgba(255, 138, 61, 200); }}
QDialog {{ background: #1b2130; }}
QTextBrowser {{ background: rgba(0, 0, 0, 90); border: 1px solid rgba(255, 255, 255, 40); border-radius: 5px; padding: 2px 4px; }}
QProgressBar {{ background: rgba(0, 0, 0, 90); border: 1px solid rgba(255, 255, 255, 40); border-radius: 5px; height: 12px; }}
QProgressBar::chunk {{ background: #ff8a3d; border-radius: 4px; }}
QPushButton:disabled {{ color: rgba(255, 255, 255, 70); }}
QMenu {{ background: #1b2130; border: 1px solid #3a4256; padding: 4px 0; }}
QMenu::item {{ padding: 4px 20px 4px 24px; }}
QMenu::item:selected {{ background: rgba(255, 138, 61, 70); }}
QMenu::separator {{ height: 1px; background: #3a4256; margin: 4px 8px; }}
"""


def e(text: str) -> str:
    return html.escape(text, quote=False)


def span(text: str, color: str, *, bold: bool = False, size: int = 0) -> str:
    style = f"color:{color}"
    if bold:
        style += "; font-weight:bold"
    if size:
        style += f"; font-size:{size}px"
    return f'<span style="{style}">{e(text)}</span>'


def dim(text: str, size: int = 11) -> str:
    return span(text, DIM, size=size)


def cost_color(cost: int) -> str:
    return COST_COLORS.get(cost, SPECIAL_COST_COLOR if cost else DIM)


def keep(text: str) -> str:
    """换行时不拆开这段字（中文默认每个字之间都能换行，英雄名被拆成两行很难认）。"""
    return "\u2060".join(text)


def unit_html(snap: Snapshot, unit_id: str, *, star: bool = False, bold: bool = False) -> str:
    text = keep(snap.name(unit_id) + ("★" if star else ""))
    return span(text, cost_color(snap.unit_cost(unit_id)), bold=bold)


def p(html_text: str, top: int = 0) -> str:
    """一段（QLabel 的富文本里用段落排版比 <br> 好控制间距）。"""
    return f'<p style="margin-top:{top}px; margin-bottom:0px">{html_text}</p>'


def tier_badge(tier: str) -> str:
    color = TIER_COLORS.get(tier, DIM)
    return f'<span style="color:#11151f; background:{color}; font-weight:bold">&nbsp;{e(tier)}&nbsp;</span>'


def kind_badge(kind: str) -> str:
    color = KIND_COLORS.get(kind, DIM)
    return f'<span style="color:#11151f; background:{color}; font-size:10px; font-weight:bold">&nbsp;{e(kind)}&nbsp;</span>'


def pct(value: float | None, digits: int = 1) -> str:
    return "-" if value is None else f"{value * 100:.{digits}f}%"
