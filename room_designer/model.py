"""Data model for the room designer: grid settings, rooms, walls, openings.

All grid coordinates are plain Python ints. Anything derived from pixel/mouse
positions must be rounded and int-cast at the point of conversion, before it
ever reaches this module.

A Room is stored as a set of occupied grid cells rather than a rectangle, so
both the "drag a rectangle" tool and the freeform polygon tool produce the
same kind of object. `is_rect` records whether a room was created as an
axis-aligned rectangle (which enables corner-drag resize and numeric
width/height editing in the UI) - freeform rooms can only be moved/deleted.
"""

from dataclasses import dataclass, field


SQFT_TO_M2 = 0.09290304
MAX_AREA_SQFT = 3000.0
MAX_AREA_M2 = MAX_AREA_SQFT * SQFT_TO_M2


def canonical_edge(x, y, direction):
    """Fold N/W edge references into the canonical S/E form."""
    if direction == "N":
        return (x, y - 1, "S")
    if direction == "W":
        return (x - 1, y, "E")
    if direction in ("S", "E"):
        return (x, y, direction)
    raise ValueError(f"invalid direction: {direction}")


def rect_cells(gx, gy, gw, gh):
    return {(x, y) for x in range(gx, gx + gw) for y in range(gy, gy + gh)}


@dataclass
class Room:
    id: int
    cells: set
    name: str = "Room"
    is_rect: bool = True

    def bbox(self):
        xs = [c[0] for c in self.cells]
        ys = [c[1] for c in self.cells]
        gx, gy = min(xs), min(ys)
        gw, gh = max(xs) - gx + 1, max(ys) - gy + 1
        return gx, gy, gw, gh


