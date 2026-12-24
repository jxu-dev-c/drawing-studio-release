import React, { useState, useMemo, useEffect } from 'react';
import {
  Search, Star, Download, Cloud, RefreshCw, ArrowUpRight, Pencil, Trash2,
  HardDrive, Upload, X, CheckSquare, ChevronDown, ChevronUp, Sparkles, Check, RotateCcw,
} from 'lucide-react';
import { api, post, patch, remove, enc } from '../api';
import { Button, IconButton, Field, NumberField, Cover, Empty, ErrorBox, Modal, Status, TaskStatus, TaskProgress, taskStage, words, formatSize, Fold } from '../ui';
import { sortModelsReadyFirst } from '../taskData';

const kinds = [
  ['all', '全部'],
  ['checkpoint', 'Checkpoint'],
  ['diffusion_models', 'Diffusion'],
  ['lora', 'LoRA'],
  ['text_encoders', '文本编码器'],
  ['vae', 'VAE'],
  ['seedvr2', 'SeedVR2'],
  ['upscale_models', '超分 / 补帧'],
  ['llm', 'LLM 大模型'],
  ['other', '其他'],
];

const kindMap = {
  checkpoints: 'checkpoint',
  checkpoint: 'checkpoint',
  diffusion_models: 'diffusion_models',
  unet: 'diffusion_models',
  loras: 'lora',
  lora: 'lora',
  text_encoders: 'text_encoders',
  clip: 'text_encoders',
  clip_vision: 'text_encoders',
  vae: 'vae',
  seedvr2: 'seedvr2',
  SEEDVR2: 'seedvr2',
  upscale: 'upscale_models',
  upscale_models: 'upscale_models',
  latent_upscale_models: 'upscale_models',
  vfi_models: 'upscale_models',
  llm: 'llm',
  embeddings: 'other',
};

const ALL_DRIVE_KINDS = [
  ['checkpoints', 'checkpoints (SD/Illustrious 底模)'],
  ['diffusion_models', 'diffusion_models (MOSS/Anima/H3/Krea2)'],
  ['loras', 'loras (风格/加速 LoRA)'],
  ['text_encoders', 'text_encoders (Qwen/CLIP 文本编码器)'],
  ['vae', 'vae (VAE 模型)'],
  ['seedvr2', 'seedvr2 (SeedVR2 精修模型)'],
  ['latent_upscale_models', 'latent_upscale_models (潜空间放大)'],
  ['vfi_models', 'vfi_models (RIFE 视频补帧)'],
  ['upscale_models', 'upscale_models (ESRGAN 放大)'],
  ['controlnet', 'controlnet'],
  ['embeddings', 'embeddings'],
  ['llm', 'llm (GGUF / NInfer 大模型权重)'],
];

const kindOf = m => kindMap[m.kind] || m.kind || 'other';
const isSyncingStage = stage => ['queued_sync', 'downloading', 'verifying', 'syncing'].includes(stage);
const isDlActive = st => ['queued', 'probing', 'downloading', 'uploading'].includes(st);

function dlStatusLabel(status) {
  return ({
    queued: '排队中',
    probing: '探测校验',
    downloading: '直传中',
    uploading: 'Drive 确认中',
    completed: '已入库',
    error: '失败',
    cancelled: '已取消',
  })[status] || status || '未知';
}

