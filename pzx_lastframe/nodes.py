"""
PZX LastFrame 节点包
====================
把 AI 短剧/视频调度台里散落的「末帧承接」逻辑，收拢成 ComfyUI 图内节点。

设计前提（物理约束，不可绕过）：
    ComfyUI 节点无法跨一次 /prompt 提交保存内存状态，
    两镜之间必须通过磁盘传递 —— 因此本包用「状态文件 + 抽帧」两级。

节点：
    PZX_LastFrame        读状态 → 抽上一镜成片最后一帧 → IMAGE（接 H3 的 ref_image_5）
    PZX_LastFrameRecord  本镜出片后，把成片路径写回状态文件，供下一镜读
    PZX_LastFrameCache   把 IMAGE 存成 input/末帧/<shot>_last.png（可选，便于人眼复核）

作者：PZX
"""

import json
import logging
import os
import re
import shutil

import numpy as np
import torch
from PIL import Image

LOG = logging.getLogger("pzx.lastframe")

# ---------- 路径工具 ----------

def _comfy_input_dir():
    """返回 ComfyUI 的 input 目录；失败时退回本包目录。"""
    try:
        import folder_paths  # ComfyUI 运行时才有
        return folder_paths.get_input_directory()
    except Exception:
        return os.path.join(os.path.dirname(os.path.abspath(__file__)), "_fallback_input")


def _comfy_output_dir():
    try:
        import folder_paths
        return folder_paths.get_output_directory()
    except Exception:
        return os.path.join(os.path.dirname(os.path.abspath(__file__)), "_fallback_output")


def _default_state_file():
    return os.path.join(_comfy_input_dir(), "pzx_lastframe_state.json")


def _read_state(path):
    try:
        if not os.path.isfile(path):
            return {"scene": "", "shots": {}}
        with open(path, "r", encoding="utf-8") as f:
            data = json.load(f)
        if not isinstance(data, dict):
            return {"scene": "", "shots": {}}
        data.setdefault("scene", "")
        data.setdefault("shots", {})
        return data
    except Exception as e:
        LOG.warning("[PZX] 读状态失败 %s: %s", path, e)
        return {"scene": "", "shots": {}}


def _write_state(path, data):
    try:
        os.makedirs(os.path.dirname(path), exist_ok=True)
        tmp = path + ".tmp"
        with open(tmp, "w", encoding="utf-8") as f:
            json.dump(data, f, ensure_ascii=False, indent=2)
        os.replace(tmp, path)
        return True
    except Exception as e:
        LOG.warning("[PZX] 写状态失败 %s: %s", path, e)
        return False


def _norm_shot(no):
    """'2' -> '02'；'02' -> '02'。"""
    s = str(no).strip()
    if not s:
        return ""
    try:
        return "%02d" % int(s)
    except Exception:
        return s


def _prev_shot(no):
    try:
        n = int(str(no).strip())
    except Exception:
        return ""
    if n <= 1:
        return ""
    return "%02d" % (n - 1)


def _shot_of_filename(fn):
    """
    从末帧文件名解析出它属于第几镜，解析不出返回 None。
    规则：
        S01_镜04_last.png -> 4      （显式「镜」优先）
        1_last.png        -> 1
        01_last.png       -> 1
        11_last.png       -> 11
        S01_last.png      -> None   （纯场景图，不是某一镜）
        S01_午后教室_last.png -> None
    """
    stem = os.path.splitext(fn)[0]

    m = re.search(r"镜\s*(\d+)", stem)
    if m:
        try:
            return int(m.group(1))
        except Exception:
            return None

    # 去掉形如 S01_ / s01- 的场景前缀，避免把场景号当镜号
    s = re.sub(r"^[Ss]\d+[_\-]", "", stem)
    m2 = re.match(r"(\d+)", s)
    if m2:
        try:
            return int(m2.group(1))
        except Exception:
            return None
    return None


