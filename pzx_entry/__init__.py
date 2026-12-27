from .nodes import (
    NODE_CLASS_MAPPINGS,
    NODE_DISPLAY_NAME_MAPPINGS,
)

try:
    from . import routes  # noqa: F401  注册 /pzx_entry/* 查询接口（可选，失败不影响出图）
except Exception as e:  # noqa: BLE001
    print("[pzx_entry] routes 未加载:", e)

__all__ = ["NODE_CLASS_MAPPINGS", "NODE_DISPLAY_NAME_MAPPINGS"]
