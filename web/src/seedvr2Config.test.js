import test from 'node:test';
import assert from 'node:assert/strict';
import fs from 'node:fs';
import {
  SEEDVR2_DIT_MODELS,
  SEEDVR2_PRESETS,
  SEEDVR2_FIELD_DOCS,
  SEEDVR2_COLOR_OPTIONS,
  SEEDVR2_ATTENTION_OPTIONS,
  SEEDVR2_TILE_SIZE_OPTIONS,
  SEEDVR2_MAX_RESOLUTION_OPTIONS,
  isHighVramRuntime,
  snapEven,
  snapFrameBatchSize,
  getSeedVR2Preset,
  defaultSeedVR2Config,
  normalizeSeedVR2Config,
  detectSeedVR2Preset,
  summarizeSeedVR2Config,
  buildSeedVR2SubmitFields,
  shortSeedVR2ModelName,
} from './seedvr2Config.js';

test('official SeedVR2 model list uses verified ComfyUI filenames and repos', () => {
  const filenames = SEEDVR2_DIT_MODELS.map(m => m.filename);
  assert.ok(filenames.includes('seedvr2_ema_7b_sharp_fp16.safetensors'));
  assert.ok(filenames.includes('seedvr2_ema_7b_sharp_fp8_e4m3fn_mixed_block35_fp16.safetensors'));
  assert.ok(filenames.includes('seedvr2_ema_3b_fp16.safetensors'));
  assert.ok(filenames.includes('seedvr2_ema_3b_fp8_e4m3fn.safetensors'));
  for (const m of SEEDVR2_DIT_MODELS) {
    assert.ok(m.url.startsWith('https://huggingface.co/'));
    assert.ok(['numz/SeedVR2_comfyUI', 'AInVFX/SeedVR2_comfyUI'].includes(m.repo));
  }
});

test('all three one-click presets configure full_hd, balanced, and low_vram cleanly for image and video', () => {
  assert.deepEqual(SEEDVR2_PRESETS.map(p => p.id), ['full_hd', 'balanced', 'low_vram']);

  const fullImg = getSeedVR2Preset('full_hd', 'image');
  assert.equal(fullImg.dit_model, 'seedvr2_ema_7b_sharp_fp16.safetensors');
  assert.equal(fullImg.blocks_to_swap, 0);
  assert.equal(fullImg.offload_device, 'none');
  assert.equal(fullImg.encode_tiled, false);
  assert.equal(fullImg.decode_tiled, false);
  assert.equal(fullImg.resolution, 2560);
  assert.equal(fullImg.max_resolution, 4096);
  assert.equal(fullImg.input_noise_scale, 0.08);
  assert.equal(fullImg.latent_noise_scale, 0);
  assert.equal(fullImg.color_correction, 'wavelet');
  assert.equal(detectSeedVR2Preset(fullImg, 'image'), 'full_hd');

  const balImg = getSeedVR2Preset('balanced', 'image');
  assert.equal(balImg.dit_model, 'seedvr2_ema_3b_fp8_e4m3fn.safetensors');
  assert.equal(balImg.resolution, 2048);
  assert.equal(balImg.max_resolution, 4096);
  assert.equal(balImg.color_correction, 'lab');
  assert.equal(balImg.input_noise_scale, 0.05);
  assert.equal(balImg.encode_tiled, true);
  assert.equal(balImg.decode_tiled, true);
  assert.equal(balImg.encode_tile_size, 1024);
  assert.equal(balImg.encode_tile_overlap, 128);
  assert.equal(detectSeedVR2Preset(balImg, 'image'), 'balanced');

  const lowImg = getSeedVR2Preset('low_vram', 'image');
  assert.equal(lowImg.dit_model, 'seedvr2_ema_3b_fp8_e4m3fn.safetensors');
  assert.equal(lowImg.blocks_to_swap, 32);
  assert.equal(lowImg.offload_device, 'cpu');
  assert.equal(lowImg.resolution, 1440);
  assert.equal(lowImg.encode_tile_size, 768);
  assert.equal(lowImg.decode_tile_size, 768);
  assert.equal(detectSeedVR2Preset(lowImg, 'image'), 'low_vram');

  // Video presets fill valid 4n+1 batch sizes (21 / 13 / 5) and temporal_overlap=3
  for (const [id, expectedBatch] of [['full_hd', 21], ['balanced', 13], ['low_vram', 5]]) {
    const vid = getSeedVR2Preset(id, 'video');
    assert.equal(vid.frame_batch_size, expectedBatch);
    assert.equal((vid.frame_batch_size - 1) % 4, 0);
    assert.equal(vid.temporal_overlap, 3);
    assert.ok(vid.temporal_overlap < vid.frame_batch_size);
    assert.equal(detectSeedVR2Preset(vid, 'video'), id);
  }

  // Tweaking any field turns detection into 'custom'
  assert.equal(detectSeedVR2Preset({ ...fullImg, input_noise_scale: 0.12 }, 'image'), 'custom');
});

