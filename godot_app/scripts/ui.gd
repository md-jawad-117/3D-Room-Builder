extends CanvasLayer

var prompt_label: Label
var crosshair: Control

# ── Furniture menu overlay ──────────────────────────────────────────────
# Shown when the player presses "." — displays the furniture list with
# number-key hints so the player can select without releasing the mouse.
var _furniture_panel: PanelContainer
var _furniture_vbox: VBoxContainer
var _furniture_title: Label
var _furniture_visible: bool = false

func _ready():
	# Setup Crosshair
	crosshair = ColorRect.new()
	crosshair.color = Color(1, 1, 1, 0.8)
	crosshair.custom_minimum_size = Vector2(4, 4)
	crosshair.set_anchors_preset(Control.PRESET_CENTER)
	
	var crosshair_container = CenterContainer.new()
	crosshair_container.set_anchors_preset(Control.PRESET_FULL_RECT)
	crosshair_container.add_child(crosshair)
	add_child(crosshair_container)
	
	# Setup Interaction Prompt Label — with dark background panel so it's
	# visible against any 3D scene. Large font, centered at bottom.
	var prompt_panel = PanelContainer.new()
	
	var prompt_bg = StyleBoxFlat.new()
	prompt_bg.bg_color = Color(0, 0, 0, 0.85)
	prompt_bg.content_margin_left = 12
	prompt_bg.content_margin_right = 12
	prompt_bg.content_margin_top = 6
	prompt_bg.content_margin_bottom = 6
	prompt_bg.corner_radius_top_left = 8
	prompt_bg.corner_radius_top_right = 8
	prompt_bg.corner_radius_bottom_left = 8
	prompt_bg.corner_radius_bottom_right = 8
	prompt_panel.add_theme_stylebox_override("panel", prompt_bg)
	
	prompt_label = Label.new()
	prompt_label.text = ""
	prompt_label.horizontal_alignment = HORIZONTAL_ALIGNMENT_CENTER
	prompt_label.add_theme_font_size_override("font_size", 16)
	prompt_label.add_theme_color_override("font_color", Color(1, 1, 1))
	prompt_label.add_theme_color_override("font_outline_color", Color(0, 0, 0))
	prompt_label.add_theme_constant_override("outline_size", 3)
	prompt_panel.add_child(prompt_label)
	
	# Place panel at top-center. Use a HBoxContainer with center alignment
	# so the panel is only as wide as its text content, not full screen.
	var prompt_holder = HBoxContainer.new()
	prompt_holder.set_anchors_preset(Control.PRESET_TOP_WIDE)
	prompt_holder.alignment = BoxContainer.ALIGNMENT_CENTER
	prompt_holder.add_theme_constant_override("separation", 0)
	prompt_holder.mouse_filter = Control.MOUSE_FILTER_IGNORE
	
	var prompt_margin = MarginContainer.new()
	prompt_margin.add_theme_constant_override("margin_top", 16)
	prompt_margin.add_child(prompt_panel)
	
	prompt_holder.add_child(prompt_margin)
	add_child(prompt_holder)




	
	# Setup controls hint at the start
	var controls_hint = Label.new()
	controls_hint.text = "Controls:\nWASD - Move\nSpace - Jump\nMouse - Look\nE / Left Click - Interact\n. - Furniture Menu\n1-9 - Select | Tab - Category | [ ] - Page\nF - Place | R - Rotate | Q - Cancel\nArrows/PgUp/PgDn - Nudge (while placing or aiming at an object)\nLooking at a placed object:\n  X - Remove | R - Rotate | Wheel - Resize | M - Move\nESC - Release Mouse"
	controls_hint.add_theme_font_size_override("font_size", 11)
	controls_hint.add_theme_color_override("font_outline_color", Color(0, 0, 0))
	controls_hint.add_theme_constant_override("outline_size", 2)
	
	var top_margin = MarginContainer.new()
	top_margin.set_anchors_preset(Control.PRESET_TOP_LEFT)
	top_margin.add_theme_constant_override("margin_top", 16)
	top_margin.add_theme_constant_override("margin_left", 16)
	top_margin.add_child(controls_hint)
	add_child(top_margin)
	
	# Setup furniture menu panel (hidden by default)
	_setup_furniture_panel()
	
	# Recursively set mouse filter to ignore so UI doesn't block player mouse look
	for child in get_children():
		_ignore_mouse(child)

