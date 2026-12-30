"""The networks behind the capture, all on ONNX Runtime (CPU, or a GPU when the runtime has one).

  person boxes   YOLOX-m, HumanArt (OpenMMLab, Apache-2.0)
  outlines       SAM 2.1 tiny with its memory (Meta, Apache-2.0), as exported in
                 huggingface.co/square-zero-labs/sam2.1-tiny-video-onnx
  body, hands    SAM 3D Body, DINOv3-H+ (Meta, SAM License: commercial use allowed), as exported in
                 huggingface.co/fernandotonon/QtMeshEditor-sam3dbody-onnx
  skeleton       MHR, the Momentum Human Rig (Meta, Apache-2.0)

Nothing of them is in the repository: `python3 tools/mocap/models.py` downloads them (about
4.2 GB) into $KAMAE_MODELS, default ~/.cache/kamae, checked against the digests below.
"""
import hashlib
import os
import sys
import time
import urllib.request
import zipfile

import numpy as np

DIR = os.environ.get("KAMAE_MODELS", os.path.expanduser("~/.cache/kamae"))
SAM = "https://huggingface.co/fernandotonon/QtMeshEditor-sam3dbody-onnx/resolve/main/"
YOLOX = "https://download.openmmlab.com/mmpose/v1/projects/rtmposev1/onnx_sdk/yolox_m_8xb8-300e_humanart-c2c7a14a.zip"
SHA256 = {
    "sam3d_backbone.onnx": "d92e6a0129c57b02f3330f655fdde88f6331440c92206793400b3b1a086652b7",
    "sam3d_backbone.onnx.data": "479e7da52d115344a3fd3e7711dae58176f68c723486e80ba2c3efc046f4dbc6",
    "sam3d_decoder.onnx": "b47971ea3f1cd7533f4a0d6ef7113db8bfb1e0a4726019d2fe3ebd9801440c47",
    "mhr_body.onnx": "1b5eea8284226dbee296968d89605cceb463f278f5ecdb73f59cba26fed71359",
    "sam3d_hand_decoder.onnx": "51687f413ef69f5026831b8b1cd61b2a308b2982cecbd8bd0b7ef59084923aed",
    "sam3d_hand_fuse.onnx": "9e8848827b90b13a3854f87ba0380a0ef3fd7cd6bc8c8c18df2bdfc0e37fc743",
    "LICENSE-SAM.txt": "b3a5a0e2d973ab80e6610ccf1cffc40756050d0ace3cd4fec879b3ec290b2e9b",
}
OUTLINES = "https://huggingface.co/square-zero-labs/sam2.1-tiny-video-onnx/resolve/main/"
OUTLINES_SHA256 = {
    "sam2_vision_encoder.onnx": ("onnx/vision_encoder.onnx", "aa7a8542942f042e235a993a1ab0ccf5f049918500577802a7f10ec1b39bb873"),
    "sam2_mask_decoder.onnx": ("onnx/mask_decoder.onnx", "0461896de3db00936fe1643506f129d71cb6d5d2ae15754811756b7ea1b070c6"),
    "sam2_memory_encoder.onnx": ("onnx/memory_encoder.onnx", "580d246c109de88838f600ba7c1c0d03d1fe267f7641b06f8c88c5f0dc5834cd"),
    "sam2_memory_attention.onnx": ("onnx/memory_attention.onnx", "791e648ce8f5ef91ad00ba06e83066ff261ae5a645f0b042b4f46a89fd054baf"),
    "sam2_pointer_tpos.onnx": ("onnx/pointer_tpos.onnx", "7e71df1d75dba09bc18dd4ae745c2a2cceebdd14d84eadea2fe65d0205f101fc"),
    "sam2_constants.json": ("constants.json", "172edc70e892aab0aef6caedf97b8e4091fbf6c5d26dac5fd9ea69d093d927d3"),
}
DECODER = "sam3d_decoder.kamae.onnx"   # the export, repaired and folded (repair_decoder)
HAND_DECODER = "sam3d_hand_decoder.kamae.onnx"
CROP = 512


def path(name):
    return os.path.join(DIR, name)


def _sha(p):
    h = hashlib.sha256()
    with open(p, "rb") as f:
        for block in iter(lambda: f.read(1 << 22), b""):
            h.update(block)
    return h.hexdigest()


def _download(url, dest):
    part = dest + ".part"
    print("downloading", os.path.basename(dest), file=sys.stderr, flush=True)
    urllib.request.urlretrieve(url, part)
    return part


