import { defaultParams, QWEN_EDIT_WORKFLOW } from './defaultParams.js';
import { h3Mode, H3_VIDEO_NODES, H3_T4_WORKFLOW, h3FixedPresets, h3ExportModels, h3ExportSize, h3FixedClip, videoDurations } from './h3Video.js';
import { shortSeedVR2ModelName } from './seedvr2Config.js';

export const validTasks = tasks =>
  tasks
    .filter(t => t.status !== 'completed' || t.results?.length)
    .sort((a, b) =>
      String(b.updated_at || b.finished_at || b.created_at || '').localeCompare(
        String(a.updated_at || a.finished_at || a.created_at || ''),
      ),
    );

const TERMINAL_TASK_STATUSES = new Set(['completed', 'failed', 'cancelled', 'interrupted', 'error']);

export const isRawTaskActive = t => !!t && !TERMINAL_TASK_STATUSES.has(t.status);

export function normalizeTasksResponse(payload, fallbackPage = 1, fallbackLimit = 20) {
  if (Array.isArray(payload)) {
    const total = payload.length;
    const limit = Math.max(1, Number(fallbackLimit) || 20);
    const totalPages = Math.max(1, Math.ceil(total / limit));
    const page = Math.min(totalPages, Math.max(1, Number(fallbackPage) || 1));
    return {
      items: payload,
      activeItems: payload.filter(isRawTaskActive),
      total,
      page,
      limit,
      totalPages,
      hasMore: page < totalPages,
      stats: null,
      models: null,
    };
  }
  const items = Array.isArray(payload?.items) ? payload.items : [];
  const activeItems = Array.isArray(payload?.active_items) ? payload.active_items : [];
  const limit = Math.max(1, Number(payload?.limit ?? fallbackLimit) || 20);
  const total = Math.max(items.length, Number(payload?.total ?? items.length) || 0);
  const totalPages = Math.max(1, Number(payload?.total_pages ?? payload?.totalPages ?? Math.ceil(total / limit)) || 1);
  const page = Math.min(totalPages, Math.max(1, Number(payload?.page ?? fallbackPage) || 1));
  return {
    items,
    activeItems,
    total,
    page,
    limit,
    totalPages,
    hasMore: Boolean(payload?.has_more ?? payload?.hasMore ?? page < totalPages),
    stats: payload?.stats || null,
    models: Array.isArray(payload?.models) ? payload.models : null,
  };
}

export function upsertTaskList(existing = [], incoming, maxItems = 40) {
  const additions = Array.isArray(incoming) ? incoming : incoming ? [incoming] : [];
  const byId = new Map();
  for (const item of existing || []) {
    if (item?.id) byId.set(item.id, item);
  }
  for (const item of additions) {
    if (!item?.id) continue;
    const prev = byId.get(item.id);
    byId.set(item.id, prev ? { ...prev, ...item } : item);
  }
  const sorted = Array.from(byId.values()).sort((a, b) => {
    const actDiff = Number(isRawTaskActive(b)) - Number(isRawTaskActive(a));
    if (actDiff !== 0) return actDiff;
    return String(b?.updated_at || b?.finished_at || b?.created_at || '').localeCompare(
      String(a?.updated_at || a?.finished_at || a?.created_at || ''),
    );
  });
  const active = sorted.filter(isRawTaskActive);
  const inactive = sorted.filter(t => !isRawTaskActive(t));
  const keepInactive = Math.max(0, maxItems - active.length);
  return [...active, ...inactive.slice(0, keepInactive)];
}

