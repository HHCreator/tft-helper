"""置顶小窗：阵容 / 装备 / 海克斯 / 目标 四页。

- 独立的无边框窗口，总在最前；不嵌入、不改动游戏。游戏要设成“窗口化”才能盖在上面（全屏时可能盖不到）。
- 弹出来时不抢焦点；只有点搜索框打字时才会拿走键盘焦点（打完点回游戏即可）。
- 拖空白处移动；右下角拖动改大小；– 缩成一个小按钮，× 退出；⋯ 是菜单（局内评级开关、保存识别截图、
  检查更新、卸载），菜单里的事由 app.py 接着做，这里只发信号。
- 不弹右键菜单（游戏里右键是走路，误点到小窗上不能弹出东西）。
"""

from __future__ import annotations

import time
from typing import Callable, Sequence

from PySide6.QtCore import QPoint, QRect, QSize, Qt, QTimer, Signal
from PySide6.QtGui import QGuiApplication, QIcon, QMouseEvent
from PySide6.QtWidgets import (
    QApplication,
    QButtonGroup,
    QCheckBox,
    QFrame,
    QGridLayout,
    QHBoxLayout,
    QLabel,
    QLineEdit,
    QMenu,
    QPushButton,
    QScrollArea,
    QSizeGrip,
    QSizePolicy,
    QStackedWidget,
    QToolButton,
    QVBoxLayout,
    QWidget,
)

from tft_helper import __version__, advisor, itemplan
from tft_helper.data import augtags
from tft_helper.data import ranks as rank_filter
from tft_helper.data.models import Comp, CompDetail
from tft_helper.data.snapshot import Snapshot
from tft_helper.data.tactics import SITE, StatComp, TacticsClient
from tft_helper.settings import Settings
from tft_helper.ui import render
from tft_helper.ui.compview import CompView
from tft_helper.ui.icons import IconCache
from tft_helper.ui.itemtiers import ItemsTab, ItemTiersPage
from tft_helper.ui.reference import Reference
from tft_helper.ui.store import DataStore
from tft_helper.ui.theme import DIM, STAR, STYLE, WARN, dim, span
from tft_helper.ui.widgets import CopyCodeButton, ItemStrip, ItemTile, RankButton, UnitStrip, item_tooltip
from tft_helper.vision.watcher import AugmentView

WIDTH = 420
HEIGHT = 680
MIN_WIDTH = 320
# 缩小后的小按钮上写什么：平时、海克斯三选一时自己让开的
CHIP, CHIP_ASIDE = "云顶助手 ▸", "选完海克斯自动展开 ▸"
CHIP_BELOW = 12            # 小按钮正好盖着海克斯的名字时，往下挪到名字下面多远
MIN_HEIGHT = 360


def rich_label(text: str = "", *, links: bool = False) -> QLabel:
    label = QLabel(text)
    label.setTextFormat(Qt.TextFormat.RichText)
    label.setWordWrap(True)
    label.setAlignment(Qt.AlignmentFlag.AlignTop | Qt.AlignmentFlag.AlignLeft)
    if links:
        label.setTextInteractionFlags(Qt.TextInteractionFlag.LinksAccessibleByMouse)
    return label


def clear_rows(layout: QVBoxLayout) -> None:
    """删掉列表里的行，只留最后的弹簧。先藏起来再删：deleteLater 要等回到事件循环才真删，不藏会和新行叠在一起。"""
    while layout.count() > 1:
        item = layout.takeAt(0)
        widget = item.widget()
        if widget is not None:
            widget.hide()
            widget.setParent(None)
            widget.deleteLater()


def scroll(widget: QWidget) -> QScrollArea:
    area = QScrollArea()
    area.setWidgetResizable(True)
    area.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
    area.setWidget(widget)
    return area


class ClickableRow(QFrame):
    clicked = Signal(str)

    def __init__(self, key: str, html: str) -> None:
        super().__init__()
        self.key = key
        self.setObjectName("row")
        self.setCursor(Qt.CursorShape.PointingHandCursor)
        self.box = QVBoxLayout(self)
        self.box.setContentsMargins(8, 6, 8, 6)
        self.box.setSpacing(3)
        self.label = rich_label(html)
        self.label.setAttribute(Qt.WidgetAttribute.WA_TransparentForMouseEvents)
        self.box.addWidget(self.label)

    def mousePressEvent(self, event: QMouseEvent) -> None:
        # 接住左键按下，松开时才收得到；右键不管（游戏里右键是走路）
        if event.button() == Qt.MouseButton.LeftButton:
            event.accept()
            return
        super().mousePressEvent(event)

    def mouseReleaseEvent(self, event: QMouseEvent) -> None:
        if event.button() == Qt.MouseButton.LeftButton and self.rect().contains(event.position().toPoint()):
            self.clicked.emit(self.key)
        super().mouseReleaseEvent(event)


class CompRow(ClickableRow):
    """阵容榜的一行：档位、名字、节奏、名次，下面一排英雄头像。点头像也是打开阵容（头像只显示悬停说明）。"""

    def __init__(self, snap: Snapshot, comp: Comp, icons: IconCache) -> None:
        super().__init__(comp.id, render.comp_row_html(snap, comp))
        self.snap = snap
        self.comp = comp
        self.strip = UnitStrip(icons)
        self.strip.set_units(snap, comp.units, stars=comp.three_stars, carries=comp.carries)
        self.box.addWidget(self.strip)
        self.hits: list[str] = []
        self.stat: StatComp | None = None      # tactics.tools 的同一个阵容

    def set_hits(self, hits: list[str], stat: StatComp | None = None) -> None:
        self.hits, self.stat = hits, stat
        self.label.setText(render.comp_row_html(self.snap, self.comp, hits, stat))

    def set_target(self, is_target: bool) -> None:
        self.setProperty("target", "true" if is_target else "false")
        self.style().unpolish(self)
        self.style().polish(self)


class ComponentButton(QToolButton):
    """散件（或已经合好的装备）按钮：图标 + 名字，左键 +1，右键 −1。compact=True 时只有图标，下面写个数。"""

    changed = Signal(str, int)
    ICON = 28
    COMPACT_ICON = 22

    def __init__(self, icons: IconCache, snap: Snapshot, item_id: str, *, compact: bool = False) -> None:
        super().__init__()
        self.icons = icons
        self.item_id = item_id
        self.name = snap.name(item_id)
        self.compact = compact
        self.count = 0
        self.setObjectName("built" if compact else "component")
        self.setToolButtonStyle(Qt.ToolButtonStyle.ToolButtonTextUnderIcon)
        size = self.COMPACT_ICON if compact else self.ICON
        self.setIconSize(QSize(size, size))
        self.setSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Fixed)
        self.setToolTip(item_tooltip(snap, item_id, ["左键 +1，右键 −1"]))
        icons.changed.connect(self._refresh_icon)
        self._refresh_icon()
        self._refresh()

    def _refresh_icon(self) -> None:
        pm = self.icons.item_pixmap(self.item_id)
        if pm is not None and not pm.isNull() and self.icon().isNull():
            self.setIcon(QIcon(pm))
            if self.compact:
                self._refresh()

    def set_count(self, count: int) -> None:
        self.count = max(0, min(count, 9))
        self._refresh()
        self.changed.emit(self.item_id, self.count)

    def _refresh(self) -> None:
        if self.compact:
            # 没有图标时（还没下载到）写名字的头两个字，不然认不出是什么
            label = f"×{self.count}" if self.count else (" " if not self.icon().isNull() else self.name[:2])
            self.setText(label)
        else:
            self.setText(f"{self.name} ×{self.count}" if self.count else self.name)
        self.setProperty("have", "true" if self.count else "false")
        self.style().unpolish(self)
        self.style().polish(self)

    def mousePressEvent(self, event: QMouseEvent) -> None:
        if event.button() == Qt.MouseButton.RightButton:
            self.set_count(self.count - 1)
            event.accept()
            return
        super().mousePressEvent(event)

    def mouseReleaseEvent(self, event: QMouseEvent) -> None:
        if event.button() == Qt.MouseButton.LeftButton and self.rect().contains(event.position().toPoint()):
            self.set_count(self.count + 1)
        super().mouseReleaseEvent(event)


