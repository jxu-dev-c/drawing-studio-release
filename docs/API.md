# API 调用说明

程序和大模型使用独立的 API 域名和 `ds-` 开头的 API Key。管理员在「设置 → API 密钥」创建和撤销密钥。撤销立即生效。

每个密钥可以提交任务、调用 LLM、查看模型、工作流和提示词指南，以及读取自己的任务和作品。任何密钥都不能管理服务，也看不到其他密钥或成员的内容。

让 agent 使用这个 API 时，把 [给 agent 的 API 指南](./AGENT_GUIDE.md) 交给它。其中说明了与 OpenAI 图片接口的区别。

**GPU 需要管理员在工作台开机。** 没开机时，图片和视频任务会照常接收并排队，开机后自动开始，等待时间没有上限。LLM 接口不能排队，会直接返回 `llm_not_ready`。

```sh
export DRAWING_API="https://api.example.org"
export DRAWING_API_KEY="ds-..."
```

## 工作流目录

Agent 用 `GET /api/workflow-catalog` 选型，已知工作流 ID 可直接提交。这个只读接口沿用 API Key 认证。首页优先返回常用工作流和简短参数提示，不包含节点图。原有 `GET /api/workflows` 完整列表与 `GET /api/workflows/{id}` 详情保持不变。

```sh
# 首次查看常用工作流
curl -fsS "$DRAWING_API/api/workflow-catalog" -H "Authorization: Bearer $DRAWING_API_KEY"

# 限定在视频组，查找支持尾段续写的 INT8 版本
curl -fsSG "$DRAWING_API/api/workflow-catalog" -H "Authorization: Bearer $DRAWING_API_KEY" \
  --data-urlencode 'group=video' --data-urlencode 'q=续写 INT8'
```

- `items` 默认每页最多 8 条。将选中的 `id` 作为 `POST /api/tasks` 的 `workflow_id`。常用项提供 `usage`，标有 `requires_import: true` 的项需要管理员先导入。目录不检查 GPU 或模型就绪状态。
- 无筛选的首页返回 `groups` 及各组数量，还有 `browse`、`search`、`detail` 路径模板。按返回的组名传 `group`，默认有 `image`（文生图）、`style`（画风及组合）、`edit`（编辑）、`video`（视频生成）、`upscale`（放大及精修）或 `custom`（未归类）。空组省略。
- `q` 最多 128 个字符，按 ID、名称、组名、用途及预设关键词做大小写不敏感的子串匹配。用空格分隔的词需全部命中，完整 ID 优先。搜索覆盖目录中所有可见工作流，可与 `group` 组合。只传短关键词，例如 `换装` 或 `mask`。
- `total` 是匹配总数。需要更多结果时，直接请求同一 API 域名下的 `next` 相对路径并携带原密钥，筛选条件已保留。`next` 为 `null` 表示没有下一页。无匹配返回空数组。

### 配置 Agent 看到的工作流

[默认配置](../backend/workflow_catalog.json) 随版本发布。要保留本机设置，在数据目录新建 `workflow_catalog.json`，只写需要覆盖的字段。开发环境默认用 `data/workflow_catalog.json`，macOS 服务用 `/Library/DrawingStudio/data/workflow_catalog.json`，Docker 容器内用 `/data/workflow_catalog.json`。如设置了 `DRAWING_DATA`，以该目录为准。保存后下次查询生效，移除本地文件即可恢复默认。

例如，导入 ID 为 `next-image` 的新工作流后，只推荐它和一个编辑工作流，同时隐藏旧预设。

```json
{
  "featured": ["next-image", "qwen-image-21-edit"],
  "hidden": ["supir", "moss-civitai-*"],
  "workflows": {
    "next-image": {"group": "image", "usage": "快速文生图，传 prompt", "keywords": "预览 草稿 draft"}
  }
}
```

- `featured` 按 ID 顺序指定首页。未列出的工作流折叠起来，仍能通过搜索、分组或翻页找到。未安装的 ID 会跳过，也不会自动补入其他项。设为 `[]` 时首页只显示分组和导航。
- `hidden` 从目录、搜索和计数里排除指定 ID，支持用 `*` 匹配一批工作流。隐藏优先于置顶。该设置仅用于发现，不限制访问，UI、原列表、详情和按 ID 提交均保持不变。
- `featured` 和 `hidden` 各自整表替换。可选的 `page_size` 取 1–50，超出首页容量的推荐项在后续页中展示。
- `workflows` 按相同的键逐字段覆盖默认值。匹配时先取精确 ID，再按配置顺序取第一条命中的 `*` 规则。新规则须提供 `group`（1–32 个字符），`usage` 和 `keywords` 可选。未匹配规则的工作流归入 `custom`。配置只描述已安装的工作流，不会安装模型或导入工作流。
- 只填写可公开给 Agent 的内容。JSON 或字段校验失败时目录返回 503，修复后重新查询即可。

