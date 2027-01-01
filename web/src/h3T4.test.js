import test from 'node:test';
import assert from 'node:assert/strict';
import fast from '../../workflows/h3-fl2va-keyframes-t4-int8.json' with { type: 'json' };
import bf16 from '../../workflows/h3-fl2va-keyframes-8step-bf16.json' with { type: 'json' };
import base from '../../workflows/h3-fl2va-keyframes-8step-int8.json' with { type: 'json' };
import { h3ExportSize, h3ExportModels, h3NativeSize, h3FixedClip, t4VideoResolutions, videoPayload } from './h3Video.js';
import { workflowParams, collectMissingWorkflowModels, findH3Workflow, getH3Availability,
  taskSpecLine, workflowSupportsLora, h3VariantMeta } from './taskData.js';

test('the T4 tier is opt-in and bound to the INT8 keyframe graph', () => {
  const workflows = [fast, base, bf16];
  assert.equal(findH3Workflow(workflows).id, base.id);
  assert.equal(findH3Workflow(workflows, { tier: 't4' }).id, fast.id);
  assert.equal(h3VariantMeta(fast).tier, 't4');
  assert.equal(getH3Availability(workflows, 'keyframes', 'int8').tiers.has('t4'), true);
  assert.equal(getH3Availability(workflows, 'continue', 'int8').tiers.has('t4'), false);
  assert.equal(getH3Availability(workflows, 'keyframes', 'bf16').tiers.has('t4'), false);
  assert.equal(workflowSupportsLora(fast), false);
  const initial = workflowParams(fast, []);
  assert.deepEqual(initial.loras, []);
  assert.equal(initial.steps, 2);
  assert.equal(initial.cfg, 1);
  assert.equal(initial.scheduler, 'manual');
  assert.equal(initial.duration_seconds, undefined);
  const p = videoPayload(initial, fast);
  assert.equal(p.h3_output_frames, 30);
  assert.equal(p.length, 39);
  assert.equal(p.actual_duration_seconds, 1.25);
  assert.equal(p.output_fps, 24);
  assert.equal(p.frame_interp, 'off');
  assert.equal(p.image, undefined);
  assert.equal(p.last_image, undefined);
  assert.deepEqual(h3ExportSize(p), [1080, 1920]);
  assert.match(taskSpecLine({ params: p }), /1080×1920 · 30 帧 · 1\.25s · 24fps/);
});

test('switching to 60 frames preserves the last visible anchor, audio duration and rate', () => {
  const params = h3FixedClip({ ...workflowParams(base, []), frame_interp: 60, output_fps: 60,
    keyframes: ['a.png', 'b.png', 'c.png'], h3_output_resolution: 2160, h3_style: 'live_action' }, 60);
  const p = videoPayload(params, base);
  assert.equal(p.h3_output_frames, 60);
  assert.equal(p.length, 73);
  assert.equal(p.fps, 24);
  assert.equal(p.output_fps, 24);
  assert.equal(p.frame_interp, 'off');
  assert.equal(p.duration_seconds, undefined);
  assert.equal(p.actual_duration_seconds, 2.5);
  assert.deepEqual(p.keyframe_frames, [0, 30, 59]);
  assert.deepEqual(h3ExportSize(p), [2160, 3840]);
  assert.deepEqual(videoPayload(p, base), p);
  assert.deepEqual(h3ExportModels(p), [['realesr-general-x4v3.pth', '超分']]);
  const native = videoPayload({ ...p, h3_output_resolution: 0 }, base);
  assert.deepEqual(h3ExportModels(native), []);
  assert.equal(native.h3_style, undefined);
  assert.deepEqual(h3ExportSize(native), [544, 960]);
  for (const other of [{ workflow: {} }, { mode: 'video_seedvr2' }]) {
    const cleaned = videoPayload(p, other);
    for (const k of ['h3_style', 'h3_output_resolution', 'h3_output_frames']) assert.equal(cleaned[k], undefined);
  }
});

test('each shot requests only the chosen enhancer and the selected VAE', () => {
  const p = workflowParams(fast, []);
  const active = collectMissingWorkflowModels(fast, p, []);
  assert.equal(active.totalCount, 6);
  assert.match(JSON.stringify(active), /realesr-animevideov3/);
  assert.doesNotMatch(JSON.stringify(active), /realesr-general|rife/i);
  const live = collectMissingWorkflowModels(fast, { ...p, h3_style: 'live_action' }, []);
  assert.equal(live.totalCount, 6);
  assert.match(JSON.stringify(live), /realesr-general/);
  assert.doesNotMatch(JSON.stringify(live), /realesr-anime/);
  const raw = collectMissingWorkflowModels(fast, { ...p, h3_output_resolution: 0 }, []);
  assert.equal(raw.totalCount, 5);
  assert.doesNotMatch(JSON.stringify(raw), /realesr-|seedvr2/i);
  const selected = collectMissingWorkflowModels(base, { ...p, video_vae: 'selected.safetensors' }, []);
  assert.match(JSON.stringify(selected), /selected\.safetensors/);
  assert.doesNotMatch(JSON.stringify(selected), /dully_seamless/);
});

test('continuations and gallery reuse keep the native canvas, including landscape', () => {
  const baseDims = { width: 544, height: 960 };
  const params = { width: 736, height: 416, h3_output_resolution: 2160 };
  assert.deepEqual(h3NativeSize({ width: 3840, height: 2160, params }, baseDims), { width: 736, height: 416 });
  assert.deepEqual(h3NativeSize({ width: 1080, height: 1920 }, baseDims), baseDims);
  assert.deepEqual(h3NativeSize({ width: 1920, height: 1080 }, baseDims), { width: 960, height: 544 });
  assert.deepEqual(h3NativeSize({ width: 1280, height: 736 }, baseDims), { width: 1280, height: 736 });
  assert.deepEqual(h3ExportSize(params), [3840, 2160]);
  assert.deepEqual(h3ExportSize({ ...params, width: 512, height: 512 }), [2160, 2160]);
});

test('native 16:9 clips retain their aspect ratio for separate SeedVR2 processing', () => {
  const [, width, height] = t4VideoResolutions.find(([, w, h]) => w * 9 === h * 16);
  const params = { ...workflowParams(fast, []), width, height, h3_output_resolution: 0 };
  const p = videoPayload(params, fast);
  assert.deepEqual(h3ExportSize(p), [1024, 576]);
  assert.deepEqual(h3ExportModels(p), []);
  assert.equal(1080 * p.width / p.height, 1920);
  assert.equal(2160 * p.width / p.height, 3840);
});