def _name_matches_shot(fn, shot_id):
    """文件名是否指向某一镜。用解析出的镜号比对，避免 01 命中 11 这类串镜。"""
    try:
        n = int(str(shot_id).strip())
    except Exception:
        return False
    return _shot_of_filename(fn) == n


def _last_png_candidates(prev_id):
    """列出可能存在的已抽末帧 png：补零名、非补零名、场景+镜号名。"""
    base_dir = os.path.join(_comfy_input_dir(), "末帧")
    cands = []
    try:
        n = int(prev_id)
    except Exception:
        n = None

    for nm in ([prev_id, str(n)] if n is not None else [prev_id]):
        cands.append(os.path.join(base_dir, nm + "_last.png"))

    # 目录里其它命名（S01_镜04_last.png 这类）按数字边界匹配
    try:
        for fn in sorted(os.listdir(base_dir)):
            if not fn.lower().endswith("_last.png"):
                continue
            if _name_matches_shot(fn, prev_id):
                p = os.path.join(base_dir, fn)
                if p not in cands:
                    cands.append(p)
    except Exception:
        pass

    return cands


# ---------- 抽帧（三级降级） ----------

def _frame_to_array(frame, fmt="rgb24"):
    return frame.to_ndarray(format=fmt)


def _extract_last_frame(path):
    """返回 HxWx3 uint8 ndarray；失败返回 None。"""
    if not path or not os.path.isfile(path):
        return None

    # 1) PyAV —— ComfyUI 自带，逐帧解码取最后一帧
    try:
        import av
        with av.open(path) as container:
            if not container.streams.video:
                return None
            stream = container.streams.video[0]
            last = None
            for frame in container.decode(stream):
                last = frame
            if last is not None:
                return _frame_to_array(last)
    except Exception as e:
        LOG.info("[PZX] av 抽帧失败，降级 cv2：%s", e)

    # 2) OpenCV
    try:
        import cv2
        cap = cv2.VideoCapture(path)
        if cap.isOpened():
            total = int(cap.get(cv2.CAP_PROP_FRAME_COUNT) or 0)
            if total > 0:
                cap.set(cv2.CAP_PROP_POS_FRAMES, max(0, total - 1))
            ok, frame = cap.read()
            cap.release()
            if ok and frame is not None:
                return cv2.cvtColor(frame, cv2.COLOR_BGR2RGB)
        cap.release()
    except Exception as e:
        LOG.info("[PZX] cv2 抽帧失败：%s", e)

    # 3) imageio
    try:
        import imageio.v3 as iio
        frames = iio.imread(path, index=None)  # 可能很大，兜底用
        if frames is not None and len(frames):
            return np.asarray(frames[-1])
    except Exception as e:
        LOG.warning("[PZX] imageio 抽帧失败：%s", e)

    return None


def _blank_image(height=1024, width=576, value=128):
    return np.full((height, width, 3), value, dtype=np.uint8)


def _aspect_diff(w1, h1, w2, h2):
    """长宽比相对差，0~1。"""
    try:
        a1 = float(w1) / float(h1)
        a2 = float(w2) / float(h2)
    except Exception:
        return 0.0
    base = max(abs(a1), abs(a2), 1e-6)
    return abs(a1 - a2) / base


def _fit_image(arr, tw, th, mode):
    """
    把 arr 对齐到 tw×th。
      pad    ：等比缩放到能放进目标框，居中补边（不丢内容、不变形）
      crop   ：等比缩放到填满目标框，居中裁切（不变形、丢边缘）
      resize ：直接拉伸到目标尺寸（变形，仅比例相同时安全）
    """
    import cv2

    h, w = int(arr.shape[0]), int(arr.shape[1])
    if w == int(tw) and h == int(th):
        return arr

    tw, th = int(tw), int(th)

    if mode == "resize":
        return cv2.resize(arr, (tw, th), interpolation=cv2.INTER_LANCZOS4)

    if mode == "pad":
        scale = min(tw / float(w), th / float(h))
        nw, nh = max(1, int(round(w * scale))), max(1, int(round(h * scale)))
        r = cv2.resize(arr, (nw, nh), interpolation=cv2.INTER_LANCZOS4)
        canvas = np.full((th, tw, 3), 0, dtype=arr.dtype)
        ox, oy = (tw - nw) // 2, (th - nh) // 2
        canvas[oy:oy + nh, ox:ox + nw] = r
        return canvas

    if mode == "crop":
        scale = max(tw / float(w), th / float(h))
        nw, nh = max(1, int(round(w * scale))), max(1, int(round(h * scale)))
        r = cv2.resize(arr, (nw, nh), interpolation=cv2.INTER_LANCZOS4)
        ox, oy = (nw - tw) // 2, (nh - th) // 2
        return r[oy:oy + th, ox:ox + tw]

    return arr


