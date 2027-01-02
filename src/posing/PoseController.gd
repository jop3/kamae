class_name PoseController
extends Node
## Selection, FK rotation (gizmo + sliders), root placement and undo/redo.

signal selection_changed(rig: CharacterRig, bone_name: String)
signal limb_changed(rig: CharacterRig, limb_key: String)
signal pose_changed

const HANDLE_PICK_LAYER := 4
const BONE_PICK_LAYER := 2

var scene: PosingScene
var camera: Camera3D
var gizmo: RotationGizmo
## Set by whoever owns the grips; a wrist edit on a gripping hand re-captures the grip's offset.
var director: GripDirector
var undo := UndoRedo.new()

var selected_rig: CharacterRig
var _known_characters := 0
var _mode_change_pending: Dictionary = {}   ## "id/limb" -> true while an IK/FK bake is in flight
var selected_bone := ""
var selected_limb := ""      ## limb key while an IK handle is selected, else ""
var _drag_old_rot := Quaternion.IDENTITY
var _drag_edit: Dictionary = {}
var _dragging_handle: LimbHandle
var _drag_plane := Plane()
var _drag_handle_start := Vector3.ZERO


func setup(posing_scene: PosingScene, cam: Camera3D, giz: RotationGizmo) -> void:
	scene = posing_scene
	camera = cam
	gizmo = giz
	gizmo.camera = cam
	gizmo.drag_started.connect(_on_gizmo_drag_started)
	gizmo.rotated.connect(_on_gizmo_rotated)
	gizmo.drag_ended.connect(_on_gizmo_drag_ended)
	scene.characters_changed.connect(_on_characters_changed)
	_on_characters_changed()


func _on_characters_changed() -> void:
	for rig in scene.characters:
		if not rig.has_node("PickCapsules"):
			var pc := PickCapsules.new()
			pc.name = "PickCapsules"
			rig.add_child(pc)
			pc.build(rig)
	# A removed rig is only queue_free'd, so is_instance_valid still says yes here; ask the scene.
	if selected_rig and not scene.characters.has(selected_rig):
		select(null, "")
	# Undo entries bind rig objects; once a rig is gone every older entry would touch a freed
	# node, so the history is dropped with it.
	var alive := scene.characters.size()
	if alive < _known_characters:
		undo.clear_history()
	_known_characters = alive


# ---------------------------------------------------------------- selection

func select(rig: CharacterRig, bone_name: String) -> void:
	selected_rig = rig
	selected_bone = bone_name
	selected_limb = rig.limb_for_bone(bone_name) if (rig and bone_name != "") else ""
	if rig and bone_name != "":
		_place_gizmo()
	else:
		gizmo.detach()
	selection_changed.emit(rig, bone_name)


func pick_bone(mouse: Vector2) -> Dictionary:
	var area := _raycast_area(mouse, BONE_PICK_LAYER)
	if area == null:
		return {}
	return {"character_id": area.get_meta("character_id"), "bone_name": area.get_meta("bone_name")}


## IK target / pole ball under the mouse, or null.
func pick_handle(mouse: Vector2) -> LimbHandle:
	var area := _raycast_area(mouse, HANDLE_PICK_LAYER)
	if area == null:
		return null
	var handle := area.get_parent()
	# Area3Ds collide whether or not they are drawn; a hidden ball must not steal the click.
	return handle if handle is LimbHandle and handle.is_visible_in_tree() else null


func _raycast_area(mouse: Vector2, layer: int) -> Node:
	var space := camera.get_world_3d().direct_space_state
	var from := camera.project_ray_origin(mouse)
	var to := from + camera.project_ray_normal(mouse) * 100.0
	var q := PhysicsRayQueryParameters3D.create(from, to, layer)
	q.collide_with_areas = true
	q.collide_with_bodies = false
	# Areas are hit whether or not they are drawn: a hidden figure does not take the click from the
	# one behind it.
	for i in 256:
		var hit := space.intersect_ray(q)
		if hit.is_empty():
			return null
		var area: Node = hit["collider"]
		var rig := scene.get_character(area.get_meta("character_id", "")) if area.has_meta("character_id") else null
		if rig == null or rig.visible:
			return area
		q.exclude = q.exclude + [hit["rid"]]
	return null


