"""Room designer main application.

A single-window PyQt6 app: a persistent settings panel (area size, cell
size, wall height/thickness) is always visible alongside the drawing canvas
- no page navigation. A tool palette lets the user place rectangular or
freeform rooms, toggle walls on shared edges, and place doors/windows on
walls. "Build GLB" calls build_room_glb.build() (kept as-is, unmodified) to
export a scaled .glb.
"""

import json
import os
import sys

from PyQt6.QtCore import Qt
from PyQt6.QtGui import QKeySequence, QShortcut
from PyQt6.QtWidgets import (
    QApplication, QMainWindow, QWidget, QHBoxLayout, QVBoxLayout, QGridLayout,
    QDoubleSpinBox, QLabel, QPushButton, QButtonGroup, QGroupBox, QFileDialog,
    QMessageBox, QListWidget, QListWidgetItem, QFrame, QScrollArea, QSplitter,
    QSizePolicy,
)

from model import DesignModel
from canvas import (
    DesignScene, DesignView, RoomItem,
    MODE_SELECT, MODE_ROOM, MODE_POLY, MODE_WALL, MODE_DOOR, MODE_WINDOW,
)
import build_room_glb
import glb_to_design

# This script lives in room_designer/, one level inside the project --
# room.glb, room_design.json, placed_objects.json etc. are all shared data
# files that live at the project root, one level up from here.
PROJECT_ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))

MAX_AREA_SQFT = 3000.0
MAX_AREA_M2 = MAX_AREA_SQFT * 0.09290304

STYLESHEET = """
* {
    color: #243041;
    font-family: 'Segoe UI', sans-serif;
    font-size: 13px;
}
QMainWindow, QWidget {
    background-color: #f4f7fb;
}
QGroupBox {
    background-color: #ffffff;
    border: 1px solid #d9e2ef;
    border-radius: 8px;
    margin-top: 10px;
    padding: 6px 8px 8px 8px;
    font-weight: 600;
}
QGroupBox::title {
    subcontrol-origin: margin;
    left: 8px;
    padding: 0 6px;
    color: #2f80ed;
}
QLabel {
    color: #243041;
}
QLabel#hint {
    color: #6b778c;
    font-size: 11px;
}
QDoubleSpinBox {
    background-color: #ffffff;
    border: 1px solid #cdd7e4;
    border-radius: 5px;
    padding: 3px 6px;
    color: #243041;
    selection-background-color: #2f80ed;
}
QAbstractSpinBox::up-button, QAbstractSpinBox::down-button {
    width: 0px;
    border: none;
    background: transparent;
}
QAbstractSpinBox::up-arrow, QAbstractSpinBox::down-arrow {
    width: 0px;
    height: 0px;
}
QPushButton {
    background-color: #eef3f9;
    border: 1px solid #cfd9e6;
    border-radius: 6px;
    padding: 6px 8px;
    color: #243041;
    text-align: center;
}
QPushButton:hover {
    background-color: #e3edf9;
    border-color: #9ab7df;
}
QPushButton:checked {
    background-color: #2f80ed;
    border-color: #2f80ed;
    color: #ffffff;
    font-weight: 600;
}
QPushButton#buildBtn {
    background-color: #2f80ed;
    border-color: #2f80ed;
    color: #ffffff;
    font-weight: 700;
    text-align: center;
    padding: 10px;
}
QPushButton#buildBtn:hover {
    background-color: #3d8df0;
}
QPushButton#loadBtn {
    background-color: #ffffff;
    border-color: #2f80ed;
    color: #2f80ed;
    font-weight: 700;
    text-align: center;
    padding: 10px;
}
QPushButton#loadBtn:hover {
    background-color: #eaf2fd;
}
QPushButton#deleteRoomBtn {
    background-color: #e15858;
    border-color: #e15858;
    color: #ffffff;
    text-align: center;
}
QPushButton#deleteRoomBtn:hover {
    background-color: #f06b6b;
}
QPushButton#zoomBtn {
    text-align: center;
    padding: 6px 10px;
}
QListWidget {
    background-color: #ffffff;
    border: 1px solid #cfd9e6;
    border-radius: 6px;
    color: #243041;
}
QGraphicsView {
    border: 1px solid #cdd7e4;
    border-radius: 8px;
    background-color: #f8fafc;
}
QFrame#divider {
    background-color: #d9e2ef;
    max-height: 1px;
    min-height: 1px;
}
QScrollArea {
    background-color: transparent;
    border: none;
}
QScrollArea > QWidget > QWidget {
    background-color: transparent;
}
QScrollBar:vertical {
    background: transparent;
    width: 10px;
    margin: 0;
}
QScrollBar::handle:vertical {
    background: #b8c6d8;
    border-radius: 5px;
    min-height: 24px;
}
QScrollBar::handle:vertical:hover {
    background: #2f80ed;
}
QScrollBar::add-line:vertical, QScrollBar::sub-line:vertical {
    height: 0;
}
QSplitter::handle {
    background-color: #edf2f8;
    border-left: 1px solid #d9e2ef;
    border-right: 1px solid #d9e2ef;
}
QSplitter::handle:hover {
    background-color: #2f80ed;
}
"""