export function workflowParams(w, models) {
  const graph = w.workflow || {};
  const preset = h3FixedPresets.get(w.id);
  const out = {
    ...defaultParams,
    loras: [],
    upscale: { enabled: false, mode: 'off' },
    workflow: w.id,
    workflow_id: w.id,
    mode: w.mode || 'custom',
  };
  const resolve = v =>
    models.find(m => [m.id, m.name, m.filename, m.comfy_name].includes(v))?.id || v;

  for (const [path, target] of Object.entries(w.mapping || {})) {
    const t = Array.isArray(target) ? target[0] : target;
    const [node, input] = typeof t === 'string' ? t.split('.') : [t.node, t.input];
    const value = graph[node]?.inputs?.[input];
    if (value === undefined || Array.isArray(value)) continue;
    const keys = path.split('.');
    let obj = out;
    for (const k of keys.slice(0, -1)) obj = obj[k] ??= {};
    obj[keys.at(-1)] = value;
  }

  for (const [nodeId, node] of Object.entries(graph)) {
    const i = node.inputs || {};
    if (['CheckpointLoaderSimple', 'UNETLoader'].includes(node.class_type)) {
      out.model = resolve(i.ckpt_name || i.unet_name);
    }
    if (node.class_type === 'VAELoader') out.vae = resolve(i.vae_name);
    if (node.class_type === 'ModelSamplingAuraFlow' && out.shift === undefined && typeof i.shift === 'number') {
      out.shift = i.shift;
    }
    if (w.id !== 'moss-sft-4step' && !preset && ['LoraLoader', 'LoraLoaderModelOnly'].includes(node.class_type)) {
      out.loras.push({
        node_id: nodeId,
        id: resolve(i.lora_name),
        name: i.lora_name,
        strength: i.strength_model ?? i.strength ?? 0.8,
        strength_model: i.strength_model ?? 0.8,
        strength_clip: i.strength_clip ?? 0.8,
      });
    }
  }

  if (w.id === QWEN_EDIT_WORKFLOW) {
    Object.assign(out, { ref_images: [], steps: 8, cfg: 1, sampler: 'euler', scheduler: 'manual', denoise: 1 });
  }
  if (w.id === 'moss-sft-4step') {
    Object.assign(out, { steps: 4, cfg: 1, sampler: 'euler', scheduler: 'manual', denoise: 1, negative_prompt: '' });
  }
  const mode = h3Mode(w);
  if (mode) {
    const i = Object.values(graph).find(n => H3_VIDEO_NODES.includes(n.class_type)).inputs;
    if (mode === 'ref') {
      out.ref_images = Object.entries(i)
        .filter(([key]) => /^ref_images\.ref_image_\d+$/.test(key))
        .sort(([a], [b]) => Number(a.split('_').pop()) - Number(b.split('_').pop()))
        .map(([, link]) => graph[link?.[0]]?.inputs?.image)
        .filter(v => v && !/^__.*__$/.test(v));
    } else if (mode === 'keyframes') {
      out.keyframes = [];
      out.keyframe_frames = undefined;
      const firstImg = graph[i.first_frame?.[0]]?.inputs?.image;
      const lastImg = graph[i.last_frame?.[0]]?.inputs?.image;
      for (const v of [firstImg, lastImg]) {
        if (v && !/^__.*__$/.test(v) && !['first_frame.png', 'last_frame.png'].includes(v)) {
          out.keyframes.push(v);
        }
      }
    } else if (mode === 'continue') {
      out.keyframes = [];
      out.keyframe_frames = undefined;
      const lv = Object.values(graph).find(n => n.class_type === 'LoadVideo');
      const src = lv?.inputs?.file;
      out.source_video = src && src !== 'source_clip.mp4' ? src : '';
      out.source_video_id = '';
      const batch = Object.values(graph).find(
        n => n.class_type === 'ImageFromBatch' && graph[n.inputs?.image?.[0]]?.class_type === 'GetVideoComponents',
      );
      out.continue_frames = batch?.inputs?.length ?? 5;
    }
    out.width = i.width;
    out.height = i.height;
    out.length = 5 + 17 * Math.max(0, Math.ceil(((i.length ?? 124) - 5) / 17 - 1e-9));
    out.fps = 24;
    out.actual_duration_seconds = out.length / 24;
    out.duration_seconds =
      videoDurations.find(s => 5 + 17 * Math.max(0, Math.ceil((s * 24 - 5) / 17)) === out.length) ??
      out.actual_duration_seconds;
    const sampler = Object.values(graph).find(
      n => ['KSampler', 'KSamplerAdvanced', 'BasicScheduler'].includes(n.class_type) && n.inputs?.steps != null,
    );
    out.steps = sampler?.inputs.steps ?? 8;
    if (preset) {
      delete out.duration_seconds;
      Object.assign(out, h3FixedClip(out, preset.frames[0]), { steps: preset.steps, cfg: 1, sampler: 'euler', scheduler: 'manual', denoise: 1 });
    }
  }
  out.n = out.batch_size ?? 1;
  return out;
}

export const cleanModelName = name =>
  String(name || '')
    .replace(/\.(safetensors|ckpt|pt|pth|bin|gguf|onnx)$/i, '')
    .replace(/_/g, ' ');

export const taskModel = (t, models) =>
  models.find(m => m.id === t.params?.model)?.name ||
  t.params?.model ||
  t.required_models?.find(m => ['checkpoints', 'checkpoint', 'diffusion_models', 'seedvr2'].includes(m.kind))?.name ||
  '模型未记录';

export function isVideoTask(task) {
  if (!task || typeof task !== 'object') return false;
  if (task.media_kind === 'video') return true;
  const first = task.results?.[0];
  if (first && typeof first === 'object') {
    if (first.media_type === 'video') return true;
    if (/\.(mp4|webm|mov|mkv)$/i.test(first.filename || '')) return true;
  }
  const p = task.params || {};
  const wf = String(p.workflow_id || p.workflow || '').toLowerCase();
  if (p.mode === 'video_seedvr2' || wf === 'video-seedvr2' || wf.startsWith('h3-') || wf.includes('video')) {
    return true;
  }
  if (p.duration_seconds != null || (p.length != null && Number(p.fps) === 24)) return true;
  const promptNodes = Object.values(task.submitted_prompt || task.prompt || {});
  if (
    promptNodes.some(n =>
      ['MiniMaxH3ReferenceToVideo', 'MiniMaxH3ImageToVideo', 'CreateVideo', 'SaveVideo', 'VHS_VideoCombine'].includes(
        n?.class_type,
      ),
    )
  ) {
    return true;
  }
  return false;
}