func _place_gizmo() -> void:
	# The solved pose, so the gizmo sits on an IK-placed hand rather than on its authored pose.
	var g := selected_rig.bone_world_transform(selected_bone)
	gizmo.attach(g.origin, g.basis.orthonormalized())


# ---------------------------------------------------------------- input

func _input(event: InputEvent) -> void:
	if camera == null:
		return
	# This runs before the panel sees the event: what is meant for the panel is left to it.
	if event is InputEventMouseButton and event.pressed and get_viewport().gui_get_hovered_control() != null:
		return
	if event is InputEventKey and (get_viewport().gui_get_focus_owner() is LineEdit or get_viewport().gui_get_focus_owner() is TextEdit):
		return
	if event is InputEventMouseButton and event.button_index == MOUSE_BUTTON_LEFT:
		if event.pressed:
			var handle := pick_handle(event.position)
			if handle:
				begin_handle_drag(handle, event.position)
				get_viewport().set_input_as_handled()
				return
			var ring := gizmo.pick(event.position)
			if ring >= 0:
				gizmo.begin_drag(ring, event.position)
				get_viewport().set_input_as_handled()
				return
			var hit := pick_bone(event.position)
			if not hit.is_empty():
				select(scene.get_character(hit["character_id"]), hit["bone_name"])
				get_viewport().set_input_as_handled()
		else:
			if _dragging_handle:
				end_handle_drag()
				get_viewport().set_input_as_handled()
			elif gizmo.active_axis >= 0:
				gizmo.end_drag()
				get_viewport().set_input_as_handled()
	elif event is InputEventMouseMotion:
		if _dragging_handle:
			drag_handle_to(event.position)
			get_viewport().set_input_as_handled()
		elif gizmo.active_axis >= 0:
			gizmo.drag_to(event.position)
			get_viewport().set_input_as_handled()
		else:
			gizmo.hover_axis = gizmo.pick(event.position)
	elif event is InputEventKey and event.pressed and event.ctrl_pressed:
		if event.keycode == KEY_Z and not event.shift_pressed:
			undo.undo(); pose_changed.emit(); _refresh_gizmo()
			get_viewport().set_input_as_handled()
		elif event.keycode == KEY_Y or (event.keycode == KEY_Z and event.shift_pressed):
			undo.redo(); pose_changed.emit(); _refresh_gizmo()
			get_viewport().set_input_as_handled()


func _process(_d: float) -> void:
	if selected_rig and selected_bone != "" and gizmo.active_axis < 0 and _dragging_handle == null:
		_place_gizmo()


func _refresh_gizmo() -> void:
	if selected_rig and selected_bone != "":
		_place_gizmo()


# ---------------------------------------------------------------- FK editing

## The limb whose IK target owns this bone's rotation, or null. A hand on an IK arm with
## "turn" on (every gripping hand) is oriented by HandOrient every frame, so a rotation written
## to the bone itself would be overwritten; the edit has to go to the target instead. In FK,
## and in IK without orientation, the wrist is an ordinary bone (TwoBoneIK3D never touches it).
func target_driven_limb(rig: CharacterRig, bone_name: String) -> Limb:
	for key in rig.limbs:
		var limb: Limb = rig.limbs[key]
		if limb.end_bone == bone_name and limb.mode == Limb.Mode.IK and limb.orient_to_target:
			return limb
	return null


## The bone's local rotation as it is on screen: the authored value, or for a target-driven
## wrist the solved one (the target's orientation against the solved forearm).
func get_bone_rotation(rig: CharacterRig, bone_name: String) -> Quaternion:
	var limb := target_driven_limb(rig, bone_name)
	if limb:
		var sk := rig.skeleton
		var parent := sk.get_bone_parent(sk.find_bone(bone_name))
		var parent_basis := rig.bone_world_transform(sk.get_bone_name(parent)).basis.orthonormalized()
		var hand_basis := rig.bone_world_transform(bone_name).basis.orthonormalized()
		return (parent_basis.inverse() * hand_basis).orthonormalized().get_rotation_quaternion()
	return rig.skeleton.get_bone_pose_rotation(rig.skeleton.find_bone(bone_name))


