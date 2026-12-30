# API 调用说明

程序和大模型使用独立的 API 域名和 `ds-` 开头的 API Key。管理员在「设置 → API 密钥」创建和撤销密钥。撤销立即生效。

每个密钥只能生图、调用 LLM、查看可用模型，以及读取自己的任务和作品。任何密钥都不能管理服务，也看不到其他密钥或成员的内容。

让 agent 使用这个 API 时，把 [给 agent 的 API 指南](./AGENT_GUIDE.md) 交给它。其中说明了与 OpenAI 图片接口的区别。

**GPU 需要管理员在工作台开机。** 没开机时，图片和视频任务会照常接收并排队，开机后自动开始，等待时间没有上限。LLM 接口不能排队，会直接返回 `llm_not_ready`。

```sh
export DRAWING_API="https://api.example.org"
export DRAWING_API_KEY="ds-..."
```

## 异步生图（推荐）

适合所有任务。视频和耗时较长的任务只用这种方式。

```sh
# 1. 提交，返回 202 和任务 id
curl -sS "$DRAWING_API/api/tasks" \
  -H "Authorization: Bearer $DRAWING_API_KEY" -H "Content-Type: application/json" \
  -H "Idempotency-Key: poster-001" \
  -d '{"workflow_id": "moss-sft", "prompt": "lantern courtyard, ink wash", "width": 832, "height": 1248}'

# 2. 每 3 到 5 秒查询一次，直到 done 为 true
curl -sS "$DRAWING_API/api/tasks/TASK_ID" -H "Authorization: Bearer $DRAWING_API_KEY"

# 3. status 为 completed 时，下载 results[].download_url，不需要请求头
curl -sSo result.png "DOWNLOAD_URL"
```

标准 `moss-sft` 保留 28 步和负向提示词。兼容的 T4 会自动尝试加速，传入 `"moss_t4_kernel": false` 可恢复原始计算和轮询间隔。

若可以接受构图、文字或手部细节变化，将上例的 `workflow_id` 改为 `moss-sft-4step`。它需要额外的蒸馏 LoRA，只用正向提示词。请省略负向词、LoRA、Shift 和采样设置。详见 [T4 速度与画质对照](MOSS_T4.md)。

要出多张不同的图时，请逐个提交任务，不必等上一张完成。T4 默认会让两个四步任务同时在途，省去两张之间的空闲。排在后面的任务返回 `queued_on_gpu: true`，轮到它计算时变为 `false`，`started_at` 和 `gen_seconds` 从此刻算起。

- `download_url` 一小时内有效。过期后重新查询任务即可获得新链接。拿到链接的人都能下载，请勿公开。
- `Idempotency-Key` 是自定义的唯一名称。网络中断后用相同名称和内容重试，会返回原任务，24 小时内不会重复生成。想再生成一次时换一个名称。
- `GET /api/workflows` 列出工作流，`GET /api/models` 列出模型，`GET /api/availability` 查看 GPU 是否就绪。
- 任务的 `waiting_for_gpu` 为 `true` 时，表示正在等待开机。此时请改为每隔几分钟查询一次，不要重复提交。
- 撤销密钥会取消它所有未完成的任务。
- 使用素材时，先以表单字段 `file` 上传到 `POST /api/uploads`，再把返回的 `path` 作为 `input_image` 提交，并设置 `"mode": "img2img"`。单次上传不超过 100 MB。
- `POST /api/tasks/TASK_ID/cancel` 取消任务。

### Qwen Image 2.1 Turbo 指令编辑

按顺序将原图和参考图分别上传到 `POST /api/uploads`（表单字段 `file`），把返回的 `path` 放入 `ref_images`，再请求 `POST /api/tasks`。

```json
{
  "workflow_id": "qwen-image-21-edit",
  "ref_images": ["source.png", "fabric.png"],
  "prompt": "把 <image1> 中沙发的面料换成 <image2> 的花纹，保持房间布局和光线不变。",
  "edit_resolution": 1024
}
```

- 输入共 1–10 张，第一张是原图。单图也可只传 `input_image`。使用 `ref_images` 时以该数组为准。
- `edit_resolution` 可选 512、768、1024（默认）、1536、2048。每张图按该值的平方分配像素，宽高按比例取整到 32 的倍数。输出跟随首图比例，忽略 `width`、`height` 和 `size`。
- 每次输出 1 张。固定 8 步 Euler、CFG 1 和 Turbo 噪声序列。可以指定 `seed`，请省略负向词、LoRA、Shift 和采样设置。直接使用指令，不加载提示词改写模型。
- 需要保持蒙版外像素不变时，使用 `sdxl-inpaint`。此工作流不接收 `mask`。

