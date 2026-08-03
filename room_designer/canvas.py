"""Canvas: grid-snapped QGraphicsView/Scene for drawing rooms, walls,
doors and windows.

Design choice: scene coordinates are grid *cells* (1 scene unit = 1 cell),
not pixels. QGraphicsView's own transform handles the pixel scale, and is
kept in sync with the widget size via fitInView on every resize. This means
none of the interactive code below ever has to compute a "pixels per cell"
constant, which is what caused the float/int and fixed-size-canvas bugs in
an earlier attempt.

Rooms are rendered as QGraphicsPathItems built from their own boundary
edges (rather than QGraphicsRectItem), so both rectangle rooms and
freeform polygon rooms share one rendering path. Dragging and resizing are
handled manually (mouse deltas -> candidate cell sets -> model validation)
instead of relying on Qt's built-in ItemIsMovable translation, since that
doesn't generalize to arbitrary cell shapes.
"""

import math

from PyQt6.QtCore import Qt, QRectF, QPointF, pyqtSignal
from PyQt6.QtGui import QColor, QPen, QBrush, QPainter, QFont, QPainterPath, QPolygonF
from PyQt6.QtWidgets import (
    QGraphicsView, QGraphicsScene, QGraphicsRectItem, QGraphicsItem,
    QGraphicsSimpleTextItem, QGraphicsEllipseItem, QGraphicsPathItem,
)

GRID_BG_COLOR = QColor(248, 250, 252)
GRID_MINOR_COLOR = QColor(147, 163, 184, 36)
GRID_MAJOR_COLOR = QColor(97, 118, 149, 110)
ROOM_FILL = QColor(47, 128, 237, 55)
ROOM_FILL_SELECTED = QColor(47, 128, 237, 105)
ROOM_BORDER = QColor(47, 128, 237)
ROOM_BORDER_SELECTED = QColor(32, 41, 58)
WALL_COLOR = QColor(196, 130, 60)  # warm brown - clearly distinct from the room border's blue
WALL_HOVER_COLOR = QColor(255, 40, 200)  # vivid magenta - deliberately unlike wall/door/window colors so a drag is unmistakable
DOOR_COLOR = QColor(87, 186, 116)
WINDOW_COLOR = QColor(39, 171, 176)  # teal - clearly distinct but still soft on a light canvas
HANDLE_COLOR = QColor(255, 255, 255)
DELETE_BG = QColor(228, 86, 86)
POLY_PREVIEW_COLOR = QColor(255, 182, 72)
EDGE_PREVIEW_COLOR = QColor(47, 128, 237, 160)
EDGE_PREVIEW_GLOW = QColor(47, 128, 237, 75)

HANDLE_SIZE = 0.32   # in grid units
EDGE_HANDLE_THICKNESS = 0.26  # in grid units, how wide the grabbable strip along a wall is
EDGE_HIT_MARGIN = 0.16  # in grid units, how close a click must be to an edge
POLY_CLOSE_MARGIN = 0.4  # how close to the start vertex counts as "close the shape"
MIN_MINOR_PIXEL_SPACING = 4.0  # below this, minor grid lines are skipped to avoid a solid white blur

MODE_SELECT = "select"
MODE_ROOM = "room"
MODE_POLY = "poly"
MODE_WALL = "wall"
MODE_DOOR = "door"
MODE_WINDOW = "window"


def build_room_path(model, room):
    """Build a QPainterPath for a room from its own boundary edges, by
    stitching the (unordered) boundary line segments into closed loops."""
    edges = model.room_outline_edges(room.id)
    segments = []
    for (x, y, direction) in edges:
        p0, p1 = DesignScene._edge_points(x, y, direction)
        segments.append(((p0.x(), p0.y()), (p1.x(), p1.y())))

    adj = {}
    for a, b in segments:
        adj.setdefault(a, []).append(b)
        adj.setdefault(b, []).append(a)

    used = set()
    loops = []
    for a, b in segments:
        if (a, b) in used or (b, a) in used:
            continue
        loop = [a]
        prev, cur = a, b
        used.add((prev, cur))
        used.add((cur, prev))
        loop.append(cur)
        guard = 0
        while cur != loop[0] and guard < 10000:
            guard += 1
            nxt = None
            for n in adj.get(cur, []):
                if (cur, n) not in used:
                    nxt = n
                    break
            if nxt is None:
                break
            used.add((cur, nxt))
            used.add((nxt, cur))
            loop.append(nxt)
            cur = nxt
        loops.append(loop)

    path = QPainterPath()
    path.setFillRule(Qt.FillRule.OddEvenFill)
    for loop in loops:
        if len(loop) < 3:
            continue
        path.moveTo(*loop[0])
        for pt in loop[1:]:
            path.lineTo(*pt)
        path.closeSubpath()
    return path