func set_bone_rotation(rig: CharacterRig, bone_name: String, q: Quaternion) -> void:
	var limb := target_driven_limb(rig, bone_name)
	if limb:
		# Wanted world orientation against the solved forearm; the target carries it from here.
		var sk := rig.skeleton
		var parent := sk.get_bone_parent(sk.find_bone(bone_name))
		var parent_basis := rig.bone_world_transform(sk.get_bone_name(parent)).basis.orthonormalized()
		_set_target_basis(rig, limb, (parent_basis * Basis(q.normalized())).orthonormalized())
	else:
		rig.skeleton.set_bone_pose_rotation(rig.skeleton.find_bone(bone_name), within_range(rig, bone_name, q))
	pose_changed.emit()


## A rotation asked of a bone, held inside what that joint can do (Joints): the rings and the
## sliders stop at the joint's range rather than posing a wrist a wrist cannot make. A bone that
## is not a joint in the catalogue (the hips) is free.
func within_range(rig: CharacterRig, bone_name: String, q: Quaternion) -> Quaternion:
	if rig.joints and rig.joints.has(bone_name):
		return Joints.clamp_rotation(rig.joints.specs[bone_name], q.normalized())
	return q.normalized()


## Turns a target-driven hand: the IK target takes the orientation, and a grip on that hand
## re-captures its offset so the new wrist angle is what the grip keeps from now on.
func _set_target_basis(rig: CharacterRig, limb: Limb, basis: Basis) -> void:
	limb.target.global_basis = basis
	if director:
		var grip := director.grip_on_limb(rig.character_id, limb.key)
		if grip:
			grip.offset = grip.target.world_transform().affine_inverse() * limb.target.global_transform


## Rotate the selected bone about a world-space axis (used by the gizmo).
func rotate_selected_world(axis_world: Vector3, angle: float) -> void:
	var sk := selected_rig.skeleton
	var idx := sk.find_bone(selected_bone)
	var limb := target_driven_limb(selected_rig, selected_bone)
	if limb:
		_set_target_basis(selected_rig, limb, (Basis(axis_world.normalized(), angle) * limb.target.global_basis).orthonormalized())
		pose_changed.emit()
		return
	var axis_skel := (sk.global_transform.basis.inverse() * axis_world).normalized()
	var g := sk.get_bone_global_pose(idx)
	var new_basis := Basis(axis_skel, angle) * g.basis
	var parent := sk.get_bone_parent(idx)
	var parent_basis := sk.get_bone_global_pose(parent).basis if parent >= 0 else Basis.IDENTITY
	var local := (parent_basis.inverse() * new_basis).orthonormalized()
	sk.set_bone_pose_rotation(idx, within_range(selected_rig, selected_bone, local.get_rotation_quaternion()))
	pose_changed.emit()


func _on_gizmo_drag_started() -> void:
	_drag_edit = begin_bone_edit(selected_rig, selected_bone)


func _on_gizmo_rotated(axis_world: Vector3, angle: float) -> void:
	rotate_selected_world(axis_world, angle)


func _on_gizmo_drag_ended() -> void:
	commit_bone_edit(selected_rig, selected_bone, _drag_edit)


## Where a bone is before an edit, for commit_bone_edit: its local rotation, and for a
## target-driven hand the target's orientation as well. The local rotation of such a hand is
## measured against a forearm that rolls to suit the hand (HandOrient), so it is not a value
## that can be handed back and land in the same place; the target's orientation is.
func begin_bone_edit(rig: CharacterRig, bone_name: String) -> Dictionary:
	var edit := {"q": get_bone_rotation(rig, bone_name)}
	var limb := target_driven_limb(rig, bone_name)
	if limb:
		edit["basis"] = limb.target.global_basis.orthonormalized()
	return edit


## Records the edit begun with begin_bone_edit as one undo step (the new value is already applied).
func commit_bone_edit(rig: CharacterRig, bone_name: String, edit: Dictionary) -> void:
	var limb := target_driven_limb(rig, bone_name)
	if limb and edit.has("basis"):
		var old_b: Basis = edit["basis"]
		var new_b := limb.target.global_basis.orthonormalized()
		if old_b.is_equal_approx(new_b):
			return
		undo.create_action("Rotate %s" % bone_name)
		undo.add_do_method(_set_target_basis_and_notify.bind(rig, limb, new_b))
		undo.add_undo_method(_set_target_basis_and_notify.bind(rig, limb, old_b))
		undo.commit_action(false)
		return
	commit_bone_rotation(rig, bone_name, edit["q"], get_bone_rotation(rig, bone_name))


