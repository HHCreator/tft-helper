"""“装备”页的“装备榜”：每件装备的评级和适配英雄，档位和 MetaTFT 网页的装备榜一样（算法见 data/ratings.py）。

最上面是局内刚认出的几件（vision/watcher.py），认不出来时可以自己搜名字。列表里每行右边是最常带它的英雄；
点一行展开，看带上它以后名次提升最多的英雄（适配英雄）和说明。适配英雄要看哪件才下载哪件（ui/store.py）。
和海克斯一样只显示档位，不显示平均名次：打对局时这个小窗也开着。
"""

from __future__ import annotations

from typing import Sequence

from PySide6.QtCore import Qt, QTimer, Signal
from PySide6.QtGui import QMouseEvent, QShowEvent
from PySide6.QtWidgets import (
    QButtonGroup,
    QFrame,
    QHBoxLayout,
    QLabel,
    QLineEdit,
    QPushButton,
    QScrollArea,
    QStackedWidget,
    QVBoxLayout,
    QWidget,
)

from tft_helper import advisor
from tft_helper.data.models import ITEM_KIND_LABELS, Item
from tft_helper.data.ratings import RATED_KINDS
from tft_helper.data.snapshot import Snapshot
from tft_helper.ui import render
from tft_helper.ui.icons import IconCache
from tft_helper.ui.store import DataStore
from tft_helper.ui.theme import DIM
from tft_helper.ui.widgets import ItemTile, PortraitRow, UnitTile

POPULAR = 5        # 列表每行右边放几个最常带它的英雄
FITS = 6           # 展开后列几个适配英雄（小窗缩到最窄时一行也放得下）
LIVE_FITS = 5
# 搜到这么少时直接全部展开：多半就是在查刚拿到的这几件
OPEN_ALL = 5


def _label(html: str = "") -> QLabel:
    label = QLabel(html)
    label.setTextFormat(Qt.TextFormat.RichText)
    label.setWordWrap(True)
    label.setAlignment(Qt.AlignmentFlag.AlignTop | Qt.AlignmentFlag.AlignLeft)
    return label


class FitStrip(QWidget):
    """一件装备的适配英雄：一行头像，右下角是档位。头像的位置一开始就留好，下载到了下面的东西不会往下跳。
    compact=True 时省掉上面那行说明，只在还没有、没下载到时写在头像左边。"""

    def __init__(self, store: DataStore, icons: IconCache, snap: Snapshot, item_id: str, *, top: int = FITS,
                 compact: bool = False) -> None:
        super().__init__()
        self.store = store
        self.icons = icons
        self.snap = snap
        self.item_id = item_id
        self.top = top
        self.compact = compact
        self.tiles: list[UnitTile] = []
        v = QVBoxLayout(self)
        v.setContentsMargins(0, 0, 0, 0)
        v.setSpacing(1)
        self.title = _label()
        self.title.setWordWrap(False)
        self.line = QHBoxLayout()
        self.line.setSpacing(1)
        self.line.addStrut(UnitTile.HEIGHT)
        (self.line if compact else v).addWidget(self.title)
        self.line.addStretch(1)
        v.addLayout(self.line)
        store.fits_loaded.connect(self._on_loaded)
        store.request_fits([item_id])
        self.refresh()

    def _on_loaded(self, item_id: str) -> None:
        if item_id == self.item_id:
            self.refresh()

    def refresh(self) -> None:
        fits = self.store.fits(self.item_id)
        waiting = fits is None and self.store.fits_pending(self.item_id)
        holders = [] if waiting else advisor.item_holders(self.snap, self.item_id, fits, self.top)
        self.title.setText(render.fits_title_html(holders, waiting=waiting, failed=fits is None))
        self.title.setVisible(not self.compact or not holders or not holders[0][1])
        for tile in self.tiles:
            self.line.removeWidget(tile)
            tile.hide()
            tile.setParent(None)
            tile.deleteLater()
        self.tiles = [UnitTile(self.icons, self.snap, unit, tier=tier) for unit, tier in holders]
        for tile in self.tiles:
            self.line.insertWidget(self.line.count() - 1, tile, 0, Qt.AlignmentFlag.AlignTop)