class SettingsPanel(QGroupBox):
    def __init__(self, model, on_change):
        super().__init__("Room Setup")
        self.model = model
        self.on_change = on_change

        form = QFormLayout()
        form.setVerticalSpacing(4)
        form.setHorizontalSpacing(8)
        form.setContentsMargins(0, 0, 0, 0)

        self.width_spin = self._make_spin(0.5, 100.0, model.area_width, 0.5, " m")
        self.depth_spin = self._make_spin(0.5, 100.0, model.area_depth, 0.5, " m")
        self.cell_spin = self._make_spin(0.1, 5.0, model.cell_size, 0.1, " m")
        self.height_spin = self._make_spin(0.5, 6.0, model.wall_height, 0.1, " m")
        self.thickness_spin = self._make_spin(0.005, 1.0, model.wall_thickness, 0.005, " m", decimals=3)
        for spin in (self.width_spin, self.depth_spin, self.cell_spin, self.height_spin, self.thickness_spin):
            spin.setButtonSymbols(QDoubleSpinBox.ButtonSymbols.NoButtons)

        form.addRow(QLabel("Area width"), self.width_spin)
        form.addRow(QLabel("Area depth"), self.depth_spin)
        form.addRow(QLabel("Grid cell size"), self.cell_spin)
        form.addRow(QLabel("Wall height"), self.height_spin)
        form.addRow(QLabel("Wall thickness"), self.thickness_spin)

        self.grid_hint = QLabel()
        self.grid_hint.setObjectName("hint")
        self.grid_hint.setWordWrap(True)

        layout = QVBoxLayout()
        layout.setSpacing(4)
        layout.addLayout(form)
        layout.addWidget(self.grid_hint)
        self.setLayout(layout)

        for spin in (self.width_spin, self.depth_spin, self.cell_spin,
                     self.height_spin, self.thickness_spin):
            spin.valueChanged.connect(self._apply)

        self._apply()

    def _make_spin(self, lo, hi, value, step, suffix, decimals=2):
        s = QDoubleSpinBox()
        s.setRange(lo, hi)
        s.setSingleStep(step)
        s.setDecimals(decimals)
        s.setValue(value)
        s.setSuffix(suffix)
        s.setButtonSymbols(QDoubleSpinBox.ButtonSymbols.NoButtons)
        return s

    def _apply(self):
        self.model.set_settings(
            area_width=self.width_spin.value(),
            area_depth=self.depth_spin.value(),
            cell_size=self.cell_spin.value(),
            wall_height=self.height_spin.value(),
            wall_thickness=self.thickness_spin.value(),
        )
        cs_cm = self.cell_spin.value() * 100.0
        cs_text = f"{cs_cm:g}"
        self.grid_hint.setText(
            f"Grid: {self.model.grid_cols} x {self.model.grid_rows} cells   "
            f"-   each square = {cs_text} x {cs_text} cm\n"
            f"Max footprint: {MAX_AREA_SQFT:g} sq ft ({MAX_AREA_M2:.2f} m²)"
        )
        self.on_change()

        if self.model.area_width != self.width_spin.value() or self.model.area_depth != self.depth_spin.value():
            self.width_spin.blockSignals(True)
            self.depth_spin.blockSignals(True)
            self.width_spin.setValue(self.model.area_width)
            self.depth_spin.setValue(self.model.area_depth)
            self.width_spin.blockSignals(False)
            self.depth_spin.blockSignals(False)


class ToolPalette(QGroupBox):
    def __init__(self, on_mode_change):
        super().__init__("Tools")
        self.on_mode_change = on_mode_change

        layout = QVBoxLayout()
        self.group = QButtonGroup(self)
        self.group.setExclusive(True)

        self.buttons = {}
        specs = [
            (MODE_SELECT, "Select / Move / Resize"),
            (MODE_ROOM, "Add Room  (drag a rectangle)"),
            (MODE_POLY, "Draw Room  (click points)"),
            (MODE_WALL, "Wall  (click shared edge)"),
            (MODE_DOOR, "Door  (click a wall)"),
            (MODE_WINDOW, "Window  (click a wall)"),
        ]
        for mode, label in specs:
            btn = QPushButton(label)
            btn.setCheckable(True)
            btn.clicked.connect(lambda _checked, m=mode: self._select(m))
            self.group.addButton(btn)
            self.buttons[mode] = btn
            layout.addWidget(btn)

        self.buttons[MODE_SELECT].setChecked(True)

        self.setLayout(layout)

    def _select(self, mode):
        self.on_mode_change(mode)


