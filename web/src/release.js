/* global __BUILD__ */
// Vite replaces __BUILD__. Number is the count of commits on main, so builds can be compared.
export const BUILD = typeof __BUILD__ === 'undefined' ? { commit: '', number: 0, repository: '' } : __BUILD__;

// The web app is published immediately, the Mac may follow later. When a page starts to need a
// new endpoint, raise this together with API_LEVEL in backend/release.py. An older backend then
// shows a short waiting page instead of failing requests.
export const REQUIRED_API_LEVEL = 0;

export function backendTooOld(info, required = REQUIRED_API_LEVEL) {
  return (info?.api_level || 0) < required;
}

export const shortCommit = commit => (commit || '').slice(0, 7) || '未知';

const REASONS = {
  model_download: '模型正在下载',
  model_sync: '模型正在同步',
  gpu: 'GPU 正在启动或关闭',
  task_submit: '任务正在提交',
  encryption: '旧作品正在加密',
  video: '视频正在处理',
  requests: '有请求尚未完成',
};

export function updateSummary(server, build = BUILD, now = Date.now()) {
  if (!server?.automatic) return { tone: 'muted', text: '此部署未启用自动更新。' };
  const update = server.update || {};
  const age = update.checked_at ? now / 1000 - update.checked_at : Infinity;
  // The page itself comes from main, so it can be newer than the last check on the Mac.
  const newest = Math.max(update.latest?.number || 0, build.number || 0);
  const behind = Math.max(0, newest - (update.deployed?.number || 0));
  const count = behind ? `落后 ${behind} 个提交。` : '';
  if (age > 900) return { tone: 'warn', behind, text: `${count}Mac 已超过 15 分钟没有检查更新，请查看更新服务。` };
  switch (update.state) {
    case 'failed':
      return { tone: 'warn', behind, text: `${count}新版本启动失败，已退回当前版本。修复并合并后会再次更新。` };
    case 'rejected':
      return { tone: 'warn', behind, text: `${count}新版本未通过来源校验，没有安装。` };
    case 'offline':
      return { tone: 'warn', behind, text: `${count}暂时无法连接 GitHub，恢复后会自动更新。` };
    case 'waiting': {
      const reasons = (update.reasons || []).map(r => REASONS[r] || r).join('、');
      return { tone: 'muted', behind, text: `${count}等待空闲后更新${reasons ? `：${reasons}` : ''}。` };
    }
    default:
      return behind ? { tone: 'muted', behind, text: `${count}几分钟内会自动更新。` } : { tone: 'ok', behind, text: '已是最新版本。' };
  }
}
