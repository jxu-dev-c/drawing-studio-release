<div align="center">

<img src="web/demo-assets/icon-512.png" width="96" height="96" alt="Drawing Studio Logo" />

# Drawing Studio

**ComfyUI AI 绘图/视频 · 私有大模型 LLM 托管（Qwen4 NInfer / Essay Humanizer v2.0）· Google Drive 持久化冷存 · 双端口独立 GPU 调度**

**简体中文** · [English](./README_EN.md)

[![License: AGPL v3](https://img.shields.io/badge/License-AGPL_v3-blue.svg?style=flat-square)](./LICENSE)
[![Platforms](https://img.shields.io/badge/Platform-Android%20%7C%20Windows%20%7C%20macOS%20%7C%20Linux%20%7C%20Termux-10b981.svg?style=flat-square)](#快速部署)

[核心理念](#设计理念) · [6 大工作台](#6-大工作台) · [界面预览](#界面预览) · [快速部署](#快速部署) · [算力与性能参考](#算力与性能参考) · [系统架构](#系统架构) · [API 与 CLI](#api-与-cli-使用示例)

[Cloudflare 与家用 Mac 部署、备份与自动更新](./docs/HOME_MAC.md) · [API 调用说明](./docs/API.md) · [给 agent 的 API 指南](./docs/AGENT_GUIDE.md)

<br />

<img src="docs/screenshots/hero-draw-dark.webp" alt="Drawing Studio 绘图工作台（深色桌面版）" width="100%" />

</div>

---

## 设计理念

**让轻量化控制面常驻你自己的设备，让资产和权重留在你自己的 Google Drive，只在真正推理时向 Google Colab 按需借用一块 GPU。**

| 原则 | 实现方式 |
| :--- | :--- |
| **算力、存储、控制面解耦** | 控制面仅需 FastAPI + SQLite WAL + React/Vite；Colab 关机状态下依然随时管图库、调提示词、排下模与备份；Colab 与 Drive 支持两个**完全独立的 Google 账号**。 |
| **100% 保留原生 ComfyUI + 双推理引擎** | 常驻表单映射高频参数（支持 API Format & LiteGraph JSON 导入），魔改连线一键直达 `/comfy/`；同时内建 **LLM Studio** 托管 `NInfer` 与 `llama.cpp`，生图与对话双实例隔离。 |
| **创作全链路闭环** | 分镜批量解析 → MOSS 坐标精确排版 → 涂抹重绘 / SeedVR2 精修 → MiniMax H3 关键帧/尾段续写与 RIFE 补帧 → 按项目归档 Google Drive。 |
| **极简私有、人机共用一队列** | 无 PostgreSQL/Redis 依赖，单库 `studio.sqlite3` 持久化；网页 UI 与 OpenAI 兼容 `/v1/*`（生图 + 对话 + Responses API）共享队列、模型库与配额账本。 |

---

## 6 大工作台

| 工作台 | 核心能力 |
| :--- | :--- |
| **🎨 绘图 (`Draw`)** | SDXL / MOSS Base & SFT / Krea2 / Anima / Illustrious、MiniMax H3 双路线视频、SeedVR2 单图/视频精修、MOSS 可视化 JSON 坐标排版、混排分镜批量解析、涂鸦蒙版编辑器、多 LoRA 独立调节。 |
| **⏳ 任务 (`Tasks`)** | 提交即冻结计算图快照，支持服务端分页历史、失败/取消保留 `.part` 续传进度条、多维度耗时长统计与 SSE 实时推送。 |
| **📦 模型 (`Models`)** | 自动扫描 Google Drive 14 类目录，内置**一键下模直达 Google Drive**（HuggingFace / `hf-mirror` / Civitai / URL 直传，支持 `8 MiB` 有界流式上传或 Colab 机房带宽直传）。 |
| **🖼️ 图库 (`Gallery`)** | 三层分级加载（`512×768` 列表缩略图 → `1600px` 预览 512 MB LRU → 无损原片 256 MB LRU & HTTP 206 视频流）、项目文件夹归档、一键复用参数/续写/抽首尾帧/打包 ZIP。 |
| **🖥️ 机器与额度 (`Machine`)** | 多 Colab 账号槽位热切换、原生排队抢卡防降级、`High-RAM` 切换、ComfyUI 双端口 `8188/8189` 并发与 CU 消耗账本。 |
| **🧠 大模型 (`LLM Studio`)** | NInfer（Qwen4 35B-A3B L4 256K / G4 512K 满血）+ llama.cpp（Essay Humanizer v2.0 论文去 AI 味 / Qwen3.8 GGUF），OpenAI Chat / Completions / Embeddings / Responses API，Keep-Alive WS 代理池、长 Prefill SSE 心跳与可选 FRP 直连。 |

---

## 界面预览

### 深色 & 浅色双主题对比

<table>
  <tr>
    <td width="50%" align="center">
      <img src="docs/screenshots/hero-draw-dark.webp" alt="Drawing Studio 深色主题" />
      <br /><sub><b>深色主题（Dark Mode · 1440×900）</b></sub>
    </td>
    <td width="50%" align="center">
      <img src="docs/screenshots/hero-draw-light.webp" alt="Drawing Studio 浅色主题" />
      <br /><sub><b>浅色主题（Light Mode · 1440×900）</b></sub>
    </td>
  </tr>
</table>

### 桌面端核心工作台

<table>
  <tr>
    <td width="50%" align="center">
      <img src="docs/screenshots/moss-layout-dark.webp" alt="MOSS 可视化坐标排版器" />
      <br /><sub><b>MOSS 可视化 JSON 坐标排版（6 套排版预设）</b></sub>
    </td>
    <td width="50%" align="center">
      <img src="docs/screenshots/llm-studio-dark.webp" alt="LLM Studio Qwen4 与论文去 AI 味工作台" />
      <br /><sub><b>LLM Studio · Qwen4 NInfer + Essay Humanizer v2.0 + OpenAI API</b></sub>
    </td>
  </tr>
  <tr>
    <td width="50%" align="center">
      <img src="docs/screenshots/models-downloader-dark.webp" alt="一键下模直达 Google Drive" />
      <br /><sub><b>一键下模直达 Drive（生图 / 视频 / LLM 套装 + 0 CU 流式上传）</b></sub>
    </td>
    <td width="50%" align="center">
      <img src="docs/screenshots/gallery-dark.webp" alt="三层分级图库与项目文件夹" />
      <br /><sub><b>三层分级图库（项目筛选 + 206 视频流 + 旁车回溯）</b></sub>
    </td>
  </tr>
</table>

<details>
<summary>🖥️ 查看机器与多账号算力调度台截图（Machine Workbench）</summary>
<br />
<p align="center">
  <img src="docs/screenshots/machine-dark.webp" alt="机器与额度工作台" width="100%" />
</p>
</details>

### 移动端响应式视图（390×844）

<table>
  <tr>
    <td width="33%" align="center">
      <img src="docs/screenshots/mobile-draw-dark.webp" alt="手机端绘图工作台" />
      <br /><sub><b>手机端 · 绘图与工作流</b></sub>
    </td>
    <td width="33%" align="center">
      <img src="docs/screenshots/mobile-gallery-dark.webp" alt="手机端分级图库" />
      <br /><sub><b>手机端 · 分级图库</b></sub>
    </td>
    <td width="33%" align="center">
      <img src="docs/screenshots/mobile-llm-dark.webp" alt="手机端 LLM Studio" />
      <br /><sub><b>手机端 · 大模型状态与控台</b></sub>
    </td>
  </tr>
</table>

---

## 快速部署

| 运行环境 | 推荐方式 | 说明 |
| :--- | :--- | :--- |
| **Android 手机** | 下载[上游 Release](https://github.com/TizenryA/drawing-studio-release/releases) `drawing-studio-*-android.apk` | 一体化内置 Python 3.12 + FastAPI + React + 预置工作流，开箱免配环境 |
| **Windows 10/11** | 双击 [ops/start-windows.bat](./ops/start-windows.bat) | 自动建 `.venv`、装依赖、合并 `NO_PROXY` 前台托管 `uvicorn` 与自动弹窗 |
| **macOS** | 双击 [ops/start-macos.command](./ops/start-macos.command) | 自动检测 Python 3.10+、装依赖、拉起浏览器控制台 |
| **Linux / VPS** | `docker compose up -d --build` | 单容器常驻，默认监听 `127.0.0.1:8790`，配合 Caddy/Nginx HTTPS 反代 |
| **Android Termux** | 一行脚本 [ops/termux-oneclick.sh](./ops/termux-oneclick.sh) | 支持 `--lan` 局域网与 Termux:Widget 桌面图标，详见 [ops/README-TERMUX.md](./ops/README-TERMUX.md) |

> **自动内置工作流**：自 `v1.0.49+` 起，后端启动时自动将仓库预置的 **35 个公开工作流 JSON + 8 个代码原生工作流（共 43 个）** 增量同步至 `data/workflows/`，**不再需要手动执行导入脚本**。

### Docker VPS 启动示例

```bash
mkdir -p data config/private
chmod 700 config/private
docker compose up -d --build
```

使用 Access 的工作台只接受已验证的邮箱身份。管理员由私有配置指定，普通成员只能查看本人任务和作品。开发环境中的 API Key 同样没有管理权限。

本地密码模式首次启动若未指定 `DRAWING_PASSWORD` 环境变量，随机管理员密码会自动生成于 `data/admin-password`（权限 `0600`）。建议置于 HTTPS 反向代理后并关闭 SSE 缓冲：

```caddyfile
drawing.example.com {
    reverse_proxy 127.0.0.1:8790 {
        flush_interval -1
    }
}
```

### Windows / Termux 一键命令

```powershell
# Windows 本地运行（支持自定义端口与代理，自动保留已有 NO_PROXY）
powershell -ExecutionPolicy Bypass -File ops\start-windows.ps1 -Port 7860 -Proxy http://127.0.0.1:7890
```

```bash
# Android Termux 一行部署
curl -fsSL https://raw.githubusercontent.com/TizenryA/drawing-studio-release/main/ops/termux-oneclick.sh | bash
```

### 配置 Google Colab 与 Google Drive 独立授权

登录后进入右上角 **设置 → 账号授权** 即可通过向导绑定两个独立的 Google 账号（支持手动 PKCE 授权码、同源弹窗回调或导入 JSON），详细避坑见 👉 **[docs/OAUTH_SETUP.md · GCP OAuth 手把手配置指南](./docs/OAUTH_SETUP.md)**。

---

## 算力与性能参考

> 以下数据基于仓库预设配置（`backend/llm_runtime.py` & `backend/cu_accounting.py`）及线上实测整理，实际速率与 Colab 当期分配机型有关；系统会实时采样 `CuLedger` 记录每小时精确耗时与 CU 消耗。

| 场景 / 预设 | 推荐显卡 | 架构 / 量化 | 实测速度 / 上下文 | CU 参考费率 |
| :--- | :--- | :--- | :--- | :--- |
| **Qwen4-35B-A3B 无审核（性价比版）** | `L4 24GB` | NInfer `sm_89` · `Heretic V2 IQ4_XS` + RAM Engram + DFlash2 | **~147 tok/s** · `2 × 256K`（KV `int8`） | `2.73 ~ 4.82 CU/h` |
| **Qwen4-35B-A3B 无审核（满血版）** | `G4 96GB` | NInfer `sm_120a` · `AllowA4 NVFP4` + PLE 驻显 + DFlash2 (`K=7`) | **~432 tok/s** · `12 × 512K`（KV `nvfp4`） | `~12.0 CU/h`（先验） |
| **Essay Humanizer v2.0（4B / 9B 去 AI 味）** | `T4 16GB` / `L4` | `llama.cpp` · 4B GRPO `Q8_0` (`4.61 GB`) / 9B `Q4_K_M` (`5.83 GB`) | `4 × 16K` · 52/52 人工判定 | `~1.96 CU/h` (T4) |
| **Qwen3.8-27B 无审核（通用 GGUF）** | `L4 24GB` / `A100` | `llama.cpp` · Unsloth Dynamic `UD-Q4_K_XL` / `Q5_K_M` / `Q8_0` | `2 × 32K ~ 64K`（可选视觉 mmproj） | `4.82 ~ 11.77 CU/h` |
| **ComfyUI 生图与视频** | `T4 / L4 / A100 / H100 / G4` | MOSS Base & SFT / Krea2 / SDXL / MiniMax H3 / SeedVR2 | 支持双端口 `8188 / 8189` 并发与重任务独占 | 按实际卡型自动追踪 |

---

## 系统架构

```mermaid
flowchart LR
    Client["浏览器 PWA / 移动端<br/>外部 Coding Agent · OpenAI SDK"]
    CP["Drawing Studio 控制面 (FastAPI + SQLite WAL)<br/>• Auth (scrypt + 持久化 Session + ds- API Key)<br/>• 任务队列 & 双端口/双引擎隔离调度<br/>• 三层分级图库 (512M/256M LRU)<br/>• 模型流式上传器 (8 MiB 有界缓冲)"]
    ColabImg["Google Colab · 生图实例<br/>ComfyUI Workers (:8188 / :8189)<br/>MOSS / SDXL / MiniMax H3 / SeedVR2 / RIFE"]
    ColabLlm["Google Colab · 大模型实例<br/>NInfer / llama-server (:18080)<br/>WS Keep-Alive 池 / SSE Heartbeat / 可选 FRP"]
    Drive["Google Drive (独立存储账号)<br/>DrawingStudio/<br/>├── models/ (14 类标准目录含 llm/)<br/>├── workflows/<br/>└── outputs/（作品以密文保存）"]

    Client <-->|"HTTPS / SSE / /v1/* / /comfy/*"| CP
    CP <-->|"Colab Tunnel + Authenticated Jupyter WS"| ColabImg
    CP <-->|"Colab Tunnel + Keep-Alive WS / 分片 Payload"| ColabLlm
    ColabImg <-->|"OAuth Range 并发断点续传 / 原片归档"| Drive
    ColabLlm <-->|"缓存权重读取 / 高速直传 Drive"| Drive
    CP -->|"0 CU 流式 Resumable 上传"| Drive
```

---

## API 与 CLI 使用示例

### 1. OpenAI SDK 调用 LLM Studio（支持 `/v1/chat/completions` 与 `/v1/responses`）

```python
from openai import OpenAI

client = OpenAI(
    api_key="ds-your-api-key",
    base_url="https://your-domain.example/api/llm/v1",  # 亦兼容统一前缀 /v1
)

resp = client.chat.completions.create(
    model="qwen4-35b-a3b-uncensored",
    messages=[{"role": "user", "content": "用三点概括为什么要在推理引擎中压缩 KV Cache"}],
    stream=True,
)
for chunk in resp:
    delta = chunk.choices[0].delta.content or ""
    print(delta, end="", flush=True)
```

> 同时兼容 `POST /v1/responses`、`POST /v1/responses/input_tokens`、`GET /v1/models/{model_id}`（返回 `capabilities` / `supported_reasoning_efforts` 能力元数据）及单模型占位别名自动兜底重写。

### 2. OpenAI SDK 同步生图（`/v1/images/generations`）

```python
from openai import OpenAI

client = OpenAI(
    api_key="ds-your-api-key",
    base_url="https://your-domain.example/v1",
)

result = client.images.generate(
    model="moss_image_sft_int8_convrot.safetensors",
    prompt="1girl, ink wash anime editorial illustration, lantern courtyard",
    size="832x1248",
    extra_body={
        "project": "角色设定",
        "comfy": {
            "workflow_id": "moss-sft",
            "steps": 28,
            "cfg": 3.5,
            "shift": 3.5,
            "sampler": "er_sde",
            "scheduler": "simple",
        },
    },
)
```

**Qwen Image 2.1 Turbo 指令编辑**　绘图 → 切换工作流 → 搜索 `qwen-image-21-edit`，下载同名套装（约 17.3 GB）。先上传原图，再按需添加最多 9 张参考图。用中文描述要修改和保留的内容。采用 ComfyUI 原生节点和[官方 Turbo 采样方案](https://github.com/Comfy-Org/workflow_templates/blob/main/templates/image_qwen_image_2_1_turbo_image_edit.json)。缺少 `TextEncodeQwenImage21` 时请更新 ComfyUI。标准内存 T4 已跑通单图和双图编辑，见 [实测数据与 API 示例](docs/API.md#qwen-image-21-turbo-指令编辑)。

**NVIDIA L4 上的 MiniMax H3**　只需要一个工作流 `h3-l4`。在模型页下载同名套装，在机器页选择 L4 并勾选「H3 · L4 推荐」开机。之后打开「绘图 → 视频」会自动选中它。上传首图、写提示词即可生成 768×1344、5 秒、24 fps 的有声原片，也可选 8、10、12 或 15 秒。超分由你另行选择。参见 [设置与实测](docs/H3_L4.md)。

**T4 上的 MiniMax H3**　绘图页选择「视频 → 路线 A → INT8 → T4 两步」。默认导出 30 帧，可改为 60 帧，按 24 fps 播放。可保存原片并在图库单独用 SeedVR2 精修，或在导出时超分至 1080p 或 4K。参见 [安装、实测和画质限制](docs/H3_T4.md)。

**T4 上的 MOSS SFT**　标准 `moss-sft` 保留 28 步和负向词，在兼容的 T4 上通过数值校验后合并 SiTU 计算。需要快速预览时，可在绘图页选 `moss-sft-4step` 并下载配套 LoRA。蒸馏会改变构图、文字和手部细节。连续提交多个四步任务时默认两路并发，实测吞吐为逐张提交的 1.46 倍。详见 [T4 实测和复测方法](docs/MOSS_T4.md)。

### 3. 异步任务提交 & 纯标准库 CLI 工具

```bash
export DRAWING_URL="http://127.0.0.1:8790"
export DRAWING_API_KEY="ds-your-api-key"

# 按需读取一份或多份官方提示词指南，无需本地安装
python3 ops/prompt_skill.py --list
python3 ops/prompt_skill.py krea2 moss-caption

# 下模和部署脚本需要管理员权限，请在本地开发环境改用 DRAWING_PASSWORD。
# 1. 一键按工作流缺模或套装直接下模到 Google Drive（支持断点/镜像/SHA-256 校验）
python3 ops/download_models.py --workflow moss-sft --mode auto --wait
python3 ops/download_models.py --pack qwen4-l4-ninfer --hf-mirror --wait

# 2. 部署 Qwen4 NInfer 或 Essay Humanizer v2.0 并做冒烟测试
python3 ops/deploy_llm.py --preset qwen4-35b-a3b-g4-ninfer --gpu G4 --smoke-test

# 3. 通过 REST 提交异步绘图任务
curl -sS -X POST "$DRAWING_URL/api/tasks" \
  -H "Authorization: Bearer $DRAWING_API_KEY" \
  -H "Content-Type: application/json" \
  -d '{
    "workflow_id": "moss-base",
    "project": "海报合集",
    "prompt": "1girl, dramatic chiaroscuro rim light, painterly illustration",
    "width": 896, "height": 1344, "steps": 36, "cfg": 3.2, "shift": 5.0
  }'
```

---

## 进阶参考与技术细节

<details>
<summary>📦 预置 43 个工作流清单（8 个代码原生 + 35 个开源工作流）</summary>

| 类别 | 数量 | 工作流 ID | 说明 |
| :--- | :---: | :--- | :--- |
| **代码内置基础工作流** | 8 | `sdxl-txt2img` / `sdxl-img2img` / `sdxl-inpaint` / `sdxl-hires` / `esrgan` / `seedvr2` / `video-seedvr2` / `supir` | 自动识别 SDXL Checkpoint 与 MOSS UNET；支持 ESRGAN 与 SeedVR2 单图/视频精修 |
| **Qwen Image 2.1 Turbo** | 1 | `qwen-image-21-edit` | 单图或多图指令编辑，八步 INT8，首图决定画幅 |
| **MOSS Image & 双采** | 4 | `moss-base` / `moss-sft` / `moss-sft-4step` / `krea2-moss-dual` | MOSS Base (BF16)、MOSS SFT (INT8)、T4 四步蒸馏、Krea2 Turbo + MOSS 双采 |
| **MOSS Civitai 风格** | 6 | `moss-civitai-3415950` / `3426609` / `3430983` / `3433283` / `3436193` / `3441491` | Oblivion CGI、3D Character Render、2.5D/3D、Blender 3D V2 等公开风格 |
| **Anima / Illustrious** | 6 | `anima-base` / `pack-anima-seedvr2` / `pack-illustrious-seedvr2` / `hsr-style-1852115` / `3066017` / `3069004` | 纯净 `anima-base` 基础 preset 与串联 SeedVR2 精修画风 |
| **MiniMax H3 视频全套** | 18 | `h3-l4` / `h3-fl2va-keyframes-*` (5) / `h3-fl2va-continue-*` (4) / `h3-studio-*-mystic-v5*` (6) / `h3-full-mystic-v5-*` (2) | 路线 A 关键帧、T4 短片、L4 推荐、路线 B 尾段续写、Ref2V，提供 BF16/INT8 与 8 步 Turbo/20 步高画质 |

</details>

<details>
<summary>🗂️ Google Drive 14 类模型标准目录结构（DrawingStudio/models/）</summary>

`backend/drive.py` 标准目录涵盖：`checkpoints/`、`loras/`、`vae/`、`embeddings/`、`controlnet/`、`upscale_models/`、`diffusion_models/`、`text_encoders/`、`clip/`、`clip_vision/`、`seedvr2/`、`latent_upscale_models/`、`vfi_models/` 与 `llm/`：

| Drive 子目录 | 核心权重示例 | 公开来源 |
| :--- | :--- | :--- |
| `diffusion_models/` | `moss_image_base_bf16.safetensors` / `moss_image_sft_int8_convrot.safetensors` / `krea2_turbo_fp8.safetensors` / `anima-base-v1.0.safetensors` | OpenMOSS / Comfy-Org / HF |
| `diffusion_models/` | `minimax_h3_fl2va_*` / `minimax_h3_ref2va_*`（BF16 / pruned INT8） | `Comfy-Org/MiniMax-H3` |
| `checkpoints/` | `wai_illustrious_sdxl_v17.safetensors` / `sd_xl_base_1.0.safetensors` | Civitai / HuggingFace |
| `text_encoders/` | `qwen3.5_9b_int8_convrot.safetensors` / `qwen3vl_32b_minimax_h3_nvfp4_awq.safetensors` / `qwen3vl_4b_fp8_scaled.safetensors` | HuggingFace |
| `vae/` | `flux2-vae.safetensors` / `qwen_image_vae.safetensors` / `minimax_h3_*_vae_*` | HuggingFace |
| `loras/` | `pi_h3_1_5_2step_dwd_adapter_int8_convrot.safetensors` | [Lakonik/pi-H3](https://huggingface.co/Lakonik/pi-H3/tree/dc5e89e06d898f014f705e6b1108fa5b25f3b396) |
| `loras/` | `minimax_h3_*_turbo_8step_*`、Civitai MOSS / Anima / Illustrious 系列 LoRA | `lightx2v` / Civitai |
| `seedvr2/` | `seedvr2_ema_7b_sharp_*` / `seedvr2_ema_3b_*` / `ema_vae_fp16.safetensors` | `numz` / `AInVFX` |
| `latent_upscale_models/` | `minimax_h3_latent_upscaler_3d_conv_v1_fp16.safetensors` | HuggingFace |
| `vfi_models/` | `rife49.pth` | `Fannovel16/ComfyUI-Frame-Interpolation` |
| `llm/` | `Qwen4-35B-A3B-*.ninfer` / `Qwen4-Engram-IQ4_NL.ninfer` / `Qwen3.5-*.gguf` / `Qwen3.8-*.gguf` | `SPK1337` / `Gabt123` / `HiggsQi` / `huihui-ai` |

</details>

<details>
<summary>⚙️ 传输内存管控、安全控制与开发测试命令</summary>

- **有界流式下载缓冲**：服务端 `server` 模式通过双阶段环形流队列 + **默认 `8 MiB`（`DEFAULT_UPLOAD_CHUNK_BYTES = 8 * 1024 * 1024`，可通过 `DRAWING_DOWNLOAD_CHUNK_MB` 调整）** 分块传输至 Drive，极低内存与堆碎片占用；URL 校验兼容 Proxy / TUN Fake-IP（`198.18.0.0/15`）同时阻断私网回环与重绑定攻击。
- **鉴权与会话持久化**：除 `/api/health`、`/api/auth/status`、`/api/auth/login` 与 OAuth 回调外，全站 `/api/*`、`/v1/*`、`/comfy/*` 受异步 `scrypt` 认证与持久化 SQLite Session / 可吊销 `ds-...` Key 保护，失败限流触发 HTTP `429 Retry-After`。
- **大请求与流式稳态保护**：LLM 代理超过 4 KB 自动启用 `zlib` 压缩、超过 1.5 MB 自动通过分片写入远端临时文件突破 Jupyter WS 帧限制；长上下文 Prefill 期间每 15s 自动输出 `: keep-alive` SSE 心跳。
- **完整交接文档**：数据库索引、全量接口路由与备份恢复参见 [HANDOVER.md](./HANDOVER.md)。

```bash
# 前端单元测试 & 构建
node --test web/src/*.test.js
cd web && npm ci && npm run build

# 后端单元测试
python3 -m unittest discover -s backend -t . -p "test_*.py" -v
```

</details>

---

## 友情链接 & 开源协议

- **[LINUX DO](https://linux.do/)** — 真诚、友善、团结、专业的新理想型技术社区
- **[ComfyUI](https://github.com/comfyanonymous/ComfyUI)** — 模块化扩散模型节点推理引擎
- **[OpenMOSS](https://github.com/OpenMOSS)** — MOSS Image 开源图像生成生态

本仓库是 [TizenryA/drawing-studio-release](https://github.com/TizenryA/drawing-studio-release) 的衍生版本，改为自行部署和管理。原项目的安装包、Android APK 与在线演示请前往上游获取。

本项目基于 **[GNU Affero General Public License v3.0 (AGPL-3.0)](./LICENSE)** 开源发布。任何衍生版本或基于修改版向第三方提供网络服务（Web / SaaS / API）时，均须按 AGPL-3.0 条款公开对应完整源代码，详情参阅 [LICENSE](./LICENSE)。
