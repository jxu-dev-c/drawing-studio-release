import assert from 'node:assert/strict';
import test from 'node:test';
import { protect } from './protect.mjs';

function fake() {
  const state = { rulesets: {}, settings: { min_tls_version: '1.0', security_header: { strict_transport_security: { enabled: false } } }, writes: [] };
  const call = async (method, path, body) => {
    if (method !== 'GET') state.writes.push([method, path]);
    if (path.startsWith('/zones?')) return { status: 200, result: [{ id: 'z' }] };
    const [, setting] = path.match(/\/settings\/(\w+)$/) ?? [];
    if (setting) {
      if (body) state.settings[setting] = body.value;
      return { status: 200, result: { value: state.settings[setting] } };
    }
    const [, phase] = path.match(/\/phases\/(\w+)\/entrypoint$/) ?? [];
    if (phase) return state.rulesets[phase] ? { status: 200, result: state.rulesets[phase] } : { status: 404 };
    if (path === '/zones/z/rulesets') {
      const made = state.rulesets[body.phase] = { id: body.phase, rules: body.rules.map((r, i) => ({ ...r, id: `${i}` })) };
      return { status: 200, result: made };
    }
    const [, id, rule] = path.match(/\/rulesets\/(\w+)\/rules\/?(\w*)$/);
    const rules = state.rulesets[id].rules;
    if (rule) Object.assign(rules.find(r => r.id === rule), body);
    else rules.push({ ...body, id: `${rules.length}` });
    return { status: 200, result: state.rulesets[id] };
  };
  return { state, call };
}
const quiet = { log() {} };

test('shows changes without making them, then applies them once and keeps other rules', async () => {
  const { state, call } = fake();
  const other = { id: '0', description: 'someone else', expression: 'true', action: 'log' };
  state.rulesets.http_request_firewall_custom = { id: 'http_request_firewall_custom', rules: [other] };
  assert.equal(await protect(call, 'example.org', 'api.example.org', quiet), 5);
  assert.deepEqual(state.writes, []);
  assert.equal(await protect(call, 'example.org', 'api.example.org', { ...quiet, apply: true }), 5);
  assert.equal(state.rulesets.http_request_firewall_custom.rules.length, 3);
  assert.deepEqual(state.rulesets.http_request_firewall_custom.rules[0], other);
  assert.equal(await protect(call, 'example.org', 'api.example.org', { ...quiet, apply: true }), 0);
  // A rule that someone switched off or edited is restored in place.
  state.rulesets.http_ratelimit.rules[0].enabled = false;
  assert.equal(await protect(call, 'example.org', 'api.example.org', { ...quiet, apply: true }), 1);
  assert.equal(state.rulesets.http_ratelimit.rules.length, 1);
});

test('creates both rules in a phase that has none, and refuses a wrong host', async () => {
  const { state, call } = fake();
  await protect(call, 'example.org', 'api.example.org', { ...quiet, apply: true });
  assert.equal(state.rulesets.http_request_firewall_custom.rules.length, 2);
  await assert.rejects(protect(call, 'example.org', 'api.other.org', quiet), /not part of/);
  await assert.rejects(protect(call, 'example.org', 'x" or true or ".example.org', quiet), /hostname/);
});