export function taskTypeBadge(task) {
  const p = task?.params || {};
  const wf = String(p.workflow_id || p.workflow || '').toLowerCase();
  if (p.mode === 'video_seedvr2' || wf === 'video-seedvr2') {
    return { kind: 'video_refine', label: '视频精修', unit: '段', tone: 'info' };
  }
  if (isVideoTask(task)) {
    return { kind: 'video', label: '视频生成', unit: '段', tone: 'info' };
  }
  if (p.mode === 'seedvr2' || wf === 'seedvr2' || p.mode === 'supir' || p.mode === 'upscale') {
    return { kind: 'image_refine', label: '图像精修', unit: '张', tone: 'warn' };
  }
  if (wf === QWEN_EDIT_WORKFLOW) return { kind: 'img2img', label: '指令编辑', unit: '张', tone: 'info' };
  if (p.mode === 'inpaint') return { kind: 'inpaint', label: '局部修复', unit: '张', tone: 'muted' };
  if (p.mode === 'img2img') return { kind: 'img2img', label: '图生图', unit: '张', tone: 'muted' };
  if (p.mode === 'hires') return { kind: 'hires', label: '高清重绘', unit: '张', tone: 'muted' };
  return { kind: 'image', label: '图片生成', unit: '张', tone: 'muted' };
}

export function taskTitle(task, workflows = [], models = []) {
  const p = task?.params || {};
  const wfId = p.workflow_id || p.workflow;
  const wf = workflows.find(w => w.id === wfId);
  const badge = taskTypeBadge(task);
  if (badge.kind === 'video_refine') {
    const res = p.resolution ? `→ ${p.resolution}p` : '';
    const src = String(p.source_video || '').split('/').pop();
    return `SeedVR2 视频精修 ${res}${src ? ` · ${src.slice(0, 18)}` : ''}`.trim();
  }
  const rawPrompt = String(p.prompt || '').replace(/\s+/g, ' ').trim();
  if (rawPrompt) {
    return rawPrompt.length > 44 ? rawPrompt.slice(0, 44) + '…' : rawPrompt;
  }
  if (wf?.name) return wf.name;
  return cleanModelName(taskModel(task, models)) || task?.id?.slice(0, 8) || '未命名任务';
}

export function formatDuration(seconds) {
  if (seconds == null || !Number.isFinite(Number(seconds)) || Number(seconds) < 0) return '—';
  const total = Math.round(Number(seconds));
  if (total < 60) return `${total} 秒`;
  const h = Math.floor(total / 3600);
  const m = Math.floor((total % 3600) / 60);
  const s = total % 60;
  if (h > 0) return `${h}小时 ${String(m).padStart(2, '0')}分`;
  return `${m}分 ${String(s).padStart(2, '0')}秒`;
}

export const elapsedSeconds = (t, nowMs = null) => {
  const direct = Number(t?.total_seconds);
  if (Number.isFinite(direct) && direct >= 0) return direct;
  const a = Date.parse(t?.started_at);
  const b = t?.finished_at ? Date.parse(t.finished_at) : nowMs;
  if (Number.isFinite(a) && Number.isFinite(b)) return Math.max(0, (b - a) / 1000);
  return null;
};

export const elapsed = t => {
  const sec = elapsedSeconds(t);
  return sec != null ? formatDuration(sec) : '耗时未记录';
};

export function formatCu(value) {
  if (value == null || value === '' || !Number.isFinite(Number(value))) return '—';
  const num = Number(value);
  if (Math.abs(num) >= 100) return `${num.toFixed(1)} CU`;
  if (Math.abs(num) >= 10) return `${num.toFixed(2)} CU`;
  return `${num.toFixed(3).replace(/0$/, '')} CU`;
}

export function taskCostDisplay(task, runtime = null) {
  const actual = Number(task?.cu_actual_delta);
  const estimated = Number(task?.cu_estimated);
  const rate = Number(task?.cu_rate_hourly ?? runtime?.quota?.consumption_rate);
  if (Number.isFinite(actual) && actual > 0) {
    return { cu: actual, isActual: true, label: formatCu(actual), detail: '账户余额实扣' };
  }
  if (Number.isFinite(estimated) && estimated > 0) {
    return { cu: estimated, isActual: false, label: `≈ ${formatCu(estimated)}`, detail: Number.isFinite(rate) ? `按 ${rate.toFixed(2)} CU/h 折算` : '按运行费率估算' };
  }
  if (Number.isFinite(rate) && rate > 0) {
    const sec = elapsedSeconds(task);
    if (sec != null && sec > 0) {
      const calc = (sec / 3600) * rate;
      return { cu: calc, isActual: false, label: `≈ ${formatCu(calc)}`, detail: `实时按 ${rate.toFixed(2)} CU/h 估算` };
    }
    return { cu: null, isActual: false, label: `${rate.toFixed(2)} CU/h`, detail: '当前机器耗电速率' };
  }
  return { cu: null, isActual: false, label: '—', detail: '未采集额度数据' };
}

