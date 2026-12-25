import React, { useCallback, useEffect, useRef, useState } from 'react';
import { CloudOff, LogIn, PenLine, RefreshCw, ShieldCheck } from 'lucide-react';
import App from './App';
import { api, post } from './api';
import { Button, ErrorBox } from './ui';
import { serviceError } from './connection';
import { backendTooOld } from './release';

function PasswordLogin({ onSuccess }) {
  const [password, setPassword] = useState('');
  const [error, setError] = useState('');
  const [busy, setBusy] = useState(false);
  const bridge = window.DrawingStudioAndroid;
  const login = async event => {
    event.preventDefault();
    setBusy(true);
    setError('');
    try {
      await post('/api/auth/login', { password });
      setPassword('');
      await onSuccess();
    } catch (e) {
      setError(e.message);
    } finally {
      setBusy(false);
    }
  };
  return (
    <form className="login-card" onSubmit={login}>
      <span className="brand-mark"><PenLine size={22} /></span>
      <h2>欢迎回到 Drawing Studio</h2>
      <p className="muted">输入管理员密码，打开你的私人工作台。</p>
      <label className="field">
        <span>管理员密码</span>
        <input type="password" autoComplete="current-password" value={password} onChange={e => setPassword(e.target.value)} required autoFocus />
      </label>
      <ErrorBox error={error} />
      <Button primary type="submit" disabled={busy}>
        <LogIn size={17} />{busy ? '正在登录…' : '进入工作台'}
      </Button>
      {bridge?.getLocalAdminPassword?.() && (
        <Button onClick={() => setPassword(bridge.getLocalAdminPassword())}>一键填入本机初始密码</Button>
      )}
      {bridge?.openServerSettings && <Button onClick={() => bridge.openServerSettings()}>切换运行模式 / 服务器</Button>}
    </form>
  );
}

const demo = { authenticated: true, mode: 'demo', role: 'admin', user_id: 'demo' };

export default function SessionGate() {
  const [session, setSession] = useState(__DEMO_MODE__ ? demo : null);
  const [phase, setPhase] = useState('checking');
  const [message, setMessage] = useState('');
  const generation = useRef(0);
  const checking = useRef(false);

  const check = useCallback(async () => {
    if (__DEMO_MODE__ || checking.current) return;
    checking.current = true;
    const current = ++generation.current;
    try {
      const info = await api('/api/auth/status');
      if (current !== generation.current) return;
      if (backendTooOld(info)) {
        setSession(null);
        setPhase('updating');
        setMessage('');
        return;
      }
      setSession(info.authenticated ? info : null);
      setPhase(info.authenticated ? 'ready' : 'local');
      setMessage('');
    } catch (error) {
      if (current !== generation.current) return;
      setSession(null);
      setPhase(error.status === 403 ? 'denied' : error.status === 401 ? 'expired' : 'offline');
      setMessage(error.message);
    } finally {
      checking.current = false;
    }
  }, []);

  useEffect(() => {
    if (__DEMO_MODE__) return;
    const visible = () => { if (document.visibilityState === 'visible') check(); };
    const refresh = event => { if (event.key === 'studio-session-changed') check(); };
    window.addEventListener('studio:unauthorized', check);
    window.addEventListener('studio:session-check', check);
    window.addEventListener('online', check);
    window.addEventListener('pageshow', visible);
    window.addEventListener('storage', refresh);
    document.addEventListener('visibilitychange', visible);
    check();
    return () => {
      window.removeEventListener('studio:unauthorized', check);
      window.removeEventListener('studio:session-check', check);
      window.removeEventListener('online', check);
      window.removeEventListener('pageshow', visible);
      window.removeEventListener('storage', refresh);
      document.removeEventListener('visibilitychange', visible);
    };
  }, [check]);

  useEffect(() => {
    if (phase === 'offline' || phase === 'updating') {
      const retry = setInterval(check, 8000);
      return () => clearInterval(retry);
    }
    if (!session?.expires_at) return;
    const expires = setTimeout(check, Math.min(2147483647, Math.max(1000, session.expires_at * 1000 - Date.now() + 300)));
    return () => clearTimeout(expires);
  }, [phase, session, check]);

  const logout = async () => {
    generation.current++;
    setSession(null);
    setPhase('checking');
    try {
      await post('/api/auth/logout');
    } catch (error) {
      if (session.mode !== 'access') {
        setPhase('offline');
        setMessage(error.message);
        return;
      }
    }
    try { localStorage.setItem('studio-session-changed', String(Date.now())); } catch {}
    if (session.mode === 'access') window.location.replace('/cdn-cgi/access/logout');
    else setPhase('local');
  };

  if (session) return <App key={session.user_id + session.role} session={session} onLogout={logout} />;
  const offline = phase === 'offline';
  const updating = phase === 'updating';
  const denied = phase === 'denied';
  return (
    <main className="login-backdrop">
      {phase === 'local' ? <PasswordLogin onSuccess={check} /> : phase === 'checking' ? (
        <p role="status">正在连接工作台…</p>
      ) : (
        <section className="login-card" aria-live="polite">
          <span className="brand-mark">{offline ? <CloudOff size={22} /> : updating ? <RefreshCw size={22} /> : <ShieldCheck size={22} />}</span>
          <h2>{offline ? '工作台暂时离线' : updating ? '后端正在更新' : denied ? '当前账号没有访问权限' : '登录已过期'}</h2>
          <p className="muted">
            {offline ? message || serviceError(0) : updating ? '网页已是新版本，正在等待 Mac 上的后端完成更新。更新后会自动进入，任务和作品不受影响。' : denied ? '请使用已获邀请的邮箱登录，或联系工作台管理员。' : '请重新通过 Cloudflare Access 验证身份，继续使用工作台。'}
          </p>
          {offline || updating ? <Button primary onClick={check}><RefreshCw size={16} />重新连接</Button> :
            <Button primary onClick={() => window.location.replace(denied ? '/cdn-cgi/access/logout' : '/')}>
              <LogIn size={16} />{denied ? '切换账号' : '重新登录'}
            </Button>}
          <a className="privacy-link" href="/privacy">隐私说明</a>
        </section>
      )}
    </main>
  );
}
