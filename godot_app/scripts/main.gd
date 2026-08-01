extends Node3D

var living_room_light: OmniLight3D
var _house_node: Node3D

# Everything below is resolved relative to the project's own location on
# disk instead of a hardcoded absolute path, so cloning this repo anywhere
# (any drive, any folder name) just works with no manual path editing.
# godot_app/ is one level inside the repo -- Furnitures/, Devices/,
# Textures/, room.glb and placed_objects.json all live in its parent.
var _repo_root: String = ProjectSettings.globalize_path("res://").path_join("..").simplify_path()

var ROOM_GLB_PATH: String = _repo_root.path_join("room.glb")

# placed_objects.json stores paths relative to _repo_root (e.g.
# "Furnitures/sofa.glb") instead of an absolute path, so it keeps working
# after the project folder gets renamed or moved -- an absolute path baked
# into the JSON at save time doesn't update itself when that happens later,
# unlike the res://-derived constants above. Old save files written before
# this existed still have absolute paths in them; _to_absolute_path() below
# passes those through unchanged (is_absolute_path() catches them) so
# nothing breaks, and the next save silently upgrades them to relative.
func _to_relative_path(abs_path: String) -> String:
	if abs_path.begins_with(_repo_root):
		var rel = abs_path.substr(_repo_root.length())
		return rel.lstrip("/")
	return abs_path

func _to_absolute_path(path: String) -> String:
	if path.is_absolute_path():
		return path
	return _repo_root.path_join(path)


# ── Object placement system (keyboard-driven) ────────────────────────────
# Press . to toggle furniture menu, 1-9 to select, Tab to switch category,
# [ / ] to page, F to place, R to rotate, Q to cancel. No mouse release
# needed — all keyboard-driven inside Godot.
var FURNITURES_DIR: String = _repo_root.path_join("Furnitures")
var DEVICES_DIR: String = _repo_root.path_join("Devices")
var PLACED_OBJECTS_FILE: String = _repo_root.path_join("placed_objects.json")
# Categories are scanned live from disk in _ready() (see _scan_furniture_categories)
# instead of being hardcoded here, so newly dropped-in GLB files show up
# automatically without needing a code change every time the asset folders grow.
var CATEGORIES: Array = [
	{"name": "Furniture", "dir": FURNITURES_DIR},
	{"name": "Devices", "dir": DEVICES_DIR}
]
const ITEMS_PER_PAGE: int = 9  # matches number keys 1-9
var _category_items: Array = []  # Array[Array[String]] — filenames per category, populated in _ready()
var _current_category_index: int = 0
var _current_page: int = 0
var _furniture_menu_visible: bool = false
var _placement_mode: bool = false
var _ghost_node: Node3D = null
var _current_object_path: String = ""
var _placed_objects: Array = []  # in-memory list of {path, position, rotation, scale}
var _placed_objects_container: Node3D = null

# ── Moving an already-placed object (see _move_targeted_object) ─────────
# Set only while _ghost_node is an EXISTING object picked back up for moving
# (as opposed to a fresh item from the furniture menu). Its persisted entry
# is deliberately left in _placed_objects until the move is confirmed, so
# _cancel_placement can restore it exactly instead of destroying real
# furniture just because the player pressed Q.
var _moving_original_id: String = ""
var _moving_original_position: Vector3 = Vector3.ZERO
var _moving_original_rotation_degrees: Vector3 = Vector3.ZERO
var _moving_original_scale: float = 1.0

# ── Placement scaling ────────────────────────────────────────────────────
# GLB files have inconsistent authoring scales. We auto-normalize each ghost
# to a target height (~1.5m) on load, then let the player fine-tune with the
# mouse wheel. The base AABB is in model units; the displayed height is
# base_height × current_scale_factor.
var _placement_base_aabb: AABB = AABB()
# Manual fine-adjustment offset (arrow keys) added on top of the crosshair
# raycast target, so the player can nudge the ghost the last few centimeters
# against a wall/corner without fighting raycast instability at shallow
# viewing angles. Reset to zero at the start of each new placement.
var _ghost_manual_offset: Vector3 = Vector3.ZERO
const GHOST_NUDGE_SPEED: float = 1.0  # meters/second while an arrow key is held
# Smoothed wall-clearance push (see _rotated_half_extent). Lerped toward the
# newly computed push each frame instead of applied instantly, so that near a
# corner — where the forward raycast can flip between two walls whose normals
# point in totally different directions from one frame to the next — the
# ghost eases between the two instead of teleporting. Reset to zero at the
# start of each new placement.
var _ghost_wall_push: Vector3 = Vector3.ZERO
var _placement_base_scale: float = 1.0  # auto-normalize factor applied on load
var _placement_scale_factor: float = 1.0  # player-adjusted multiplier (wheel)
const PLACEMENT_TARGET_HEIGHT: float = 1.5  # meters — auto-normalize target
const PLACEMENT_SCALE_MIN: float = 0.1
const PLACEMENT_SCALE_MAX: float = 5.0

# One-shot flags set by _unhandled_input when mouse wheel is scrolled during
# placement mode. Consumed and reset in _handle_placement_input().
var _mouse_wheel_up: bool = false
var _mouse_wheel_down: bool = false

const MODEL_SCALE = 1.0
const USE_WALL_TEXTURE = true
const WALL_COLOR = Color(0.88, 0.83, 0.74)
var WALL_TEXTURE_PATH: String = _repo_root.path_join("Textures/Wall_1.png")
const WALL_TEXTURE_REPEAT = Vector2(0.6, 0.6)
const CEILING_COLOR = Color(0.90, 0.87, 0.79)
const BASEBOARD_COLOR = Color(0.45, 0.41, 0.37)
const WINDOW_FRAME_COLOR = Color(0.45, 0.41, 0.37)
const FLOOR_COLOR = Color(0.45, 0.28, 0.15)
var FLOOR_TEXTURE_PATH: String = _repo_root.path_join("Textures/Floor_3.png")
const FLOOR_TEXTURE_REPEAT = Vector2(0.3, 0.3)

func _ready():
	_setup_input()
	_setup_environment()
	_scan_furniture_categories()
	_load_house_from_path(ROOM_GLB_PATH)

func _load_house_from_path(path: String):
	print("Loading house from: ", path)
	var gltf = GLTFDocument.new()
	var state = GLTFState.new()
	var err = gltf.append_from_file(path, state)
	if err == OK:
		var house_node = gltf.generate_scene(state)
		house_node.name = "House"
		house_node.scale = Vector3.ONE * MODEL_SCALE

		_house_node = house_node
		add_child(house_node)
		_apply_wall_color(house_node)
		_apply_ceiling_color(house_node)
		_apply_baseboard_color(house_node)
		_apply_window_color(house_node)
		_apply_floor_color(house_node)
		
		# Generate collisions for all meshes
		_generate_collisions(house_node)

		# Now that house is loaded, spawn everything else
		_spawn_basic_lights()
		_spawn_ui()

		# Load any previously placed objects from the persistence file
		# BEFORE spawning the player -- _compute_spawn_position() checks
		# for a spot clear of existing furniture, which only works if that
		# furniture (and its collision) already exists to check against.
		_load_placed_objects()

		# Wait one physics frame so every collision shape just created above
		# (house structure + every placed object) is actually registered
		# with the physics server before _compute_spawn_position() queries
		# it -- querying in the same frame shapes are added can silently
		# miss them and report a spot as "clear" when it isn't.
		await get_tree().physics_frame
		_spawn_player()
	else:
		push_error("Failed to load GLTF file")


func _apply_wall_color(node: Node, texture_path: String = "", repeat: Vector2 = WALL_TEXTURE_REPEAT):
	var use_path = texture_path if not texture_path.is_empty() else (WALL_TEXTURE_PATH if USE_WALL_TEXTURE else "")
	var wall_texture = _load_texture(use_path) if not use_path.is_empty() else null
	if node is MeshInstance3D:
		var node_name := node.name.to_lower()
		if _looks_like_wall_mesh(node_name):
			if wall_texture:
				_apply_wall_texture_to_mesh(node, wall_texture, repeat)
			else:
				if not use_path.is_empty():
					push_warning("Wall texture could not be loaded from: " + use_path)
				_apply_solid_color_to_mesh(node, WALL_COLOR)
	for child in node.get_children():
		_apply_wall_color(child, texture_path, repeat)

func _looks_like_wall_mesh(node_name: String) -> bool:
	return node_name.contains("wall") or node_name.contains("interior") or node_name.contains("surface")

func _apply_wall_texture_to_mesh(mesh_node: MeshInstance3D, wall_texture: Texture2D, repeat: Vector2):
	if not mesh_node.mesh:
		return
	var surface_count := mesh_node.mesh.get_surface_count()
	for surface_idx in range(surface_count):
		mesh_node.set_surface_override_material(surface_idx, _create_wall_shader_material(wall_texture, repeat))