export function taskSpecLine(task) {
  const p = task?.params || {};
  const badge = taskTypeBadge(task);
  const count = Number(p.n ?? p.batch_size ?? 1) || 1;
  const first = task?.results?.[0];
  const parts = [];
  if (badge.kind === 'video_refine') {
    if (p.dit_model) parts.push(shortSeedVR2ModelName(p.dit_model));
    if (first?.width && first?.height) parts.push(`${first.width}×${first.height}`);
    else if (p.resolution) parts.push(`→ ${p.resolution}p`);
    if (first?.duration) parts.push(`${Number(first.duration).toFixed(1)}s`);
    if (p.video_crf != null) parts.push(`CRF ${p.video_crf}`);
    if (p.color_correction) parts.push(p.color_correction.toUpperCase());
    parts.push(`${count} ${badge.unit}视频`);
    return parts.join(' · ');
  }
  if (badge.kind === 'image_refine' && (p.mode === 'seedvr2' || (p.workflow_id || p.workflow) === 'seedvr2')) {
    if (p.dit_model) parts.push(shortSeedVR2ModelName(p.dit_model));
    if (first?.width && first?.height) parts.push(`${first.width}×${first.height}`);
    else if (p.resolution) parts.push(`→ ${p.resolution}px`);
    if (p.color_correction) parts.push(p.color_correction.toUpperCase());
    if (Number(p.input_noise_scale) > 0) parts.push(`噪声 ${p.input_noise_scale}`);
    parts.push(`${count} ${badge.unit}`);
    return parts.join(' · ');
  }
  if (badge.kind === 'video') {
    const [width, height] = h3ExportSize(p);
    const w = first?.width || width;
    const h = first?.height || height;
    if (w && h) parts.push(`${w}×${h}`);
    const dur = first?.duration ?? p.actual_duration_seconds ?? p.duration_seconds;
    if (p.h3_output_frames) parts.push(`${p.h3_output_frames} 帧`);
    if (dur) parts.push(`${Number(dur).toFixed(p.h3_output_frames ? 2 : 1)}s`);
    const fps = p.output_fps && p.output_fps !== 'off' ? p.output_fps : (p.fps || 24);
    parts.push(`${fps}fps`);
    if (Array.isArray(p.keyframes) && p.keyframes.length) parts.push(`${p.keyframes.length} 关键帧`);
    else if (Array.isArray(p.ref_images) && p.ref_images.length) parts.push(`${p.ref_images.length} 参考图`);
    if (p.video_crf != null) parts.push(`CRF ${p.video_crf}`);
    parts.push(`${count} ${badge.unit}视频`);
    return parts.join(' · ');
  }
  const w = first?.width || p.width;
  const h = first?.height || p.height;
  if (w && h) parts.push(`${w}×${h}`);
  if (p.steps != null) parts.push(`${p.steps} 步`);
  if (p.upscale?.enabled) parts.push(`${p.upscale.mode === 'ai' ? 'AI 精修' : `${p.upscale.scale || 2}×超分`}`);
  parts.push(`${count} ${badge.unit}`);
  return parts.join(' · ');
}

export function h3VariantMeta(w) {
  if (!w) return null;
  const id = String(w.id || '').toLowerCase();
  const name = String(w.name || '');
  const nameLower = name.toLowerCase();
  const mode = h3Mode(w);
  if (!mode && !id.startsWith('h3-')) return null;

  let route = 'ref';
  if (mode === 'keyframes' || id.includes('keyframes')) route = 'keyframes';
  else if (mode === 'continue' || id.includes('continue')) route = 'continue';
  else if (id.endsWith('-text') || name.includes('文生视频')) route = 'text';
  else if (mode === 'ref') route = 'ref';

  const nodes = Object.values(w.workflow || {});
  const unetNames = nodes
    .filter(n => ['UNETLoader', 'CheckpointLoaderSimple'].includes(n?.class_type))
    .map(n => String(n?.inputs?.unet_name || n?.inputs?.ckpt_name || '').toLowerCase());
  let precision = 'bf16';
  if (unetNames.some(u => u.includes('int8'))) precision = 'int8';
  else if (unetNames.some(u => u.includes('bf16'))) precision = 'bf16';
  else if (id.includes('int8') || nameLower.includes('int8')) precision = 'int8';

  const hasLatentUpscaler = nodes.some(n => String(n?.class_type || '').toLowerCase().includes('latentupscale'));
  let tier = 'fast8';
  if (h3FixedPresets.has(id)) tier = h3FixedPresets.get(id).tier;
  else if (id.includes('refine8') || name.includes('潜空间精修') || hasLatentUpscaler) tier = 'refine8';
  else if (id.includes('hq20') || name.includes('20步')) tier = 'hq20';

  return { route, precision, tier, isStudio: id.startsWith('h3-studio-') };
}

export function findH3Workflow(workflows = [], { route = 'keyframes', precision = 'int8', tier = 'fast8', currentId = '' } = {}) {
  const preferFull = String(currentId || '').startsWith('h3-full-');
  const candidates = (workflows || [])
    .map(w => ({ w, h3: h3VariantMeta(w) }))
    .filter(x => x.h3 && x.h3.route === route);
  if (!candidates.length) return null;

  const score = x =>
    (x.h3.precision === precision ? 100 : 0) +
    (x.h3.tier === tier ? 50 : x.h3.tier === 'fast8' ? 10 : 0) -
    (preferFull ? (x.h3.isStudio ? 1 : 0) : (x.h3.isStudio ? 0 : 1));
  candidates.sort((a, b) => score(b) - score(a));
  return candidates[0].w;
}

