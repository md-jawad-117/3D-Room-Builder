# 🏠 3D Room Builder: Design, Populate, Export

<p align="center">
  <img src="https://img.shields.io/badge/python-3.12-blue" alt="Python">
  <img src="https://img.shields.io/badge/UI-PyQt6-orange" alt="PyQt6">
  <img src="https://img.shields.io/badge/engine-Godot%204.7-478cbf" alt="Godot">
  <img src="https://img.shields.io/badge/geometry-trimesh-brightgreen" alt="trimesh">
  <img src="https://img.shields.io/badge/format-glTF%2FGLB-9cf" alt="glTF/GLB">
</p>

Tired of blocking out a test environment for your robot one primitive cube at a time? 🤖 Draw the floor plan, drop in the props, hit export, and you've got a clean, to-scale `.glb` ready for a wheeled robot, a drone, or just a walkthrough.

A two-part pipeline that turns a hand-drawn floor plan into a to-scale, walkable 3D environment, and can merge everything you place in it into a single final `.glb` file. Built around three ideas: 🎨 non-technical, drag-and-drop floor plan design, 📏 accurate real-world scale throughout (meters, not arbitrary units), and 📦 a plain `.glb` as the interchange format at every handoff, so the output isn't locked to any one engine.

---

## 🧩 What this actually is

There are two independent applications that hand off to each other through plain files on disk: no network connection, no shared process, nothing that has to run at the same time as the other.

**🖊️ The Room Designer** (`room_designer_qt.py`, PyQt6): draw rooms, walls, doors, and windows on a grid-snapped canvas (similar to the Samsung SmartThings "Edit Map View" tool), set the real-world area size and cell precision, and click **Build GLB**. This produces `room.glb`: a scaled, colored 3D mesh of the empty shell (floor, walls, baseboards, window/door openings), with no furniture in it yet.

![Room Designer screenshot](Resources/room_designer_demo.png)

**🚶 The Godot Viewer** (`godot_app/`): loads `room.glb`, drops you in as a first-person walking character, and lets you place furniture/devices from the `Furnitures/` and `Devices/` folders using a keyboard-driven menu. Every placement (which file, position, rotation, scale) is saved to `placed_objects.json` and reloaded automatically next time you open the app.

![Godot Viewer screenshot](Resources/godot_viewer_demo.png)

**🔗 The merge step** (`export_final_glb.py`): once you're done arranging things, run this once. It reads `room.glb` + `placed_objects.json` and bakes everything into a single `final_house.glb`: one solid mesh with the room shell and every placed object combined at their exact recorded positions, ready to hand off anywhere a `.glb` is useful.

![Merge / export demo](Resources/merge_export_demo.gif)

Nothing here is proprietary or locked together: at every step the handoff is just a `.glb` file or a `.json` file sitting on disk. You could stop after the first step and use `room.glb` in something that isn't Godot at all.

---

## 🚀 Step-by-step: designing and populating a room

### 1. 🖊️ Design the room

- Install dependencies (one time):
  ```
  pip install -r requirements.txt
  ```
- Run the designer:
  ```
  python room_designer_qt.py
  ```
- Set the real-world **area size**, **cell size** (grid precision), **wall height**, and **wall thickness** in the always-visible settings panel (no separate setup screen, it stays next to the canvas the whole time).
- Use the tool palette to draw rectangular or freeform **rooms**. Two rooms placed touching each other merge into one open space automatically, a wall only appears where you explicitly draw one on the shared edge.
- Add **walls** (room dividers), **doors** (a true full-height gap, no geometry), and **windows** (a real hollow opening, sill + lintel, not a solid colored block) by clicking edges in the corresponding tool mode.
- Click **Build GLB**. This auto-saves straight to `room.glb` in this same folder, no save dialog, since that fixed location is the only place the Godot viewer actually looks.

### 2. 🚶 Populate it in Godot

![Populating the room in Godot](Resources/populate_godot_demo.gif)