def _apply_size_policy(arr, shot_no, state_path, policy, target_w, target_h):
    """
    按 size_policy 把末帧对齐到目标尺寸。
      auto   ：比例差 <=3% 直接拉伸（变形不可见）；否则等比贴边（保内容）
      off    ：完全不管
      warn   ：只记日志，不改像素
      pad    ：等比缩放 + 居中补边
      crop   ：等比缩放 + 居中裁切
      resize ：直接拉伸
    """
    policy = (policy or "auto").strip().lower()
    if policy == "off":
        return arr

    tw, th = int(target_w or 0), int(target_h or 0)
    if tw <= 0 or th <= 0:
        st = _read_state(state_path)
        sid = _norm_shot(shot_no)
        rec = (st.get("shots") or {}).get(sid) or {}
        tw = tw or int(rec.get("target_w") or 0)
        th = th or int(rec.get("target_h") or 0)

    if tw <= 0 or th <= 0:
        LOG.info("[PZX] 未指定目标尺寸，末帧保持原尺寸 %dx%d", arr.shape[1], arr.shape[0])
        return arr

    h, w = int(arr.shape[0]), int(arr.shape[1])
    if w == tw and h == th:
        LOG.info("[PZX] 末帧尺寸已与目标一致 %dx%d", w, h)
        return arr

    diff = _aspect_diff(w, h, tw, th)

    if policy == "warn":
        LOG.warning("[PZX] 末帧 %dx%d 与目标 %dx%d 不一致（比例差 %.1f%%），warn 策略不处理",
                    w, h, tw, th, diff * 100.0)
        return arr

    mode = ("resize" if diff <= 0.03 else "pad") if policy == "auto" else policy
    out = _fit_image(arr, tw, th, mode)
    LOG.info("[PZX] 末帧尺寸对齐 %dx%d → %dx%d（%s，比例差 %.1f%%）",
             w, h, tw, th, mode, diff * 100.0)
    return out


def _to_tensor(img_arr):
    if img_arr.ndim == 2:
        img_arr = np.stack([img_arr] * 3, axis=-1)
    if img_arr.shape[-1] == 4:
        img_arr = img_arr[..., :3]
    t = torch.from_numpy(np.ascontiguousarray(img_arr)).float() / 255.0
    return t.unsqueeze(0)  # [1,H,W,3]


def _save_png(img_arr, out_path):
    try:
        os.makedirs(os.path.dirname(out_path), exist_ok=True)
        Image.fromarray(img_arr).save(out_path)
        return out_path
    except Exception as e:
        LOG.warning("[PZX] 存末帧失败 %s: %s", out_path, e)
        return ""


# ---------- 节点：抽末帧 ----------

