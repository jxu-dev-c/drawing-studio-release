// Edge protection for the API host. Shows the difference by default, and changes it only with --apply.
//   CLOUDFLARE_API_TOKEN=... node ops/cloudflare/protect.mjs --zone example.org --api-host api.example.org
// Token permissions: Zone Read, Zone WAF Write, Zone Settings Write, for this one zone.
import { parseArgs } from 'node:util';
import { pathToFileURL } from 'node:url';

const NAME = 'Drawing Studio: ';

export function wanted(apiHost) {
  if (!/^[a-z0-9-]+(\.[a-z0-9-]+)+$/.test(apiHost)) throw new Error('--api-host must be a lowercase hostname');
  const api = `http.host eq "${apiHost}"`;
  return {
    rules: {
      http_request_firewall_custom: [{
        // Not a redirect: a client that follows one would send its key in clear text every time.
        description: NAME + 'API only over HTTPS', action: 'block', expression: `(${api} and not ssl)`,
      }, {
        // The backend still checks the key. This only keeps scanners and floods off the home connection.
        description: NAME + 'API only with a key or a signed link', action: 'block',
        expression: `(${api} and (not http.request.method in {"GET" "POST"} or (`
          + 'not any(http.request.headers["authorization"][*] contains "Bearer ds-") and '
          + 'not (starts_with(http.request.uri.path, "/v1/images/") and http.request.uri.query contains "signature="))))',
      }],
      // The free plan has one such rule, which can only match paths, so it also covers the workbench.
      // The limit is therefore far above a gallery that loads all its thumbnails at once.
      http_ratelimit: [{
        description: NAME + 'flood from one address', action: 'block',
        expression: '(starts_with(http.request.uri.path, "/v1/") or starts_with(http.request.uri.path, "/api/"))',
        ratelimit: { characteristics: ['cf.colo.id', 'ip.src'], period: 10, requests_per_period: 300, mitigation_timeout: 10 },
      }],
    },
    // These apply to every proxied host of the zone. DNS-only hosts are not affected.
    settings: {
      min_tls_version: '1.2',
      security_header: { strict_transport_security: { enabled: true, max_age: 15552000, include_subdomains: false, preload: false, nosniff: true } },
    },
  };
}

const matches = (want, have) => want && typeof want === 'object' && !Array.isArray(want)
  ? Object.entries(want).every(([key, value]) => matches(value, have?.[key]))
  : JSON.stringify(Array.isArray(want) ? [...want].sort() : want) === JSON.stringify(Array.isArray(have) ? [...have].sort() : have);

/** call(method, path, body) returns {status, result}. Rules and settings that are not ours stay as they are. */
export async function protect(call, zoneName, apiHost, { apply = false, log = console.log } = {}) {
  if (apiHost !== zoneName && !apiHost.endsWith('.' + zoneName)) throw new Error('--api-host is not part of --zone');
  const want = wanted(apiHost);
  const zones = (await call('GET', `/zones?name=${encodeURIComponent(zoneName)}`)).result;
  if (zones.length !== 1) throw new Error(`Zone ${zoneName} not found, or the token cannot read it`);
  const zone = `/zones/${zones[0].id}`;
  let changes = 0;
  const change = async (title, before, after, method, path, body) => {
    changes += 1;
    log(`${apply ? 'changing' : 'would change'}  ${title}\n    before: ${JSON.stringify(before ?? null)}\n    after:  ${JSON.stringify(after)}`);
    if (apply) return (await call(method, path, body)).result;
  };

  for (const [phase, rules] of Object.entries(want.rules)) {
    const found = await call('GET', `${zone}/rulesets/phases/${phase}/entrypoint`);
    let ruleset = found.status === 404 ? null : found.result;
    for (const rule of rules) {
      const have = ruleset?.rules?.find(r => r.description === rule.description);
      const body = { ...rule, enabled: true };
      if (have && matches(body, have)) { log(`ok            ${rule.description}`); continue; }
      const before = have && Object.fromEntries(Object.keys(body).map(key => [key, have[key]]));
      if (have) await change(rule.description, before, body, 'PATCH', `${zone}/rulesets/${ruleset.id}/rules/${have.id}`, body);
      else if (ruleset) await change(rule.description, null, body, 'POST', `${zone}/rulesets/${ruleset.id}/rules`, body);
      else ruleset = await change(rule.description, null, body, 'POST', `${zone}/rulesets`,
        { name: 'default', kind: 'zone', phase, rules: [body] }) ?? null;
    }
  }
  for (const [name, value] of Object.entries(want.settings)) {
    const before = (await call('GET', `${zone}/settings/${name}`)).result.value;
    // TLS 1.3 is stricter than what we ask for.
    if (matches(value, before) || (name === 'min_tls_version' && before === '1.3')) log(`ok            ${name}`);
    else await change(name, before, value, 'PATCH', `${zone}/settings/${name}`, { value });
  }
  return changes;
}

async function cloudflare(method, path, body) {
  const response = await fetch('https://api.cloudflare.com/client/v4' + path, {
    method, body: body && JSON.stringify(body), signal: AbortSignal.timeout(20000),
    headers: { Authorization: `Bearer ${process.env.CLOUDFLARE_API_TOKEN}`, 'Content-Type': 'application/json' },
  });
  const data = await response.json().catch(() => ({}));
  // Only a phase without any rules may be missing.
  if (!data.success && !(method === 'GET' && response.status === 404 && path.endsWith('/entrypoint'))) {
    throw new Error(`${method} ${path.replace(/[0-9a-f]{32}/g, '…')}: HTTP ${response.status} ${JSON.stringify(data.errors ?? '')}`);
  }
  return { status: response.status, result: data.result };
}

if (import.meta.url === pathToFileURL(process.argv[1] ?? '').href) {
  const { values } = parseArgs({ options: { zone: { type: 'string' }, 'api-host': { type: 'string' }, apply: { type: 'boolean' } } });
  if (!values.zone || !values['api-host'] || !process.env.CLOUDFLARE_API_TOKEN) {
    console.error('Usage: CLOUDFLARE_API_TOKEN=... node protect.mjs --zone example.org --api-host api.example.org [--apply]');
    process.exit(2);
  }
  const changes = await protect(cloudflare, values.zone, values['api-host'], { apply: values.apply });
  console.log(changes ? `${changes} change(s)${values.apply ? ' made' : '. Nothing was changed. Add --apply to make them.'}` : 'Everything is in place.');
}