func _create_wall_shader_material(wall_texture: Texture2D, repeat: Vector2) -> ShaderMaterial:
	var shader := Shader.new()
	shader.code = """
shader_type spatial;
render_mode diffuse_burley, specular_schlick_ggx;

uniform sampler2D wall_tex : source_color, repeat_enable, filter_linear_mipmap_anisotropic;
uniform vec2 tile_scale = vec2(3.5, 3.5);

varying vec3 world_pos;

void vertex() {
	world_pos = (MODEL_MATRIX * vec4(VERTEX, 1.0)).xyz;
}

void fragment() {
	vec3 face_normal = normalize(cross(dFdx(world_pos), dFdy(world_pos)));
	vec3 n = abs(face_normal);
	vec3 blend = n / (n.x + n.y + n.z + 0.00001);

	vec2 uv_x = abs(fract(world_pos.zy * tile_scale) * 2.0 - 1.0);
	vec2 uv_z = abs(fract(world_pos.xy * tile_scale) * 2.0 - 1.0);
	vec2 uv_y = abs(fract(world_pos.xz * tile_scale) * 2.0 - 1.0);

	vec3 col_x = texture(wall_tex, uv_x).rgb;
	vec3 col_y = texture(wall_tex, uv_y).rgb;
	vec3 col_z = texture(wall_tex, uv_z).rgb;

	ALBEDO = col_x * blend.x + col_y * blend.y + col_z * blend.z;
	ROUGHNESS = 1.0;
	METALLIC = 0.0;
	SPECULAR = 0.0;
}
"""
	var mat := ShaderMaterial.new()
	mat.shader = shader
	mat.set_shader_parameter("wall_tex", wall_texture)
	mat.set_shader_parameter("tile_scale", repeat)
	return mat

func _apply_ceiling_color(node: Node):
	if node is MeshInstance3D:
		var node_name := node.name.to_lower()
		if _looks_like_ceiling_mesh(node_name):
			_apply_solid_color_to_mesh(node, CEILING_COLOR)
	for child in node.get_children():
		_apply_ceiling_color(child)

func _looks_like_ceiling_mesh(node_name: String) -> bool:
	return node_name.contains("ceiling") or node_name.contains("roof")

func _apply_baseboard_color(node: Node):
	if node is MeshInstance3D:
		var node_name := node.name.to_lower()
		if _looks_like_baseboard_mesh(node_name):
			_apply_solid_color_to_mesh(node, BASEBOARD_COLOR)
	for child in node.get_children():
		_apply_baseboard_color(child)

func _looks_like_baseboard_mesh(node_name: String) -> bool:
	return node_name.contains("baseboard")

func _apply_window_color(node: Node):
	if node is MeshInstance3D:
		var node_name := node.name.to_lower()
		if _looks_like_window_mesh(node_name):
			_apply_solid_color_to_mesh(node, WINDOW_FRAME_COLOR)
	for child in node.get_children():
		_apply_window_color(child)

func _looks_like_window_mesh(node_name: String) -> bool:
	return node_name.contains("window") or node_name.contains("door")

func _apply_floor_color(node: Node, texture_path: String = "", repeat: Vector2 = FLOOR_TEXTURE_REPEAT):
	var use_path = texture_path if not texture_path.is_empty() else FLOOR_TEXTURE_PATH
	var floor_texture = _load_texture(use_path)
	if node is MeshInstance3D:
		var node_name := node.name.to_lower()
		if _looks_like_floor_mesh(node_name):
			if floor_texture:
				_apply_texture_to_mesh_tiled(node, floor_texture, repeat)
			else:
				push_warning("Floor texture could not be loaded from: " + use_path)
				_apply_solid_color_to_mesh(node, FLOOR_COLOR)
	for child in node.get_children():
		_apply_floor_color(child, texture_path, repeat)

func _load_texture(path: String) -> Texture2D:
	if not FileAccess.file_exists(path):
		return null
	var image := Image.load_from_file(path)
	if image == null or image.is_empty():
		return null
	return ImageTexture.create_from_image(image)

func _apply_texture_to_mesh_tiled(mesh_node: MeshInstance3D, tex: Texture2D, repeat: Vector2):
	if not mesh_node.mesh:
		return
	var mat := StandardMaterial3D.new()
	mat.albedo_texture = tex
	mat.uv1_triplanar = true
	mat.uv1_scale = Vector3(repeat.x, repeat.y, repeat.x)
	mat.roughness = 1.0
	mat.metallic = 0.0
	mat.specular = 0.0
	var surface_count := mesh_node.mesh.get_surface_count()
	for surface_idx in range(surface_count):
		mesh_node.set_surface_override_material(surface_idx, mat)

func _looks_like_floor_mesh(node_name: String) -> bool:
	return node_name.contains("floor") or node_name.contains("ground")

func _apply_solid_color_to_mesh(mesh_node: MeshInstance3D, color: Color):
	if not mesh_node.mesh:
		return
	var mat := StandardMaterial3D.new()
	mat.albedo_color = color
	mat.roughness = 1.0
	mat.metallic = 0.0
	mat.specular = 0.0
	var surface_count := mesh_node.mesh.get_surface_count()
	for surface_idx in range(surface_count):
		mesh_node.set_surface_override_material(surface_idx, mat)

func _generate_collisions(node: Node):
	# Guard against MeshInstance3D nodes that have no mesh assigned —
	# calling create_trimesh_collision() on those pushes an error and can
	# abort the calling function (e.g. _confirm_placement), leaving the
	# placement ghost stuck in _ghost_node and following the camera forever.
	if node is MeshInstance3D and node.mesh != null:
		node.create_trimesh_collision()
	for child in node.get_children():
		_generate_collisions(child)

func _setup_input():
	var actions = {
		"move_forward": KEY_W,
		"move_backward": KEY_S,
		"move_left": KEY_A,
		"move_right": KEY_D,
		"jump": KEY_SPACE,
		"interact": KEY_E,
		"place_confirm": KEY_F,
		"place_rotate": KEY_R,
		"place_cancel": KEY_Q,
		"furniture_menu": KEY_PERIOD,
		"delete_object": KEY_X,
		"move_object": KEY_M,
		"next_category": KEY_TAB,
		"next_page": KEY_BRACKETRIGHT,
		"prev_page": KEY_BRACKETLEFT,
		"raise_object": KEY_PAGEUP,
		"lower_object": KEY_PAGEDOWN
	}
	for action in actions.keys():
		if not InputMap.has_action(action):
			InputMap.add_action(action)
		var event = InputEventKey.new()
		event.physical_keycode = actions[action]
		InputMap.action_add_event(action, event)
		if action == "interact":
			var mouse_event = InputEventMouseButton.new()
			mouse_event.button_index = MOUSE_BUTTON_LEFT
			InputMap.action_add_event(action, mouse_event)

	# Number keys 1-9 for furniture/device selection (one page = ITEMS_PER_PAGE)
	for i in range(1, ITEMS_PER_PAGE + 1):
		var action_name = "select_furniture_" + str(i)
		if not InputMap.has_action(action_name):
			InputMap.add_action(action_name)
		var num_event = InputEventKey.new()
		num_event.physical_keycode = KEY_1 + (i - 1)
		InputMap.action_add_event(action_name, num_event)

func _setup_environment():
	var env_node = WorldEnvironment.new()
	var env = Environment.new()
	# A flat BG_COLOR background (the old setup) has no reflection data at
	# all. Non-metallic materials don't care — they're lit mostly by direct
	# diffuse light. But metallic materials (brushed-steel fridge, etc.) get
	# almost all of their visible appearance from reflecting the environment
	# around them, not from direct light — with literally nothing to
	# reflect, they render pitch black regardless of how bright the room's
	# other lights are. A real Sky resource gives every metallic surface in
	# the scene something to reflect, without needing per-room
	# ReflectionProbes.
	env.background_mode = Environment.BG_SKY
	var sky_material := ProceduralSkyMaterial.new()
	sky_material.sky_top_color = Color(0.25, 0.45, 0.75)
	sky_material.sky_horizon_color = Color(0.55, 0.65, 0.8)
	sky_material.ground_bottom_color = Color(0.3, 0.3, 0.3)
	sky_material.ground_horizon_color = Color(0.55, 0.65, 0.8)
	var sky := Sky.new()
	sky.sky_material = sky_material
	env.sky = sky
	# Ambient light hits every surface equally regardless of distance, so it
	# can never produce a "hotspot" the way a nearby point light does. Most
	# of the room's actual brightness comes from here now — the per-room
	# OmniLights in _spawn_basic_lights() are turned down to near-nothing so
	# they only add a faint warm tint/highlight instead of a visible bright
	# disc on whatever wall happens to be a few meters away (which showed up
	# in every room, at any energy, once they got close enough to see).
	env.ambient_light_source = Environment.AMBIENT_SOURCE_COLOR
	env.ambient_light_color = Color(0.85, 0.85, 0.9)
	env.ambient_light_energy = 0.5
	
	env.sdfgi_enabled = false # SDFGI causes pitch-black artifacts on dynamically loaded meshes at runtime!
	env.tonemap_mode = Environment.TONE_MAPPER_ACES
	env.tonemap_exposure = 1.0
	
	env_node.environment = env
	add_child(env_node)

	var sun = DirectionalLight3D.new()
	sun.position = Vector3(5, 10, 5)
	sun.rotation_degrees = Vector3(-25, 195, 0)
	sun.shadow_enabled = true
	sun.light_energy = 1.5
	add_child(sun)