# ---------------------------------------------------------------------------
# 阵容页（列表 + 详情）
# ---------------------------------------------------------------------------

class CompsPage(QWidget):
    target_changed = Signal(object)   # 阵容 id 或 None
    ranks_changed = Signal(str)

    def __init__(self, store: DataStore, icons: IconCache, reference: Reference) -> None:
        super().__init__()
        self.store = store
        self.icons = icons
        self.reference = reference
        self.snap: Snapshot | None = None
        self.target_id: str | None = None
        self.current_id: str | None = None
        self._errors: dict[str, str] = {}
        self._rows: dict[str, CompRow] = {}

        self.stack = QStackedWidget()
        layout = QVBoxLayout(self)
        layout.setContentsMargins(0, 0, 0, 0)
        layout.addWidget(self.stack)

        # 列表
        listing = QWidget()
        lv = QVBoxLayout(listing)
        lv.setContentsMargins(0, 0, 0, 0)
        lv.setSpacing(6)
        self.search = QLineEdit()
        self.search.setPlaceholderText("输入英雄或羁绊筛选，空格分开，如：锤石 烬")
        self.search.setClearButtonEnabled(True)
        lv.addWidget(self.search)
        bar = QHBoxLayout()
        self.rank_button = RankButton(store.ranks)
        self.rank_button.setObjectName("rank")
        self.count_label = QLabel()
        self.count_label.setStyleSheet(f"color:{DIM}; font-size:11px")
        self.show_all = QCheckBox("显示冷门")
        self.show_all.setToolTip("也列出选取率低于 0.2% 的阵容")
        bar.addWidget(self.rank_button)
        bar.addWidget(self.count_label, 1)
        bar.addWidget(self.show_all)
        lv.addLayout(bar)
        self.rows_box = QWidget()
        self.rows_layout = QVBoxLayout(self.rows_box)
        self.rows_layout.setContentsMargins(0, 0, 4, 0)
        self.rows_layout.setSpacing(5)
        self.rows_layout.addStretch(1)
        self.list_scroll = scroll(self.rows_box)
        lv.addWidget(self.list_scroll, 1)
        self.stack.addWidget(listing)

        # 详情
        detail = QWidget()
        dv = QVBoxLayout(detail)
        dv.setContentsMargins(0, 0, 0, 0)
        top = QHBoxLayout()
        self.back = QPushButton("← 返回")
        self.copy_code = CopyCodeButton()
        self.pin = QPushButton("☆ 设为目标")
        self.pin.setCheckable(True)
        self.pin.setToolTip("设为目标后，“目标”页会一直显示它的要点：要凑的英雄、装备怎么合、每个等级的阵容和站位")
        top.addWidget(self.back)
        top.addStretch(1)
        top.addWidget(self.copy_code)
        top.addWidget(self.pin)
        dv.addLayout(top)
        body = QWidget()
        bv = QVBoxLayout(body)
        bv.setContentsMargins(0, 0, 6, 0)
        self.view = CompView(icons)
        bv.addWidget(self.view)
        bv.addStretch(1)
        self.detail_scroll = scroll(body)
        dv.addWidget(self.detail_scroll, 1)
        self.stack.addWidget(detail)

        self._debounce = QTimer(self)
        self._debounce.setSingleShot(True)
        self._debounce.setInterval(150)
        self._debounce.timeout.connect(self.rebuild)
        self.search.textChanged.connect(lambda _t: self._debounce.start())
        self.show_all.toggled.connect(lambda _c: self.rebuild())
        self.back.clicked.connect(lambda: self.stack.setCurrentIndex(0))
        self.pin.toggled.connect(self._toggle_pin)
        self.rank_button.ranks_changed.connect(self.ranks_changed.emit)
        store.detail_loaded.connect(self._on_detail)
        store.detail_failed.connect(self._on_detail_failed)
        reference.site_loaded.connect(self._on_site)
        reference.notes_loaded.connect(self._on_notes)

    @property
    def summary(self) -> QLabel:
        return self.view.summary

    def set_snapshot(self, snap: Snapshot) -> None:
        self.snap = snap
        for row in self._rows.values():   # 名次、档位可能都变了，行重新建
            row.hide()
            row.setParent(None)
            row.deleteLater()
        self._rows = {}
        self.rank_button.set_ranks(snap.ranks)
        self.rebuild()
        if self.current_id and snap.comp(self.current_id) and self.stack.currentIndex() == 1:
            self.open_comp(self.current_id, keep_scroll=True)

    def rebuild(self) -> None:
        snap = self.snap
        while self.rows_layout.count() > 1:   # 只拿出来，不删：搜索时重复用
            self.rows_layout.takeAt(0)
        for row in self._rows.values():
            row.hide()
        if snap is None:
            return
        pool = snap.comps if self.show_all.isChecked() else snap.visible_comps()
        matches = advisor.search_comps(snap, self.search.text(), pool)
        for m in matches:
            row = self._rows.get(m.comp.id)
            if row is None:
                row = CompRow(snap, m.comp, self.icons)
                row.clicked.connect(self.open_comp)
                self._rows[m.comp.id] = row
            row.set_hits(m.hits, self.reference.stat(m.comp.id))
            row.set_target(m.comp.id == self.target_id)
            self.rows_layout.insertWidget(self.rows_layout.count() - 1, row)
            row.show()
        hidden = len(snap.comps) - len(snap.visible_comps())
        text = f"{len(matches)} 个阵容"
        if not self.show_all.isChecked() and hidden:
            text += f"（藏起 {hidden} 个冷门）"
        self.count_label.setText(text)
        self.count_label.setToolTip(render.SECOND_TIP if self.reference.site else "")

    def shown_rows(self) -> list[CompRow]:
        """列表里现在显示的行，按显示顺序。"""
        out = []
        for i in range(self.rows_layout.count()):
            widget = self.rows_layout.itemAt(i).widget()
            if isinstance(widget, CompRow) and not widget.isHidden():
                out.append(widget)
        return out

    def open_comp(self, comp_id: str, *, keep_scroll: bool = False) -> None:
        snap = self.snap
        comp = snap.comp(comp_id) if snap else None
        if comp is None or snap is None:
            return
        self.current_id = comp_id
        self.view.show_comp(snap, comp, self.store.detail(comp_id), self._errors.get(comp_id, ""),
                            stat=self.reference.stat(comp_id), notes=self.reference.notes(comp_id))
        self.reference.request(comp)
        self.copy_code.set_code(advisor.team_code(snap, comp.units))
        self.pin.blockSignals(True)
        self.pin.setChecked(comp_id == self.target_id)
        self.pin.setText("★ 目标阵容" if comp_id == self.target_id else "☆ 设为目标")
        self.pin.blockSignals(False)
        self.stack.setCurrentIndex(1)
        if not keep_scroll:
            self.detail_scroll.verticalScrollBar().setValue(0)
        if self.store.detail(comp_id) is None:
            self._errors.pop(comp_id, None)
            self.store.request_detail(comp_id)

    def _refresh_detail(self) -> None:
        if not self.snap or not self.current_id:
            return
        comp = self.snap.comp(self.current_id)
        if comp:
            self.view.set_detail(self.snap, comp, self.store.detail(comp.id), self._errors.get(comp.id, ""))

    def _on_detail(self, comp_id: str, _detail: CompDetail) -> None:
        if comp_id == self.current_id:
            self._refresh_detail()

    def _on_detail_failed(self, comp_id: str, error: str) -> None:
        self._errors[comp_id] = error
        if comp_id == self.current_id:
            self._refresh_detail()

    def _on_site(self) -> None:
        self.rebuild()
        comp = self.snap.comp(self.current_id) if self.snap and self.current_id else None
        if comp is not None:
            self.view.set_stat(self.snap, comp, self.reference.stat(comp.id))
            self.reference.request(comp)

    def _on_notes(self, comp_id: str) -> None:
        comp = self.snap.comp(comp_id) if self.snap and comp_id == self.current_id else None
        if comp is not None:
            self.view.set_notes(self.snap, comp, self.reference.notes(comp_id))

    def clear_target(self) -> None:
        self.target_id = None
        self.pin.blockSignals(True)
        self.pin.setChecked(False)
        self.pin.setText("☆ 设为目标")
        self.pin.blockSignals(False)
        self.target_changed.emit(None)
        self.rebuild()

    def _toggle_pin(self, checked: bool) -> None:
        self.target_id = self.current_id if checked else None
        self.pin.setText("★ 目标阵容" if checked else "☆ 设为目标")
        self.target_changed.emit(self.target_id)
        self.rebuild()


