// SeedVR2 official model catalog, presets, normalization helpers, and Chinese field documentation.
// Model filenames are verified against upstream numz/ComfyUI-SeedVR2_VideoUpscaler src/utils/model_registry.py.

export const SEEDVR2_DEFAULT_DIT = 'seedvr2_ema_3b_fp8_e4m3fn.safetensors';
export const SEEDVR2_DEFAULT_VAE = 'ema_vae_fp16.safetensors';

export const SEEDVR2_DIT_MODELS = [
  {
    filename: 'seedvr2_ema_7b_sharp_fp16.safetensors',
    label: '7B Sharp 满血 FP16',
    shortLabel: '7B Sharp FP16',
    size: '7B',
    precision: 'FP16',
    variant: 'sharp',
    approxGb: 14.4,
    vramHint: 'G4 96G / H100 / A100',
    repo: 'numz/SeedVR2_comfyUI',
    url: 'https://huggingface.co/numz/SeedVR2_comfyUI/resolve/main/seedvr2_ema_7b_sharp_fp16.safetensors',
    notes: '满血高清首选：发丝、织物、二次元 CG 线稿锐度拉满',
  },
  {
    filename: 'seedvr2_ema_7b_sharp_fp8_e4m3fn_mixed_block35_fp16.safetensors',
    label: '7B Sharp FP8 混合 (Block35 FP16)',
    shortLabel: '7B Sharp FP8 混合',
    size: '7B',
    precision: 'FP8 Mixed',
    variant: 'sharp',
    approxGb: 7.8,
    vramHint: '24GB+（L4 / A100 / G4）',
    repo: 'AInVFX/SeedVR2_comfyUI',
    url: 'https://huggingface.co/AInVFX/SeedVR2_comfyUI/resolve/main/seedvr2_ema_7b_sharp_fp8_e4m3fn_mixed_block35_fp16.safetensors',
    notes: '保留关键层 FP16 锐度，显存占用相比全量 FP16 减半',
  },
  {
    filename: 'seedvr2_ema_7b_fp16.safetensors',
    label: '7B 标准 FP16',
    shortLabel: '7B 标准 FP16',
    size: '7B',
    precision: 'FP16',
    variant: 'standard',
    approxGb: 14.4,
    vramHint: 'G4 96G / H100 / A100',
    repo: 'numz/SeedVR2_comfyUI',
    url: 'https://huggingface.co/numz/SeedVR2_comfyUI/resolve/main/seedvr2_ema_7b_fp16.safetensors',
    notes: '过渡更自然柔和，适合写实人像与电影胶片质感',
  },
  {
    filename: 'seedvr2_ema_7b_fp8_e4m3fn_mixed_block35_fp16.safetensors',
    label: '7B 标准 FP8 混合 (Block35 FP16)',
    shortLabel: '7B 标准 FP8 混合',
    size: '7B',
    precision: 'FP8 Mixed',
    variant: 'standard',
    approxGb: 7.8,
    vramHint: '24GB+（L4 / A100 / G4）',
    repo: 'AInVFX/SeedVR2_comfyUI',
    url: 'https://huggingface.co/AInVFX/SeedVR2_comfyUI/resolve/main/seedvr2_ema_7b_fp8_e4m3fn_mixed_block35_fp16.safetensors',
    notes: '7B 标准版混合量化，自然质感且更省显存',
  },
  {
    filename: 'seedvr2_ema_3b_fp16.safetensors',
    label: '3B 原精 FP16',
    shortLabel: '3B FP16',
    size: '3B',
    precision: 'FP16',
    variant: 'standard',
    approxGb: 6.4,
    vramHint: '16GB~24GB GPU',
    repo: 'numz/SeedVR2_comfyUI',
    url: 'https://huggingface.co/numz/SeedVR2_comfyUI/resolve/main/seedvr2_ema_3b_fp16.safetensors',
    notes: '3B 原精权重，细节较 FP8 更干净，推理速度比 7B 快约 2 倍',
  },
  {
    filename: 'seedvr2_ema_3b_fp8_e4m3fn.safetensors',
    label: '3B FP8 轻量',
    shortLabel: '3B FP8',
    size: '3B',
    precision: 'FP8',
    variant: 'standard',
    approxGb: 3.4,
    vramHint: 'T4 16G / L4 24G / 通用',
    repo: 'numz/SeedVR2_comfyUI',
    url: 'https://huggingface.co/numz/SeedVR2_comfyUI/resolve/main/seedvr2_ema_3b_fp8_e4m3fn.safetensors',
    notes: '默认快速稳定款，显存占用最低、出图极快',
  },
];

