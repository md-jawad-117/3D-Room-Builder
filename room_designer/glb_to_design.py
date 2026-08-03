"""
Reverse-engineers a room design from a .glb built by build_room_glb.py --
the inverse of that module's build(layout) function.

What's fully recoverable from the geometry: cell size, wall height, wall
thickness, the complete floor footprint, every wall edge's position, and
whether each edge is a plain wall, a door, or a window (each has a distinct,
deterministic box arrangement -- see build_room_glb.py's docstring).

What's NOT recoverable, because it was never stored in the GLB in the first
place: individual room *names*, and which original room each floor cell
belonged to. Two rooms drawn touching with no wall between them are merged
into one continuous floor region before export -- there's no boundary left
in the geometry to tell them apart. Room boundaries are instead
reconstructed as connected components of floor cells separated by explicit
walls, which is exactly this app's own rule for "one open space" vs "two
rooms" (see model.py's interior_candidate_edges), so the boundaries
themselves come back correct; only the custom names are lost (reconstructed
rooms are just labeled "Room 1", "Room 2", ...).
"""
import numpy as np
import trimesh


def _undo_up_axis_fix(scene):
    """build_room_glb.build() rotates -90 deg about X at the very end to
    convert Z-up authoring space to glTF's Y-up convention. Undo that here
    so every box below can be decoded in that same original Z-up,
    floor-in-the-XY-plane space."""
    fix = trimesh.transformations.rotation_matrix(np.pi / 2, [1, 0, 0])
    scene.apply_transform(fix)
    return scene


def _box_bounds(scene, node_name):
    """Per-box (min, max) bounds for a named node, as an (N, 2, 3) array --
    or an (0, 2, 3) array if that node isn't in this scene at all (e.g. a
    design with no doors/windows has no "window_frames" node).

    Every box in these meshes came from trimesh.creation.box(), which
    always produces exactly 8 vertices, and build_room_glb.py concatenates
    them via trimesh.util.concatenate(), which never welds or reorders
    vertices -- confirmed to survive a real .glb export/import round trip
    unchanged (a real house's floor mesh has exactly 8 * cell_count
    vertices, in order). So each contiguous run of 8 vertices is exactly
    one box, and its bounds can be read with a single vectorized reshape
    instead of trimesh's mesh.split(only_watertight=False), which does a
    full per-component connectivity analysis and is dramatically slower --
    minutes vs a fraction of a second on a large, many-roomed house.

    Node names ("floor", "walls", ...) live in the scene graph, not as
    scene.geometry dict keys -- after a round trip through the actual .glb
    file format, geometry keys are auto-generated ("geometry_0", ...) and
    no longer match the node name, so this resolves through the graph
    rather than indexing scene.geometry directly.
    """
    if node_name not in scene.graph.nodes:
        return np.empty((0, 2, 3))
    _transform, geometry_name = scene.graph.get(node_name)
    if geometry_name is None or geometry_name not in scene.geometry:
        return np.empty((0, 2, 3))

    vertices = scene.geometry[geometry_name].vertices
    if len(vertices) == 0:
        return np.empty((0, 2, 3))
    if len(vertices) % 8 != 0:
        raise ValueError(
            f"'{node_name}' node has {len(vertices)} vertices, not a "
            "multiple of 8 -- this doesn't look like a .glb built by "
            "build_room_glb.py (every box it creates has exactly 8 "
            "vertices, never welded together)."
        )

    boxes = np.asarray(vertices).reshape(-1, 8, 3)
    return np.stack([boxes.min(axis=1), boxes.max(axis=1)], axis=1)


def _infer_cell_size(floor_bounds):
    extents = floor_bounds[:, 1, :2] - floor_bounds[:, 0, :2]
    sizes = np.round(extents.min(axis=1), 6)
    values, counts = np.unique(sizes, return_counts=True)
    return float(values[np.argmax(counts)])