export default function Models({
  admin,
  models,
  modelDownloads = [],
  settings,
  workflows,
  onUse,
  refresh,
  error,
  setNotice,
  pendingAutoGen,
  cancelPendingAutoGen,
  navigate,
}) {
  const [kind, setKind] = useState('all');
  const [q, setQ] = useState('');
  const [favorite, setFavorite] = useState(false);
  const [status, setStatus] = useState('');
  const [tag, setTag] = useState('');
  const [scanning, setScanning] = useState(false);
  const [pendingIds, setPendingIds] = useState(() => new Set());
  const [batchMode, setBatchMode] = useState(false);
  const [selectedIds, setSelectedIds] = useState([]);
  const [actionError, setError] = useState('');
  const [edit, setEdit] = useState(null);
  const [workflowOpen, setWorkflowOpen] = useState(false);
  const [syncingWorkflows, setSyncingWorkflows] = useState(false);
  const [syncQueueOpen, setSyncQueueOpen] = useState(false);
  const [downloadModalOpts, setDownloadModalOpts] = useState(null);

  useEffect(() => {
    if (!admin) return;
    const onOpenDl = e => {
      setDownloadModalOpts(e?.detail || { tab: 'catalog' });
    };
    window.addEventListener('studio:open-model-download', onOpenDl);
    return () => window.removeEventListener('studio:open-model-download', onOpenDl);
  }, [admin]);

  const setIdPending = (id, on) => {
    setPendingIds(prev => {
      const next = new Set(prev);
      if (on) next.add(id);
      else next.delete(id);
      return next;
    });
  };

  const modelAction = async (id, fn) => {
    setIdPending(id, true);
    setError('');
    try {
      await fn();
      await refresh(['models']);
    } catch (e) {
      setError(e.message);
    } finally {
      setIdPending(id, false);
    }
  };

  const dlAction = async (fn, successMsg = '') => {
    setError('');
    try {
      await fn();
      await refresh(['model_downloads', 'models']);
      if (successMsg) setNotice?.(successMsg);
    } catch (e) {
      setError(e.message);
    }
  };

  const scanModels = async () => {
    setScanning(true);
    setError('');
    try {
      await post('/api/models/scan');
      await refresh(['models']);
      setNotice?.('Drive 模型索引已更新');
    } catch (e) {
      setError(e.message);
    } finally {
      setScanning(false);
    }
  };

  const batchSync = async () => {
    if (!selectedIds.length) return;
    setError('');
    try {
      const res = await post('/api/models/sync-batch', { ids: selectedIds });
      setBatchMode(false);
      setSelectedIds([]);
      await refresh(['models']);
      setNotice?.(`已加入同步队列 ${res.started?.length || selectedIds.length} 个模型（默认并发 2 个）`);
    } catch (e) {
      setError(e.message);
    }
  };

  const syncDefaultWorkflows = async () => {
    setSyncingWorkflows(true);
    setError('');
    try {
      const res = await post('/api/workflows/sync-defaults');
      await refresh(['workflows']);
      if (res?.added?.length) {
        setNotice?.(`已增量同步 ${res.added.length} 个官方预置工作流：${res.added.join('、')}`);
      } else {
        setNotice?.('官方预置工作流已是最新（未覆盖任何自定义修改）');
      }
    } catch (e) {
      setError(e.message);
    } finally {
      setSyncingWorkflows(false);
    }
  };

  const tags = useMemo(() => [...new Set(models.flatMap(m => words(m.tags)))], [models]);
  const syncingModels = useMemo(
    () =>
      models
        .filter(m => isSyncingStage(taskStage(m)))
        .sort((a, b) => {
          const rank = item => (['downloading', 'verifying', 'syncing'].includes(taskStage(item)) ? 0 : 1);
          return rank(a) - rank(b);
        }),
    [models],
  );
  const sortedDownloads = useMemo(
    () =>
      [...modelDownloads].sort((a, b) => {
        const ra = isDlActive(a.status) ? 0 : 1;
        const rb = isDlActive(b.status) ? 0 : 1;
        if (ra !== rb) return ra - rb;
        return Number(b.created_at || 0) - Number(a.created_at || 0);
      }),
    [modelDownloads],
  );

  const filtered = useMemo(
    () =>
      sortModelsReadyFirst(
        models.filter(
          m =>
            (kind === 'all' || kindOf(m) === kind) &&
            (!favorite || m.favorite) &&
            (!status || taskStage(m) === status) &&
            (!tag || words(m.tags).includes(tag)) &&
            JSON.stringify(m).toLowerCase().includes(q.toLowerCase()),
        ),
        taskStage,
      ),
    [models, kind, favorite, status, tag, q],
  );

  return (
    <div className="stack">
      <div className="tabs scroll">
        {kinds.map(([id, n]) => (
          <button key={id} type="button" className={kind === id ? 'active' : ''} onClick={() => setKind(id)}>
            {n}
          </button>
        ))}
      </div>

      <div className="toolbar">
        <div className="search">
          <Search size={17} />
          <input value={q} onChange={e => setQ(e.target.value)} placeholder="搜索模型名称、家族、触发词" />
        </div>
        <IconButton icon={Star} label={favorite ? '显示全部模型' : '仅看收藏模型'} aria-pressed={favorite} onClick={() => setFavorite(!favorite)} />
      </div>

      <div className="row between wrap" style={{ gap: '8px' }}>
        <div className="filter-row" style={{ flex: 1 }}>
          <select aria-label="存储状态" value={status} onChange={e => setStatus(e.target.value)}>
            <option value="">全部状态</option>
            <option value="drive">仅 Drive</option>
            <option value="queued_sync">排队同步中</option>
            <option value="downloading">下载中</option>
            <option value="verifying">校验中</option>
            <option value="ready">已就绪</option>
            <option value="error">异常</option>
          </select>
          <select aria-label="模型标签" value={tag} onChange={e => setTag(e.target.value)}>
            <option value="">全部标签</option>
            {tags.map(t => <option key={t}>{t}</option>)}
          </select>
        </div>

        {admin && <div className="row wrap" style={{ gap: '8px' }}>
          <a
            href={settings.drive_folder_url || undefined}
            target="_blank"
            rel="noreferrer"
            className={`button ${!settings.drive_folder_url ? 'disabled' : ''}`}
            aria-disabled={!settings.drive_folder_url}
          >
            <Cloud size={15} />
            Drive 文件夹
            <ArrowUpRight size={14} />
          </a>
          <Button onClick={() => { setBatchMode(v => !v); setSelectedIds([]); }}>
            <CheckSquare size={15} />
            {batchMode ? '退出批量' : '批量多选同步'}
          </Button>
          <Button onClick={scanModels} disabled={scanning}>
            <RefreshCw size={15} />
            {scanning ? '扫描中…' : '扫描新模型'}
          </Button>
          <Button primary onClick={() => setDownloadModalOpts({ tab: 'catalog', category: kind === 'llm' ? 'llm' : 'all' })}>
            <Download size={15} />
            下载模型到 Drive
          </Button>
        </div>}
      </div>

      {admin && pendingAutoGen && (
        <div className="autogen-banner row between wrap" role="status" style={{ gap: '8px' }}>
          <span className="small">
            <strong>同步完成后将自动生成：</strong>
            {pendingAutoGen.title}（已就绪{' '}
            {pendingAutoGen.modelIds.filter(id => taskStage(models.find(m => m.id === id)) === 'ready').length}/
            {pendingAutoGen.modelIds.length}）
          </span>
          {cancelPendingAutoGen && (
            <Button className="mini-btn" onClick={cancelPendingAutoGen}>
              取消自动提交
            </Button>
          )}
        </div>
      )}

      {/* Drive Download Queue Panel */}
      {admin && sortedDownloads.length > 0 && (
        <section className="download-queue-panel">
          <div className="row between wrap" style={{ gap: '8px', marginBottom: '8px' }}>
            <div className="row wrap" style={{ gap: '6px', alignItems: 'center' }}>
              <strong>Drive 下载队列（共 {sortedDownloads.length} 项）</strong>
              <span className="muted small">
                进行中 {sortedDownloads.filter(j => isDlActive(j.status)).length} · 已入库 {sortedDownloads.filter(j => j.status === 'completed').length}
              </span>
            </div>
            {sortedDownloads.some(j => !isDlActive(j.status)) && (
              <Button
                className="mini-btn"
                onClick={() => dlAction(() => remove('/api/models/downloads/completed'), '已清理已结束下载记录')}
              >
                清理已结束
              </Button>
            )}
          </div>
          <div className="sync-queue-list scrollable">
            {sortedDownloads.slice(0, 15).map(j => {
              const active = isDlActive(j.status);
              const speedMb = j.speed_bps ? (Number(j.speed_bps) / 1048576).toFixed(1) : '';
              return (
                <div key={j.id} className="sync-queue-item">
                  <div className="row between wrap" style={{ gap: '8px' }}>
                    <div className="row wrap" style={{ gap: '6px', alignItems: 'center', minWidth: 0 }}>
                      <strong className="truncate">{j.filename}</strong>
                      <span className="pill tone-muted">{j.kind}</span>
                      <span className="pill tone-info">{j.mode === 'colab' ? 'Colab 极速' : '零盘直传 · 0 CU'}</span>
                      {j.skipped && <span className="pill tone-ok">Drive 已存在跳过</span>}
                    </div>
                    <div className="row" style={{ gap: '6px', flexShrink: 0 }}>
                      <span className={`pill ${j.status === 'completed' ? 'tone-ok' : j.status === 'error' ? 'tone-warn' : 'tone-muted'}`}>
                        {dlStatusLabel(j.status)}
                      </span>
                      {active ? (
                        <Button className="mini-btn" onClick={() => dlAction(() => post(`/api/models/downloads/${enc(j.id)}/cancel`))}>
                          <X size={13} />
                          取消
                        </Button>
                      ) : (
                        <>
                          {['error', 'cancelled'].includes(j.status) && (
                            <Button className="mini-btn" onClick={() => dlAction(() => post(`/api/models/downloads/${enc(j.id)}/retry`), '已重新加入下载队列')}>
                              <RotateCcw size={13} />
                              重试
                            </Button>
                          )}
                          <Button className="mini-btn" onClick={() => dlAction(() => remove(`/api/models/downloads/${enc(j.id)}`))}>
                            <Trash2 size={13} />
                          </Button>
                        </>
                      )}
                    </div>
                  </div>
                  {(active || j.status === 'completed') && (
                    <div className="row between" style={{ gap: '8px', alignItems: 'center' }}>
                      <progress max="100" value={Number(j.progress || 0)} style={{ flex: 1 }} />
                      <small className="muted" style={{ flexShrink: 0 }}>
                        {j.total_bytes > 0 ? `${formatSize(j.downloaded_bytes)} / ${formatSize(j.total_bytes)}` : formatSize(j.downloaded_bytes)}
                        {speedMb ? ` · ${speedMb} MB/s` : ''}
                        {j.eta_seconds ? ` · 约 ${j.eta_seconds}s` : ''}
                      </small>
                    </div>
                  )}
                  {j.error && <p className="error-text" style={{ margin: 0 }}>{j.error}</p>}
                </div>
              );
            })}
          </div>
        </section>
      )}

      {/* Active concurrent sync queue panel (collapsible + scrollable) */}
      {admin && syncingModels.length > 0 && (() => {
        const activeDownloads = syncingModels.filter(m => ['downloading', 'verifying', 'syncing'].includes(taskStage(m)));
        const queuedCount = syncingModels.length - activeDownloads.length;
        const autoExpand = syncingModels.length <= 3;
        const expanded = autoExpand || syncQueueOpen;
        const visibleItems = expanded ? syncingModels : (activeDownloads.length > 0 ? activeDownloads : syncingModels.slice(0, 2));
        return (
          <section className="sync-queue-panel">
            <div className="row between wrap" style={{ gap: '8px', marginBottom: '8px' }}>
              <div className="row wrap" style={{ gap: '6px', alignItems: 'center' }}>
                <strong>GPU 同步队列（共 {syncingModels.length} 项）</strong>
                <span className="muted small">
                  下载中 {activeDownloads.length} · 待下载 / 排队 {queuedCount}
                </span>
              </div>
              {!autoExpand && (
                <button
                  type="button"
                  className="project-toggle-btn"
                  aria-expanded={syncQueueOpen}
                  onClick={() => setSyncQueueOpen(v => !v)}
                >
                  {syncQueueOpen ? (
                    <>
                      <span>收起排队</span>
                      <ChevronUp size={14} />
                    </>
                  ) : (
                    <>
                      <span>展开全部 ({syncingModels.length})</span>
                      <ChevronDown size={14} />
                    </>
                  )}
                </button>
              )}
            </div>
            <div className={`sync-queue-list ${expanded ? 'scrollable' : ''}`}>
              {visibleItems.map(m => (
                <div key={m.id} className="sync-queue-item">
                  <div className="row between" style={{ gap: '8px' }}>
                    <span className="truncate"><strong>{m.name}</strong></span>
                    <div className="row" style={{ gap: '6px', flexShrink: 0 }}>
                      {taskStage(m) === 'queued_sync' ? <Status state="queued_sync" label="待下载 / 排队中" /> : <TaskStatus task={m} model />}
                      <Button className="mini-btn" onClick={() => modelAction(m.id, () => post(`/api/models/${enc(m.id)}/sync/cancel`))}>
                        <X size={13} />
                        取消
                      </Button>
                    </div>
                  </div>
                  <TaskProgress task={m} model />
                </div>
              ))}
            </div>
            {!expanded && queuedCount > 0 && (
              <button
                type="button"
                className="sync-queue-more"
                onClick={() => setSyncQueueOpen(true)}
              >
                还有 {syncingModels.length - visibleItems.length} 项排队等待同步 · 点击展开滑动浏览
              </button>
            )}
          </section>
        );
      })()}

      {/* Batch selection bar */}
      {admin && batchMode && (
        <div className="batch-panel row between wrap" style={{ gap: '10px' }}>
          <strong>已选中 {selectedIds.length} 个模型</strong>
          <div className="row wrap" style={{ gap: '8px' }}>
            <Button
              onClick={() => {
                const candidates = filtered.filter(m => taskStage(m) !== 'ready' && kindOf(m) !== 'llm').map(m => m.id);
                setSelectedIds(selectedIds.length === candidates.length ? [] : candidates);
              }}
            >
              全选未同步 Comfy 模型 ({filtered.filter(m => taskStage(m) !== 'ready' && kindOf(m) !== 'llm').length})
            </Button>
            <Button primary disabled={!selectedIds.length} onClick={batchSync}>
              <Download size={15} />
              批量同步到 GPU ({selectedIds.length})
            </Button>
          </div>
        </div>
      )}

      {admin && !settings.drive_folder_url && <small className="muted">提示：可在右上角设置连接 Google Drive，或直接点击上方「下载模型到 Drive」一键拉取官方模型。</small>}
      <ErrorBox error={error} retry={() => refresh(['models'])} />
      <ErrorBox error={actionError} />

      <section className="model-list">
        {filtered.length ? (
          filtered.map(m => {
            const stage = taskStage(m);
            const syncing = isSyncingStage(stage);
            const rowPending = pendingIds.has(m.id);
            const checked = selectedIds.includes(m.id);
            const mKind = kindOf(m);
            const isLlm = mKind === 'llm';
            const selectable = ['checkpoint', 'diffusion_models', 'lora', 'vae', 'upscale_models'].includes(mKind);

            return (
              <article className="model-row" key={m.id}>
                {admin && batchMode && !isLlm && (
                  <input
                    type="checkbox"
                    aria-label={`选择 ${m.name}`}
                    checked={checked}
                    onChange={() => setSelectedIds(old => (checked ? old.filter(id => id !== m.id) : [...old, m.id]))}
                    style={{ alignSelf: 'center' }}
                  />
                )}
                <Cover src={m.cover} name={m.name} />
                <div className="model-info">
                  <div className="row between" style={{ gap: '8px' }}>
                    <h3>{m.name}</h3>
                    {isLlm ? <span className="pill tone-ok">LLM 缓存</span> : <TaskStatus task={m} model />}
                  </div>
                  <p>
                    {m.family || '通用/系统'} · {m.kind || 'other'} · {formatSize(m.size)}
                  </p>
                  <TaskProgress task={m} model />
                  {m.error && <p className="error-text">{m.error}</p>}
                  <div className="model-tags">
                    {words(m.tags).map(t => <span key={t}>{t}</span>)}
                  </div>
                  <div className="model-actions">
                    {!admin ? (
                      selectable && <Button onClick={() => onUse(m)}>立即使用</Button>
                    ) : isLlm ? (
                      <Button onClick={() => navigate?.('llm')}>
                        <Sparkles size={14} />
                        前往大模型页加载
                      </Button>
                    ) : (
                      <>
                        {selectable && <Button onClick={() => onUse(m)}>立即使用</Button>}
                        {syncing ? (
                          <Button disabled={rowPending} onClick={() => modelAction(m.id, () => post(`/api/models/${enc(m.id)}/sync/cancel`))}>
                            <X size={14} />
                            {rowPending ? '取消中…' : '取消同步'}
                          </Button>
                        ) : (
                          <Button disabled={rowPending} onClick={() => modelAction(m.id, () => post(`/api/models/${enc(m.id)}/sync`))}>
                            <Download size={14} />
                            {rowPending ? '提交中…' : stage === 'ready' ? '校验缓存' : '同步到 GPU'}
                          </Button>
                        )}
                      </>
                    )}
                    {admin && <details className="more-menu">
                      <summary aria-label="模型更多操作">···</summary>
                      <div>
                        <IconButton
                          icon={Star}
                          label={m.favorite ? '取消收藏' : '收藏模型'}
                          aria-pressed={!!m.favorite}
                          className={`icon-button ${m.favorite ? 'filled' : ''}`}
                          onClick={() => modelAction(m.id, () => patch(`/api/models/${enc(m.id)}`, { favorite: !m.favorite }))}
                        />
                        <IconButton icon={Pencil} label="编辑模型信息" onClick={() => setEdit(m)} />
                        {!isLlm && (
                          <IconButton
                            icon={HardDrive}
                            label="卸载 GPU 缓存"
                            onClick={() => {
                              if (confirm(`卸载「${m.name}」的 GPU 缓存？Drive 文件会保留。`)) {
                                modelAction(m.id, () => remove(`/api/models/${enc(m.id)}/cache`));
                              }
                            }}
                          />
                        )}
                        <IconButton
                          icon={Trash2}
                          label="从索引移除"
                          onClick={() => {
                            if (confirm(`将「${m.name}」从索引移除？`)) {
                              modelAction(m.id, () => remove(`/api/models/${enc(m.id)}`));
                            }
                          }}
                        />
                      </div>
                    </details>}
                  </div>
                </div>
              </article>
            );
          })
        ) : (
          <Empty>{q || tag || favorite || status ? '没有符合筛选条件的模型。' : admin ? '还没有此类模型，点击上方「下载模型到 Drive」一键拉取。' : '还没有可用的模型。请联系管理员。'}</Empty>
        )}
      </section>

      <Fold title="自定义与内置工作流列表">
        {admin && <>
        <p className="muted">导入原生 ComfyUI JSON，并提供字段映射。复杂节点可在 ComfyUI 中编辑。</p>
        <div className="row wrap" style={{ gap: '8px' }}>
          <Button onClick={() => setWorkflowOpen(true)}>
            <Upload size={16} />
            导入工作流
          </Button>
          <Button disabled={syncingWorkflows} onClick={syncDefaultWorkflows}>
            <RefreshCw size={15} />
            {syncingWorkflows ? '同步中…' : '同步官方预设'}
          </Button>
        </div>
        </>}
        <div className="workflow-list">
          {workflows.map(w => (
            <div className="row between" key={w.id}>
              <span>
                <strong>{w.name}</strong>
                <small>{w.builtin ? '内置' : '自定义'} · v{w.version || 1}{w.dependency ? ` · ${w.dependency}` : ''}</small>
              </span>
              {admin && <Button
                onClick={async () => {
                  try {
                    const detail = await api(`/api/workflows/${enc(w.id)}`);
                    setWorkflowOpen(detail);
                  } catch (e) {
                    setError(e.message);
                  }
                }}
              >
                查看 / 编辑
              </Button>}
            </div>
          ))}
        </div>
      </Fold>

      {admin && downloadModalOpts && (
        <ModelDownloadModal
          initialOpts={downloadModalOpts}
          workflows={workflows}
          onClose={() => setDownloadModalOpts(null)}
          onStarted={async msg => {
            await refresh(['model_downloads', 'models']);
            setNotice?.(msg);
          }}
        />
      )}

      {admin && edit && (
        <ModelEditor
          model={edit}
          onClose={() => setEdit(null)}
          onSave={async value => {
            await patch(`/api/models/${enc(edit.id)}`, value);
            await refresh(['models']);
            setEdit(null);
          }}
        />
      )}
      {admin && workflowOpen && (
        <WorkflowEditor
          record={typeof workflowOpen === 'object' ? workflowOpen : null}
          onClose={() => setWorkflowOpen(false)}
          onSave={async value => {
            await post('/api/workflows', value);
            await refresh(['workflows']);
            setWorkflowOpen(false);
          }}
        />
      )}
    </div>
  );
}