export const SEEDVR2_COLOR_OPTIONS = [
  ['wavelet', 'Wavelet 小波保细节（发丝/CG线稿推荐）'],
  ['lab', 'LAB 色彩对齐（通透均衡推荐）'],
  ['wavelet_adaptive', 'Wavelet 自适应饱和度'],
  ['hsv', 'HSV 色相饱和度匹配'],
  ['adain', 'AdaIN 统计风格对齐'],
  ['none', '关闭色彩校正（保留模型原色）'],
];

export const SEEDVR2_ATTENTION_OPTIONS = [
  ['sdpa', 'SDPA（PyTorch 内置 · 最稳定推荐）'],
  ['flash_attn_2', 'FlashAttention 2（Ampere+ 加速）'],
  ['flash_attn_3', 'FlashAttention 3（Hopper/H100）'],
  ['sageattn_2', 'SageAttention 2（需环境已装）'],
  ['sageattn_3', 'SageAttention 3（Blackwell 架构）'],
];

export const SEEDVR2_OFFLOAD_OPTIONS = [
  ['none', 'none · 全驻显存（最快 · 大显存满血）'],
  ['cpu', 'cpu · 卸载至内存（省显存 · BlockSwap 必需）'],
];

export const SEEDVR2_TILE_SIZE_OPTIONS = [384, 512, 768, 1024, 1536, 2048];
export const SEEDVR2_TILE_OVERLAP_OPTIONS = [64, 128, 256];
export const SEEDVR2_IMAGE_RESOLUTION_PRESETS = [1080, 1440, 2048, 2560, 3072];
export const SEEDVR2_VIDEO_RESOLUTION_PRESETS = [720, 1080, 1440, 2048];
export const SEEDVR2_MAX_RESOLUTION_OPTIONS = [
  [0, '0 · 不限制最长边'],
  [1920, '1920 px'],
  [2560, '2560 px'],
  [3072, '3072 px'],
  [4096, '4096 px（4K 上限推荐）'],
  [6144, '6144 px（6K 上限）'],
];
export const SEEDVR2_VIDEO_BATCH_OPTIONS = [
  [5, '5 帧（省显存）'],
  [9, '9 帧（均衡）'],
  [13, '13 帧（推荐稳态）'],
  [17, '17 帧（长段流畅）'],
  [21, '21 帧（G4/H100 满血）'],
  [33, '33 帧（超长段 · 仅大显存）'],
];