test('standalone T4 video refinement accepts the tested small tiles without changing the preset', () => {
  assert.ok(SEEDVR2_TILE_SIZE_OPTIONS.includes(384));
  assert.ok(SEEDVR2_MAX_RESOLUTION_OPTIONS.some(([v]) => v === 1920));
  const low = getSeedVR2Preset('low_vram', 'video');
  const settings = { ...low, resolution: 1080, max_resolution: 1920, temporal_overlap: 1,
    encode_tile_size: 384, decode_tile_size: 384, encode_tile_overlap: 64, decode_tile_overlap: 64 };
  const fields = buildSeedVR2SubmitFields(settings, 'video');
  assert.deepEqual(fields.seedvr2, { ...settings, seedvr2_preset: 'custom' });
  assert.equal(low.encode_tile_size, 768);
  assert.equal(low.resolution, 720);
});

test('normalization snaps even resolution, aligns 4n+1 batch size, and guards BlockSwap offload', () => {
  assert.equal(snapEven(2559, 128, 8192, 2048), 2560);
  assert.equal(snapEven(0, 128, 8192, 0, true), 0);
  assert.equal(snapFrameBatchSize(1), 1);
  assert.equal(snapFrameBatchSize(4), 5);
  assert.equal(snapFrameBatchSize(20), 21);
  assert.equal(snapFrameBatchSize(33), 33);

  const guarded = normalizeSeedVR2Config({
    blocks_to_swap: 16,
    offload_device: 'none',
    frame_batch_size: 4,
    temporal_overlap: 9,
  }, 'video');
  assert.equal(guarded.offload_device, 'cpu');
  assert.equal(guarded.frame_batch_size, 5);
  assert.equal(guarded.temporal_overlap, 4);

  assert.equal(isHighVramRuntime({ actual_gpu: 'NVIDIA G4 (96 GB)' }), true);
  assert.equal(isHighVramRuntime({ gpu: 'L4', memory_total: 24 * 1024 ** 3 }), false);
  assert.equal(defaultSeedVR2Config('image', { gpu: 'G4' }).dit_model, 'seedvr2_ema_7b_sharp_fp16.safetensors');
  assert.equal(defaultSeedVR2Config('image', { gpu: 'L4' }).dit_model, 'seedvr2_ema_3b_fp8_e4m3fn.safetensors');

  const payload = buildSeedVR2SubmitFields(getSeedVR2Preset('full_hd', 'image'), 'image');
  assert.equal(payload.seedvr2.dit_model, 'seedvr2_ema_7b_sharp_fp16.safetensors');
  assert.equal(payload.seedvr2_preset, 'full_hd');
  assert.ok(summarizeSeedVR2Config(payload, 'image').includes('7B Sharp FP16'));
  assert.equal(shortSeedVR2ModelName('seedvr2_ema_7b_sharp_fp16.safetensors'), '7B Sharp FP16');
});

test('all adjustable SeedVR2 controls have complete Chinese documentation and HelpTip uses a portal', () => {
  const requiredDocs = [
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
    'tile_size',
    'tile_overlap',
    'attention_mode',
    'frame_batch_size',
    'temporal_overlap',
    'prepend_frames',
    'uniform_batch_size',
    'video_crf',
  ];
  for (const key of requiredDocs) {
    const doc = SEEDVR2_FIELD_DOCS[key];
    assert.ok(doc, `missing doc for ${key}`);
    assert.ok(doc.title && doc.what && doc.impact && doc.recommend, `incomplete doc for ${key}`);
  }
  assert.equal(SEEDVR2_COLOR_OPTIONS.length, 6);
  assert.ok(SEEDVR2_ATTENTION_OPTIONS.some(([v]) => v === 'sdpa'));
  assert.ok(SEEDVR2_ATTENTION_OPTIONS.some(([v]) => v === 'flash_attn_2'));
  assert.ok(SEEDVR2_ATTENTION_OPTIONS.some(([v]) => v === 'sageattn_2'));

  const helpTipSrc = fs.readFileSync(new URL('./components/HelpTip.jsx', import.meta.url), 'utf8');
  assert.ok(helpTipSrc.includes('createPortal'), 'HelpTip should portal into document.body to avoid modal clipping');
});
