"""置顶小窗：阵容 / 装备 / 海克斯 / 目标 四页。

- 独立的无边框窗口，总在最前；不嵌入、不改动游戏。游戏要设成“无边框”才能盖在上面。
- 弹出来时不抢焦点；只有点搜索框打字时才会拿走键盘焦点（打完点回游戏即可）。
- 拖空白处移动；右下角拖动改大小；– 缩成一个小按钮，× 退出。
- 不弹右键菜单（游戏里右键是走路，误点到小窗上不能弹出东西）。
"""

from __future__ import annotations

import time
from typing import Callable

from PySide6.QtCore import QPoint, QSize, Qt, QTimer, Signal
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
    QPushButton,
    QScrollArea,
    QSizeGrip,
    QSizePolicy,
    QStackedWidget,
    QToolButton,
    QVBoxLayout,
    QWidget,
)

from tft_helper import advisor
from tft_helper.data import ranks as rank_filter
from tft_helper.data.models import Comp, CompDetail
from tft_helper.data.snapshot import Snapshot
from tft_helper.settings import Settings
from tft_helper.ui import render
from tft_helper.ui.compview import CompView
from tft_helper.ui.icons import IconCache
from tft_helper.ui.store import DataStore
from tft_helper.ui.theme import DIM, STYLE, WARN, dim, span
from tft_helper.ui.widgets import CopyCodeButton, ItemStrip, ItemTile, RankButton, UnitStrip, item_tooltip

WIDTH = 420
HEIGHT = 680
MIN_WIDTH = 320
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

    def set_hits(self, hits: list[str]) -> None:
        self.label.setText(render.comp_row_html(self.snap, self.comp, hits))

    def set_target(self, is_target: bool) -> None:
        self.setProperty("target", "true" if is_target else "false")
        self.style().unpolish(self)
        self.style().polish(self)


class ComponentButton(QToolButton):
    """散件按钮：图标 + 名字，左键 +1，右键 −1。"""

    changed = Signal(str, int)
    ICON = 28

    def __init__(self, icons: IconCache, snap: Snapshot, item_id: str) -> None:
        super().__init__()
        self.icons = icons
        self.item_id = item_id
        self.name = snap.name(item_id)
        self.count = 0
        self.setObjectName("component")
        self.setToolButtonStyle(Qt.ToolButtonStyle.ToolButtonTextUnderIcon)
        self.setIconSize(QSize(self.ICON, self.ICON))
        self.setSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Fixed)
        self.setToolTip(item_tooltip(snap, item_id, ["左键 +1，右键 −1"]))
        icons.changed.connect(self._refresh_icon)
        self._refresh_icon()
        self._refresh()

    def _refresh_icon(self) -> None:
        pm = self.icons.item_pixmap(self.item_id)
        if pm is not None and not pm.isNull() and self.icon().isNull():
            self.setIcon(QIcon(pm))

    def set_count(self, count: int) -> None:
        self.count = max(0, min(count, 9))
        self._refresh()
        self.changed.emit(self.item_id, self.count)

    def _refresh(self) -> None:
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

    def __init__(self, store: DataStore, icons: IconCache) -> None:
        super().__init__()
        self.store = store
        self.icons = icons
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
            row.set_hits(m.hits)
            row.set_target(m.comp.id == self.target_id)
            self.rows_layout.insertWidget(self.rows_layout.count() - 1, row)
            row.show()
        hidden = len(snap.comps) - len(snap.visible_comps())
        text = f"{len(matches)} 个阵容"
        if not self.show_all.isChecked() and hidden:
            text += f"（藏起 {hidden} 个冷门）"
        self.count_label.setText(text)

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
        self.view.show_comp(snap, comp, self.store.detail(comp_id), self._errors.get(comp_id, ""))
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
    """适合的阵容：档位 + 名字（点了打开详情）+ 用得上的装备图标。"""

    def __init__(self, icons: IconCache, snap: Snapshot, match: advisor.CompMatch, on_link: Callable[[str], None]) -> None:
        super().__init__()
        h = QHBoxLayout(self)
        h.setContentsMargins(0, 1, 0, 1)
        h.setSpacing(6)
        self.text = rich_label(render.match_html(match), links=True)
        self.text.setWordWrap(False)
        self.text.linkActivated.connect(on_link)
        h.addWidget(self.text, 0, Qt.AlignmentFlag.AlignVCenter)
        self.items = ItemStrip(spacing=2)
        self.items.set_tiles([ItemTile(icons, snap, i, size=20) for i in match.hits])
        h.addWidget(self.items, 1, Qt.AlignmentFlag.AlignVCenter)