func _set_target_basis_and_notify(rig: CharacterRig, limb: Limb, basis: Basis) -> void:
	_set_target_basis(rig, limb, basis)
	pose_changed.emit()


## Record an undoable rotation change (the new value is already applied). For a target-driven
## hand prefer begin_bone_edit / commit_bone_edit, which undo through the target.
func commit_bone_rotation(rig: CharacterRig, bone_name: String, old_q: Quaternion, new_q: Quaternion) -> void:
	if old_q.is_equal_approx(new_q):
		return
	undo.create_action("Rotate %s" % bone_name)
	undo.add_do_method(set_bone_rotation.bind(rig, bone_name, new_q))
	undo.add_undo_method(set_bone_rotation.bind(rig, bone_name, old_q))
	undo.commit_action(false)


## Poses a joint by its anatomical angles (Joints): flexion, abduction and twist in degrees,
## clamped to what the joint can do. Only for bones in the joint catalogue.
func set_joint_angles(rig: CharacterRig, bone_name: String, flex: float, abd: float, twist: float) -> void:
	var spec: Dictionary = rig.joints.specs[bone_name]
	var c := Joints.clamp_angles(spec, {"flex": flex, "abd": abd, "twist": twist})
	set_bone_rotation(rig, bone_name, Joints.rotation(spec, c["flex"], c["abd"], c["twist"]))


## The selected bone's anatomical angles as they are on screen, or empty for a bone that is not
## a joint in the catalogue (the hips).
func get_joint_angles(rig: CharacterRig, bone_name: String) -> Dictionary:
	if rig.joints == null or not rig.joints.has(bone_name):
		return {}
	return Joints.angles(rig.joints.specs[bone_name], get_bone_rotation(rig, bone_name))


func reset_bone(rig: CharacterRig, bone_name: String) -> void:
	var sk := rig.skeleton
	var idx := sk.find_bone(bone_name)
	var edit := begin_bone_edit(rig, bone_name)
	set_bone_rotation(rig, bone_name, sk.get_bone_rest(idx).basis.get_rotation_quaternion())
	commit_bone_edit(rig, bone_name, edit)


# ---------------------------------------------------------------- root placement

## Places a character. `pitch` tips it forward, `roll` tips it sideways: a figure that is falling
## or already down is not upright, and before these existed it could only ever stand and turn.
##
## `plant` names limbs whose IK target keeps its place on the mat while the body moves. The
## targets hang under the root, so without this a foot goes wherever the body goes: dropping the
## hips takes the feet down with them instead of bending the knees, and turning the body drags
## both feet round instead of pivoting on one. Everything a leg does that is not simply carrying
## the figure somewhere else needs a foot left where it is.
func set_root(rig: CharacterRig, pos: Vector3, yaw: float, pitch := 0.0, roll := 0.0, plant: Array = []) -> void:
	var held := {}
	for key: String in plant:
		if rig.limbs.has(key):
			held[key] = (rig.limbs[key] as Limb).target.global_transform
	rig.position = pos
	rig.rotation = Vector3(pitch, yaw, roll)
	for key: String in held:
		(rig.limbs[key] as Limb).target.global_transform = held[key]
	pose_changed.emit()


func commit_root(rig: CharacterRig, old_pos: Vector3, old_rot: Vector3, new_pos: Vector3, new_rot: Vector3) -> void:
	if old_pos.is_equal_approx(new_pos) and old_rot.is_equal_approx(new_rot):
		return
	undo.create_action("Move %s" % rig.display_name)
	undo.add_do_method(set_root.bind(rig, new_pos, new_rot.y, new_rot.x, new_rot.z))
	undo.add_undo_method(set_root.bind(rig, old_pos, old_rot.y, old_rot.x, old_rot.z))
	undo.commit_action(false)


# ---------------------------------------------------------------- IK handles

