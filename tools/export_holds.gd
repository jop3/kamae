extends SceneTree
## Writes data/weapon_holds.json: how the tool's figure holds a bokken and a jo, for captures
## (tools/mocap/solve.py) to put the hands of the people filmed on theirs the same way.
##
##   godot --headless -s tools/export_holds.gd
##
## Per weapon: its length, how a hand sits on it (its default place `t` along it and `roll` about
## it), the weapon's frame in the hand for no roll (`basis`, columns x y z) and the shaft's place in the
## hand (`seat`), both in the hand bone's frame, and every finger bone's rotation in its parent.

func _initialize() -> void:
	await process_frame
	var world := Node3D.new(); root.add_child(world)
	var scene := PosingScene.new(); world.add_child(scene)
	var cam := Camera3D.new(); world.add_child(cam)
	var gizmo := RotationGizmo.new(); world.add_child(gizmo)
	var ctrl := PoseController.new(); world.add_child(ctrl); ctrl.setup(scene, cam, gizmo)
	var director := GripDirector.new(); world.add_child(director); director.setup(scene, ctrl)
	await physics_frame
	PoseFile.apply({"characters": [{"id": "tori", "name": "Tori", "role": "Tori"}]}, scene, director, ctrl)
	var rig := scene.get_character("tori")
	var out := {}
	for type in ["bokken", "jo"]:
		var w := scene.add_weapon("w_" + type, type)
		w.drive = "weapon"
		var d := {"length": w.length, "hands": {}}
		for side in FingerCurl.SIDES:
			GripDirector.close_fingers_on_weapon(rig, side, w)
		for i in 4:
			await process_frame
		for side: String in FingerCurl.SIDES:
			var b := Weapon.canonical_basis(rig, side)
			var seat := w.shaft_seat(rig, side)
			var h: Dictionary = w.default_hold(side)
			var fingers := {}
			for finger in FingerCurl.FINGERS:
				var parent := side + "Hand"
				for seg in FingerCurl.SEGMENTS[finger]:
					var bone := "%s%s%s" % [side, finger, seg]
					var q := (rig.bone_world_transform(parent).basis.orthonormalized().inverse() * rig.bone_world_transform(bone).basis.orthonormalized()).get_rotation_quaternion()
					fingers[bone] = [q.x, q.y, q.z, q.w].map(func(x: float) -> float: return snappedf(x, 0.00001))
					parent = bone
			d["hands"][side] = {"t": h["t"], "roll": h["roll_deg"], "seat": _list(seat), "basis": [_list(b.x), _list(b.y), _list(b.z)], "fingers": fingers}
		out[type] = d
	var file := FileAccess.open("res://data/weapon_holds.json", FileAccess.WRITE)
	file.store_string(JSON.stringify(out, " ") + "\n")
	print("data/weapon_holds.json")
	quit()


func _list(v: Vector3) -> Array:
	return [snappedf(v.x, 0.00001), snappedf(v.y, 0.00001), snappedf(v.z, 0.00001)]
