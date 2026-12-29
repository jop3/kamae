extends SceneTree
## Drives the real app (Main.tscn, panel and mouse events included) through what the other tests
## reach only from below: dialogs that must act on "Replace", clicks that belong to the panel,
## undo of a grip, and a sequence that starts from a scene full of something else.
## Files are written only under names starting with "zz_", and removed.

var failed := 0
var m; var panel; var scene; var ctl; var grips


func check(ok: bool, what: String) -> void:
	print(("PASS " if ok else "FAIL ") + what)
	if not ok:
		failed += 1


func frames(n := 3) -> void:
	for i in n:
		await process_frame


func click(pos: Vector2) -> void:
	for down in [true, false]:
		var e := InputEventMouseButton.new()
		e.button_index = MOUSE_BUTTON_LEFT
		e.pressed = down
		e.position = pos
		e.global_position = pos
		root.push_input(e, true)
		await frames(1)
	await frames()


func button(n: Node, text: String) -> Button:
	if n is Button and n.text == text:
		return n
	for c in n.get_children():
		var f := button(c, text)
		if f:
			return f
	return null


func open_dialog() -> ConfirmationDialog:
	for c in panel.get_children():
		if c is ConfirmationDialog and c.visible:
			return c
	return null


func answer(yes: bool) -> void:
	await frames()
	var d := open_dialog()
	if d == null:
		return
	(d.get_ok_button() if yes else d.get_cancel_button()).pressed.emit()
	await frames(12)


func angle(a: Basis, b: Basis) -> float:
	return rad_to_deg((a.orthonormalized().inverse() * b.orthonormalized()).get_rotation_quaternion().get_angle())


func remove(paths: Array) -> void:
	for path in paths:
		if FileAccess.file_exists(path):
			DirAccess.remove_absolute(ProjectSettings.globalize_path(path))


func _initialize() -> void:
	await process_frame
	m = load("res://src/app/Main.tscn").instantiate()
	root.add_child(m)
	root.size = Vector2i(1600, 900)
	await frames(5)
	panel = m.panel; scene = m.posing_scene; ctl = m.controller; grips = m.grip_director
	var pose := "res://poses/zz_test.json"
	var seq := "res://sequences/zz_test.json"
	remove([pose, seq])
	await _dialogs(pose)
	await _sequences(pose, seq)
	await _clicks()
	await _grips()
	await _figures()
	await _capture()
	remove([pose, seq])
	print("RESULT %s" % ("ok" if failed == 0 else "%d failed" % failed))
	quit(1 if failed else 0)


func _dialogs(pose: String) -> void:
	panel._pose_name.text = "zz_test"
	await panel._on_save_pose_pressed()
	check(FileAccess.file_exists(pose), "a new pose is saved without a question")
	var tori = scene.get_character("tori")
	tori.position.x = 1.25
	panel._on_save_pose_pressed()
	await answer(false)
	check(absf(PoseFile.load(pose)["characters"][0]["root"]["pos"][0] - 1.25) > 0.1, "Cancel keeps the pose on disk")
	panel._on_save_pose_pressed()
	await answer(true)
	check(absf(PoseFile.load(pose)["characters"][0]["root"]["pos"][0] - 1.25) < 1e-3, "Replace replaces it")


func _sequences(pose: String, seq: String) -> void:
	# What the scene held before is not part of the sequence.
	PoseFile.apply(PoseFile.load("res://poses/kumitachi_awase.json"), scene, grips, ctl, m.camera)
	await frames()
	check(scene.weapons.size() > 0, "the scene starts with weapons in it")
	panel._sequence = Sequence.load("res://sequences/katatedori_ikkyo.json")
	panel._reload_player()
	await panel._on_play_pressed()
	await frames(4)
	m.player.pause()
	check(scene.weapons.is_empty(), "a sequence without weapons plays without them")

	panel._seq_name.text = "zz_test"
	panel._on_new_sequence_pressed()
	await panel._on_save_sequence_pressed()
	check(FileAccess.file_exists(seq), "a new sequence is saved without a question")
	await panel._on_save_sequence_pressed()
	check(open_dialog() == null, "saving it again asks nothing")
	var before := FileAccess.get_file_as_string(seq)
	panel._seq_name.text = "zz_test"
	panel._on_new_sequence_pressed()
	panel._sequence.steps.append({"pose": "zz_test", "transition": 0.0, "hold": 3.0})
	panel._on_save_sequence_pressed()
	await answer(false)
	check(FileAccess.get_file_as_string(seq) == before, "another sequence of the same name does not replace it unasked")
	panel._seq_name.text = "  "
	await panel._on_save_sequence_pressed()
	check(not FileAccess.file_exists("res://sequences/.json"), "a sequence without a name is not saved")
	check(PoseFile.slugify("合気道") != "" and PoseFile.slugify("合気道") != PoseFile.slugify("投げ"), "names without a Latin letter get files of their own")

	# A pose saved while its sequence is loaded is what the sequence plays.
	panel._sequence = Sequence.new()
	panel._sequence.name = "zz_test"
	panel._sequence.steps.append({"pose": "zz_test", "transition": 0.0, "hold": 1.0})
	panel._reload_player()
	PoseFile.apply(PoseFile.load(pose), scene, grips, ctl)
	scene.get_character("tori").position.x = 0.5
	panel._pose_name.text = "zz_test"
	panel._on_save_pose_pressed()
	await answer(true)
	m.player.seek(0.0)
	await frames()
	check(absf(scene.get_character("tori").position.x - 0.5) < 1e-3, "the sequence plays the pose as just saved")