## Drags a target or pole in the plane that faces the camera through the ball's current position,
## which is the most predictable mapping from 2D mouse movement to 3D placement.
func begin_handle_drag(handle: LimbHandle, mouse: Vector2) -> void:
	_dragging_handle = handle
	_drag_handle_start = handle.global_position
	_drag_plane = Plane(-camera.global_basis.z, handle.global_position)
	var rig := scene.get_character(handle.get_child(1).get_meta("character_id"))
	var limb_key: String = handle.get_child(1).get_meta("limb_key")
	if rig:
		select(rig, rig.limbs[limb_key].end_bone)


func drag_handle_to(mouse: Vector2) -> void:
	var from := camera.project_ray_origin(mouse)
	var dir := camera.project_ray_normal(mouse)
	var hit = _drag_plane.intersects_ray(from, dir)
	if hit != null:
		var pos: Vector3 = hit
		if not _dragging_handle.is_pole:
			pos = keep_out_of_other_bodies(_dragging_handle, pos)
		_dragging_handle.global_position = pos
		pose_changed.emit()


## A hand or foot target dragged into another figure stops at that figure's skin instead of
## going through it. The character's own body is not solid to its own hands (arms cross the
## chest all the time); a grip decides what a hand may overlap on the other body.
func keep_out_of_other_bodies(handle: LimbHandle, pos: Vector3) -> Vector3:
	var own_id: String = handle.get_child(1).get_meta("character_id")
	var out := pos
	for rig in scene.characters:
		if rig.character_id == own_id or not rig.visible:
			continue
		out = BodyCapsules.push_out(out, GripDirector.HAND_RADIUS, rig)
	return out


func end_handle_drag() -> void:
	var handle := _dragging_handle
	_dragging_handle = null
	commit_handle_move(handle, _drag_handle_start, handle.global_position)


func set_handle_position(handle: LimbHandle, pos: Vector3) -> void:
	handle.global_position = pos
	pose_changed.emit()


func commit_handle_move(handle: LimbHandle, old_pos: Vector3, new_pos: Vector3) -> void:
	if old_pos.is_equal_approx(new_pos):
		return
	undo.create_action("Move %s" % handle.name)
	undo.add_do_method(set_handle_position.bind(handle, new_pos))
	undo.add_undo_method(set_handle_position.bind(handle, old_pos))
	undo.commit_action(false)


# ---------------------------------------------------------------- IK / FK mode

## Switches a limb between IK and FK without letting it jump.
## Going to FK bakes the solved rotations, which can only be read while the skeleton reports the
## solved pose, so this waits one skeleton_updated before switching the modifier off.
func set_limb_mode(rig: CharacterRig, limb_key: String, mode: int) -> void:
	var limb: Limb = rig.limbs[limb_key]
	if limb.mode == mode:
		return
	var pending_key := "%s/%s" % [rig.character_id, limb_key]
	if _mode_change_pending.get(pending_key, false):
		return   # a bake for this limb is already in flight; a second click must not double it
	var before := limb.capture_solved_rotations()
	if mode == Limb.Mode.FK:
		_mode_change_pending[pending_key] = true
		var solved := await capture_solved_rotations(limb)
		# The solved values are captured inside skeleton_updated, but writing them there is
		# pointless: Skeleton3D restores the authored pose right after the modifiers run. Wait for
		# the frame boundary, then write, so the baked rotations survive.
		await get_tree().process_frame
		_mode_change_pending.erase(pending_key)
		if not is_instance_valid(rig) or not scene.characters.has(rig) or limb.mode == mode:
			return   # the rig went away, or the mode already changed, while we waited
		rig.set_limb_mode(limb_key, Limb.Mode.FK)
		limb.apply_rotations(solved)
		_record_mode_change(rig, limb_key, Limb.Mode.IK, Limb.Mode.FK, before, solved)
	else:
		rig.set_limb_mode(limb_key, Limb.Mode.IK)
		_record_mode_change(rig, limb_key, Limb.Mode.FK, Limb.Mode.IK, before, before)
	limb_changed.emit(rig, limb_key)
	pose_changed.emit()


## Reads the limb's rotations as the IK solver leaves them, from inside skeleton_updated.
func capture_solved_rotations(limb: Limb) -> Dictionary:
	# The callback writes into a dictionary rather than a local: GDScript lambdas capture locals
	# by value, so assigning to one inside the callback would never reach the caller.
	var box := {}
	var grab := func(): box["rotations"] = limb.capture_solved_rotations()
	limb.skeleton.skeleton_updated.connect(grab, CONNECT_ONE_SHOT)
	await limb.skeleton.skeleton_updated
	return box.get("rotations", {})


