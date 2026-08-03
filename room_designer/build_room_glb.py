"""
Geometry/export module for the room designer pipeline.

Takes a layout dict:
    {
        "cellSize": float,       # meters per grid cell
        "wallHeight": float,     # meters
        "wallThickness": float,  # meters
        "cells": [[x, y], ...],       # floor cells (grid coords)
        "walls": [{"x": int, "y": int, "dir": "S"|"E"}, ...],       # user-drawn interior walls
        "openings": [{"x": int, "y": int, "dir": "S"|"E", "type": "door"|"window"}, ...],
        "baseboardHeight": float,  # optional, meters, default 0.08, capped at 0.10
        "crownHeight": float,      # optional, meters, default 0.08, capped at 0.10
    }

and returns a trimesh.Scene with colored floor and wall geometry (no
ceiling/roof - just the base and walls), scaled to real-world meters, ready
to .export("room.glb").

Grid/edge model
----------------
A cell is an (x, y) integer grid coordinate. Every wall edge between/around
cells is represented by exactly one canonical key (x, y, dir) where dir is
only "S" or "E":
  - An edge referenced as "N" of a cell is the same physical edge as "S" of
    the cell above it (y - 1).
  - An edge referenced as "W" of a cell is the same physical edge as "E" of
    the cell to its left (x - 1).
This canonicalization guarantees a shared wall between two touching rooms is
never drawn/counted twice.

A wall edge exists if:
  (a) it is an exterior boundary - a floor cell's edge facing a non-floor
      cell - always a wall automatically, or
  (b) it is an interior edge between two floor cells that the user has
      explicitly marked as a wall (present in layout["walls"]).
Edges between two floor cells with no explicit wall marking stay open
(merged, walkable, no geometry).

Openings (doors/windows) are keyed by the same canonical (x, y, dir) edge.
A door means: open from the floor up to 85% of wall height, with a solid
lintel box above that (85-100%) - a real door frame header, not a full
floor-to-ceiling gap.
A window means: generate a short sill box (0-35% of wall height) and a
lintel box (75-100% of wall height), and generate nothing in the middle
band (no solid/translucent glass - a real gap reads better in glTF).

A baseboard (floor trim) and crown (ceiling trim) strip, each capped at
10 cm, are generated along every wall edge and protrude slightly past the
wall face. The baseboard is skipped at doors (the floor-level gap there
has no wall face to sit against); the crown is never skipped, since every
wall edge - door or window included - has solid lintel material at the
ceiling line.

Each strip only spans its own edge, so at some corners a small gap is
left where two strips meet - confirmed by ray-cast testing to be an actual
hole through to the exterior at certain corner/junction shapes, not just a
color seam. Several targeted per-corner patches were tried (a symmetric
block, a length extension, a single-quadrant patch on clean corners, then
also on T-junctions) and each either left some junction shapes unpatched
or introduced new stray geometry at others. Given the patch kept trading
one artifact for another, it was reverted - this is a known minor gap,
accepted rather than risk stray geometry.
"""

import numpy as np
import trimesh

FLOOR_COLOR = [200, 200, 200, 255]
WALL_COLOR = [180, 150, 110, 255]
WINDOW_FRAME_COLOR = [140, 190, 220, 255]
BASEBOARD_COLOR = [235, 235, 230, 255]

WINDOW_SILL_FRAC = 0.35
WINDOW_LINTEL_FRAC = 0.75

DOOR_LINTEL_FRAC = 0.85
WALL_FLOOR_OVERLAP = 0.005

MAX_TRIM_HEIGHT = 0.10  # hard cap, meters
DEFAULT_BASEBOARD_HEIGHT = 0.08
DEFAULT_CROWN_HEIGHT = 0.08
TRIM_PROTRUSION = 0.06  # trim sticks out past the wall face by this much (meters, total)


def canonical_edge(x, y, direction):
    """Return the canonical (x, y, dir) key for an edge, folding N/W into S/E."""
    if direction == "N":
        return (x, y - 1, "S")
    if direction == "W":
        return (x - 1, y, "E")
    if direction in ("S", "E"):
        return (x, y, direction)
    raise ValueError(f"invalid direction: {direction}")


def interior_candidate_edges(cell_set):
    """Yield canonical edges between two floor cells that both exist (interior edges)."""
    seen = set()
    for (x, y) in cell_set:
        for direction, neighbor in (("S", (x, y + 1)), ("E", (x + 1, y))):
            if neighbor in cell_set:
                key = canonical_edge(x, y, direction)
                if key not in seen:
                    seen.add(key)
                    yield key


