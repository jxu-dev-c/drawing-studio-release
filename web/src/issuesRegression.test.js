import test from 'node:test';
import assert from 'node:assert/strict';
import fs from 'node:fs';
import path from 'node:path';
import { fileURLToPath } from 'node:url';
import {
  formatRetainedSyncProgress,
  classifyWorkflow,
  h3VariantMeta,
  findH3Workflow,
  getH3Availability,
  inspectWorkflowModels,
  groupWorkflowsByBase,
  workflowSupportsLora,
  collectMissingWorkflowModels,
  sortModelsReadyFirst,
} from './taskData.js';
import {
  getMachineViewState,
  HIGH_RAM_FIXED_GPUS,
  isHighRamToggleableGpu,
  effectiveGpuVramGb,
} from './machineState.js';

const ROOT = path.resolve(path.dirname(fileURLToPath(import.meta.url)), '../..');

test('Issue #2: picker cards and items prevent flex vertical compression', () => {
  const css = fs.readFileSync(path.join(ROOT, 'web/src/styles.css'), 'utf8');
  const cardBlock = css.match(/\.picker-card\s*\{[\s\S]*?\}/);
  assert.ok(cardBlock, '.picker-card rule must exist');
  assert.match(cardBlock[0], /flex-shrink:\s*0\s*;/);

  const itemBlock = css.match(/\.picker-item\s*\{[\s\S]*?\}/);
  assert.ok(itemBlock, '.picker-item rule must exist');
  assert.match(itemBlock[0], /flex-shrink:\s*0\s*;/);
});

test('Issue #3: formatRetainedSyncProgress formats resumable bytes on failed/cancelled items only', () => {
  const gb = 1073741824;
  const failed = formatRetainedSyncProgress({
    status: 'failed',
    stage: 'failed',
    filename: 'moss_image_sft_int8_convrot.safetensors',
    downloaded_bytes: 5.77 * gb,
    total_bytes: 6.94 * gb,
    download_progress: 5.77 / 6.94,
  });
  assert.ok(failed);
  assert.equal(failed.bytesText, '5.77 / 6.94 GB');
  assert.equal(Math.round(failed.percent), 83);
  assert.match(failed.summary, /断点已保留/);
  assert.match(failed.summary, /自动续传/);

  assert.equal(formatRetainedSyncProgress({ status: 'completed', downloaded_bytes: 5 * gb, total_bytes: 5 * gb }), null);
  assert.equal(formatRetainedSyncProgress({ status: 'failed', downloaded_bytes: 0, total_bytes: 5 * gb }), null);
});

test('Issue #5: OAuth setup docs, OAuthPanel links, and Windows launch scripts exist', () => {
  const oauthDoc = fs.readFileSync(path.join(ROOT, 'docs/OAUTH_SETUP.md'), 'utf8');
  assert.match(oauthDoc, /https:\/\/console\.cloud\.google\.com\/projectcreate/);
  assert.match(oauthDoc, /https:\/\/console\.cloud\.google\.com\/apis\/library\/drive\.googleapis\.com/);
  assert.match(oauthDoc, /https:\/\/console\.cloud\.google\.com\/auth\/audience/);
  assert.match(oauthDoc, /https:\/\/console\.cloud\.google\.com\/auth\/clients\/create/);
  assert.match(oauthDoc, /403.*access_denied/);

  const panelJsx = fs.readFileSync(path.join(ROOT, 'web/src/components/OAuthPanel.jsx'), 'utf8');
  assert.match(panelJsx, /https:\/\/console\.cloud\.google\.com\/auth\/audience/);
  assert.match(panelJsx, /https:\/\/console\.cloud\.google\.com\/auth\/clients\/create/);

  const ps1 = fs.readFileSync(path.join(ROOT, 'ops/start-windows.ps1'), 'utf8');
  assert.match(ps1, /uvicorn backend\.main:app/);
  assert.match(ps1, /admin-password/);
  assert.match(ps1, /HTTP_PROXY/);

  const bat = fs.readFileSync(path.join(ROOT, 'ops/start-windows.bat'), 'utf8');
  assert.match(bat, /start-windows\.ps1/);
  assert.match(bat, /PYTHONUTF8=1/);
  assert.match(ps1, /PYTHONUTF8/);
});