class SelectedRoomPanel(QGroupBox):
    """Numeric width/depth editing for the currently selected rectangular
    room - a precise, always-reliable alternative to dragging the corner
    handles."""

    def __init__(self, model, on_apply):
        super().__init__("Selected Room")
        self.model = model
        self.on_apply = on_apply
        self.room_id = None

        self.width_spin = QDoubleSpinBox()
        self.width_spin.setRange(0.05, 200.0)
        self.width_spin.setDecimals(2)
        self.width_spin.setSuffix(" m")
        self.width_spin.setButtonSymbols(QDoubleSpinBox.ButtonSymbols.NoButtons)
        self.width_spin.setAlignment(Qt.AlignmentFlag.AlignCenter)
        self.depth_spin = QDoubleSpinBox()
        self.depth_spin.setRange(0.05, 200.0)
        self.depth_spin.setDecimals(2)
        self.depth_spin.setSuffix(" m")
        self.depth_spin.setButtonSymbols(QDoubleSpinBox.ButtonSymbols.NoButtons)
        self.depth_spin.setAlignment(Qt.AlignmentFlag.AlignCenter)

        row = QHBoxLayout()
        row.setSpacing(6)
        row.addWidget(QLabel("Width"))
        row.addWidget(self.width_spin)
        row.addWidget(QLabel("Depth"))
        row.addWidget(self.depth_spin)

        self.hint = QLabel("Select a rectangular room to edit its size here.")
        self.hint.setObjectName("hint")
        self.hint.setWordWrap(True)

        layout = QVBoxLayout()
        layout.setSpacing(4)
        layout.addLayout(row)
        layout.addWidget(self.hint)
        self.setLayout(layout)

        self.width_spin.editingFinished.connect(self._apply)
        self.depth_spin.editingFinished.connect(self._apply)
        self.set_room(None)

    def set_room(self, room):
        self.room_id = room.id if room else None
        editable = room is not None and room.is_rect
        self.width_spin.setEnabled(editable)
        self.depth_spin.setEnabled(editable)
        if room is None:
            self.hint.setText("Select a rectangular room to edit its size here.")
        elif not room.is_rect:
            self.hint.setText("Point-drawn rooms can be moved/deleted, but not resized numerically.")
        else:
            gx, gy, gw, gh = room.bbox()
            self.width_spin.blockSignals(True)
            self.depth_spin.blockSignals(True)
            self.width_spin.setValue(gw * self.model.cell_size)
            self.depth_spin.setValue(gh * self.model.cell_size)
            self.width_spin.blockSignals(False)
            self.depth_spin.blockSignals(False)
            self.hint.setText(f"Grid size: {gw} x {gh} cells")

    def _apply(self):
        if self.room_id is None:
            return
        room = self.model.rooms.get(self.room_id)
        if room is None or not room.is_rect:
            return
        gx, gy, _, _ = room.bbox()
        cs = self.model.cell_size
        gw = max(1, round(self.width_spin.value() / cs))
        gh = max(1, round(self.depth_spin.value() / cs))
        ok = self.model.try_set_room_cells(self.room_id, rect_cells(gx, gy, gw, gh))
        if not ok:
            self.hint.setText("That size doesn't fit (overlaps another room or the grid edge).")
        self.on_apply()