function ModelDownloadModal({ initialOpts, workflows, onClose, onStarted }) {
  const [tab, setTab] = useState(initialOpts?.tab || 'catalog');
  const [catFilter, setCatFilter] = useState(initialOpts?.category || 'all');
  const [search, setSearch] = useState(initialOpts?.search || '');
  const [catalog, setCatalog] = useState(null);
  const [loadingCatalog, setLoadingCatalog] = useState(true);

  const [selectedWorkflowId, setSelectedWorkflowId] = useState(initialOpts?.workflowId || workflows?.[0]?.id || '');
  const [wfMissing, setWfMissing] = useState(null);
  const [loadingWf, setLoadingWf] = useState(false);

  const [customUrl, setCustomUrl] = useState('');
  const [customKind, setCustomKind] = useState('checkpoints');
  const [customFilename, setCustomFilename] = useState('');

  const [mode, setMode] = useState('auto');
  const [useHfMirror, setUseHfMirror] = useState(false);
  const [alsoCacheGpu, setAlsoCacheGpu] = useState(true);
  const [showTokens, setShowTokens] = useState(false);
  const [hfToken, setHfToken] = useState('');
  const [civitaiToken, setCivitaiToken] = useState('');

  const [busyKey, setBusyKey] = useState('');
  const [error, setError] = useState('');

  useEffect(() => {
    let active = true;
    setLoadingCatalog(true);
    api('/api/models/catalog')
      .then(data => { if (active) setCatalog(data); })
      .catch(e => { if (active) setError(e.message); })
      .finally(() => { if (active) setLoadingCatalog(false); });
    return () => { active = false; };
  }, []);

  useEffect(() => {
    if (tab !== 'workflow' || !selectedWorkflowId) return;
    let active = true;
    setLoadingWf(true);
    api(`/api/models/workflow-missing/${enc(selectedWorkflowId)}`)
      .then(data => { if (active) setWfMissing(data); })
      .catch(e => { if (active) setError(e.message); })
      .finally(() => { if (active) setLoadingWf(false); });
    return () => { active = false; };
  }, [tab, selectedWorkflowId]);

  const submitDownload = async (key, extraPayload, label) => {
    setBusyKey(key);
    setError('');
    try {
      const res = await post('/api/models/downloads', {
        mode,
        use_hf_mirror: useHfMirror,
        also_cache_gpu: alsoCacheGpu,
        ...(hfToken.trim() ? { hf_token: hfToken.trim() } : {}),
        ...(civitaiToken.trim() ? { civitai_token: civitaiToken.trim() } : {}),
        ...extraPayload,
      });
      const count = res?.jobs?.length || 0;
      const msg = count > 0
        ? `已加入 Drive 下载队列（${count} 项）：${label}`
        : `无可下载任务（${res?.manual?.length ? '仅含手动链接文件' : '已全部入库'}）`;
      await onStarted?.(msg);
      if (count > 0) onClose();
    } catch (e) {
      setError(e.message);
    } finally {
      setBusyKey('');
    }
  };

  const packs = useMemo(() => {
    const rows = catalog?.packs || [];
    return rows.filter(p => catFilter === 'all' || p.category === catFilter);
  }, [catalog, catFilter]);

  const modelsList = useMemo(() => {
    const rows = catalog?.models || [];
    const qLower = search.trim().toLowerCase();
    return rows.filter(m =>
      (catFilter === 'all' || m.category === catFilter) &&
      (!qLower || JSON.stringify(m).toLowerCase().includes(qLower))
    );
  }, [catalog, catFilter, search]);

  return (
    <Modal title="下载模型直达 Google Drive（生图 / 视频 / LLM）" wide onClose={onClose}>
      <div className="stack">
        <div className="tabs">
          <button type="button" className={tab === 'catalog' ? 'active' : ''} onClick={() => setTab('catalog')}>官方套装与目录</button>
          <button type="button" className={tab === 'workflow' ? 'active' : ''} onClick={() => setTab('workflow')}>按工作流补齐</button>
          <button type="button" className={tab === 'custom' ? 'active' : ''} onClick={() => setTab('custom')}>自定义 HF / Civitai / URL</button>
        </div>

        {tab === 'catalog' && (
          <div className="stack">
            <div className="row between wrap" style={{ gap: '8px' }}>
              <div className="tabs" style={{ marginBottom: 0 }}>
                {[['all', '全部'], ['image', '生图模型'], ['video', '视频 / 精修'], ['llm', 'LLM 大模型']].map(([id, lbl]) => (
                  <button key={id} type="button" className={catFilter === id ? 'active' : ''} onClick={() => setCatFilter(id)}>
                    {lbl}
                  </button>
                ))}
              </div>
              <div className="search" style={{ minWidth: '210px', flex: '0 1 260px' }}>
                <Search size={15} />
                <input value={search} onChange={e => setSearch(e.target.value)} placeholder="筛选模型文件名、Qwen4、Humanizer…" />
              </div>
            </div>

            {loadingCatalog ? (
              <p className="muted small">正在加载官方收录目录…</p>
            ) : (
              <>
                {packs.length > 0 && !search.trim() && (
                  <div className="pack-grid">
                    {packs.map(p => (
                      <div key={p.id} className="pack-card">
                        <div className="row between" style={{ gap: '6px' }}>
                          <strong>{p.name}</strong>
                          <span className={`pill ${p.missing_count === 0 ? 'tone-ok' : 'tone-muted'}`}>
                            {p.missing_count === 0 ? '已全部入库' : `缺 ${p.missing_count} 项 · 约 ${p.total_gb} GB`}
                          </span>
                        </div>
                        <small className="muted">{p.description}</small>
                        <Button
                          className="mini-btn"
                          primary={p.missing_count > 0}
                          disabled={!!busyKey}
                          onClick={() => submitDownload(`pack:${p.id}`, { pack_id: p.id }, p.name)}
                        >
                          <Download size={13} />
                          {busyKey === `pack:${p.id}` ? '入队中…' : p.missing_count === 0 ? '校验并重下到 Drive' : '一键下载套装到 Drive'}
                        </Button>
                      </div>
                    ))}
                  </div>
                )}

                <div className="catalog-list">
                  {modelsList.map(m => (
                    <div key={m.id} className="catalog-row">
                      <div className="grow" style={{ minWidth: 0 }}>
                        <div className="row wrap" style={{ gap: '6px', alignItems: 'center' }}>
                          <strong className="truncate">{m.name}</strong>
                          <span className="pill tone-muted">{m.kind}</span>
                          <small className="muted">{m.approx_gb} GB</small>
                          {m.installed && <span className="pill tone-ok"><Check size={11} /> 已入库</span>}
                        </div>
                        <div className="muted small truncate">{m.filename} · {m.notes}</div>
                      </div>
                      <Button
                        className="mini-btn"
                        disabled={!!busyKey}
                        onClick={() => submitDownload(`cat:${m.id}`, { catalog_ids: [m.id] }, m.filename)}
                      >
                        <Download size={13} />
                        {busyKey === `cat:${m.id}` ? '入队中…' : m.installed ? '重传' : '下载'}
                      </Button>
                    </div>
                  ))}
                </div>
              </>
            )}
          </div>
        )}

        {tab === 'workflow' && (
          <div className="stack">
            <Field label="选择目标工作流（自动识别依赖并对比 Drive 索引）">
              <select value={selectedWorkflowId} onChange={e => setSelectedWorkflowId(e.target.value)}>
                {(workflows || []).map(w => (
                  <option key={w.id} value={w.id}>{w.name}</option>
                ))}
              </select>
            </Field>
            {loadingWf ? (
              <p className="muted small">正在扫描工作流模型依赖…</p>
            ) : wfMissing && (
              <div className="stack">
                {wfMissing.already_installed?.length > 0 && (
                  <div className="row wrap" style={{ gap: '6px' }}>
                    {wfMissing.already_installed.map(m => (
                      <span key={m.filename} className="pill tone-ok">已入库：{m.filename}</span>
                    ))}
                  </div>
                )}
                {wfMissing.downloadable?.length > 0 ? (
                  <div className="stack" style={{ gap: '8px' }}>
                    <strong>可一键直传至 Drive 的缺失模型（{wfMissing.downloadable.length} 项）：</strong>
                    <div className="catalog-list">
                      {wfMissing.downloadable.map(m => (
                        <div key={m.id} className="catalog-row">
                          <div className="grow" style={{ minWidth: 0 }}>
                            <strong>{m.name}</strong>
                            <div className="muted small truncate">{m.kind}/{m.filename} · 约 {m.approx_gb} GB</div>
                          </div>
                        </div>
                      ))}
                    </div>
                    <Button
                      primary
                      disabled={!!busyKey}
                      onClick={() => submitDownload('wf-all', { workflow_id: selectedWorkflowId }, selectedWorkflowId)}
                    >
                      <Download size={15} />
                      {busyKey === 'wf-all' ? '正在入队…' : `一键下载全部缺失模型 (${wfMissing.downloadable.length})`}
                    </Button>
                  </div>
                ) : (
                  <p className="muted small">当前工作流收录目录内的公开模型已全部在 Drive 索引中。</p>
                )}

                {wfMissing.manual?.length > 0 && (
                  <div className="res-vram-warn">
                    <strong>需自行提供链接或手动上传的文件（{wfMissing.manual.length} 项）：</strong>
                    {wfMissing.manual.map(u => (
                      <div key={u.filename} className="small" style={{ marginTop: '4px' }}>
                        • <code>{u.kind}/{u.filename}</code>：{u.hint}
                      </div>
                    ))}
                    <Button
                      className="mini-btn"
                      style={{ marginTop: '6px' }}
                      onClick={() => {
                        setCustomKind(wfMissing.manual[0].kind || 'loras');
                        setCustomFilename(wfMissing.manual[0].filename || '');
                        setTab('custom');
                      }}
                    >
                      去自定义链接下载第一个
                    </Button>
                  </div>
                )}
              </div>
            )}
          </div>
        )}

        {tab === 'custom' && (
          <div className="stack">
            <Field label="模型文件下载链接（HuggingFace resolve/blob、Civitai、GitHub 或 HTTPS 直链）">
              <input
                type="url"
                value={customUrl}
                onChange={e => setCustomUrl(e.target.value)}
                placeholder="https://huggingface.co/owner/repo/resolve/main/model.safetensors"
              />
            </Field>
            <div className="grid-two">
              <Field label="Drive 目标子目录 (kind)">
                <select value={customKind} onChange={e => setCustomKind(e.target.value)}>
                  {ALL_DRIVE_KINDS.map(([k, lbl]) => <option key={k} value={k}>{lbl}</option>)}
                </select>
              </Field>
              <Field label="保存文件名（可选，留空自动识别）">
                <input
                  type="text"
                  value={customFilename}
                  onChange={e => setCustomFilename(e.target.value)}
                  placeholder="如 Qwen3.5-4B-Base.Q8_0.gguf"
                />
              </Field>
            </div>
            <Button
              primary
              disabled={!customUrl.trim() || !!busyKey}
              onClick={() =>
                submitDownload(
                  'custom',
                  {
                    url: customUrl.trim(),
                    kind: customKind,
                    ...(customFilename.trim() ? { filename: customFilename.trim() } : {}),
                  },
                  customFilename.trim() || customUrl.trim(),
                )
              }
            >
              <Download size={15} />
              {busyKey === 'custom' ? '正在入队…' : '流式直传至 Google Drive'}
            </Button>
          </div>
        )}

        {/* Shared transport & mirror options */}
        <div className="download-opts-box stack" style={{ gap: '8px' }}>
          <div className="grid-two">
            <Field label="传输链路（全程不落本地磁盘）">
              <select value={mode} onChange={e => setMode(e.target.value)}>
                <option value="auto">
                  智能自动（{catalog?.active_colab_ready?.draw_ready || catalog?.active_colab_ready?.llm_ready ? '检测到在线 Colab -> 机房极速直传' : '当前无在线 Colab -> 服务器零盘直传 0 CU'}）
                </option>
                <option value="server">服务器零盘直传（0 CU 算力消耗 · 16MB 内存流式）</option>
                <option value="colab" disabled={!catalog?.active_colab_ready?.draw_ready && !catalog?.active_colab_ready?.llm_ready}>
                  Colab 机房高速直传（100–300 MB/s，需至少一台 Colab 在线）
                </option>
              </select>
            </Field>
            <div className="stack" style={{ gap: '6px', justifyContent: 'center' }}>
              <label className="row" style={{ gap: '7px', cursor: 'pointer' }}>
                <input type="checkbox" checked={useHfMirror} onChange={e => setUseHfMirror(e.target.checked)} />
                <span className="small">使用 HF-Mirror 国内镜像（hf-mirror.com）</span>
              </label>
              <label className="row" style={{ gap: '7px', cursor: 'pointer' }}>
                <input type="checkbox" checked={alsoCacheGpu} onChange={e => setAlsoCacheGpu(e.target.checked)} />
                <span className="small">Colab 模式下同时写入 ComfyUI 目录（生图免二次同步）</span>
              </label>
            </div>
          </div>

          <button type="button" className="mini-btn" style={{ alignSelf: 'flex-start' }} onClick={() => setShowTokens(v => !v)}>
            {showTokens ? '收起可选 Token（仅当次内存生效）' : '展开 HF Token / Civitai Token（私有仓库或 Civitai 权重可选）'}
          </button>
          {showTokens && (
            <div className="grid-two">
              <Field label="Hugging Face Token（不落盘）">
                <input type="password" value={hfToken} onChange={e => setHfToken(e.target.value)} placeholder="hf_..." />
              </Field>
              <Field label="Civitai API Token（不落盘）">
                <input type="password" value={civitaiToken} onChange={e => setCivitaiToken(e.target.value)} placeholder="Civitai Token" />
              </Field>
            </div>
          )}
        </div>

        <ErrorBox error={error} />
      </div>
    </Modal>
  );
}