test('Issue #6: H3 BF16 detection, 3rd-row tier matching, and availability matrix', () => {
  const demoWfs = JSON.parse(fs.readFileSync(path.join(ROOT, 'web/src/demoWorkflows.json'), 'utf8'));

  // Studio & Full BF16 Ref2V workflows without "bf16" substring in ID must still detect BF16
  const studioFastBf16 = demoWfs.find(w => w.id === 'h3-studio-fast8-mystic-v5');
  const fullRefBf16 = demoWfs.find(w => w.id === 'h3-full-mystic-v5-reference');
  const fullTextBf16 = demoWfs.find(w => w.id === 'h3-full-mystic-v5-text');
  const studioRefineInt8 = demoWfs.find(w => w.id === 'h3-studio-refine8-mystic-v5-int8');

  assert.equal(h3VariantMeta(studioFastBf16)?.precision, 'bf16');
  assert.equal(h3VariantMeta(studioFastBf16)?.route, 'ref');
  assert.equal(h3VariantMeta(studioFastBf16)?.tier, 'fast8');
  assert.ok(classifyWorkflow(studioFastBf16).badges.includes('BF16'));

  assert.equal(h3VariantMeta(fullRefBf16)?.precision, 'bf16');
  assert.equal(h3VariantMeta(fullTextBf16)?.route, 'text');
  assert.equal(h3VariantMeta(fullTextBf16)?.precision, 'bf16');
  assert.equal(h3VariantMeta(studioRefineInt8)?.tier, 'refine8');
  assert.equal(h3VariantMeta(studioRefineInt8)?.precision, 'int8');

  // Quick switcher resolves HQ20 & refine8 tiers accurately
  const hq20Kf = findH3Workflow(demoWfs, { route: 'keyframes', precision: 'int8', tier: 'hq20' });
  assert.equal(hq20Kf?.id, 'h3-fl2va-keyframes-hq20-int8');

  const refRefineBf16 = findH3Workflow(demoWfs, { route: 'ref', precision: 'bf16', tier: 'refine8' });
  assert.equal(refRefineBf16?.id, 'h3-studio-refine8-mystic-v5');

  const switchToInt8 = findH3Workflow(demoWfs, {
    route: 'ref',
    precision: 'int8',
    tier: 'fast8',
    currentId: 'h3-studio-fast8-mystic-v5',
  });
  assert.equal(switchToInt8?.id, 'h3-studio-fast8-mystic-v5-int8');

  const kfAvail = getH3Availability(demoWfs, 'keyframes', 'int8');
  assert.equal(kfAvail.tiers.has('fast8'), true);
  assert.equal(kfAvail.tiers.has('hq20'), true);
  assert.equal(kfAvail.tiers.has('refine8'), false);

  const textAvail = getH3Availability(demoWfs, 'text', 'bf16');
  assert.equal(textAvail.precisions.has('bf16'), true);
  assert.equal(textAvail.precisions.has('int8'), false);
  assert.equal(textAvail.tiers.has('fast8'), true);
  assert.equal(textAvail.tiers.has('hq20'), false);
});

test('Issue #6: inspectWorkflowModels granularity & groupWorkflowsByBase parent-child grouping', () => {
  const demoWfs = JSON.parse(fs.readFileSync(path.join(ROOT, 'web/src/demoWorkflows.json'), 'utf8'));
  const mossCivitai = demoWfs.find(w => w.id === 'moss-civitai-3430983');

  const baseAndAuxReady = [
    { id: 'm1', filename: 'moss_image_base_bf16.safetensors', status: 'ready' },
    { id: 'm2', filename: 'qwen3.5_9b_int8_convrot.safetensors', status: 'ready' },
    { id: 'm3', filename: 'flux2-vae.safetensors', status: 'ready' },
    { id: 'm4', filename: 'moss_wangzhe_25d.safetensors', status: 'drive' },
  ];
  const partialInfo = inspectWorkflowModels(mossCivitai, baseAndAuxReady);
  assert.equal(partialInfo.ready, 3);
  assert.equal(partialInfo.total, 4);
  assert.equal(partialInfo.allReady, false);
  assert.equal(partialInfo.summaryLabel, '底模就绪 · 缺 1 LoRA');

  const allReadyInfo = inspectWorkflowModels(mossCivitai, [
    ...baseAndAuxReady.slice(0, 3),
    { id: 'm4', filename: 'moss_wangzhe_25d.safetensors', status: 'ready' },
  ]);
  assert.equal(allReadyInfo.allReady, true);
  assert.match(allReadyInfo.summaryLabel, /全部就绪/);

  const missingBaseInfo = inspectWorkflowModels(mossCivitai, [
    { id: 'm1', filename: 'moss_image_base_bf16.safetensors', status: 'drive' },
    ...baseAndAuxReady.slice(1, 3),
  ]);
  assert.match(missingBaseInfo.summaryLabel, /缺底模/);

  // Parent-child grouping on MOSS & virtual grouping on Anima HSR LoRA variants
  const rows = demoWfs.map(w => ({ w, meta: classifyWorkflow(w), counts: inspectWorkflowModels(w, baseAndAuxReady), spec: '' }));
  const grouped = groupWorkflowsByBase(rows);
  const mossGroup = grouped.find(g => g.type === 'group' && g.parent.w.id === 'moss-base');
  assert.ok(mossGroup, 'moss-base must act as parent group for moss-civitai-* presets');
  assert.equal(mossGroup.children.length, 6);
  assert.ok(mossGroup.children[0].diffBadges.some(b => b.startsWith('+ LoRA:')));

  const animaBase = demoWfs.find(w => w.id === 'anima-base');
  assert.ok(animaBase);
  assert.equal(workflowSupportsLora(animaBase), true);
  assert.equal(workflowSupportsLora(demoWfs.find(w => w.id === 'moss-base')), true);
});