## 官方提示词指南

`GET /api/prompt-skills` 列出指南及用途，不访问上游。按需请求 `items[].path`，从 `files[].content` 读取正文和参考资料。每份指南独立于工作流、已安装模型和 GPU。

- `includes` 表示已包含哪些指南。如 `moss-layout` 已含 `moss-caption` 的全部内容，只需读一次。
- `batch` 提供批量读取路径。用逗号分隔 ID，`items` 按首次出现的顺序返回。相同正文只传一次，后续文件用 `shared_from` 指向首份指南，通过 `sha256` 匹配文件。CLI 默认去重，`--json` 保留每份指南的完整正文。
- 有 `compile` 的指南可将草稿 JSON 直接 POST 到 `compile.path`。MOSS Caption 返回 `prompt`，Layout 另返回 `width` 和 `height`。编译只在 Studio 内存中完成，不访问 GitHub，不保存草稿或创建任务。

```sh
curl -fsS "$DRAWING_API/api/prompt-skills" -H "Authorization: Bearer $DRAWING_API_KEY"
curl -fsS "$DRAWING_API/api/prompt-skills?ids=h3-base,h3-ref" -H "Authorization: Bearer $DRAWING_API_KEY"
curl -fsS "$DRAWING_API/api/prompt-skills/moss-layout/compile" -H "Authorization: Bearer $DRAWING_API_KEY" \
  -H 'Content-Type: application/json' --data-binary @draft.json

python3 ops/prompt_skill.py --list
python3 ops/prompt_skill.py qwen-edit --json
python3 ops/prompt_skill.py krea2 moss-caption
python3 ops/prompt_skill.py moss-layout --compile draft.json --json
```

