import React, { useEffect, useState } from 'react';
import { Download, KeyRound, ShieldCheck } from 'lucide-react';
import { api, post, saveBlobDownload } from '../api';
import { Button, ErrorBox, Field } from '../ui';

// A new or imported key lives only in this component's state, never in browser storage.
export default function EncryptionPanel({ refresh, setNotice }) {
  const [status, setStatus] = useState(null);
  const [created, setCreated] = useState(null);
  const [saved, setSaved] = useState(false);
  const [mode, setMode] = useState('');
  const [input, setInput] = useState('');
  const [error, setError] = useState('');
  const [busy, setBusy] = useState(false);
  const migrating = status?.migration?.running;

  const act = async fn => {
    setBusy(true);
    setError('');
    try {
      await fn();
    } catch (e) {
      setError(e.message);
    } finally {
      setBusy(false);
    }
  };
  const load = async () => setStatus(await api('/api/encryption'));

  useEffect(() => {
    load().catch(e => setError(e.message));
  }, []);
  useEffect(() => {
    if (!migrating) return undefined;
    const timer = setInterval(() => load().catch(() => {}), 2000);
    return () => clearInterval(timer);
  }, [migrating]);

  const close = () => {
    setMode('');
    setCreated(null);
    setSaved(false);
    setInput('');
  };
  const enable = backup => act(async () => {
    setStatus(await post('/api/encryption/key', { backup }));
    close();
    await refresh(['settings']);
    setNotice('加密密钥已启用，等待中的作品会自动归档');
  });
  const generate = () => act(async () => {
    close();
    setCreated(await post('/api/encryption/generate'));
    setMode('generate');
  });
  const migrate = () => {
    if (!confirm('将旧作品加密后重新上传，再把 Drive 中的明文移入回收站。过程中会逐个下载旧作品。开始迁移？')) return;
    act(async () => setStatus(await post('/api/encryption/migrate')));
  };

  const { migration = {}, keys = [], missing_keys: missing = [] } = status || {};
  return (
    <section className="stack">
      <h3>作品加密</h3>
      {status && (status.configured ? (
        <p className="muted small">
          <ShieldCheck size={14} style={{ display: 'inline', verticalAlign: '-2px' }} /> 已配置 · 密钥标识 <code>{status.key_id}</code>
          {status.waiting > 0 && ` · ${status.waiting} 项作品等待归档`}
        </p>
      ) : (
        <p className="muted small">
          未配置。新作品只保存在服务器本机，不会以明文上传到 Drive。
          {status.waiting > 0 && `目前有 ${status.waiting} 项作品等待归档。`}
        </p>
      ))}
      <p className="muted small">
        <strong>密钥丢失后，Drive 中的加密作品无法恢复。</strong>服务器不会再次显示密钥，请离线保存每一份备份。更换密钥后，旧作品仍需要旧密钥。
      </p>
      {keys.length > 1 && <p className="muted small">仍在使用的旧密钥：{keys.slice(1).map(k => `${k.id}（${k.works} 项）`).join('、')}</p>}
      {missing.length > 0 && <ErrorBox error={`缺少密钥，以下作品无法打开：${missing.map(k => `${k.id}（${k.works} 项）`).join('、')}。请导入对应备份。`} />}

      <div className="row wrap" style={{ gap: '8px' }}>
        <Button disabled={busy || migrating} onClick={generate}><KeyRound size={15} />{status?.configured ? '生成新密钥' : '生成密钥'}</Button>
        <Button disabled={busy || migrating} onClick={() => { close(); setMode('import'); }}>导入密钥备份</Button>
        {status?.configured && status.plaintext > 0 && !migrating && (
          <Button disabled={busy} onClick={migrate}>加密 {status.plaintext} 项旧作品</Button>
        )}
      </div>

      {mode === 'generate' && created && (
        <div className="key-reveal">
          <small>新密钥 {created.key_id} 尚未启用，仅本次显示。请先保存备份。</small>
          <code>{created.backup.trim().split('\n').pop()}</code>
          <Button onClick={() => act(() => saveBlobDownload(new Blob([created.backup], { type: 'text/plain' }), `drawing-studio-${created.key_id}.agekey`))}>
            <Download size={15} />下载备份文件
          </Button>
          <label className="row" style={{ gap: '8px', cursor: 'pointer' }}>
            <input type="checkbox" checked={saved} onChange={e => setSaved(e.target.checked)} />
            <span>我已离线保存备份，并知道丢失后无法恢复作品</span>
          </label>
          <div className="row wrap" style={{ gap: '8px' }}>
            <Button primary disabled={busy || !saved} onClick={() => enable(created.backup)}>启用密钥</Button>
            <Button onClick={close}>取消</Button>
          </div>
        </div>
      )}

      {mode === 'import' && (
        <div className="key-reveal">
          <Field label="选择备份文件">
            <input type="file" accept=".agekey,.txt" onChange={e => { const file = e.target.files[0]; if (file) act(async () => setInput(await file.text())); }} />
          </Field>
          <Field label="或粘贴密钥" hint="导入的密钥会成为当前密钥，用于加密之后的作品。">
            <textarea className="code" value={input} onChange={e => setInput(e.target.value)} placeholder="AGE-SECRET-KEY-1…" autoComplete="off" autoCapitalize="off" spellCheck={false} />
          </Field>
          <div className="row wrap" style={{ gap: '8px' }}>
            <Button primary disabled={busy || !input.trim()} onClick={() => enable(input)}>导入并启用</Button>
            <Button onClick={close}>取消</Button>
          </div>
        </div>
      )}

      {migrating && <p className="muted small" role="status">正在加密旧作品：{migration.done + migration.failed} / {migration.total || '…'}</p>}
      {!migrating && migration.total > 0 && (
        <p className="muted small" role="status">
          上次迁移完成 {migration.done} 项{migration.failed > 0 && `，失败 ${migration.failed} 项，可再次开始以继续`}。
          明文已移入 Drive 回收站，确认作品正常后请到 Drive 清空回收站。永久删除会一并移除文件的历史版本。
        </p>
      )}
      {!migrating && <ErrorBox error={migration.error} />}
      <ErrorBox error={error} />
    </section>
  );
}
