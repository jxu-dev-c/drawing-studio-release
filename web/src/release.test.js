import test from 'node:test';
import assert from 'node:assert/strict';
import { readFileSync } from 'node:fs';
import { REQUIRED_API_LEVEL, backendTooOld, updateSummary } from './release.js';

const now = 1_800_000_000_000;
const server = (state, deployed, latest, extra = {}) => ({
  automatic: true, update: { state, checked_at: now / 1000 - 60, deployed: { number: deployed }, latest: latest && { number: latest }, ...extra },
});

test('an older backend shows the waiting page only when the page needs more', () => {
  assert.equal(backendTooOld({ authenticated: true }, 0), false);
  assert.equal(backendTooOld({ authenticated: true }, 1), true);
  assert.equal(backendTooOld({ api_level: 2 }, 1), false);
  const level = Number(readFileSync(new URL('../../backend/release.py', import.meta.url), 'utf8').match(/^API_LEVEL = (\d+)$/m)[1]);
  assert.ok(level >= REQUIRED_API_LEVEL, 'backend/release.py must provide the level this page requires');
});

test('reports how far the Mac is behind and why', () => {
  assert.match(updateSummary(server('current', 12), { number: 12 }, now).text, /最新/);
  // The page is already newer than the last check.
  assert.equal(updateSummary(server('current', 12), { number: 15 }, now).behind, 3);
  assert.match(updateSummary(server('waiting', 12, 14, { reasons: ['model_download'] }), { number: 14 }, now).text, /落后 2 个提交。等待空闲后更新：模型正在下载/);
  assert.match(updateSummary(server('failed', 12, 13), { number: 13 }, now).text, /启动失败/);
  assert.match(updateSummary(server('rejected', 12), { number: 13 }, now).text, /来源校验/);
  assert.match(updateSummary(server('current', 12, null, { checked_at: now / 1000 - 3600 }), { number: 12 }, now).text, /没有检查更新/);
  assert.match(updateSummary({ automatic: false }, { number: 1 }, now).text, /未启用/);
});
