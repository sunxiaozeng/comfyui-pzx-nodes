# PZ 万能入口（提交口）

一个节点，吃下每镜的全部变量，接到**任意图纸**自己的输入口。
换图纸不用改提交端：新图里放一个本节点、接几根线就行。

## 为什么需要它

旧链路（导演台 `server/index.mjs`）提交时是这么干的：

1. `locateNodes()` 按**节点类型名单**找 H3 / RandomNoise / BasicScheduler / LoadImage；
2. `buildParamMap()` 按**widgets_values 下标**写参数（H3 `[1]宽 [2]高 [3]帧`，调度器 `[0]调度器 [1]步数`）；
3. 参考槽靠 H3 的 `ref_images.ref_image_k` 连线推断。

所以只有 H3 那一张图纸能用。换成 Flux / Wan / 自定义图，类型找不到、下标错位，`safeSetWidget` 静默返回 false，最后提交的是原图参数或空槽 → ComfyUI 拒。

本节点把「接收口」变成固定契约：**类型和输入名由节点自己定义**，不再依赖图纸内部结构。

## 输出（21 路，接你需要的，不用的空着）

| 输出 | 类型 | 典型接法 |
|---|---|---|
| `prompt` / `negative` | STRING | H3 `prompt`、`CLIPTextEncode.text`、T5 编码器 |
| `seed` | INT | `RandomNoise.noise_seed`、`KSampler.seed` |
| `width` / `height` / `length` | INT | H3 `width/height/length`、`EmptyLatentImage`、Wan `length` |
| `steps` | INT | `BasicScheduler.steps`、`KSampler.steps` |
| `cfg` / `denoise` | FLOAT | `KSampler.cfg`、`BasicScheduler.denoise` |
| `image_0` … `image_8` | IMAGE | H3 `ref_images.ref_image_k`、Wan `image`、IPAdapter、ControlNet |
| `audio_0` … `audio_2` | AUDIO | H3 `ref_audios.ref_audio_k`、TTS 参考音 |

图片/音频直接按 **ComfyUI/input 下的文件名**读，不再需要 `LoadImage` / `LoadAudio` 节点。
空槽输出灰图 / 静音占位，保证图永远能跑，不会因为缺一张图整批中断。
灰图尺寸跟随 `width/height`（不是固定 1024×576），接 `VAEDecode` / `SaveImage` 时形状对得上。

## 输入（25 个：1 个必填 + 24 个可选）

| 输入 | 说明 |
|---|---|
| `params_json` | **唯一必填**。JSON 字符串，字段可任意扩展；导演台只写这一个 |
| `prompt` / `negative` | 控件兜底，params_json 没给时用 |
| `seed` / `width` / `height` / `length` / `steps` / `cfg` / `denoise` | 同上 |
| `image_0` … `image_8` | input 目录下的相对路径或文件名 |
| `audio_0` … `audio_2` | 同上 |
| `max_edge` | 参考图长边上限，0=原尺寸 |
| `empty_policy` | `灰图占位`（默认）/ `报错中断`；英文 `error` / `raise` 同义 |
| `reload` | 默认开：文件 mtime 变了就重读；关：同名文件被覆盖也继续用缓存 |

## 三种用法

### 1. 手动用（最快验证）
插入节点 → 填 `prompt`、`seed`、`image_0` 等 → 接线 → 运行。

### 2. 导演台按输入名写（推荐）
导演台已经会把图纸转成 API prompt，只要在 `POST /prompt` 之前加一段：

```js
const entryId = Object.keys(apiPrompt).find(k => apiPrompt[k]?.class_type === 'PZX_Entry')
if (entryId) {
  apiPrompt[entryId].inputs.params_json = JSON.stringify({
    prompt: String(prompt_text || ''),
    seed: Number(seed || 0),
    width: render?.width, height: render?.height, length: render?.length,
    steps: render?.steps, cfg: render?.cfg, denoise: render?.denoise,
    images: (refs.images || []).map(f => f ? resolveRefImage(f) : ''),
    audios: (refs.audios || []).map(f => f ? resolveAudioName(f) : ''),
  })
}
```

只写一个 `params_json` 字段，名字固定，不碰任何下标。
以后要加参数（比如 `lora`、`refImageSize`），直接往 JSON 里塞，节点和提交端都不用改。

### 3. 外部脚本 / 别的客户端
`POST /prompt` 时把 API prompt 里本节点的 `params_json` 写成 JSON 字符串即可。

## params_json 字段

```json
{
  "prompt": "……",
  "negative": "……",
  "seed": 123,
  "width": 1024, "height": 576,
  "length": 121,
  "steps": 20, "cfg": 1.0, "denoise": 1.0,
  "images": ["人物/顾乐_标准.png", "背景/教室.png"],
  "audios": ["配音/顾乐_标准音.wav"],
  "max_edge": 1536,
  "empty_policy": "灰图占位"
}
```

别名：`text`/`positive`→`prompt`，`negative_prompt`→`negative`，`frames`/`frame_count`/`video_length`→`length`，`noise_seed`→`seed`，`ref_image_size`→`refImageSize`。
`images` / `audios` 也可以用 `image_0`…`image_8`、`audio_0`…`audio_2` 逐个给。
JSON 里同名字段优先于节点上的控件值。`params_json` 直接传 dict 也认（不用先转字符串）。

## 常见图纸接线

| 图纸 | 接法 |
|---|---|
| H3 视频（MiniMaxH3ReferenceToVideo） | `prompt`→`prompt`；`width/height/length`→同名；`image_0…5`→`ref_images.ref_image_0…5`；`audio_0…2`→`ref_audios.ref_audio_0…2` |
| Flux / SD（KSampler） | `prompt`/`negative`→`CLIPTextEncode.text`；`seed`/`steps`/`cfg`/`denoise`→`KSampler` 同名；`width/height`→`EmptyLatentImage`；`image_0`→`VAEEncode.image`（图生图） |
| Wan 视频 | `prompt`→`CLIPTextEncode`；`width/height/length`→`EmptyHunyuanLatentVideo` / Wan 采样节点同名；`image_0`→首帧输入 |
| TTS 配音 | `prompt`→待配音文本；`audio_0`→参考音；`seed`→采样种子 |
| 自定义节点 | 输出是 ComfyUI 原生类型，同名/同类型口直接连；不用的输出空着即可 |

## 一个图纸放多个入口节点

提交端只认**第一个** `PZX_Entry`（按节点 id 从小到大），其余保持图纸里的原值。需要分路写入时，请拆成不同图纸。

## 查询接口

ComfyUI 启动后：

```
GET /pzx_entry/schema   节点契约（输入名 / 类型 / 默认值 / 输出）
GET /pzx_entry/ping     存活检查
```

## 安装

把本目录放到 `ComfyUI/custom_nodes/pzx_entry`，重启 ComfyUI。

## 自测

```bash
# 离线：不启动 ComfyUI，只验节点逻辑（契约/灰图/别名/报错策略）
python selftest.py

# 在线：ComfyUI 已启动时，真跑一次 PZX_Entry → SaveImage
python selftest.py --live
```

全过退出码 0；有失败项会逐条打印 `[FAIL]`。

## 注意

- `image_*` 是**文件名**，不是 URL。导演台提交前会把资产图拷进 `ComfyUI/input`（现有 `resolveRefImage` 已经在做）。
- 找不到文件时默认灰图占位并在日志告警；把 `empty_policy` 设成「报错中断」可以强制暴露问题。
- `reload` 关掉后同名文件被覆盖会继续用缓存；批量换图时保持开启。