class PZX_LastFrame:
    """
    读状态文件 → 定位上一镜成片 → 抽最后一帧 → IMAGE。

    video_path 非空时优先用它（手动指定，便于单镜调试）。
    strict 打开时校验文件名必须是 <上一镜id>_last 语义，否则拒绝挂载（防串镜）。
    """

    @classmethod
    def INPUT_TYPES(cls):
        return {
            "required": {
                "shot_no": ("STRING", {"default": "2", "multiline": False}),
                "state_file": ("STRING", {"default": "", "multiline": False}),
                "video_path": ("STRING", {"default": "", "multiline": False}),
                "strict": ("BOOLEAN", {"default": True}),
                "fallback_h": ("INT", {"default": 1024, "min": 256, "max": 4096, "step": 8}),
                "fallback_w": ("INT", {"default": 576, "min": 256, "max": 4096, "step": 8}),
                "size_policy": (["auto", "off", "warn", "pad", "crop", "resize"],
                                {"default": "auto",
                                 "tooltip": "末帧尺寸与目标不符时怎么处理：auto=按目标做等比贴边(不拉伸)；"
                                            "off=不管；warn=只记日志不改图；pad=等比缩放后加边；"
                                            "crop=等比缩放后居中裁切；resize=直接拉伸(会变形)"}),
                "target_w": ("INT", {"default": 0, "min": 0, "max": 4096, "step": 32,
                                     "tooltip": "目标宽，0=读状态文件里本镜的 target；都没有则用末帧原尺寸"}),
                "target_h": ("INT", {"default": 0, "min": 0, "max": 4096, "step": 32,
                                     "tooltip": "目标高，0=同上"}),
            },
        }

    RETURN_TYPES = ("IMAGE", "STRING", "BOOLEAN")
    RETURN_NAMES = ("last_frame", "resolved_path", "is_valid")
    FUNCTION = "run"
    CATEGORY = "PZX/Reference"

    def run(self, shot_no, state_file, video_path, strict, fallback_h, fallback_w,
            size_policy="auto", target_w=0, target_h=0):
        state_path = state_file.strip() or _default_state_file()
        prev_id = _prev_shot(shot_no)

        # ① 显式指定优先
        candidate = video_path.strip()

        # ② 状态文件
        if not candidate and prev_id:
            st = _read_state(state_path)
            rec = (st.get("shots") or {}).get(prev_id) or {}
            candidate = str(rec.get("video") or "")

        # ③ 已抽好的 png 兜底（多种命名都试）
        if not candidate and prev_id:
            for png in _last_png_candidates(prev_id):
                if os.path.isfile(png):
                    candidate = png
                    break

        if not candidate or not os.path.isfile(candidate):
            LOG.warning("[PZX] 镜 %s 未找到上一镜（%s）素材，输出中性灰占位：%r",
                        shot_no, prev_id or "-", candidate)
            return (_to_tensor(_blank_image(fallback_h, fallback_w)), "", False)

        # ④ 串镜校验：文件名必须指向上一镜（数字边界匹配，防 01 命中 11）
        if strict and prev_id:
            base = os.path.basename(candidate)
            ok = _name_matches_shot(base, prev_id)
            if not ok and video_path.strip():
                # 允许手工指定任意视频调试，但要在日志里留痕
                LOG.info("[PZX] strict 下放行手工指定视频：%s（上一镜 %s）", base, prev_id)
                ok = True
            if not ok:
                LOG.warning("[PZX] 拒绝非上一镜文件：%s（应为镜 %s）", base, prev_id)
                return (_to_tensor(_blank_image(fallback_h, fallback_w)), candidate, False)

        # ⑤ png 直接读，视频走抽帧
        if candidate.lower().endswith((".png", ".jpg", ".jpeg", ".webp", ".bmp")):
            try:
                arr = np.asarray(Image.open(candidate).convert("RGB"))
            except Exception as e:
                LOG.warning("[PZX] 读图失败 %s: %s", candidate, e)
                return (_to_tensor(_blank_image(fallback_h, fallback_w)), candidate, False)
        else:
            arr = _extract_last_frame(candidate)
            if arr is None:
                LOG.warning("[PZX] 抽帧失败：%s", candidate)
                return (_to_tensor(_blank_image(fallback_h, fallback_w)), candidate, False)

        # ⑥ 对齐到目标尺寸（避免长宽比不一致导致 H3 内部 letterbox 偏移）
        arr = _apply_size_policy(arr, shot_no, state_path, size_policy,
                                 target_w, target_h)

        # ⑦ 落一份 png，便于人眼复核（存的是对齐后的最终图）
        #    若尺寸被改过，先把原始图留一份 _orig 备份，避免覆盖丢原图
        if prev_id:
            out_png = os.path.join(_comfy_input_dir(), "末帧", prev_id + "_last.png")
            if os.path.isfile(out_png):
                bak = out_png[:-4] + "_orig.png"
                if not os.path.isfile(bak):
                    try:
                        shutil.copy2(out_png, bak)
                        LOG.info("[PZX] 已备份原始末帧 -> %s", bak)
                    except Exception as e:
                        LOG.warning("[PZX] 备份原始末帧失败 %s: %s", bak, e)
            _save_png(arr, out_png)

        LOG.info("[PZX] 镜 %s 挂上一镜（%s）末帧：%s", shot_no, prev_id, candidate)
        st = _read_state(state_path)
        st.setdefault("shots", {}).setdefault(_norm_shot(shot_no), {})["last_frame_source"] = candidate
        _write_state(state_path, st)

        return (_to_tensor(arr), candidate, True)