def fetch():
    """Downloads what is missing. A file that does not match its digest is refused."""
    os.makedirs(DIR, exist_ok=True)
    wanted = [(name, SAM + name, sha) for name, sha in SHA256.items()]
    wanted += [(name, OUTLINES + at, sha) for name, (at, sha) in OUTLINES_SHA256.items()]
    for name, url, sha in wanted:
        if os.path.exists(path(name)):
            continue
        part = _download(url, path(name))
        if _sha(part) != sha:
            os.remove(part)
            raise SystemExit("%s does not match its known digest; not used" % name)
        os.replace(part, path(name))
    if not os.path.exists(path("yolox_m.onnx")):
        part = _download(YOLOX, path("yolox_m.zip"))
        with zipfile.ZipFile(part) as z:
            member = next(n for n in z.namelist() if n.endswith("end2end.onnx"))
            with z.open(member) as src, open(path("yolox_m.onnx.part"), "wb") as dst:
                dst.write(src.read())
        os.replace(path("yolox_m.onnx.part"), path("yolox_m.onnx"))
        os.remove(part)
    if not os.path.exists(path(DECODER)):
        repair_decoder()
    if not os.path.exists(path(HAND_DECODER)):      # this one was exported whole
        repair_decoder("sam3d_hand_decoder.onnx", HAND_DECODER, places=0)


def repair_decoder(name="sam3d_decoder.onnx", to=DECODER, places=24):
    """The export was traced on one photo, and where Meta's code turns a rotation matrix into a
    quaternion it kept only the branch that photo took: a body turned the other way fails in a
    Reshape to a scalar. Those reshapes are made to keep however many values they get (one or
    none). The graph is then folded once and saved: the body model is unrolled in it (130,000
    nodes) and ONNX Runtime would otherwise spend a minute on it at every start."""
    import onnx
    from onnx import numpy_helper
    print("repairing the decoder export (about a minute, once)", file=sys.stderr, flush=True)
    model = onnx.load(path(name))
    producer = {out: n for n in model.graph.node for out in n.output}
    model.graph.initializer.append(numpy_helper.from_array(np.array([-1], np.int64), "kamae_flat"))
    fixed = 0
    for n in model.graph.node:
        if n.op_type != "Reshape":
            continue
        shape = producer.get(n.input[1])
        if shape is not None and shape.op_type == "Constant" and numpy_helper.to_array(shape.attribute[0].t).shape == (0,):
            n.input[1] = "kamae_flat"
            fixed += 1
    if fixed != places:
        raise SystemExit("the decoder is not the export this repair was written for (%d places)" % fixed)
    tmp = path("decoder.tmp.onnx")
    onnx.save(model, tmp)
    _session(tmp, fold=True, save=path(to) + ".part")
    os.replace(path(to) + ".part", path(to))
    os.remove(tmp)


def _session(p, fold=False, save=None, threads=0):
    import onnxruntime as ort
    so = ort.SessionOptions()
    so.log_severity_level = 3
    so.intra_op_num_threads = threads
    lvl = ort.GraphOptimizationLevel
    if "sam3d_decoder" in os.path.basename(p) or fold:
        # The memory planner is quadratic in the number of nodes; without it the graph opens in seconds.
        so.enable_mem_reuse = False
        so.enable_mem_pattern = False
        so.graph_optimization_level = lvl.ORT_ENABLE_BASIC if fold else lvl.ORT_DISABLE_ALL
    if save:
        so.optimized_model_filepath = save
    have = ort.get_available_providers()
    want = [x for x in ("CUDAExecutionProvider", "CPUExecutionProvider") if x in have]
    return ort.InferenceSession(p, so, providers=want)


class Detector:
    """Every person in a frame: [[x0, y0, x1, y1, score], ...], best first."""

    def __init__(self):
        self.s = _session(path("yolox_m.onnx"))
        self.name = self.s.get_inputs()[0].name

    def __call__(self, image, floor=0.3):
        import cv2
        h, w = image.shape[:2]
        r = min(640 / h, 640 / w)
        small = cv2.resize(image, (int(w * r), int(h * r)))
        canvas = np.full((640, 640, 3), 114, np.uint8)
        canvas[:small.shape[0], :small.shape[1]] = small
        dets, labels = self.s.run(None, {self.name: canvas.transpose(2, 0, 1)[None].astype(np.float32)})
        d = dets[0][(labels[0] == 0) & (dets[0][:, 4] > floor)].copy()
        d[:, :4] /= r
        return d[np.argsort(-d[:, 4])]


