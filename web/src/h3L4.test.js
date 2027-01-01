import test from 'node:test';
import assert from 'node:assert/strict';
import base from '../../workflows/h3-fl2va-keyframes-8step-int8.json' with { type: 'json' };
import l4 from '../../workflows/h3-l4.json' with { type: 'json' };
import t4 from '../../workflows/h3-fl2va-keyframes-t4-int8.json' with { type: 'json' };
import { defaultKeyframeWorkflow, h3FixedClip, h3FixedPresets, h3ExportSize, h3ShotPrompt, switchKeyframePreset, videoPayload } from './h3Video.js';
import { classifyWorkflow, collectMissingWorkflowModels, findH3Workflow, getH3Availability, h3VariantMeta,
  inspectWorkflowModels, taskSpecLine, workflowParams, workflowSupportsLora } from './taskData.js';

test('H3 shot formatting is optional, keeps the original scene and preserves existing sound cues', () => {
  const prompt = '镜头缓慢拉远。\n音效： 遥远的海浪声。';
  const structured = h3ShotPrompt(prompt);
  assert.match(structured, /integrated_multimodal_description: \[Shot 1\] 镜头缓慢拉远。/);
  assert.match(structured, /overall_soundscape: 遥远的海浪声。/);
  assert.equal(h3ShotPrompt(structured), structured);
  assert.equal(h3ShotPrompt(''), '');
  assert.equal(h3ShotPrompt('[Shot 1] Tilt up.\nAudio: A breeze.').match(/\[Shot 1\]/g).length, 1);
  assert.equal(videoPayload({ ...workflowParams(l4, []), prompt }, l4).prompt, prompt);
});

test('L4 is an independent INT8 keyframe tier with a fixed sampler', () => {
  const all = [l4, base, t4];
  assert.equal(findH3Workflow(all).id, base.id);
  assert.equal(findH3Workflow(all, { tier: 'l4' }).id, l4.id);
  assert.equal(h3VariantMeta(l4).tier, 'l4');
  assert.match(JSON.stringify(classifyWorkflow(l4)), /L4 推荐/);
  assert.equal(getH3Availability(all, 'keyframes', 'int8').tiers.has('l4'), true);
  assert.equal(getH3Availability(all, 'continue', 'int8').tiers.has('l4'), false);
  assert.equal(workflowSupportsLora(l4), false);
  const p = videoPayload(workflowParams(l4, []), l4);
  assert.deepEqual([p.width, p.height, p.steps, p.cfg, p.scheduler], [768, 1344, 2, 1, 'manual']);
  assert.deepEqual(p.loras, []);
  assert.deepEqual([p.length, p.h3_output_frames, p.actual_duration_seconds], [124, 120, 5]);
  assert.equal(p.frame_interp, 'off');
  assert.equal(p.duration_seconds, undefined);
  assert.equal(p.image, undefined);
  assert.equal(p.last_image, undefined);
  assert.deepEqual(h3ExportSize(p), [768, 1344]);
  assert.match(taskSpecLine({ params: p }), /768×1344 · 120 帧 · 5\.00s · 24fps/);
});

test('keyframes target the delivered interval and every L4 length survives replay', () => {
  const preset = workflowParams(l4, []);
  const cases = [[120,124],[192,192],[240,243],[288,294],[360,362]];
  assert.deepEqual(h3FixedPresets.get(l4.id).frames, cases.map(([frames]) => frames));
  for (const [frames, length] of cases) {
    const p = videoPayload(h3FixedClip({ ...preset, keyframes: ['a', 'b', 'c'], frame_interp: 48 }, frames), l4);
    assert.deepEqual([p.length, p.actual_duration_seconds, p.output_fps], [length, frames / 24, 24]);
    assert.deepEqual(p.keyframe_frames, [0, frames / 2, frames - 1]);
    assert.deepEqual(videoPayload(p, l4), p);
    assert.equal(videoPayload({duration_seconds:frames / 24}, l4).h3_output_frames, frames);
  }
});