func _spawn_basic_lights():
	var lights = Node3D.new()
	lights.name = "Lights"
	add_child(lights)
	
	var warm_color = 	Color(1.0, 0.9, 0.8)

	# Positions/Y sized for the actual custom room.glb in use (bounds
	# roughly X: 0.4-10.8, Z: -12.2 to -0.4, ceiling around Y=2.4) — the old
	# coordinates here were left over from an earlier procedural house with
	# a totally different footprint and a much higher ceiling. Two of them
	# sat outside this room's floor plan entirely, and all four sat at
	# Y=2.5, at/above this room's ~2.4m ceiling — a light embedded in or
	# touching the ceiling mesh blows out everything right around it from
	# inverse-square falloff, which is what read as "the ceiling is glowing".
	# Y=2.0 keeps a real gap below the ceiling instead.
	var l1 = OmniLight3D.new()
	l1.position = Vector3(3, 2.5, -3)
	l1.light_color = warm_color
	l1.light_energy = 0.02
	l1.omni_range = 6.0
	l1.light_specular = 0.0
	l1.light_size = 3.5
	l1.shadow_enabled = true
	lights.add_child(l1)

	living_room_light = OmniLight3D.new()
	living_room_light.position = Vector3(8, 2.5, -3)
	living_room_light.light_color = warm_color
	living_room_light.light_energy = 0.02
	living_room_light.omni_range = 6.0
	living_room_light.light_specular = 0.0
	living_room_light.light_size = 0.6
	living_room_light.shadow_enabled = true
	lights.add_child(living_room_light)

	var l3 = OmniLight3D.new()
	l3.position = Vector3(3, 2.0, -9)
	l3.light_color = warm_color
	l3.light_energy = 0.02
	l3.omni_range = 6.0
	l3.light_specular = 0.0
	l3.light_size = 0.6
	l3.shadow_enabled = true
	lights.add_child(l3)

	var l4 = OmniLight3D.new()
	l4.position = Vector3(8, 2.0, -9)
	l4.light_color = warm_color
	l4.light_energy = 0.02
	l4.omni_range = 6.0
	l4.light_specular = 0.0
	l4.light_size = 0.6
	l4.shadow_enabled = true
	lights.add_child(l4)

func _spawn_player():
	var player_script = load("res://scripts/player.gd")
	if player_script:
		var player = player_script.new()
		player.name = "Player"
		player.position = _compute_spawn_position()
		print("player: spawning at ", player.position)
		add_child(player)

# A fixed spawn coordinate only ever worked for the one room.glb it was
# tuned against -- houses built with the room designer can be any size or
# shape, so a hardcoded point could land outside the floor plan entirely,
# or inside a wall. Instead: search for a spot horizontally near the
# house's own center that's actually clear of both the house structure and
# any furniture/devices placed in a *previous* session (loaded from
# placed_objects.json before this runs -- see _load_house_from_path), then
# let the player's existing gravity (see player.gd _physics_process) carry
# it down to rest on whatever floor is actually there.
#
# The drop has to start INSIDE the house, not above the whole bounding box
# -- the ceiling/roof mesh gets real collision too (_generate_collisions
# covers every mesh), so starting above it would land the player on TOP of
# the roof instead of inside the room. Starting at most 1.5m above the
# floor (or half the interior height for a shorter room) keeps the drop
# comfortably below the ceiling while still giving gravity something to do.
func _compute_spawn_position() -> Vector3:
	if _house_node == null:
		return Vector3.ZERO
	var aabb = _get_aabb(_house_node)
	if aabb.size == Vector3.ZERO:
		return Vector3.ZERO
	var center_x = aabb.position.x + aabb.size.x * 0.5
	var center_z = aabb.position.z + aabb.size.z * 0.5
	var drop_start_y = aabb.position.y + min(aabb.size.y * 0.5, 1.5)

	# Try dead center first, then a small ring of offsets outward from it,
	# so a center point that happens to land inside furniture saved from an
	# earlier session doesn't leave the player stuck embedded in it.
	var offsets: Array[Vector2] = [Vector2.ZERO]
	for radius in [1.0, 2.0, 3.0]:
		for angle_deg in [0, 45, 90, 135, 180, 225, 270, 315]:
			var rad = deg_to_rad(angle_deg)
			offsets.append(Vector2(cos(rad), sin(rad)) * radius)

	for offset in offsets:
		var candidate = Vector3(center_x + offset.x, drop_start_y, center_z + offset.y)
		if _is_spawn_point_clear(candidate):
			return candidate

	# Every candidate within the search ring was occupied (a cluttered
	# room) -- fall back to plain center rather than failing outright.
	print("player: no clear spawn spot found within search radius, using house center anyway")
	return Vector3(center_x, drop_start_y, center_z)

# Checks whether a small sphere at `point` overlaps any existing collider --
# the house structure (walls/furniture-height obstacles) or furniture/
# devices already placed and saved from a previous session. Used by
# _compute_spawn_position() so the chosen spawn point doesn't land the
# player embedded inside something that was already there.
func _is_spawn_point_clear(point: Vector3) -> bool:
	var space_state = get_world_3d().direct_space_state
	var shape = SphereShape3D.new()
	shape.radius = 0.3
	var query = PhysicsShapeQueryParameters3D.new()
	query.shape = shape
	query.transform = Transform3D(Basis(), point)
	query.collide_with_areas = false
	query.collide_with_bodies = true
	var results = space_state.intersect_shape(query, 1)
	return results.is_empty()

func _spawn_ui():
	var ui_script = load("res://scripts/ui.gd")
	if ui_script:
		var ui = CanvasLayer.new()
		ui.name = "UI"
		ui.set_script(ui_script)
		add_child(ui)

func _process(_delta):
	_handle_furniture_input()
	if _placement_mode:
		_update_ghost_position()
		_handle_placement_input()
	elif not _furniture_menu_visible:
		_check_delete_target()
		if Input.is_action_just_pressed("delete_object"):
			_delete_targeted_object()
		elif Input.is_action_just_pressed("place_rotate"):
			_rotate_targeted_object()
		elif Input.is_action_just_pressed("move_object"):
			_move_targeted_object()
		elif _mouse_wheel_up or _mouse_wheel_down:
			_rescale_targeted_object()
		_nudge_targeted_object()

# Catch mouse wheel events during placement mode. Godot delivers wheel as
# InputEventMouseButton with MOUSE_BUTTON_WHEEL_UP / WHEEL_DOWN. We set
# one-shot flags consumed by _handle_placement_input() next frame — or, when
# not placing but looking at an already-placed object, by
# _rescale_targeted_object() instead (see _process()).
func _unhandled_input(event):
	if not (_placement_mode or _delete_target != null):
		return
	if event is InputEventMouseButton:
		if event.pressed:
			if event.button_index == MOUSE_BUTTON_WHEEL_UP:
				_mouse_wheel_up = true
				get_viewport().set_input_as_handled()
			elif event.button_index == MOUSE_BUTTON_WHEEL_DOWN:
				_mouse_wheel_down = true
				get_viewport().set_input_as_handled()

func _recapture_mouse():
	Input.set_mouse_mode(Input.MOUSE_MODE_CAPTURED)
	# Tell the player to suppress the next few motion events — Godot's
	# CAPTURED mode warps the cursor to center, generating synthetic
	# InputEventMouseMotion events with large deltas that snap the view.
	var player = get_node_or_null("Player")
	if player:
		player._motion_suppress_frames = 3

# ════════════════════════════════════════════════════════════════════════
# ── Object Placement System (keyboard-driven) ───────────────────────────
# ════════════════════════════════════════════════════════════════════════
# Press . to toggle furniture menu, 1-7 to select, F to place, R to rotate,
# Q to cancel. No mouse release needed — all keyboard-driven inside Godot.
# Confirmed placements are saved to placed_objects.json and reloaded on startup.

# Scans FURNITURES_DIR and DEVICES_DIR for .glb files so newly added assets
# show up automatically without editing this script. Populates _category_items
# in the same order as CATEGORIES.
func _scan_furniture_categories():
	_category_items.clear()
	for cat in CATEGORIES:
		var items = _scan_glb_dir(cat["dir"])
		_category_items.append(items)
		print("furniture: found ", items.size(), " items in ", cat["name"], ": ", items)

func _scan_glb_dir(dir_path: String) -> Array:
	var files: Array = []
	var dir = DirAccess.open(dir_path)
	if dir == null:
		push_warning("furniture_scan: could not open directory: " + dir_path)
		return files
	dir.list_dir_begin()
	var file_name = dir.get_next()
	while file_name != "":
		if not dir.current_is_dir() and file_name.to_lower().ends_with(".glb"):
			files.append(file_name)
		file_name = dir.get_next()
	dir.list_dir_end()
	files.sort()
	return files

# The slice of the current category's items shown on the current page
# (at most ITEMS_PER_PAGE, mapped to number keys 1..size()).
func _current_page_items() -> Array:
	if _category_items.is_empty():
		return []
	var all_items: Array = _category_items[_current_category_index]
	var start = _current_page * ITEMS_PER_PAGE
	if start >= all_items.size():
		return []
	return all_items.slice(start, min(start + ITEMS_PER_PAGE, all_items.size()))

func _total_pages() -> int:
	if _category_items.is_empty():
		return 1
	var count: int = _category_items[_current_category_index].size()
	return max(1, ceili(float(count) / float(ITEMS_PER_PAGE)))

func _change_page(delta: int):
	var total = _total_pages()
	_current_page = (_current_page + delta + total) % total
	_show_furniture_menu()