def look(backbone, image, centre, side, focal, first=None):
    """What SAM 3D Body's decoders take in: a square of the picture, and where it is in it. first: a 2x3 matrix
    the picture is moved by before; centre is in the picture so moved."""
    import cv2
    H, W = image.shape[:2]
    a = CROP / side
    M = np.array([[a, 0, CROP / 2 - a * centre[0]], [0, a, CROP / 2 - a * centre[1]]], np.float32)
    whole = M if first is None else np.c_[M[:, :2] @ first[:, :2], M[:, :2] @ first[:, 2] + M[:, 2]].astype(np.float32)
    crop = cv2.warpAffine(image, whole, (CROP, CROP), flags=cv2.INTER_AREA if a < 1 else cv2.INTER_LINEAR)
    crop = crop[:, :, ::-1].transpose(2, 0, 1)[None].astype(np.float32) / 255
    px, py = W / 2, H / 2
    u = ((np.arange(CROP) - M[0, 2]) / a - px) / focal
    v = ((np.arange(CROP) - M[1, 2]) / a - py) / focal
    f32 = lambda x: np.array(x, np.float32)
    return {"features": backbone.run(["features"], {"image": crop})[0],
            "ray_cond": np.stack(np.broadcast_arrays(u[None, :], v[:, None]))[None].astype(np.float32),
            "cond_info": f32([[(centre[0] - px) / focal, (centre[1] - py) / focal, side / focal]]),
            "bbox_center": f32([centre]), "bbox_scale": f32([side]),
            "cam_int": f32([[[focal, 0, px], [0, focal, py], [0, 0, 1]]]),
            "affine": M[None], "crop_size": f32([[CROP, CROP]])}


class Body:
    """One person in a box -> their body: pose and shape parameters of MHR, where they are in
    front of the camera, and 70 keypoints in the image."""

    def __init__(self):
        self.backbone = _session(path("sam3d_backbone.onnx"))
        self.decoder = _session(path(DECODER))
        self.outputs = ["shape", "model_params", "cam_t", "kp3d", "kp2d"]

    def __call__(self, image, box, focal, roll=0.0):
        """roll: degrees the picture is turned (about its middle) before it is looked at; what is seen is turned
        back, but for model_params, whose body is still turned: solve.py undoes it."""
        import cv2
        H, W = image.shape[:2]
        c = np.array([W / 2, H / 2])
        t = np.radians(roll)
        Q = np.array([[np.cos(t), -np.sin(t)], [np.sin(t), np.cos(t)]])
        if roll:
            corners = (np.array([[box[a], box[b]] for a in (0, 2) for b in (1, 3)]) - c) @ Q.T + c
            box = np.r_[corners.min(0), corners.max(0)]
        # A square crop, 1.25 times the box, person-shaped (3:4) first: the reference's own framing.
        w, h = (box[2] - box[0]) * 1.25, (box[3] - box[1]) * 1.25
        seen = look(self.backbone, image, ((box[0] + box[2]) / 2, (box[1] + box[3]) / 2), max(h, w / 0.75), focal, np.c_[Q, c - Q @ c])
        out = self.decoder.run(self.outputs, seen)
        out = {k: v[0] for k, v in zip(self.outputs, out)}
        if roll:
            Q3 = np.eye(3); Q3[:2, :2] = Q
            out["cam_t"] = out["cam_t"] @ Q3
            out["kp3d"] = out["kp3d"] @ Q3
            out["kp2d"] = (out["kp2d"] - c) @ Q + c
        return out


