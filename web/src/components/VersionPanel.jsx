import React, { useEffect, useState } from 'react';
import { api } from '../api';
import { ErrorBox } from '../ui';
import { BUILD, shortCommit, updateSummary } from '../release';

function Commit({ value }) {
  const label = <code>{shortCommit(value)}</code>;
  if (!value || !BUILD.repository) return label;
  return <a href={`https://github.com/${BUILD.repository}/commit/${value}`} target="_blank" rel="noreferrer">{label}</a>;
}

export default function VersionPanel() {
  const [server, setServer] = useState(null);
  const [error, setError] = useState('');

  useEffect(() => {
    const load = () => api('/api/system/version').then(value => { setServer(value); setError(''); }).catch(e => setError(e.message));
    load();
    const timer = setInterval(load, 30000);
    return () => clearInterval(timer);
  }, []);

  const summary = server && updateSummary(server);
  return (
    <section className="stack">
      <h3>版本</h3>
      <div className="row between"><span>网页</span><Commit value={BUILD.commit} /></div>
      <div className="row between"><span>后端</span>{server ? <Commit value={server.commit} /> : <span className="muted">…</span>}</div>
      {summary && <p className={summary.tone === 'warn' ? 'small' : 'muted small'} role="status">{summary.text}</p>}
      {server?.update?.checked_at && <p className="muted small">上次检查：{new Date(server.update.checked_at * 1000).toLocaleString()}</p>}
      <ErrorBox error={error} />
    </section>
  );
}