# Handles keyboard input for furniture menu, category switching, paging, and selection.
func _handle_furniture_input():
	# Toggle furniture menu with . key
	if Input.is_action_just_pressed("furniture_menu"):
		if _placement_mode:
			# If in placement mode, . cancels and reopens menu
			_cancel_placement()
			_show_furniture_menu()
		elif _furniture_menu_visible:
			_hide_furniture_menu()
		else:
			_show_furniture_menu()
		return

	if not _furniture_menu_visible:
		return

	if Input.is_action_just_pressed("next_category"):
		_current_category_index = (_current_category_index + 1) % CATEGORIES.size()
		_current_page = 0
		_show_furniture_menu()
		return

	if Input.is_action_just_pressed("next_page"):
		_change_page(1)
		return

	if Input.is_action_just_pressed("prev_page"):
		_change_page(-1)
		return

	# Number key selection — only within the current page's item count.
	var items = _current_page_items()
	for i in range(1, items.size() + 1):
		if Input.is_action_just_pressed("select_furniture_" + str(i)):
			_hide_furniture_menu()
			var cat_dir = CATEGORIES[_current_category_index]["dir"]
			var glb_path = cat_dir + "/" + items[i - 1]
			_start_placement(glb_path)
			return

# Shows the furniture selection menu via ui.gd.
func _show_furniture_menu():
	_clear_delete_target()
	_furniture_menu_visible = true
	var player = get_node_or_null("Player")
	if player:
		player._furniture_menu_visible = true
	var ui = get_tree().root.get_node_or_null("Main/UI")
	if ui and ui.has_method("show_furniture_menu"):
		var cat_name: String = CATEGORIES[_current_category_index]["name"]
		var title = "%s — Page %d/%d" % [cat_name, _current_page + 1, _total_pages()]
		ui.show_furniture_menu(_current_page_items(), title)
	print("furniture: menu shown — ", CATEGORIES[_current_category_index]["name"], " page ", _current_page + 1)

# Hides the furniture selection menu.
func _hide_furniture_menu():
	_furniture_menu_visible = false
	var player = get_node_or_null("Player")
	if player:
		player._furniture_menu_visible = false
	var ui = get_tree().root.get_node_or_null("Main/UI")
	if ui and ui.has_method("hide_furniture_menu"):
		ui.hide_furniture_menu()
	print("furniture: menu hidden")

# Enters placement mode: loads the GLB as a semi-transparent ghost preview.
func _start_placement(glb_path: String):
	_clear_delete_target()
	if _placement_mode:
		_cancel_placement()

	_current_object_path = glb_path
	print("object_placement: loading ghost from: ", glb_path)

	var gltf = GLTFDocument.new()
	var state = GLTFState.new()
	var err = gltf.append_from_file(glb_path, state)
	if err != OK:
		push_error("object_placement: failed to load GLB: " + glb_path)
		return

	var ghost = gltf.generate_scene(state)
	ghost.name = "PlacementGhost"
	_make_ghost_transparent(ghost)
	add_child(ghost)

	# ── Auto-normalize scale ───────────────────────────────────────────
	# GLB files have inconsistent authoring scales. Compute the bounding box
	# in model units, then scale so the tallest dimension ≈ 1.5m.
	_placement_base_aabb = _get_aabb(ghost)
	var max_dim = max(_placement_base_aabb.size.x, max(_placement_base_aabb.size.y, _placement_base_aabb.size.z))
	if max_dim > 0.001:
		_placement_base_scale = PLACEMENT_TARGET_HEIGHT / max_dim
	else:
		_placement_base_scale = 1.0
	_placement_scale_factor = 1.0  # player multiplier starts at 1.0
	ghost.scale = Vector3.ONE * _placement_base_scale

	print("object_placement: base AABB size=", _placement_base_aabb.size, " min_corner=", _placement_base_aabb.position, " base_scale=", _placement_base_scale, " path=", glb_path)

	_ghost_node = ghost
	_placement_mode = true
	_ghost_manual_offset = Vector3.ZERO
	_ghost_wall_push = Vector3.ZERO

	# Ensure mouse is captured so the player can look around to aim
	Input.set_mouse_mode(Input.MOUSE_MODE_CAPTURED)
	var player = get_node_or_null("Player")
	if player:
		player._motion_suppress_frames = 3
		player._placement_mode = true

	# Show UI prompt with current height
	_update_placement_prompt()

	print("object_placement: placement mode active")


# Recursively computes the combined AABB of all MeshInstance3D children.
# Returns the bounding box in the node's local space (before scaling).
func _get_aabb(node: Node) -> AABB:
	var boxes: Array[AABB] = []
	_collect_aabbs(node, boxes)
	if boxes.is_empty():
		return AABB()
	var result: AABB = boxes[0]
	for i in range(1, boxes.size()):
		result = result.merge(boxes[i])
	return result

func _collect_aabbs(node: Node, boxes: Array[AABB]):
	if node is MeshInstance3D and node.mesh:
		var mesh_aabb = node.mesh.get_aabb()
		# Use global_transform, not transform (local to immediate parent only).
		# GLB imports commonly wrap meshes in 1-2 intermediate empty/correction
		# nodes; node.transform ignores those ancestors' offsets entirely,
		# producing a wrong AABB and, downstream, a wrong floor-snap offset
		# (ghost floats or sinks depending on the model's internal hierarchy).
		# The ghost is already in the tree at identity transform when this
		# runs, so global_transform correctly composes the full chain.
		mesh_aabb = node.global_transform * mesh_aabb
		boxes.append(mesh_aabb)
	for child in node.get_children():
		_collect_aabbs(child, boxes)

# Updates the placement UI prompt to show the current object height in meters.
# Called on placement start and after each mouse-wheel scale adjustment.
func _update_placement_prompt():
	var ui = get_tree().root.get_node_or_null("Main/UI")
	if not ui:
		print("object_placement: UI node not found at Main/UI")
		return
	if not ui.has_method("show_prompt"):
		print("object_placement: UI node has no show_prompt method")
		return
	var base_height = _placement_base_aabb.size.y
	var current_height = base_height * _placement_base_scale * _placement_scale_factor
	var height_str = "%.2f" % current_height
	# _ghost_manual_offset.y is exactly the object's elevation above its
	# natural floor-resting position: target Y is built as
	# floor_y + bottom_offset + _ghost_manual_offset.y, and bottom_offset is
	# defined so the object's bottom sits at floor_y when the offset is zero.
	# So this is the "how far above the floor did I lift it" number to write
	# down and reuse for the next same-type object (e.g. matching AC height).
	var lift_str = "%.2f" % _ghost_manual_offset.y
	var prompt_text = "📦 F: Place | R: Rotate | Wheel: Scale | Arrows: Nudge | PgUp/PgDn: Lift | Q: Cancel  |  Size: " + height_str + "m | Lift: " + lift_str + "m above floor"
	ui.show_prompt(prompt_text)
	print("object_placement: prompt updated: ", prompt_text)

# Makes all meshes in the ghost node semi-transparent for preview feedback.
func _make_ghost_transparent(node: Node):
	if node is MeshInstance3D:
		var surface_count: int = node.mesh.get_surface_count() if node.mesh else 0
		for surface_idx in range(surface_count):

			var mat := StandardMaterial3D.new()
			mat.albedo_color = Color(0.6, 0.9, 1.0, 0.5)
			mat.transparency = BaseMaterial3D.TRANSPARENCY_ALPHA
			mat.shading_mode = BaseMaterial3D.SHADING_MODE_UNSHADED
			node.set_surface_override_material(surface_idx, mat)
	for child in node.get_children():
		_make_ghost_transparent(child)