def rasterize_polygon(points):
    """Return the set of grid cells whose center lies inside the polygon
    defined by `points` (list of (x, y) grid-vertex tuples)."""
    if len(points) < 3:
        return set()
    xs = [p[0] for p in points]
    ys = [p[1] for p in points]
    x0, x1 = int(math.floor(min(xs))), int(math.ceil(max(xs)))
    y0, y1 = int(math.floor(min(ys))), int(math.ceil(max(ys)))

    cells = set()
    n = len(points)
    for gy in range(y0, y1):
        cy = gy + 0.5
        for gx in range(x0, x1):
            cx = gx + 0.5
            inside = False
            j = n - 1
            for i in range(n):
                xi, yi = points[i]
                xj, yj = points[j]
                if (yi > cy) != (yj > cy):
                    x_at = (xj - xi) * (cy - yi) / (yj - yi) + xi
                    if cx < x_at:
                        inside = not inside
                j = i
            if inside:
                cells.add((gx, gy))
    return cells


class DeleteButtonItem(QGraphicsEllipseItem):
    def __init__(self, room_item):
        super().__init__(-HANDLE_SIZE * 0.55, -HANDLE_SIZE * 0.55,
                          HANDLE_SIZE * 1.1, HANDLE_SIZE * 1.1)
        self.room_item = room_item
        self.setBrush(QBrush(DELETE_BG))
        self.setPen(QPen(QColor(255, 255, 255), 0.03))
        self.setZValue(20)
        self.setCursor(Qt.CursorShape.PointingHandCursor)
        self.setAcceptedMouseButtons(Qt.MouseButton.LeftButton)

    def paint(self, painter, option, widget=None):
        super().paint(painter, option, widget)
        painter.setPen(QPen(QColor(255, 255, 255), 0.045))
        r = HANDLE_SIZE * 0.28
        painter.drawLine(QPointF(-r, -r), QPointF(r, r))
        painter.drawLine(QPointF(-r, r), QPointF(r, -r))

    def mousePressEvent(self, event):
        event.accept()
        self.room_item.request_delete()


class ResizeHandleItem(QGraphicsRectItem):
    """A small square handle at one corner of a rectangular room, in scene
    (grid) units."""

    def __init__(self, room_item, corner):
        super().__init__(-HANDLE_SIZE / 2, -HANDLE_SIZE / 2, HANDLE_SIZE, HANDLE_SIZE)
        self.room_item = room_item
        self.corner = corner  # 'tl','tr','bl','br'
        self.setBrush(QBrush(HANDLE_COLOR))
        self.setPen(QPen(QColor(30, 30, 30), 0.04))
        self.setZValue(21)
        self.setFlag(QGraphicsItem.GraphicsItemFlag.ItemIsMovable, False)
        self.setAcceptHoverEvents(True)
        cursors = {
            "tl": Qt.CursorShape.SizeFDiagCursor,
            "br": Qt.CursorShape.SizeFDiagCursor,
            "tr": Qt.CursorShape.SizeBDiagCursor,
            "bl": Qt.CursorShape.SizeBDiagCursor,
        }
        self.setCursor(cursors[corner])
        self._dragging = False

    def mousePressEvent(self, event):
        self._dragging = True
        event.accept()

    def mouseMoveEvent(self, event):
        if not self._dragging:
            return
        self.room_item.resize_from_handle(self.corner, event.scenePos())
        event.accept()

    def mouseReleaseEvent(self, event):
        self._dragging = False
        self.room_item.commit_resize()
        event.accept()


class EdgeHandleItem(QGraphicsRectItem):
    """An invisible strip running the full length of one side of a
    rectangular room's own outline, so dragging directly on that wall
    extends/shrinks just that side (single-axis resize), the way dragging a
    room divider works in the SmartThings map editor."""

    def __init__(self, room_item, side):
        super().__init__()
        self.room_item = room_item
        self.side = side  # 'l', 'r', 't', 'b'
        self.setPen(QPen(Qt.PenStyle.NoPen))
        self.setBrush(QBrush(Qt.GlobalColor.transparent))
        self.setZValue(19)
        self.setFlag(QGraphicsItem.GraphicsItemFlag.ItemIsMovable, False)
        self.setAcceptHoverEvents(True)
        cursor = Qt.CursorShape.SizeHorCursor if side in ("l", "r") else Qt.CursorShape.SizeVerCursor
        self.setCursor(cursor)
        self._dragging = False

    def mousePressEvent(self, event):
        self._dragging = True
        event.accept()

    def mouseMoveEvent(self, event):
        if not self._dragging:
            return
        self.room_item.resize_from_handle(self.side, event.scenePos())
        event.accept()

    def mouseReleaseEvent(self, event):
        self._dragging = False
        self.room_item.commit_resize()
        event.accept()