function ModelEditor({ model, onClose, onSave }) {
  const [m, setM] = useState({
    ...model,
    tags: words(model.tags).join(', '),
    trigger_words: words(model.trigger_words).join(', '),
    defaults: JSON.stringify(model.defaults || {}, null, 2),
  });
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState('');
  const set = (k, v) => setM(old => ({ ...old, [k]: v }));

  return (
    <Modal title="编辑模型信息" onClose={onClose}>
      <form
        className="stack"
        onSubmit={async e => {
          e.preventDefault();
          setBusy(true);
          try {
            await onSave({ ...m, tags: words(m.tags), trigger_words: words(m.trigger_words), defaults: JSON.parse(m.defaults) });
          } catch (e) {
            setError(e.message);
          } finally {
            setBusy(false);
          }
        }}
      >
        <Field label="名称"><input value={m.name || ''} onChange={e => set('name', e.target.value)} /></Field>
        <div className="grid-two">
          <Field label="分类">
            <select value={kindOf(m)} onChange={e => set('kind', e.target.value)}>
              {kinds.filter(([v]) => v !== 'all').map(([v, n]) => <option key={v} value={v}>{n}</option>)}
            </select>
          </Field>
          <Field label="底模家族"><input value={m.family || ''} onChange={e => set('family', e.target.value)} /></Field>
        </div>
        <Field label="封面 URL"><input value={m.cover || ''} onChange={e => set('cover', e.target.value)} /></Field>
        <Field label="标签（逗号分隔）"><input value={m.tags} onChange={e => set('tags', e.target.value)} /></Field>
        <Field label="触发词（逗号分隔）"><input value={m.trigger_words} onChange={e => set('trigger_words', e.target.value)} /></Field>
        <NumberField label="推荐 LoRA 权重" value={m.recommended_weight} onChange={v => set('recommended_weight', v)} />
        <Field label="备注"><textarea value={m.notes || ''} onChange={e => set('notes', e.target.value)} /></Field>
        <Field label="推荐参数 JSON"><textarea className="code" value={m.defaults} onChange={e => set('defaults', e.target.value)} /></Field>
        <ErrorBox error={error} />
        <Button primary type="submit" disabled={busy}>{busy ? '正在保存…' : '保存信息'}</Button>
      </form>
    </Modal>
  );
}

