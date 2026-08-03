"""
Merge the base room.glb with every furniture/device placed in the Godot
viewer into one single, solid .glb file.

Run this once, after you're done arranging furniture (from anywhere --
paths default to the project root, one level above this script):

    python merge/export_final_glb.py
    python merge/export_final_glb.py --out my_house_final.glb

Reads (both default to the project root):
    room.glb             the empty shell built by room_designer/room_designer_qt.py
    placed_objects.json  {id, path, position[x,y,z], rotation[x,y,z] deg,
                          scale} for every item placed in the Godot app --
                          written by godot_app/scripts/main.gd

Writes:
    final_house.glb (or whatever --out points at) -- one merged scene,
    to-scale, with every source mesh's own materials/colors intact.
"""
import argparse
import json
import os

import numpy as np
import trimesh


def _y_rotation_matrix(degrees_y: float) -> np.ndarray:
    """The Godot placement system (main.gd) only ever rotates a placed
    object about the vertical (Y) axis -- every rotate happens via
    rotate_y() in 45-degree steps, and rotation.x/rotation.z are forced
    back to 0 every frame while placing (see _update_ghost_position). So
    a single-axis rotation here isn't a simplification made for
    convenience, it's what's actually ever produced -- there's no Euler
    rotation-order ambiguity to resolve because X and Z are always zero.
    """
    return trimesh.transformations.rotation_matrix(
        angle=np.radians(degrees_y), direction=[0, 1, 0], point=[0, 0, 0]
    )


def placement_transform(position, rotation_degrees, scale) -> np.ndarray:
    """Reproduces Godot's Node3D transform composition -- translate *
    rotate * scale applied to the object's own local-space geometry --
    as a single 4x4 matrix, matching how main.gd actually placed it
    (position = global_position, rotation_degrees, scale = Vector3.ONE * scl).
    """
    t = trimesh.transformations.translation_matrix(position)
    r = _y_rotation_matrix(rotation_degrees[1])
    s = trimesh.transformations.scale_matrix(scale)
    return t @ r @ s


def _graft_scene(master: trimesh.Scene, sub, transform: np.ndarray, prefix: str):
    """Copy every mesh from `sub` (a Trimesh or a whole Scene) into
    `master`, with `transform` applied on top of whatever local transform
    each mesh already has inside `sub`'s own node graph. This matters for
    multi-mesh assets (a sofa made of several parts, say) whose pieces are
    positioned relative to the asset's own origin -- exactly how Godot
    composes a placed object's transform with its children's."""
    if isinstance(sub, trimesh.Trimesh):
        master.add_geometry(sub, transform=transform, node_name=prefix, geom_name=prefix)
        return

    for node_name in sub.graph.nodes_geometry:
        local_transform, geom_name = sub.graph.get(node_name)
        geometry = sub.geometry[geom_name]
        unique_name = f"{prefix}__{node_name}"
        master.add_geometry(
            geometry,
            transform=transform @ local_transform,
            node_name=unique_name,
            geom_name=unique_name,
        )


def build_final_glb(room_glb_path: str, placed_objects_path: str, output_path: str):
    if not os.path.exists(room_glb_path):
        raise FileNotFoundError(f"Base room GLB not found: {room_glb_path}")
    if not os.path.exists(placed_objects_path):
        raise FileNotFoundError(f"placed_objects.json not found: {placed_objects_path}")

    with open(placed_objects_path, "r", encoding="utf-8") as f:
        placed_objects = json.load(f)

    # Paths in placed_objects.json are stored relative to the project root
    # (the folder placed_objects.json itself lives in) -- see main.gd's
    # _to_relative_path()/_to_absolute_path() -- so that renaming or moving
    # the whole project doesn't strand them. Resolve relative entries
    # against that folder, not the current working directory, so this
    # script works regardless of where it's invoked from. Older entries
    # that still have a full absolute path are left untouched.
    assets_root = os.path.dirname(os.path.abspath(placed_objects_path))

    master = trimesh.Scene()

    room = trimesh.load(room_glb_path, force="scene")
    _graft_scene(master, room, np.eye(4), "room")

    skipped = []
    for i, entry in enumerate(placed_objects):
        raw_path = entry.get("path", "")
        glb_path = (
            raw_path if os.path.isabs(raw_path) else os.path.join(assets_root, raw_path)
        ) if raw_path else ""
        if not glb_path or not os.path.exists(glb_path):
            skipped.append(entry.get("id", f"#{i}"))
            continue

        transform = placement_transform(
            entry.get("position", [0, 0, 0]),
            entry.get("rotation", [0, 0, 0]),
            entry.get("scale", 1.0),
        )
        obj = trimesh.load(glb_path, force="scene")
        placement_id = entry.get("id", f"obj{i}")
        _graft_scene(master, obj, transform, f"placed_{placement_id}")

    master.export(output_path)
    return output_path, len(placed_objects) - len(skipped), skipped


def main():
    # This script lives in merge/, one level inside the project -- room.glb,
    # placed_objects.json, and the default output location are all shared
    # data files that live at the project root, one level up from here.
    project_root = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--room", default=os.path.join(project_root, "room.glb"))
    parser.add_argument("--placed", default=os.path.join(project_root, "placed_objects.json"))
    parser.add_argument("--out", default=os.path.join(project_root, "final_house.glb"))
    args = parser.parse_args()

    output_path, placed_count, skipped = build_final_glb(args.room, args.placed, args.out)
    print(f"Merged {placed_count} placed object(s) into the room.")
    if skipped:
        print(f"Skipped {len(skipped)} placement(s) -- source .glb not found: {skipped}")
    print(f"Exported: {output_path}")


if __name__ == "__main__":
    main()
