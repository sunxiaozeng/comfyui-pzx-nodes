# 示例 / Examples

这个目录提供可以直接参考或改造的最小示例。

## 1. PZX_Entry 参数示例

`pzx_entry_params.json`：`params_json` 的完整字段示例，包含提示词、种子、宽高、帧数、步数、CFG、参考图、参考音、占位策略。

在 ComfyUI 里手动验证：

1. 添加节点 `PZ 万能入口（提交口）`（`PZX_Entry`）
2. 添加 `SaveImage` 节点
3. 把 `PZX_Entry` 的第 10 个输出 `image_0`（输出槽 index 9）连到 `SaveImage.images`
4. 把 `pzx_entry_params.json` 的内容粘进 `params_json`
5. 把参考图/音频放到 `ComfyUI/input/examples/` 下，点击 Queue Prompt

> 不接参考图时，`images` 留空也会输出灰图占位；`image_0` 输出始终可接 `SaveImage` 验证链路。

## 2. PZX_Entry API 提交示例

`pzx_entry_api_prompt.json` 是可以直接 POST 给 ComfyUI `/prompt` 的 API prompt 图：

```bash
curl -X POST http://127.0.0.1:8188/prompt ^
  -H "Content-Type: application/json" ^
  --data-binary @examples/pzx_entry_api_prompt.json
```

成功后在 ComfyUI 的 `output/` 目录查看 `pzx_entry_example_*.png`。

也可以在 Python 中读取该 JSON，修改 `1.inputs.params_json` 后提交。

## 3. PZX_LastFrame 状态文件示例

`pzx_lastframe_state.json`：跨镜头状态文件示例。默认路径是 `ComfyUI/input/pzx_lastframe_state.json`，也可以通过节点参数 `state_file` 指定。

使用方式：

1. 镜 01 正常出片，把 `PZX_LastFrameRecord` 的 `video_path` 填成实际成片路径
2. 镜 02 在图纸里加 `PZX_LastFrame`，`shot_no` 填 `"2"`，它会自动读取镜 01 的 `video` 并抽最后一帧
3. `PZX_LastFrame.last_frame` 接到下游视频节点的参考图输入
4. `PZX_LastFrameRecord` 输出 `state_file`，用于继续传递状态文件路径

状态文件里的 `video` 请替换成你自己的真实视频路径；示例路径仅作格式演示。

## 说明

- 示例中的 `examples/person.png`、`examples/background.png`、`examples/reference_voice.wav` 是占位文件名，请替换为你自己的素材，或留空使用灰图/静音占位。
- 详细参数与接线说明见根目录 README、`pzx_entry/README.md`、`pzx_lastframe/README.md`。
