"""Kamae's figure in numbers: the mannequin's skeleton and skin, read from its GLB, and the
correspondence between its bones and the joints of MHR (the capture's skeleton). Both stand in an
A-pose at rest, y up, facing +z, the figure's left at +x."""
import json
import os
import struct

import numpy as np
from scipy.spatial.transform import Rotation as Rot

ROOT = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
GLB = os.path.join(ROOT, "assets", "characters", "mannequin.glb")

# Kamae bone -> MHR joint whose turning it follows. Left is 74.. and 2.., right 38.. and 18..
_FINGERS = {"Little": 80, "Ring": 84, "Middle": 88, "Index": 92}   # left proximal joints
MHR = {"Hips": 1, "Spine": 35, "Chest": 36, "UpperChest": 37, "Neck": 110, "Head": 113,
       "LeftShoulder": 74, "LeftUpperArm": 75, "LeftLowerArm": 76, "LeftHand": 78,
       "RightShoulder": 38, "RightUpperArm": 39, "RightLowerArm": 40, "RightHand": 42,
       "LeftUpperLeg": 2, "LeftLowerLeg": 3, "LeftFoot": 4, "LeftToes": 8,
       "RightUpperLeg": 18, "RightLowerLeg": 19, "RightFoot": 20, "RightToes": 24}
for _f, _j in _FINGERS.items():
    for _k, _p in enumerate(("Proximal", "Intermediate", "Distal")):
        MHR["Left%s%s" % (_f, _p)] = _j + _k
        MHR["Right%s%s" % (_f, _p)] = _j + _k - 36
for _k, _p in enumerate(("Metacarpal", "Proximal", "Distal")):
    MHR["LeftThumb" + _p] = 97 + _k
    MHR["RightThumb" + _p] = 61 + _k

# The bone a limb bone points at: its direction is corrected so the captured joint is reached.
AIM = {"%s%s" % (s, a): "%s%s" % (s, b) for s in ("Left", "Right") for a, b in (
    ("UpperArm", "LowerArm"), ("LowerArm", "Hand"), ("UpperLeg", "LowerLeg"), ("LowerLeg", "Foot"))}


class Rig:
    def __init__(self, glb=GLB):
        raw = open(glb, "rb").read()
        n = struct.unpack("<I", raw[12:16])[0]
        g = json.loads(raw[20:20 + n])
        blob = raw[28 + n:]

        def read(i):
            a = g["accessors"][i]
            v = g["bufferViews"][a["bufferView"]]
            t = {5121: np.uint8, 5123: np.uint16, 5125: np.uint32, 5126: np.float32}[a["componentType"]]
            c = {"SCALAR": 1, "VEC2": 2, "VEC3": 3, "VEC4": 4, "MAT4": 16}[a["type"]]
            at = v.get("byteOffset", 0) + a.get("byteOffset", 0)
            stride = v.get("byteStride", 0) or c * np.dtype(t).itemsize
            if stride == c * np.dtype(t).itemsize:
                return np.frombuffer(blob, t, a["count"] * c, at).reshape(a["count"], c)
            return np.stack([np.frombuffer(blob, t, c, at + k * stride) for k in range(a["count"])])

        skin = g["skins"][0]
        nodes, joints = g["nodes"], skin["joints"]
        parent_node = {c: i for i, x in enumerate(nodes) for c in x.get("children", [])}
        order = []

        def walk(i):   # parents before children
            order.append(i)
            for c in nodes[i].get("children", []):
                walk(c)
        for j in joints:
            if parent_node.get(j) not in joints:
                walk(j)
        self.names = [nodes[i]["name"] for i in order]
        self.index = {b: i for i, b in enumerate(self.names)}
        self.parent = [order.index(parent_node[i]) if parent_node.get(i) in order else -1 for i in order]
        self.offset = np.array([nodes[i].get("translation", [0, 0, 0]) for i in order], float)
        self.local = np.array([nodes[i].get("rotation", [0, 0, 0, 1]) for i in order], float)
        self.rest_rot = np.zeros((len(order), 4))
        self.rest_pos = np.zeros((len(order), 3))
        for i, p in enumerate(self.parent):
            if p < 0:
                self.rest_rot[i], self.rest_pos[i] = self.local[i], self.offset[i]
            else:
                r = Rot.from_quat(self.rest_rot[p])
                self.rest_rot[i] = (r * Rot.from_quat(self.local[i])).as_quat()
                self.rest_pos[i] = self.rest_pos[p] + r.apply(self.offset[i])
        # The body's skin, thinned: enough points to know where the body touches the mat.
        body = next(x for x in nodes if x.get("name") == "Body")
        prim = g["meshes"][body["mesh"]]["primitives"][0]["attributes"]
        v = read(prim["POSITION"]).astype(float)
        w = read(prim["WEIGHTS_0"]).astype(float)
        jn = np.array([order.index(j) for j in joints])[read(prim["JOINTS_0"]).astype(int)]
        keep = slice(None, None, 4)
        self.verts, self.weights, self.skin = v[keep], w[keep] / w[keep].sum(1, keepdims=True), jn[keep]
        self.height = float(v[:, 1].max() - v[:, 1].min())
        r = Rot.from_quat(self.rest_rot).as_matrix()
        self._bind = np.einsum("vkji,vkj->vki", r[self.skin], self.verts[:, None] - self.rest_pos[self.skin])

    def fk(self, locals_, offsets, root):
        """locals_ [T,B,4], offsets [B,3], root [T,3] -> global rotations [T,B,3,3], positions [T,B,3]."""
        T, B = locals_.shape[:2]
        L = Rot.from_quat(locals_.reshape(-1, 4)).as_matrix().reshape(T, B, 3, 3)
        R, P = np.zeros((T, B, 3, 3)), np.zeros((T, B, 3))
        for b, p in enumerate(self.parent):
            if p < 0:
                R[:, b], P[:, b] = L[:, b], root
            else:
                R[:, b] = R[:, p] @ L[:, b]
                P[:, b] = P[:, p] + R[:, p] @ offsets[b]
        return R, P

    def skinned(self, R, P, scale=1.0, every=1):
        """Points on the skin [T,V,3]."""
        w, s, b = self.weights[::every], self.skin[::every], self._bind[::every] * scale
        return np.stack([np.einsum("vk,vki->vi", w, np.einsum("vkij,vkj->vki", R[t][s], b) + P[t][s]) for t in range(len(R))])