- Open `godot_app/project.godot` in Godot 4.x and press **F5**. 🎮
- Walk around and place furniture/devices from the menu, every confirmed placement is written to `placed_objects.json` immediately (see the full control table below).
- Already placed something and want one last tweak? You don't need to be in placement mode for that, just look directly at it: the same rotate / resize / nudge / raise-lower controls work on anything already placed, plus `X` to remove it outright or `M` to pick it back up and move it somewhere else.
- Close Godot whenever, reopening it reloads everything exactly as you left it, and the player's spawn point is computed fresh from the current house's shape/size (not a fixed coordinate), searching for a spot clear of both the house structure and anything already placed, so this stays safe even for a very differently-shaped/sized house or a room that's already cluttered with furniture from a previous session.

**🎮 Godot controls**

| Input | Action | When |
|---|---|---|
| `W` `A` `S` `D` | Move | Always |
| Mouse | Look around | Always |
| `Space` | Jump | Always |
| `Esc` | Release / recapture the mouse cursor | Always |
| `.` | Open/close the furniture / Devices menu | Always |
| `1`-`9` | Select an item on the current page | Furniture / Devices menu open |
| `Tab` | Switch category (Furniture / Devices) | Furniture / Devices menu open |
| `[` / `]` | Previous / next page | Furniture / Devices menu open |
| `F` | Confirm placement | Placing an object |
| `Q` | Cancel placement | Placing an object |
| `R` | Rotate 30° | Placing, or looking at an already-placed object |
| Mouse wheel | Resize | Placing, or looking at an already-placed object |
| Arrow keys | Nudge position | Placing, or looking at an already-placed object |
| `Page Up` / `Page Down` | Raise / lower | Placing, or looking at an already-placed object |
| `X` | Remove the object | Looking at an already-placed object |
| `M` | Pick it back up to move it | Looking at an already-placed object |

### 3. 🔗 Export the final GLB

- When you're done arranging everything, run the merge step once:
  ```
  python export_final_glb.py
  ```
- This writes `final_house.glb`: the room and every placed object baked into one file, at their exact positions, each keeping its own source materials/colors. ✅ Pass `--out my_name.glb` to change the output filename, or `--room`/`--placed` to point it at different source files.

---

## 🗂️ File structure

```
3d build/
│
├── requirements.txt         PyQt6, numpy, trimesh -- pip install -r requirements.txt
│
│  ── Part 1: Room Designer (PyQt6) ──────────────────────────────
├── room_designer_qt.py     entry point, run this to design a floor plan
├── canvas.py               the drag/resize/draw canvas (QGraphicsView)
├── model.py                DesignModel: grid, rooms, walls, openings, undo
├── build_room_glb.py       pure geometry: layout dict -> trimesh -> .glb
│                           (this file is intentionally never touched,
│                           it was validated independently and every other
│                           part just calls build_room_glb.build(layout))
│
│  ── Part 2: Godot Viewer ────────────────────────────────────────
├── godot_app/
│   ├── project.godot
│   ├── scenes/Main.tscn
│   └── scripts/
│       ├── main.gd         loads room.glb, furniture placement system,
│       │                   spawn-point logic, persistence
│       ├── player.gd       first-person movement/camera/mouse capture
│       └── ui.gd           on-screen prompts, furniture menu overlay
│
│  ── Asset libraries used by the Godot Viewer ───────────────────
├── Furnitures/              13 .glb models (sofa, bed, wardrobe, ...)
├── Devices/                 18 .glb models (AC unit, TV, switchboard, ...)
├── Textures/                Wall_1.png, Floor_3.png, applied to the
│                            room shell's wall/floor meshes at load time
│
│  ── Reference material ──────────────────────────────────────────
├── Resources/               demo GIFs, screenshots, reference media
│                            (not read by any code)
│
│  ── Merge script ────────────────────────────────────────────────
└── export_final_glb.py     run once you're done placing
```

