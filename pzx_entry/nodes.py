"""
PZX Entry —— 通用提交入口节点
==============================

解决的问题：
    导演台提交时，旧做法是「按节点类型 + widgets_values 下标」往图纸里塞参数，
    所以只认得 H3 那一套（MiniMaxH3ReferenceToVideo / LoadImage / RandomNoise ...）。
    换一张图纸（Flux / Wan / 自定义节点）就找不到节点、下标错位，提交必失败。

本节点的做法：
    把「接收口」收成一个固定契约。任何图纸只要插入 PZX_Entry，
    把它的输出接到该图纸自己的输入口，导演台就只往这一个节点写值，
    不再关心图纸里有什么节点、widget 顺序如何。

两种写入方式（都支持，json 优先）：
    1) 按输入名逐个写：prompt / seed / width / image_0 ... （导演台已转 API prompt 时最省事）
    2) 只写 params_json 一个字段：{"prompt": "...", "images": ["人物/a.png"], ...}
       字段可随意扩展，不需要改节点、不需要改提交端。

输出类型都是 ComfyUI 原生类型（STRING / INT / FLOAT / IMAGE / AUDIO），
所以能接 H3 的 ref_image_k、Wan 的 image、Flux 的 CLIPTextEncode，也能接任何自定义节点。

图片/音频按「ComfyUI input 目录里的文件名」读取，不再依赖 LoadImage / LoadAudio 节点。
"""

import json
import logging
import os
import re
import urllib.parse
import wave

import numpy as np
import torch
from PIL import Image, ImageOps

LOG = logging.getLogger("pzx.entry")

IMG_SLOTS = 9
AUD_SLOTS = 3
CACHE_MAX = 24
_IMG_CACHE = {}  # (path, max_edge) -> (mtime, tensor)


# ---------------- 路径 ----------------

def _input_dir():
    try:
        import folder_paths
        return folder_paths.get_input_directory()
    except Exception:
        return os.path.join(os.path.dirname(os.path.abspath(__file__)), "_fallback_input")


def _strip_url(v):
    """兼容导演台传过来的 /api/asset?path=... 形式。"""
    s = str(v or "").strip()
    if not s:
        return ""
    if s.startswith("/api/asset?path=") or s.startswith("api/asset?path="):
        s = s.split("path=", 1)[1]
    if s.startswith("/api/uploaded?f=") or s.startswith("api/uploaded?f="):
        s = s.split("f=", 1)[1]
    if "%" in s:
        try:
            s = urllib.parse.unquote(s)
        except Exception:
            pass
    return s.replace("\\", "/").strip()


def _find_in_input(name):
    """input 目录内按相对路径找文件；找不到再按文件名在两层子目录里找一次。"""
    root = _input_dir()
    p = os.path.join(root, name)
    if os.path.isfile(p):
        return p
    base = os.path.basename(name)
    if not base:
        return ""
    hits = []
    for dirpath, dirnames, filenames in os.walk(root):
        depth = os.path.relpath(dirpath, root).count(os.sep)
        if depth >= 2:
            dirnames[:] = []
        if base in filenames:
            hits.append(os.path.join(dirpath, base))
            if len(hits) > 1:
                break
    return hits[0] if hits else ""


def _resolve_media(name):
    s = _strip_url(name)
    if not s:
        return ""
    if os.path.isabs(s) and os.path.isfile(s):
        return s
    return _find_in_input(s)


# ---------------- 图片 ----------------

def _gray(h=576, w=1024):
    """空槽占位：中灰图。保证 IMAGE 输出永远合法，不让整批中断。"""
    return torch.full((1, int(h), int(w), 3), 0.5, dtype=torch.float32)


def _load_image(path, max_edge=0, reload=True, fallback_h=576, fallback_w=1024):
    try:
        st = os.stat(path)
        me = int(max_edge or 0)
        key = (path, me)
        ent = _IMG_CACHE.get(key)
        # reload=True：文件 mtime 变了就重读（默认，保证换镜不吃旧图）
        # reload=False：直接用缓存，同名文件被覆盖也不重读
        if ent and (not reload or ent[0] == st.st_mtime):
            return ent[1].clone(), ""
        with Image.open(path) as im:
            i = ImageOps.exif_transpose(im).convert("RGB")
            if me > 0 and max(i.size) > me:
                r = me / float(max(i.size))
                i = i.resize((max(8, int(i.width * r)), max(8, int(i.height * r))), Image.LANCZOS)
            arr = np.array(i).astype(np.float32) / 255.0
        t = torch.from_numpy(arr)[None,]
        if reload:
            if len(_IMG_CACHE) >= CACHE_MAX:
                _IMG_CACHE.pop(next(iter(_IMG_CACHE)))
            _IMG_CACHE[key] = (st.st_mtime, t)
        return t.clone(), ""
    except Exception as e:  # noqa: BLE001
        return _gray(fallback_h, fallback_w), "读图失败(%s): %s" % (os.path.basename(path), str(e)[:80])