export const SEEDVR2_PRESETS = [
  {
    id: 'full_hd',
    icon: '🔥',
    name: '满血高清推荐',
    subtitle: 'G4/A100/H100 · 7B Sharp FP16',
    vramBadge: '建议 40GB+ 显存',
    sceneHint: '极细发丝与 CG 线稿质感，全驻显存无损精修',
    image: {
      dit_model: 'seedvr2_ema_7b_sharp_fp16.safetensors',
      seedvr2_vae: SEEDVR2_DEFAULT_VAE,
      resolution: 2560,
      max_resolution: 4096,
      color_correction: 'wavelet',
      input_noise_scale: 0.08,
      latent_noise_scale: 0.0,
      blocks_to_swap: 0,
      swap_io_components: false,
      offload_device: 'none',
      encode_tiled: false,
      encode_tile_size: 1536,
      encode_tile_overlap: 256,
      decode_tiled: false,
      decode_tile_size: 1536,
      decode_tile_overlap: 256,
      attention_mode: 'sdpa',
      uniform_batch_size: true,
      free_gpu_before_run: true,
    },
    video: {
      dit_model: 'seedvr2_ema_7b_sharp_fp16.safetensors',
      seedvr2_vae: SEEDVR2_DEFAULT_VAE,
      resolution: 1440,
      max_resolution: 4096,
      color_correction: 'wavelet',
      input_noise_scale: 0.08,
      latent_noise_scale: 0.0,
      blocks_to_swap: 0,
      swap_io_components: false,
      offload_device: 'none',
      encode_tiled: true,
      encode_tile_size: 1536,
      encode_tile_overlap: 256,
      decode_tiled: true,
      decode_tile_size: 1536,
      decode_tile_overlap: 256,
      attention_mode: 'sdpa',
      frame_batch_size: 21,
      temporal_overlap: 3,
      prepend_frames: 2,
      uniform_batch_size: true,
      video_crf: 12,
      free_gpu_before_run: true,
    },
  },
  {
    id: 'balanced',
    icon: '⚖️',
    name: '均衡高清推荐',
    subtitle: '3B FP8 · 快速稳定',
    vramBadge: '通用 24GB+ 显存',
    sceneHint: '兼顾出图速度与高频纹理，日常批量精修首选',
    image: {
      dit_model: 'seedvr2_ema_3b_fp8_e4m3fn.safetensors',
      seedvr2_vae: SEEDVR2_DEFAULT_VAE,
      resolution: 2048,
      max_resolution: 4096,
      color_correction: 'lab',
      input_noise_scale: 0.05,
      latent_noise_scale: 0.0,
      blocks_to_swap: 0,
      swap_io_components: false,
      offload_device: 'cpu',
      encode_tiled: true,
      encode_tile_size: 1024,
      encode_tile_overlap: 128,
      decode_tiled: true,
      decode_tile_size: 1024,
      decode_tile_overlap: 128,
      attention_mode: 'sdpa',
      uniform_batch_size: true,
      free_gpu_before_run: false,
    },
    video: {
      dit_model: 'seedvr2_ema_3b_fp8_e4m3fn.safetensors',
      seedvr2_vae: SEEDVR2_DEFAULT_VAE,
      resolution: 1080,
      max_resolution: 2560,
      color_correction: 'lab',
      input_noise_scale: 0.05,
      latent_noise_scale: 0.0,
      blocks_to_swap: 0,
      swap_io_components: false,
      offload_device: 'cpu',
      encode_tiled: true,
      encode_tile_size: 1024,
      encode_tile_overlap: 128,
      decode_tiled: true,
      decode_tile_size: 1024,
      decode_tile_overlap: 128,
      attention_mode: 'sdpa',
      frame_batch_size: 13,
      temporal_overlap: 3,
      prepend_frames: 0,
      uniform_batch_size: true,
      video_crf: 15,
      free_gpu_before_run: true,
    },
  },
  {
    id: 'low_vram',
    icon: '🛡️',
    name: '低显存省心模式',
    subtitle: 'L4 / T4 · 深度卸载',
    vramBadge: '16GB~24GB 保稳',
    sceneHint: 'BlockSwap 32 + CPU 卸载 + 768 分块，防爆显存',
    image: {
      dit_model: 'seedvr2_ema_3b_fp8_e4m3fn.safetensors',
      seedvr2_vae: SEEDVR2_DEFAULT_VAE,
      resolution: 1440,
      max_resolution: 3072,
      color_correction: 'lab',
      input_noise_scale: 0.0,
      latent_noise_scale: 0.0,
      blocks_to_swap: 32,
      swap_io_components: true,
      offload_device: 'cpu',
      encode_tiled: true,
      encode_tile_size: 768,
      encode_tile_overlap: 128,
      decode_tiled: true,
      decode_tile_size: 768,
      decode_tile_overlap: 128,
      attention_mode: 'sdpa',
      uniform_batch_size: true,
      free_gpu_before_run: true,
    },
    video: {
      dit_model: 'seedvr2_ema_3b_fp8_e4m3fn.safetensors',
      seedvr2_vae: SEEDVR2_DEFAULT_VAE,
      resolution: 720,
      max_resolution: 1920,
      color_correction: 'lab',
      input_noise_scale: 0.0,
      latent_noise_scale: 0.0,
      blocks_to_swap: 32,
      swap_io_components: true,
      offload_device: 'cpu',
      encode_tiled: true,
      encode_tile_size: 768,
      encode_tile_overlap: 128,
      decode_tiled: true,
      decode_tile_size: 768,
      decode_tile_overlap: 128,
      attention_mode: 'sdpa',
      frame_batch_size: 5,
      temporal_overlap: 3,
      prepend_frames: 0,
      uniform_batch_size: true,
      video_crf: 15,
      free_gpu_before_run: true,
    },
  },
];