func _record_mode_change(rig: CharacterRig, limb_key: String, from_mode: int, to_mode: int, old_rot: Dictionary, new_rot: Dictionary) -> void:
	undo.create_action("%s %s" % ["FK" if to_mode == Limb.Mode.FK else "IK", limb_key])
	undo.add_do_method(_apply_mode.bind(rig, limb_key, to_mode, new_rot))
	undo.add_undo_method(_apply_mode.bind(rig, limb_key, from_mode, old_rot))
	undo.commit_action(false)


func _apply_mode(rig: CharacterRig, limb_key: String, mode: int, rotations: Dictionary) -> void:
	rig.set_limb_mode(limb_key, mode)
	if mode == Limb.Mode.FK:
		rig.limbs[limb_key].apply_rotations(rotations)
	limb_changed.emit(rig, limb_key)
	pose_changed.emit()


# ---------------------------------------------------------------- fingers

func set_finger_curl(rig: CharacterRig, side: String, finger: String, value: float) -> void:
	rig.fingers.set_curl(side, finger, value)
	pose_changed.emit()


func commit_finger_curl(rig: CharacterRig, side: String, finger: String, old_value: float, new_value: float) -> void:
	if is_equal_approx(old_value, new_value):
		return
	undo.create_action("Curl %s %s" % [side, finger])
	undo.add_do_method(set_finger_curl.bind(rig, side, finger, new_value))
	undo.add_undo_method(set_finger_curl.bind(rig, side, finger, old_value))
	undo.commit_action(false)


func apply_grip_preset(rig: CharacterRig, side: String) -> void:
	var old: Dictionary = rig.fingers.curls[side].duplicate()
	rig.fingers.apply_grip_preset(side)
	var new_values: Dictionary = rig.fingers.curls[side].duplicate()
	undo.create_action("Grip preset %s" % side)
	undo.add_do_method(_apply_curls.bind(rig, side, new_values))
	undo.add_undo_method(_apply_curls.bind(rig, side, old))
	undo.commit_action(false)
	pose_changed.emit()


func _apply_curls(rig: CharacterRig, side: String, values: Dictionary) -> void:
	for finger in values:
		rig.fingers.set_curl(side, finger, values[finger])
	pose_changed.emit()


# ---------------------------------------------------------------- camera

## One undo entry per orbit or pan gesture (spec §5.2 lists the camera among undoable things).
func record_camera_move(cam: Node, before: Dictionary, after: Dictionary) -> void:
	undo.create_action("Move camera")
	undo.add_do_method(cam.apply_state.bind(after))
	undo.add_undo_method(cam.apply_state.bind(before))
	undo.commit_action(false)


# ---------------------------------------------------------------- copy and mirror (spec §5.5)

## Copies every bone rotation, finger curl and limb state from one character to another. Both
## share the rig, so names map one to one. Grips are left alone: they belong to the pair.
func copy_pose(from: CharacterRig, to: CharacterRig) -> void:
	var before := _snapshot(to)
	_apply_snapshot(to, _snapshot(from))
	var after := _snapshot(to)
	_record_snapshot_change("Copy pose to %s" % to.display_name, to, before, after)


## Mirrors a character's pose across its own left-right plane: Left and Right bones swap, and
## each rotation is reflected. Works on the world-space rotation relative to rest, so it holds
## for any rig whose left and right bones are mirror images in the character's frame.
func mirror_pose(rig: CharacterRig) -> void:
	var before := _snapshot(rig)
	var mirrored := _mirror_snapshot(rig, before)
	_apply_snapshot(rig, mirrored)
	_record_snapshot_change("Mirror %s" % rig.display_name, rig, before, _snapshot(rig))


func _snapshot(rig: CharacterRig) -> Dictionary:
	var sk := rig.skeleton
	var bones := {}
	for i in sk.get_bone_count():
		bones[sk.get_bone_name(i)] = sk.get_bone_pose_rotation(i)
	var limbs := {}
	for key in rig.limbs:
		var limb: Limb = rig.limbs[key]
		limbs[key] = {"mode": limb.mode, "target": rig.global_transform.affine_inverse() * limb.target.global_transform,
			"pole": rig.to_local(limb.pole.global_position), "orient": limb.orient_to_target}
	var fingers := {}
	for side in FingerCurl.SIDES:
		fingers[side] = rig.fingers.curls[side].duplicate()
	return {"bones": bones, "limbs": limbs, "fingers": fingers}