# ---------------- 音频 ----------------

def _silence(sec=0.2, sr=16000):
    n = max(1, int(sec * sr))
    return {"waveform": torch.zeros(1, 1, n), "sample_rate": int(sr)}


def _load_audio(path):
    """wav 走标准库；其它格式在装了 soundfile 时也能读。"""
    if path.lower().endswith(".wav"):
        with wave.open(path, "rb") as w:
            ch, sw, sr = w.getnchannels(), w.getsampwidth(), w.getframerate()
            raw = w.readframes(w.getnframes())
        if sw == 2:
            a = np.frombuffer(raw, dtype=np.int16).astype(np.float32) / 32768.0
        elif sw == 1:
            a = (np.frombuffer(raw, dtype=np.uint8).astype(np.float32) - 128.0) / 128.0
        elif sw == 4:
            a = np.frombuffer(raw, dtype=np.int32).astype(np.float32) / 2147483648.0
        elif sw == 3:
            b = np.frombuffer(raw, dtype=np.uint8).reshape(-1, 3).astype(np.int32)
            v = b[:, 0] | (b[:, 1] << 8) | (b[:, 2] << 16)
            v = np.where(v >= (1 << 23), v - (1 << 24), v)
            a = v.astype(np.float32) / 8388608.0
        else:
            raise ValueError("样本宽度 %d 不支持" % sw)
        a = a.reshape(-1, ch).T if ch > 1 else a.reshape(1, -1)
        return {"waveform": torch.from_numpy(a).unsqueeze(0), "sample_rate": int(sr)}
    import soundfile as sf  # 非 wav 才依赖它
    a, sr = sf.read(path, always_2d=True, dtype="float32")
    return {"waveform": torch.from_numpy(a.T).unsqueeze(0), "sample_rate": int(sr)}


# ---------------- 参数解析 ----------------

_ALIAS = {
    "text": "prompt",
    "positive": "prompt",
    "negative_prompt": "negative",
    "frames": "length",
    "frame_count": "length",
    "video_length": "length",
    "ref_image_size": "refImageSize",
    "noise_seed": "seed",
}


def _num(v, cast, default):
    try:
        if v is None or v == "":
            return default
        return cast(v)
    except Exception:
        return default