export const SEEDVR2_FIELD_DOCS = {
  dit_model: {
    title: 'DiT 精修模型',
    what: '决定 SeedVR2 核心重建能力的主扩散 Transformer 模型权重（3B vs 7B、标准 vs Sharp 锐化、FP8 vs 满血 FP16）。',
    impact: '7B Sharp FP16 细节与线稿锐度最强但显存占用约 14.4 GB；7B FP8 混合保留关键层精度且显存减半；3B FP8 速度最快、显存占用仅 ~3.4 GB。',
    recommend: '二次元 CG / 精细发丝（G4/A100/H100）：7B Sharp FP16；写实人像：7B 标准 FP16；日常提速 / 低显存：3B FP8。',
  },
  resolution: {
    title: '目标短边分辨率（Resolution）',
    what: '指定精修后输出画面的最短边像素长度，长边会按原图比例自动等比放大（须为偶数）。',
    impact: '数值越高，纹理与线条越精细，但显存占用与推理时间呈平方级上升；过低会浪费大模型细节潜力。',
    recommend: '二次元 CG / 单图精修：2048~2560；写实单图：2048~3072；视频精修：1080（均衡）或 1440（满血 2K）。',
  },
  max_resolution: {
    title: '最长边上限（Max Resolution）',
    what: '限制输出任意一边的最大像素，防止超宽/超长比例（如 21:9 或长条漫画）按短边放大后爆显存。填 0 表示不限制。',
    impact: '触发上限时会等比回落整体尺寸以保住显存；设为 0 则完全按目标短边放大，超长图需留意显存。',
    recommend: '单图常规：4096（封顶 4K 最稳）；低显存卡：3072；视频精修：2560~4096。',
  },
  color_correction: {
    title: '色彩校正（Color Correction）',
    what: '在超分重建后把画面色调与动态范围对齐回原图，消除扩散重建可能带来的偏色或发灰。',
    impact: 'wavelet 通过小波频域对齐，最能保住高频细线与发丝反差；lab 感知色彩最自然稳定；none 可能出现轻微色彩偏移但反差更鲜明。',
    recommend: '二次元 CG / 极细发丝与线稿：wavelet；写实摄影 / 日常通用：lab；若原图饱和度偏差大可试 wavelet_adaptive。',
  },
  input_noise_scale: {
    title: '输入微调噪声（Input Noise Scale）',
    what: '在送入 VAE 编码前对输入画面注入极轻量可控噪声，打破原图压缩块/糊边，激发 SeedVR2 重绘更锐利的微纹理。',
    impact: '0.00 最忠实原图但偏平滑；调高到 0.05~0.10 可明显增强发丝、布料、高光锐度；超过 0.15 可能改变小脸五官或产生额外纹理。对显存无额外开销。',
    recommend: '二次元 CG 满血精修：0.08；日常稳妥增强：0.05；严格保原貌 / 小人脸视频：0.00~0.04。',
  },
  latent_noise_scale: {
    title: '潜空间噪声（Latent Noise Scale）',
    what: '在 DiT 潜空间阶段注入噪声，引导模型进行更大幅度的细节脑补与质感重构。',
    impact: '通常保持 0.00 最稳；调高（如 0.05~0.12）会增加材质颗粒感与重绘自由度，但过高易引起五官漂移或视频帧间闪烁。',
    recommend: '二次元 CG / 视频精修：0.00；极糊老图/低清写实补细节可微试 0.03~0.06。',
  },
  blocks_to_swap: {
    title: 'BlockSwap 卸载层数',
    what: '将指定数量的 DiT Transformer 层动态在 GPU 显存与系统内存之间流式交换，以时间换显存。',
    impact: '设 0 时全模型常驻显存、推理最快；调高（最高 32/36）可大幅降低峰值显存，但会因 PCIe 搬运明显变慢。大于 0 时须配合 offload_device=cpu。',
    recommend: 'G4 96G / H100 80G / A100 40G：0（满血全速）；L4 24G：16~24（7B）或 0~16（3B）；T4 16G：32。',
  },
  swap_io_components: {
    title: '卸载 I/O 组件（Swap I/O）',
    what: '连同 DiT 的输入/输出嵌入层与投影头一起卸载到内存，进一步压低峰值显存。',
    impact: '开启可再省约 1~2 GB 显存，但会增加每步切换延迟；大显存卡关闭即可。',
    recommend: 'G4/A100/H100：关闭；L4/T4 低显存保命或跑 7B：开启。',
  },
  offload_device: {
    title: '模型卸载设备（Offload Device）',
    what: '决定 DiT、VAE 与中间阶段闲置权重存放的位置。none 表示全程驻留 GPU 显存，cpu 表示闲置时卸回系统内存。',
    impact: 'none 省去 GPU↔CPU 拷贝，速度最快；cpu 可避免编码/DiT/解码三阶段同时占满显存，是 BlockSwap 生效的前提。',
    recommend: '满血大显存（G4/A100/H100）：none；均衡或低显存卡（L4/T4）：cpu。',
  },
  encode_tiled: {
    title: 'VAE 编码分块（Encode Tiled）',
    what: '开启后把高分辨率输入图切成重叠图块逐块做 VAE 编码，显著降低编码阶段显存峰值。',
    impact: '关闭可消除一切潜在接缝且速度更快（适合大显存单图）；开启可稳定处理 2K/4K 甚至长视频帧批次。',
    recommend: 'G4/H100 单图 ≤ 4K：关闭（满血）；视频精修或 ≤ 24G 显卡：开启。',
  },
  decode_tiled: {
    title: 'VAE 解码分块（Decode Tiled）',
    what: '开启后把潜空间结果分块解码回像素图（解码阶段通常是整个流程显存峰值最高的一步）。',
    impact: '关闭最快且零拼缝，但 4K 单图或长批视频极耗显存；开启并配合大 Tile（1024~1536）几乎肉眼无痕且极稳。',
    recommend: 'G4/H100 单图 ≤ 4K：关闭（或 1536/256 大块）；视频精修 / 24G 以下显卡：开启。',
  },
  tile_size: {
    title: '分块尺寸（Tile Size）',
    what: '每个 VAE 分块的宽高像素大小（须为 32 的倍数），仅在对应分块开关打开时生效。',
    impact: '块越大，切分越少、速度越快、色调越一致，但单块显存更高；块越小（如 512/768）越省显存但耗时更长。',
    recommend: '大显存可选 1536~2048，日常推荐 1024。T4 精修 1080p 视频可用 384 分块和 64 像素重叠。',
  },
  tile_overlap: {
    title: '分块重叠像素（Tile Overlap）',
    what: '相邻分块之间相互重叠并羽化融合的像素宽度（须为 32 的倍数且小于分块尺寸）。',
    impact: '调高（128~256）可彻底消除块边界接缝与亮度台阶，代价是少量额外计算；过低（如 32~64）可能在纯色背景出现隐约网格线。',
    recommend: '满血大块（1536）：256；日常 1024 / 768 分块：128；极速测试：64。',
  },
  attention_mode: {
    title: '注意力计算后端（Attention Mode）',
    what: '选择 DiT Transformer 内部注意力矩阵的底层 CUDA 计算内核。',
    impact: 'sdpa 为 PyTorch 原生内置，全卡兼容最稳定；flash_attn_2/3 与 sageattn_2/3 在已安装对应编译轮子的环境里可提速 15%~35%，未安装时会自动报错或回落。',
    recommend: '默认强烈推荐 sdpa（稳如老狗）；仅在确认 Colab 环境已装对应内核时再切 flash_attn_2 / sageattn_2。',
  },
  frame_batch_size: {
    title: '视频时序批帧数（Batch Size · 4n+1）',
    what: '单次送入 SeedVR2 联合建模的视频帧数，底层 3D VAE 严格要求满足 4n+1（如 5 / 9 / 13 / 17 / 21 / 33）。',
    impact: '批帧越大，画面时序越稳、闪烁越少、整体吞吐也更快，但显存占用近似线性增长；批帧小则显存压力极低。',
    recommend: 'G4 96G / H100：21（或 33）；A100 40G / 均衡：13（或 9）；L4 24G / T4：5。',
  },
  temporal_overlap: {
    title: '批次重叠帧（Temporal Overlap）',
    what: '相邻视频批次之间重叠推理并平滑混合的帧数（须严格小于时序批帧数）。',
    impact: '调高（2~4 帧）可显著消除批次交界处的跳变、闪色与抖动；过高会增加重复计算耗时。',
    recommend: '满血 / 均衡 / 低显存视频精修统一推荐 3 帧（极短片段或 5 帧批可设 2~3 帧）。',
  },
  prepend_frames: {
    title: '前置缓冲帧（Prepend Frames）',
    what: '推理前自动把开头若干帧倒序拼在最前面作为预热缓冲，生成完毕后自动裁掉，不改变最终时长。',
    impact: '设为 2~4 可有效修复视频第 1~3 帧偶尔出现的模糊、闪暗或构图抖动；设为 0 最省时间。',
    recommend: '满血视频推荐 2~4 帧；日常快速精修可设 0 帧。',
  },
  uniform_batch_size: {
    title: '尾批均匀补齐（Uniform Batch Size）',
    what: '当视频最后一段剩余帧数不足一个完整批次时，自动补齐到相同批大小再推理（输出时裁回原帧数）。',
    impact: '开启可避免视频结尾几帧画质突变或色调不一致，仅增加极少量尾段耗时；关闭略省几秒但尾帧稳定性稍弱。',
    recommend: '视频精修强烈建议保持开启；单图模式无影响。',
  },
  video_crf: {
    title: '视频导出画质（H.264 CRF）',
    what: '控制最终导出 MP4 文件的 H.264 压缩质量因子（0~30，数值越小画质越高、体积越大）。',
    impact: 'CRF 12 近乎无损母版级，保留全部超分微纹理；CRF 15 肉眼无损且体积适中；CRF 22 体积很小但可能压糊细发丝。',
    recommend: '满血母版归档：CRF 12；日常高清推荐：CRF 15；社交分享小体积：CRF 18。',
  },
};