class HouseSettingsPanel(QGroupBox):
    def __init__(self, model, on_change):
        super().__init__("Room Setup")
        self.model = model
        self.on_change = on_change
        self._presets = [
            ("Apartment", 10.0, 8.0),
            ("Small House", 12.0, 10.0),
            ("Family House", 15.0, 12.0),
            ("Large House", 18.0, 13.0),
            ("Max House", 19.5, 14.0),
        ]

        self.width_spin = self._make_spin(0.5, 100.0, model.area_width, 0.5, " m")
        self.depth_spin = self._make_spin(0.5, 100.0, model.area_depth, 0.5, " m")
        self.cell_spin = self._make_spin(0.1, 5.0, model.cell_size, 0.1, " m")
        self.height_spin = self._make_spin(0.5, 6.0, model.wall_height, 0.1, " m")
        self.thickness_spin = self._make_spin(0.005, 1.0, model.wall_thickness, 0.005, " m", decimals=3)

        preset_grid = QGridLayout()
        preset_grid.setHorizontalSpacing(6)
        preset_grid.setVerticalSpacing(6)
        preset_grid.setContentsMargins(0, 0, 0, 0)
        preset_grid.setColumnStretch(0, 1)
        preset_grid.setColumnStretch(1, 1)
        for index, (label, width, depth) in enumerate(self._presets):
            btn = QPushButton(label)
            btn.setSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Fixed)
            btn.clicked.connect(lambda _checked=False, w=width, d=depth: self._apply_preset(w, d))
            if index == len(self._presets) - 1:
                preset_grid.addWidget(btn, 2, 0, 1, 2)
            else:
                preset_grid.addWidget(btn, index // 2, index % 2)
        preset_row = QHBoxLayout()
        preset_row.setContentsMargins(0, 0, 0, 0)
        preset_row.addLayout(preset_grid)

        field_grid = QGridLayout()
        field_grid.setHorizontalSpacing(8)
        field_grid.setVerticalSpacing(8)
        field_grid.setContentsMargins(0, 0, 0, 0)
        field_grid.addWidget(self._field_widget("Area width", self.width_spin), 0, 0)
        field_grid.addWidget(self._field_widget("Area depth", self.depth_spin), 0, 1)
        field_grid.addWidget(self._field_widget("Grid cell size", self.cell_spin), 0, 2)
        field_grid.addWidget(self._field_widget("Wall height", self.height_spin), 1, 0)
        field_grid.addWidget(self._field_widget("Wall thickness", self.thickness_spin), 1, 1)
        field_row = QHBoxLayout()
        field_row.setContentsMargins(0, 0, 0, 0)
        field_row.addStretch(1)
        field_row.addLayout(field_grid)
        field_row.addStretch(1)

        self.grid_hint = QLabel()
        self.grid_hint.setObjectName("hint")
        self.grid_hint.setWordWrap(True)

        layout = QVBoxLayout()
        layout.setSpacing(4)
        layout.addWidget(QLabel("Footprint presets"))
        layout.addLayout(preset_row)
        layout.addSpacing(4)
        layout.addLayout(field_row)
        layout.addWidget(self.grid_hint)
        self.setLayout(layout)

        for spin in (self.width_spin, self.depth_spin, self.cell_spin,
                     self.height_spin, self.thickness_spin):
            spin.valueChanged.connect(self._apply)

        self._apply()

    def _make_spin(self, lo, hi, value, step, suffix, decimals=2):
        s = QDoubleSpinBox()
        s.setRange(lo, hi)
        s.setSingleStep(step)
        s.setDecimals(decimals)
        s.setValue(value)
        s.setSuffix(suffix)
        s.setAlignment(Qt.AlignmentFlag.AlignCenter)
        s.setSizePolicy(QSizePolicy.Policy.Fixed, QSizePolicy.Policy.Fixed)
        s.setMaximumWidth(90)
        return s

    def _field_widget(self, title, spin):
        widget = QWidget()
        widget.setSizePolicy(QSizePolicy.Policy.Fixed, QSizePolicy.Policy.Fixed)
        layout = QVBoxLayout(widget)
        layout.setContentsMargins(0, 0, 0, 0)
        layout.setSpacing(3)
        label = QLabel(title)
        label.setObjectName("hint")
        layout.addWidget(label)
        layout.addWidget(spin)
        return widget

    def _apply_preset(self, width, depth):
        self.width_spin.blockSignals(True)
        self.depth_spin.blockSignals(True)
        self.width_spin.setValue(width)
        self.depth_spin.setValue(depth)
        self.width_spin.blockSignals(False)
        self.depth_spin.blockSignals(False)
        self._apply()

    def _hint_text(self):
        cs_cm = self.cell_spin.value() * 100.0
        cs_text = f"{cs_cm:g}"
        area_sqft = (self.model.area_width * self.model.area_depth) / 0.09290304
        total_m2 = sum(len(r.cells) for r in self.model.rooms.values()) * (self.model.cell_size ** 2)
        total_sqft = total_m2 / 0.09290304
        return (
            f"Grid: {self.model.grid_cols} x {self.model.grid_rows} cells   "
            f"-   each square = {cs_text} x {cs_text} cm\n"
            f"Working area: {self.model.area_width:.1f} x {self.model.area_depth:.1f} m"
            f" ({area_sqft:.0f} sq ft)\n"
            f"Total room area: {total_m2:.2f} m^2 ({total_sqft:.0f} sq ft)"
        )

    def refresh_hint(self):
        """Recompute the hint text (in particular the total room area) after
        rooms are added/removed/resized on the canvas, without touching the
        spin box values or re-applying settings."""
        self.grid_hint.setText(self._hint_text())

    def _apply(self):
        self.model.set_settings(
            area_width=self.width_spin.value(),
            area_depth=self.depth_spin.value(),
            cell_size=self.cell_spin.value(),
            wall_height=self.height_spin.value(),
            wall_thickness=self.thickness_spin.value(),
        )
        self.grid_hint.setText(self._hint_text())
        self.on_change()

        if self.model.area_width != self.width_spin.value() or self.model.area_depth != self.depth_spin.value():
            self.width_spin.blockSignals(True)
            self.depth_spin.blockSignals(True)
            self.width_spin.setValue(self.model.area_width)
            self.depth_spin.setValue(self.model.area_depth)
            self.width_spin.blockSignals(False)
            self.depth_spin.blockSignals(False)

    def load_values(self, area_width, area_depth, cell_size, wall_height, wall_thickness):
        """Push externally-loaded settings into the spin boxes and apply them
        to the model in one shot (used by MainWindow.load_last_design)."""
        for spin, value in (
            (self.width_spin, area_width), (self.depth_spin, area_depth),
            (self.cell_spin, cell_size), (self.height_spin, wall_height),
            (self.thickness_spin, wall_thickness),
        ):
            spin.blockSignals(True)
            spin.setValue(value)
            spin.blockSignals(False)
        self._apply()


class HouseToolPalette(QGroupBox):
    def __init__(self, on_mode_change):
        super().__init__("Tools")
        self.on_mode_change = on_mode_change

        layout = QGridLayout()
        layout.setHorizontalSpacing(6)
        layout.setVerticalSpacing(6)
        layout.setContentsMargins(0, 0, 0, 0)
        layout.setColumnStretch(0, 1)
        layout.setColumnStretch(1, 1)
        self.group = QButtonGroup(self)
        self.group.setExclusive(True)

        self.buttons = {}
        specs = [
            (MODE_SELECT, "Select / Move\n/ Resize"),
            (MODE_ROOM, "Add Room\n(drag a rectangle)"),
            (MODE_POLY, "Draw Room\n(click points)"),
            (MODE_WALL, "Wall\n(click shared edge)"),
            (MODE_DOOR, "Door\n(click a wall)"),
            (MODE_WINDOW, "Window\n(click a wall)"),
        ]
        for index, (mode, label) in enumerate(specs):
            btn = QPushButton(label)
            btn.setCheckable(True)
            btn.setSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Fixed)
            btn.clicked.connect(lambda _checked, m=mode: self._select(m))
            self.group.addButton(btn)
            self.buttons[mode] = btn
            layout.addWidget(btn, index // 2, index % 2)

        self.buttons[MODE_SELECT].setChecked(True)

        row = QHBoxLayout()
        row.setContentsMargins(0, 0, 0, 0)
        row.addLayout(layout)
        self.setLayout(row)

    def _select(self, mode):
        self.on_mode_change(mode)

    def clear_checked(self):
        self.group.setExclusive(False)
        for b in self.buttons.values():
            b.setChecked(False)
        self.group.setExclusive(True)


class MainWindow(QMainWindow):
    def __init__(self):
        super().__init__()
        self.setWindowTitle("Room Designer -> GLB")
        self.resize(1320, 840)

        self.model = DesignModel()
        self.scene = DesignScene(self.model)
        self.view = DesignView(self.model, self.scene)
        self.room_items = {}

        # Session persistence: every edit is autosaved here so the design
        # survives closing the app, without requiring an explicit "Save"
        # step. Loading it back is still a deliberate action (the Load
        # button below), not automatic on startup, so opening the app
        # always starts from a blank canvas unless you ask for last time's
        # design back.
        self.design_autosave_path = os.path.join(PROJECT_ROOT, "room_design.json")

        central = QWidget()
        root = QHBoxLayout(central)
        root.setContentsMargins(14, 14, 14, 14)
        root.setSpacing(0)

        side = QVBoxLayout()
        side.setSpacing(10)

        self.room_list_box = QGroupBox("Rooms")
        rl_layout = QVBoxLayout()
        self.room_list = QListWidget()
        self.room_list.setMinimumHeight(140)
        self.room_list.itemClicked.connect(self.on_room_list_clicked)
        rl_layout.addWidget(self.room_list)
        self.delete_room_btn = QPushButton("Remove selected")
        self.delete_room_btn.setObjectName("deleteRoomBtn")
        self.delete_room_btn.clicked.connect(self.delete_selected_room)
        self.delete_room_btn.setToolTip("Remove the currently selected room from the plan.")
        rl_layout.addWidget(self.delete_room_btn)
        self.room_list_box.setLayout(rl_layout)

        divider = QFrame()
        divider.setObjectName("divider")

        self.load_design_btn = QPushButton("Load Last Design")
        self.load_design_btn.setObjectName("loadBtn")
        self.load_design_btn.setToolTip(
            "Restore the design as it was last time you edited it -- every "
            "change is autosaved, this just brings it back onto the canvas."
        )
        self.load_design_btn.clicked.connect(self.load_last_design)

        self.import_glb_btn = QPushButton("Import from GLB")
        self.import_glb_btn.setObjectName("loadBtn")
        self.import_glb_btn.setToolTip(
            "Reconstruct a design from a .glb built by this app (e.g. "
            "room.glb). Room boundaries, walls, doors and windows come back "
            "exact; custom room names don't (they're not stored in the "
            "GLB), so rooms come back as \"Room 1\", \"Room 2\", etc."
        )
        self.import_glb_btn.clicked.connect(self.import_from_glb)

        self.build_btn = QPushButton("Build GLB")
        self.build_btn.setObjectName("buildBtn")
        self.build_btn.clicked.connect(self.build_glb)

        self.status_label = QLabel("")
        self.status_label.setObjectName("hint")
        self.status_label.setWordWrap(True)

        # Built last: SettingsPanel fires on_change (which touches room_list,
        # status_label, view) during its own __init__, so everything it can
        # reach must already exist.
        self.settings_panel = HouseSettingsPanel(self.model, self.on_settings_changed)
        self.tool_palette = HouseToolPalette(self.on_mode_changed)

        side.addWidget(self.settings_panel)
        side.addWidget(self.tool_palette)
        side.addWidget(self.room_list_box)
        side.addWidget(divider)
        side.addWidget(self.load_design_btn)
        side.addWidget(self.import_glb_btn)
        side.addWidget(self.build_btn)
        side.addWidget(self.status_label)

        side_container = QWidget()
        side_container.setLayout(side)

        # The sidebar has no horizontal scrollbar, so its floor width must be
        # at least the content's real minimum or the widest row (the 2-column
        # tool/preset grids, or the 3-column settings row) gets silently
        # clipped instead of reflowing. Measure it instead of guessing a
        # number that will go stale the moment a label changes.
        content_min_width = side_container.minimumSizeHint().width()

        # Cap the container to its own natural width so QScrollArea never
        # stretches it wider than its content just because the splitter pane
        # (or the scrollbar gutter) happens to be a bit wider - otherwise the
        # content sits pinned to the left with dead space on the right.
        side_container.setMaximumWidth(content_min_width)

        side_scroll = QScrollArea()
        side_scroll.setWidget(side_container)
        side_scroll.setWidgetResizable(True)
        side_scroll.setAlignment(Qt.AlignmentFlag.AlignHCenter | Qt.AlignmentFlag.AlignTop)
        side_scroll.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        side_scroll.setVerticalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAsNeeded)
        # +18px covers the vertical scrollbar's own width so it never eats
        # into the content area at the floor width.
        side_scroll.setMinimumWidth(content_min_width + 18)
        side_scroll.setMaximumWidth(700)

        canvas_container = QWidget()
        canvas_layout = QVBoxLayout(canvas_container)
        canvas_layout.setContentsMargins(0, 0, 0, 0)
        canvas_layout.setSpacing(8)

        zoom_bar = QHBoxLayout()
        zoom_bar.setSpacing(6)
        self.undo_btn = QPushButton("Undo")
        self.undo_btn.setObjectName("zoomBtn")
        self.undo_btn.setToolTip("Undo the last room/wall/door/window edit (Ctrl+Z)")
        self.undo_btn.setEnabled(False)
        self.undo_btn.clicked.connect(self.on_undo)
        zoom_out_btn = QPushButton("-")
        zoom_out_btn.setObjectName("zoomBtn")
        zoom_out_btn.setFixedWidth(36)
        zoom_out_btn.clicked.connect(self.view.zoom_out)
        fit_btn = QPushButton("Fit")
        fit_btn.setObjectName("zoomBtn")
        fit_btn.clicked.connect(self.view.fit_grid)
        zoom_in_btn = QPushButton("+")
        zoom_in_btn.setObjectName("zoomBtn")
        zoom_in_btn.setFixedWidth(36)
        zoom_in_btn.clicked.connect(self.view.zoom_in)
        zoom_hint = QLabel("Scroll to zoom - middle-drag to pan")
        zoom_hint.setObjectName("hint")
        zoom_bar.addWidget(self.undo_btn)
        zoom_bar.addWidget(zoom_out_btn)
        zoom_bar.addWidget(fit_btn)
        zoom_bar.addWidget(zoom_in_btn)
        zoom_bar.addWidget(zoom_hint)
        zoom_bar.addStretch(1)

        undo_shortcut = QShortcut(QKeySequence.StandardKey.Undo, self)
        undo_shortcut.activated.connect(self.on_undo)

        canvas_layout.addLayout(zoom_bar)
        canvas_layout.addWidget(self.view, stretch=1)

        splitter = QSplitter(Qt.Orientation.Horizontal)
        splitter.setHandleWidth(10)
        splitter.addWidget(side_scroll)
        splitter.addWidget(canvas_container)
        splitter.setStretchFactor(0, 0)
        splitter.setStretchFactor(1, 1)
        # Default the sidebar to exactly its measured content width instead
        # of a wider guessed number - otherwise the group boxes render wider
        # than the (now content-hugging) buttons inside them, leaving a dead
        # strip of blank space on the right.
        sidebar_default_width = content_min_width + 18
        splitter.setSizes([sidebar_default_width, 1320 - sidebar_default_width])

        root.addWidget(splitter)

        self.setCentralWidget(central)

        self.scene.selectionChanged.connect(self.on_selection_changed)
        self.view.room_created.connect(self.on_room_created)
        self.view.edge_run_activated.connect(self.on_edge_run_activated)
        self.view.status_message.connect(self.status_label.setText)

    # -- model <-> scene sync --------------------------------------------

    def on_settings_changed(self):
        self.view.update_scene_rect()
        for room_id, item in list(self.room_items.items()):
            if room_id not in self.model.rooms:
                self.scene.removeItem(item)
                del self.room_items[room_id]
            else:
                item.sync_from_model()
        self.scene.refresh_edge_labels()
        self.scene.update()
        self.refresh_room_list()
        self.on_selection_changed()
        self._autosave_design()

    def on_room_created(self, room_id):
        item = RoomItem(self.model, room_id, self.on_room_changed, self.delete_room)
        self.room_items[room_id] = item
        self.scene.addItem(item)
        self.tool_palette.buttons[MODE_SELECT].setChecked(True)
        self.on_mode_changed(MODE_SELECT)
        self.scene.refresh_edge_labels()
        self.refresh_room_list()
        self.settings_panel.refresh_hint()
        self._refresh_undo_state()
        self.status_label.setText("")
        item.setSelected(True)
        self._autosave_design()

    def on_room_changed(self):
        for item in self.room_items.values():
            item.sync_from_model()
        self.scene.refresh_edge_labels()
        self.scene.update()
        self.refresh_room_list()
        self.settings_panel.refresh_hint()
        self._refresh_undo_state()
        self.on_selection_changed()
        self._autosave_design()

    def on_edge_run_activated(self, edges):
        if not edges:
            return
        mode = self.view.mode
        start = edges[0]
        if mode == MODE_WALL:
            add = start not in self.model.walls
            self.model.paint_walls(edges, add)
        elif mode in (MODE_DOOR, MODE_WINDOW):
            opening_type = "door" if mode == MODE_DOOR else "window"
            add = self.model.openings.get(start) != opening_type
            self.model.paint_openings(edges, opening_type, add)
        self.scene.refresh_edge_labels()
        self.scene.update()
        self._refresh_undo_state()
        self._autosave_design()

    def on_undo(self):
        if not self.model.undo():
            return
        for item in list(self.room_items.values()):
            self.scene.removeItem(item)
        self.room_items.clear()
        for room_id in self.model.rooms:
            item = RoomItem(self.model, room_id, self.on_room_changed, self.delete_room)
            self.room_items[room_id] = item
            self.scene.addItem(item)
        self.scene.refresh_edge_labels()
        self.scene.update()
        self.refresh_room_list()
        self.settings_panel.refresh_hint()
        self.on_selection_changed()
        self._refresh_undo_state()
        self._autosave_design()

    def _refresh_undo_state(self):
        self.undo_btn.setEnabled(self.model.can_undo())

    def on_mode_changed(self, mode):
        self.view.set_mode(mode)
        if mode != MODE_POLY:
            self.status_label.setText("")

    def on_selection_changed(self):
        selected_items = [item for item in self.scene.selectedItems() if isinstance(item, RoomItem)]
        selected_ids = {item.room_id for item in selected_items}
        for i in range(self.room_list.count()):
            list_item = self.room_list.item(i)
            list_item.setSelected(list_item.data(Qt.ItemDataRole.UserRole) in selected_ids)

    def refresh_room_list(self):
        self.room_list.blockSignals(True)
        self.room_list.clear()
        for room in self.model.rooms.values():
            gx, gy, gw, gh = room.bbox()
            area = len(room.cells) * (self.model.cell_size ** 2)
            shape_tag = "" if room.is_rect else " (freeform)"
            item = QListWidgetItem(f"{room.name}{shape_tag}  -  {area:.2f} m^2")
            item.setData(Qt.ItemDataRole.UserRole, room.id)
            self.room_list.addItem(item)
        self.room_list.blockSignals(False)

    def on_room_list_clicked(self, list_item):
        room_id = list_item.data(Qt.ItemDataRole.UserRole)
        self.scene.clearSelection()
        item = self.room_items.get(room_id)
        if item:
            item.setSelected(True)

    def delete_selected_room(self):
        selected = [item for item in self.scene.selectedItems() if isinstance(item, RoomItem)]
        for item in selected:
            self.delete_room(item.room_id)

    def delete_room(self, room_id):
        self.model.remove_room(room_id)
        item = self.room_items.pop(room_id, None)
        if item:
            self.scene.removeItem(item)
        self.scene.refresh_edge_labels()
        self.scene.update()
        self.refresh_room_list()
        self.settings_panel.refresh_hint()
        self._refresh_undo_state()
        self.on_selection_changed()
        self._autosave_design()

    # -- session persistence -------------------------------------------------
    # Every mutating handler above calls _autosave_design() at the end, so
    # the design is never more than one edit stale on disk -- no explicit
    # "Save" action needed. Bringing it back is still a deliberate choice
    # (the Load Last Design button), the app always opens to a blank
    # canvas otherwise.

    def _autosave_design(self):
        try:
            with open(self.design_autosave_path, "w", encoding="utf-8") as f:
                json.dump(self.model.to_design_dict(), f, indent=2)
        except OSError as exc:
            # Non-fatal: the in-memory design is still intact either way,
            # this only affects whether it survives closing the app.
            self.status_label.setText(f"Autosave failed: {exc}")

    def load_last_design(self):
        if not os.path.exists(self.design_autosave_path):
            QMessageBox.information(
                self, "Load Last Design",
                "No saved design found yet -- it's created automatically "
                "as soon as you start drawing."
            )
            return
        try:
            with open(self.design_autosave_path, "r", encoding="utf-8") as f:
                data = json.load(f)
        except (OSError, json.JSONDecodeError) as exc:
            QMessageBox.critical(self, "Load failed", str(exc))
            return

        self._apply_design_dict(data, success_message="Loaded last saved design.")

    def import_from_glb(self):
        default_path = self.design_autosave_path.replace("room_design.json", "room.glb")
        path, _ = QFileDialog.getOpenFileName(
            self, "Import Room from GLB", default_path, "GLB files (*.glb)"
        )
        if not path:
            return
        try:
            data = glb_to_design.reconstruct_design_from_glb(path)
        except Exception as exc:
            QMessageBox.critical(self, "Import failed", str(exc))
            return

        self._apply_design_dict(
            data,
            success_message=(
                f"Imported from {os.path.basename(path)}. Room names couldn't be "
                "recovered from the GLB (they're not stored in it), so rooms are "
                "labeled generically -- boundaries and walls/doors/windows are exact."
            ),
        )

    def _apply_design_dict(self, data, success_message):
        """Shared by load_last_design() and import_from_glb(): replaces the
        current design with `data` (a dict shaped like
        DesignModel.to_design_dict()) and refreshes every part of the UI
        that depends on it."""
        skipped = self.model.load_design_dict(data)

        for item in list(self.room_items.values()):
            self.scene.removeItem(item)
        self.room_items.clear()
        for room_id in self.model.rooms:
            item = RoomItem(self.model, room_id, self.on_room_changed, self.delete_room)
            self.room_items[room_id] = item
            self.scene.addItem(item)

        self.settings_panel.load_values(
            area_width=self.model.area_width,
            area_depth=self.model.area_depth,
            cell_size=self.model.cell_size,
            wall_height=self.model.wall_height,
            wall_thickness=self.model.wall_thickness,
        )
        self.view.update_scene_rect()
        self.scene.refresh_edge_labels()
        self.scene.update()
        self.refresh_room_list()
        self.settings_panel.refresh_hint()
        self._refresh_undo_state()
        self.view.fit_grid()

        msg = success_message
        if skipped:
            msg += f" (skipped {len(skipped)} room(s) that no longer fit: {', '.join(skipped)})"
        self.status_label.setText(msg)
        self._autosave_design()

    # -- export -------------------------------------------------------------

    def build_glb(self):
        if not self.model.rooms:
            QMessageBox.warning(self, "No rooms", "Add at least one room before building.")
            return
        # Always auto-saves straight to room.glb at the project root, no
        # save dialog -- that fixed location is where the Godot viewer
        # expects it (see ROOM_GLB_PATH in godot_app/scripts/main.gd), so
        # there's nothing for the user to choose or confirm.
        path = os.path.join(PROJECT_ROOT, "room.glb")
        try:
            layout = self.model.to_layout_dict()
            scene = build_room_glb.build(layout)
            scene.export(path)
        except Exception as exc:
            QMessageBox.critical(self, "Export failed", str(exc))
            return
        self.status_label.setText(f"Exported: {path}")
        QMessageBox.information(self, "Build GLB", f"Exported successfully:\n{path}")


def main():
    app = QApplication(sys.argv)
    app.setStyleSheet(STYLESHEET)
    win = MainWindow()
    win.show()
    sys.exit(app.exec())


if __name__ == "__main__":
    main()
