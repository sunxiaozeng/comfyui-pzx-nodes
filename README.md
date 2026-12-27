# ComfyUI PZX Nodes

面向 AI 短剧 / 视频批量生产工作流的 ComfyUI 自定义节点集合：把「提交参数」和「镜头承接」从图纸内部解耦成固定接口。

## 包含的节点

### 1. PZX_Entry — 万能提交入口（提交对接节点）

- **作用**：把提示词、种子、宽高、帧数、步数、CFG、降噪、9 路参考图、3 路参考音频收进一个固定出口。
- **为什么需要**：旧提交端按节点类型或 `widgets_values` 下标写参数，换一张 Flux / Wan / 自定义工作流就找不到节点或下标错位。插入 `PZX_Entry` 后，提交端只写一个固定字段 `params_json`，图内怎么接线由图纸决定。
- **支持**：
  - 按输入名逐个写，或只写 `params_json` JSON 字符串
  - `IMAGE` / `AUDIO` 直接按 ComfyUI `input` 目录文件名读取
  - 缺失图片/音频默认灰图/静音占位，可用 `empty_policy` 改为报错中断
  - 只读查询接口：`GET /pzx_entry/schema`、`GET /pzx_entry/ping`
- **代码**：`pzx_entry/`
- **详细说明**：`pzx_entry/README.md`

### 2. PZX_LastFrame — 上一镜末帧承接（3 个节点）

解决视频分镜之间「上一镜最后一帧 → 下一镜参考图」的跨提交状态传递：

- `PZX_LastFrame`：读状态 → 找上一镜成片 → 抽最后一帧 → `IMAGE`
- `PZX_LastFrameRecord`：本镜出片后，把成片路径写回状态文件
- `PZX_LastFrameCache`：把 `IMAGE` 缓存到 `input/末帧/`，便于复核
- **代码**：`pzx_lastframe/`
- **详细说明**：`pzx_lastframe/README.md`

## 示例

`examples/` 目录提供最小可运行示例：

- `examples/pzx_entry_params.json`：`params_json` 完整字段示例
- `examples/pzx_entry_api_prompt.json`：可直接 POST 到 ComfyUI `/prompt` 的 API 请求体
- `examples/pzx_lastframe_state.json`：跨镜头末帧状态文件示例
- `examples/README.md`：手动接线与 API 提交步骤

快速验证：

1. 把 `pzx_entry` 放到 `ComfyUI/custom_nodes/` 并重启
2. 在 ComfyUI 中新建 `PZ 万能入口（提交口）` 与 `SaveImage`
3. 将 `PZX_Entry.image_0` 连接到 `SaveImage.images`
4. 把 `examples/pzx_entry_params.json` 的内容粘贴到 `params_json`，Queue Prompt

## 安装

把两个目录复制到 ComfyUI 的 `custom_nodes` 下：

```text
ComfyUI/
└── custom_nodes/
    ├── pzx_entry/
    └── pzx_lastframe/
```

重启 ComfyUI，在节点搜索中找 `PZX` / `入口` / `末帧`。

依赖使用 ComfyUI 自带环境即可：`torch`、`numpy`、`Pillow`，查询接口使用 ComfyUI 自带的 `aiohttp`。

## ComfyUI 节点注册方式

每个包通过 `__init__.py` 导出 ComfyUI 约定的两个映射：

```python
from .nodes import NODE_CLASS_MAPPINGS, NODE_DISPLAY_NAME_MAPPINGS

__all__ = ["NODE_CLASS_MAPPINGS", "NODE_DISPLAY_NAME_MAPPINGS"]
```

- `NODE_CLASS_MAPPINGS`：内部类名 → 节点头（`PZX_Entry`、`PZX_LastFrame` 等）
- `NODE_DISPLAY_NAME_MAPPINGS`：内部类名 → 节点面板显示名
- 可选路由：在 `__init__.py` 中导入 `routes.py`，通过 `PromptServer.instance.routes` 注册只读查询接口

## 自测

```bash
cd pzx_entry
python selftest.py
```

## 安全说明

本仓库只包含节点逻辑与示例文档，不包含任何账号、Cookie、API Key、内网地址或业务数据。使用 `input` 目录素材前请确认你拥有合法使用权。

## License

MIT
