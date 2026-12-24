import { serviceError } from './connection.js';
export const IS_DEMO = __DEMO_MODE__;
export const resetDemo = async () => {
  if (__DEMO_MODE__) {
    const m = await import('./demoApi.js');
    m.resetDemoState();
  }
};
export const list = value => Array.isArray(value) ? value : (value?.items || value?.data || []);
export const enc = value => encodeURIComponent(value);
// Access redirects a stale browser session to another origin. Inspect the redirect
// before fetch follows it, otherwise browsers report only a generic CORS failure.
export async function studioFetch(path, options = {}) {
  const statusRequest = path === '/api/auth/status';
  let response;
  try {
    response = await fetch(path, { credentials: 'include', ...options, redirect: 'manual' });
  } catch (error) {
    if (error.name === 'AbortError' && options.signal) throw error;
    if (!statusRequest) window.dispatchEvent(new Event('studio:session-check'));
    throw new Error(serviceError(0));
  }
  const html = response.headers.get('content-type')?.includes('text/html');
  if (response.type === 'opaqueredirect' || response.status === 401 || (html && [200, 403].includes(response.status))) {
    if (!statusRequest && path !== '/api/auth/login') window.dispatchEvent(new Event('studio:unauthorized'));
    if (response.type === 'opaqueredirect' || html) {
      throw Object.assign(new Error('请重新通过 Cloudflare Access 登录。'), { status: response.status === 403 ? 403 : 401 });
    }
  }
  if (!statusRequest && response.status >= 500 && html) window.dispatchEvent(new Event('studio:session-check'));
  return response;
}

export async function api(path, options = {}) {
  if (__DEMO_MODE__) {
    const m = await import('./demoApi.js');
    return m.demoApi(path, options);
  }
  const timeout = path === '/api/auth/status' ? 12000 : path === '/api/runtime' ? 20000 : 0;
  const controller = timeout ? new AbortController() : null;
  const timer = controller ? setTimeout(() => controller.abort(), timeout) : null;
  try {
    const response = await studioFetch(path, {
      ...(controller ? { signal: controller.signal } : {}),
      ...options,
      headers: { ...(options.body && !(options.body instanceof FormData) ? { 'Content-Type': 'application/json' } : {}), ...options.headers },
    });
    const isJson = response.headers.get('content-type')?.includes('application/json');
    const data = response.status === 204 ? null : isJson ? await response.json() : await response.text();
    if (!response.ok) {
      const detail = data?.detail ?? data?.error?.message ?? data?.message;
      const message = typeof detail === 'string' ? detail : detail ? JSON.stringify(detail) :
        serviceError(response.status) || `请求失败（HTTP ${response.status}）`;
      throw Object.assign(new Error(message), { status: response.status });
    }
    if (!isJson && response.status !== 204) throw new Error('后端返回了非 JSON 内容，请检查 API 代理配置。');
    return data;
  } catch (error) {
    if (controller?.signal.aborted) throw new Error(serviceError(0));
    throw error;
  } finally {
    if (timer) clearTimeout(timer);
  }
}
export const post = (path,body={}) => api(path,{method:'POST',body:JSON.stringify(body)});
export const patch = (path,body) => api(path,{method:'PATCH',body:JSON.stringify(body)});
export const remove = path => api(path,{method:'DELETE'});
export async function upload(file) {
  if (__DEMO_MODE__) {
    const m = await import('./demoApi.js');
    return m.demoUpload(file);
  }
  const body=new FormData();body.append('file',file);return api('/api/uploads',{method:'POST',body});
}
function readBlobAsBase64(blob) {
  return new Promise((resolve, reject) => {
    const reader = new FileReader();
    reader.onerror = () => reject(new Error('读取下载文件数据失败'));
    reader.onload = () => {
      const result = String(reader.result || '');
      const comma = result.indexOf(',');
      resolve(comma >= 0 ? result.slice(comma + 1) : result);
    };
    reader.readAsDataURL(blob);
  });
}

export async function saveBlobDownload(blob, name = 'drawing-studio.png') {
  const filename = name || 'drawing-studio.png';
  const bridge = typeof window !== 'undefined' ? window.DrawingStudioAndroid : null;
  if (bridge && typeof bridge.saveBase64File === 'function') {
    const base64 = await readBlobAsBase64(blob);
    const mimeType = blob.type || 'application/octet-stream';
    const chunkSize = 262144;
    if (base64.length > chunkSize && typeof bridge.beginSaveFile === 'function' && typeof bridge.appendSaveFileChunk === 'function' && typeof bridge.finishSaveFile === 'function') {
      const transferId = `${Date.now()}-${Math.random().toString(36).slice(2, 8)}`;
      const ok = bridge.beginSaveFile(transferId, filename, mimeType);
      if (ok !== false) {
        for (let i = 0; i < base64.length; i += chunkSize) {
          bridge.appendSaveFileChunk(transferId, base64.slice(i, i + chunkSize));
        }
        bridge.finishSaveFile(transferId);
        return;
      }
    }
    bridge.saveBase64File(base64, filename, mimeType);
    return;
  }
  const url = URL.createObjectURL(blob);
  const a = document.createElement('a');
  a.href = url;
  a.download = filename;
  a.click();
  setTimeout(() => URL.revokeObjectURL(url), 10000);
}

export async function download(path, name) {
  if (__DEMO_MODE__) {
    const m = await import('./demoApi.js');
    return m.demoDownload(path, name);
  }
  const response = await studioFetch(path);
  if (!response.ok) {
    let detail;
    try { detail = (await response.json()).detail; } catch {}
    throw new Error(detail || `下载失败（HTTP ${response.status}）`);
  }
  await saveBlobDownload(await response.blob(), name || 'drawing-studio.png');
}
