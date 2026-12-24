export function serviceError(status) {
  // These can be HTML responses from Cloudflare even when the origin is down.
  if (status === 413) return '文件超过上传限制。请压缩文件后再试（Cloudflare 免费版每次请求最多 100 MB，包含表单数据）。';
  if (status === 524) return '等待后端响应超时。操作可能仍在进行，请先查看任务或图库，避免重复提交。';
  if (!status || [502, 503, 504, 530].includes(status) || (status >= 520 && status <= 526)) {
    return '工作台暂时无法连接后端。请检查网络、Mac 服务和 Cloudflare Tunnel。连接恢复后会自动刷新。';
  }
  return '';
}