test('Issue #7: Machine disconnect wording, High-RAM toggle, top navbar dedup & anima-base preset', () => {
  const vm = getMachineViewState({ state: 'disconnected', runtime_id: 'ep1', endpoint: 'ep1' });
  assert.match(vm.statusSubtitle, /远端实例可能仍在运行计费/);

  const machineJsx = fs.readFileSync(path.join(ROOT, 'web/src/pages/Machine.jsx'), 'utf8');
  assert.ok(!machineJsx.includes('已断开，停止计费'));
  assert.match(machineJsx, /本地隧道已断开（远端可能仍在运行计费/);
  assert.match(machineJsx, /启用高内存（High-RAM）/);

  const appJsx = fs.readFileSync(path.join(ROOT, 'web/src/App.jsx'), 'utf8');
  assert.ok(!appJsx.includes("['llm', '大模型'"));
  assert.match(appJsx, /LLM · /);
  assert.match(appJsx, /绘图 · /);
  assert.match(appJsx, /global-task-float/);

  const settingsJsx = fs.readFileSync(path.join(ROOT, 'web/src/pages/Settings.jsx'), 'utf8');
  assert.match(settingsJsx, /Agent \/ API 快速接入/);

  const animaFile = JSON.parse(fs.readFileSync(path.join(ROOT, 'workflows/anima-base.json'), 'utf8'));
  assert.equal(animaFile.id, 'anima-base');
  assert.equal(animaFile.workflow['1'].inputs.unet_name, 'anima-base-v1.0.safetensors');
  assert.equal(animaFile.workflow['2'].inputs.clip_name, 'qwen_3_06b_base.safetensors');
  assert.equal(animaFile.workflow['3'].inputs.vae_name, 'qwen_image_vae.safetensors');
});

test('Issue #3 follow-up: collectMissingWorkflowModels detects missing & unindexed deps for pre-flight sync', () => {
  const demoWfs = JSON.parse(fs.readFileSync(path.join(ROOT, 'web/src/demoWorkflows.json'), 'utf8'));
  const mossBase = demoWfs.find(w => w.id === 'moss-base');

  const partialCatalog = [
    { id: 'm-unet', name: 'MOSS Base', filename: 'moss_image_base_bf16.safetensors', status: 'ready', size: 9e9 },
    { id: 'm-clip', name: 'Qwen 3.5 9B', filename: 'qwen3.5_9b_int8_convrot.safetensors', status: 'drive', size: 8e9 },
    { id: 'm-vae', name: 'Flux2 VAE', filename: 'flux2-vae.safetensors', status: 'queued_sync', size: 3e8 },
    { id: 'm-lora', name: 'Style LoRA', filename: 'style_extra.safetensors', status: 'drive', size: 1e8 },
  ];

  const check1 = collectMissingWorkflowModels(
    mossBase,
    { loras: [{ id: 'm-lora', name: 'style_extra.safetensors', strength: 0.8 }] },
    partialCatalog,
  );
  assert.equal(check1.readyCount, 1);
  assert.equal(check1.totalCount, 4);
  assert.deepEqual(check1.missingSynced.map(x => x.id), ['m-clip', 'm-vae', 'm-lora']);
  assert.equal(check1.missingSynced.find(x => x.id === 'm-vae')?.isSyncing, true);
  assert.equal(check1.unindexed.length, 0);

  // Unindexed model detection
  const checkUnindexed = collectMissingWorkflowModels(
    mossBase,
    {},
    [{ id: 'm-unet', filename: 'moss_image_base_bf16.safetensors', status: 'ready' }],
  );
  assert.equal(checkUnindexed.unindexed.length, 2);

  // Free mode + fast upscale detection
  const freeCheck = collectMissingWorkflowModels(
    null,
    {
      mode: 'txt2img',
      model: 'm-unet',
      loras: [{ id: 'm-lora', enabled: true }],
      upscale: { enabled: true, mode: 'fast', model: '4x-UltraSharp.pth' },
    },
    [
      { id: 'm-unet', filename: 'moss_image_base_bf16.safetensors', status: 'ready' },
      { id: 'm-lora', filename: 'style_extra.safetensors', status: 'drive' },
      { id: 'm-up', filename: '4x-UltraSharp.pth', status: 'ready' },
    ],
  );
  assert.deepEqual(freeCheck.missingSynced.map(x => x.id), ['m-lora']);
  assert.equal(freeCheck.unindexed.length, 0);

  // Check Draw.jsx & Models.jsx wiring
  const drawJsx = fs.readFileSync(path.join(ROOT, 'web/src/pages/Draw.jsx'), 'utf8');
  assert.match(drawJsx, /preSyncModal/);
  assert.match(drawJsx, /\/api\/models\/sync-batch/);
  assert.match(drawJsx, /setPendingAutoGen/);

  const modelsJsx = fs.readFileSync(path.join(ROOT, 'web/src/pages/Models.jsx'), 'utf8');
  assert.match(modelsJsx, /待下载 \/ 排队/);
});