def compute_wall_edges(cell_set, explicit_walls):
    """Return the set of canonical edges that should have wall geometry.

    Exterior boundary edges (floor cell facing empty space) are always walls.
    Interior edges (between two floor cells) are walls only if present in
    explicit_walls.
    """
    wall_edges = set()

    # Exterior boundaries: every edge of every floor cell whose neighbor is not a floor cell.
    for (x, y) in cell_set:
        for direction, neighbor in (
            ("N", (x, y - 1)),
            ("S", (x, y + 1)),
            ("E", (x + 1, y)),
            ("W", (x - 1, y)),
        ):
            if neighbor not in cell_set:
                wall_edges.add(canonical_edge(x, y, direction))

    # Interior edges explicitly marked as walls by the user.
    interior_edges = set(interior_candidate_edges(cell_set))
    for w in explicit_walls:
        key = canonical_edge(w["x"], w["y"], w["dir"])
        if key in interior_edges:
            wall_edges.add(key)

    return wall_edges


def _edge_endpoints(x, y, direction, cell_size):
    """Return the two endpoint (X, Y) world corners of a cell edge, plus the
    outward normal direction as a unit 2D vector."""
    x0, y0 = x * cell_size, y * cell_size
    x1, y1 = x0 + cell_size, y0 + cell_size
    if direction == "S":
        p0, p1 = (x0, y1), (x1, y1)
        normal = (0.0, 1.0)
    elif direction == "E":
        p0, p1 = (x1, y0), (x1, y1)
        normal = (1.0, 0.0)
    else:
        raise ValueError("canonical direction must be S or E")
    return p0, p1, normal


def _box_between(p0, p1, normal, thickness, z0, z1, color, offset=0.0):
    """Build a box mesh centered on the segment p0-p1, extruded `thickness`
    along `normal`, spanning z0..z1 in height."""
    (x0, y0), (x1, y1) = p0, p1
    length = np.hypot(x1 - x0, y1 - y0)
    if length <= 1e-9 or (z1 - z0) <= 1e-9:
        return None

    box = trimesh.creation.box(extents=[length, thickness, z1 - z0])

    angle = np.arctan2(y1 - y0, x1 - x0)
    rot = trimesh.transformations.rotation_matrix(angle, [0, 0, 1])

    mid_x = (x0 + x1) / 2.0 + normal[0] * (thickness / 2.0 + offset)
    mid_y = (y0 + y1) / 2.0 + normal[1] * (thickness / 2.0 + offset)
    mid_z = (z0 + z1) / 2.0
    translate = trimesh.transformations.translation_matrix([mid_x, mid_y, mid_z])

    box.apply_transform(rot)
    box.apply_transform(translate)
    box.visual.vertex_colors = np.tile(color, (len(box.vertices), 1))
    return box


def _floor_mesh(cell_set, cell_size, floor_thickness):
    """Build a solid floor slab (real volume, not a paper-thin single-sided
    quad, so it renders correctly from any angle - from below/outside too)."""
    floor_boxes = []
    for (x, y) in cell_set:
        x0, y0 = x * cell_size, y * cell_size
        x1, y1 = x0 + cell_size, y0 + cell_size

        box = trimesh.creation.box(extents=[cell_size, cell_size, floor_thickness])
        box.apply_translation([(x0 + x1) / 2.0, (y0 + y1) / 2.0, -floor_thickness / 2.0])
        floor_boxes.append(box)

    floor = trimesh.util.concatenate(floor_boxes)
    floor.visual.vertex_colors = np.tile(FLOOR_COLOR, (len(floor.vertices), 1))

    return floor