func _clicks() -> void:
	var add := button(panel, "Add")
	var at := add.get_global_rect().get_center()
	var tori = scene.get_character("tori")
	m.camera.distance = 1.6
	for i in 200:   # Tori's chest behind the button
		var d: Vector2 = m.camera.unproject_position(tori.bone_world_transform("Chest").origin) - at
		if d.length() < 3.0:
			break
		m.camera.target += (m.camera.global_basis.x * d.x - m.camera.global_basis.y * d.y) * 0.0008
		m.camera._apply()
		await frames(1)
	await physics_frame
	await physics_frame
	check(not ctl.pick_bone(at).is_empty(), "Tori is behind the panel's button")
	var n: int = scene.characters.size()
	ctl.select(null, "")
	await click(at)
	check(scene.characters.size() == n + 1 and ctl.selected_bone == "", "a click on the panel is the panel's, not the figure's behind it")
	while scene.characters.size() > n:
		scene.remove_character(scene.characters[-1].character_id)
	await frames()
	for rig in scene.characters:
		rig.visible = false
	await physics_frame
	await physics_frame
	check(ctl.pick_bone(at).is_empty(), "hidden figures are not picked")
	for rig in scene.characters:
		rig.visible = true
	ctl.set_root(tori, Vector3(1, 0, 0), 0)
	ctl.commit_root(tori, Vector3.ZERO, Vector3.ZERO, Vector3(1, 0, 0), Vector3.ZERO)
	panel._pose_name.grab_focus()
	var k := InputEventKey.new()
	k.keycode = KEY_Z
	k.ctrl_pressed = true
	k.pressed = true
	root.push_input(k, true)
	await frames()
	check(absf(tori.position.x - 1.0) < 1e-4, "Ctrl+Z in a text field undoes the text, not the figure")
	panel._pose_name.release_focus()


func _grips() -> void:
	PoseFile.apply(PoseFile.load("res://poses/katatedori_ikkyo_grepp.json"), scene, grips, ctl, m.camera)
	await frames(5)
	var g: Grip = grips.grips[0]
	var r = scene.get_character(g.gripper_id)
	var limb: Limb = r.limbs[g.limb_key()]
	var b0: Basis = limb.target.global_basis
	ctl.reset_bone(r, g.hand + "Hand")
	await frames()
	ctl.undo.undo()
	await frames()
	check(angle(b0, limb.target.global_basis) < 0.1, "undoing Reset joint gives a gripping hand its turn back")

	grips.clear()
	await frames()
	var tori = scene.get_character("tori")
	var uke = scene.get_character("uke1")
	uke.set_limb_mode("LeftArm", Limb.Mode.FK)
	await frames(5)
	ctl.undo.clear_history()
	var hand0: Vector3 = uke.bone_world_transform("LeftHand").origin
	grips.attach_wrapped(uke, "Left", tori, "RightLowerArm", true)
	await frames(5)
	var hand1: Vector3 = uke.bone_world_transform("LeftHand").origin
	ctl.undo.undo()
	await frames(5)
	check(uke.limbs["LeftArm"].mode == Limb.Mode.FK and uke.bone_world_transform("LeftHand").origin.distance_to(hand0) < 0.002, "undoing a grip gives the arm its pose back")
	ctl.undo.redo()
	await frames(5)
	check(grips.grips.size() == 1 and uke.bone_world_transform("LeftHand").origin.distance_to(hand1) < 0.005, "redo takes it again")
	grips.attach_wrapped(uke, "Left", tori, "Chest", true)
	await frames()
	check(grips.grips.size() == 1, "a hand holds one thing at a time")
	ctl.undo.undo()
	await frames(5)
	check(grips.grips.size() == 1 and uke.bone_world_transform("LeftHand").origin.distance_to(hand1) < 0.005, "undoing the second grip gives back the first")
	grips.clear()