[OpenMOSS](https://github.com/OpenMOSS/MOSS-Image/tree/main/skills/moss-image-prompt-enhancer) 和 [MiniMax H3](https://github.com/MiniMax-AI/MiniMax-H3/tree/main/skills/h3-prompt-writing) 提供 skill，[千问 Image 2.1](https://github.com/QwenLM/Qwen-Image-2.1/tree/main/prompt_rewrite/prompts) 提供改写模板，[Krea 2](https://github.com/krea-ai/skills/blob/main/krea-generate/references/models/krea-2.md) 提供模型参考文档。服务只读取[指定的文本文件](../backend/prompt_skills.py)，不运行上游脚本，不向上游发送密钥、提示词或素材。

每份指南的文件来自同一个 `revision`，附原文链接和 SHA-256。缓存满 24 小时后下次读取时检查更新。刷新失败会返回旧版并标记 `stale: true`，无缓存时返回 503。提交任务仅使用调用方给出的最终提示词。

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
- `GET /api/workflow-catalog` 查找工作流，`GET /api/models` 列出模型，`GET /api/availability` 查看 GPU 是否就绪。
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

### MiniMax H3 L4 原片

在 L4 上生成视频用 `h3-l4`。先将首图上传至 `POST /api/uploads`，把返回的 `path` 放进 `keyframes`，再提交 `POST /api/tasks`。结果保存为 MP4。

```json
{
  "workflow_id": "h3-l4",
  "keyframes": ["YOUR_UPLOAD_PATH"],
  "prompt": "integrated_multimodal_description: [Shot 1] A continuous medium close-up. The watchmaker slowly raises the watch to the window. The camera stays still.\n\noverall_soundscape: Soft ticking in a quiet room.\n\nnon_diegetic_music: None."
}
```

默认输出 768×1344、5 秒、24 fps 的有声原片。可选参数：

| 参数 | 说明 |
| --- | --- |
| `duration_seconds` | 5、8、10、12 或 15 |
| `width`、`height` | 32 的倍数。横屏传 1344 和 768 |
| `keyframe_frames` | 每张关键帧在成片中的帧号，省略时平均分布 |
| `seed` | 固定种子 |

步数、CFG、采样器、Shift 和适配器均已固定，传入其他值会报错。

默认不超分。用户需要时，把原片的图库 id 作为 `source_video_id` 另提 `video-seedvr2`，或在本次请求中设置 `h3_output_resolution`（1080 或 2160）和 `h3_style`（`anime` 或 `live_action`），后者需另备超分模型。

工作台管理员开机时，向 `POST /api/runtime/start` 传 `{"workflow_id": "h3-l4"}`，会自动选择 L4 并安装所需节点。设置与实测见 [H3 L4](H3_L4.md)。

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
| 400 | `invalid_prompt_draft` | 按错误提示修改草稿后重新编译 |
| 401 | `invalid_api_key` | 密钥无效或已撤销，不要重试 |
| 403 | 无（HTML 页面） | 请求没有带密钥，或使用了 `http://`，被 Cloudflare 拦截 |
| 403 | `forbidden`、`invalid_link` | 没有权限，或下载链接已失效 |
| 404 | `prompt_skill_not_found` | 指南 ID 不存在，查阅 `GET /api/prompt-skills` |
| 404 | `prompt_compiler_not_found` | 仅支持目录中带 `compile` 的指南 |
| 408 | `still_running`、`waiting_for_gpu` | 任务仍在进行，或正在等待开机。重试相同请求或查询 `task_id` |
| 422 | `idempotency_key_reused` | 同一名称用于不同内容，更换名称 |
| 413 | `request_too_large` | 缩小请求，或先上传素材 |
| 429 | `daily_limit_reached` | 今天的用量已达上限，UTC 零点后恢复，不要重试 |
| 429 | `rate_limited`、`too_many_concurrent_requests`、`too_many_active_tasks` | 按 `Retry-After` 等待 |
| 500 | `generation_failed` | 任务失败，修改参数后换一个 `Idempotency-Key` |
| 503 | `prompt_skill_unavailable` | 指南暂不可用，没有可用缓存 |
| 503 | `invalid_workflow_catalog` | 请管理员检查工作流目录配置，修复前暂停查询目录 |
| 503 | `llm_not_ready`、`storage_full` | LLM 的 GPU 未开机，或磁盘空间不足，请联系管理员 |

每个密钥每分钟最多 120 次请求，同时处理 8 个请求，最多有 4 个未完成的任务，每个任务最多 10 张图。每个密钥每天（UTC）最多 500 个任务、上传 5 GB。

请求大小按实际收到的字节计算，任务、生图和提示词草稿 256 KB，LLM 32 MB，上传和改图 100 MB。

临时模式下，如果工作台连续 4 小时没有操作，API 就不能再让 GPU 保持开机：正在生成的任务会完成（最多再给 1 小时），其余任务留在队列中，等下次开机后继续。上限可在「设置」中修改。

## 给大模型使用的工具定义

以下示例用于查找工作流、提交文生图和查询任务。提交后每隔几秒查询，直到 `done` 为 `true`。当 `waiting_for_gpu` 为 `true` 时，告诉用户任务已排队、开机后会自动开始，不要重复提交。

```json
[
  {
    "name": "find_workflows",
    "description": "GET /api/workflow-catalog. Skip when you know the workflow ID. Use short keywords, then pick an items[].id. Follow next only if needed.",
    "parameters": {
      "type": "object",
      "properties": {
        "q": {"type": "string", "maxLength": 128, "description": "All space-separated keywords must match. Do not send private prompts."},
        "group": {"type": "string", "maxLength": 32, "description": "Optional group name from the catalog’s groups."},
        "offset": {"type": "integer", "minimum": 0, "description": "For another page use the offset in next and keep q and group."}
      }
    }
  },
  {
    "name": "prompt_skills",
    "description": "GET /api/prompt-skills to list guides, /api/prompt-skills/{id} to read one, or /api/prompt-skills?ids=a,b to read several with shared text included once.",
    "parameters": {
      "type": "object",
      "properties": {
        "id": {"type": "string", "description": "One guide ID from the list."},
        "ids": {"type": "string", "description": "Comma-separated guide IDs for a batch."}
      }
    }
  },
  {
    "name": "compile_prompt",
    "description": "POST the draft object to /api/prompt-skills/{id}/compile for a guide with a compile link. Returns prompt fields without creating a task.",
    "parameters": {
      "type": "object",
      "properties": {"id": {"type": "string"}, "draft": {"type": "object"}},
      "required": ["id", "draft"]
    }
  },
  {
    "name": "submit_image",
    "description": "Start generating an image. Returns a task with an id. Calls POST /api/tasks.",
    "parameters": {
      "type": "object",
      "properties": {
        "prompt": {"type": "string", "description": "What to draw, in English."},
        "workflow_id": {"type": "string", "description": "A text-to-image ID from find_workflows, for example moss-sft."},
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
