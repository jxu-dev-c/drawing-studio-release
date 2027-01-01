# 给 agent 的 API 使用指南

这份指南假设你已经会用 OpenAI 的 `/v1/images`，只写不一样的地方。所有限制和错误码见 [API 调用说明](./API.md)。

地址和密钥由用户提供，从环境变量读取。不要把密钥写进代码、日志、提交记录或回复。

```sh
DRAWING_API       # 例如 https://api.example.org，必须是 https
DRAWING_API_KEY   # 以 ds- 开头，放在 Authorization: Bearer 请求头中
```

## 先记住这五点

1. **GPU 平时是关的，你不能开机。** 图片任务会排队，开机后自动开始。看到 `waiting_for_gpu` 时告诉用户“已排队，等待开机”，记下任务 id，不要重复提交。
2. **优先用 `POST /api/tasks`。** 它立即返回任务 id。`/v1/images` 会占住连接，适合 GPU 已开机时出一两张图。
3. **优先指定 `workflow_id`，而不是 `model`。** 工作流带有调好的采样参数。只给 `model` 会使用通用参数，效果可能较差。
4. **按任务选择提示词。** 常规图生图描述成品。按指令改图时直接描述要修改和保留的内容。模型提示词指南见 `GET /api/prompt-skills`，按需读取返回的 `path`。
5. **每次提交都带 `Idempotency-Key`。** 除了 OpenAI SDK 的自动重试，GPU 开机时重复发送相同请求会再生成一次。

## 先选工作流

已知 `workflow_id` 可跳过选型。需要选型时，先用 `GET /api/workflow-catalog`，首页默认最多 8 个常用选项，具体推荐和分组以当前服务返回的目录为准。看 `items` 中的 `id` 和 `usage`，找到合适的就停。

- 目标明确时可以直接搜 `?q=换装`、`?q=局部重绘` 或 `?group=video&q=续写%20INT8`。从需求中提取短关键词，空格表示同时匹配。不要把完整提示词或私密内容写进 URL。
- 想看同类方案时，按首页 `groups` 中的组名传 `group`。只有当前页没有合适选项时才跟随 `next`。无匹配时先减少关键词。
- 只有需要核对节点或映射时才读 `GET /api/workflows/{id}`。目录展示的是工作流配置，模型是否在库可另查 `GET /api/models`。跳过标记为 `requires_import` 的占位项。

## 文生图示例

以默认目录为例，需要原版画质、负向词或自定义采样时用 `moss-sft`。用户接受蒸馏输出差异、只需要快速预览时，可指定 `moss-sft-4step` 并省略负向词、LoRA、Shift 和采样参数。四步工作流也使用 MOSS SFT，固定 Euler 和 CFG 1。要出多张不同的图时，一次提交所有任务再逐个查询，T4 会自动两路并发。详见 [T4 实测](MOSS_T4.md)。

```python
import os, time, requests

api = os.environ["DRAWING_API"]
auth = {"Authorization": "Bearer " + os.environ["DRAWING_API_KEY"]}

# 1. 按需查找，已知 ID 可以跳过。此处找支持负向词的标准文生图。
r = requests.get(api + "/api/workflow-catalog", headers=auth,
                 params={"group": "image", "q": "负向词"}, timeout=30)
r.raise_for_status()
matches = r.json()["items"]
if not matches:
    raise SystemExit("未找到支持负向词的文生图工作流")
workflow_id = matches[0]["id"]

# 2. 提交。名称由你决定，同一个任务重试时保持不变
r = requests.post(api + "/api/tasks", timeout=30,
                  headers={**auth, "Idempotency-Key": "poster-001"},
                  json={"workflow_id": workflow_id, "prompt": "lantern courtyard, ink wash, night",
                        "width": 832, "height": 1248})
r.raise_for_status()
task = r.json()

# 3. 查询，直到 done 为 true
while not task["done"]:
    if task["waiting_for_gpu"]:
        print("已排队，等待开机：", task["id"])
        break  # 告诉用户，稍后用同一个 id 继续查询
    time.sleep(4)
    task = requests.get(f"{api}/api/tasks/{task['id']}", headers=auth, timeout=30).json()

# 4. 下载。链接自带签名，不要再加 Authorization
if task["status"] == "completed":
    for i, item in enumerate(task["results"]):
        with open(f"result-{i}.png", "wb") as f:
            f.write(requests.get(item["download_url"], timeout=120).content)
```

- 最终状态有 `completed`、`failed` 和 `cancelled`。`failed` 只给出笼统的原因。
- 首次使用某个模型时要先把它载入 GPU，可能多等几分钟。`stage` 显示当前阶段。
- `download_url` 一小时后失效，重新查询任务可得到新链接。拿到链接的人都能下载，不要公开发布。
- 实际使用的种子在 `params.seed` 中。想复现或微调一张图时，把它作为 `seed` 传回。
- 不再需要的任务用 `POST /api/tasks/{id}/cancel` 取消。

## `/v1/images` 与 OpenAI 的区别

| 项目 | OpenAI | 这里 |
| --- | --- | --- |
| `model` | `gpt-image-1` 等 | 不认识这些名称。未知名称**不会立即报错**，而是排队后失败。可用名称见 `GET /api/models` |
| `/v1/models` | 所有模型 | 只列出 checkpoint 类图片模型和 LLM。MOSS 等模型不在其中，但可以使用 |
| `size` | 固定几种 | 任意 `宽x高`，请用 16 的倍数。`auto` 等于使用默认值 |
| `n` | 各模型不同 | 最多 10。同一批共用一个种子编号 |
| `quality`、`style`、`background`、`output_format`、`stream`、`user` | 有效 | **忽略，不报错**。不支持透明背景和流式返回 |
| 返回内容 | 可能含 `revised_prompt`、`usage` | 只有 `b64_json`。设置 `response_format="url"` 时返回一小时有效的链接 |
| 耗时 | 请求内完成 | 最多等 100 秒，然后返回 408。任务仍在进行 |
| `/v1/images/variations` | 部分模型支持 | 没有 |

