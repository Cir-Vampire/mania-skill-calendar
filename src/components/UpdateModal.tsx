import React, { useEffect, useRef, useState } from 'react';
import {
  AlertTriangle,
  ArrowUpCircle,
  CheckCircle2,
  Download,
  ExternalLink,
  Loader2,
  RefreshCw,
  X,
} from 'lucide-react';
import { UpdateApplyState, UpdateCheckResponse } from '../types';

interface UpdateModalProps {
  open: boolean;
  checking: boolean;
  info: UpdateCheckResponse | null;
  onRecheck: () => void;
  onClose: () => void;
}

const FALLBACK_RELEASES_URL = 'https://github.com/Cir-Vampire/mania-skill-calendar/releases';
const APPLY_ACTIVE_PHASES = ['checking', 'downloading', 'installing', 'restarting'];

function formatBytes(n: number): string {
  if (!Number.isFinite(n) || n <= 0) return '—';
  if (n >= 1024 * 1024) return `${(n / (1024 * 1024)).toFixed(2)} MB`;
  if (n >= 1024) return `${(n / 1024).toFixed(1)} KB`;
  return `${n} B`;
}

function formatDateTime(iso?: string): string {
  if (!iso) return '';
  const d = new Date(iso);
  if (Number.isNaN(d.getTime())) return iso;
  return d.toLocaleString('zh-CN', { hour12: false });
}