export function getH3Availability(workflows = [], route = 'keyframes', precision = 'int8') {
  const routes = new Set();
  const precisions = new Set();
  const tiers = new Set();
  const allTiersForRoute = new Set();
  for (const w of workflows || []) {
    const h3 = h3VariantMeta(w);
    if (!h3) continue;
    routes.add(h3.route);
    if (h3.route === route) {
      precisions.add(h3.precision);
      allTiersForRoute.add(h3.tier);
      if (h3.precision === precision) tiers.add(h3.tier);
    }
  }
  return {
    routes,
    precisions,
    allTiersForRoute,
    tiers: tiers.size ? tiers : allTiersForRoute,
  };
}

export function classifyWorkflow(w) {
  const id = String(w?.id || '').toLowerCase();
  const h3 = h3VariantMeta(w);
  if (h3) {
    const badges = [];
    if (h3.route === 'keyframes') badges.push('路线A·多关键帧');
    else if (h3.route === 'continue') badges.push('路线B·尾段续写');
    else if (h3.route === 'text') badges.push('文生视频');
    else badges.push('参考图 Ref2V');
    badges.push(h3.precision === 'bf16' ? 'BF16' : 'INT8');
    badges.push(h3FixedPresets.get(id)?.label || (h3.tier === 'hq20' ? '20步高质' : h3.tier === 'refine8' ? '8步+1.2×精修' : '8步Turbo'));
    return {
      category: 'video',
      categoryLabel: '视频 H3',
      route: h3.route === 'text' ? 'ref' : h3.route,
      h3Meta: h3,
      badges,
    };
  }
  if (w?.mode === 'video_seedvr2' || id === 'video-seedvr2' || id === 'seedvr2' || id === 'supir' || id === 'esrgan') {
    return {
      category: 'refine',
      categoryLabel: 'AI 精修',
      route: w?.mode || id,
      badges: [w?.mode === 'video_seedvr2' ? '视频精修' : '图像精修'],
    };
  }
  if (id === QWEN_EDIT_WORKFLOW) {
    return { category: 'custom', categoryLabel: 'Qwen Image 2.1', route: 'edit', badges: ['指令编辑', 'Turbo', 'INT8'] };
  }
  const graphText = JSON.stringify(w?.workflow || {}).toLowerCase();
  if (id.includes('moss') || graphText.includes('moss_image')) {
    const isSft = graphText.includes('moss_image_sft') || (id.includes('moss') && id.includes('sft'));
    const isBase = !isSft && (graphText.includes('moss_image_base') || id === 'moss-base' || id.startsWith('moss-') || id.includes('krea2-moss'));
    const badges = [];
    if (id.includes('krea2') || graphText.includes('krea2')) badges.push('Krea2双采');
    if (isSft) {
      badges.push('MOSS SFT', 'INT8');
    } else if (isBase) {
      badges.push('MOSS Base', 'BF16');
    }
    if (!badges.length) badges.push('MOSS Image');
    return { category: 'moss', categoryLabel: 'MOSS', route: 'moss', mossVariant: isSft ? 'sft' : isBase ? 'base' : null, badges };
  }
  if (id.includes('anima') || graphText.includes('anima')) {
    const badges = ['Anima'];
    if (id.includes('seedvr2') || graphText.includes('seedvr2')) badges.push('SeedVR2');
    return {
      category: 'custom',
      categoryLabel: '特色组合',
      route: w?.mode || 'custom',
      badges,
    };
  }
  if (w?.builtin || id.startsWith('sdxl-') || id.startsWith('pack-')) {
    return {
      category: w?.builtin ? 'sdxl' : 'custom',
      categoryLabel: w?.builtin ? 'SDXL 内置' : '特色组合',
      route: w?.mode || 'txt2img',
      badges: [w?.builtin ? '内置' : '自定义'],
    };
  }
  return { category: 'custom', categoryLabel: '自定义', route: w?.mode || 'custom', badges: ['自定义'] };
}

export function workflowQuickSpec(w) {
  if (!w?.workflow) return '';
  if (w.id === H3_T4_WORKFLOW) return '30 / 60 帧 · 24 fps · 1080p / 4K';
  if (h3FixedPresets.get(w.id)?.gpu === 'L4') return '5–15 秒 · 24 fps · 原尺寸 / 1080p / 4K';
  if (w.id === QWEN_EDIT_WORKFLOW) return '8步 · 1–10 张输入 · 按原图比例编辑';
  if (w.id === 'moss-sft-4step') return '4步 · FP16 · CFG 1 · Euler · 仅正向词';
  const meta = classifyWorkflow(w);
  if (!['moss', 'custom'].includes(meta.category)) return '';
  const nodes = Object.values(w.workflow);
  const aura = nodes.find(n => n?.class_type === 'ModelSamplingAuraFlow')?.inputs;
  const sampler = nodes.filter(n => n?.class_type === 'KSampler').at(-1)?.inputs;
  if (!sampler) return '';
  const latent = nodes.find(n => ['EmptyFlux2LatentImage', 'EmptySD3LatentImage', 'EmptyLatentImage'].includes(n?.class_type))?.inputs;
  const parts = [];
  if (aura?.shift != null) parts.push(`Shift ${aura.shift}`);
  if (sampler.steps != null) parts.push(`${sampler.steps}步`);
  if (sampler.cfg != null) parts.push(`CFG ${sampler.cfg}`);
  if (sampler.sampler_name && sampler.scheduler) parts.push(`${sampler.sampler_name}/${sampler.scheduler}`);
  if (latent?.width && latent?.height) parts.push(`${latent.width}×${latent.height}`);
  return parts.join(' · ');
}