def _extract_cells(floor_bounds, cell_size):
    centroids = (floor_bounds[:, 0, :2] + floor_bounds[:, 1, :2]) / 2.0
    xs = np.round(centroids[:, 0] / cell_size - 0.5).astype(int)
    ys = np.round(centroids[:, 1] / cell_size - 0.5).astype(int)
    return set(zip(xs.tolist(), ys.tolist()))


def _infer_wall_thickness(edge_bounds):
    if len(edge_bounds) == 0:
        return 0.1
    extents = edge_bounds[:, 1, :2] - edge_bounds[:, 0, :2]
    thicknesses = np.round(extents.min(axis=1), 6)
    values, counts = np.unique(thicknesses, return_counts=True)
    return float(values[np.argmax(counts)])


def _decode_edges(bounds, cell_size):
    """Vectorized recovery of (x, y, direction, z_bottom, z_top) for every
    box at once -- inverts _edge_endpoints()/_box_between() in
    build_room_glb.py. A box's long axis (~cell_size) tells us S (spans X)
    vs E (spans Y); its min corner on the offset axis lands exactly on the
    (y+1) or (x+1) boundary since build_room_glb.py's normal-offset for
    plain walls/openings is applied symmetrically around that corner."""
    xmin, ymin = bounds[:, 0, 0], bounds[:, 0, 1]
    xmax, ymax = bounds[:, 1, 0], bounds[:, 1, 1]
    zmin, zmax = bounds[:, 0, 2], bounds[:, 1, 2]
    dx, dy = xmax - xmin, ymax - ymin

    is_s = dx >= dy
    x = np.where(
        is_s,
        np.round((xmin + xmax) / 2.0 / cell_size - 0.5),
        np.round(xmin / cell_size) - 1,
    ).astype(int)
    y = np.where(
        is_s,
        np.round(ymin / cell_size) - 1,
        np.round((ymin + ymax) / 2.0 / cell_size - 0.5),
    ).astype(int)
    direction = np.where(is_s, "S", "E")

    return x, y, direction, zmin, zmax


def _classify_edges(wall_bounds, window_bounds, cell_size, wall_height):
    """Groups every wall/door/window box by the canonical edge it sits on,
    then classifies that edge by which Z-ranges are present -- exactly
    inverting the three cases build_room_glb.build() can produce."""
    by_edge = {}
    for bounds in (wall_bounds, window_bounds):
        if len(bounds) == 0:
            continue
        xs, ys, dirs, z0s, z1s = _decode_edges(bounds, cell_size)
        for x, y, d, z0, z1 in zip(xs.tolist(), ys.tolist(), dirs.tolist(), z0s.tolist(), z1s.tolist()):
            by_edge.setdefault((x, y, d), []).append((z0, z1))

    wall_edges = []
    opening_edges = []
    height_tolerance = max(wall_height * 0.01, 1e-4)

    for (x, y, direction), spans in by_edge.items():
        spans.sort()
        # Every case below -- plain wall, door, or window -- sits on what
        # the model considers a wall edge (set_opening() requires the edge
        # already be one before a door/window can be placed on it), so all
        # three add to wall_edges. Whether that actually needs to be an
        # *explicit* interior wall entry, versus an automatic exterior
        # boundary that needs no explicit entry at all, is sorted out by
        # the interior/exterior filter the caller applies afterward.
        wall_edges.append({"x": x, "y": y, "dir": direction})
        if len(spans) == 1:
            z0, _z1 = spans[0]
            if z0 > height_tolerance:
                opening_edges.append({"x": x, "y": y, "dir": direction, "type": "door"})
        else:
            # Sill + lintel with a gap between -> a window.
            opening_edges.append({"x": x, "y": y, "dir": direction, "type": "window"})

    return wall_edges, opening_edges