class RoomItem(QGraphicsPathItem):
    def __init__(self, model, room_id, on_change, on_delete):
        super().__init__()
        self.model = model
        self.room_id = room_id
        self.on_change = on_change
        self.on_delete = on_delete

        self.setFlag(QGraphicsItem.GraphicsItemFlag.ItemIsSelectable, True)
        self.setAcceptHoverEvents(True)
        self.setZValue(5)
        self.setCursor(Qt.CursorShape.SizeAllCursor)

        self.label = QGraphicsSimpleTextItem(self)
        self.label.setBrush(QBrush(QColor(34, 49, 69)))
        # Screen-space text: stays a fixed, readable pixel size regardless of
        # canvas zoom, instead of being scaled (and at extreme zoom, mangled
        # by DirectWrite) along with the room geometry.
        self.label.setFlag(QGraphicsItem.GraphicsItemFlag.ItemIgnoresTransformations, True)
        label_font = QFont()
        label_font.setPointSize(9)
        self.label.setFont(label_font)

        self.handles = {c: ResizeHandleItem(self, c) for c in ("tl", "tr", "bl", "br")}
        for h in self.handles.values():
            h.setParentItem(self)
            h.hide()
        self.edge_handles = {s: EdgeHandleItem(self, s) for s in ("l", "r", "t", "b")}
        for h in self.edge_handles.values():
            h.setParentItem(self)
            h.hide()
        self.delete_btn = DeleteButtonItem(self)
        self.delete_btn.setParentItem(self)
        self.delete_btn.hide()

        self._drag_active = False
        self._drag_anchor = None
        self._drag_start_cells = None
        self._resize_start_bbox = None
        self._resize_start_cells = None
        self._pending_cells = None

        self.sync_from_model()

    def room(self):
        return self.model.rooms.get(self.room_id)

    def sync_from_model(self):
        room = self.room()
        if room is None:
            return
        self.setPath(build_room_path(self.model, room))
        gx, gy, gw, gh = room.bbox()
        cs = self.model.cell_size
        area = len(room.cells) * (cs ** 2)
        if room.is_rect:
            self.label.setText(f"{room.name}\n{gw * cs:.2f} x {gh * cs:.2f} m\n{area:.2f} m^2")
        else:
            self.label.setText(f"{room.name}\n{area:.2f} m^2")
        self.label.setPos(gx + 0.1, gy + 0.1)
        self._position_chrome(gx, gy, gw, gh)

    def _position_chrome(self, gx, gy, gw, gh):
        room = self.room()
        show_handles = self.isSelected()
        for h in self.handles.values():
            h.setVisible(show_handles and room.is_rect)
        self.handles["tl"].setPos(gx, gy)
        self.handles["tr"].setPos(gx + gw, gy)
        self.handles["bl"].setPos(gx, gy + gh)
        self.handles["br"].setPos(gx + gw, gy + gh)

        t = EDGE_HANDLE_THICKNESS / 2
        for h in self.edge_handles.values():
            h.setVisible(show_handles)
        self.edge_handles["t"].setRect(gx, gy - t, gw, EDGE_HANDLE_THICKNESS)
        self.edge_handles["b"].setRect(gx, gy + gh - t, gw, EDGE_HANDLE_THICKNESS)
        self.edge_handles["l"].setRect(gx - t, gy, EDGE_HANDLE_THICKNESS, gh)
        self.edge_handles["r"].setRect(gx + gw - t, gy, EDGE_HANDLE_THICKNESS, gh)

        self.delete_btn.setPos(gx + gw + 0.05, gy - 0.15)
        self.delete_btn.setVisible(self.isSelected())

    def paint(self, painter, option, widget=None):
        selected = self.isSelected()
        painter.setRenderHint(QPainter.RenderHint.Antialiasing, True)
        painter.setBrush(QBrush(ROOM_FILL_SELECTED if selected else ROOM_FILL))
        painter.setPen(QPen(ROOM_BORDER_SELECTED if selected else ROOM_BORDER, 0.05))
        painter.drawPath(self.path())

    def itemChange(self, change, value):
        if change == QGraphicsItem.GraphicsItemChange.ItemSelectedChange:
            room = self.room()
            if room:
                gx, gy, gw, gh = room.bbox()
                selected = bool(value)
                for h in self.handles.values():
                    h.setVisible(selected and room.is_rect)
                for h in self.edge_handles.values():
                    h.setVisible(selected and room.is_rect)
                self.delete_btn.setVisible(selected)
        return super().itemChange(change, value)

    # -- whole-room drag ---------------------------------------------------

    def mousePressEvent(self, event):
        if event.button() != Qt.MouseButton.LeftButton:
            event.ignore()
            return
        self.scene().clearSelection()
        self.setSelected(True)
        room = self.room()
        self._drag_active = True
        self._drag_anchor = event.scenePos()
        self._drag_start_cells = set(room.cells)
        event.accept()

    def mouseMoveEvent(self, event):
        if not self._drag_active:
            return
        dx = int(round(event.scenePos().x() - self._drag_anchor.x()))
        dy = int(round(event.scenePos().y() - self._drag_anchor.y()))
        if dx == 0 and dy == 0:
            return
        candidate = {(x + dx, y + dy) for (x, y) in self._drag_start_cells}
        if self.model.in_bounds(candidate) and self.model.cells_free(candidate, ignore_id=self.room_id):
            self._pending_cells = candidate
            self._preview_render(candidate)
        event.accept()

    def _preview_render(self, cells):
        room = self.room()
        real_cells = room.cells
        room.cells = cells
        self.setPath(build_room_path(self.model, room))
        gx, gy, gw, gh = room.bbox()
        self.label.setPos(gx + 0.1, gy + 0.1)
        self._position_chrome(gx, gy, gw, gh)
        room.cells = real_cells

    def mouseReleaseEvent(self, event):
        if not self._drag_active:
            return
        self._drag_active = False
        if self._pending_cells is not None:
            self.model.try_set_room_cells(self.room_id, self._pending_cells)
            self._pending_cells = None
        self.sync_from_model()
        self.on_change()
        event.accept()

    # -- corner resize (rectangle rooms only) -------------------------------

    def resize_from_handle(self, corner, scene_pos):
        room = self.room()
        if room is None:
            return
        if self._resize_start_bbox is None:
            self._resize_start_bbox = room.bbox()
            self._resize_start_cells = set(room.cells)
        gx0, gy0, gw0, gh0 = self._resize_start_bbox
        sx, sy = int(round(scene_pos.x())), int(round(scene_pos.y()))

        left, top = gx0, gy0
        right, bottom = gx0 + gw0, gy0 + gh0

        if "l" in corner:
            left = min(sx, right - 1)
        if "r" in corner:
            right = max(sx, left + 1)
        if "t" in corner:
            top = min(sy, bottom - 1)
        if "b" in corner:
            bottom = max(sy, top + 1)

        new_gx, new_gy = left, top
        new_gw, new_gh = right - left, bottom - top

        from model import rect_cells
        candidate = rect_cells(new_gx, new_gy, new_gw, new_gh)
        if self.model.in_bounds(candidate) and self.model.cells_free(candidate, ignore_id=self.room_id):
            self._pending_cells = candidate
            self._preview_render(candidate)

    def commit_resize(self):
        self._resize_start_bbox = None
        self._resize_start_cells = None
        if self._pending_cells is not None:
            self.model.try_set_room_cells(self.room_id, self._pending_cells)
            self._pending_cells = None
        self.sync_from_model()
        self.on_change()

    def request_delete(self):
        self.on_delete(self.room_id)