class DesignModel:
    def __init__(self, area_width=19.5, area_depth=14.0, cell_size=0.1,
                 wall_height=2.8, wall_thickness=0.005):
        self.area_width = area_width
        self.area_depth = area_depth
        self.cell_size = cell_size
        self.wall_height = wall_height
        self.wall_thickness = wall_thickness

        self.rooms = {}
        self._next_room_id = 1

        # explicit interior walls the user toggled on: set of (x, y, dir)
        self.walls = set()
        # openings keyed by canonical edge -> "door" | "window"
        self.openings = {}

        # Undo history: snapshots of (rooms, next_room_id, walls, openings)
        # taken right before each drawing mutation actually commits.
        # Settings changes (area/cell size/etc.) aren't recorded - undo is
        # scoped to drawing actions, not the setup fields.
        self._undo_stack = []
        self._undo_suspended = False
        self._max_undo = 60

    # -- undo -------------------------------------------------------------

    def _snapshot(self):
        return {
            "rooms": {
                rid: (set(r.cells), r.name, r.is_rect)
                for rid, r in self.rooms.items()
            },
            "next_room_id": self._next_room_id,
            "walls": set(self.walls),
            "openings": dict(self.openings),
        }

    def _push_undo(self):
        if self._undo_suspended:
            return
        self._undo_stack.append(self._snapshot())
        if len(self._undo_stack) > self._max_undo:
            self._undo_stack.pop(0)

    def can_undo(self):
        return bool(self._undo_stack)

    def undo(self):
        if not self._undo_stack:
            return False
        snap = self._undo_stack.pop()
        self.rooms = {
            rid: Room(id=rid, cells=set(cells), name=name, is_rect=is_rect)
            for rid, (cells, name, is_rect) in snap["rooms"].items()
        }
        self._next_room_id = snap["next_room_id"]
        self.walls = set(snap["walls"])
        self.openings = dict(snap["openings"])
        return True

    def clear_undo_history(self):
        self._undo_stack.clear()

    def begin_batch(self):
        """Suspend undo recording for a bulk operation (e.g. loading a file)
        that clears/rebuilds state directly instead of through the normal
        mutating methods - those intermediate steps aren't meaningful undo
        points."""
        self._undo_suspended = True

    def end_batch(self):
        self._undo_suspended = False

    # -- grid dimensions -----------------------------------------------

    @property
    def grid_cols(self):
        return max(1, round(self.area_width / self.cell_size))

    @property
    def grid_rows(self):
        return max(1, round(self.area_depth / self.cell_size))

    def set_settings(self, area_width=None, area_depth=None, cell_size=None,
                      wall_height=None, wall_thickness=None):
        if area_width is not None:
            self.area_width = area_width
        if area_depth is not None:
            self.area_depth = area_depth
        if cell_size is not None:
            self.cell_size = cell_size
        if wall_height is not None:
            self.wall_height = wall_height
        if wall_thickness is not None:
            self.wall_thickness = wall_thickness
        self._enforce_area_limit()
        self._clip_rooms_to_grid()

    def _enforce_area_limit(self):
        area = self.area_width * self.area_depth
        if area <= MAX_AREA_M2 or area <= 0:
            return False
        scale = (MAX_AREA_M2 / area) ** 0.5
        self.area_width *= scale
        self.area_depth *= scale
        return True

    def _clip_rooms_to_grid(self):
        cols, rows = self.grid_cols, self.grid_rows
        to_delete = []
        for room in self.rooms.values():
            clipped = {(x, y) for (x, y) in room.cells if 0 <= x < cols and 0 <= y < rows}
            if not clipped:
                to_delete.append(room.id)
            else:
                room.cells = clipped
        for rid in to_delete:
            self.remove_room(rid)

    # -- room management -------------------------------------------------

    def cell_set(self):
        occupied = set()
        for room in self.rooms.values():
            occupied.update(room.cells)
        return occupied

    def in_bounds(self, cells):
        cols, rows = self.grid_cols, self.grid_rows
        return all(0 <= x < cols and 0 <= y < rows for (x, y) in cells)

    def cells_free(self, cells, ignore_id=None):
        for room in self.rooms.values():
            if room.id == ignore_id:
                continue
            if room.cells & cells:
                return False
        return True

    def add_room(self, gx, gy, gw, gh, name=None):
        cells = rect_cells(int(gx), int(gy), int(gw), int(gh))
        return self._create_room(cells, name, is_rect=True)

    def add_room_from_cells(self, cells, name=None):
        cells = {(int(x), int(y)) for (x, y) in cells}
        return self._create_room(cells, name, is_rect=False)

    def _create_room(self, cells, name, is_rect):
        if not cells:
            return None
        if not self.in_bounds(cells):
            return None
        if not self.cells_free(cells):
            return None
        self._push_undo()
        rid = self._next_room_id
        self._next_room_id += 1
        room = Room(id=rid, cells=cells, name=name or f"Room {rid}", is_rect=is_rect)
        self.rooms[rid] = room
        return room

    def remove_room(self, room_id):
        room = self.rooms.get(room_id)
        if room is None:
            return
        self._push_undo()
        del self.rooms[room_id]
        self._prune_dangling_edges()

    def try_set_room_cells(self, room_id, cells):
        """Attempt to move/resize a room to the given cell set. Returns True
        on success (and applies it), False if invalid (out of bounds or
        overlapping another room)."""
        cells = {(int(x), int(y)) for (x, y) in cells}
        if not cells:
            return False
        if not self.in_bounds(cells):
            return False
        if not self.cells_free(cells, ignore_id=room_id):
            return False
        self._push_undo()
        room = self.rooms[room_id]
        room.cells = cells
        self._prune_dangling_edges()
        return True

    def try_set_room_rect(self, room_id, gx, gy, gw, gh):
        return self.try_set_room_cells(room_id, rect_cells(int(gx), int(gy), int(gw), int(gh)))

    def try_move_room(self, room_id, dx, dy):
        room = self.rooms[room_id]
        moved = {(x + dx, y + dy) for (x, y) in room.cells}
        return self.try_set_room_cells(room_id, moved)

    def _prune_dangling_edges(self):
        """Drop explicit walls/openings on edges that no longer sit between
        two occupied floor cells (interior) or on the grid at all."""
        cells = self.cell_set()
        interior = set(interior_candidate_edges(cells))
        self.walls = {e for e in self.walls if e in interior}
        boundary = self._boundary_edges(cells)
        valid_edges = interior | boundary
        self.openings = {k: v for k, v in self.openings.items() if k in valid_edges}

    def _boundary_edges(self, cells):
        edges = set()
        for (x, y) in cells:
            for direction, neighbor in (
                ("N", (x, y - 1)), ("S", (x, y + 1)),
                ("E", (x + 1, y)), ("W", (x - 1, y)),
            ):
                if neighbor not in cells:
                    edges.add(canonical_edge(x, y, direction))
        return edges

    def room_outline_edges(self, room_id):
        """Boundary edges of a single room's own cells (for drawing its outline)."""
        room = self.rooms.get(room_id)
        if room is None:
            return set()
        return self._boundary_edges(room.cells)

    # -- walls / openings -------------------------------------------------

    def interior_edges(self):
        return set(interior_candidate_edges(self.cell_set()))

    def wall_edges(self):
        """All edges that currently render as a solid wall: exterior
        boundary edges (automatic) plus explicitly toggled interior edges."""
        cells = self.cell_set()
        return self._boundary_edges(cells) | (self.walls & set(interior_candidate_edges(cells)))

    def toggle_wall(self, x, y, direction):
        """Toggle an explicit wall on an interior edge (no-op on exterior
        boundary edges, which are always walls)."""
        key = canonical_edge(x, y, direction)
        if key not in self.interior_edges():
            return False
        self._push_undo()
        if key in self.walls:
            self.walls.discard(key)
            self.openings.pop(key, None)
        else:
            self.walls.add(key)
        return True

    def set_opening(self, x, y, direction, opening_type):
        """Place/replace a door or window on an edge that currently has wall
        geometry. Clicking the same type again removes it."""
        key = canonical_edge(x, y, direction)
        if key not in self.wall_edges():
            return False
        self._push_undo()
        if self.openings.get(key) == opening_type:
            del self.openings[key]
        else:
            self.openings[key] = opening_type
        return True

    def paint_walls(self, edges, add):
        """Set explicit-wall state on a whole run of interior edges at once
        (one drag = one wall/door/window run, instead of clicking every
        single grid edge along a wall)."""
        interior = self.interior_edges()
        valid = [key for key in edges if key in interior]
        if not valid:
            return
        self._push_undo()
        for key in valid:
            if add:
                self.walls.add(key)
            else:
                self.walls.discard(key)
                self.openings.pop(key, None)

    def paint_openings(self, edges, opening_type, add):
        """Set door/window state on a whole run of wall edges at once."""
        wall_edges = self.wall_edges()
        valid = [key for key in edges if key in wall_edges]
        if not valid:
            return
        self._push_undo()
        for key in valid:
            if add:
                self.openings[key] = opening_type
            elif self.openings.get(key) == opening_type:
                del self.openings[key]

    # -- export -------------------------------------------------------------

    def to_layout_dict(self):
        return {
            "cellSize": self.cell_size,
            "wallHeight": self.wall_height,
            "wallThickness": self.wall_thickness,
            "cells": [[x, y] for (x, y) in sorted(self.cell_set())],
            "walls": [{"x": x, "y": y, "dir": d} for (x, y, d) in sorted(self.walls)],
            "openings": [
                {"x": x, "y": y, "dir": d, "type": t}
                for (x, y, d), t in sorted(self.openings.items())
            ],
        }

    # -- session persistence --------------------------------------------
    # Unlike to_layout_dict() above (which flattens everything into one
    # merged cell blob for build_room_glb.build(), losing individual room
    # boundaries), this keeps each room as its own named entity so a
    # reloaded design is still fully editable afterward, not just a static
    # picture of the floor plan.

    def to_design_dict(self):
        return {
            "settings": {
                "areaWidth": self.area_width,
                "areaDepth": self.area_depth,
                "cellSize": self.cell_size,
                "wallHeight": self.wall_height,
                "wallThickness": self.wall_thickness,
            },
            "rooms": [
                {
                    "name": room.name,
                    "isRect": room.is_rect,
                    "cells": [[x, y] for (x, y) in sorted(room.cells)],
                }
                for room in self.rooms.values()
            ],
            "walls": [{"x": x, "y": y, "dir": d} for (x, y, d) in sorted(self.walls)],
            "openings": [
                {"x": x, "y": y, "dir": d, "type": t}
                for (x, y, d), t in sorted(self.openings.items())
            ],
        }

    def load_design_dict(self, data):
        """Replaces the current design (rooms/walls/openings/settings) with
        the contents of a dict produced by to_design_dict(). Not undoable,
        this is a fresh-start operation, same as opening a saved file."""
        settings = data.get("settings", {})
        self.set_settings(
            area_width=settings.get("areaWidth", self.area_width),
            area_depth=settings.get("areaDepth", self.area_depth),
            cell_size=settings.get("cellSize", self.cell_size),
            wall_height=settings.get("wallHeight", self.wall_height),
            wall_thickness=settings.get("wallThickness", self.wall_thickness),
        )

        self.begin_batch()
        try:
            self.rooms.clear()
            self._next_room_id = 1
            self.walls.clear()
            self.openings.clear()

            skipped = []
            for room_data in data.get("rooms", []):
                cells = [(int(x), int(y)) for (x, y) in room_data.get("cells", [])]
                created = self.add_room_from_cells(cells, name=room_data.get("name"))
                if created is None:
                    skipped.append(room_data.get("name", "?"))
                elif room_data.get("isRect"):
                    created.is_rect = True

            for w in data.get("walls", []):
                self.walls.add((int(w["x"]), int(w["y"]), w["dir"]))

            for o in data.get("openings", []):
                key = (int(o["x"]), int(o["y"]), o["dir"])
                self.openings[key] = o["type"]
        finally:
            self.end_batch()

        self.clear_undo_history()
        return skipped


def interior_candidate_edges(cell_set):
    seen = set()
    for (x, y) in cell_set:
        for direction, neighbor in (("S", (x, y + 1)), ("E", (x + 1, y))):
            if neighbor in cell_set:
                key = canonical_edge(x, y, direction)
                if key not in seen:
                    seen.add(key)
                    yield key
