import React from 'react';
import {
  AlertTriangle,
  ArrowUpCircle,
  CheckCircle2,
  ExternalLink,
  Loader2,
  RefreshCw,
  X,
} from 'lucide-react';
import { UpdateCheckResponse } from '../types';

interface UpdateModalProps {
  open: boolean;
  checking: boolean;
  info: UpdateCheckResponse | null;
  onRecheck: () => void;
  onClose: () => void;
}

const FALLBACK_RELEASES_URL = 'https://github.com/Cir-Vampire/mania-skill-calendar/releases';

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
  if (!open) return null;

  const current = info?.current_version || '';
  const latest = info?.latest_version || '';
  const releaseUrl = info?.release_url || FALLBACK_RELEASES_URL;
  const primaryAsset = info?.assets && info.assets.length > 0 ? info.assets[0] : null;

  const openExternal = (url?: string) => {
    if (!url) return;
    window.open(url, '_blank', 'noopener,noreferrer');
  };

  return (
    <div className="modal-backdrop" onClick={onClose}>
      <div
        className="modal-panel update-modal-panel"
        onClick={(e) => e.stopPropagation()}
      >
        <div className="section-header-row">
          <div className="section-title-group">
            <div className="section-accent-bar" />
            <h2>检查 GitHub 最新 Release</h2>
          </div>
          <button type="button" className="lazer-btn" onClick={onClose} style={{ padding: '5px 10px' }}>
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
          <button type="button" className="lazer-btn" onClick={onRecheck} disabled={checking}>
            {checking ? <Loader2 size={14} className="update-spin" /> : <RefreshCw size={14} />}
            {checking ? '正在检查…' : '重新检查'}
          </button>
          <div className="update-actions-right">
            <button type="button" className="lazer-btn" onClick={() => openExternal(releaseUrl)}>
              <ExternalLink size={14} /> 打开 Releases 页面
            </button>
            {info?.ok && info.has_update && (
              <button
                type="button"
                className="lazer-btn primary"
                onClick={() => openExternal(primaryAsset?.download_url || releaseUrl)}
              >
                <ArrowUpCircle size={14} /> 前往 GitHub 下载
              </button>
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
