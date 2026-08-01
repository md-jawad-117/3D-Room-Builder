extends CharacterBody3D


const SPEED =3.0
const JUMP_VELOCITY = 4.0

# Capsule collision shape is 1.7m tall and centered on this node's own origin
# (no offset applied to the CollisionShape3D), so global_position.y sits at
# the capsule's vertical center, not the floor. Anything that needs the
# player's floor height must subtract this.
const CAPSULE_HALF_HEIGHT = 0.85

var gravity = 10.8

var camera: Camera3D
var raycast: RayCast3D
var mouse_sensitivity = 0.005

var current_interactable = null

# When mouse mode switches to CAPTURED, Godot warps the cursor to the
# window center, generating synthetic InputEventMouseMotion events with
# large relative deltas. These cause the view to snap. We suppress motion
# processing for a few frames after CAPTURED is set to swallow them.
var _motion_suppress_frames = 0

# Mouse motion is captured in _unhandled_input (per render frame) but applied
# in _physics_process (fixed tick), so look and movement stay in sync instead
# of fighting each other and causing jitter.
var _accumulated_mouse_delta = Vector2.ZERO

# Set by main.gd when the player is in object placement mode. While true,
# the normal interact action (E / left-click) is suppressed so it doesn't
# interfere with placement confirm (F) / cancel (ESC) / rotate (R).
var _placement_mode = false

# Set by main.gd when the furniture selection menu is open. While true,
# the normal interact action is suppressed, same as _placement_mode.
var _furniture_menu_visible = false


func _ready():

	# Setup Collision
	var coll = CollisionShape3D.new()
	var shape = CapsuleShape3D.new()
	shape.radius = 0.05
	shape.height = 1.7
	coll.shape = shape
	add_child(coll)
	
	# Setup Camera
	camera = Camera3D.new()
	camera.position = Vector3(0, 0.6, 0)
	camera.current = true
	add_child(camera)
	
	# Setup RayCast
	raycast = RayCast3D.new()
	raycast.target_position = Vector3(0, 0, -2.5)
	raycast.collision_mask = 1
	camera.add_child(raycast)

	# Deferred, not called directly here: the house now loads synchronously
	# in Main._ready(), so the player can spawn on frame 0 -- before the
	# game window has necessarily finished gaining OS focus. Capturing the
	# mouse that early can silently fail to engage, and nothing else would
	# retry it (the window's one-time focus-in notification may already have
	# fired before this node existed to catch it in _notification() below).
	# Waiting a frame lets the window finish settling first.
	_capture_mouse_deferred.call_deferred()

func _capture_mouse_deferred():
	Input.set_mouse_mode(Input.MOUSE_MODE_CAPTURED)

# If the OS window loses input focus for any reason (a very fast mouse flick
# escaping the window edge, alt-tab, a stray click on the title bar), Godot
# silently drops mouse capture and nothing re-engages it — look input then
# goes to the desktop instead of the game, which feels like rotation
# "sticking," and the literal cursor is left visibly wandering outside the
# view. Re-capture automatically whenever the window regains focus, unless
# we're mid-placement (ESC/mouse release there is handled deliberately).
func _notification(what):
	if what == NOTIFICATION_APPLICATION_FOCUS_IN:
		if not _placement_mode:
			Input.set_mouse_mode(Input.MOUSE_MODE_CAPTURED)
			_motion_suppress_frames = 3

func _unhandled_input(event):
	if event is InputEventMouseMotion and Input.get_mouse_mode() == Input.MOUSE_MODE_CAPTURED:
		# Suppress synthetic warp-to-center events generated when CAPTURED
		# mode is (re)engaged. These have large relative deltas that snap
		# the view back to a fixed position.
		if _motion_suppress_frames > 0:
			_motion_suppress_frames -= 1
			return
		_accumulated_mouse_delta += event.relative
		
	if event is InputEventKey and event.pressed and event.keycode == KEY_ESCAPE:
		# During placement mode, ESC is handled by main.gd's place_cancel action.
		# Don't toggle mouse mode here — it would fight with the placement cancel.
		if not _placement_mode:
			if Input.get_mouse_mode() == Input.MOUSE_MODE_CAPTURED:
				Input.set_mouse_mode(Input.MOUSE_MODE_VISIBLE)
			else:
				Input.set_mouse_mode(Input.MOUSE_MODE_CAPTURED)
				_motion_suppress_frames = 3  # swallow warp-to-center synthetic events

			
	# Suppress the normal interact action during placement mode so left-click
	# doesn't trigger object interactions while the player is placing an object.
	if not _placement_mode and not _furniture_menu_visible and event.is_action_pressed("interact"):
		if current_interactable and current_interactable.has_method("interact"):
			current_interactable.interact()