class ItemsPage(QWidget):
    open_comp = Signal(str)

    def __init__(self, icons: IconCache) -> None:
        super().__init__()
        self.icons = icons
        self.snap: Snapshot | None = None
        self.target: Comp | None = None
        self.buttons: dict[str, ComponentButton] = {}
        self.rows: list[QWidget] = []
        layout = QVBoxLayout(self)
        layout.setContentsMargins(0, 0, 0, 0)
        layout.setSpacing(6)
        head = QHBoxLayout()
        hint = QLabel("你手里的散件")
        hint.setStyleSheet("font-weight:bold")
        self.clear = QPushButton("清空")
        head.addWidget(hint)
        head.addStretch(1)
        head.addWidget(self.clear)
        layout.addLayout(head)
        self.grid = QGridLayout()
        self.grid.setSpacing(4)
        layout.addLayout(self.grid)
        body = QWidget()
        self.body = QVBoxLayout(body)
        self.body.setContentsMargins(0, 0, 6, 0)
        self.body.setSpacing(2)
        self.hint = rich_label()
        self.body.addWidget(self.hint)
        self.body.addStretch(1)
        layout.addWidget(scroll(body), 1)
        self.clear.clicked.connect(self._clear)

    def set_snapshot(self, snap: Snapshot) -> None:
        self.snap = snap
        if not self.buttons:
            for i, item in enumerate(snap.components()):
                button = ComponentButton(self.icons, snap, item.id)
                button.changed.connect(lambda _id, _n: self.refresh())
                self.buttons[item.id] = button
                self.grid.addWidget(button, i // 5, i % 5)
        self.refresh()

    def set_target(self, comp: Comp | None) -> None:
        self.target = comp
        self.refresh()

    def have(self) -> dict[str, int]:
        return {k: b.count for k, b in self.buttons.items() if b.count}

    def refresh(self) -> None:
        for row in self.rows:
            self.body.removeWidget(row)
            row.hide()
            row.setParent(None)
            row.deleteLater()
        self.rows = []
        snap = self.snap
        if snap is None:
            return
        have = self.have()
        crafts = advisor.craftable(snap, have) if have else []
        self.hint.setText(render.p(render.dim(render.CRAFT_EMPTY if not have else render.CRAFT_NONE)))
        self.hint.setVisible(not crafts)
        if not crafts:
            return
        wanted = set(self.target.wanted_items()) if self.target else set()
        self._add(rich_label(render.craft_title_html(self.target)))
        for craft in crafts:
            self._add(CraftRow(self.icons, snap, craft, wanted))
        matches = advisor.comps_for_items(snap, [c.item.id for c in crafts], top=5)
        if matches:
            self._add(rich_label(render.section(*render.MATCHES_TITLE)))
            for match in matches:
                self._add(MatchRow(self.icons, snap, match, self._link))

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
        for b in self.buttons.values():
            b.blockSignals(True)
            b.set_count(0)
            b.blockSignals(False)
        self.refresh()

    def _link(self, href: str) -> None:
        if href.startswith("comp:"):
            self.open_comp.emit(href[5:])


# ---------------------------------------------------------------------------
# 海克斯页
# ---------------------------------------------------------------------------

class AugmentsPage(QWidget):
    RARITIES = (("全部", ""), ("银", "Silver"), ("金", "Gold"), ("彩", "Prismatic"))

    def __init__(self) -> None:
        super().__init__()
        self.snap: Snapshot | None = None
        self.target: Comp | None = None
        self.rarity = ""
        layout = QVBoxLayout(self)
        layout.setContentsMargins(0, 0, 0, 0)
        layout.setSpacing(6)
        self.search = QLineEdit()
        self.search.setPlaceholderText("输入海克斯名字（选海克斯时搜一下这三张）")
        self.search.setClearButtonEnabled(True)
        layout.addWidget(self.search)
        bar = QHBoxLayout()
        group = QButtonGroup(self)
        for i, (label, value) in enumerate(self.RARITIES):
            b = QPushButton(label)
            b.setCheckable(True)
            b.setChecked(i == 0)
            b.clicked.connect(lambda _c=False, v=value: self._set_rarity(v))
            group.addButton(b)
            bar.addWidget(b)
        bar.addStretch(1)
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

    def _set_rarity(self, value: str) -> None:
        self.rarity = value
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
            if q and q not in advisor._norm(aug.name):
                continue
            label = rich_label(render.augment_row_html(aug, comp_tier=comp_tiers.get(aug.id, "")))
            label.setToolTip(f"<b>{aug.name}</b><br>{aug.desc.replace(chr(10), '<br>')}")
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

    def __init__(self, store: DataStore, icons: IconCache) -> None:
        super().__init__()
        self.store = store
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
        self.view.show_comp(self.snap, self.comp, self.store.detail(self.comp.id), self._error)


# ---------------------------------------------------------------------------
# 窗口
# ---------------------------------------------------------------------------

class Overlay(QWidget):
    TABS = ("阵容", "装备", "海克斯", "目标")

    def __init__(
        self,
        store: DataStore,
        *,
        on_quit: Callable[[], None] | None = None,
        icons: IconCache | None = None,
        settings: Settings | None = None,
    ) -> None:
        super().__init__(
            None,
            Qt.WindowType.FramelessWindowHint | Qt.WindowType.WindowStaysOnTopHint | Qt.WindowType.Tool,
        )
        self.store = store
        self.icons = icons or IconCache()   # 默认不下载头像（测试）；app.py 传联网的
        self.settings = settings or Settings()
        self._on_quit = on_quit or QApplication.quit
        self.setAttribute(Qt.WidgetAttribute.WA_TranslucentBackground)
        self.setAttribute(Qt.WidgetAttribute.WA_ShowWithoutActivating)
        self.setContextMenuPolicy(Qt.ContextMenuPolicy.PreventContextMenu)
        self.setWindowTitle("云顶之弈助手")
        self.setStyleSheet(STYLE)
        self._drag_from: QPoint | None = None
        self._press_at: QPoint | None = None
        self._dragged = False
        self._collapsed = False
        self._expanded_size = None

        outer = QVBoxLayout(self)
        outer.setContentsMargins(0, 0, 0, 0)
        self.panel = QFrame()
        self.panel.setObjectName("panel")
        outer.addWidget(self.panel)
        # 缩小后的小按钮用 QLabel：它不接鼠标，按下、拖动、松开都交给窗口，这样既能点开又能拖走
        self.chip = QLabel("云顶助手 ▸")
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
        self.refresh_button = self._icon_button("↻", "重新下载 MetaTFT 数据", store.refresh)
        header.addWidget(self.refresh_button)
        header.addWidget(self._icon_button("–", "缩成小按钮", self.collapse))
        header.addWidget(self._icon_button("×", "退出", self._on_quit))
        v.addLayout(header)

        tabs = QHBoxLayout()
        tabs.setSpacing(4)
        self.tab_group = QButtonGroup(self)
        self.tab_buttons: list[QPushButton] = []
        for i, name in enumerate(self.TABS):
            b = QPushButton(name)
            b.setObjectName("tab")
            b.setCheckable(True)
            b.clicked.connect(lambda _c=False, idx=i: self.show_tab(idx))
            self.tab_group.addButton(b, i)
            self.tab_buttons.append(b)
            tabs.addWidget(b)
        v.addLayout(tabs)

        self.pages = QStackedWidget()
        self.comps_page = CompsPage(store, self.icons)
        self.items_page = ItemsPage(self.icons)
        self.augments_page = AugmentsPage()
        self.target_page = TargetPage(store, self.icons)
        for page in (self.comps_page, self.items_page, self.augments_page, self.target_page):
            self.pages.addWidget(page)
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

        self.show_tab(0)
        self.setMinimumSize(MIN_WIDTH, MIN_HEIGHT)
        self.resize(WIDTH, HEIGHT)
        self._set_status(dim("正在启动…", 10))

    def _icon_button(self, text: str, tip: str, slot: Callable[[], object]) -> QPushButton:
        b = QPushButton(text)
        b.setObjectName("icon")
        b.setToolTip(tip)
        b.clicked.connect(lambda _c=False: slot())
        return b

    # ---- 页面 ----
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
        self.status.setText(html)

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
        self.refresh_button.setEnabled(True)
        self.subtitle.setText(f"{snap.set_name or snap.tft_set} · {snap.patch}")
        for page in (self.comps_page, self.items_page, self.augments_page, self.target_page):
            page.set_snapshot(snap)
        self.icons.retry_failed()
        self.icons.prefetch(sorted({u for c in snap.visible_comps() for u in c.units}))
        items = {i.id for i in snap.components()}
        for comp in snap.visible_comps():
            items.update(i for b in comp.builds for i in b.items)
            items.update(i.item for i in comp.top_items)
        items.update(c for i in list(items) if i in snap.items for c in snap.items[i].composition)
        self.icons.prefetch_items(sorted(items))
        when = time.strftime("%H:%M", time.localtime(snap.fetched_at))
        text = f"数据：MetaTFT 排位 {rank_filter.label(snap.ranks)} 近 3 天 · {render.count_text(snap.total_boards)}盘 · {when} 更新"
        if snap.ranks_used:
            text += f" · {rank_filter.label(snap.ranks)}样本太少，MetaTFT 放宽到了{rank_filter.label(snap.ranks_used)}"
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