# Every frame while in placement mode, move the ghost to where the player's
# camera raycast hits a surface.
func _update_ghost_position():
	if _ghost_node == null:
		return

	var player = get_node_or_null("Player")
	if player == null:
		return

	var current_scale = _placement_base_scale * _placement_scale_factor
	var bottom_offset = -_placement_base_aabb.position.y * current_scale

	# Only use the forward raycast to pick a horizontal (X/Z) target — never
	# its Y or its surface normal. Furniture in this system is always
	# floor-standing; if the crosshair happens to land on a wall instead of
	# the floor, using that hit's Y/normal put the ghost at wall height and
	# tilted it to face outward (look_at()), which is correct for wall art
	# but wrong here — it caused the ghost to float, lean, or half-embed in
	# walls depending on viewing angle. Height always comes from a separate
	# downward raycast so it's driven by the true floor, not by whatever
	# surface the forward ray happened to hit.
	var hit = player.get_camera_ray_hit()
	var target_x: float
	var target_z: float
	# Raw wall-clearance push for THIS frame's raycast result. Computed fresh
	# every frame but only blended in gradually below — see _ghost_wall_push.
	var wall_push_target := Vector3.ZERO
	if hit.has("position"):
		var hit_pos: Vector3 = hit["position"]
		var hit_normal: Vector3 = hit.get("normal", Vector3.UP)
		target_x = hit_pos.x
		target_z = hit_pos.z
		# If the ray hit a roughly-vertical surface (a wall, not the floor),
		# push the target back along the surface normal by the object's own
		# footprint half-extent measured along that normal — not a flat
		# max(width, depth), which overshoots or undershoots depending on how
		# the object is currently rotated relative to the wall. Without this,
		# target_x/target_z land the ghost's ORIGIN on the wall surface —
		# burying half the object in the wall and leaving the visible half
		# floating a gap away (see bottom_offset above, which does the
		# equivalent correction for the floor/Y axis).
		if abs(hit_normal.y) < 0.5:
			var half_extent = _wall_support_distance(hit_normal, current_scale)
			wall_push_target = Vector3(hit_normal.x, 0, hit_normal.z) * half_extent
	else:
		var forward = -player.camera.global_transform.basis.z.normalized()
		var fallback_pos = player.camera.global_position + forward * 2.0
		target_x = fallback_pos.x
		target_z = fallback_pos.z

	# Ease the wall push in/out instead of snapping it. Near a corner the ray
	# can flip between two walls (very different normals) from one frame to
	# the next; smoothing this separately from the position lerp keeps that
	# transition a quick slide instead of a teleport.
	_ghost_wall_push = _ghost_wall_push.lerp(wall_push_target, .4)
	target_x += _ghost_wall_push.x
	target_z += _ghost_wall_push.z

	var floor_y = _find_floor_y(target_x, target_z, player.global_position.y - player.CAPSULE_HALF_HEIGHT)
	var target_pos = Vector3(target_x, floor_y + bottom_offset, target_z) + _ghost_manual_offset

	# Arrow keys nudge the ghost by hand, relative to camera facing (held =
	# continuous movement). This bypasses the raycast entirely for fine
	# adjustment, so hugging a wall no longer depends on precise aim at
	# shallow angles.
	var cam_forward = -player.camera.global_transform.basis.z
	cam_forward.y = 0.0
	cam_forward = cam_forward.normalized()
	var cam_right = player.camera.global_transform.basis.x
	cam_right.y = 0.0
	cam_right = cam_right.normalized()
	var nudge_step = GHOST_NUDGE_SPEED * get_process_delta_time()
	if Input.is_action_pressed("ui_up"):
		_ghost_manual_offset += cam_forward * nudge_step
	if Input.is_action_pressed("ui_down"):
		_ghost_manual_offset -= cam_forward * nudge_step
	if Input.is_action_pressed("ui_right"):
		_ghost_manual_offset += cam_right * nudge_step
	if Input.is_action_pressed("ui_left"):
		_ghost_manual_offset -= cam_right * nudge_step
	# PageUp/PageDown lift the ghost off its floor-snapped height entirely —
	# needed for wall-mounted devices (AC units, wall-mounted TVs, wall
	# lights) which must hang above floor level, not sit on it. Height is
	# otherwise always floor_y + bottom_offset (see target_pos above), which
	# pins every object to the floor with no way to raise it.
	var lifted := false
	if Input.is_action_pressed("raise_object"):
		_ghost_manual_offset.y += nudge_step
		lifted = true
	if Input.is_action_pressed("lower_object"):
		_ghost_manual_offset.y -= nudge_step
		lifted = true
	# Refresh the on-screen lift readout live while holding PgUp/PgDn — it
	# otherwise only updated on scale changes, so the "how high did I lift
	# this" number stayed stale while actually adjusting it.
	if lifted:
		_update_placement_prompt()

	# Smooth toward the target instead of snapping instantly. At shallow/
	# grazing viewing angles, a tiny mouse movement can correspond to a huge
	# swing in raycast hit position (or a sudden jump between two different
	# surfaces near a corner) — smoothing turns that jarring snap into a
	# quick slide so the ghost doesn't appear to teleport near walls/corners.
	_ghost_node.global_position = _ghost_node.global_position.lerp(target_pos, 0.35)
	# Always keep the ghost upright — preserve yaw only (R key rotates it).
	_ghost_node.rotation = Vector3(0, _ghost_node.rotation.y, 0)

# Distance from the ghost's center to its bounding box's edge, measured along
# a given world-space horizontal direction (e.g. a wall's normal) — the
# "support distance" of the box in that direction. Accounts for the ghost's
# current yaw (R key), so a chair rotated 90° against a wall gets pushed out
# by its rotated width, not its un-rotated depth (or a flat max() of both,
# which was the previous, less accurate approximation).
func _wall_support_distance(world_dir: Vector3, current_scale: float) -> float:
	var yaw = _ghost_node.rotation.y
	# Rotate the world-space direction into the ghost's local (unrotated)
	# frame so it lines up with the AABB's own X/Z axes.
	var local_dir = Vector3(world_dir.x, 0.0, world_dir.z).rotated(Vector3.UP, -yaw)
	var half_x = _placement_base_aabb.size.x * 0.5 * current_scale
	var half_z = _placement_base_aabb.size.z * 0.5 * current_scale
	# Support function of an axis-aligned box: |dir.x|*half_x + |dir.z|*half_z.
	return abs(local_dir.x) * half_x + abs(local_dir.z) * half_z

# Finds the floor height at a given X/Z via a dedicated downward raycast,
# independent of whatever the forward placement raycast hit. Falls back to
# fallback_y (the player's own floor estimate) if nothing is found below.
# exclude_rids lets callers keep the ray from hitting an object's own
# collision (e.g. when measuring a placed object's height above the floor
# beneath it — see _get_object_elevation).
func _find_floor_y(x: float, z: float, fallback_y: float, exclude_rids: Array = []) -> float:
	var space_state = get_world_3d().direct_space_state
	var from = Vector3(x, fallback_y + 2.0, z)
	var to = Vector3(x, fallback_y - 3.0, z)
	var query = PhysicsRayQueryParameters3D.create(from, to, 1)
	query.collide_with_areas = false
	query.collide_with_bodies = true
	query.exclude = exclude_rids
	var result = space_state.intersect_ray(query)
	if result.is_empty():
		return fallback_y
	return result["position"].y

# How far a placed object's bottom sits above the floor directly beneath it
# (0 = resting on the floor, positive = mounted/lifted above it). Excludes
# the object's own collision from the raycast so it doesn't just measure
# itself. Shown in the placed-object prompt so the player can read off a
# height and match it for the next same-type item (e.g. hang every AC unit
# at the same elevation).
func _get_object_elevation(obj: Node3D) -> float:
	var world_aabb = _get_aabb(obj)
	var bottom_y = world_aabb.position.y
	var center_x = world_aabb.position.x + world_aabb.size.x * 0.5
	var center_z = world_aabb.position.z + world_aabb.size.z * 0.5
	var exclude_rids: Array = []
	_collect_static_body_rids(obj, exclude_rids)
	var floor_y = _find_floor_y(center_x, center_z, bottom_y - 3.0, exclude_rids)
	return bottom_y - floor_y


# Handles placement-mode input: F=confirm, R=rotate, wheel=scale, Q=cancel.
func _handle_placement_input():
	if Input.is_action_just_pressed("place_confirm"):
		_confirm_placement()
	elif Input.is_action_just_pressed("place_cancel"):
		_cancel_placement()
	elif Input.is_action_just_pressed("place_rotate"):
		if _ghost_node:
			_ghost_node.rotate_y(deg_to_rad(30.0))
			print("object_placement: rotated 30°")

	# Mouse wheel scaling — scroll up to grow, down to shrink.
	# Each notch adjusts the player scale factor by ±10%, clamped to
	# [PLACEMENT_SCALE_MIN, PLACEMENT_SCALE_MAX]. The total scale applied
	# to the ghost is _placement_base_scale × _placement_scale_factor.
	if _ghost_node:
		if Input.is_action_just_pressed("ui_up") or _mouse_wheel_up:
			_placement_scale_factor = clampf(_placement_scale_factor * 1.03, PLACEMENT_SCALE_MIN, PLACEMENT_SCALE_MAX)
			_ghost_node.scale = Vector3.ONE * (_placement_base_scale * _placement_scale_factor)
			_update_placement_prompt()
		elif _mouse_wheel_down:
			_placement_scale_factor = clampf(_placement_scale_factor * 0.97, PLACEMENT_SCALE_MIN, PLACEMENT_SCALE_MAX)
			_ghost_node.scale = Vector3.ONE * (_placement_base_scale * _placement_scale_factor)
			_update_placement_prompt()

		# Reset one-shot wheel flags
		_mouse_wheel_up = false
		_mouse_wheel_down = false