export function workflowSupportsLora(w) {
  if (w?.id === QWEN_EDIT_WORKFLOW || w?.id === 'moss-sft-4step' || h3FixedPresets.has(w?.id)) return false;
  if (!w?.workflow) return true;
  return Object.values(w.workflow).some(n =>
    ['LoraLoader', 'LoraLoaderModelOnly', 'ModelSamplingAuraFlow', 'ModelSamplingSD3', 'UNETLoader', 'CheckpointLoaderSimple'].includes(
      n?.class_type,
    ),
  );
}

const isCatalogModelReady = m => {
  if (!m) return false;
  const st = ['completed', 'failed', 'cancelled', 'interrupted', 'error'].includes(m.status)
    ? m.status
    : (m.stage || m.status);
  return st === 'ready';
};

export function inspectWorkflowModels(w, models = []) {
  const refs = new Map();
  if (h3FixedPresets.get(w?.id)?.resolution) {
    for (const [name] of h3ExportModels({ h3_output_resolution: 1080 })) refs.set(name, 'aux');
  }
  for (const n of Object.values(w?.workflow || {})) {
    const i = n?.inputs || {};
    const cls = String(n?.class_type || '');
    const fields = [
      ['ckpt_name', 'base'],
      ['unet_name', 'base'],
      ['lora_name', 'lora'],
      ['adapter_name', 'lora'],
      ['clip_name', 'aux'],
      ['clip_name1', 'aux'],
      ['clip_name2', 'aux'],
      ['clip_name3', 'aux'],
      ['vae_name', 'aux'],
      ['model_name', 'aux'],
    ];
    if (cls.startsWith('SeedVR2')) {
      fields.push(['model', cls.includes('VAE') ? 'aux' : 'base']);
    }
    for (const [k, role] of fields) {
      if (typeof i[k] === 'string' && i[k] && !refs.has(i[k])) {
        refs.set(i[k], role);
      }
    }
  }
  if (!refs.size) return null;

  let ready = 0;
  let baseTotal = 0;
  let baseReady = 0;
  let loraTotal = 0;
  let loraReady = 0;
  let auxTotal = 0;
  let auxReady = 0;
  for (const [ref, role] of refs.entries()) {
    const matched = (models || []).find(x => [x.id, x.name, x.filename, x.comfy_name].includes(ref));
    const ok = isCatalogModelReady(matched);
    if (ok) ready++;
    if (role === 'base') {
      baseTotal++;
      if (ok) baseReady++;
    } else if (role === 'lora') {
      loraTotal++;
      if (ok) loraReady++;
    } else {
      auxTotal++;
      if (ok) auxReady++;
    }
  }

  const total = refs.size;
  const baseMissing = baseTotal - baseReady;
  const loraMissing = loraTotal - loraReady;
  const auxMissing = auxTotal - auxReady;
  const missingTotal = total - ready;
  const allReady = missingTotal === 0;

  let summaryLabel;
  let tone;
  if (allReady) {
    summaryLabel = `全部就绪 (${ready}/${total})`;
    tone = 'ok';
  } else if (baseTotal > 0 && baseMissing === 0) {
    const missingParts = [];
    if (loraMissing > 0) missingParts.push(`缺 ${loraMissing} LoRA`);
    if (auxMissing > 0) missingParts.push(`缺 ${auxMissing} 组件`);
    summaryLabel = missingParts.length ? `底模就绪 · ${missingParts.join(' / ')}` : `底模就绪 (${ready}/${total})`;
    tone = 'info';
  } else if (baseMissing > 0) {
    const parts = [baseTotal > 1 ? `缺 ${baseMissing} 底模` : '缺底模'];
    if (loraMissing > 0) parts.push(`缺 ${loraMissing} LoRA`);
    if (auxMissing > 0) parts.push(`缺 ${auxMissing} 组件`);
    if (parts.length === 1 && ready > 0) parts.push(`其余就绪 (${ready}/${total})`);
    summaryLabel = parts.join(' · ');
    tone = 'warn';
  } else {
    summaryLabel = `GPU 模型 ${ready}/${total}`;
    tone = 'muted';
  }

  return {
    ready,
    total,
    allReady,
    baseTotal,
    baseReady,
    baseMissing,
    loraTotal,
    loraReady,
    loraMissing,
    auxTotal,
    auxReady,
    auxMissing,
    summaryLabel,
    tone,
  };
}

export function isWorkflowReadyForFilter(w, counts, models = []) {
  if (counts) return counts.allReady;
  const id = String(w?.id || '').toLowerCase();
  if (id === 'supir' || w?.requires_import) return false;
  if (['seedvr2', 'video-seedvr2'].includes(id)) {
    return (models || []).some(m => String(m.kind || '').toLowerCase() === 'seedvr2' && isCatalogModelReady(m));
  }
  if (id === 'esrgan') {
    return (models || []).some(m => ['upscale', 'upscale_models'].includes(m.kind) && isCatalogModelReady(m));
  }
  return (models || []).some(m => ['checkpoint', 'checkpoints'].includes(m.kind) && isCatalogModelReady(m));
}