class PZX_Entry:
    """万能提交入口：导演台只往这里写值，图内怎么接由图纸决定。"""

    DESCRIPTION = (
        "通用提交入口。把每镜变量（提示词/种子/宽高/帧数/步数/CFG/降噪 + 9 路图 + 3 路音）"
        "收成一组固定名字的输出，接到当前图纸自己的输入口即可。\n"
        "换图纸不用改提交端：新图里放一个本节点、接几根线就行。\n"
        "params_json 可一次传入任意字段（优先级高于同名控件），图片/音频写 input 目录下的文件名。"
    )

    @classmethod
    def INPUT_TYPES(cls):
        req = {
            "params_json": ("STRING", {
                "default": "{}", "multiline": True,
                "tooltip": '一次性传入：{"prompt":"...","seed":1,"images":["人物/a.png"],"audios":["配音/a.wav"]}。为空则只用下面的控件值',
            }),
        }
        # 其余控件全部为 optional：导演台只写 params_json 即可提交，不必把每个槽位控件都补齐。
        opt = {
            "prompt": ("STRING", {"default": "", "multiline": True}),
            "negative": ("STRING", {"default": "", "multiline": True}),
            "seed": ("INT", {"default": 0, "min": 0, "max": 9007199254740991, "step": 1}),
            "width": ("INT", {"default": 1024, "min": 8, "max": 16384, "step": 8}),
            "height": ("INT", {"default": 576, "min": 8, "max": 16384, "step": 8}),
            "length": ("INT", {"default": 121, "min": 1, "max": 10000, "step": 1,
                               "tooltip": "帧数；出图图纸用不到就空着不接"}),
            "steps": ("INT", {"default": 20, "min": 1, "max": 200, "step": 1}),
            "cfg": ("FLOAT", {"default": 1.0, "min": 0.0, "max": 100.0, "step": 0.1}),
            "denoise": ("FLOAT", {"default": 1.0, "min": 0.0, "max": 1.0, "step": 0.01}),
        }
        for i in range(IMG_SLOTS):
            opt["image_%d" % i] = ("STRING", {
                "default": "", "multiline": False,
                "tooltip": "第 %d 路参考图：ComfyUI/input 下的相对路径或文件名，留空=灰图占位" % i,
            })
        for i in range(AUD_SLOTS):
            opt["audio_%d" % i] = ("STRING", {
                "default": "", "multiline": False,
                "tooltip": "第 %d 路参考音：ComfyUI/input 下的文件名，留空=静音占位" % i,
            })
        opt["max_edge"] = ("INT", {"default": 0, "min": 0, "max": 8192, "step": 64,
                             "tooltip": "参考图长边上限，0=原尺寸"})
        opt["empty_policy"] = (["灰图占位", "报错中断"], {"default": "灰图占位"})
        opt["reload"] = ("BOOLEAN", {"default": True,
                               "tooltip": "关掉=同名文件被覆盖时继续用进程内缓存"})
        return {"required": req, "optional": opt}

    RETURN_TYPES = (
        "STRING", "STRING", "INT", "INT", "INT", "INT", "INT", "FLOAT", "FLOAT",
    ) + ("IMAGE",) * IMG_SLOTS + ("AUDIO",) * AUD_SLOTS
    RETURN_NAMES = (
        "prompt", "negative", "seed", "width", "height", "length", "steps", "cfg", "denoise",
    ) + tuple("image_%d" % i for i in range(IMG_SLOTS)) + tuple("audio_%d" % i for i in range(AUD_SLOTS))
    FUNCTION = "run"
    CATEGORY = "PZ/入口"
    SEARCH_ALIASES = ["入口", "提交", "entry", "submit", "万能", "参数", "reference"]

    @classmethod
    def IS_CHANGED(cls, **kwargs):
        # 同名图被覆盖时 mtime 可能不变，强制重算，避免吃到上一镜的图
        return float("nan")

    def run(self, params_json="{}", prompt="", negative="", seed=0, width=1024, height=576,
            length=121, steps=20, cfg=1.0, denoise=1.0, max_edge=0,
            empty_policy="灰图占位", reload=True, **kwargs):
        data = {}
        raw = params_json
        if isinstance(raw, dict):
            data = dict(raw)
            raw = ""
        raw = str(raw or "").strip()
        if raw and raw not in ("{}", "null"):
            try:
                parsed = json.loads(raw)
                if isinstance(parsed, dict):
                    data = parsed
            except Exception as e:  # noqa: BLE001
                LOG.warning("[PZX] params_json 解析失败：%s", str(e)[:120])
        if isinstance(data.get("values"), dict):
            data = {**data, **data["values"]}

        for k, v in list(data.items()):
            if k in _ALIAS:
                data.setdefault(_ALIAS[k], v)

        def pick(key, cast, default):
            return _num(data.get(key), cast, default)

        prompt = str(data.get("prompt", prompt) or "")
        negative = str(data.get("negative", negative) or "")
        seed = pick("seed", int, int(seed))
        width = pick("width", int, int(width))
        height = pick("height", int, int(height))
        length = pick("length", int, int(length))
        steps = pick("steps", int, int(steps))
        cfg = pick("cfg", float, float(cfg))
        denoise = pick("denoise", float, float(denoise))
        max_edge = pick("max_edge", int, int(max_edge or 0))
        policy = str(data.get("empty_policy", empty_policy) or empty_policy)
        _p = policy.strip().lower()
        strict_empty = _p in ("报错中断", "报错", "error", "raise", "strict", "fail")
        reload = bool(data.get("reload", reload))

        imgs = data.get("images")
        if not isinstance(imgs, list):
            imgs = [data.get("image_%d" % i, kwargs.get("image_%d" % i, "")) for i in range(IMG_SLOTS)]
        auds = data.get("audios")
        if not isinstance(auds, list):
            auds = [data.get("audio_%d" % i, kwargs.get("audio_%d" % i, "")) for i in range(AUD_SLOTS)]

        out_imgs, out_auds, notes = [], [], []
        for i in range(IMG_SLOTS):
            name = imgs[i] if i < len(imgs) else ""
            fp = _resolve_media(name)
            if not fp:
                if str(name or "").strip() and strict_empty:
                    raise FileNotFoundError("image_%d 找不到文件：%s" % (i, name))
                out_imgs.append(_gray(height, width))
                continue
            t, err = _load_image(fp, max_edge=max_edge, reload=reload, fallback_h=height, fallback_w=width)
            if err:
                notes.append("image_%d %s" % (i, err))
            out_imgs.append(t)

        for i in range(AUD_SLOTS):
            name = auds[i] if i < len(auds) else ""
            fp = _resolve_media(name)
            if not fp:
                if str(name or "").strip() and strict_empty:
                    raise FileNotFoundError("audio_%d 找不到文件：%s" % (i, name))
                out_auds.append(_silence())
                continue
            try:
                out_auds.append(_load_audio(fp))
            except Exception as e:  # noqa: BLE001
                notes.append("audio_%d %s" % (i, str(e)[:80]))
                out_auds.append(_silence())

        if notes:
            LOG.warning("[PZX] 入口告警：%s", "；".join(notes))

        return {
            "ui": {"pzx_entry": [len([x for x in imgs if str(x or '').strip()]),
                                 len([x for x in auds if str(x or '').strip()]),
                                 "；".join(notes)]},
            "result": (
                prompt, negative, seed, width, height, length, steps, cfg, denoise,
            ) + tuple(out_imgs) + tuple(out_auds),
        }


NODE_CLASS_MAPPINGS = {
    "PZX_Entry": PZX_Entry,
}

NODE_DISPLAY_NAME_MAPPINGS = {
    "PZX_Entry": "PZ 万能入口（提交口）",
}