---

## 📍 Where things actually live

A quick map of every important file/folder before diving into code-level detail below: what it is, and where.

| File / Folder | What it is |
|---|---|
| `room.glb` | The empty room shell. Built by the Room Designer, loaded by the Godot Viewer. Lives at the project root. |
| `placed_objects.json` | Every furniture/device placement: path, position, rotation, scale. Lives at the project root. |
| `final_house.glb` | The merged final output: room + everything placed, baked into one file. Lives at the project root. |
| `Furnitures/` | `.glb` models offered in the Godot Viewer's "Furniture" menu category. |
| `Devices/` | `.glb` models offered in the Godot Viewer's "Devices" menu category. |
| `Textures/Wall_1.png`, `Textures/Floor_3.png` | Applied to the room shell's wall/floor meshes when it loads. |
| `Resources/` | Demo GIFs, screenshots, reference media for this README. Not read by any code. |
| `godot_app/` | The Godot project itself: `project.godot`, `scenes/`, `scripts/`. |

---

## 🔧 Where the automation lives (and where to change it if you need to)

Everything below resolves itself automatically, none of this needs touching for normal use. It's listed here so that if you ever *do* want to repoint something (a different asset folder, a renamed output file, running this from a different structure), you know exactly where to look instead of hunting through the whole codebase.

| What | Where | What it controls |
|---|---|---|
| `_repo_root` | `godot_app/scripts/main.gd`, line 11 | The single source of truth for "where is this project on disk." Computed as `ProjectSettings.globalize_path("res://").path_join("..")`, i.e. one folder above `godot_app/`. Every path below is built from this, so moving/renaming the whole project folder, or cloning it to a different drive, needs **zero** edits anywhere. |
| `ROOM_GLB_PATH` | `main.gd`, line 13 | Which `.glb` the viewer loads on startup. Change this if you want to load a specifically-named file instead of `room.glb`. |
| `FURNITURES_DIR` / `DEVICES_DIR` | `main.gd`, lines 20-21 | Which folders populate the two furniture-menu categories. Point these anywhere to swap in a different asset library entirely. |
| `PLACED_OBJECTS_FILE` | `main.gd`, line 22 | Where placements are saved/loaded. Point this at a different filename if you want multiple saved layouts for the same room (e.g. `layout_A.json`, `layout_B.json`). |
| `WALL_TEXTURE_PATH` / `FLOOR_TEXTURE_PATH` | `main.gd`, lines 85, 91 | Which texture files get applied to wall/floor meshes at load. Swap in different images from `Textures/` (or elsewhere) here. |
| Auto-save destination | `room_designer_qt.py`, `build_glb()` | Currently hardcoded to save as `room.glb` next to this script. Change the `path = os.path.join(...)` line if you want a different filename or to bring back a manual save dialog. |
| Merge script defaults | `export_final_glb.py`, `main()` | `--room` / `--placed` / `--out` all default to files sitting next to this script (`here = os.path.dirname(os.path.abspath(__file__))`). Override any of them per-run from the command line, or edit the defaults directly. |

**None of the above are absolute paths anymore.** They're either computed from the project's own location on disk, or from each script's own `__file__`. That was a deliberate fix: this project used to have literal hardcoded drive paths (`E:/...`) in six places in `main.gd`, which meant anyone who cloned the repo to a different drive or folder name got file-not-found errors until they manually edited every one. Verified by copying the whole project to a completely different path and confirming it still ran correctly with no edits. 🧪

Placements in `placed_objects.json` are stored the same way, relative to the project root rather than an absolute path, so renaming or moving the project folder later doesn't strand a previously-saved layout either.

---

## 🌍 Used in the wild

This same room-design-to-GLB pipeline was already used to build [**NaviDrone: Autonomous Indoor Exploration**](https://github.com/md-jawad-117/NaviDrone_Autonomous_Indoor_Exploration), a real project putting the exported environment to work.