func _ignore_mouse(node: Node):
	if node is Control:
		node.mouse_filter = Control.MOUSE_FILTER_IGNORE
	for child in node.get_children():
		_ignore_mouse(child)

func show_prompt(text: String):
	prompt_label.text = text

func hide_prompt():
	prompt_label.text = ""

# ════════════════════════════════════════════════════════════════════════
# ── Furniture menu overlay ───────────────────────────────────────────────
# ════════════════════════════════════════════════════════════════════════
# Called by main.gd when the player presses "." — shows a list of furniture
# with number-key hints. The player selects with 1-7, then places with F.

func _setup_furniture_panel():
	_furniture_panel = PanelContainer.new()
	_furniture_panel.set_anchors_preset(Control.PRESET_CENTER)
	_furniture_panel.custom_minimum_size = Vector2(300, 0)
	_furniture_panel.visible = false
	
	# Semi-transparent dark background
	var stylebox = StyleBoxFlat.new()
	stylebox.bg_color = Color(0.1, 0.1, 0.1, 0.9)
	stylebox.border_width_left = 2
	stylebox.border_width_right = 2
	stylebox.border_width_top = 2
	stylebox.border_width_bottom = 2
	stylebox.border_color = Color(0.3, 0.6, 1.0, 0.8)
	stylebox.content_margin_left = 16
	stylebox.content_margin_right = 16
	stylebox.content_margin_top = 12
	stylebox.content_margin_bottom = 12
	_furniture_panel.add_theme_stylebox_override("panel", stylebox)
	
	_furniture_vbox = VBoxContainer.new()
	_furniture_vbox.add_theme_constant_override("separation", 4)
	_furniture_panel.add_child(_furniture_vbox)
	
	_furniture_title = Label.new()
	_furniture_title.text = "📦 Furniture — Press 1-7 to select"
	_furniture_title.horizontal_alignment = HORIZONTAL_ALIGNMENT_CENTER
	_furniture_title.add_theme_font_size_override("font_size", 18)
	_furniture_title.add_theme_color_override("font_outline_color", Color(0, 0, 0))
	_furniture_title.add_theme_constant_override("outline_size", 3)
	_furniture_vbox.add_child(_furniture_title)
	
	add_child(_furniture_panel)

func show_furniture_menu(furniture_list: Array, title: String = "📦 Furniture — Press 1-9 to select"):
	_furniture_title.text = "📦 " + title

	# Clear old entries (keep the title)
	for child in _furniture_vbox.get_children():
		if child != _furniture_title:
			child.queue_free()

	# Add one row per furniture item
	for i in range(furniture_list.size()):
		var item_name = furniture_list[i].get_file().get_basename().capitalize()
		var row = Label.new()
		row.text = "  [%d]  %s" % [i + 1, item_name]
		row.add_theme_font_size_override("font_size", 16)
		row.add_theme_color_override("font_outline_color", Color(0, 0, 0))
		row.add_theme_constant_override("outline_size", 3)
		_furniture_vbox.add_child(row)

	if furniture_list.is_empty():
		var empty_row = Label.new()
		empty_row.text = "  (no items found)"
		empty_row.add_theme_font_size_override("font_size", 16)
		empty_row.add_theme_color_override("font_outline_color", Color(0, 0, 0))
		empty_row.add_theme_constant_override("outline_size", 3)
		_furniture_vbox.add_child(empty_row)

	# Add hint at bottom
	var hint = Label.new()
	hint.text = "\nTab: category | [ ]: page | . close | Q cancel"
	hint.add_theme_font_size_override("font_size", 13)
	hint.add_theme_color_override("font_color", Color(0.7, 0.7, 0.7))
	hint.add_theme_color_override("font_outline_color", Color(0, 0, 0))
	hint.add_theme_constant_override("outline_size", 2)
	hint.horizontal_alignment = HORIZONTAL_ALIGNMENT_CENTER
	_furniture_vbox.add_child(hint)
	
	_furniture_panel.visible = true
	_furniture_visible = true

func hide_furniture_menu():
	_furniture_panel.visible = false
	_furniture_visible = false