export function isHighVramRuntime(runtime) {
  const gpu = String(runtime?.actual_gpu || runtime?.gpu || '').toUpperCase();
  if (/G4|RTX\s*PRO\s*6000|A100|H100|H200|B200/.test(gpu)) return true;
  const totalBytes = Number(runtime?.memory_total || 0);
  return Number.isFinite(totalBytes) && totalBytes >= 38 * 1024 ** 3;
}

export function snapEven(val, min = 128, max = 8192, fallback = 2048, allowZero = false) {
  if (val === '' || val == null) return fallback;
  const n = Number(val);
  if (!Number.isFinite(n)) return fallback;
  const rounded = Math.round(n);
  if (allowZero && rounded <= 0) return 0;
  const clamped = Math.max(min, Math.min(max, rounded));
  return clamped % 2 === 0 ? clamped : clamped + (clamped < max ? 1 : -1);
}

export function snapFrameBatchSize(val, fallback = 5) {
  if (val === '' || val == null) return fallback;
  const n = Number(val);
  if (!Number.isFinite(n)) return fallback;
  const clamped = Math.max(1, Math.min(65, Math.round(n)));
  const k = Math.max(0, Math.min(16, Math.round((clamped - 1) / 4)));
  return 4 * k + 1;
}

export function getSeedVR2Preset(presetId, mode = 'image') {
  const found = SEEDVR2_PRESETS.find(p => p.id === presetId) || SEEDVR2_PRESETS[1];
  const branch = mode === 'video' ? found.video : found.image;
  return { ...branch, seedvr2_preset: found.id };
}