class DesignScene(QGraphicsScene):
    def __init__(self, model):
        super().__init__()
        self.model = model
        self.hover_edges = set()
        self.setBackgroundBrush(QBrush(GRID_BG_COLOR))
        self._edge_labels = []

    def refresh_edge_labels(self):
        """(Re)build small length labels for every contiguous run of plain
        wall / door / window edges - the wall/door/window equivalent of the
        room's own dimension label. Called whenever walls, openings, rooms,
        or grid settings change."""
        for item in self._edge_labels:
            self.removeItem(item)
        self._edge_labels = []

        cs = self.model.cell_size
        by_key = {}
        for (x, y, direction) in self.model.wall_edges():
            kind = self.model.openings.get((x, y, direction))
            if direction == "S":
                by_key.setdefault(("S", y, kind), []).append(x)
            else:
                by_key.setdefault(("E", x, kind), []).append(y)

        label_colors = {None: WALL_COLOR, "door": DOOR_COLOR, "window": WINDOW_COLOR}

        for (direction, line_coord, kind), coords in by_key.items():
            coords = sorted(coords)
            run_start = prev = coords[0]
            for c in list(coords[1:]) + [None]:
                if c is not None and c == prev + 1:
                    prev = c
                    continue
                length = (prev - run_start + 1) * cs
                if direction == "S":
                    mid_x, mid_y = (run_start + prev + 1) / 2.0, line_coord + 1 + 0.12
                else:
                    mid_x, mid_y = line_coord + 1 + 0.12, (run_start + prev + 1) / 2.0
                item = QGraphicsSimpleTextItem(f"{length:.2f} m")
                item.setFlag(QGraphicsItem.GraphicsItemFlag.ItemIgnoresTransformations, True)
                f = QFont()
                f.setPointSize(8)
                item.setFont(f)
                item.setBrush(QBrush(label_colors.get(kind, WALL_COLOR)))
                item.setZValue(15)
                item.setPos(mid_x, mid_y)
                self.addItem(item)
                self._edge_labels.append(item)
                if c is not None:
                    run_start = prev = c

    def drawBackground(self, painter, rect):
        painter.fillRect(rect, GRID_BG_COLOR)
        cols, rows = self.model.grid_cols, self.model.grid_rows

        t = painter.worldTransform()
        px_per_unit = math.hypot(t.m11(), t.m12())
        major_step = max(1, round(1.0 / self.model.cell_size))

        if px_per_unit >= MIN_MINOR_PIXEL_SPACING:
            pen = QPen(GRID_MINOR_COLOR, 0)
            painter.setPen(pen)
            for x in range(cols + 1):
                if x % major_step != 0:
                    painter.drawLine(QPointF(x, 0), QPointF(x, rows))
            for y in range(rows + 1):
                if y % major_step != 0:
                    painter.drawLine(QPointF(0, y), QPointF(cols, y))

        pen = QPen(GRID_MAJOR_COLOR, 0)
        painter.setPen(pen)
        for x in range(0, cols + 1, major_step):
            painter.drawLine(QPointF(x, 0), QPointF(x, rows))
        for y in range(0, rows + 1, major_step):
            painter.drawLine(QPointF(0, y), QPointF(cols, y))

    def drawForeground(self, painter, rect):
        painter.setRenderHint(QPainter.RenderHint.Antialiasing, True)
        opening_thickness = 0.18

        wall_edges = self.model.wall_edges()
        for (x, y, direction) in wall_edges:
            p0, p1 = self._edge_points(x, y, direction)
            opening = self.model.openings.get((x, y, direction))
            is_hover = (x, y, direction) in self.hover_edges

            if opening == "door":
                color = WALL_HOVER_COLOR if is_hover else DOOR_COLOR
                pen = QPen(color, opening_thickness, Qt.PenStyle.DashLine)
            elif opening == "window":
                color = WALL_HOVER_COLOR if is_hover else WINDOW_COLOR
                pen = QPen(color, opening_thickness)
            else:
                color = WALL_HOVER_COLOR if is_hover else WALL_COLOR
                pen = QPen(color, opening_thickness)
            painter.setPen(pen)
            painter.drawLine(p0, p1)

        interior_edges = self.model.interior_edges()
        for edge in self.hover_edges:
            if edge in wall_edges:
                continue
            if edge not in interior_edges:
                continue
            x, y, direction = edge
            p0, p1 = self._edge_points(x, y, direction)
            glow = QPen(EDGE_PREVIEW_GLOW, 0.26)
            glow.setCapStyle(Qt.PenCapStyle.RoundCap)
            painter.setPen(glow)
            painter.drawLine(p0, p1)
            pen = QPen(EDGE_PREVIEW_COLOR, 0.12, Qt.PenStyle.SolidLine)
            pen.setCapStyle(Qt.PenCapStyle.RoundCap)
            painter.setPen(pen)
            painter.drawLine(p0, p1)

    @staticmethod
    def _edge_points(x, y, direction):
        if direction == "S":
            return QPointF(x, y + 1), QPointF(x + 1, y + 1)
        else:  # 'E'
            return QPointF(x + 1, y), QPointF(x + 1, y + 1)