func _apply_snapshot(rig: CharacterRig, snap: Dictionary) -> void:
	var sk := rig.skeleton
	for bone in snap["bones"]:
		var idx := sk.find_bone(bone)
		if idx >= 0:
			sk.set_bone_pose_rotation(idx, snap["bones"][bone])
	for key in snap["limbs"]:
		if not rig.limbs.has(key):
			continue
		var limb: Limb = rig.limbs[key]
		var entry: Dictionary = snap["limbs"][key]
		rig.set_limb_mode(key, entry["mode"])
		limb.target.global_transform = rig.global_transform * entry["target"]
		limb.pole.global_position = rig.to_global(entry["pole"])
		limb.set_orient_to_target(entry["orient"])
	for side in snap["fingers"]:
		for finger in snap["fingers"][side]:
			rig.fingers.set_curl(side, finger, snap["fingers"][side][finger])
	pose_changed.emit()


static func _mirror_name(bone: String) -> String:
	if bone.begins_with("Left"):
		return "Right" + bone.trim_prefix("Left")
	if bone.begins_with("Right"):
		return "Left" + bone.trim_prefix("Right")
	return bone


func _mirror_snapshot(rig: CharacterRig, snap: Dictionary) -> Dictionary:
	var sk := rig.skeleton
	var mirror := Basis(Vector3(-1, 0, 0), Vector3(0, 1, 0), Vector3(0, 0, 1))   # x -> -x in the rig frame
	var bones := {}
	for bone in snap["bones"]:
		var src_idx := sk.find_bone(bone)
		var dst_name := _mirror_name(bone)
		var dst_idx := sk.find_bone(dst_name)
		if src_idx < 0 or dst_idx < 0:
			continue
		# Rotation relative to rest, taken to the rig frame, reflected, brought into the mirror
		# bone's rest frame. G = global rest basis of the bone (rig frame).
		var g_src: Basis = sk.get_bone_global_rest(src_idx).basis
		var g_dst: Basis = sk.get_bone_global_rest(dst_idx).basis
		var rest_src: Basis = sk.get_bone_rest(src_idx).basis
		var rest_dst: Basis = sk.get_bone_rest(dst_idx).basis
		var delta_local: Basis = rest_src.inverse() * Basis(snap["bones"][bone])
		var delta_rig: Basis = g_src * delta_local * g_src.inverse()
		var delta_mirrored: Basis = mirror * delta_rig * mirror
		var delta_dst: Basis = g_dst.inverse() * delta_mirrored * g_dst
		bones[dst_name] = (rest_dst * delta_dst).orthonormalized().get_rotation_quaternion()
	var limbs := {}
	for key in snap["limbs"]:
		var entry: Dictionary = snap["limbs"][key]
		var t: Transform3D = entry["target"]
		# As the bones above: hands and feet are not quite mirror images of each other at rest.
		var g_from: Basis = sk.get_bone_global_rest(sk.find_bone(rig.limbs[key].end_bone)).basis
		var g_to: Basis = sk.get_bone_global_rest(sk.find_bone(rig.limbs[_mirror_name(key)].end_bone)).basis
		var mt := Transform3D((mirror * t.basis * g_from.inverse() * mirror * g_to).orthonormalized(), mirror * t.origin)
		limbs[_mirror_name(key)] = {"mode": entry["mode"], "target": mt, "pole": mirror * entry["pole"], "orient": entry["orient"]}
	var fingers := {}
	for side in snap["fingers"]:
		fingers[_mirror_name(side)] = snap["fingers"][side].duplicate()
	return {"bones": bones, "limbs": limbs, "fingers": fingers}


func _record_snapshot_change(label: String, rig: CharacterRig, before: Dictionary, after: Dictionary) -> void:
	undo.create_action(label)
	undo.add_do_method(_apply_snapshot.bind(rig, after))
	undo.add_undo_method(_apply_snapshot.bind(rig, before))
	undo.commit_action(false)
