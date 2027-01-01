import { test } from 'node:test';
import assert from 'node:assert/strict';
import { demoApi, resetDemoState } from './demoApi.js';

test('demoApi exposes all 43 public/builtin workflows and fetches details', async () => {
  resetDemoState('/');
  const workflows = await demoApi('/api/workflows');
  assert.equal(workflows.length, 43);
  const ids = new Set(workflows.map(w => w.id));
  assert.ok(ids.has('sdxl-txt2img'));
  assert.ok(ids.has('anima-base'));
  assert.ok(ids.has('moss-sft'));
  assert.ok(ids.has('moss-sft-4step'));
  assert.ok(ids.has('qwen-image-21-edit'));
  assert.ok(ids.has('h3-fl2va-keyframes-8step-int8'));
  assert.ok(ids.has('h3-fl2va-keyframes-t4-int8'));
  assert.ok(ids.has('h3-l4'));

  const sft = await demoApi('/api/workflows/moss-sft');
  assert.equal(sft.id, 'moss-sft');
  assert.ok(sft.workflow);
});

test('the L4 demo pack only contains the models needed for native generation', async () => {
  resetDemoState('/');
  const { packs } = await demoApi('/api/models/catalog');
  const pack = packs.find(p => p.id === 'h3-l4');
  const status = await demoApi('/api/models/workflow-missing/h3-l4');
  assert.deepEqual(pack.model_ids, status.already_installed.map(m => m.id));
  assert.equal(pack.missing_count, 0);
  assert.equal(status.already_installed.filter(m => m.kind === 'upscale_models').length, 0);
  assert.equal(status.already_installed.length, 5);
  assert.ok(status.already_installed.some(m => m.filename.includes('2step_dwd_adapter')));
  assert.equal(packs.filter(p => p.id.startsWith('h3-l4')).length, 1);
});

test('demoApi manages runtime GPUs, models sync, and keys cleanly', async () => {
  resetDemoState('/');
  const runtime = await demoApi('/api/runtime');
  assert.equal(runtime.state, 'ready');
  assert.equal(runtime.gpu, 'G4');

  const stopped = await demoApi('/api/runtime/stop', { method: 'POST' });
  assert.equal(stopped.state, 'off');

  const restarted = await demoApi('/api/runtime/start', {
    method: 'POST',
    body: JSON.stringify({ gpu: 'A100', mode: 'persistent', high_ram: true }),
  });
  assert.equal(restarted.state, 'ready');
  assert.equal(restarted.gpu, 'A100');
  assert.equal(restarted.high_ram, true);

  const models = await demoApi('/api/models');
  assert.ok(models.length >= 10);
  const driveOnly = models.find(m => m.status === 'drive');
  assert.ok(driveOnly);
  const synced = await demoApi(`/api/models/${encodeURIComponent(driveOnly.id)}/sync`, { method: 'POST' });
  assert.equal(synced.status, 'ready');

  const createdKey = await demoApi('/api/keys', { method: 'POST', body: JSON.stringify({ name: 'test-key' }) });
  assert.ok(createdKey.key.startsWith('ds-demo_'));
  await demoApi(`/api/keys/${encodeURIComponent(createdKey.id)}`, { method: 'DELETE' });
  const keys = await demoApi('/api/keys');
  assert.ok(!keys.some(k => k.id === createdKey.id));
});

test('demoApi handles gallery filters, projects, upscaled parent compare, and task submission', async () => {
  resetDemoState('/');
  const projects = await demoApi('/api/gallery/projects');
  assert.ok(projects.total >= 7);
  assert.ok(projects.projects.some(p => p.name === '视频镜头'));

  const videos = await demoApi('/api/gallery?media_type=video&page=1&limit=20&paginated=true');
  assert.equal(videos.items.length, 1);
  assert.equal(videos.items[0].media_url, '/demo/h3-sample.mp4');

  const hd = await demoApi('/api/gallery/demo-gal-4-hd');
  assert.equal(hd.parent_id, 'demo-gal-4-src');
  const src = await demoApi(`/api/gallery/${hd.parent_id}`);
  assert.equal(src.id, 'demo-gal-4-src');

  const submitted = await demoApi('/api/tasks', {
    method: 'POST',
    body: JSON.stringify({
      workflow_id: 'moss-sft',
      prompt: 'demo test illustration',
      width: 896,
      height: 1280,
      steps: 28,
      project: '演示新建项目',
    }),
  });
  assert.equal(submitted.status, 'queued');

  await new Promise(resolve => setTimeout(resolve, 2350));
  const finished = await demoApi(`/api/tasks/${submitted.id}`);
  assert.equal(finished.status, 'completed');
  assert.equal(finished.results.length, 1);

  const afterGallery = await demoApi('/api/gallery?project=%E6%BC%94%E7%A4%BA%E6%96%B0%E5%BB%BA%E9%A1%B9%E7%9B%AE');
  assert.equal(afterGallery.total, 1);
  resetDemoState('/');
});