# ---------------------------------------------------------------------------
# 装备页
# ---------------------------------------------------------------------------

class CraftRow(QWidget):
    """能合成的一件装备：图标（下面是合成用的散件）+ 名字、✓、谁用得好。"""

    def __init__(self, icons: IconCache, snap: Snapshot, craft: advisor.Craft, wanted: set[str]) -> None:
        super().__init__()
        self.item_id = craft.item.id
        h = QHBoxLayout(self)
        h.setContentsMargins(0, 2, 0, 2)
        h.setSpacing(8)
        self.tile = ItemTile(icons, snap, craft.item.id, size=30, recipe=True)
        h.addWidget(self.tile, 0, Qt.AlignmentFlag.AlignTop)
        self.text = rich_label(render.craft_row_html(snap, craft, wanted))
        h.addWidget(self.text, 1)


class MatchRow(QWidget):
    """推荐的阵容：档位 + 名字（点了打开详情）+ “怎么合”，下面一行小字；右边是合得出、已经有的装备图标。"""

    def __init__(
        self, icons: IconCache, snap: Snapshot, plan: itemplan.CompPlan, on_link: Callable[[str], None],
        *, target: bool = False, shown: bool = False,
    ) -> None:
        super().__init__()
        self.comp_id = plan.comp.id
        h = QHBoxLayout(self)
        h.setContentsMargins(0, 1, 0, 1)
        h.setSpacing(6)
        self.text = rich_label(render.match_html(plan, target=target, shown=shown) + render.match_note_html(snap, plan), links=True)
        self.text.setWordWrap(False)
        self.text.linkActivated.connect(on_link)
        h.addWidget(self.text, 0, Qt.AlignmentFlag.AlignVCenter)
        self.items = ItemStrip(spacing=2)
        self.items.set_tiles([ItemTile(icons, snap, n.item, size=20) for n in plan.got])
        h.addWidget(self.items, 1, Qt.AlignmentFlag.AlignVCenter)


class PlanRow(QWidget):
    """“怎么合”的一行：装备 / 散件图标 + 说明。"""

    def __init__(self, tiles: list[ItemTile], html: str) -> None:
        super().__init__()
        h = QHBoxLayout(self)
        h.setContentsMargins(0, 1, 0, 1)
        h.setSpacing(6)
        self.tiles = tiles
        for tile in tiles:
            h.addWidget(tile, 0, Qt.AlignmentFlag.AlignTop)
        self.text = rich_label(html)
        h.addWidget(self.text, 1, Qt.AlignmentFlag.AlignVCenter)


def built_item_ids(snap: Snapshot) -> list[str]:
    """“已经合成的装备”里列哪些：散件合的成装（按合成表的顺序），然后是纹章。"""
    order = {c.id: i for i, c in enumerate(snap.components())}

    def key(item_id: str) -> tuple[int, int, int, str]:
        item = snap.items[item_id]
        a, b = sorted(order.get(c, 99) for c in item.composition)
        return (item.kind == "emblem", a, b, item_id)

    ids = [i.id for i in snap.items.values()
           if i.kind in ("craftable", "emblem") and len(i.composition) == 2 and all(c in order for c in i.composition)]
    return sorted(ids, key=key)