function WorkflowEditor({ record, onClose, onSave }) {
  const [name, setName] = useState(record?.name || '');
  const [json, setJson] = useState(JSON.stringify(record?.source_workflow || record?.workflow || {}, null, 2));
  const [mapping, setMapping] = useState(JSON.stringify(record?.mapping || {}, null, 2));
  const [error, setError] = useState('');
  const [busy, setBusy] = useState(false);

  return (
    <Modal title="自定义 ComfyUI 工作流" onClose={onClose}>
      <form
        className="stack"
        onSubmit={async e => {
          e.preventDefault();
          setBusy(true);
          setError('');
          try {
            await onSave({ ...(record?.id ? { id: record.id } : {}), name, workflow: JSON.parse(json), mapping: JSON.parse(mapping) });
          } catch (e) {
            setError(e.message);
          } finally {
            setBusy(false);
          }
        }}
      >
        <Field label="名称"><input value={name} onChange={e => setName(e.target.value)} required /></Field>
        <label className="upload-field">
          <Upload size={16} />
          选择 JSON 文件
          <input
            type="file"
            accept=".json,application/json"
            onChange={async e => {
              try {
                const data = JSON.parse(await e.target.files[0].text());
                if (data.workflow && data.mapping) {
                  setJson(JSON.stringify(data.workflow, null, 2));
                  setMapping(JSON.stringify(data.mapping, null, 2));
                  if (data.name) setName(data.name);
                } else {
                  setJson(JSON.stringify(data, null, 2));
                }
              } catch (e) {
                setError('无法读取工作流：' + e.message);
              }
            }}
          />
        </label>
        <Field label="原生工作流 JSON"><textarea className="code tall" value={json} onChange={e => setJson(e.target.value)} /></Field>
        <Field label="字段映射 JSON" hint={'例如：{"prompt":{"node":"7","input":"text"}}；节点编号来自自己的工作流。'}>
          <textarea className="code" value={mapping} onChange={e => setMapping(e.target.value)} />
        </Field>
        <ErrorBox error={error} />
        <Button primary type="submit" disabled={busy}>{busy ? '正在保存…' : '保存工作流'}</Button>
      </form>
    </Modal>
  );
}