export function defaultSeedVR2Config(mode = 'image', runtime = null) {
  return getSeedVR2Preset(isHighVramRuntime(runtime) ? 'full_hd' : 'balanced', mode);
}

export function normalizeSeedVR2Config(raw = {}, mode = 'image') {
  const isVideo = mode === 'video';
  const base = getSeedVR2Preset('balanced', mode);
  const src = {
    ...(raw?.seedvr2 && typeof raw.seedvr2 === 'object' ? raw.seedvr2 : {}),
  };
  const pick = (key, fallback) => {
    if (src[key] !== undefined && src[key] !== '') return src[key];
    if (raw?.[key] !== undefined && raw?.[key] !== '') return raw[key];
    return fallback;
  };

  const blocks = Math.max(0, Math.min(36, Math.round(Number(pick('blocks_to_swap', base.blocks_to_swap)) || 0)));
  const swapIo = Boolean(pick('swap_io_components', base.swap_io_components));
  let offload = String(pick('offload_device', base.offload_device) || 'cpu');
  if (offload === 'none' && (blocks > 0 || swapIo)) offload = 'cpu';

  const encodeTileSize = Number(pick('encode_tile_size', base.encode_tile_size)) || 1024;
  const decodeTileSize = Number(pick('decode_tile_size', base.decode_tile_size)) || 1024;
  const sharedOverlap = pick('tile_overlap', undefined);
  const encodeTileOverlap = Math.min(
    encodeTileSize - 32,
    Math.max(0, Number(pick('encode_tile_overlap', sharedOverlap ?? base.encode_tile_overlap)) || 0),
  );
  const decodeTileOverlap = Math.min(
    decodeTileSize - 32,
    Math.max(0, Number(pick('decode_tile_overlap', sharedOverlap ?? base.decode_tile_overlap)) || 0),
  );

  const out = {
    dit_model: String(pick('dit_model', base.dit_model) || SEEDVR2_DEFAULT_DIT),
    seedvr2_vae: String(pick('seedvr2_vae', base.seedvr2_vae) || SEEDVR2_DEFAULT_VAE),
    resolution: snapEven(pick('resolution', base.resolution), 128, isVideo ? 4096 : 8192, base.resolution),
    max_resolution: snapEven(pick('max_resolution', base.max_resolution), 128, 8192, base.max_resolution, true),
    color_correction: String(pick('color_correction', base.color_correction) || 'lab'),
    input_noise_scale: Math.max(0, Math.min(1, Number(pick('input_noise_scale', base.input_noise_scale)) || 0)),
    latent_noise_scale: Math.max(0, Math.min(1, Number(pick('latent_noise_scale', base.latent_noise_scale)) || 0)),
    blocks_to_swap: blocks,
    swap_io_components: swapIo,
    offload_device: offload,
    encode_tiled: Boolean(pick('encode_tiled', base.encode_tiled)),
    encode_tile_size: encodeTileSize,
    encode_tile_overlap: encodeTileOverlap,
    decode_tiled: Boolean(pick('decode_tiled', base.decode_tiled)),
    decode_tile_size: decodeTileSize,
    decode_tile_overlap: decodeTileOverlap,
    attention_mode: String(pick('attention_mode', base.attention_mode) || 'sdpa'),
    uniform_batch_size: Boolean(pick('uniform_batch_size', true)),
    free_gpu_before_run: Boolean(pick('free_gpu_before_run', isVideo ? true : base.free_gpu_before_run)),
  };

  if (isVideo) {
    const fbs = snapFrameBatchSize(pick('frame_batch_size', pick('batch_size', base.frame_batch_size)), base.frame_batch_size);
    const maxOverlap = Math.max(0, Math.min(16, fbs - 1));
    const ov = Math.max(0, Math.min(maxOverlap, Math.round(Number(pick('temporal_overlap', base.temporal_overlap)) || 0)));
    const prepend = Math.max(0, Math.min(32, Math.round(Number(pick('prepend_frames', base.prepend_frames)) || 0)));
    const crfRaw = Number(pick('video_crf', base.video_crf));
    const videoCrf = Number.isFinite(crfRaw) ? Math.max(0, Math.min(30, Math.round(crfRaw))) : 15;
    out.frame_batch_size = fbs;
    out.temporal_overlap = ov;
    out.prepend_frames = prepend;
    out.video_crf = videoCrf;
  }

  return out;
}

