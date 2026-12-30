"""一个阵容的完整内容：最终阵容头像、要解锁的英雄、出装、装备优先级、优先给谁带装备、每个等级的阵容和站位。
阵容页的详情和目标页共用。装备都用小图标表示，鼠标停上去看名字和合成。"""

from __future__ import annotations

from PySide6.QtCore import Qt, Signal
from PySide6.QtGui import QMouseEvent
from PySide6.QtWidgets import QButtonGroup, QFrame, QHBoxLayout, QLabel, QPushButton, QVBoxLayout, QWidget

from tft_helper import advisor
from tft_helper.data.models import Board, Comp, CompDetail, ItemCarrier, UnitBuild
from tft_helper.data.snapshot import Snapshot
from tft_helper.data.tactics import StatComp
from tft_helper.ui import render
from tft_helper.ui.icons import IconCache
from tft_helper.ui.reference import Notes
from tft_helper.ui.theme import DIM, WARN, dim, p, pct, span
from tft_helper.ui.widgets import CopyCodeButton, HexBoard, ItemStrip, ItemTile, UnitStrip, UnitTile


def rich_label(text: str = "") -> QLabel:
    label = QLabel(text)
    label.setTextFormat(Qt.TextFormat.RichText)
    label.setWordWrap(True)
    label.setAlignment(Qt.AlignmentFlag.AlignTop | Qt.AlignmentFlag.AlignLeft)
    return label


def dim_label(text: str) -> QLabel:
    label = QLabel(text)
    label.setWordWrap(True)
    label.setStyleSheet(f"color:{DIM}; font-size:10px")
    return label


def repolish(widget: QWidget) -> None:
    widget.style().unpolish(widget)
    widget.style().polish(widget)


def drop_widgets(layout: QVBoxLayout | QHBoxLayout, widgets: list[QWidget]) -> None:
    for widget in widgets:
        layout.removeWidget(widget)
        widget.hide()
        widget.setParent(None)
        widget.deleteLater()
    widgets.clear()


# ---------------------------------------------------------------------------
# 装备
# ---------------------------------------------------------------------------

class BuildRow(QWidget):
    """一套三件装备：可选的英雄头像 + 三个装备图标（可选带合成散件）+ 右边一段小字。"""

    def __init__(
        self,
        icons: IconCache,
        snap: Snapshot,
        build: UnitBuild,
        *,
        text: str = "",
        unit: bool = True,
        star: bool = False,
        recipe: bool = False,
        size: int = 24,
        label: str | None = None,
    ) -> None:
        """label 不是 None 时左边留一列小字（"" = 空着，用来和上一行对齐）。"""
        super().__init__()
        self.build = build
        h = QHBoxLayout(self)
        h.setContentsMargins(0, 0, 0, 0)
        h.setSpacing(3)
        if label is not None:
            tag = dim_label(label)
            tag.setFixedWidth(26)
            h.addWidget(tag, 0, Qt.AlignmentFlag.AlignVCenter)
        self.unit = UnitTile(icons, snap, build.unit, star=3 if star else 0, carry=True) if unit else None
        if self.unit is not None:
            h.addWidget(self.unit, 0, Qt.AlignmentFlag.AlignTop)
            h.addSpacing(3)
        self.tiles = [ItemTile(icons, snap, item, size=size, recipe=recipe) for item in build.items]
        for tile in self.tiles:
            h.addWidget(tile, 0, Qt.AlignmentFlag.AlignTop)
        self.text = rich_label(text)
        h.addSpacing(4)
        h.addWidget(self.text, 1, Qt.AlignmentFlag.AlignVCenter)

    def items(self) -> list[str]:
        return [t.item_id for t in self.tiles]


