# -*- coding: utf-8 -*-
"""
PZX_Entry 自测
==============

离线（不需要 ComfyUI 运行）：
    python selftest.py
在线（ComfyUI 已启动，会真的跑一次 PZX_Entry → SaveImage）：
    python selftest.py --live

退出码 0 = 全过。
"""

import importlib.util
import json
import os
import sys
import time
import urllib.request

HERE = os.path.dirname(os.path.abspath(__file__))
NODE_FILE = os.path.join(HERE, "nodes.py")
BASE = os.environ.get("PZ_COMFY_BASE", "http://127.0.0.1:8188")

ok_all = True


def check(name, cond, detail=""):
    global ok_all
    print(("  [OK] " if cond else "  [FAIL] ") + name + (("  " + str(detail)) if detail else ""))
    if not cond:
        ok_all = False


def load_node():
    spec = importlib.util.spec_from_file_location("pzx_entry_nodes", NODE_FILE)
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


def offline(mod):
    E = mod.PZX_Entry()
    it = E.INPUT_TYPES()
    n_in = sum(len(v) for v in it.values())
    print("离线自测：输入 %d / 输出 %d" % (n_in, len(E.RETURN_TYPES)))
    check("输入 25 个", n_in == 25, n_in)
    check("输出 21 路", len(E.RETURN_TYPES) == 21, len(E.RETURN_TYPES))
    check("params_json 必填", "params_json" in it["required"])

    r = E.run(params_json=json.dumps({"prompt": "自测", "width": 320, "height": 180}))
    res = r["result"]
    check("空槽灰图跟随 width/height", tuple(res[9].shape) == (1, 180, 320, 3), tuple(res[9].shape))
    check("提示词透传", res[0] == "自测", res[0])

    r2 = E.run(params_json={"prompt": "dict", "seed": 7})
    check("params_json 可直接传 dict", r2["result"][0] == "dict" and r2["result"][2] == 7)

    try:
        E.run(params_json=json.dumps({"images": ["__no_such__.png"], "empty_policy": "error"}))
        check("empty_policy=error 缺图应报错", False)
    except FileNotFoundError:
        check("empty_policy=error 缺图报错", True)

    r3 = E.run(params_json=json.dumps({"text": "别名", "frames": 33, "noise_seed": 99}))
    check("别名 text/frames/noise_seed", r3["result"][0] == "别名" and r3["result"][5] == 33 and r3["result"][2] == 99)

    a = E.run(params_json=json.dumps({"audios": [""]}))["result"][18]
    check("空音频静音占位", tuple(a["waveform"].shape) == (1, 1, 3200) and a["sample_rate"] == 16000)


def live(mod):
    print("在线自测：", BASE)

    def get(path):
        with urllib.request.urlopen(BASE + path, timeout=20) as r:
            return json.loads(r.read().decode("utf-8"))

    def post(path, payload):
        req = urllib.request.Request(BASE + path, data=json.dumps(payload).encode("utf-8"),
                                     headers={"Content-Type": "application/json"})
        with urllib.request.urlopen(req, timeout=30) as r:
            return json.loads(r.read().decode("utf-8"))

    try:
        ping = get("/pzx_entry/ping")
        check("/pzx_entry/ping", ping.get("ok") is True, ping)
    except Exception as e:  # noqa: BLE001
        check("/pzx_entry/ping", False, e)
        return

    oi = get("/object_info/PZX_Entry")["PZX_Entry"]
    spec = oi.get("input") or {}
    names = list(spec.get("required") or {}) + list(spec.get("optional") or {})
    check("节点已注册", len(names) > 0, "%d 个输入" % len(names))
    check("输出 21 路", len(oi["output"]) == 21, len(oi["output"]))

    def default_for(cfg):
        t = cfg[0] if cfg else "STRING"
        if isinstance(t, list):
            return t[0] if t else ""
        return {"STRING": "", "INT": 0, "FLOAT": 0.0, "BOOLEAN": False}.get(t, 0)

    inputs = {}
    for group in ("required", "optional"):
        for name, cfg in (spec.get(group) or {}).items():
            inputs[name] = default_for(cfg)
    inputs["params_json"] = json.dumps({"prompt": "在线自测", "width": 320, "height": 180, "steps": 4})
    graph = {
        "1": {"class_type": "PZX_Entry", "inputs": inputs},
        "2": {"class_type": "SaveImage", "inputs": {"images": ["1", 9], "filename_prefix": "pzx_entry_selftest"}},
    }
    try:
        r = post("/prompt", {"prompt": graph, "client_id": "pzx_selftest"})
        pid = r.get("prompt_id")
        check("提交被接受", bool(pid), r.get("error") or "")
        if not pid:
            return
        for _ in range(90):
            time.sleep(1)
            h = get("/history/" + pid).get(pid) or {}
            st = (h.get("status") or {}).get("status_str")
            if st in ("success", "error"):
                check("执行成功", st == "success", st)
                imgs = ((h.get("outputs") or {}).get("2") or {}).get("images") or []
                check("出图", bool(imgs), imgs[0].get("filename") if imgs else "")
                if imgs:
                    md = imgs[0].get("metadata") or {}
                    check("尺寸跟随 params_json", md.get("width") == 320 and md.get("height") == 180,
                          "%sx%s" % (md.get("width"), md.get("height")))
                return
        check("执行完成", False, "超时")
    except Exception as e:  # noqa: BLE001
        check("在线提交", False, e)


if __name__ == "__main__":
    mod = load_node()
    offline(mod)
    if "--live" in sys.argv:
        live(mod)
    print("结果：", "全部通过" if ok_all else "有失败项")
    sys.exit(0 if ok_all else 1)
