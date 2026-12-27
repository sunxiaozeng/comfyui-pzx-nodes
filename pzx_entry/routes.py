"""
PZX Entry 查询接口
==================
只读，不改队列。给导演台/脚本一个不解析图纸就能确认契约的入口。

    GET /pzx_entry/schema   节点输入输出契约（名字 + 类型 + 默认值）
    GET /pzx_entry/ping     存活检查
"""

from aiohttp import web

from .nodes import PZX_Entry, IMG_SLOTS, AUD_SLOTS

try:
    from server import PromptServer
    routes = PromptServer.instance.routes
except Exception:  # noqa: BLE001
    routes = None


def _schema():
    it = PZX_Entry.INPUT_TYPES()
    inputs = []
    for group in ("required", "optional"):
        for name, cfg in (it.get(group) or {}).items():
            t = cfg[0]
            meta = cfg[1] if len(cfg) > 1 and isinstance(cfg[1], dict) else {}
            inputs.append({
                "name": name,
                "type": "COMBO" if isinstance(t, list) else str(t),
                "options": t if isinstance(t, list) else None,
                "group": group,
                "default": meta.get("default"),
            })
    return {
        "node": "PZX_Entry",
        "inputs": inputs,
        "outputs": list(zip(PZX_Entry.RETURN_NAMES, PZX_Entry.RETURN_TYPES)),
        "image_slots": IMG_SLOTS,
        "audio_slots": AUD_SLOTS,
        "params_json": "JSON 字段可覆盖任意同名输入，字段 images/audios 传 input 目录下的文件名数组",
    }


if routes is not None:
    @routes.get("/pzx_entry/schema")
    async def _pzx_entry_schema(request):
        return web.json_response(_schema())

    @routes.get("/pzx_entry/ping")
    async def _pzx_entry_ping(request):
        return web.json_response({"ok": True, "node": "PZX_Entry"})