class CarrierBlock(QWidget):
    """优先给谁带装备里的一个英雄：头像、带满 3 件的比例、常带的装备、最常见的几套整套出装。"""

    def __init__(self, icons: IconCache, snap: Snapshot, comp: Comp, detail: CompDetail, carrier: ItemCarrier, *, builds: int = 3) -> None:
        super().__init__()
        self.carrier = carrier
        h = QHBoxLayout(self)
        h.setContentsMargins(0, 2, 0, 2)
        h.setSpacing(6)
        self.unit = UnitTile(icons, snap, carrier.unit, star=3 if carrier.unit in comp.three_stars else 0, carry=True)
        h.addWidget(self.unit, 0, Qt.AlignmentFlag.AlignTop)
        right = QVBoxLayout()
        right.setSpacing(3)
        self.header = rich_label(render.carrier_header_html(snap, carrier))
        right.addWidget(self.header)
        common = advisor.carrier_items(snap, detail, carrier.unit)
        self.common = ItemStrip()
        self.common.set_tiles([
            ItemTile(icons, snap, item, size=22, caption=pct(rate, 0),
                     tooltip_lines=[f"{snap.name(carrier.unit)} 上场时带它的比例 {pct(rate, 0)}"])
            for item, rate in common
        ])
        if common:
            row = QHBoxLayout()
            row.setSpacing(3)
            tag = dim_label("常带")
            tag.setFixedWidth(26)
            row.addWidget(tag, 0, Qt.AlignmentFlag.AlignTop)
            row.addWidget(self.common, 1)
            right.addLayout(row)
        self.builds = [
            BuildRow(icons, snap, b, text=render.build_stats_html(b), unit=False, size=22, label="整套" if i == 0 else "")
            for i, b in enumerate(detail.builds_for(carrier.unit)[:builds])
        ]
        for row_widget in self.builds:
            right.addWidget(row_widget)
        h.addLayout(right, 1)


class BoardRow(QFrame):
    """某个等级的一套阵容：说明、复制阵容代码、头像。点一下在下面的棋盘上看它的站位。"""

    clicked = Signal(int)

    def __init__(self, icons: IconCache, index: int) -> None:
        super().__init__()
        self.index = index
        self.setObjectName("row")
        self.setCursor(Qt.CursorShape.PointingHandCursor)
        v = QVBoxLayout(self)
        v.setContentsMargins(6, 4, 6, 4)
        v.setSpacing(2)
        head = QHBoxLayout()
        self.header = rich_label()
        self.header.setAttribute(Qt.WidgetAttribute.WA_TransparentForMouseEvents)
        self.copy = CopyCodeButton("复制代码")
        self.copy.setObjectName("small")
        head.addWidget(self.header, 1)
        head.addWidget(self.copy, 0, Qt.AlignmentFlag.AlignTop)
        v.addLayout(head)
        self.strip = UnitStrip(icons)
        v.addWidget(self.strip)

    def set_selected(self, selected: bool) -> None:
        self.setProperty("target", "true" if selected else "false")
        repolish(self)

    def mousePressEvent(self, event: QMouseEvent) -> None:
        if event.button() == Qt.MouseButton.LeftButton:
            event.accept()
            return
        super().mousePressEvent(event)

    def mouseReleaseEvent(self, event: QMouseEvent) -> None:
        if event.button() == Qt.MouseButton.LeftButton and self.rect().contains(event.position().toPoint()):
            self.clicked.emit(self.index)
        super().mouseReleaseEvent(event)