class ItemsPage(QWidget):
    open_comp = Signal(str)
    changed = Signal()          # 手里的装备可能变了（开发者功能“选路”跟着重算）
    BUILT_COLUMNS = 11

    def __init__(self, icons: IconCache) -> None:
        super().__init__()
        self.icons = icons
        self.snap: Snapshot | None = None
        self.target: Comp | None = None
        self.buttons: dict[str, ComponentButton] = {}
        self.built_buttons: dict[str, ComponentButton] = {}
        self.plan_id: str | None = None       # “怎么合”显示哪个阵容（点了“怎么合”的）；没点过时显示目标阵容或推荐第一
        self.advice: itemplan.Advice | None = None
        self.plan: itemplan.CompPlan | None = None
        self.rows: list[QWidget] = []
        layout = QVBoxLayout(self)
        layout.setContentsMargins(0, 0, 0, 0)
        layout.setSpacing(6)
        head = QHBoxLayout()
        hint = QLabel("你手里的散件")
        hint.setStyleSheet("font-weight:bold")
        self.clear = QPushButton("清空")
        self.clear.setObjectName("small")
        head.addWidget(hint)
        head.addStretch(1)
        head.addWidget(self.clear)
        layout.addLayout(head)
        self.grid = QGridLayout()
        self.grid.setSpacing(4)
        layout.addLayout(self.grid)
        built_head = QHBoxLayout()
        built_head.setSpacing(6)
        self.built_toggle = QPushButton("已经合成的装备 ▸")
        self.built_toggle.setObjectName("small")
        self.built_toggle.setCheckable(True)
        self.built_toggle.setToolTip("已经合好的装备也点进来（左键 +1，右键 −1）：推荐阵容会把它们算上，过渡装会提示先给前排带着")
        self.built_strip = ItemStrip(spacing=2)
        built_head.addWidget(self.built_toggle, 0, Qt.AlignmentFlag.AlignVCenter)
        built_head.addWidget(self.built_strip, 1, Qt.AlignmentFlag.AlignVCenter)
        layout.addLayout(built_head)
        self.built_panel = QWidget()
        self.built_grid = QGridLayout(self.built_panel)
        self.built_grid.setContentsMargins(0, 0, 0, 0)
        self.built_grid.setSpacing(2)
        self.built_panel.setVisible(False)
        layout.addWidget(self.built_panel)
        # 开发者功能（认装备）的状态，平时不显示
        self.dev_status = rich_label()
        self.dev_status.hide()
        layout.addWidget(self.dev_status)
        body = QWidget()
        self.body = QVBoxLayout(body)
        self.body.setContentsMargins(0, 0, 6, 0)
        self.body.setSpacing(2)
        self.hint = rich_label()
        self.body.addWidget(self.hint)
        self.body.addStretch(1)
        layout.addWidget(scroll(body), 1)
        self.clear.clicked.connect(self._clear)
        self.built_toggle.toggled.connect(self._toggle_built)

    def set_snapshot(self, snap: Snapshot) -> None:
        self.snap = snap
        if not self.buttons:
            for i, item in enumerate(snap.components()):
                button = ComponentButton(self.icons, snap, item.id)
                button.changed.connect(lambda _id, _n: self.refresh())
                self.buttons[item.id] = button
                self.grid.addWidget(button, i // 5, i % 5)
        if not self.built_buttons:
            for i, item_id in enumerate(built_item_ids(snap)):
                button = ComponentButton(self.icons, snap, item_id, compact=True)
                button.changed.connect(lambda _id, _n: self.refresh())
                self.built_buttons[item_id] = button
                self.built_grid.addWidget(button, i // self.BUILT_COLUMNS, i % self.BUILT_COLUMNS)
        self.refresh()

    def set_target(self, comp: Comp | None) -> None:
        self.target = comp
        self.refresh()

    def have(self) -> dict[str, int]:
        return {k: b.count for k, b in self.buttons.items() if b.count}

    def set_counts(self, have: dict[str, int], built: dict[str, int]) -> None:
        """一次换掉手里的散件和已经合成的装备（开发者功能认出装备时用），最后只重算一次。"""
        for table, counts in ((self.buttons, have), (self.built_buttons, built)):
            for item_id, button in table.items():
                count = counts.get(item_id, 0)
                if count != button.count:
                    button.blockSignals(True)
                    button.set_count(count)
                    button.blockSignals(False)
        self.refresh()

    def set_dev_status(self, html: str | None) -> None:
        self.dev_status.setVisible(bool(html))
        self.dev_status.setText(html or "")

    def built(self) -> dict[str, int]:
        return {k: b.count for k, b in self.built_buttons.items() if b.count}

    def _toggle_built(self, shown: bool) -> None:
        self.built_panel.setVisible(shown)
        self.built_toggle.setText("已经合成的装备 ▾" if shown else "已经合成的装备 ▸")

    def refresh(self) -> None:
        for row in self.rows:
            self.body.removeWidget(row)
            row.hide()
            row.setParent(None)
            row.deleteLater()
        self.rows = []
        self.advice = self.plan = None
        snap = self.snap
        if snap is None:
            return
        have = self.have()
        built = self.built()
        self.changed.emit()
        self.built_strip.set_tiles([
            ItemTile(self.icons, snap, item_id, size=18, caption=f"×{n}" if n > 1 else "")
            for item_id, n in built.items()
        ])
        self.hint.setText(render.p(render.dim(render.CRAFT_EMPTY)))
        self.hint.setVisible(not have and not built)
        if not have and not built:
            return
        advice = self.advice = itemplan.recommend(snap, have, built)
        target_plan = itemplan.plan_comp(snap, self.target, have, built, advice.generic) if self.target else None
        plans = list(advice.good) + list(advice.close)
        if self.plan_id and not any(p.comp.id == self.plan_id for p in plans) and not (target_plan and target_plan.comp.id == self.plan_id):
            self.plan_id = None
        plan = next((p for p in plans if p.comp.id == self.plan_id), None)
        reason = "你点的阵容"
        if plan is None and target_plan is not None:
            plan, reason = target_plan, "目标阵容"
        if plan is None and plans:
            plan, reason = plans[0], "推荐第 1" if advice.good else "差一个散件里的第 1"
        self.plan = plan
        target_id = self.target.id if self.target else None

        if advice.good:
            self._add(rich_label(render.section(*render.MATCHES_TITLE)))
        else:
            self._add(rich_label(render.no_direction_html(snap, advice.slams)))
        for group, title in ((advice.good, None), (advice.close, render.CLOSE_TITLE)):
            if group and title:
                self._add(rich_label(render.section(*title)))
            for item in group:
                self._add(MatchRow(self.icons, snap, item, self._link,
                                   target=item.comp.id == target_id, shown=plan is not None and item.comp.id == plan.comp.id))
        if plan is not None:
            self._add_plan(snap, plan, reason)
        crafts = advisor.craftable(snap, have) if have else []
        if crafts:
            wanted = set(self.target.wanted_items()) if self.target else set()
            self._add(rich_label(render.craft_title_html(self.target)))
            for craft in crafts:
                self._add(CraftRow(self.icons, snap, craft, wanted))
        elif have and not advice.good:
            self._add(rich_label(render.p(render.dim(render.CRAFT_NONE))))

    def _add_plan(self, snap: Snapshot, plan: itemplan.CompPlan, reason: str) -> None:
        self._add(rich_label(render.plan_title_html(plan, reason)))
        tile = lambda item, **kw: ItemTile(self.icons, snap, item, size=24, **kw)  # noqa: E731
        lines = 0
        for need in plan.done:
            self._add(PlanRow([tile(need.item)], render.plan_done_html(snap, plan, need)))
            lines += 1
        for need in plan.craft:
            self._add(PlanRow([tile(need.item, recipe=True)], render.plan_craft_html(snap, plan, need)))
            lines += 1
        for reserve in plan.keep:
            self._add(PlanRow([ItemTile(self.icons, snap, reserve.have, size=20)], render.plan_keep_html(snap, plan, reserve)))
            lines += 1
        for slam in plan.slam:
            self._add(PlanRow([tile(slam.item, recipe=True)], render.plan_slam_html(snap, slam)))
            lines += 1
        if plan.spare:
            self._add(PlanRow([ItemTile(self.icons, snap, c, size=20) for c in plan.spare], render.plan_spare_html(snap, plan.spare)))
            lines += 1
        generic = self.advice.generic if self.advice else {}
        for item in plan.unused:
            self._add(PlanRow([tile(item)], render.plan_unused_html(snap, item, generic.get(item, ""))))
            lines += 1
        if not lines:
            self._add(rich_label(render.plan_empty_html()))

    def _add(self, widget: QWidget) -> None:
        self.body.insertWidget(self.body.count() - 1, widget)
        self.rows.append(widget)

    def text(self) -> str:
        """这一页现在显示的文字（测试用）。"""
        labels = [self.hint] if self.hint.isVisibleTo(self) else []
        for row in self.rows:
            labels += [row] if isinstance(row, QLabel) else row.findChildren(QLabel)
        return "\n".join(label.text() for label in labels)

    def _clear(self) -> None:
        for b in list(self.buttons.values()) + list(self.built_buttons.values()):
            b.blockSignals(True)
            b.set_count(0)
            b.blockSignals(False)
        self.plan_id = None
        self.refresh()

    def _link(self, href: str) -> None:
        if href.startswith("comp:"):
            self.open_comp.emit(href[5:])
        elif href.startswith("plan:"):
            self.plan_id = href[5:]
            self.refresh()


# ---------------------------------------------------------------------------
# 海克斯页
# ---------------------------------------------------------------------------

class AugmentsPage(QWidget):
    RARITIES = (("全部", ""), ("银", "Silver"), ("金", "Gold"), ("彩", "Prismatic"))
    KINDS = (("全部", ""), *((kind, kind) for kind in augtags.KINDS))

    def __init__(self) -> None:
        super().__init__()
        self.snap: Snapshot | None = None
        self.target: Comp | None = None
        self.rarity = ""
        self.kind = ""
        layout = QVBoxLayout(self)
        layout.setContentsMargins(0, 0, 0, 0)
        layout.setSpacing(6)
        # 局内自动认出的三张（只有强度档和分类，见 vision/watcher.py）；没开识别时不显示
        self.live_view = AugmentView()
        self.live = rich_label()
        self.live.setObjectName("live")
        self.live.setContentsMargins(6, 4, 6, 4)
        self.live.hide()
        layout.addWidget(self.live)
        self.search = QLineEdit()
        self.search.setPlaceholderText("海克斯名字，或者标注：延迟经济、优质装备、要连败……")
        self.search.setClearButtonEnabled(True)
        layout.addWidget(self.search)
        layout.addLayout(self._choices("分类", self.KINDS, self._set_kind))
        bar = self._choices("品质", self.RARITIES, self._set_rarity)
        self.count_label = QLabel()
        self.count_label.setStyleSheet(f"color:{DIM}; font-size:11px")
        bar.addWidget(self.count_label)
        layout.addLayout(bar)
        self.rows_box = QWidget()
        self.rows_layout = QVBoxLayout(self.rows_box)
        self.rows_layout.setContentsMargins(0, 0, 4, 0)
        self.rows_layout.setSpacing(3)
        self.rows_layout.addStretch(1)
        layout.addWidget(scroll(self.rows_box), 1)
        self._debounce = QTimer(self)
        self._debounce.setSingleShot(True)
        self._debounce.setInterval(150)
        self._debounce.timeout.connect(self.rebuild)
        self.search.textChanged.connect(lambda _t: self._debounce.start())

    def set_snapshot(self, snap: Snapshot) -> None:
        self.snap = snap
        self.rebuild()

    def set_target(self, comp: Comp | None) -> None:
        self.target = comp
        self.rebuild()

    def set_live(self, view: AugmentView | None, *, enabled: bool = True) -> None:
        """局内认出的海克斯。enabled=False（关掉了强度档）时整块藏起来。"""
        self.live_view = view or AugmentView()
        if not enabled:
            self.live.hide()
            return
        self.live.setText(render.live_augments_html(self.live_view))
        self.live.show()

    def _choices(self, title: str, options: Sequence[tuple[str, str]], choose: Callable[[str], None]) -> QHBoxLayout:
        """一排只能选一个的按钮，默认选第一个（全部）。"""
        bar = QHBoxLayout()
        name = QLabel(title)
        name.setStyleSheet(f"color:{DIM}; font-size:11px")
        bar.addWidget(name)
        group = QButtonGroup(self)
        for i, (label, value) in enumerate(options):
            b = QPushButton(label)
            b.setCheckable(True)
            b.setChecked(i == 0)
            b.clicked.connect(lambda _c=False, v=value: choose(v))
            group.addButton(b)
            bar.addWidget(b)
        bar.addStretch(1)
        return bar

    def _set_rarity(self, value: str) -> None:
        self.rarity = value
        self.rebuild()

    def _set_kind(self, value: str) -> None:
        self.kind = value
        self.rebuild()

    def rebuild(self) -> None:
        clear_rows(self.rows_layout)
        snap = self.snap
        if snap is None:
            return
        q = advisor._norm(self.search.text())
        comp_tiers = {a.id: a.tier for a in self.target.augments} if self.target else {}
        order = [a for a in (snap.augments.get(i) for i in comp_tiers) if a]
        for label, ids in snap.augment_tiers.items():
            order += [snap.augments[i] for i in ids if i in snap.augments and i not in comp_tiers]
        if q:   # 搜索时把没上榜的也算上
            listed = {a.id for a in order}
            order += sorted((a for a in snap.augments.values() if a.id not in listed), key=lambda a: a.name)
        shown = 0
        for aug in order:
            if self.rarity and aug.rarity != self.rarity:
                continue
            if self.kind and self.kind not in aug.kinds:
                continue
            if q and not any(q in advisor._norm(text) for text in (aug.name, *aug.kinds, *aug.details)):
                continue
            label = rich_label(render.augment_row_html(aug, comp_tier=comp_tiers.get(aug.id, "")))
            label.setToolTip(render.augment_tooltip(aug))
            label.setContentsMargins(4, 3, 4, 3)
            self.rows_layout.insertWidget(self.rows_layout.count() - 1, label)
            shown += 1
            if shown >= 150 and not q:
                break
        self.count_label.setText(f"{shown} 个" + ("（前 150）" if shown >= 150 and not q else ""))


# ---------------------------------------------------------------------------
# 目标页
# ---------------------------------------------------------------------------

class TargetPage(QWidget):
    clear_target = Signal()
    open_comp = Signal(str)

    EMPTY = (
        "还没有目标阵容。<br><br>在“阵容”页点开一个阵容，按右上角的 <b>☆ 设为目标</b>，"
        "这里会一直显示它的要点：要凑的英雄、主 C 装备怎么合、每个等级的阵容和站位、海克斯拿什么。<br><br>"
        + dim("新手建议：前期先拿强势的散卡过渡，到 3-2 前后看手里的牌和装备，在“阵容”页搜你已有的英雄，挑一个 S/A 档的。")
    )

    def __init__(self, store: DataStore, icons: IconCache, reference: Reference) -> None:
        super().__init__()
        self.store = store
        self.reference = reference
        self.snap: Snapshot | None = None
        self.comp: Comp | None = None
        layout = QVBoxLayout(self)
        layout.setContentsMargins(0, 0, 0, 0)
        top = QHBoxLayout()
        self.more = QPushButton("完整详情")
        self.copy_code = CopyCodeButton()
        self.unpin = QPushButton("取消目标")
        top.addWidget(self.more)
        top.addStretch(1)
        top.addWidget(self.copy_code)
        top.addWidget(self.unpin)
        layout.addLayout(top)
        body = QWidget()
        bv = QVBoxLayout(body)
        bv.setContentsMargins(0, 0, 6, 0)
        self.text = rich_label(self.EMPTY)
        self.view = CompView(icons, compact=True)
        bv.addWidget(self.text)
        bv.addWidget(self.view)
        bv.addStretch(1)
        layout.addWidget(scroll(body), 1)
        self.unpin.clicked.connect(self.clear_target.emit)
        self.more.clicked.connect(lambda: self.comp and self.open_comp.emit(self.comp.id))
        # 后台线程发的信号要连到 QObject 的方法上（排队交给界面线程），不能连 lambda
        store.detail_loaded.connect(self._on_detail)
        store.detail_failed.connect(self._on_detail_failed)
        reference.notes_loaded.connect(self._on_notes)
        self._error = ""
        self.render()

    def _on_detail(self, comp_id: str, _detail: object) -> None:
        if self.comp is not None and comp_id == self.comp.id:
            self._error = ""
            self.render()

    def _on_detail_failed(self, comp_id: str, error: str) -> None:
        if self.comp is not None and comp_id == self.comp.id:
            self._error = error
            self.render()

    def _on_notes(self, comp_id: str) -> None:
        if self.comp is not None and self.snap is not None and comp_id == self.comp.id:
            self.view.set_notes(self.snap, self.comp, self.reference.notes(comp_id))

    def set_snapshot(self, snap: Snapshot) -> None:
        self.snap = snap
        if self.comp:
            self.comp = snap.comp(self.comp.id)
        self.render()

    def set_target(self, comp: Comp | None) -> None:
        self.comp = comp
        self._error = ""
        if comp is not None and self.store.detail(comp.id) is None:
            self.store.request_detail(comp.id)
        self.render()

    def render(self) -> None:
        has = self.comp is not None and self.snap is not None
        for widget in (self.more, self.copy_code, self.unpin, self.view):
            widget.setVisible(has)
        self.text.setVisible(not has)
        if not has:
            return
        self.copy_code.set_code(advisor.team_code(self.snap, self.comp.units))
        self.view.show_comp(self.snap, self.comp, self.store.detail(self.comp.id), self._error, notes=self.reference.notes(self.comp.id))
        self.reference.request(self.comp)


# ---------------------------------------------------------------------------
# 窗口
# ---------------------------------------------------------------------------

class Overlay(QWidget):
    TABS = ("阵容", "装备", "海克斯", "目标")
    # ⋯ 菜单里的几项：app.py 接着做
    badges_toggled = Signal(bool)
    save_capture = Signal()
    check_update = Signal()
    update_now = Signal()             # 新版本提示上的“更新”“改了什么”（ui/updater.py）
    update_notes = Signal()
    open_download = Signal()
    uninstall = Signal()
    dev_items_toggled = Signal(bool)
    live_changed = Signal(object)     # 局内刚认出的东西（AugmentView），开发者功能“选路”拿来列选了哪张海克斯

    def __init__(
        self,
        store: DataStore,
        *,
        on_quit: Callable[[], None] | None = None,
        icons: IconCache | None = None,
        settings: Settings | None = None,
        tactics: Callable[[], TacticsClient] | None = None,
    ) -> None:
        """tactics：怎么连 tactics.tools 取对照和搭配；None（测试）就不取，app.py 传联网的。"""
        super().__init__(
            None,
            Qt.WindowType.FramelessWindowHint | Qt.WindowType.WindowStaysOnTopHint | Qt.WindowType.Tool,
        )
        self.store = store
        self.icons = icons or IconCache()   # 默认不下载头像（测试）；app.py 传联网的
        self.settings = settings or Settings()
        self.reference = Reference(tactics)
        self._on_quit = on_quit or QApplication.quit
        self.setAttribute(Qt.WidgetAttribute.WA_TranslucentBackground)
        self.setAttribute(Qt.WidgetAttribute.WA_ShowWithoutActivating)
        self.setContextMenuPolicy(Qt.ContextMenuPolicy.PreventContextMenu)
        self.setWindowTitle("云顶之弈助手")
        self.setStyleSheet(STYLE)
        self._drag_from: QPoint | None = None
        self._press_at: QPoint | None = None
        self._status_html = ""
        self._notice: str | None = None   # 临时盖住底部状态的一句话（保存识别截图的倒计时）
        self._dragged = False
        self._collapsed = False
        self._expanded_size = None
        self._aside: tuple[QPoint, QPoint] | None = None   # 自动让开了：原来在哪、小按钮摆在哪
        self._stay = False                # 让开以后用户又点开了：这一次三选一不再让

        outer = QVBoxLayout(self)
        outer.setContentsMargins(0, 0, 0, 0)
        self.panel = QFrame()
        self.panel.setObjectName("panel")
        outer.addWidget(self.panel)
        # 缩小后的小按钮用 QLabel：它不接鼠标，按下、拖动、松开都交给窗口，这样既能点开又能拖走
        self.chip = QLabel(CHIP)
        self.chip.setObjectName("chip")
        self.chip.setToolTip("点一下展开，按住可以拖动")
        self.chip.setCursor(Qt.CursorShape.PointingHandCursor)
        self.chip.hide()
        outer.addWidget(self.chip)

        v = QVBoxLayout(self.panel)
        v.setContentsMargins(10, 8, 10, 6)
        v.setSpacing(6)

        header = QHBoxLayout()
        title = QLabel("云顶之弈助手")
        title.setObjectName("title")
        self.subtitle = QLabel("MetaTFT")
        self.subtitle.setObjectName("subtitle")
        header.addWidget(title)
        header.addWidget(self.subtitle, 1)
        self.menu_button = self._icon_button("⋯", "菜单：局内评级、检查更新、卸载", self.show_menu)
        header.addWidget(self.menu_button)
        self.refresh_button = self._icon_button("↻", "重新下载 MetaTFT 数据", store.refresh)
        header.addWidget(self.refresh_button)
        header.addWidget(self._icon_button("–", "缩成小按钮", self.collapse))
        header.addWidget(self._icon_button("×", "退出", self._on_quit))
        v.addLayout(header)

        v.addWidget(self._build_update_bar())

        self.tabs = QHBoxLayout()
        self.tabs.setSpacing(4)
        self.tab_group = QButtonGroup(self)
        self.tab_buttons: list[QPushButton] = []
        v.addLayout(self.tabs)

        self.pages = QStackedWidget()
        self.comps_page = CompsPage(store, self.icons, self.reference)
        self.items_page = ItemsPage(self.icons)
        self.item_tiers = ItemTiersPage(store, self.icons)
        self.items_tab = ItemsTab(self.items_page, self.item_tiers)
        self.augments_page = AugmentsPage()
        self.target_page = TargetPage(store, self.icons, self.reference)
        for name, page in zip(self.TABS, (self.comps_page, self.items_tab, self.augments_page, self.target_page)):
            self.add_page(name, page)
        v.addWidget(self.pages, 1)

        footer = QHBoxLayout()
        self.status = QLabel()
        self.status.setTextFormat(Qt.TextFormat.RichText)
        self.status.setWordWrap(True)
        self.status.setStyleSheet("font-size:10px")
        footer.addWidget(self.status, 1)
        footer.addWidget(QSizeGrip(self.panel), 0, Qt.AlignmentFlag.AlignBottom | Qt.AlignmentFlag.AlignRight)
        v.addLayout(footer)

        self.comps_page.target_changed.connect(self._on_target)
        self.comps_page.ranks_changed.connect(self._on_ranks)
        self.items_page.open_comp.connect(self.open_comp)
        self.target_page.open_comp.connect(self.open_comp)
        self.target_page.clear_target.connect(self.comps_page.clear_target)
        store.loading.connect(self._on_loading)
        store.loaded.connect(self._on_loaded)
        store.failed.connect(self._on_failed)
        self.reference.site_loaded.connect(self._show_sources)

        self._build_menu()
        self.show_tab(0)
        self.setMinimumSize(MIN_WIDTH, MIN_HEIGHT)
        self.resize(WIDTH, HEIGHT)
        self._set_status(dim("正在启动…", 10))

    # ---- 新版本提示 ----
    def _build_update_bar(self) -> QFrame:
        self.update_bar = QFrame()
        self.update_bar.setObjectName("update")
        self.update_text = QLabel()
        self.update_button = QPushButton("更新")
        self.update_button.setObjectName("update")
        self.update_button.setToolTip("下载新版本，核对校验值、试运行通过后替换程序文件，几秒后自己重新打开")
        self.update_button.clicked.connect(lambda _c=False: self.update_now.emit())
        self.notes_button = QPushButton("改了什么")
        self.notes_button.setObjectName("small")
        self.notes_button.clicked.connect(lambda _c=False: self.update_notes.emit())
        row = QHBoxLayout(self.update_bar)
        row.setContentsMargins(8, 4, 4, 4)
        row.addWidget(self.update_text, 1)
        row.addWidget(self.update_button)
        row.addWidget(self.notes_button)
        row.addWidget(self._icon_button("×", "先不更新，下次打开再提示", self.update_bar.hide))
        self.update_bar.hide()
        return self.update_bar

    def offer_update(self, version: str) -> None:
        """标签上面多一条“有新版本”。小窗缩着时不展开，展开了就看得到。"""
        self.update_text.setText(f"有新版本 {version}")
        self.update_bar.show()

    def set_checking(self, on: bool) -> None:
        self.update_action.setEnabled(not on)
        self.update_action.setText("正在检查更新…" if on else "检查更新…")

    # ---- ⋯ 菜单 ----
    def _build_menu(self) -> None:
        menu = QMenu(self)
        self.badges_action = menu.addAction("局内显示海克斯、装备评级")
        self.badges_action.setCheckable(True)
        self.badges_action.setChecked(self.badges_enabled)
        self.badges_action.setToolTip("海克斯三选一、选装备（锻造器、光明装备）时截取游戏画面认出这几张，"
                                      "在卡片上显示 MetaTFT 的档位，装备还有适配英雄")
        self.badges_action.toggled.connect(self._on_badges_toggled)
        self.aside_action = menu.addAction("挡住海克斯时自动让开")
        self.aside_action.setCheckable(True)
        self.aside_action.setChecked(bool(self.settings.get("step_aside", True)))
        self.aside_action.setToolTip("海克斯三选一时，小窗盖住了哪张卡的名字就先缩成小按钮，选完再展开。截图里小窗后面的字看不见，不让开就认不出来")
        self.aside_action.toggled.connect(lambda on: self.settings.set("step_aside", bool(on)))
        self.capture_action = menu.addAction("保存识别截图（5 秒后截）")
        self.capture_action.setToolTip("点了以后切回游戏画面，5 秒后截图，存到本机的 captures 文件夹，认不出来时发给作者")
        self.capture_action.triggered.connect(lambda _c=False: self.save_capture.emit())
        # 开发者功能（认装备推荐阵容）：打开了开发者模式时才显示（controller.py）
        self.dev_action = menu.addAction("认装备推荐阵容（开发者）")
        self.dev_action.setCheckable(True)
        self.dev_action.setVisible(False)
        self.dev_action.toggled.connect(lambda on: self.dev_items_toggled.emit(on))
        menu.addSeparator()
        self.update_action = menu.addAction("检查更新…")
        self.update_action.triggered.connect(lambda _c=False: self.check_update.emit())
        self.start_check_action = menu.addAction("打开时检查新版本")
        self.start_check_action.setCheckable(True)
        self.start_check_action.setChecked(bool(self.settings.get("check_on_start", True)))
        self.start_check_action.setToolTip("每次打开小窗时问一次 GitHub 有没有新版本，有就提示；不会自己下载")
        self.start_check_action.toggled.connect(lambda on: self.settings.set("check_on_start", bool(on)))
        self.start_check_action.setVisible(False)      # 只有打包的程序会自己查（ui/updater.py）
        self.download_action = menu.addAction("打开下载页")
        self.download_action.triggered.connect(lambda _c=False: self.open_download.emit())
        # 打包后的程序才有要卸载的文件夹（app.py 决定显不显示）
        self.uninstall_action = menu.addAction("卸载…")
        self.uninstall_action.triggered.connect(lambda _c=False: self.uninstall.emit())
        self.uninstall_action.setVisible(False)
        menu.addSeparator()
        self.version_action = menu.addAction(f"云顶之弈助手 {__version__}")
        self.version_action.setEnabled(False)
        self.menu = menu

    @property
    def badges_enabled(self) -> bool:
        return bool(self.settings.get("augment_badges", True))

    def show_menu(self) -> None:
        self.menu.popup(self.menu_button.mapToGlobal(QPoint(0, self.menu_button.height())))

    def _on_badges_toggled(self, on: bool) -> None:
        self.settings.set("augment_badges", bool(on))
        self.capture_action.setEnabled(on)
        self.augments_page.set_live(None, enabled=on)
        self.items_tab.set_live(())
        self.badges_toggled.emit(bool(on))

    def set_live(self, view: AugmentView) -> None:
        """局内刚认出的海克斯、装备：列在各自那一页的最上面，标签上加个圆点。"""
        on = self.badges_action.isChecked()
        self.augments_page.set_live(view, enabled=on)
        self.tab_buttons[2].setText("海克斯 ●" if view.visible else "海克斯")
        items = [s.item for s in view.pick.items] if on else []
        self.items_tab.set_live(items, missing=len(view.pick.missing) if items else 0)
        self.tab_buttons[1].setText("装备 ●" if items else "装备")
        self.live_changed.emit(view)

    def _icon_button(self, text: str, tip: str, slot: Callable[[], object]) -> QPushButton:
        b = QPushButton(text)
        b.setObjectName("icon")
        b.setToolTip(tip)
        b.clicked.connect(lambda _c=False: slot())
        return b

    # ---- 页面 ----
    def add_page(self, name: str, page: QWidget) -> int:
        """在最后加一页，返回它是第几页。除了 TABS 里的四页，只有开发者功能会再加。"""
        index = self.pages.addWidget(page)
        button = QPushButton(name)
        button.setObjectName("tab")
        button.setCheckable(True)
        button.clicked.connect(lambda _c=False: self.show_tab(index))
        self.tab_group.addButton(button, index)
        self.tab_buttons.append(button)
        self.tabs.addWidget(button)
        return index

    def show_tab(self, index: int) -> None:
        self.tab_buttons[index].setChecked(True)
        self.pages.setCurrentIndex(index)

    def open_comp(self, comp_id: str) -> None:
        self.show_tab(0)
        self.comps_page.open_comp(comp_id)

    def _on_target(self, comp_id: str | None) -> None:
        snap = self.store.snapshot
        comp = snap.comp(comp_id) if (snap and comp_id) else None
        self.items_page.set_target(comp)
        self.augments_page.set_target(comp)
        self.target_page.set_target(comp)
        self.tab_buttons[3].setText("目标 ★" if comp else "目标")

    # ---- 数据 ----
    def _set_status(self, html: str) -> None:
        self._status_html = html
        if self._notice is None:
            self.status.setText(html)

    def set_notice(self, text: str | None) -> None:
        """临时在底部显示一句话（保存识别截图的倒计时）；None 换回原来的状态。"""
        self._notice = text or None
        self.status.setText(span(text, STAR, size=10) if self._notice else self._status_html)

    def _on_ranks(self, ranks: str) -> None:
        self.settings.set("ranks", ranks)
        self.store.set_ranks(ranks)

    def _on_loading(self) -> None:
        self.refresh_button.setEnabled(False)
        snap = self.store.snapshot
        if snap is None:
            self._set_status(dim("正在从 MetaTFT 下载阵容数据（约 2 MB）…", 10))
        elif snap.ranks != self.store.ranks:
            self._set_status(dim(f"正在按 {rank_filter.label(self.store.ranks)} 重新统计…", 10))

    def _on_loaded(self, snap: Snapshot) -> None:
        self.store.accept(snap)
        self.reference.set_snapshot(snap)
        self.refresh_button.setEnabled(True)
        self.subtitle.setText(f"{snap.set_name or snap.tft_set} · {snap.patch}")
        for page in (self.comps_page, self.items_page, self.item_tiers, self.augments_page, self.target_page):
            page.set_snapshot(snap)
        self.icons.retry_failed()
        self.icons.prefetch(sorted({u for c in snap.visible_comps() for u in c.units}))
        items = {i.id for i in snap.components()}
        for comp in snap.visible_comps():
            items.update(i for b in comp.builds for i in b.items)
            items.update(i.item for i in comp.top_items)
        items.update(c for i in list(items) if i in snap.items for c in snap.items[i].composition)
        self.icons.prefetch_items(sorted(items))
        self._show_sources()

    def _show_sources(self) -> None:
        """底部那一行：数据从哪来、什么时候的。"""
        snap = self.store.snapshot
        if snap is None:
            return
        when = time.strftime("%H:%M", time.localtime(snap.fetched_at))
        text = f"数据：MetaTFT 排位 {rank_filter.label(snap.ranks)} 近 3 天 · {render.count_text(snap.total_boards)}盘 · {when} 更新"
        if snap.ranks_used:
            text += f" · {rank_filter.label(snap.ranks)}样本太少，MetaTFT 放宽到了{rank_filter.label(snap.ranks_used)}"
        if self.reference.site is not None:
            text += f" · 斜杠后面的平均名次是 {SITE} 的"
        html = dim(text, 10)
        if snap.warnings:
            html += dim(" · ", 10) + span("部分数据没下载到", WARN, size=10)
        self.status.setToolTip("\n".join(snap.warnings))
        self._set_status(html)

    def _on_failed(self, error: str) -> None:
        self.refresh_button.setEnabled(True)
        self.store.retry_later()
        prefix = "刷新失败，继续用之前的数据。" if self.store.snapshot else "数据没下载下来，30 秒后自动重试。"
        self._set_status(span(prefix + error, WARN, size=10))

    # ---- 海克斯三选一时让开 ----
    def step_aside(self, titles: Sequence[QRect]) -> None:
        """小窗盖住了海克斯的名字（titles 是三个名字在屏幕上的位置，逻辑坐标）：先缩成小按钮，选完了 step_back 再展开。
        小按钮也正好盖着名字时，往下挪到名字下面。用户又点开了的，这一次不再让。"""
        if self._collapsed or self._stay or not self.aside_action.isChecked():
            return
        was = self.pos()
        self.collapse()
        self.chip.setText(CHIP_ASIDE)
        self.resize(self.chip.sizeHint())
        for title in titles:
            if self.geometry().intersects(title):
                self.move(was.x(), title.bottom() + CHIP_BELOW)
                break
        self._aside = (was, self.pos())

    def step_back(self) -> None:
        """三选一结束了：自己让开的就回到原来的样子。"""
        self._stay = False
        if self._aside is not None:
            self.expand()
            self._stay = False

    # ---- 缩小 / 展开 ----
    def collapse(self) -> None:
        if self._collapsed:
            return
        self._collapsed = True
        self._expanded_size = self.size()
        self.panel.hide()
        self.chip.show()
        self.setMinimumSize(0, 0)
        self.resize(self.chip.sizeHint())

    def expand(self) -> None:
        if not self._collapsed:
            return
        self._collapsed = False
        self.chip.hide()
        self.panel.show()
        self.setMinimumSize(MIN_WIDTH, MIN_HEIGHT)
        self.resize(self._expanded_size or self.sizeHint())
        if self._aside is not None:
            was, moved = self._aside
            self._aside, self._stay = None, True
            self.chip.setText(CHIP)
            if self.pos() == moved:       # 没被拖走过，就回原来的地方
                self.move(was)

    def place_default(self) -> None:
        screen = QGuiApplication.primaryScreen()
        if screen is None:
            return
        area = screen.availableGeometry()
        self.move(area.right() - self.width() - 24, area.top() + 80)

    # ---- 拖动（左键拖空白处） ----
    def mousePressEvent(self, event: QMouseEvent) -> None:
        if event.button() == Qt.MouseButton.LeftButton:
            self._press_at = event.globalPosition().toPoint()
            self._drag_from = self._press_at - self.frameGeometry().topLeft()
            self._dragged = False
        super().mousePressEvent(event)

    def mouseMoveEvent(self, event: QMouseEvent) -> None:
        if self._drag_from is not None and event.buttons() & Qt.MouseButton.LeftButton:
            pos = event.globalPosition().toPoint()
            if self._dragged or (pos - self._press_at).manhattanLength() >= QApplication.startDragDistance():
                self._dragged = True
                self.move(pos - self._drag_from)
        super().mouseMoveEvent(event)

    def mouseReleaseEvent(self, event: QMouseEvent) -> None:
        clicked = event.button() == Qt.MouseButton.LeftButton and self._drag_from is not None and not self._dragged
        self._drag_from = None
        self._dragged = False
        if clicked and self._collapsed:
            self.expand()
        super().mouseReleaseEvent(event)