const COMPARE_KEYS_IMAGE = [
  'dit_model',
  'resolution',
  'max_resolution',
  'color_correction',
  'input_noise_scale',
  'latent_noise_scale',
  'blocks_to_swap',
  'swap_io_components',
  'offload_device',
  'encode_tiled',
  'decode_tiled',
  'attention_mode',
];

const COMPARE_KEYS_VIDEO = [
  ...COMPARE_KEYS_IMAGE,
  'frame_batch_size',
  'temporal_overlap',
  'prepend_frames',
  'uniform_batch_size',
];

export function detectSeedVR2Preset(config, mode = 'image') {
  const norm = normalizeSeedVR2Config(config, mode);
  const keys = mode === 'video' ? COMPARE_KEYS_VIDEO : COMPARE_KEYS_IMAGE;
  for (const preset of SEEDVR2_PRESETS) {
    const target = mode === 'video' ? preset.video : preset.image;
    const matched = keys.every(k => {
      if (typeof target[k] === 'number') {
        return Math.abs(Number(norm[k]) - Number(target[k])) < 1e-4;
      }
      return norm[k] === target[k];
    });
    if (matched) {
      if (norm.encode_tiled && (norm.encode_tile_size !== target.encode_tile_size || norm.encode_tile_overlap !== target.encode_tile_overlap)) {
        continue;
      }
      if (norm.decode_tiled && (norm.decode_tile_size !== target.decode_tile_size || norm.decode_tile_overlap !== target.decode_tile_overlap)) {
        continue;
      }
      return preset.id;
    }
  }
  return 'custom';
}