class ItemRow(QFrame):
    """装备榜的一行：图标、档位、名字、种类，右边是最常带它的英雄；点一下展开适配英雄和说明。"""

    toggled = Signal(str, bool)

    def __init__(self, store: DataStore, icons: IconCache, snap: Snapshot, item: Item) -> None:
        super().__init__()
        self.store = store
        self.icons = icons
        self.snap = snap
        self.item = item
        self.setObjectName("row")
        self.setCursor(Qt.CursorShape.PointingHandCursor)
        self.box = QVBoxLayout(self)
        self.box.setContentsMargins(8, 5, 8, 5)
        self.box.setSpacing(4)
        head = QHBoxLayout()
        head.setSpacing(8)
        self.tile = ItemTile(icons, snap, item.id, size=28)
        head.addWidget(self.tile)
        rating = snap.item_ratings.get(item.id)
        self.label = _label(render.item_rating_html(item, rating.tier if rating else ""))
        self.label.setAlignment(Qt.AlignmentFlag.AlignVCenter | Qt.AlignmentFlag.AlignLeft)
        self.label.setAttribute(Qt.WidgetAttribute.WA_TransparentForMouseEvents)
        head.addWidget(self.label, 1)
        self.popular = PortraitRow(icons, snap, [u for u, _ in advisor.item_holders(snap, item.id, None, POPULAR)])
        head.addWidget(self.popular)
        self.box.addLayout(head)
        self.fits: FitStrip | None = None
        self.desc: QLabel | None = None

    @property
    def expanded(self) -> bool:
        return self.fits is not None and not self.fits.isHidden()

    def set_expanded(self, on: bool) -> None:
        if on and self.fits is None:   # 第一次展开才建，也才下载
            self.fits = FitStrip(self.store, self.icons, self.snap, self.item.id)
            self.desc = _label(render.item_desc_html(self.item))
            self.box.addWidget(self.fits)
            self.box.addWidget(self.desc)
        if self.fits is not None and self.desc is not None:
            self.fits.setVisible(on)
            self.desc.setVisible(on and bool(self.item.desc))
        self.popular.setVisible(not on)

    def mousePressEvent(self, event: QMouseEvent) -> None:
        if event.button() == Qt.MouseButton.LeftButton:
            event.accept()
            return
        super().mousePressEvent(event)

    def mouseReleaseEvent(self, event: QMouseEvent) -> None:
        if event.button() == Qt.MouseButton.LeftButton and self.rect().contains(event.position().toPoint()):
            self.set_expanded(not self.expanded)
            self.toggled.emit(self.item.id, self.expanded)
        super().mouseReleaseEvent(event)