func _physics_process(delta):
	if _accumulated_mouse_delta != Vector2.ZERO:
		rotate_y(-_accumulated_mouse_delta.x * mouse_sensitivity)
		camera.rotate_x(-_accumulated_mouse_delta.y * mouse_sensitivity)
		camera.rotation.x = clamp(camera.rotation.x, -PI/2.05, PI/2.05)
		_accumulated_mouse_delta = Vector2.ZERO

	if Input.get_mouse_mode() == Input.MOUSE_MODE_CAPTURED:
		_enforce_mouse_capture()

	# Add the gravity.
	if not is_on_floor():
		velocity.y -= gravity * delta

	# Handle Jump.
	if Input.is_action_just_pressed("jump") and is_on_floor():
		velocity.y = JUMP_VELOCITY

	# Get the input direction and handle the movement/deceleration.
	var input_dir = Input.get_vector("move_left", "move_right", "move_forward", "move_backward")
	var direction = (transform.basis * Vector3(input_dir.x, 0, input_dir.y)).normalized()
	if direction:
		velocity.x = direction.x * SPEED
		velocity.z = direction.z * SPEED
	else:
		velocity.x = move_toward(velocity.x, 0, SPEED)
		velocity.z = move_toward(velocity.z, 0, SPEED)

	move_and_slide()
	
	# Skip interaction checks during placement mode — otherwise
	# _check_interaction() calls ui.hide_prompt() every frame and
	# overwrites the placement height display.
	if not _placement_mode:
		_check_interaction()

# Safety net for a known Godot/Windows issue: on multi-monitor setups where
# displays use different DPI scaling, the native OS cursor clip
# (MOUSE_MODE_CAPTURED's underlying ClipCursor call) can be computed in the
# wrong coordinate space, so the clip rectangle doesn't line up with the
# window on one or more edges — the cursor "leaks" through that edge onto an
# adjacent monitor instead of staying pinned. This checks the TRUE OS cursor
# position (DisplayServer, global screen space) against the window's actual
# screen rectangle every physics tick, and force-warps it back to center
# using Godot's own coordinate math (Input.warp_mouse, window-local space) if
# the native clip has failed to hold it — independent of whatever the buggy
# native clip thinks the boundary is.
func _enforce_mouse_capture():
	var window := get_window()
	var window_rect := Rect2i(window.position, window.size)
	var screen_pos := DisplayServer.mouse_get_position()
	if not window_rect.has_point(screen_pos):
		Input.warp_mouse(window.size / 2)
		_motion_suppress_frames = 3

func _check_interaction():
	if raycast.is_colliding():
		var collider = raycast.get_collider()
		# is_colliding() reflects last physics tick's result; if that collider
		# was just freed (e.g. deleting a placed object your crosshair was
		# resting on — see main.gd's delete-object flow) get_collider() can
		# return null a frame before the raycast re-updates. Guard instead of
		# crashing on get_parent().
		if collider == null:
			_clear_interaction()
			return
		var parent = collider.get_parent() # Parent is MeshInstance3D where we attach the script
		if parent and parent.has_method("interact"):
			if current_interactable != parent:
				current_interactable = parent
				_update_ui_prompt(current_interactable.prompt_text)
		elif collider and collider.has_method("interact"):
			if current_interactable != collider:
				current_interactable = collider
				_update_ui_prompt(current_interactable.prompt_text)
		else:
			_clear_interaction()
	else:
		_clear_interaction()

func _update_ui_prompt(text: String):
	var ui = get_tree().root.get_node_or_null("Main/UI")
	if ui and ui.has_method("show_prompt"):
		ui.show_prompt(text)

func _clear_interaction():
	if current_interactable:
		current_interactable = null
		var ui = get_tree().root.get_node_or_null("Main/UI")
		if ui and ui.has_method("hide_prompt"):
			ui.hide_prompt()

# ── Object placement support ─────────────────────────────────────────────
# Returns the world-space hit point and surface normal of a long raycast from
# the camera's center. Used by main.gd to position the placement ghost preview.
# Returns an empty Dictionary if nothing is hit within range.
func get_camera_ray_hit() -> Dictionary:
	# Use a dedicated raycast from the camera's global position forward, for
	# object placement. Kept short (3m) so the ghost always lands within easy
	# reach — a longer reach meant the ghost could spawn/track all the way
	# across a room to whatever the camera happened to be facing.
	var space_state = get_world_3d().direct_space_state
	var from = camera.global_position
	var forward = -camera.global_transform.basis.z.normalized()
	var to = from + forward * 3.0

	var query = PhysicsRayQueryParameters3D.create(from, to, 1)
	query.collide_with_areas = false
	query.collide_with_bodies = true

	var result = space_state.intersect_ray(query)
	if result.is_empty():
		return {}

	return {
		"position": result["position"],
		"normal": result["normal"],
		"collider": result["collider"]
	}