export function shortSeedVR2ModelName(filename) {
  const found = SEEDVR2_DIT_MODELS.find(m => m.filename === filename);
  if (found) return found.shortLabel;
  return String(filename || SEEDVR2_DEFAULT_DIT)
    .replace(/^seedvr2_ema_/i, '')
    .replace(/\.(safetensors|gguf|ckpt|pt|pth)$/i, '')
    .replace(/_/g, ' ');
}

export function summarizeSeedVR2Config(config, mode = 'image') {
  const norm = normalizeSeedVR2Config(config, mode);
  const presetId = detectSeedVR2Preset(norm, mode);
  const presetObj = SEEDVR2_PRESETS.find(p => p.id === presetId);
  const parts = [];
  if (presetObj) parts.push(`${presetObj.icon} ${presetObj.name}`);
  parts.push(shortSeedVR2ModelName(norm.dit_model));
  parts.push(`短边 ${norm.resolution}${mode === 'video' ? 'p' : 'px'}`);
  if (mode === 'video') parts.push(`Batch ${norm.frame_batch_size}`);
  parts.push(norm.color_correction.toUpperCase());
  return parts.join(' · ');
}

export function buildSeedVR2SubmitFields(config, mode = 'image') {
  const norm = normalizeSeedVR2Config(config, mode);
  const presetId = detectSeedVR2Preset(norm, mode);
  return {
    ...norm,
    seedvr2_preset: presetId,
    seedvr2: { ...norm, seedvr2_preset: presetId },
  };
}