class ItemTiersPage(QWidget):
    KINDS = (("全部", ""), ("成装", "craftable"), ("神器", "artifact"), ("光明", "radiant"), ("纹章", "emblem"))

    def __init__(self, store: DataStore, icons: IconCache) -> None:
        super().__init__()
        self.store = store
        self.icons = icons
        self.snap: Snapshot | None = None
        self.kind = ""
        self.rows: dict[str, ItemRow] = {}
        self._stale = True          # 数据换了、还没重新列（看得见时才列，一百多行不便宜）
        layout = QVBoxLayout(self)
        layout.setContentsMargins(0, 0, 0, 0)
        layout.setSpacing(6)
        self.search = QLineEdit()
        self.search.setPlaceholderText("输入装备名字（选装备时搜一下这几件）")
        self.search.setClearButtonEnabled(True)
        layout.addWidget(self.search)
        bar = QHBoxLayout()
        bar.setSpacing(4)
        group = QButtonGroup(self)
        self.kind_buttons: dict[str, QPushButton] = {}
        for label, value in self.KINDS:
            button = QPushButton(label)
            button.setCheckable(True)
            button.setChecked(not value)
            button.clicked.connect(lambda _c=False, v=value: self.set_kind(v))
            group.addButton(button)
            self.kind_buttons[value] = button
            bar.addWidget(button)
        bar.addStretch(1)
        self.count_label = QLabel()
        self.count_label.setStyleSheet(f"color:{DIM}; font-size:11px")
        bar.addWidget(self.count_label)
        layout.addLayout(bar)
        self.hint = _label(render.ITEM_TIERS_HINT)
        layout.addWidget(self.hint)
        body = QWidget()
        body_layout = QVBoxLayout(body)
        body_layout.setContentsMargins(0, 0, 4, 0)
        body_layout.setSpacing(6)
        # 局内刚认出的几件：放在列表最上面一起滚动，小窗缩得很矮时才不会挤成一团
        self.live = QFrame()
        self.live.setObjectName("live")
        self.live_layout = QVBoxLayout(self.live)
        self.live_layout.setContentsMargins(6, 4, 6, 4)
        self.live_layout.setSpacing(6)
        self.live_items: tuple[Item, ...] = ()
        self.live_missing = 0
        self.live.hide()
        body_layout.addWidget(self.live)
        self.rows_layout = QVBoxLayout()
        self.rows_layout.setSpacing(4)
        self.rows_layout.addStretch(1)
        body_layout.addLayout(self.rows_layout, 1)
        self.area = QScrollArea()
        self.area.setWidgetResizable(True)
        self.area.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        self.area.setWidget(body)
        layout.addWidget(self.area, 1)
        self._debounce = QTimer(self)
        self._debounce.setSingleShot(True)
        self._debounce.setInterval(150)
        self._debounce.timeout.connect(self.rebuild)
        self.search.textChanged.connect(lambda _t: self._debounce.start())

    def set_snapshot(self, snap: Snapshot) -> None:
        self.snap = snap
        for row in self.rows.values():   # 档位可能变了，重新建
            row.hide()
            row.setParent(None)
            row.deleteLater()
        self.rows = {}
        self._stale = True
        if self.isVisible():
            self.rebuild()
        self._show_live()

    def showEvent(self, event: QShowEvent) -> None:
        super().showEvent(event)
        if self._stale:
            self.rebuild()

    def set_kind(self, kind: str) -> None:
        self.kind = kind
        self.kind_buttons[kind].setChecked(True)
        self.rebuild()

    def matches(self) -> list[Item]:
        """按种类、搜的字筛出来的装备：评级高的在前，没有评级的（刚出的、没人用的）在最后，搜的时候才列。"""
        snap = self.snap
        if snap is None:
            return []
        query = advisor._norm(self.search.text())
        items = [snap.items[i] for i in snap.item_ratings]
        if query:
            items += [i for i in snap.items.values() if i.kind in RATED_KINDS and i.id not in snap.item_ratings]
        return [i for i in items if (not self.kind or i.kind == self.kind) and query in advisor._norm(i.name)]

    def rebuild(self) -> None:
        self._stale = False
        for row in self.shown_rows():
            # 只拿出来，不删：搜索时重复用。不能用 takeAt：旧的那一格还挂在这一行上，Qt 会一直用它记着的高度，展开后挤成一团
            self.rows_layout.removeWidget(row)
            row.hide()
        snap = self.snap
        if snap is None:
            return
        found = self.matches()
        open_all = bool(self.search.text().strip()) and len(found) <= OPEN_ALL
        if open_all:
            self.store.request_fits([i.id for i in found])   # 一起下载，不要每行各开一个线程
        for item in found:
            row = self.rows.get(item.id)
            if row is None:
                row = self.rows[item.id] = ItemRow(self.store, self.icons, snap, item)
            self.rows_layout.insertWidget(self.rows_layout.count() - 1, row)
            row.show()
            if open_all:
                row.set_expanded(True)
        self.count_label.setText(f"{len(found)} 件")
        self.hint.setVisible(bool(found))

    def shown_rows(self) -> list[ItemRow]:
        """现在显示的行，按显示顺序。"""
        out = []
        for i in range(self.rows_layout.count()):
            widget = self.rows_layout.itemAt(i).widget()
            if isinstance(widget, ItemRow) and not widget.isHidden():
                out.append(widget)
        return out

    def set_live(self, items: Sequence[Item], *, missing: int = 0) -> None:
        """局内刚认出的几件，missing 是看得出有、但没认出来的；没有的时候整块藏起来。"""
        if (tuple(items), missing) == (self.live_items, self.live_missing):
            return
        self.live_items, self.live_missing = tuple(items), missing
        self._show_live()

    def _show_live(self) -> None:
        while self.live_layout.count():
            widget = self.live_layout.takeAt(0).widget()
            if widget is not None:
                widget.hide()
                widget.setParent(None)
                widget.deleteLater()
        snap = self.snap
        if not self.live_items or snap is None:
            self.live.hide()
            return
        self.store.request_fits([i.id for i in self.live_items])
        self.live_layout.addWidget(_label(render.LIVE_ITEMS_TITLE))
        for item in self.live_items:
            rating = snap.item_ratings.get(item.id)
            line = QWidget()
            h = QHBoxLayout(line)
            h.setContentsMargins(0, 0, 0, 0)
            h.setSpacing(8)
            h.addWidget(ItemTile(self.icons, snap, item.id, size=28), 0, Qt.AlignmentFlag.AlignTop)
            right = QVBoxLayout()
            right.setSpacing(1)
            right.addWidget(_label(render.item_rating_html(item, rating.tier if rating else "")))
            right.addWidget(FitStrip(self.store, self.icons, snap, item.id, top=LIVE_FITS, compact=True))
            h.addLayout(right, 1)
            self.live_layout.addWidget(line)
        if self.live_missing:
            self.live_layout.addWidget(_label(render.missing_html(self.live_missing)))
        self.live.show()
        self.area.verticalScrollBar().setValue(0)

    def text(self) -> str:
        """这一页现在显示的文字（测试用）。"""
        return "\n".join(label.text() for label in self.findChildren(QLabel) if label.isVisibleTo(self))


