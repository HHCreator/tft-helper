"""一个阵容的完整内容：最终阵容头像、要解锁的英雄、出装、每个等级的阵容和站位。阵容页的详情和目标页共用。"""

from __future__ import annotations

from PySide6.QtCore import Qt, Signal
from PySide6.QtGui import QMouseEvent
from PySide6.QtWidgets import QButtonGroup, QFrame, QHBoxLayout, QLabel, QPushButton, QVBoxLayout, QWidget

from tft_helper import advisor
from tft_helper.data.models import Board, Comp, CompDetail
from tft_helper.data.snapshot import Snapshot
from tft_helper.ui import render
from tft_helper.ui.icons import IconCache
from tft_helper.ui.theme import DIM, WARN, dim, p, span
from tft_helper.ui.widgets import CopyCodeButton, HexBoard, UnitStrip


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
    """compact=True（目标页）：不列平均名次等统计和羁绊，标题换成“要凑的英雄”“装备怎么合”。"""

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
        self.builds = rich_label()
        self.levels_title = rich_label(render.section("每个等级的阵容和站位", render.LEVELS_HINT))
        self.detail_status = rich_label()
        self.level_boards = LevelBoards(icons)
        self.extra = rich_label()
        for widget in (self.summary, self.final_title, self.final_strip, self.unlocks, self.builds,
                       self.levels_title, self.detail_status, self.level_boards, self.extra):
            v.addWidget(widget)

    def show_comp(self, snap: Snapshot, comp: Comp, detail: CompDetail | None, error: str = "") -> None:
        self.summary.setText(render.comp_summary_html(snap, comp, stats=not self.compact))
        self.final_title.setText(render.section("要凑的英雄" if self.compact else "最终阵容", render.FINAL_HINT))
        self.final_strip.set_units(snap, comp.units, stars=comp.three_stars, carries=comp.carries)
        unlocks = render.unlock_html(snap, comp.units)
        self.unlocks.setText(unlocks)
        self.unlocks.setVisible(bool(unlocks))
        builds = render.builds_html(snap, comp, "装备怎么合" if self.compact else "主 C 出装")
        self.builds.setText(builds)
        self.builds.setVisible(bool(builds))
        self.set_detail(snap, comp, detail, error)

    def set_detail(self, snap: Snapshot, comp: Comp, detail: CompDetail | None, error: str = "") -> None:
        if error:
            self.detail_status.setText(p(span("没下载到这个阵容的详情：" + error, WARN)))
        elif detail is None:
            self.detail_status.setText(p(dim("正在从 MetaTFT 下载这个阵容的详情…")))
        self.detail_status.setVisible(bool(error) or detail is None)
        self.level_boards.setVisible(detail is not None and not error)
        if detail is not None and not error:
            self.level_boards.set_data(snap, comp, detail)
        extra = ("" if self.compact else render.traits_html(snap, comp))
        extra += render.augments_html(snap, comp, "海克斯优先" if self.compact else "推荐海克斯")
        if detail is not None and not self.compact:
            extra += render.stars_html(snap, detail)
        self.extra.setText(extra)
        self.extra.setVisible(bool(extra))