def build(layout):
    """Convert a layout dict into a trimesh.Scene."""
    cell_size = float(layout["cellSize"])
    wall_height = float(layout["wallHeight"])
    wall_thickness = float(layout.get("wallThickness", 0.1))

    cell_set = {(int(c[0]), int(c[1])) for c in layout.get("cells", [])}
    explicit_walls = layout.get("walls", [])
    openings = layout.get("openings", [])

    scene = trimesh.Scene()

    if not cell_set:
        return scene

    floor = _floor_mesh(cell_set, cell_size, wall_thickness)
    scene.add_geometry(floor, node_name="floor")

    wall_edges = compute_wall_edges(cell_set, explicit_walls)

    opening_by_edge = {}
    for o in openings:
        key = canonical_edge(o["x"], o["y"], o["dir"])
        opening_by_edge[key] = o["type"]

    wall_boxes = []
    window_frame_boxes = []
    for (x, y, direction) in sorted(wall_edges):
        opening_type = opening_by_edge.get((x, y, direction))
        p0, p1, normal = _edge_endpoints(x, y, direction, cell_size)

        if opening_type == "door":
            # Open from the floor up to the door height; solid lintel above.
            lintel_bottom = wall_height * DOOR_LINTEL_FRAC
            lintel = _box_between(
                p0, p1, normal, wall_thickness, lintel_bottom, wall_height, WALL_COLOR
            )
            if lintel is not None:
                wall_boxes.append(lintel)
            continue

        if opening_type == "window":
            sill_top = wall_height * WINDOW_SILL_FRAC
            lintel_bottom = wall_height * WINDOW_LINTEL_FRAC
            sill = _box_between(p0, p1, normal, wall_thickness, 0.0, sill_top, WINDOW_FRAME_COLOR)
            lintel = _box_between(
                p0, p1, normal, wall_thickness, lintel_bottom, wall_height, WINDOW_FRAME_COLOR
            )
            if sill is not None:
                window_frame_boxes.append(sill)
            if lintel is not None:
                window_frame_boxes.append(lintel)
            continue

        # Plain solid wall segment.
        box = _box_between(
            p0, p1, normal, wall_thickness, -WALL_FLOOR_OVERLAP, wall_height, WALL_COLOR
        )
        if box is not None:
            wall_boxes.append(box)

    if wall_boxes:
        walls_mesh = trimesh.util.concatenate(wall_boxes)
        scene.add_geometry(walls_mesh, node_name="walls")

    if window_frame_boxes:
        windows_mesh = trimesh.util.concatenate(window_frame_boxes)
        scene.add_geometry(windows_mesh, node_name="window_frames")

    baseboard_height = min(
        float(layout.get("baseboardHeight", DEFAULT_BASEBOARD_HEIGHT)), MAX_TRIM_HEIGHT
    )
    crown_height = min(
        float(layout.get("crownHeight", DEFAULT_CROWN_HEIGHT)), MAX_TRIM_HEIGHT
    )
    trim_thickness = wall_thickness + TRIM_PROTRUSION
    trim_offset = -TRIM_PROTRUSION / 2.0

    baseboard_boxes = []
    crown_boxes = []

    if baseboard_height > 0 or crown_height > 0:
        for (x, y, direction) in sorted(wall_edges):
            opening_type = opening_by_edge.get((x, y, direction))
            p0, p1, normal = _edge_endpoints(x, y, direction, cell_size)

            # Bottom baseboard: skipped at doors, since the floor-level gap
            # there is open (no wall face for a baseboard to sit against).
            if baseboard_height > 0 and opening_type != "door":
                board = _box_between(
                    p0, p1, normal, trim_thickness,
                    -WALL_FLOOR_OVERLAP, baseboard_height,
                    BASEBOARD_COLOR, offset=trim_offset,
                )
                if board is not None:
                    baseboard_boxes.append(board)

            # Top crown/trim: every wall edge - door and window, too - has
            # solid lintel material right at the ceiling line, so this is
            # never skipped.
            if crown_height > 0:
                crown = _box_between(
                    p0, p1, normal, trim_thickness,
                    wall_height - crown_height, wall_height,
                    BASEBOARD_COLOR, offset=trim_offset,
                )
                if crown is not None:
                    crown_boxes.append(crown)

    # Exported as two separate nodes (not merged into one "baseboards" mesh)
    # so a downstream tool - e.g. the Godot import script - can single out
    # the ceiling trim by name ("top_trim") and treat it differently (an
    # unshaded material, say) from the floor trim, without touching the
    # other. See main.gd's node-name matchers.
    if baseboard_boxes:
        baseboard_mesh = trimesh.util.concatenate(baseboard_boxes)
        scene.add_geometry(baseboard_mesh, node_name="baseboard")
    if crown_boxes:
        crown_mesh = trimesh.util.concatenate(crown_boxes)
        scene.add_geometry(crown_mesh, node_name="top_trim")

    # Everything above is built Z-up (floor in the XY plane, height along Z),
    # which is the natural way to reason about a floor plan. glTF/GLB (and
    # therefore Godot's importer) assume Y-up, so without this the model
    # comes in tipped over on its side. Rotate -90 degrees about X to map
    # Z -> Y (a proper rotation, so normals/winding stay correct).
    up_axis_fix = trimesh.transformations.rotation_matrix(-np.pi / 2, [1, 0, 0])
    scene.apply_transform(up_axis_fix)

    return scene


if __name__ == "__main__":
    import json
    import sys

    if len(sys.argv) < 2:
        print("usage: build_room_glb.py <layout.json> [out.glb]")
        sys.exit(1)

    with open(sys.argv[1], "r") as f:
        layout = json.load(f)

    out_path = sys.argv[2] if len(sys.argv) > 2 else "room.glb"
    scene = build(layout)
    scene.export(out_path)
    print(f"wrote {out_path}")