func _figures() -> void:
	for i in 2:
		scene.add_weapon(scene.next_free_id("bokken"), "bokken")
	check(scene.weapons.size() == 2, "a second weapon of a kind gets an id of its own")
	for w in scene.weapons.duplicate():
		scene.remove_weapon(w.weapon_id)
	var tori = scene.get_character("tori")
	tori.set_hakama_visible(true)
	ctl.select(tori, "")
	panel._on_duplicate_character_pressed()
	await frames()
	var dup = scene.characters[-1]
	check(dup != tori and dup.hakama_visible == tori.hakama_visible and dup.gi_visible == tori.gi_visible and dup.appearance == tori.appearance, "a duplicate is dressed as the original")
	# A hand or foot placed by its target mirrors exactly, though left and right differ at rest.
	PoseFile.apply(PoseFile.load("res://poses/katatedori_shihonage_kake.json"), scene, grips, ctl)
	grips.clear()
	tori = scene.get_character("tori")
	tori.position = Vector3.ZERO
	tori.rotation = Vector3.ZERO
	for key in tori.limbs:
		tori.limbs[key].set_orient_to_target(true)
	await frames(5)
	var flip := Basis(Vector3(-1, 0, 0), Vector3(0, 1, 0), Vector3(0, 0, 1))
	var rest := func(bone: String) -> Basis: return tori.skeleton.get_bone_global_rest(tori.skeleton.find_bone(bone)).basis
	var want := {}
	for part in ["Hand", "Foot"]:
		for pair in [["Left", "Right"], ["Right", "Left"]]:
			var turn: Basis = tori.bone_world_transform(pair[0] + part).basis * rest.call(pair[0] + part).inverse()
			want[pair[1] + part] = flip * turn * flip * rest.call(pair[1] + part)
	ctl.mirror_pose(tori)
	await frames(8)
	var worst := 0.0
	for bone in want:
		worst = maxf(worst, angle(want[bone], tori.bone_world_transform(bone).basis))
	check(worst < 1.5, "mirrored hands and feet are mirror images (%.2f degrees off at most)" % worst)
	# A hidden figure does not stop a pose from being saved.
	scene.get_character("uke1").visible = false
	var done := [false]
	var save := func() -> void:
		await PoseFile.capture_baked(scene, grips, null, "h")
		done[0] = true
	save.call()
	await frames(60)
	check(done[0], "a pose is saved with a figure hidden")
	scene.get_character("uke1").visible = true
	await frames()


## A capture as small as they come, opened in the panel, stepped with its buttons and played.
func _capture() -> void:
	var sk: Skeleton3D = scene.characters[0].skeleton
	var names := []
	var rest := []
	for i in sk.get_bone_count():
		names.append(sk.get_bone_name(i))
		var q := sk.get_bone_rest(i).basis.get_rotation_quaternion()
		rest.append_array([q.x, q.y, q.z, q.w])
	var data := PackedFloat32Array([10.0, 6, 1, names.size()])
	for f in 6:
		data.append_array([0.1 * f, 0, 0, 0, 0, 0, 1])
		data.append_array(rest)
		data.append_array([0, 0.9, 0])
	var path := "user://zz_capture.json"
	var file := FileAccess.open(path, FileAccess.WRITE)
	file.store_string(JSON.stringify({"format": 1, "kind": "capture", "name": "zz", "fps": 10, "frames": 6, "characters": ["tori"],
		"figures": [{"scale": 1.0, "hakama": true, "offsets": {}}], "bones": names, "moving": ["Hips"],
		"data": Marshalls.raw_to_base64(data.to_byte_array())}))
	file.close()
	panel.open_capture(path)
	await frames()
	check(scene.characters.size() == 1 and m.captures.on_stage(), "a capture opened in the panel takes the stage")
	button(panel, ">|").pressed.emit()
	await frames()
	check(absf(m.captures.time - 0.1) < 1e-6 and absf(panel._cap_scrub.value - 0.1) < 1e-3, "its buttons go a frame at a time, and the slider with them")
	panel._cap_scrub.value = 0.3
	await frames()
	check(absf(scene.get_character("tori").bone_world_transform("Hips").origin.x - 0.3) < 0.002, "the slider moves the figures")
	m.captures.play()
	for i in 600:
		if not m.captures.playing:
			break
		await frames(1)
	check(absf(m.captures.time - 0.5) < 1e-3, "it plays to its end")
	DirAccess.remove_absolute(ProjectSettings.globalize_path(path))
