import test from 'node:test';
import assert from 'node:assert/strict';
import { serviceError } from './connection.js';

test('distinguishes a disconnected tunnel, a gateway timeout and an oversized upload', () => {
  for (const code of [0, 502, 503, 504, 522, 530]) assert.match(serviceError(code), /Tunnel/);
  assert.match(serviceError(524), /避免重复/);
  assert.match(serviceError(413), /100 MB/);
  for (const code of [200, 400, 401, 403, 404, 409]) assert.equal(serviceError(code), '');
});