class LevelBoards(QWidget):
    """每个等级：一排等级按钮（什么时候升、搜几次牌），选中的等级的阵容，和选中那套的站位棋盘。"""

    MIN_COUNT = 200      # 盘数太少的阵容不列（MetaTFT 每级前三套里偶尔有几十盘的）
    MAX_LEVEL = 10

    def __init__(self, icons: IconCache) -> None:
        super().__init__()
        self.icons = icons
        self.snap: Snapshot | None = None
        self.comp: Comp | None = None
        self.detail: CompDetail | None = None
        self.level: int | None = None
        self.boards: list[Board] = []
        self.rows: list[BoardRow] = []
        self.buttons: dict[int, QPushButton] = {}

        v = QVBoxLayout(self)
        v.setContentsMargins(0, 0, 0, 0)
        v.setSpacing(4)
        self.level_bar = QHBoxLayout()
        self.level_bar.setSpacing(3)
        self.group = QButtonGroup(self)
        self.group.setExclusive(True)
        v.addLayout(self.level_bar)
        v.addWidget(dim_label(render.ROLLS_NOTE))
        self.info = rich_label()
        v.addWidget(self.info)
        self.rows_layout = QVBoxLayout()
        self.rows_layout.setSpacing(4)
        v.addLayout(self.rows_layout)
        self.board = HexBoard(icons)
        v.addWidget(self.board)
        v.addWidget(dim_label("站位：上面是第一排（靠近对手）。每个英雄放在它在这个阵容里最常站的格子，和 MetaTFT 网页一样。"))

    def available(self, level: int) -> list[Board]:
        if self.detail is None:
            return []
        return [b for b in self.detail.boards_at(level) if b.count >= self.MIN_COUNT]

    def set_data(self, snap: Snapshot, comp: Comp, detail: CompDetail) -> None:
        self.snap, self.comp, self.detail = snap, comp, detail
        for button in self.buttons.values():
            self.group.removeButton(button)
            self.level_bar.removeWidget(button)
            button.hide()
            button.setParent(None)
            button.deleteLater()
        self.buttons = {}
        levels = sorted(
            {lvl for lvl, _ in detail.level_timings} | set(detail.levels(self.MIN_COUNT)) | {lvl for lvl, n in detail.rolls if n >= 1}
        )
        levels = [lvl for lvl in levels if 4 <= lvl <= self.MAX_LEVEL]
        main = detail.roll_level()
        for level in levels:
            button = QPushButton(render.level_card_text(detail, level))
            button.setObjectName("level")
            button.setCheckable(True)
            button.setProperty("main", "true" if level == main else "false")
            button.setEnabled(bool(self.available(level)))
            if not button.isEnabled():
                button.setToolTip("MetaTFT 没有这一级的阵容数据")
            button.clicked.connect(lambda _checked=False, lvl=level: self.select_level(lvl))
            self.group.addButton(button)
            self.level_bar.addWidget(button)
            self.buttons[level] = button
        enabled = [lvl for lvl in levels if self.available(lvl)]
        finals = [lvl for lvl, _share in detail.final_levels if lvl in enabled]
        if main in enabled:
            default = main
        elif finals:
            default = finals[0]
        else:
            default = enabled[0] if enabled else None
        self.select_level(default)

    def select_level(self, level: int | None) -> None:
        self.level = level
        for row in self.rows:
            self.rows_layout.removeWidget(row)
            row.hide()
            row.setParent(None)
            row.deleteLater()
        self.rows = []
        snap, comp, detail = self.snap, self.comp, self.detail
        if level is None or snap is None or comp is None or detail is None:
            self.info.setText(p(dim("MetaTFT 没有这个阵容各等级的阵容数据")))
            self.boards = []
            if snap is not None:
                self.board.set_units(snap, {})
            return
        if level in self.buttons:
            self.buttons[level].setChecked(True)
        self.info.setText(render.level_info_html(detail, level))
        self.boards = self.available(level)
        for i, b in enumerate(self.boards):
            row = BoardRow(self.icons, i)
            row.header.setText(render.board_header_html(b))
            row.copy.set_code(advisor.team_code(snap, b.units))
            row.strip.set_units(snap, advisor.by_cost(snap, b.units), stars=() if b.early else comp.three_stars, carries=comp.carries)
            row.clicked.connect(self.select_board)
            self.rows_layout.addWidget(row)
            self.rows.append(row)
        self.select_board(0)

    def select_board(self, index: int) -> None:
        if not self.boards or self.snap is None or self.detail is None or self.comp is None:
            return
        index = max(0, min(index, len(self.boards) - 1))
        for row in self.rows:
            row.set_selected(row.index == index)
        board = self.boards[index]
        cells = advisor.board_positions(self.snap, self.detail, board.units)
        self.board.set_units(self.snap, cells, () if board.early else self.comp.three_stars)


