import test from 'node:test';
import assert from 'node:assert/strict';
import { serviceError } from './connection.js';

test('distinguishes a disconnected tunnel, a gateway timeout and an oversized upload', () => {
  for (const code of [0, 502, 503, 504, 522, 530]) assert.match(serviceError(code), /Tunnel/);
  assert.match(serviceError(524), /避免重复/);
  assert.match(serviceError(413), /100 MB/);
  for (const code of [200, 400, 401, 403, 404, 409]) assert.equal(serviceError(code), '');
});

// Vite normally injects this constant at build time.
globalThis.__DEMO_MODE__ = false;
const { api, studioFetch } = await import('./api.js');

function setup(t, handler) {
  const events = [];
  globalThis.window = new EventTarget();
  for (const name of ['studio:session-check', 'studio:unauthorized']) {
    window.addEventListener(name, event => events.push(event.type));
  }
  t.after(() => { delete globalThis.window; });
  t.mock.method(globalThis, 'fetch', handler);
  return events;
}

test('recognizes private Access redirects before fetch attempts a cross-origin request', async t => {
  const events = setup(t, async (path, options) => {
    assert.equal(options.redirect, 'manual');
    assert.equal(options.credentials, 'include');
    return { type: 'opaqueredirect', status: 0, headers: new Headers() };
  });
  await assert.rejects(studioFetch('/api/gallery'), { status: 401 });
  await assert.rejects(api('/api/auth/status'), { status: 401 });
  assert.deepEqual(events, ['studio:unauthorized']);
});

test('an application permission error leaves the valid session alone', async t => {
  const events = setup(t, async () => Response.json({ detail: 'admin only' }, { status: 403 }));
  await assert.rejects(api('/api/settings'), { status: 403, message: 'admin only' });
  assert.deepEqual(events, []);
});

test('an offline gateway triggers a session check, without retries inside the check', async t => {
  const events = setup(t, async () => new Response('unavailable', {
    status: 530, headers: { 'Content-Type': 'text/html' },
  }));
  await assert.rejects(api('/api/tasks'), /Tunnel/);
  await assert.rejects(api('/api/auth/status'), /Tunnel/);
  assert.deepEqual(events, ['studio:session-check']);
});

test('wrong local password stays on the password form without expiring the entire app', async t => {
  const events = setup(t, async () => Response.json({ detail: 'wrong password' }, { status: 401 }));
  await assert.rejects(api('/api/auth/login'), { status: 401, message: 'wrong password' });
  assert.deepEqual(events, []);
});