function extractWorkflowShape(w) {
  const nodes = Object.values(w?.workflow || {});
  const baseModels = [];
  const loras = [];
  let hasSeedvr2 = false;
  let steps = null;
  for (const n of nodes) {
    const cls = String(n?.class_type || '');
    const i = n?.inputs || {};
    if (cls.startsWith('SeedVR2')) hasSeedvr2 = true;
    if (['UNETLoader', 'CheckpointLoaderSimple'].includes(cls)) {
      const ref = i.unet_name || i.ckpt_name;
      if (ref && !baseModels.includes(ref)) baseModels.push(ref);
    }
    if (['LoraLoader', 'LoraLoaderModelOnly'].includes(cls) && typeof i.lora_name === 'string' && i.lora_name) {
      loras.push({
        name: i.lora_name,
        strength: i.strength_model ?? i.strength ?? 0.8,
      });
    }
    if (['KSampler', 'KSamplerAdvanced', 'BasicScheduler'].includes(cls) && typeof i.steps === 'number') {
      steps = i.steps;
    }
  }
  return { baseModels, loras, hasSeedvr2, steps };
}

function buildChildDiffBadges(childShape, parentShape = null) {
  const badges = [];
  for (const l of childShape.loras) {
    badges.push(`+ LoRA: ${cleanModelName(l.name)} (${l.strength})`);
  }
  if (childShape.steps != null) {
    if (!parentShape) {
      badges.push(`${childShape.steps}步`);
    } else if (parentShape.steps != null && childShape.steps !== parentShape.steps) {
      badges.push(`${childShape.steps}步（底模 ${parentShape.steps}步）`);
    }
  }
  return badges;
}

export function groupWorkflowsByBase(rows = []) {
  const annotated = rows.map(row => ({
    ...row,
    shape: extractWorkflowShape(row.w),
  }));

  const buckets = new Map();
  for (const item of annotated) {
    const { w, meta, shape } = item;
    if (meta.category === 'video' || w.builtin || shape.hasSeedvr2 || shape.baseModels.length !== 1) {
      continue;
    }
    const key = `${meta.category}::${shape.baseModels[0].toLowerCase()}`;
    if (!buckets.has(key)) buckets.set(key, []);
    buckets.get(key).push(item);
  }

  const emittedBuckets = new Set();
  const entries = [];

  for (const item of annotated) {
    const { w, meta, shape } = item;
    if (meta.category === 'video' || w.builtin || shape.hasSeedvr2 || shape.baseModels.length !== 1) {
      entries.push({ type: 'single', row: item });
      continue;
    }
    const key = `${meta.category}::${shape.baseModels[0].toLowerCase()}`;
    const members = buckets.get(key) || [];
    if (members.length < 2) {
      entries.push({ type: 'single', row: item });
      continue;
    }
    if (emittedBuckets.has(key)) continue;
    emittedBuckets.add(key);

    const parent = members.find(m => m.shape.loras.length === 0) || null;
    if (parent) {
      const children = members
        .filter(m => m.w.id !== parent.w.id)
        .map(child => ({
          ...child,
          diffBadges: buildChildDiffBadges(child.shape, parent.shape),
        }));
      entries.push({
        type: 'group',
        key,
        baseModel: shape.baseModels[0],
        parent,
        children,
      });
    } else {
      entries.push({
        type: 'virtual-group',
        key,
        baseModel: shape.baseModels[0],
        baseLabel: cleanModelName(shape.baseModels[0]),
        categoryLabel: meta.categoryLabel,
        children: members.map(child => ({
          ...child,
          diffBadges: buildChildDiffBadges(child.shape, null),
        })),
      });
    }
  }

  return entries;
}

export function formatRetainedSyncProgress(item, isModel = false) {
  if (!item || typeof item !== 'object') return null;
  const stage = String(item.stage || item.status || '').toLowerCase();
  if (!['failed', 'cancelled', 'error'].includes(stage)) return null;
  const downloaded = Number(item.downloaded_bytes);
  if (!Number.isFinite(downloaded) || downloaded <= 0) return null;
  const rawTotal = Number(item.total_bytes);
  const total = Number.isFinite(rawTotal) && rawTotal > 0 ? rawTotal : null;
  const rawProg = Number(item.download_progress);
  const percent =
    total != null
      ? Math.min(100, (downloaded / total) * 100)
      : Number.isFinite(rawProg) && rawProg >= 0
        ? Math.min(100, rawProg * 100)
        : null;
  const gb = bytes => (bytes / 1073741824).toFixed(2);
  const bytesText = total != null ? `${gb(downloaded)} / ${gb(total)} GB` : `${gb(downloaded)} GB`;
  const name = item.model_name || item.filename || (isModel ? item.name : '') || '';
  const summary = `断点已保留${!isModel && name ? ` · ${name}` : ''} · ${bytesText}${percent != null ? ` · ${Math.round(percent)}%` : ''} · 重试将自动续传`;
  return { name, downloaded, total, bytesText, percent, summary };
}

const SYNCING_MODEL_STAGES = new Set(['queued_sync', 'downloading', 'verifying', 'syncing']);