# Confirms placement: makes the ghost solid, generates collisions, saves to file.
#
# IMPORTANT: Placement state (_ghost_node, _placement_mode) is cleared
# IMMEDIATELY at the top of this function, before any potentially-failing
# operation (collision generation, reparenting, file save). This guarantees
# the ghost stops following the camera the instant F is pressed — even if a
# later step errors out. Previously, the state was cleared at the very end,
# so if _generate_collisions() pushed an error on a null mesh the function
# aborted early and _update_ghost_position() kept repositioning the "placed"
# object every frame, making it look like the furniture moves with the player.
func _confirm_placement():
	if _ghost_node == null:
		return

	# Capture the ghost in a local variable and exit placement mode IMMEDIATELY
	# so _process() stops calling _update_ghost_position() on it.
	var placed_node = _ghost_node
	_ghost_node = null
	_placement_mode = false

	# Save the path before clearing — needed for the persistence entry.
	var saved_path = _current_object_path
	_current_object_path = ""

	var player = get_node_or_null("Player")
	if player:
		player._placement_mode = false

	# Hide the placement prompt now — the rest is cleanup that shouldn't
	# keep the UI in a "placing" state if it fails.
	var ui = get_tree().root.get_node_or_null("Main/UI")
	if ui and ui.has_method("hide_prompt"):
		ui.hide_prompt()

	# ── Make the ghost solid (remove transparent override materials) ──────
	_make_ghost_solid(placed_node)

	# ── Generate collisions so the player can walk into / on the object ──
	_generate_collisions(placed_node)

	# ── Move ghost to the placed objects container ──────────────────────
	# Use reparent() so the node's GLOBAL transform is preserved. The old
	# remove_child()/add_child() pair only preserved the local transform,
	# which is correct only because both old and new parents are at the
	# origin — reparent() is the robust, idiomatic Godot 4 way.
	if _placed_objects_container == null:
		_placed_objects_container = Node3D.new()
		_placed_objects_container.name = "PlacedObjects"
		add_child(_placed_objects_container)

	placed_node.reparent(_placed_objects_container)

	# ── Record the placement for persistence ────────────────────────────
	# Save the actual scale (base_scale × player_scale_factor) so it reloads
	# at the right size. Use global_position so the saved coordinates are in
	# world space regardless of the container's transform.
	var actual_scale = _placement_base_scale * _placement_scale_factor
	# A stable ID (independent of array position) so a single object can be
	# identified and removed later without disturbing any other placed
	# object — removing by array index would silently target the wrong
	# entry the moment something earlier in the list is deleted.
	var placement_id = _generate_placement_id()
	var entry = {
		"id": placement_id,
		"path": _to_relative_path(saved_path),
		"position": [placed_node.global_position.x, placed_node.global_position.y, placed_node.global_position.z],
		"rotation": [placed_node.rotation_degrees.x, placed_node.rotation_degrees.y, placed_node.rotation_degrees.z],
		"scale": actual_scale
	}
	placed_node.set_meta("placement_id", placement_id)
	placed_node.set_meta("source_path", saved_path)

	_placed_objects.append(entry)

	# If this confirm is completing a MOVE of an already-placed object (see
	# _move_targeted_object), its old entry was deliberately left untouched
	# until now — only remove it once the new placement actually succeeds,
	# so an object being moved is never at risk of vanishing if something
	# between pickup and confirm goes wrong.
	if not _moving_original_id.is_empty():
		for i in range(_placed_objects.size()):
			if _placed_objects[i].get("id", "") == _moving_original_id and _placed_objects[i]["id"] != placement_id:
				_placed_objects.remove_at(i)
				break
		_moving_original_id = ""

	_save_placed_objects()

	print("object_placement: confirmed at ", placed_node.global_position, " — saved to file")

	# Recapture mouse
	call_deferred("_recapture_mouse")

# Restores original (non-transparent) materials on a confirmed ghost.
func _make_ghost_solid(node: Node):
	if node is MeshInstance3D:
		var surface_count: int = node.mesh.get_surface_count() if node.mesh else 0
		for surface_idx in range(surface_count):

			# Remove the override so the original GLB materials show through
			node.set_surface_override_material(surface_idx, null)
	for child in node.get_children():
		_make_ghost_solid(child)

# Cancels placement: removes the ghost, exits placement mode. If the ghost
# being cancelled is an EXISTING object picked up via _move_targeted_object
# (not a fresh menu pick), it must NOT be destroyed — its persisted entry
# was deliberately left in _placed_objects, so freeing the node here would
# silently delete real furniture just by pressing Q on an aborted move.
# Instead it's restored to exactly where it was before the move started.
func _cancel_placement():
	if _ghost_node:
		if not _moving_original_id.is_empty():
			_restore_moved_object(_ghost_node)
		else:
			remove_child(_ghost_node)
			_ghost_node.queue_free()
		_ghost_node = null

	_moving_original_id = ""
	_placement_mode = false
	_current_object_path = ""

	var player = get_node_or_null("Player")
	if player:
		player._placement_mode = false

	var ui = get_tree().root.get_node_or_null("Main/UI")
	if ui and ui.has_method("hide_prompt"):
		ui.hide_prompt()

	print("object_placement: cancelled")

	# Recapture mouse
	call_deferred("_recapture_mouse")

# Puts a picked-up-for-moving object back exactly as it was: solid material,
# real collision, original transform, reparented back under PlacedObjects.
# Its persisted entry was never removed (see _move_targeted_object), so
# nothing needs to be re-added to _placed_objects here.
func _restore_moved_object(obj: Node3D):
	remove_child(obj)
	_make_ghost_solid(obj)
	obj.global_position = _moving_original_position
	obj.rotation_degrees = _moving_original_rotation_degrees
	obj.scale = Vector3.ONE * _moving_original_scale
	_generate_collisions(obj)

	if _placed_objects_container == null:
		_placed_objects_container = Node3D.new()
		_placed_objects_container.name = "PlacedObjects"
		add_child(_placed_objects_container)
	_placed_objects_container.add_child(obj)

	print("object_placement: move cancelled — restored to original position")

# ════════════════════════════════════════════════════════════════════════
# ── Placed-Object Editing (remove / rotate already-placed objects) ──────
# ════════════════════════════════════════════════════════════════════════
# Active whenever the player is NOT placing a new object and the furniture
# menu isn't open. Every frame, a short (0.5m — must be standing right up
# against it, to avoid accidentally targeting something across the room) raycast
# from the camera checks whether the crosshair is over a previously-placed
# object; if so, a prompt is shown and:
#   X — removes just that object
#   R — rotates it 30° in place
# Both are keyed off the object's stable "placement_id" metadata/JSON field
# (see _generate_placement_id), never by array/child index, so editing one
# object can never shift and accidentally affect a different one.
const DELETE_RAYCAST_RANGE: float = 1.7
var _delete_target: Node3D = null

# True while the six nudge keys (arrows + PageUp/PageDown) were held against
# _delete_target last frame. Lets _nudge_targeted_object() detect the exact
# frame the player lets go, so the persistence file is written once per nudge
# gesture instead of every single frame the keys are held (60x/sec disk
# writes for a simple hold-to-move would be wasteful and can stutter on slow
# disks).
var _was_nudging_target: bool = false

func _check_delete_target():
	var player = get_node_or_null("Player")
	if player == null or _placed_objects_container == null:
		_clear_delete_target()
		return

	var space_state = get_world_3d().direct_space_state
	var from = player.camera.global_position
	var forward = -player.camera.global_transform.basis.z.normalized()
	var to = from + forward * DELETE_RAYCAST_RANGE
	var query = PhysicsRayQueryParameters3D.create(from, to, 1)
	query.collide_with_areas = false
	query.collide_with_bodies = true
	var result = space_state.intersect_ray(query)

	if result.is_empty():
		_clear_delete_target()
		return

	var placed = _find_placed_object_ancestor(result["collider"])
	if placed == null:
		_clear_delete_target()
		return

	if placed != _delete_target:
		_delete_target = placed
		_update_delete_prompt(placed)

# Refreshes the "looking at a placed object" prompt, including its current
# size and its elevation above the floor — same live readout the
# placement-time ghost shows via _update_placement_prompt(). Called when the
# crosshair lands on a new object, after every resize, and every frame while
# nudging (see _nudge_targeted_object), so the numbers stay current instead
# of only reflecting the state from before the last adjustment. The
# elevation figure is what lets the player match the mounting height across
# multiple same-type items (e.g. hang every AC unit at the same "Lift").
func _update_delete_prompt(obj: Node3D):
	var ui = get_tree().root.get_node_or_null("Main/UI")
	if not ui or not ui.has_method("show_prompt"):
		return
	var source_path: String = obj.get_meta("source_path", "object")
	var label = source_path.get_file().get_basename().capitalize()
	var height = _get_aabb(obj).size.y
	var height_str = "%.2f" % height
	var lift_str = "%.2f" % _get_object_elevation(obj)
	ui.show_prompt("🗑 X: Remove | 🔄 R: Rotate | 🔍 Wheel: Resize | ✋ M: Move | Arrows/PgUp/PgDn: Nudge  —  " + label + "  |  Size: " + height_str + "m | Lift: " + lift_str + "m above floor")

func _clear_delete_target():
	if _delete_target != null:
		# Flush any pending nudge save BEFORE dropping the reference. This
		# matters when a held PageUp/PageDown raises the object out of the
		# crosshair's short raycast range: _check_delete_target() clears
		# _delete_target for that reason (not because the keys were
		# released), which used to skip _nudge_targeted_object()'s own
		# on-release save entirely — the in-memory position was updated but
		# never written to disk, so the object silently reverted to its last
		# saved (lower) height on the next launch.
		if _was_nudging_target:
			_save_placed_objects()
			_was_nudging_target = false
		_delete_target = null
		var ui = get_tree().root.get_node_or_null("Main/UI")
		if ui and ui.has_method("hide_prompt"):
			ui.hide_prompt()

# Walks up from a physics collider (which belongs to some deep child
# MeshInstance3D's generated collision shape) to find the direct child of
# PlacedObjects it belongs to — i.e. the whole furniture item, not just
# whichever sub-mesh the ray happened to hit. Returns null for anything that
# isn't a placed object (e.g. the house itself).
func _find_placed_object_ancestor(node: Node) -> Node3D:
	var n = node
	while n != null:
		if n.get_parent() == _placed_objects_container:
			return n
		n = n.get_parent()
	return null