### 额外参数放在 `comfy` 中

`seed`、`steps`、`cfg`、`negative_prompt`、`denoise`、`workflow_id` 等参数写在请求顶层会被忽略，必须放进 `comfy`。`comfy` 中的 `width` 和 `height` 优先于 `size`。在 `/api/tasks` 中则直接写在顶层。

```python
import os
from openai import OpenAI

client = OpenAI(base_url=os.environ["DRAWING_API"] + "/v1", api_key=os.environ["DRAWING_API_KEY"], max_retries=5)
image = client.images.generate(
    prompt="lantern courtyard, ink wash, night", size="832x1248",
    extra_body={"comfy": {"workflow_id": "moss-sft", "seed": 7}},
)
```

### 408 不是失败

`still_running` 表示仍在生成，`waiting_for_gpu` 表示等待开机。OpenAI SDK 会自动重试，并接着等同一个任务。`max_retries=5` 大约等 10 分钟，之后仍会抛出异常，但任务还在。从错误中取出 `task_id`，改为查询 `/api/tasks/{task_id}`。

其他客户端的超时时间至少设为 120 秒，并用相同的 `Idempotency-Key` 重试。

## 改图

**指令编辑**用 `POST /api/tasks`，指定 `workflow_id` 为 `qwen-image-21-edit`。先上传素材，按顺序将 1–10 个上传路径放进 `ref_images`。首图是原图，后面是参考图。例如「把 <image1> 中的帽子换成 <image2> 的款式，保持脸部和光线不变」。每次一张，省略采样设置、负向词、LoRA 和蒙版。见 [API 示例](API.md#qwen-image-21-turbo-指令编辑)。

**常规图生图和局部修复**使用默认的 `images.edit` 流程。

- **提示词要描述整张成品图**，而不是描述改动。写“戴红帽子的女孩，水彩”，不要写“把帽子改成红色”。
- `denoise` 控制改动幅度，默认 0.65。0.3 左右保留构图，0.8 以上接近重画。
- 只使用第一张图。多传的图会被忽略。
- 输出尺寸跟随输入图，`size` 不起作用。需要时先缩放输入图。
- **不要指定文生图工作流**（例如 `moss-sft`）。它没有图片输入，会忽略你的图，而且不报错。改图时用 `model` 选择模型。
- **蒙版与 OpenAI 相反**：不看透明度，而是白色区域重画，黑色区域保留。请使用与原图同尺寸的黑白图。

`images.edit` 使用表单，所以 `comfy` 必须是 JSON 字符串：

```python
import json

client.images.edit(
    model="moss_image_sft_int8_convrot.safetensors",
    image=open("girl.png", "rb"), mask=open("mask.png", "rb"),
    prompt="girl wearing a red hat, watercolor",
    extra_body={"comfy": json.dumps({"denoise": 0.8})},
)
```

用 `/api/tasks` 改图时，先把文件以表单字段 `file` 上传到 `POST /api/uploads`，再把返回的 `path` 填入 `input_image`，并设置 `"mode": "img2img"`。使用蒙版时再上传蒙版，填入 `mask`，并设置 `"mode": "inpaint"`。不接受 base64 和外部网址。

## 关键帧视频

在 L4 上生成视频用 `h3-l4`。只需传 `workflow_id`、`prompt` 和 `keyframes`（`/api/uploads` 返回的路径，按时间顺序），默认得到 5 秒、24 fps 的有声原片。要更长时加 `duration_seconds`，可选 8、10、12 或 15。其他采样参数都已固定，无需传。只有用户明确要求超分时，才传高清导出参数或另提 SeedVR2 任务。详见 [L4 原片示例](API.md#minimax-h3-l4-原片)。

T4 关键帧短片使用 `h3-fl2va-keyframes-t4-int8`。按顺序把素材路径放入 `keyframes`，把整段帧数填入 `h3_output_frames`（30 或 60）。保持 24 fps，省略时长、补帧、采样和 LoRA 参数。用 `h3_output_resolution` 选择短边 1080 或 2160，用 `h3_style` 选择 `anime` 或 `live_action`。详见 [H3 定帧导出](H3_T4.md)。

视频工作流只用 `/api/tasks` 调用。结果是视频文件，按 `media_kind` 和实际类型保存，不要一律存成 `.png`。

## LLM 接口

`/v1/chat/completions`、`/v1/responses` 等与图片使用不同的 GPU，而且**不会排队**。没有开机时直接返回 `503 llm_not_ready`。不要循环重试，请告诉用户需要开机。

## 出错时怎么做

| 情况 | 做法 |
| --- | --- |
| 400 | 参数有误，按 `message` 修改 |
| 401，或 403 `forbidden` | 停止并告诉用户。不要尝试其他路径 |
| 403 且内容不是 JSON | 被 Cloudflare 拦截。检查是否用了 `https`、是否带了密钥。Python 自带的 `urllib` 会因默认 `User-Agent` 被拦，请改用 `requests`、`httpx` 或 OpenAI SDK |
| 408 | 继续等同一个任务 |
| 429 `daily_limit_reached` | 今天不要再试，告诉用户 |
| 429 其他 | 等待 `Retry-After` 秒。每个密钥最多 4 个未完成的任务，批量出图时完成一个再提交下一个 |
| 500 `generation_failed` | 修改参数，并换一个 `Idempotency-Key` |
| 网络中断 | 用相同内容和相同的 `Idempotency-Key` 重试 |