class CompView(QWidget):
    """compact=True（目标页）：不列平均名次等统计和羁绊，标题换成“要凑的英雄”“装备怎么合”，整套出装每人只列两套。"""

    PRIORITY_TOP = 8   # 一行放得下 8 个
    PARTNERS_TOP = 8

    def __init__(self, icons: IconCache, *, compact: bool = False) -> None:
        super().__init__()
        self.icons = icons
        self.compact = compact
        v = QVBoxLayout(self)
        v.setContentsMargins(0, 0, 0, 0)
        v.setSpacing(3)
        self.summary = rich_label()
        self.final_title = rich_label()
        self.final_strip = UnitStrip(icons)
        self.unlocks = rich_label()
        self.smeech = rich_label()
        # 主 C 出装（MetaTFT 推荐的几套，阵容榜里就有）
        self.builds_title = rich_label()
        self.builds_title.setToolTip(render.BUILDS_TIP)
        self.builds_box = QWidget()
        self.builds_layout = QVBoxLayout(self.builds_box)
        self.builds_layout.setContentsMargins(0, 2, 0, 0)
        self.builds_layout.setSpacing(4)
        self.build_rows: list[BuildRow] = []
        # 装备优先级（阵容榜里有前几件；详情下载后更全，并且有“谁带”）
        self.priority_title = rich_label(render.section("装备优先级", render.PRIORITY_HINT))
        self.priority_title.setToolTip(render.PRIORITY_TIP)
        self.priority = ItemStrip(spacing=4)
        self.detail_status = rich_label()
        # 优先给谁带装备（要详情）
        self.carriers_title = rich_label(render.section("优先给谁带装备", render.CARRIERS_HINT))
        self.carriers_title.setToolTip(render.CARRIERS_TIP)
        self.carriers_box = QWidget()
        self.carriers_layout = QVBoxLayout(self.carriers_box)
        self.carriers_layout.setContentsMargins(0, 0, 0, 0)
        self.carriers_layout.setSpacing(4)
        self.carrier_blocks: list[CarrierBlock] = []
        # 主 C 和谁合得来（ui/reference.py 取的）
        self.partners_title = rich_label()
        self.partners_title.setToolTip(render.PARTNERS_TIP)
        self.partners_strip = UnitStrip(icons)
        self.partners_traits = rich_label()
        self.levels_title = rich_label(render.section("每个等级的阵容和站位", render.LEVELS_HINT))
        self.level_boards = LevelBoards(icons)
        self.extra = rich_label()
        for widget in (self.summary, self.final_title, self.final_strip, self.unlocks, self.smeech, self.builds_title, self.builds_box,
                       self.priority_title, self.priority, self.detail_status, self.carriers_title, self.carriers_box,
                       self.partners_title, self.partners_strip, self.partners_traits, self.levels_title, self.level_boards, self.extra):
            v.addWidget(widget)

    def show_comp(self, snap: Snapshot, comp: Comp, detail: CompDetail | None, error: str = "", *,
                  stat: StatComp | None = None, notes: Notes | None = None) -> None:
        """stat：tactics.tools 的同一个阵容；notes：主 C 的搭配、史密奇怎么解锁（没有就不显示）。"""
        self.set_stat(snap, comp, stat)
        self.set_notes(snap, comp, notes)
        self.final_title.setText(render.section("要凑的英雄" if self.compact else "最终阵容", render.FINAL_HINT))
        self.final_strip.set_units(snap, comp.units, stars=comp.three_stars, carries=comp.carries)
        unlocks = render.unlock_html(snap, comp.units)
        self.unlocks.setText(unlocks)
        self.unlocks.setVisible(bool(unlocks))
        self.builds_title.setText(render.section("装备怎么合" if self.compact else "主 C 出装", render.BUILDS_HINT))
        drop_widgets(self.builds_layout, self.build_rows)  # type: ignore[arg-type]
        for build in comp.builds:
            row = BuildRow(self.icons, snap, build, text=render.recommended_build_html(build),
                           star=build.unit in comp.three_stars, recipe=True, size=26)
            self.builds_layout.addWidget(row)
            self.build_rows.append(row)
        self.builds_title.setVisible(bool(comp.builds))
        self.builds_box.setVisible(bool(comp.builds))
        self.set_detail(snap, comp, detail, error)

    def set_stat(self, snap: Snapshot, comp: Comp, stat: StatComp | None) -> None:
        self.summary.setText(render.comp_summary_html(snap, comp, stats=not self.compact, stat=stat))

    def set_notes(self, snap: Snapshot, comp: Comp, notes: Notes | None) -> None:
        smeech = render.smeech_html(snap, comp, notes.swaps) if notes else ""
        self.smeech.setText(smeech)
        self.smeech.setVisible(bool(smeech))
        found = notes.partners if notes and not self.compact else None
        good = [(u, x) for u, x in found.mates if x.beyond <= render.FITS][: self.PARTNERS_TOP] if found else []
        traits = render.partner_traits_html(snap, found) if found else ""
        if found:
            self.partners_title.setText(render.section(f"和 {snap.name(found.unit)} 合得来", render.PARTNERS_HINT))
        self.partners_strip.set_units(snap, [u for u, _ in good], notes={u: (f"{x.beyond:+.2f}", render.link_text(x)) for u, x in good})
        self.partners_traits.setText(traits)
        self.partners_title.setVisible(bool(good or traits))
        self.partners_strip.setVisible(bool(good))
        self.partners_traits.setVisible(bool(traits))

    def set_detail(self, snap: Snapshot, comp: Comp, detail: CompDetail | None, error: str = "") -> None:
        ok = detail is not None and not error
        # 装备优先级：详情到了就用详情里的（更全，带“谁带”），没到时先用阵容榜里的
        priority = advisor.item_priority(snap, comp, detail if ok else None, top=self.PRIORITY_TOP)
        self.priority.set_tiles([
            ItemTile(self.icons, snap, i.item, size=28, recipe=True, caption=render.rate_text(i.rate),
                     holder=i.holders[0].unit if i.holders else "", tooltip_lines=render.priority_tooltip(snap, i), min_width=40)
            for i in priority
        ])
        self.priority_title.setVisible(bool(priority))
        self.priority.setVisible(bool(priority))
        if error:
            self.detail_status.setText(p(span("没下载到这个阵容的详情：" + error, WARN)))
        elif detail is None:
            self.detail_status.setText(p(dim("正在从 MetaTFT 下载这个阵容的详情（优先给谁带装备、每个等级的阵容和站位）…")))
        self.detail_status.setVisible(not ok)
        drop_widgets(self.carriers_layout, self.carrier_blocks)  # type: ignore[arg-type]
        if ok:
            for carrier in advisor.item_carriers(detail):
                block = CarrierBlock(self.icons, snap, comp, detail, carrier, builds=2 if self.compact else 3)
                self.carriers_layout.addWidget(block)
                self.carrier_blocks.append(block)
        self.carriers_title.setVisible(bool(self.carrier_blocks))
        self.carriers_box.setVisible(bool(self.carrier_blocks))
        self.levels_title.setVisible(ok)
        self.level_boards.setVisible(ok)
        if ok:
            self.level_boards.set_data(snap, comp, detail)
        extra = ("" if self.compact else render.traits_html(snap, comp))
        extra += render.augments_html(snap, comp, "海克斯优先" if self.compact else "推荐海克斯")
        if detail is not None and not self.compact:
            extra += render.stars_html(snap, detail)
        self.extra.setText(extra)
        self.extra.setVisible(bool(extra))