test('switching fixed tiers preserves source, prompt, orientation, style and seed while resetting incompatible frame indices', () => {
  const shot = { ...workflowParams(t4, []), width: 960, height: 544, keyframes: ['a', 'b'],
    keyframe_frames: [0, 29], prompt: 'a slow pan', seed: 89, h3_style: 'live_action', h3_output_resolution: 2160 };
  const switched = switchKeyframePreset(shot, workflowParams(l4, []));
  assert.equal(switched.h3_output_resolution, 0);
  assert.equal(videoPayload(switched, l4).h3_style, undefined);
  const next = videoPayload({ ...switched, h3_output_resolution: 2160 }, l4);
  assert.deepEqual(next.keyframe_frames, [0, 119]);
  assert.deepEqual(next.keyframes, shot.keyframes);
  assert.deepEqual([next.prompt, next.seed, next.h3_style], [shot.prompt, shot.seed, shot.h3_style]);
  assert.deepEqual([next.width, next.height], [1344, 768]);
  assert.deepEqual(h3ExportSize(next), [3840, 2160]);
  const back = videoPayload(switchKeyframePreset(next, workflowParams(t4, [])), t4);
  assert.deepEqual(back.keyframe_frames, [0, 29]);
  assert.equal(back.steps, 2);
  const compare = videoPayload(switchKeyframePreset(next, workflowParams(base, [])), base);
  assert.deepEqual(compare.keyframe_frames, [0, 119]);
  assert.deepEqual([compare.width, compare.height], [next.width, next.height]);
  assert.equal(compare.video_vae, next.video_vae);
  assert.equal(compare.steps, 8);
});

test('required weights include the L4 adapter, encoder and one active upscaler', () => {
  const p = workflowParams(l4, []);
  const name = l4.workflow['11'].inputs.adapter_name;
  const deps = collectMissingWorkflowModels(l4, { ...p, h3_output_resolution: 1080, h3_style: 'live_action' }, []);
  assert.equal(deps.totalCount, 6);
  assert.ok(deps.unindexed.some(r => r.filename === name));
  assert.ok(deps.unindexed.some(r => r.filename === 'realesr-general-x4v3.pth'));
  assert.doesNotMatch(JSON.stringify(deps), /animevideov3|rife|4step/);
  assert.equal(collectMissingWorkflowModels(l4, { ...p, h3_output_resolution: 0 }, []).totalCount, 5);
  assert.equal(inspectWorkflowModels(l4, []).loraTotal, 1);
});

test('a previous 10-second shot keeps its duration and square format without inheriting padded indices', () => {
  const shot = { ...workflowParams(base, []), width: 544, height: 544, duration_seconds: 10,
    length: 243, keyframes: ['a', 'b'], keyframe_frames: [0, 242] };
  const p = videoPayload(switchKeyframePreset(shot, workflowParams(l4, [])), l4);
  assert.deepEqual([p.width, p.height, p.h3_output_frames], [768, 768, 240]);
  assert.deepEqual(p.keyframe_frames, [0, 239]);
  assert.equal(p.h3_output_resolution, 0);
});

test('an L4 runtime opens the recommended workflow without changing other GPUs', () => {
  const all = [base, t4, l4];
  assert.equal(defaultKeyframeWorkflow(all, { gpu: 'L4' }).id, l4.id);
  assert.equal(defaultKeyframeWorkflow(all, { gpu: 'G4', actual_gpu: 'NVIDIA L4' }).id, l4.id);
  for (const gpu of ['T4', 'G4', 'A100']) assert.equal(defaultKeyframeWorkflow(all, { gpu }).id, base.id);
  assert.equal(defaultKeyframeWorkflow(all, null).id, base.id);
  assert.equal(defaultKeyframeWorkflow([base, t4], { gpu: 'L4' }).id, base.id);
});