export const UpdateModal: React.FC<UpdateModalProps> = ({
  open,
  checking,
  info,
  onRecheck,
  onClose,
}) => {
  const [applyState, setApplyState] = useState<UpdateApplyState | null>(null);
  const [applying, setApplying] = useState<boolean>(false);
  const applySessionRef = useRef<number>(0);
  const timerRef = useRef<number | null>(null);

  const clearTimer = () => {
    if (timerRef.current !== null) {
      window.clearTimeout(timerRef.current);
      timerRef.current = null;
    }
  };

  // Cancel any in-flight polling when the component unmounts
  useEffect(() => {
    return () => {
      applySessionRef.current += 1;
      if (timerRef.current !== null) window.clearTimeout(timerRef.current);
    };
  }, []);

  // When modal closes normally (not while applying), reset local apply state
  useEffect(() => {
    if (!open && !applying) {
      applySessionRef.current += 1;
      clearTimer();
      setApplyState(null);
    }
  }, [open, applying]);

  if (!open) return null;

  const current = info?.current_version || '';
  const latest = info?.latest_version || '';
  const releaseUrl = info?.release_url || FALLBACK_RELEASES_URL;
  const primaryAsset = info?.assets && info.assets.length > 0 ? info.assets[0] : null;
  const updateMode = info?.auto_update_mode || 'zip';
  const applyPhase = applyState?.phase || 'idle';
  const isApplyActive = APPLY_ACTIVE_PHASES.includes(applyPhase);

  const openExternal = (url?: string) => {
    if (!url) return;
    window.open(url, '_blank', 'noopener,noreferrer');
  };

  const waitForRestart = (session: number, target: string) => {
    let attempts = 0;
    let oldVersionHits = 0;

    const tick = async () => {
      if (session !== applySessionRef.current) return;
      attempts += 1;
      setApplyState((prev) => ({
        phase: 'restarting',
        progress: 100,
        message: prev?.message || '本地服务正在重启，等待重新连接…',
      }));
      try {
        const res = await fetch('/api/settings', { cache: 'no-store' }).then((r) => r.json());
        if (session !== applySessionRef.current) return;
        const v = String(res?.app_version || '');
        if (!target || v === target) {
          setApplyState({
            phase: 'restarting',
            progress: 100,
            message: `已更新到 v${v || target}，正在刷新页面…`,
            target_version: target,
          });
          timerRef.current = window.setTimeout(() => window.location.reload(), 500);
          return;
        }
        oldVersionHits += 1;
        if (oldVersionHits >= 8) {
          setApplyState({
            phase: 'error',
            error: `更新文件已写入，但服务仍报告旧版本 v${v}。请手动关闭本程序窗口后重新双击启动器。`,
          });
          setApplying(false);
          return;
        }
        setApplyState({
          phase: 'restarting',
          progress: 100,
          message: `等待新服务启动（当前 v${v}，目标 v${target}）…`,
          target_version: target,
        });
      } catch {
        if (session !== applySessionRef.current) return;
        setApplyState({
          phase: 'restarting',
          progress: 100,
          message: '本地服务正在重启，等待重新连接…',
          target_version: target,
        });
      }
      if (attempts >= 90) {
        setApplyState({
          phase: 'error',
          error: '等待本地服务重启超时。更新文件可能已写入，请手动关闭本程序窗口后重新双击启动器。',
        });
        setApplying(false);
        return;
      }
      timerRef.current = window.setTimeout(tick, 1000);
    };
    tick();
  };

  const pollApplyStatus = (session: number, target: string) => {
    if (session !== applySessionRef.current) return;
    fetch('/api/update/apply/status', { cache: 'no-store' })
      .then((r) => r.json())
      .then((st: UpdateApplyState) => {
        if (session !== applySessionRef.current) return;
        setApplyState(st);
        if (st.phase === 'error') {
          setApplying(false);
          return;
        }
        if (st.phase === 'restarting') {
          waitForRestart(session, st.target_version || target);
          return;
        }
        timerRef.current = window.setTimeout(() => pollApplyStatus(session, target), 450);
      })
      .catch(() => {
        if (session !== applySessionRef.current) return;
        setApplyState({ phase: 'restarting', progress: 100, message: '本地服务正在重启，等待重新连接…' });
        waitForRestart(session, target);
      });
  };

  const startLocalUpdate = async () => {
    clearTimer();
    const session = applySessionRef.current + 1;
    applySessionRef.current = session;
    setApplying(true);
    setApplyState({ phase: 'checking', progress: 0, message: '正在准备更新…' });
    try {
      const data: UpdateApplyState = await fetch('/api/update/apply', {
        method: 'POST',
        headers: { 'Content-Type': 'application/json' },
        body: '{}',
      }).then((r) => r.json());
      if (session !== applySessionRef.current) return;
      if (!data.ok) {
        setApplyState({ phase: 'error', error: data.error || '启动本地更新失败' });
        setApplying(false);
        return;
      }
      if (data.already_running && data.state) {
        setApplyState(data.state);
      }
      pollApplyStatus(session, data.target_version || data.state?.target_version || latest);
    } catch {
      if (session !== applySessionRef.current) return;
      setApplyState({ phase: 'error', error: '无法连接本地服务，请确认程序仍在运行后重试。' });
      setApplying(false);
    }
  };

  const handleClose = () => {
    if (applying || isApplyActive) return;
    onClose();
  };

  const applyError = applyState?.phase === 'error' ? applyState.error || '更新失败' : '';
  const applyMessage = applyState?.message || '';

  return (
    <div className="modal-backdrop" onClick={handleClose}>
      <div
        className="modal-panel update-modal-panel"
        onClick={(e) => e.stopPropagation()}
      >
        <div className="section-header-row">
          <div className="section-title-group">
            <div className="section-accent-bar" />
            <h2>检查 GitHub 最新 Release</h2>
          </div>
          <button
            type="button"
            className="lazer-btn"
            onClick={handleClose}
            disabled={applying || isApplyActive}
            style={{ padding: '5px 10px' }}
          >
            <X size={15} />
          </button>
        </div>

        <div className="update-version-row">
          <div className="update-version-chip">
            <span>当前版本</span>
            <strong>{current ? `v${current}` : '—'}</strong>
          </div>
          <span className="update-arrow">→</span>
          <div className={`update-version-chip ${info?.has_update ? 'is-new' : ''}`}>
            <span>GitHub 最新 Release</span>
            <strong>{latest ? `v${latest}` : '—'}</strong>
          </div>
        </div>

        {checking && !info && (
          <div className="update-status-card neutral">
            <Loader2 size={20} className="update-spin" />
            <div>
              <strong>正在连接 GitHub 检查最新 Release…</strong>
              <p>通过本地后端访问 GitHub 公共 API，不会上传任何本地数据。</p>
            </div>
          </div>
        )}

        {!checking && !info && (
          <div className="update-status-card neutral">
            <RefreshCw size={20} />
            <div>
              <strong>尚未检查</strong>
              <p>点击下方「重新检查」获取 GitHub 最新 Release 信息。</p>
            </div>
          </div>
        )}

        {info && !info.ok && !checking && (
          <div className="update-status-card error">
            <AlertTriangle size={20} />
            <div>
              <strong>检查更新失败</strong>
              <p>{info.error || '无法连接 GitHub，请检查网络后重试。'}</p>
            </div>
          </div>
        )}

        {info?.ok && info.has_update && (
          <>
            <div className="update-status-card available">
              <ArrowUpCircle size={22} />
              <div>
                <strong>发现新版本 v{latest}</strong>
                <p>
                  {info.release_name || `Release ${info.tag_name || ''}`}
                  {info.published_at ? ` · 发布于 ${formatDateTime(info.published_at)}` : ''}
                </p>
              </div>
            </div>

            {primaryAsset && (
              <div className="update-asset-row">
                <span>安装包</span>
                <strong>{primaryAsset.name}</strong>
                <span className="update-asset-size">{formatBytes(primaryAsset.size)}</span>
              </div>
            )}

            <div className="update-mode-hint">
              {updateMode === 'git'
                ? '本地更新方式：检测到 Git 仓库，将通过 git 快进拉取 origin/main 并自动重启服务（保留 data/ 个人数据）。'
                : '本地更新方式：下载 Release 压缩包并自动替换程序文件，保留 data/ 个人数据，完成后自动重启服务。'}
            </div>

            {(isApplyActive || (applying && !applyError)) && (
              <div className="update-status-card available update-progress-card">
                <Loader2 size={20} className="update-spin" />
                <div style={{ flex: 1, minWidth: 0 }}>
                  <strong>{applyMessage || '正在更新…'}</strong>
                  <div className="update-progress-track">
                    <div
                      className={`update-progress-fill ${applyState?.progress ? '' : 'indeterminate'}`}
                      style={
                        applyState?.progress
                          ? { width: `${Math.max(4, Math.min(100, applyState.progress))}%` }
                          : undefined
                      }
                    />
                  </div>
                </div>
              </div>
            )}

            {applyError && (
              <div className="update-status-card error">
                <AlertTriangle size={20} />
                <div>
                  <strong>本地更新失败</strong>
                  <p>{applyError}</p>
                </div>
              </div>
            )}

            {info.notes && (
              <div className="update-notes-wrap">
                <div className="update-notes-title">更新说明</div>
                <pre className="update-notes">{info.notes}</pre>
              </div>
            )}
          </>
        )}

        {info?.ok && !info.has_update && !checking && (
          <div className="update-status-card latest">
            <CheckCircle2 size={22} />
            <div>
              <strong>当前已是最新 Release 版本</strong>
              <p>
                本地版本 v{current} 与 GitHub 最新 Release v{latest} 一致
                {info.published_at ? `（发布于 ${formatDateTime(info.published_at)}）` : ''}。
              </p>
            </div>
          </div>
        )}

        <div className="update-actions">
          <button type="button" className="lazer-btn" onClick={onRecheck} disabled={checking || applying || isApplyActive}>
            {checking ? <Loader2 size={14} className="update-spin" /> : <RefreshCw size={14} />}
            {checking ? '正在检查…' : '重新检查'}
          </button>
          <div className="update-actions-right">
            <button type="button" className="lazer-btn" onClick={() => openExternal(releaseUrl)}>
              <ExternalLink size={14} /> 打开 Releases 页面
            </button>
            {info?.ok && info.has_update && (
              <>
                <button
                  type="button"
                  className="lazer-btn"
                  disabled={applying || isApplyActive}
                  onClick={() => openExternal(primaryAsset?.download_url || releaseUrl)}
                >
                  <Download size={14} /> 浏览器下载
                </button>
                <button
                  type="button"
                  className="lazer-btn primary"
                  disabled={applying || isApplyActive}
                  onClick={startLocalUpdate}
                  title="自动下载/拉取新版本并在本地安装，完成后自动重启服务"
                >
                  {applying || isApplyActive ? (
                    <Loader2 size={14} className="update-spin" />
                  ) : (
                    <ArrowUpCircle size={14} />
                  )}
                  {applying || isApplyActive ? '正在更新…' : `一键本地更新到 v${latest}`}
                </button>
              </>
            )}
          </div>
        </div>

        {info?.checked_at ? (
          <div className="update-footnote">
            上次检查：{formatDateTime(new Date(info.checked_at * 1000).toISOString())}
            {info.cached ? '（缓存结果，点击「重新检查」强制刷新）' : ''}
          </div>
        ) : null}
      </div>
    </div>
  );
};