**Colab T4 实测**　标准内存实例（显存 14,912 MiB，系统内存 12,975 MiB），单个 [ComfyUI 0.50.0 工作进程](https://github.com/Comfy-Org/ComfyUI/commit/b1236404b5548be324833da7504bf4152eface82)。模型套装约 17.3 GB，扩散模型使用 FP16 计算。两次测试都使用 800×600 的杯子插图和默认 `edit_resolution=1024`，输出 1184×896 RGBA PNG。

| 测试 | Seed | Studio 生成耗时 | 采样到的显存峰值 |
| --- | ---: | ---: | ---: |
| 单图，红杯子改成蓝色 | 1234 | 106.18 秒 | 14,775 MiB |
| 双图，红杯子改成参考图的绿色 | 1235 | 128.23 秒 | 14,887 MiB |

两个任务在同一实例上顺序执行，各测一次。耗时不含开机和下载，显存通过 `nvidia-smi` 每 200 毫秒采样一次。T4 建议从单图开始，显存不足时将 `edit_resolution` 降到 768 或 512。10 张输入只做了节点校验，未在 T4 上实跑。

### MiniMax H3 定帧短片

先上传首帧。将返回的 `path` 放进下面的 `keyframes`，请求 `POST /api/tasks`。下载结果时保存为 MP4。

```json
{
  "workflow_id": "h3-fl2va-keyframes-t4-int8",
  "mode": "img2img",
  "keyframes": ["YOUR_UPLOAD_PATH"],
  "prompt": "One continuous anime shot. The astronomer blinks and looks up. A breeze lifts her hair.",
  "seed": 713092,
  "h3_output_frames": 30,
  "h3_output_resolution": 1080,
  "h3_style": "anime"
}
```

- `h3_output_frames` 表示整段总帧数，取 30 或 60。固定 24 fps，时长分别为 1.25 和 2.5 秒。省略 `duration_seconds` 和 `frame_interp`。响应的 `length` 是模型内部长度 39 或 73。
- `keyframe_frames` 使用导出时间轴从零编号，最后一帧可以填 `-1`。未传时自动分布。
- `width` 和 `height` 指原生画布，各为 32 的倍数。`h3_output_resolution` 选 1080、2160 或 0（原尺寸）。`h3_style` 选 `anime` 或 `live_action`。
- 先试片时传 `"h3_output_resolution": 0`，无需超分模型。要单独精修，另提交 `{"workflow_id":"video-seedvr2","source_video_id":"原片图库 ID","resolution":1080}`，并按机器配置指定 SeedVR2 参数。
- T4 档使用固定采样设置。原 `h3-fl2va-keyframes-8step-int8` 也支持显式指定总帧数。旧任务省略该字段时仍按原规则对齐时长和补帧。参见 [安装与实测](H3_T4.md)。

## OpenAI 兼容接口

```python
from openai import OpenAI

client = OpenAI(api_key="ds-...", base_url="https://api.example.org/v1", max_retries=5)
image = client.images.generate(model="moss_image_sft_int8_convrot.safetensors", prompt="lantern courtyard", size="832x1248")
```

默认返回 `b64_json`。设置 `response_format="url"` 时返回一小时有效的链接。同一地址也支持 `images.edit`、`chat.completions`、`responses` 和 `embeddings`。

图片接口最多等待 100 秒，然后返回 `408 still_running`。OpenAI SDK 会自动重试，并继续等待同一个任务，不会重复生成。`max_retries=5` 大约可以等待 10 分钟。如果一直没有开机，最后返回 `408 waiting_for_gpu`，任务仍在队列中，可以用 `task_id` 取回结果。其他客户端请设置 `Idempotency-Key` 后重试，或用返回的 `task_id` 改为异步查询。

## 错误和限制

错误格式为 `{"error": {"code": "...", "message": "..."}}`，请按 `code` 处理。

| HTTP | `code` | 处理方式 |
| --- | --- | --- |
| 401 | `invalid_api_key` | 密钥无效或已撤销，不要重试 |
| 403 | 无（HTML 页面） | 请求没有带密钥，或使用了 `http://`，被 Cloudflare 拦截 |
| 403 | `forbidden`、`invalid_link` | 没有权限，或下载链接已失效 |
| 408 | `still_running`、`waiting_for_gpu` | 任务仍在进行，或正在等待开机。重试相同请求或查询 `task_id` |
| 422 | `idempotency_key_reused` | 同一名称用于不同内容，更换名称 |
| 413 | `request_too_large` | 缩小请求，或先上传素材 |
| 429 | `daily_limit_reached` | 今天的用量已达上限，UTC 零点后恢复，不要重试 |
| 429 | `rate_limited`、`too_many_concurrent_requests`、`too_many_active_tasks` | 按 `Retry-After` 等待 |
| 500 | `generation_failed` | 任务失败，修改参数后换一个 `Idempotency-Key` |
| 503 | `llm_not_ready`、`storage_full` | LLM 的 GPU 未开机，或磁盘空间不足，请联系管理员 |

每个密钥每分钟最多 120 次请求，同时处理 8 个请求，最多有 4 个未完成的任务，每个任务最多 10 张图。每个密钥每天（UTC）最多 500 个任务、上传 5 GB。

请求大小按实际收到的字节计算：任务和生图 256 KB，LLM 32 MB，上传和改图 100 MB。

临时模式下，如果工作台连续 4 小时没有操作，API 就不能再让 GPU 保持开机：正在生成的任务会完成（最多再给 1 小时），其余任务留在队列中，等下次开机后继续。上限可在「设置」中修改。

## 给大模型使用的工具定义

把下面两个函数接到上述第 1、2 步。提示大模型：提交后每隔几秒查询，直到 `done` 为 `true`；`waiting_for_gpu` 为 `true` 时，告诉用户任务已排队、开机后会自动开始，不要重复提交。

```json
[
  {
    "name": "submit_image",
    "description": "Start generating an image. Returns a task with an id. Calls POST /api/tasks.",
    "parameters": {
      "type": "object",
      "properties": {
        "prompt": {"type": "string", "description": "What to draw, in English."},
        "workflow_id": {"type": "string", "description": "An id from GET /api/workflows, for example moss-sft."},
        "width": {"type": "integer", "description": "Pixels, a multiple of 16."},
        "height": {"type": "integer", "description": "Pixels, a multiple of 16."}
      },
      "required": ["prompt", "workflow_id"]
    }
  },
  {
    "name": "get_image_task",
    "description": "Check a task. If waiting_for_gpu is true, the task is queued until the owner starts the GPU. Do not submit it again. When done is true and status is completed, results[].download_url holds the images. Calls GET /api/tasks/{id}.",
    "parameters": {
      "type": "object",
      "properties": {"id": {"type": "string"}},
      "required": ["id"]
    }
  }
]
```