class Hands:
    """Both hands of a body already read: its model_params with the wrists and fingers seen close up."""
    OWN = ([47, 48, 49] + list(range(95, 122)), [37, 38, 39] + list(range(68, 95)))    # left, right, in model_params

    def __init__(self):
        if not os.path.exists(path(HAND_DECODER)):
            fetch()
        self.backbone = _session(path("sam3d_backbone.onnx"))
        self.decoder = _session(path(HAND_DECODER))
        self.fuse = _session(path("sam3d_hand_fuse.onnx"))
        self.takes = [i.name for i in self.fuse.get_inputs()]
        g = [(x, y, z) for x in np.linspace(-2.6, 2.6, 5) for y in (0, -1.2, 1.2) for z in (0, -1.2, 1.2)]
        self.guesses = sorted(g, key=lambda v: np.abs(v).sum())

    def __call__(self, image, params, shape, kp2d, length, focal, roll=0.0):
        """params, shape, kp2d, roll: the body's (Body); length: of a hand here, in pixels. Returns the parameters,
        whether each hand (left, right) is turned much as the body had it, and their keypoints [2, 21, 2] in the image."""
        H, W = image.shape[:2]
        c, t = np.array([W / 2, H / 2]), np.radians(roll)
        Q = np.array([[np.cos(t), -np.sin(t)], [np.sin(t), np.cos(t)]])
        f32 = lambda x, *s: np.array(x, np.float32).reshape(s)
        put, points = {}, []
        for s, own in (("l", slice(42, 63)), ("r", slice(21, 42))):
            first = np.c_[Q, c - Q @ c]
            if s == "l":                # the network knows right hands: a left one is one in the mirror
                first = np.array([[-1, 0], [0, 1]]) @ first + [[0, 0, W - 1], [0, 0, 0]]
            k = kp2d[own] @ first[:, :2].T + first[:, 2]
            side = 2.0 * max(np.ptp(k, axis=0).max(), 0.8 * length)
            seen = look(self.backbone, image, (k.min(0) + k.max(0)) / 2, side, focal, first)
            hand, scale, shp, wrist, kp = self.decoder.run(["hand", "scale", "shape", "wrist_rot", "kp2d"], seen)
            put.update({s + "_hand": hand, s + "_scale": scale, s + "_shape": shp, s + "_wrist": wrist})
            points.append((kp[0, 21:42] - first[:, 2]) @ np.linalg.inv(first[:, :2]).T)
        pose = np.zeros((1, 133), np.float32)
        pose[0, :130] = params[6:136]
        put.update(ori_body_pose=pose, body_pose=pose, global_rot=f32(params[3:6], 1, 3), scale=np.zeros((1, 28), np.float32),
                   shape=f32(shape, 1, 45), hand=np.zeros((1, 108), np.float32), valid=np.ones((1, 2), np.float32))
        out, agrees = np.array(params, np.float32), []
        # The export leaves out a wrist turned otherwise than the body model had it, which is when a closer look is of use.
        # Told that the body had it so from the start, it gives any wrist; whether to believe it is for hands.py to say.
        for s, turn in ((0, slice(41, 44)), (1, slice(31, 34))):
            for q, guess in enumerate([None] + self.guesses):
                if guess is not None:
                    put["ori_body_pose"] = pose.copy()
                    put["ori_body_pose"][0, turn] = guess
                fused, ok = self.fuse.run(["model_params", "angle_ok"], {k: put[k] for k in self.takes})
                if q == 0:
                    agrees.append(ok[0, s] > 0.5)
                if ok[0, s] > 0.5:
                    out[self.OWN[s]] = fused[0, self.OWN[s]]
                    break
            put["ori_body_pose"] = pose
        return out, np.array(agrees), np.stack(points)


class Outliner:
    """The networks of follow.py."""

    def __init__(self):
        import json
        self.encoder, self.decoder, self.memory, self.attention, self.tpos = (
            _session(path("sam2_%s.onnx" % x)) for x in ("vision_encoder", "mask_decoder", "memory_encoder", "memory_attention", "pointer_tpos"))
        with open(path("sam2_constants.json")) as f:
            c = json.load(f)
        self.constants = {"tpos": np.array(c["memory_temporal_positional_encoding"], np.float32).reshape(7, 1, 1, 64)}


class Mhr:
    """MHR's skeleton for given parameters: joint positions (metres) and rotations (xyzw) in the
    body's own axes: y up, z forward, x to the figure's left, as Kamae's."""

    def __init__(self):
        self.s = _session(path("mhr_body.onnx"))

    def __call__(self, shape, params, vertices=False):
        shape = np.atleast_2d(shape).astype(np.float32)
        params = np.atleast_2d(params).astype(np.float32)
        names = ["joint_t", "joint_q"] + (["vertices"] if vertices else [])
        rows = [self.s.run(names, {"shape": shape[min(i, len(shape) - 1)][None], "model_params": params[i][None]})
                for i in range(len(params))]
        out = [np.concatenate(c) for c in zip(*rows)]
        out[0] = out[0] / 100
        if vertices:
            out[2] = out[2] / 100
        return tuple(out)


if __name__ == "__main__":
    t = time.time()
    fetch()
    print("models ready in %s (%.0f s)" % (DIR, time.time() - t))