export function collectMissingWorkflowModels(selectedWorkflow, params = {}, models = []) {
  const specs = [];
  const seenRefs = new Set();
  const pushSpec = (ref, role) => {
    if (typeof ref !== 'string') return;
    const clean = ref.trim();
    if (!clean || seenRefs.has(clean)) return;
    seenRefs.add(clean);
    specs.push({ ref: clean, role });
  };

  if (selectedWorkflow?.workflow) {
    const paramLoras = Array.isArray(params?.loras) ? params.loras : [];
    if (h3Mode(selectedWorkflow)) {
      for (const [name, role] of h3ExportModels(params)) pushSpec(name, role);
    }

    for (const [nodeId, n] of Object.entries(selectedWorkflow.workflow)) {
      const i = n?.inputs || {};
      const cls = String(n?.class_type || '');
      const fields = [
        ['unet_name', '底模'],
        ['ckpt_name', '底模'],
        ['clip_name', 'CLIP'],
        ['clip_name1', 'CLIP'],
        ['clip_name2', 'CLIP2'],
        ['clip_name3', 'CLIP3'],
        ['vae_name', 'VAE'],
        ['lora_name', 'LoRA'],
        ['adapter_name', '适配器'],
        ['model_name', cls.includes('Latent') ? 'Latent放大' : '超分'],
      ];
      if (cls.startsWith('SeedVR2')) {
        fields.push(['model', cls.includes('VAE') ? 'SeedVR2 VAE' : 'SeedVR2 DiT']);
      }
      for (const [k, role] of fields) {
        const mappedVae = selectedWorkflow.mapping?.video_vae === `${nodeId}.${k}` && params.video_vae;
        pushSpec(mappedVae || i[k], role);
      }
    }
    for (const l of paramLoras) {
      if (l && l.enabled !== false) {
        pushSpec(l.id || l.name, 'LoRA');
      }
    }
  } else {
    const wfId = params?.workflow || params?.workflow_id || '';
    const isSeedvr2 =
      params?.mode === 'seedvr2' ||
      params?.mode === 'video_seedvr2' ||
      ['seedvr2', 'video-seedvr2'].includes(wfId);
    if (isSeedvr2) {
      pushSpec(params?.dit_model, 'SeedVR2 DiT');
      pushSpec(params?.vae_model, 'SeedVR2 VAE');
    } else {
      pushSpec(params?.model, '底模');
      pushSpec(params?.vae, 'VAE');
      pushSpec(params?.controlnet, 'ControlNet');
      for (const l of Array.isArray(params?.loras) ? params.loras : []) {
        if (l && l.enabled !== false) {
          pushSpec(l.id || l.name, 'LoRA');
        }
      }
    }
  }

  const up = params?.upscale;
  if (up?.enabled) {
    if (up.mode === 'fast') {
      pushSpec(up.model, '超分');
    } else if (up.mode === 'ai') {
      pushSpec(up.seedvr2?.dit_model || up.dit_model, 'SeedVR2 DiT');
      pushSpec(up.seedvr2?.vae_model || up.vae_model, 'SeedVR2 VAE');
    }
  }

  const missingSynced = [];
  const unindexed = [];
  const seenIds = new Set();
  const seenUnindexed = new Set();
  let readyCount = 0;

  for (const { ref, role } of specs) {
    const matched = (models || []).find(m => [m.id, m.name, m.filename, m.comfy_name].includes(ref));
    if (!matched) {
      if (!seenUnindexed.has(ref)) {
        seenUnindexed.add(ref);
        unindexed.push({ filename: ref, name: cleanModelName(ref), role });
      }
      continue;
    }
    const stage = ['completed', 'failed', 'cancelled', 'interrupted', 'error'].includes(matched.status)
      ? matched.status
      : (matched.stage || matched.status || 'drive');
    if (stage === 'ready') {
      readyCount++;
      continue;
    }
    if (matched.id && !seenIds.has(matched.id)) {
      seenIds.add(matched.id);
      missingSynced.push({
        id: matched.id,
        name: cleanModelName(matched.name || matched.filename || ref),
        filename: matched.filename || ref,
        role,
        size: matched.size,
        stage,
        downloaded_bytes: matched.downloaded_bytes,
        total_bytes: matched.total_bytes,
        download_progress: matched.download_progress,
        isSyncing: SYNCING_MODEL_STAGES.has(stage),
      });
    }
  }

  return {
    missingSynced,
    unindexed,
    readyCount,
    totalCount: specs.length,
  };
}

export function sortModelsReadyFirst(models = [], getStage) {
  const resolveStage =
    typeof getStage === 'function'
      ? getStage
      : m =>
          ['completed', 'failed', 'cancelled', 'interrupted', 'error'].includes(m?.status)
            ? m.status
            : (m?.stage || m?.status || 'drive');
  const rank = m => {
    const stage = resolveStage(m);
    if (stage === 'ready') return 0;
    if (['downloading', 'verifying', 'syncing'].includes(stage)) return 1;
    if (stage === 'queued_sync') return 2;
    return 3;
  };
  return (Array.isArray(models) ? models : [])
    .map((item, idx) => ({ item, idx, rank: rank(item) }))
    .sort((a, b) => a.rank - b.rank || a.idx - b.idx)
    .map(entry => entry.item);
}