class DesignView(QGraphicsView):
    room_created = pyqtSignal(int)
    edge_run_activated = pyqtSignal(list)  # contiguous run of (x, y, dir) edges from a wall/door/window drag
    selection_changed = pyqtSignal()
    status_message = pyqtSignal(str)

    ZOOM_STEP = 1.2
    MIN_SCALE = 0.5
    MAX_SCALE = 60.0

    def __init__(self, model, scene):
        super().__init__(scene)
        self.model = model
        self.design_scene = scene
        self.mode = MODE_SELECT
        self.setRenderHint(QPainter.RenderHint.Antialiasing, True)
        self.setDragMode(QGraphicsView.DragMode.NoDrag)
        self.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAsNeeded)
        self.setVerticalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAsNeeded)
        self.setTransformationAnchor(QGraphicsView.ViewportAnchor.AnchorUnderMouse)
        self.setResizeAnchor(QGraphicsView.ViewportAnchor.AnchorViewCenter)
        self.setMouseTracking(True)
        self.setFocusPolicy(Qt.FocusPolicy.StrongFocus)

        self._rubber_start = None
        self._rubber_item = None

        self._poly_points = []
        self._poly_preview = None

        self._panning = False
        self._pan_last = None

        self._edge_drag_start = None
        self._edge_drag_candidates = None

        # True while the view should auto-fit the whole grid on every
        # resize (the default, responsive-canvas behaviour). Manual zoom or
        # pan clears this - otherwise, once a zoom makes scrollbars appear,
        # the resulting resizeEvent (viewport shrinks to make room for the
        # scrollbar) would immediately re-fit and undo the zoom, making it
        # look "locked" right at the point content exceeds the viewport.
        self._auto_fit = True

        self.update_scene_rect()

    def update_scene_rect(self):
        cols, rows = self.model.grid_cols, self.model.grid_rows
        pad = 0.6
        self.design_scene.setSceneRect(-pad, -pad, cols + 2 * pad, rows + 2 * pad)
        self.fit_grid()

    def fit_grid(self):
        """Reset the view to show the whole grid - used on load, when
        settings change, via the Fit button, and automatically on window
        resize until the user manually zooms or pans (see _auto_fit)."""
        cols, rows = self.model.grid_cols, self.model.grid_rows
        margin = 0.6
        target = QRectF(-margin, -margin, cols + 2 * margin, rows + 2 * margin)
        self.fitInView(target, Qt.AspectRatioMode.KeepAspectRatio)
        self._auto_fit = True

    def _current_scale(self):
        return self.transform().m11()

    def zoom_by(self, factor):
        new_scale = self._current_scale() * factor
        new_scale = max(self.MIN_SCALE, min(self.MAX_SCALE, new_scale))
        factor = new_scale / self._current_scale()
        if abs(factor - 1.0) < 1e-6:
            return
        self.scale(factor, factor)
        self._auto_fit = False

    def zoom_in(self):
        self.zoom_by(self.ZOOM_STEP)

    def zoom_out(self):
        self.zoom_by(1.0 / self.ZOOM_STEP)

    def wheelEvent(self, event):
        factor = self.ZOOM_STEP if event.angleDelta().y() > 0 else 1.0 / self.ZOOM_STEP
        self.zoom_by(factor)
        event.accept()

    def resizeEvent(self, event):
        super().resizeEvent(event)
        if self._auto_fit:
            self.fit_grid()

    def set_mode(self, mode):
        if self.mode == MODE_POLY and mode != MODE_POLY:
            self._cancel_polygon()
        self._edge_drag_start = None
        self._edge_drag_candidates = None
        self.design_scene.hover_edges = set()
        self.mode = mode
        if mode != MODE_SELECT:
            self.design_scene.clearSelection()
        if mode == MODE_POLY:
            self.status_message.emit(
                "Click to place points. Click near the start point (or press Enter) to finish. Esc to cancel."
            )

    # -- room rectangle drawing -------------------------------------------

    def _start_rect_room(self, pos):
        self._rubber_start = (int(math.floor(pos.x())), int(math.floor(pos.y())))
        self._rubber_item = QGraphicsRectItem()
        self._rubber_item.setPen(QPen(ROOM_BORDER_SELECTED, 0.05, Qt.PenStyle.DashLine))
        self._rubber_item.setBrush(QBrush(ROOM_FILL))
        self._rubber_item.setZValue(50)
        self.design_scene.addItem(self._rubber_item)

    def _update_rect_room(self, pos):
        gx0, gy0 = self._rubber_start
        gx1, gy1 = int(math.floor(pos.x())), int(math.floor(pos.y()))
        gx1 += 1 if gx1 >= gx0 else 0
        gy1 += 1 if gy1 >= gy0 else 0
        x0, x1 = sorted((gx0, gx1))
        y0, y1 = sorted((gy0, gy1))
        x1 = max(x1, x0 + 1)
        y1 = max(y1, y0 + 1)
        self._rubber_item.setRect(x0, y0, x1 - x0, y1 - y0)

    def _finish_rect_room(self):
        r = self._rubber_item.rect()
        gx, gy = int(round(r.x())), int(round(r.y()))
        gw, gh = int(round(r.width())), int(round(r.height()))
        self.design_scene.removeItem(self._rubber_item)
        self._rubber_item = None
        self._rubber_start = None
        if gw >= 1 and gh >= 1:
            room = self.model.add_room(gx, gy, gw, gh)
            if room:
                self.room_created.emit(room.id)
            else:
                self.status_message.emit("Can't place a room there (overlaps or out of bounds).")

    # -- freeform polygon room ---------------------------------------------

    def _snap_vertex(self, pos):
        return (int(round(pos.x())), int(round(pos.y())))

    def _poly_add_point(self, pos):
        pt = self._snap_vertex(pos)
        if self._poly_points and pt == self._poly_points[-1]:
            return
        if len(self._poly_points) >= 3:
            start = self._poly_points[0]
            if math.hypot(pt[0] - start[0], pt[1] - start[1]) <= POLY_CLOSE_MARGIN:
                self._finish_polygon()
                return
        self._poly_points.append(pt)
        self._update_poly_preview(pos)

    def _update_poly_preview(self, mouse_pos=None):
        if self._poly_preview is None:
            self._poly_preview = QGraphicsPathItem()
            self._poly_preview.setZValue(50)
            self._poly_preview.setPen(QPen(POLY_PREVIEW_COLOR, 0.05))
            self._poly_preview.setBrush(QBrush(QColor(255, 205, 60, 60)))
            self.design_scene.addItem(self._poly_preview)

        path = QPainterPath()
        if self._poly_points:
            path.moveTo(*self._poly_points[0])
            for pt in self._poly_points[1:]:
                path.lineTo(*pt)
            if mouse_pos is not None:
                path.lineTo(mouse_pos.x(), mouse_pos.y())
        self._poly_preview.setPath(path)

    def _finish_polygon(self):
        points = list(self._poly_points)
        self._clear_poly_state()
        cells = rasterize_polygon(points)
        if not cells:
            self.status_message.emit("Shape too small or invalid - nothing created.")
            return
        room = self.model.add_room_from_cells(cells)
        if room:
            self.room_created.emit(room.id)
        else:
            self.status_message.emit("Can't place that shape there (overlaps or out of bounds).")

    def _cancel_polygon(self):
        self._clear_poly_state()

    def _clear_poly_state(self):
        self._poly_points = []
        if self._poly_preview is not None:
            self.design_scene.removeItem(self._poly_preview)
            self._poly_preview = None

    def keyPressEvent(self, event):
        if self.mode == MODE_POLY:
            if event.key() in (Qt.Key.Key_Return, Qt.Key.Key_Enter):
                if len(self._poly_points) >= 3:
                    self._finish_polygon()
                return
            if event.key() == Qt.Key.Key_Escape:
                self._cancel_polygon()
                return
        super().keyPressEvent(event)

    # -- wall/door/window edge clicking -------------------------------------

    def mousePressEvent(self, event):
        if event.button() == Qt.MouseButton.MiddleButton:
            self._panning = True
            self._pan_last = event.position().toPoint()
            self.setCursor(Qt.CursorShape.ClosedHandCursor)
            event.accept()
            return

        pos = self.mapToScene(event.pos())

        if self.mode == MODE_ROOM and event.button() == Qt.MouseButton.LeftButton:
            self._start_rect_room(pos)
            event.accept()
            return

        if self.mode == MODE_POLY and event.button() == Qt.MouseButton.LeftButton:
            self._poly_add_point(pos)
            event.accept()
            return

        if self.mode == MODE_POLY and event.button() == Qt.MouseButton.RightButton:
            if len(self._poly_points) >= 3:
                self._finish_polygon()
            else:
                self._cancel_polygon()
            event.accept()
            return

        if self.mode in (MODE_WALL, MODE_DOOR, MODE_WINDOW) and event.button() == Qt.MouseButton.LeftButton:
            edge = self._nearest_edge(pos)
            if edge:
                self._edge_drag_start = edge
                self._edge_drag_candidates = self.model.wall_edges() | self.model.interior_edges()
                self.design_scene.hover_edges = {edge}
                self.design_scene.update()
            event.accept()
            return

        super().mousePressEvent(event)

    def mouseMoveEvent(self, event):
        if self._panning:
            cur = event.position().toPoint()
            delta = cur - self._pan_last
            self._pan_last = cur
            self.horizontalScrollBar().setValue(self.horizontalScrollBar().value() - delta.x())
            self.verticalScrollBar().setValue(self.verticalScrollBar().value() - delta.y())
            self._auto_fit = False
            event.accept()
            return

        pos = self.mapToScene(event.pos())

        if self.mode == MODE_ROOM and self._rubber_item is not None:
            self._update_rect_room(pos)
            event.accept()
            return

        if self.mode == MODE_POLY and self._poly_points:
            self._update_poly_preview(pos)
            event.accept()
            return

        if self.mode in (MODE_WALL, MODE_DOOR, MODE_WINDOW):
            if self._edge_drag_start is not None:
                current = self._nearest_edge(pos)
                run = self._edge_run(self._edge_drag_start, current)
                if run != self.design_scene.hover_edges:
                    self.design_scene.hover_edges = run
                    self.design_scene.update()
            else:
                edge = self._nearest_edge(pos)
                new_set = {edge} if edge else set()
                if new_set != self.design_scene.hover_edges:
                    self.design_scene.hover_edges = new_set
                    self.design_scene.update()
            event.accept()
            return

        super().mouseMoveEvent(event)

    def mouseReleaseEvent(self, event):
        if event.button() == Qt.MouseButton.MiddleButton and self._panning:
            self._panning = False
            self.setCursor(Qt.CursorShape.ArrowCursor)
            event.accept()
            return

        if self.mode == MODE_ROOM and self._rubber_item is not None:
            self._finish_rect_room()
            event.accept()
            return

        if self.mode in (MODE_WALL, MODE_DOOR, MODE_WINDOW) and self._edge_drag_start is not None:
            run = self.design_scene.hover_edges
            if run:
                self.edge_run_activated.emit(sorted(run))
            self._edge_drag_start = None
            self._edge_drag_candidates = None
            self.design_scene.hover_edges = set()
            self.design_scene.update()
            event.accept()
            return

        super().mouseReleaseEvent(event)

    def leaveEvent(self, event):
        if self.design_scene.hover_edges:
            self.design_scene.hover_edges = set()
            self.design_scene.update()
        super().leaveEvent(event)

    def _edge_run(self, start, end):
        """The contiguous, colinear run of candidate edges between `start`
        and `end` (both canonical (x, y, dir) tuples) - lets one drag paint
        a whole wall/door/window span instead of clicking every grid edge."""
        if start is None:
            return set()
        if end is None or end[2] != start[2] or self._edge_drag_candidates is None:
            return {start}
        d = start[2]
        pool = self._edge_drag_candidates
        if d == "S":
            if end[1] != start[1]:
                return {start}
            x0, x1 = sorted((start[0], end[0]))
            return {(x, start[1], "S") for x in range(x0, x1 + 1) if (x, start[1], "S") in pool}
        else:  # 'E'
            if end[0] != start[0]:
                return {start}
            y0, y1 = sorted((start[1], end[1]))
            return {(start[0], y, "E") for y in range(y0, y1 + 1) if (start[0], y, "E") in pool}

    def _nearest_edge(self, scene_pos):
        """Find the nearest candidate edge (wall_edges union interior_edges)
        to a scene-space point, within EDGE_HIT_MARGIN, snapping to the
        canonical (x, y, dir) key."""
        candidates = self.model.wall_edges() | self.model.interior_edges()
        best = None
        best_dist = EDGE_HIT_MARGIN
        for (x, y, direction) in candidates:
            p0, p1 = DesignScene._edge_points(x, y, direction)
            d = _point_segment_distance(scene_pos, p0, p1)
            if d < best_dist:
                best_dist = d
                best = (x, y, direction)
        return best


def _point_segment_distance(p, a, b):
    ax, ay, bx, by, px, py = a.x(), a.y(), b.x(), b.y(), p.x(), p.y()
    dx, dy = bx - ax, by - ay
    length_sq = dx * dx + dy * dy
    if length_sq == 0:
        return math.hypot(px - ax, py - ay)
    t = max(0.0, min(1.0, ((px - ax) * dx + (py - ay) * dy) / length_sq))
    proj_x, proj_y = ax + t * dx, ay + t * dy
    return math.hypot(px - proj_x, py - proj_y)