test('Issues #3/#7/#8 follow-ups: ready models pinned first, G4 high-RAM fixed & A100 80GB VRAM, workflow sync button', () => {
  const mixed = [
    { id: 'd1', name: 'Drive 1', status: 'drive' },
    { id: 'q1', name: 'Queued 1', status: 'queued_sync' },
    { id: 'r1', name: 'Ready 1', status: 'ready' },
    { id: 'dl1', name: 'Downloading 1', stage: 'downloading', status: 'syncing' },
    { id: 'e1', name: 'Error 1', status: 'error' },
    { id: 'r2', name: 'Ready 2', stage: 'ready', status: 'ready' },
  ];
  const sorted = sortModelsReadyFirst(mixed);
  assert.deepEqual(
    sorted.map(m => m.id),
    ['r1', 'r2', 'dl1', 'q1', 'd1', 'e1'],
  );

  assert.equal(HIGH_RAM_FIXED_GPUS.has('G4'), true);
  assert.equal(HIGH_RAM_FIXED_GPUS.has('L4'), true);
  assert.equal(HIGH_RAM_FIXED_GPUS.has('H100'), true);
  assert.equal(isHighRamToggleableGpu('G4'), false);
  assert.equal(isHighRamToggleableGpu('L4'), false);
  assert.equal(isHighRamToggleableGpu('H100'), false);
  assert.equal(isHighRamToggleableGpu('A100'), true);
  assert.equal(isHighRamToggleableGpu('T4'), true);

  assert.equal(effectiveGpuVramGb('A100', true), 80);
  assert.equal(effectiveGpuVramGb('A100', false), 40);
  assert.equal(effectiveGpuVramGb('G4', true), 96);

  const machineJsx = fs.readFileSync(path.join(ROOT, 'web/src/pages/Machine.jsx'), 'utf8');
  assert.match(machineJsx, /effectiveGpuVramGb/);
  assert.match(machineJsx, /80 GB 显存/);
  assert.match(machineJsx, /G4 机型已固定配备高内存规格/);

  const modelsJsx = fs.readFileSync(path.join(ROOT, 'web/src/pages/Models.jsx'), 'utf8');
  assert.match(modelsJsx, /sortModelsReadyFirst/);
  assert.match(modelsJsx, /\/api\/workflows\/sync-defaults/);
});

