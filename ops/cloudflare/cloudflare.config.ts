// cf deploy ../../web/dist — static assets only. DNS points to the named Tunnel.
// Only these paths go to Workers. The API, SSE and ComfyUI go straight to the origin.
const host = process.env.DRAWING_HOST?.trim().toLowerCase();
if (!host || !/^[a-z0-9-]+(?:\.[a-z0-9-]+){2,}$/.test(host)) {
  throw new Error('Set DRAWING_HOST to the workbench hostname (without scheme or path).');
}

const paths = ['/', '/index.html*', '/assets/*', '/manifest.webmanifest*', '/icon-*', '/privacy*'];
export default {
  worker: {
    name: 'drawing-studio',
    compatibilityDate: '2026-12-01',
    workersDev: false,
    previewUrls: false,
    assets: { htmlHandling: 'drop-trailing-slash', notFoundHandling: 'none' },
    triggers: paths.map(path => ({ type: 'fetch', pattern: host + path, zone: host.slice(host.indexOf('.') + 1) })),
  },
};