# Removes exactly the targeted object: frees its node, removes its one
# matching entry from _placed_objects (matched by ID, not position), and
# re-saves the persistence file — everything else placed is untouched.
func _delete_targeted_object():
	if _delete_target == null:
		return

	var target = _delete_target
	_clear_delete_target()

	var target_id: String = target.get_meta("placement_id", "")
	for i in range(_placed_objects.size()):
		if _placed_objects[i].get("id", "") == target_id:
			_placed_objects.remove_at(i)
			break

	print("object_placement: removed object id=", target_id, " path=", target.get_meta("source_path", ""))

	# Figure out, BEFORE removing it, which other placed objects were
	# actually resting on top of this one — only those should fall now that
	# it's gone. A blanket settle pass over every placed object (the old
	# behavior) also caught wall/ceiling-mounted devices (AC units, wall
	# TVs, wall lights) that just happen to have the floor somewhere far
	# below them: they were never resting on anything, they're deliberately
	# lifted, so the global pass silently undid every intentional PageUp
	# lift in the house the instant ANY unrelated object got deleted.
	var target_rids: Array = []
	_collect_static_body_rids(target, target_rids)
	var objects_resting_on_target: Array = []
	if _placed_objects_container != null:
		for obj in _placed_objects_container.get_children():
			if obj != target and _is_resting_on_rids(obj, target_rids):
				objects_resting_on_target.append(obj)

	# Remove from the tree immediately (not just queue_free, which is
	# deferred to end-of-frame) so the settle pass below never sees the
	# just-deleted node in _placed_objects_container.get_children().
	_placed_objects_container.remove_child(target)
	target.queue_free()
	_save_placed_objects()

	# Only drop what was genuinely supported by the object we just removed.
	for obj in objects_resting_on_target:
		_drop_object_to_support(obj)

# Checks whether obj's true bottom is directly touching one of the given
# collider RIDs (a short downward raycast with a small tolerance, not the
# long 50m one _drop_object_to_support uses to find a NEW landing spot) —
# i.e. whether obj was actually resting on that specific object, as opposed
# to just having it somewhere far below in the same column.
func _is_resting_on_rids(obj: Node3D, rids: Array) -> bool:
	var world_aabb = _get_aabb(obj)
	if world_aabb.size == Vector3.ZERO:
		return false
	var bottom_y = world_aabb.position.y
	var center_x = world_aabb.position.x + world_aabb.size.x * 0.5
	var center_z = world_aabb.position.z + world_aabb.size.z * 0.5

	var exclude_rids: Array = []
	_collect_static_body_rids(obj, exclude_rids)

	var space_state = get_world_3d().direct_space_state
	var from = Vector3(center_x, bottom_y + 0.05, center_z)
	var to = Vector3(center_x, bottom_y - 0.15, center_z)
	var query = PhysicsRayQueryParameters3D.create(from, to, 1)
	query.collide_with_areas = false
	query.collide_with_bodies = true
	query.exclude = exclude_rids
	var result = space_state.intersect_ray(query)
	if result.is_empty():
		return false
	var collider = result.get("collider")
	return collider != null and rids.has(collider.get_rid())

# Rotates the currently-targeted placed object 30° (yaw only, matching the
# ghost's placement-time rotation) and persists the new rotation to its one
# matching entry in _placed_objects, identified by ID — same safety property
# as deletion above.
func _rotate_targeted_object():
	if _delete_target == null:
		return

	_delete_target.rotate_y(deg_to_rad(30.0))

	var target_id: String = _delete_target.get_meta("placement_id", "")
	for i in range(_placed_objects.size()):
		if _placed_objects[i].get("id", "") == target_id:
			var rot_deg = _delete_target.rotation_degrees
			_placed_objects[i]["rotation"] = [rot_deg.x, rot_deg.y, rot_deg.z]
			break

	_save_placed_objects()
	print("object_placement: rotated object id=", target_id)

# Rescales the currently-targeted placed object via mouse wheel, ±3% per
# notch — same step/bounds as placement-time scaling. Scaling happens around
# the node's own origin, not its base, so growing/shrinking it in place would
# otherwise sink it into the floor or lift it off — this measures the
# origin-to-bottom offset BEFORE changing scale, works out what that offset
# becomes at the new scale (it's directly proportional), and shifts the
# node's Y by the difference so its bottom face stays exactly where it was.
func _rescale_targeted_object():
	if _delete_target == null:
		_mouse_wheel_up = false
		_mouse_wheel_down = false
		return

	var obj := _delete_target
	var old_scale: float = obj.scale.x

	var new_scale = old_scale
	if _mouse_wheel_up:
		new_scale = clampf(old_scale * 1.03, PLACEMENT_SCALE_MIN, PLACEMENT_SCALE_MAX)
	elif _mouse_wheel_down:
		new_scale = clampf(old_scale * 0.97, PLACEMENT_SCALE_MIN, PLACEMENT_SCALE_MAX)
	_mouse_wheel_up = false
	_mouse_wheel_down = false

	if is_equal_approx(new_scale, old_scale) or old_scale <= 0.0001:
		return

	var aabb_before = _get_aabb(obj)
	var bottom_offset_before = obj.global_position.y - aabb_before.position.y

	obj.scale = Vector3.ONE * new_scale

	var bottom_offset_after = bottom_offset_before * (new_scale / old_scale)
	obj.global_position.y += bottom_offset_after - bottom_offset_before

	_sync_persisted_scale_and_position(obj)
	_update_delete_prompt(obj)

# Writes an object's current scale + position back to its matching persisted
# entry (found by stable ID, never by array position) and saves.
func _sync_persisted_scale_and_position(obj: Node3D):
	var target_id: String = obj.get_meta("placement_id", "")
	if target_id.is_empty():
		return
	for i in range(_placed_objects.size()):
		if _placed_objects[i].get("id", "") == target_id:
			_placed_objects[i]["scale"] = obj.scale.x
			var p = obj.global_position
			_placed_objects[i]["position"] = [p.x, p.y, p.z]
			break
	_save_placed_objects()

# Same six keys used to fine-tune the ghost during initial placement (arrows
# = forward/back/left/right relative to camera facing, PageUp/PageDown =
# raise/lower) also work on an already-placed object the player is looking
# at — lets furniture be nudged into its final spot, or a wall-mounted device
# be re-heighted, without picking it back up via M and going through the
# whole placement-ghost flow again.
func _nudge_targeted_object():
	if _delete_target == null:
		_was_nudging_target = false
		return

	var player = get_node_or_null("Player")
	if player == null:
		return

	var cam_forward = -player.camera.global_transform.basis.z
	cam_forward.y = 0.0
	cam_forward = cam_forward.normalized()
	var cam_right = player.camera.global_transform.basis.x
	cam_right.y = 0.0
	cam_right = cam_right.normalized()
	var nudge_step = GHOST_NUDGE_SPEED * get_process_delta_time()

	var moved := false
	if Input.is_action_pressed("ui_up"):
		_delete_target.global_position += cam_forward * nudge_step
		moved = true
	if Input.is_action_pressed("ui_down"):
		_delete_target.global_position -= cam_forward * nudge_step
		moved = true
	if Input.is_action_pressed("ui_right"):
		_delete_target.global_position += cam_right * nudge_step
		moved = true
	if Input.is_action_pressed("ui_left"):
		_delete_target.global_position -= cam_right * nudge_step
		moved = true
	if Input.is_action_pressed("raise_object"):
		_delete_target.global_position.y += nudge_step
		moved = true
	if Input.is_action_pressed("lower_object"):
		_delete_target.global_position.y -= nudge_step
		moved = true

	if moved:
		# Update the in-memory entry every frame (cheap) but only hit disk
		# once the keys are released — see _was_nudging_target.
		_sync_persisted_position_only(_delete_target, false)
		_was_nudging_target = true
		_update_delete_prompt(_delete_target)
	elif _was_nudging_target:
		_save_placed_objects()
		_was_nudging_target = false

# Writes an object's current position back into its matching persisted entry
# (found by stable ID) without necessarily saving to disk — used by
# _nudge_targeted_object() to keep _placed_objects consistent every frame
# while cheaply deferring the actual file write until the nudge ends.
func _sync_persisted_position_only(obj: Node3D, do_save: bool = true):
	var target_id: String = obj.get_meta("placement_id", "")
	if target_id.is_empty():
		return
	for i in range(_placed_objects.size()):
		if _placed_objects[i].get("id", "") == target_id:
			var p = obj.global_position
			_placed_objects[i]["position"] = [p.x, p.y, p.z]
			break
	if do_save:
		_save_placed_objects()