test('Issue #12: CSS theme tokens, progress bar, z-index, LLM Studio UX, component & Windows PS1 fixes', () => {
  const css = fs.readFileSync(path.join(ROOT, 'web/src/styles.css'), 'utf8');
  assert.match(css, /--accent:/);
  assert.match(css, /--ink:/);
  assert.match(css, /--radius:/);
  assert.match(css, /\.download-queue-panel\s+progress\s*\{/);
  const floatMatch = css.match(/\.global-task-float\s*\{[^}]*z-index:\s*(\d+)/);
  const modalMatch = css.match(/\.modal-backdrop\s*\{[^}]*z-index:\s*(\d+)/);
  assert.ok(floatMatch && modalMatch);
  assert.ok(Number(floatMatch[1]) < Number(modalMatch[1]));

  const pkg = JSON.parse(fs.readFileSync(path.join(ROOT, 'web/package.json'), 'utf8'));
  assert.doesNotMatch(pkg.scripts['build:demo'], /^VITE_DEMO_MODE=/);
  assert.match(pkg.scripts['build:demo'], /vite build --mode demo/);

  const viteCfg = fs.readFileSync(path.join(ROOT, 'web/vite.config.js'), 'utf8');
  assert.match(viteCfg, /mode === 'demo'/);

  const llmJsx = fs.readFileSync(path.join(ROOT, 'web/src/pages/LlmStudio.jsx'), 'utf8');
  assert.match(llmJsx, /isComposing/);
  assert.match(llmJsx, /keyCode === 229/);
  assert.match(llmJsx, /studio:unauthorized/);
  assert.match(llmJsx, /decoder\.decode\(\)/);
  assert.match(llmJsx, /abortRef\.current\?\.abort\(\)/);

  const helpTip = fs.readFileSync(path.join(ROOT, 'web/src/components/HelpTip.jsx'), 'utf8');
  assert.doesNotMatch(helpTip, /setOpen\([^)]*setPinned/);

  const uiJsx = fs.readFileSync(path.join(ROOT, 'web/src/ui.jsx'), 'utf8');
  assert.match(uiJsx, /modalStack/);

  const oauthPanel = fs.readFileSync(path.join(ROOT, 'web/src/components/OAuthPanel.jsx'), 'utf8');
  assert.match(oauthPanel, /popupRef/);
  assert.match(oauthPanel, /event\.source !== popupRef\.current/);

  const ps1 = fs.readFileSync(path.join(ROOT, 'ops/start-windows.ps1'), 'utf8');
  assert.match(ps1, /NO_PROXY/);
  assert.match(ps1, /Get-FileHash/);
  assert.match(ps1, /DRAWING_PRINT_INITIAL_PASSWORD/);
});

test('Issues #17 & #20: OAuthPanel redirectInit/account_id guard, ErrorBoundary, visible Modal focus filter, and foreground Windows ps1', () => {
  const oauthPanel = fs.readFileSync(path.join(ROOT, 'web/src/components/OAuthPanel.jsx'), 'utf8');
  assert.match(oauthPanel, /redirectInitRef/);
  assert.match(oauthPanel, /msg\.account_id && accountId && msg\.account_id !== accountId/);

  const uiJsx = fs.readFileSync(path.join(ROOT, 'web/src/ui.jsx'), 'utf8');
  assert.match(uiJsx, /export function getFocusableElements/);
  assert.match(uiJsx, /:not\(\[type="hidden"\]\)/);
  assert.match(uiJsx, /offsetParent === null/);
  assert.match(uiJsx, /export class ErrorBoundary/);
  assert.match(uiJsx, /getDerivedStateFromError/);

  const appJsx = fs.readFileSync(path.join(ROOT, 'web/src/App.jsx'), 'utf8');
  for (const name of ['machine', 'llm', 'tasks', 'draw', 'models', 'gallery']) {
    assert.match(appJsx, new RegExp(`<ErrorBoundary[^>]*name="${name}"`));
  }

  const ps1 = fs.readFileSync(path.join(ROOT, 'ops/start-windows.ps1'), 'utf8');
  assert.doesNotMatch(ps1, /\bStart-Job\b/);
  assert.match(ps1, /Start-Process -FilePath \$VenvPython/);
  assert.match(ps1, /WaitForExit/);
  assert.match(ps1, /mergedNoProxy/);
});

test('README & docs/screenshots assets resolve to existing non-empty files', () => {
  for (const docName of ['README.md', 'README_EN.md']) {
    const docPath = path.join(ROOT, docName);
    assert.ok(fs.existsSync(docPath), `${docName} must exist`);
    const content = fs.readFileSync(docPath, 'utf8');
    assert.match(content, /docs\/screenshots\/hero-draw-dark\.webp/);
    assert.match(content, /docs\/screenshots\/hero-draw-light\.webp/);
    assert.match(content, /docs\/screenshots\/mobile-draw-dark\.webp/);
    assert.match(content, /6 大工作台|6 Workbenches/);
    assert.match(content, /8 MiB/);
    assert.doesNotMatch(content, /llms\//);

    const refs = [...content.matchAll(/src="(docs\/screenshots\/[^"]+|web\/demo-assets\/[^"]+)"/g)].map(m => m[1]);
    assert.ok(refs.length >= 10, `${docName} should embed all demo screenshots`);
    for (const rel of refs) {
      const abs = path.join(ROOT, rel);
      assert.ok(fs.existsSync(abs), `Missing screenshot referenced in ${docName}: ${rel}`);
      assert.ok(fs.statSync(abs).size > 1000, `Empty screenshot in ${docName}: ${rel}`);
    }
  }
});