class ItemsTab(QWidget):
    """“装备”页：上面两个按钮切换“合装备”（记手里的散件）和“装备榜”。"""

    NAMES = ("合装备", "装备榜")

    def __init__(self, craft: QWidget, tiers: ItemTiersPage) -> None:
        super().__init__()
        self.craft = craft
        self.tiers = tiers
        layout = QVBoxLayout(self)
        layout.setContentsMargins(0, 0, 0, 0)
        layout.setSpacing(6)
        bar = QHBoxLayout()
        bar.setSpacing(4)
        self.group = QButtonGroup(self)
        self.buttons: list[QPushButton] = []
        for i, name in enumerate(self.NAMES):
            button = QPushButton(name)
            button.setObjectName("small")
            button.setCheckable(True)
            button.clicked.connect(lambda _c=False, index=i: self.show_view(index))
            self.group.addButton(button, i)
            self.buttons.append(button)
            bar.addWidget(button)
        bar.addStretch(1)
        layout.addLayout(bar)
        self.stack = QStackedWidget()
        self.stack.addWidget(craft)
        self.stack.addWidget(tiers)
        layout.addWidget(self.stack, 1)
        self.show_view(0)

    def show_view(self, index: int) -> None:
        self.buttons[index].setChecked(True)
        self.stack.setCurrentIndex(index)

    def set_live(self, items: Sequence[Item], *, missing: int = 0) -> None:
        self.tiers.set_live(items, missing=missing)
        self.buttons[1].setText(self.NAMES[1] + (" ●" if items else ""))