# ---------- 节点：写回状态 ----------

class PZX_LastFrameRecord:
    """
    本镜出片后，把成片路径写回状态文件，供下一镜 PZX_LastFrame 读取。
    接在 SaveVideo 之后（或任何产出视频文件的节点之后）。
    """

    @classmethod
    def INPUT_TYPES(cls):
        return {
            "required": {
                "shot_no": ("STRING", {"default": "1", "multiline": False}),
                "video_path": ("STRING", {"default": "", "multiline": False}),
                "scene": ("STRING", {"default": "S01", "multiline": False}),
                "state_file": ("STRING", {"default": "", "multiline": False}),
            },
        }

    RETURN_TYPES = ("STRING",)
    RETURN_NAMES = ("state_file",)
    FUNCTION = "run"
    CATEGORY = "PZX/Reference"
    OUTPUT_NODE = True

    def run(self, shot_no, video_path, scene, state_file):
        state_path = state_file.strip() or _default_state_file()
        st = _read_state(state_path)
        st["scene"] = scene or st.get("scene") or ""
        sid = _norm_shot(shot_no)
        if sid:
            st.setdefault("shots", {}).setdefault(sid, {})["video"] = video_path.strip()
            st["shots"][sid]["scene"] = st["scene"]
        ok = _write_state(state_path, st)
        LOG.info("[PZX] 记录镜 %s 成片 → %s（写入%s）", sid, video_path, "成功" if ok else "失败")
        return (state_path,)


# ---------- 节点：缓存成图 ----------

class PZX_LastFrameCache:
    """把任意 IMAGE 存成 input/末帧/<shot>_last.png（不改变数据流）。"""

    @classmethod
    def INPUT_TYPES(cls):
        return {
            "required": {
                "image": ("IMAGE",),
                "shot_no": ("STRING", {"default": "1", "multiline": False}),
            },
        }

    RETURN_TYPES = ("IMAGE", "STRING")
    RETURN_NAMES = ("image", "saved_path")
    FUNCTION = "run"
    CATEGORY = "PZX/Reference"

    def run(self, image, shot_no):
        arr = (image[0].cpu().numpy() * 255.0).clip(0, 255).astype(np.uint8)
        sid = _norm_shot(shot_no) or "shot"
        out = os.path.join(_comfy_input_dir(), "末帧", sid + "_last.png")
        saved = _save_png(arr, out)
        return (image, saved)


NODE_CLASS_MAPPINGS = {
    "PZX_LastFrame": PZX_LastFrame,
    "PZX_LastFrameRecord": PZX_LastFrameRecord,
    "PZX_LastFrameCache": PZX_LastFrameCache,
}

NODE_DISPLAY_NAME_MAPPINGS = {
    "PZX_LastFrame": "PZX 末帧承接（读上一镜）",
    "PZX_LastFrameRecord": "PZX 末帧登记（写本镜成片）",
    "PZX_LastFrameCache": "PZX 末帧缓存（存成 png）",
}