test('demoApi simulates OAuth status, manual PKCE start/exchange, import, test, and disconnect', async () => {
  resetDemoState('/');
  const st0 = await demoApi('/api/oauth/status');
  assert.equal(st0.colab.configured, true);
  assert.equal(st0.drive.configured, true);

  await demoApi('/api/oauth/drive', { method: 'DELETE' });
  const st1 = await demoApi('/api/oauth/status');
  assert.equal(st1.drive.configured, false);

  const started = await demoApi('/api/oauth/drive/start', {
    method: 'POST',
    body: JSON.stringify({ client_id: 'custom-cid.apps.googleusercontent.com', flow_mode: 'manual' }),
  });
  assert.ok(started.auth_url.includes('code_challenge_method=S256'));

  const exchanged = await demoApi('/api/oauth/drive/exchange', {
    method: 'POST',
    body: JSON.stringify({ flow_id: started.flow_id, code_or_url: 'http://127.0.0.1:8765/callback?code=demo-code' }),
  });
  assert.equal(exchanged.ok, true);
  assert.equal(exchanged.status.configured, true);

  const probed = await demoApi('/api/oauth/colab/test', { method: 'POST' });
  assert.equal(probed.ok, true);
  assert.ok(probed.message.includes('Colab'));
  resetDemoState('/');
});


test('demoApi manages dynamic Colab multi-account slots and runtime capacity retry policy', async () => {
  await demoApi('/api/runtime/stop', { method: 'POST' });

  const created = await demoApi('/api/oauth/colab/accounts', {
    method: 'POST',
    body: JSON.stringify({ account_id: 'work2', label: '备用工作号' }),
  });
  assert.equal(created.ok, true);
  assert.equal(created.account.id, 'work2');

  await demoApi('/api/oauth/colab/import', {
    method: 'POST',
    body: JSON.stringify({
      account_id: 'work2',
      credential_json: {
        client_id: 'cid-work2-demo',
        refresh_token: '1//ref-work2',
        account_email: 'work2-custom@example.com',
      },
    }),
  });
  const stAfterImport = await demoApi('/api/oauth/status');
  assert.equal(stAfterImport.colab.account_email, 'colab-demo@example.com');
  const work2Slot = stAfterImport.colab_accounts.find(a => a.id === 'work2');
  assert.equal(work2Slot.configured, true);
  assert.equal(work2Slot.account_email, 'work2-custom@example.com');

  await demoApi('/api/oauth/colab/active', {
    method: 'POST',
    body: JSON.stringify({ account_id: 'work2' }),
  });
  const st = await demoApi('/api/oauth/status');
  assert.equal(st.active_colab_account, 'work2');
  assert.equal(st.colab.account_email, 'work2-custom@example.com');

  await demoApi('/api/runtime/start', {
    method: 'POST',
    body: JSON.stringify({
      gpu: 'A100',
      mode: 'temporary',
      account_id: 'work2',
      gpu_strategy: 'fallback',
      fallback_gpus: ['A100', 'G4'],
      min_vram_gb: 40,
      auto_retry: true,
      max_retries: 10,
      retry_interval: 20,
    }),
  });
  const rt = await demoApi('/api/runtime');
  assert.equal(rt.state, 'ready');
  assert.equal(rt.colab_account, 'work2');
  assert.equal(rt.gpu_strategy, 'fallback');
  assert.deepEqual(rt.candidate_gpus, ['A100', 'G4']);
  assert.equal(rt.min_vram_gb, 40);
  assert.equal(rt.retry_max, 10);
  assert.equal(rt.retry_interval, 20);

  await assert.rejects(
    demoApi('/api/oauth/colab/active', {
      method: 'POST',
      body: JSON.stringify({ account_id: 'default' }),
    }),
    /不可切换/
  );

  await demoApi('/api/runtime/stop', { method: 'POST' });
  const deleted = await demoApi('/api/oauth/colab/accounts/work2', { method: 'DELETE' });
  assert.equal(deleted.ok, true);
  assert.equal(deleted.active_colab_account, 'default');
});

test('demoApi reports encryption status without a real key', async () => {
  resetDemoState('/');
  const status = await demoApi('/api/encryption');
  assert.equal(status.configured, true);
  assert.equal(status.waiting, 0);
  const created = await demoApi('/api/encryption/generate', { method: 'POST' });
  assert.match(created.backup, /演示数据/);
});