def _group_rooms(cell_set, interior_wall_edges):
    """Union-Find over floor cells: two touching cells are the same room
    unless an explicit wall sits on their shared edge -- the same rule the
    app already uses everywhere else to decide "one open space" vs "two
    rooms" (see model.py's interior_candidate_edges)."""
    parent = {c: c for c in cell_set}

    def find(c):
        while parent[c] != c:
            parent[c] = parent[parent[c]]
            c = parent[c]
        return c

    def union(a, b):
        ra, rb = find(a), find(b)
        if ra != rb:
            parent[ra] = rb

    for (x, y) in cell_set:
        for direction, neighbor in (("S", (x, y + 1)), ("E", (x + 1, y))):
            if neighbor in cell_set and (x, y, direction) not in interior_wall_edges:
                union((x, y), neighbor)

    groups = {}
    for c in cell_set:
        groups.setdefault(find(c), []).append(c)
    return list(groups.values())


def reconstruct_design_from_glb(glb_path):
    """Returns a dict shaped exactly like DesignModel.to_design_dict(),
    loadable straight through DesignModel.load_design_dict()."""
    scene = trimesh.load(glb_path, force="scene")
    _undo_up_axis_fix(scene)

    floor_bounds = _box_bounds(scene, "floor")
    if len(floor_bounds) == 0:
        raise ValueError(
            f"No 'floor' node found in {glb_path} -- is this a .glb built by "
            "this pipeline's Room Designer?"
        )

    cell_size = _infer_cell_size(floor_bounds)
    cell_set = _extract_cells(floor_bounds, cell_size)

    wall_bounds = _box_bounds(scene, "walls")
    window_bounds = _box_bounds(scene, "window_frames")
    combined_bounds = (
        np.concatenate([wall_bounds, window_bounds], axis=0)
        if len(wall_bounds) or len(window_bounds) else wall_bounds
    )
    wall_thickness = _infer_wall_thickness(combined_bounds)
    wall_height = float(combined_bounds[:, 1, 2].max()) if len(combined_bounds) else 2.8

    wall_edges, opening_edges = _classify_edges(wall_bounds, window_bounds, cell_size, wall_height)

    def is_interior(x, y, direction):
        neighbor = (x, y + 1) if direction == "S" else (x + 1, y)
        return (x, y) in cell_set and neighbor in cell_set

    interior_walls = [w for w in wall_edges if is_interior(w["x"], w["y"], w["dir"])]
    interior_wall_edge_set = {(w["x"], w["y"], w["dir"]) for w in interior_walls}

    room_groups = _group_rooms(cell_set, interior_wall_edge_set)

    rooms = []
    for i, cells in enumerate(sorted(room_groups, key=lambda g: min(g)), start=1):
        xs = [c[0] for c in cells]
        ys = [c[1] for c in cells]
        gx, gy = min(xs), min(ys)
        gw, gh = max(xs) - gx + 1, max(ys) - gy + 1
        is_rect = len(cells) == gw * gh
        rooms.append({
            "name": f"Room {i}",
            "isRect": is_rect,
            "cells": [[x, y] for (x, y) in sorted(cells)],
        })

    max_x = max(x for x, _ in cell_set)
    max_y = max(y for _, y in cell_set)

    return {
        "settings": {
            "areaWidth": (max_x + 1) * cell_size,
            "areaDepth": (max_y + 1) * cell_size,
            "cellSize": cell_size,
            "wallHeight": wall_height,
            "wallThickness": wall_thickness,
        },
        "rooms": rooms,
        "walls": interior_walls,
        "openings": opening_edges,
    }


if __name__ == "__main__":
    import json
    import sys

    if len(sys.argv) < 2:
        print("usage: glb_to_design.py <room.glb> [out.json]")
        sys.exit(1)

    design = reconstruct_design_from_glb(sys.argv[1])
    out_path = sys.argv[2] if len(sys.argv) > 2 else "room_design.json"
    with open(out_path, "w", encoding="utf-8") as f:
        json.dump(design, f, indent=2)
    print(f"Reconstructed {len(design['rooms'])} room(s), wrote {out_path}")