# Converts an already-placed object back into a movable ghost — the same
# flow as picking a fresh item from the furniture menu (F to re-confirm at
# the new spot, R to rotate, wheel to resize further, arrows to nudge, Q to
# cancel and drop it back exactly where it was), but reusing this EXACT node
# instead of loading a new one from disk, and preserving its current size
# instead of resetting to the default auto-normalized placement height.
func _move_targeted_object():
	if _delete_target == null or _placement_mode:
		return

	var obj := _delete_target
	_clear_delete_target()

	var target_id: String = obj.get_meta("placement_id", "")
	var saved_path: String = obj.get_meta("source_path", "")

	var original_global_pos: Vector3 = obj.global_position
	var original_yaw: float = obj.rotation.y
	var current_visual_scale: float = obj.scale.x

	# Record enough to restore this object exactly if the move is cancelled
	# (Q). Its persisted entry is deliberately NOT removed yet — only once
	# _confirm_placement() succeeds does the old entry get dropped in favor
	# of the new one. This guarantees a cancelled move can never lose the
	# object, since it stays a real, saved entry the whole time.
	_moving_original_id = target_id
	_moving_original_position = original_global_pos
	_moving_original_rotation_degrees = obj.rotation_degrees
	_moving_original_scale = current_visual_scale

	# Pull it out of PlacedObjects and strip the collision _generate_collisions
	# added at confirm time — otherwise it would collide with itself/the
	# player while being dragged around as a ghost again.
	_placed_objects_container.remove_child(obj)
	_strip_collision(obj)
	_make_ghost_transparent(obj)
	add_child(obj)

	# Briefly zero the transform to measure the model-space AABB the same way
	# _start_placement does — _get_aabb relies on global_transform being
	# identity for the result to mean "size in model units," which only
	# holds while position/rotation/scale are all zeroed. Restored immediately
	# after, before this frame ever renders, so nothing visibly jumps.
	obj.position = Vector3.ZERO
	obj.rotation = Vector3.ZERO
	obj.scale = Vector3.ONE
	_placement_base_aabb = _get_aabb(obj)

	_placement_base_scale = 1.0
	_placement_scale_factor = current_visual_scale  # preserve current size, don't re-normalize to 1.5m
	obj.scale = Vector3.ONE * (_placement_base_scale * _placement_scale_factor)
	obj.global_position = original_global_pos
	obj.rotation.y = original_yaw

	_current_object_path = saved_path
	_ghost_node = obj
	_placement_mode = true
	_ghost_manual_offset = Vector3.ZERO
	_ghost_wall_push = Vector3.ZERO

	Input.set_mouse_mode(Input.MOUSE_MODE_CAPTURED)
	var player = get_node_or_null("Player")
	if player:
		player._motion_suppress_frames = 3
		player._placement_mode = true

	_update_placement_prompt()
	print("object_placement: re-picked up '", saved_path, "' (id=", target_id, ") for moving")

# Recursively removes the StaticBody3D collision nodes _generate_collisions()
# attaches under each MeshInstance3D, so a re-picked-up object doesn't
# collide with itself/the player while it's being carried as a ghost.
func _strip_collision(node: Node):
	for child in node.get_children():
		if child is StaticBody3D:
			child.queue_free()
		else:
			_strip_collision(child)

# ── Persistence ───────────────────────────────────────────────────────────

# Saves all placed objects to placed_objects.json so they reload on next launch.
func _save_placed_objects():
	var file = FileAccess.open(PLACED_OBJECTS_FILE, FileAccess.WRITE)
	if file == null:
		push_error("object_placement: failed to open file for writing: " + PLACED_OBJECTS_FILE)
		return
	file.store_string(JSON.stringify(_placed_objects, "  "))
	file.close()
	print("object_placement: saved ", _placed_objects.size(), " objects to ", PLACED_OBJECTS_FILE)

# Loads all previously placed objects from placed_objects.json on startup.
func _load_placed_objects():
	if not FileAccess.file_exists(PLACED_OBJECTS_FILE):
		print("object_placement: no persistence file found, starting fresh")
		return

	var file = FileAccess.open(PLACED_OBJECTS_FILE, FileAccess.READ)
	if file == null:
		return
	var content = file.get_as_text()
	file.close()

	if content.is_empty():
		return

	var data = JSON.parse_string(content)
	if data == null or not data is Array:
		push_error("object_placement: invalid JSON in persistence file")
		return

	if _placed_objects_container == null:
		_placed_objects_container = Node3D.new()
		_placed_objects_container.name = "PlacedObjects"
		add_child(_placed_objects_container)

	# Older save files were written before objects had stable IDs (used for
	# targeted deletion). Backfill an ID for any such entry and re-save once
	# so every entry has one going forward.
	var backfilled_legacy_entry := false

	for entry in data:
		var path = entry.get("path", "")
		if path.is_empty():
			continue

		var placement_id = entry.get("id", "")
		if placement_id.is_empty():
			placement_id = _generate_placement_id()
			entry["id"] = placement_id
			backfilled_legacy_entry = true

		# Older save files stored an absolute path, which strands the
		# entry the moment the project folder gets renamed or moved (an
		# absolute path baked into JSON doesn't update itself). Resolve it
		# to a real absolute path for actually loading the file below, and
		# migrate the stored entry to repo-relative so this self-heals on
		# the next save instead of breaking again next time.
		var absolute_path = _to_absolute_path(path)
		var relative_path = _to_relative_path(absolute_path)
		if entry["path"] != relative_path:
			entry["path"] = relative_path
			backfilled_legacy_entry = true

		print("object_placement: loading saved object: ", absolute_path)
		var gltf = GLTFDocument.new()
		var state = GLTFState.new()
		var err = gltf.append_from_file(absolute_path, state)
		if err != OK:
			push_error("object_placement: failed to load saved GLB: " + absolute_path)
			continue

		var obj_node = gltf.generate_scene(state)
		obj_node.name = "PlacedObject"

		var pos = entry.get("position", [0, 0, 0])
		var rot = entry.get("rotation", [0, 0, 0])
		var scl = entry.get("scale", 1.0)

		obj_node.position = Vector3(pos[0], pos[1], pos[2])
		obj_node.rotation_degrees = Vector3(rot[0], rot[1], rot[2])
		obj_node.scale = Vector3.ONE * scl
		obj_node.set_meta("placement_id", placement_id)
		obj_node.set_meta("source_path", absolute_path)

		_generate_collisions(obj_node)
		_placed_objects_container.add_child(obj_node)
		_placed_objects.append(entry)

	print("object_placement: loaded ", _placed_objects.size(), " saved objects")

	if backfilled_legacy_entry:
		_save_placed_objects()

# Generates a unique-enough ID for a placed-object entry so it can be
# targeted for deletion later regardless of its position in the array.
func _generate_placement_id() -> String:
	return str(Time.get_ticks_usec()) + "_" + str(randi())

# ════════════════════════════════════════════════════════════════════════
# ── Gravity / Settling for Placed Objects ────────────────────────────────
# ════════════════════════════════════════════════════════════════════════
# Placed furniture uses static (immovable) trimesh collision, not full rigid-
# body physics — deliberately, so nothing slides or topples when the player
# bumps into it. That means nothing naturally falls when its support is
# removed. Instead, _delete_targeted_object() does a targeted "settle" pass
# for just the objects it identified as resting on the thing being deleted
# (see _is_resting_on_rids): cast straight down from each one's true bottom
# and animate it falling to whatever it actually lands on now, rather than
# leaving it floating.

# Checks one placed object and, if unsupported, tweens it down to its new
# resting surface. Uses _get_aabb() (also used for placement-time floor
# snapping) to get the object's TRUE world-space bounding box — it composes
# global_transform per mesh, so it works correctly here even though the
# object already has a real position/rotation/scale (not identity, unlike
# when it's called on a freshly-spawned ghost).
func _drop_object_to_support(obj: Node3D):
	var world_aabb = _get_aabb(obj)
	if world_aabb.size == Vector3.ZERO:
		return

	var bottom_y = world_aabb.position.y
	var center_x = world_aabb.position.x + world_aabb.size.x * 0.5
	var center_z = world_aabb.position.z + world_aabb.size.z * 0.5

	# Exclude the object's own collision shapes from the raycast — otherwise
	# it would immediately "land" on itself at distance zero.
	var exclude_rids: Array = []
	_collect_static_body_rids(obj, exclude_rids)

	var space_state = get_world_3d().direct_space_state
	var from = Vector3(center_x, bottom_y + 0.05, center_z)
	var to = Vector3(center_x, bottom_y - 50.0, center_z)
	var query = PhysicsRayQueryParameters3D.create(from, to, 1)
	query.collide_with_areas = false
	query.collide_with_bodies = true
	query.exclude = exclude_rids
	var result = space_state.intersect_ray(query)
	if result.is_empty():
		# Nothing below at all — shouldn't normally happen inside the house.
		# Leave it where it is rather than dropping it into the void.
		return

	var landing_y: float = result["position"].y
	var drop_distance = bottom_y - landing_y
	if drop_distance <= 0.01:
		return  # already resting on something — nothing to do

	var target_pos = Vector3(obj.global_position.x, obj.global_position.y - drop_distance, obj.global_position.z)

	# Animate the fall (eased like acceleration) instead of teleporting —
	# reads as "gravity took it" rather than a silent snap. Duration scales
	# with distance but is capped so a long drop doesn't feel sluggish.
	var tween = create_tween()
	tween.set_ease(Tween.EASE_IN)
	tween.set_trans(Tween.TRANS_QUAD)
	var fall_duration = clamp(drop_distance / 4.0, 0.15, 0.8)
	tween.tween_property(obj, "global_position", target_pos, fall_duration)
	tween.finished.connect(_sync_persisted_position.bind(obj))

# Recursively collects the PhysicsBody RIDs generated by create_trimesh_collision()
# under a placed object, so the settle raycast can exclude them (self-collision).
func _collect_static_body_rids(node: Node, out_rids: Array):
	if node is StaticBody3D:
		out_rids.append(node.get_rid())
	for child in node.get_children():
		_collect_static_body_rids(child, out_rids)

# After a settle-tween finishes, write the object's new resting position back
# into its matching persisted entry (by ID) and save, so a reload doesn't
# put it back in its old floating spot.
func _sync_persisted_position(obj: Node3D):
	if not is_instance_valid(obj):
		return
	var target_id: String = obj.get_meta("placement_id", "")
	if target_id.is_empty():
		return
	for i in range(_placed_objects.size()):
		if _placed_objects[i].get("id", "") == target_id:
			var p = obj.global_position
			_placed_objects[i]["position"] = [p.x, p.y, p.z]
			break
	_save_placed_objects()
