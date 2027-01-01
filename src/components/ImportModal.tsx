import React, { useEffect, useLayoutEffect, useRef, useState } from 'react';
import { createPortal } from 'react-dom';
import {
  Check,
  ChevronDown,
  CloudDownload,
  Database,
  FolderOpen,
  FolderSearch,
  Play,
  RefreshCw,
  Search,
  UserX,
  X,
} from 'lucide-react';

interface ScanPlayer {
  name: string;
  count: number;
}

interface ScanResult {
  ok: boolean;
  error?: string;
  osu_dir?: string;
  is_lazer_dir?: boolean;
  lazer_osz_dir?: string;
  osu_db_found?: boolean;
  osu_db_maps?: number;
  osu_db_error?: string;
  scores_db_found?: boolean;
  scores_db_error?: string;
  realm_error?: string;
  realm_scores?: number;
  realm_legacy_count?: number;
  realm_native_count?: number;
  osr_total_files?: number;
  mania_scores_total?: number;
  detected_player?: string;
  players?: ScanPlayer[];
  matched_local?: number;
  missing_local?: number;
  unique_missing_maps?: number;
  unique_maps_to_analyze?: number;
  existing_missing_in_db?: number;
  existing_cached_only_in_db?: number;
  existing_total_in_db?: number;
  scan_ms?: number;
}

interface ScanProgress {
  running: boolean;
  phase: string;
  step_text: string;
  done: number;
  total: number;
  pct: number;
  osu_dir: string;
  result: ScanResult | null;
  error: string;
}

interface CurrentDownloadProgress {
  active: boolean;
  mirror: string;
  song: string;
  bytes: number;
  total_bytes: number;
  pct: number;
}

interface ImportStatus {
  running: boolean;
  cancelling?: boolean;
  phase: string;
  total: number;
  done: number;
  imported: number;
  skipped_existing: number;
  missing_maps: number;
  fetched_online: number;
  downloaded_osz?: number;
  downloaded_bytes?: number;
  estimated_total_bytes?: number;
  elapsed_sec?: number;
  eta_sec?: number;
  current_dl?: CurrentDownloadProgress;
  reanalyzed: number;
  failed: number;
  current_song: string;
  last_error: string;
  detected_osu_dir?: string;
  detected_stable_dir?: string;
  detected_lazer_dir?: string;
  scan?: ScanProgress;
}

function formatBytes(bytes: number): string {
  if (!bytes || bytes <= 0) return '0 B';
  if (bytes < 1024) return `${bytes} B`;
  if (bytes < 1024 * 1024) return `${(bytes / 1024).toFixed(1)} KB`;
  if (bytes < 1024 * 1024 * 1024) return `${(bytes / (1024 * 1024)).toFixed(1)} MB`;
  return `${(bytes / (1024 * 1024 * 1024)).toFixed(2)} GB`;
}

function formatClock(sec: number): string {
  const s = Math.max(0, Math.floor(sec || 0));
  const h = Math.floor(s / 3600);
  const m = Math.floor((s % 3600) / 60);
  const rem = s % 60;
  if (h > 0) return `${h}:${String(m).padStart(2, '0')}:${String(rem).padStart(2, '0')}`;
  return `${String(m).padStart(2, '0')}:${String(rem).padStart(2, '0')}`;
}

type MissingDownloadMode = 'none' | 'osu_only' | 'full_osz';

interface ImportModalProps {
  open: boolean;
  onClose: () => void;
  onImportDone: () => void;
}

interface LazerDropdownOption {
  value: string;
  label: string;
  sub?: string;
}

const LazerDropdown: React.FC<{
  value: string;
  options: LazerDropdownOption[];
  disabled?: boolean;
  searchable?: boolean;
  onChange: (val: string) => void;
}> = ({ value, options, disabled, searchable, onChange }) => {
  const [menuOpen, setMenuOpen] = useState(false);
  const [query, setQuery] = useState('');
  const [pos, setPos] = useState<{ left: number; top: number; width: number; maxHeight: number }>({
    left: 0,
    top: 0,
    width: 240,
    maxHeight: 240,
  });
  const triggerRef = useRef<HTMLButtonElement | null>(null);
  const menuRef = useRef<HTMLDivElement | null>(null);

  const updatePos = () => {
    const el = triggerRef.current;
    if (!el) return;
    const rect = el.getBoundingClientRect();
    const spaceBelow = window.innerHeight - rect.bottom - 14;
    const spaceAbove = rect.top - 14;
    const desired = 260;
    const openUp = spaceBelow < 170 && spaceAbove > spaceBelow;
    const maxH = Math.max(120, Math.min(desired, openUp ? spaceAbove : spaceBelow));
    setPos({
      left: rect.left,
      top: openUp ? Math.max(10, rect.top - maxH - 6) : rect.bottom + 6,
      width: rect.width,
      maxHeight: maxH,
    });
  };

  useLayoutEffect(() => {
    if (!menuOpen) return;
    updatePos();
    const onResizeOrScroll = () => updatePos();
    window.addEventListener('resize', onResizeOrScroll);
    window.addEventListener('scroll', onResizeOrScroll, true);
    return () => {
      window.removeEventListener('resize', onResizeOrScroll);
      window.removeEventListener('scroll', onResizeOrScroll, true);
    };
  }, [menuOpen]);

  useEffect(() => {
    if (!menuOpen) {
      setQuery('');
      return;
    }
    const onDocDown = (e: MouseEvent) => {
      const target = e.target as Node;
      if (triggerRef.current?.contains(target)) return;
      if (menuRef.current?.contains(target)) return;
      setMenuOpen(false);
    };
    document.addEventListener('mousedown', onDocDown);
    return () => document.removeEventListener('mousedown', onDocDown);
  }, [menuOpen]);

  const active = options.find((o) => o.value === value) || options[0];
  const qLow = query.trim().toLowerCase();
  const visibleOptions = qLow
    ? options.filter(
        (o) => o.label.toLowerCase().includes(qLow) || (o.sub || '').toLowerCase().includes(qLow),
      )
    : options;

  return (
    <div className="lazer-dd-wrap">
      <button
        ref={triggerRef}
        type="button"
        className={`lazer-dd-trigger ${menuOpen ? 'open' : ''}`}
        disabled={disabled}
        onClick={() => !disabled && setMenuOpen((o) => !o)}
      >
        <span className="lazer-dd-value">{active?.label || '请选择'}</span>
        <ChevronDown size={14} className={`lazer-dd-chev ${menuOpen ? 'open' : ''}`} />
      </button>

      {menuOpen &&
        createPortal(
          <div
            ref={menuRef}
            className="lazer-dd-menu-portal"
            role="listbox"
            style={{
              left: pos.left,
              top: pos.top,
              width: pos.width,
              maxHeight: pos.maxHeight,
            }}
          >
            {searchable && options.length > 6 && (
              <div className="lazer-dd-search-row">
                <Search size={12} color="var(--text-muted)" />
                <input
                  type="text"
                  className="lazer-dd-search-input"
                  placeholder="搜索玩家名…"
                  value={query}
                  onChange={(e) => setQuery(e.target.value)}
                  autoFocus
                />
              </div>
            )}
            <div className="lazer-dd-list">
              {visibleOptions.length === 0 ? (
                <div style={{ padding: '10px', fontSize: 12, color: 'var(--text-muted)', textAlign: 'center' }}>
                  无匹配项
                </div>
              ) : (
                visibleOptions.map((opt) => {
                  const selected = opt.value === value;
                  return (
                    <button
                      key={opt.value}
                      type="button"
                      role="option"
                      aria-selected={selected}
                      className={`lazer-dd-item ${selected ? 'selected' : ''}`}
                      onClick={() => {
                        onChange(opt.value);
                        setMenuOpen(false);
                      }}
                    >
                      <div className="lazer-dd-item-text">
                        <span className="lazer-dd-item-label">{opt.label}</span>
                        {opt.sub && <span className="lazer-dd-item-sub">{opt.sub}</span>}
                      </div>
                      {selected && <Check size={14} color="var(--lazer-pink)" style={{ flexShrink: 0 }} />}
                    </button>
                  );
                })
              )}
            </div>
          </div>,
          document.body,
        )}
    </div>
  );
};

export const ImportModal: React.FC<ImportModalProps> = ({ open, onClose, onImportDone }) => {
  const [osuDir, setOsuDir] = useState<string>('');
  const [detectedStableDir, setDetectedStableDir] = useState<string>('');
  const [detectedLazerDir, setDetectedLazerDir] = useState<string>('');
  const [browsing, setBrowsing] = useState<boolean>(false);
  const [scanProg, setScanProg] = useState<ScanProgress | null>(null);
  const [scan, setScan] = useState<ScanResult | null>(null);
  const [playerFilter, setPlayerFilter] = useState<string>('');
  const [excludedPlayers, setExcludedPlayers] = useState<string[]>([]);
  const [excludeOpen, setExcludeOpen] = useState<boolean>(false);
  const [excludeQuery, setExcludeQuery] = useState<string>('');
  const [downloadMode, setDownloadMode] = useState<MissingDownloadMode>('full_osz');
  const [clientTarget, setClientTarget] = useState<'stable' | 'lazer'>('stable');
  const [status, setStatus] = useState<ImportStatus | null>(null);
  const [recovering, setRecovering] = useState<boolean>(false);
  const [recoverMsg, setRecoverMsg] = useState<{ ok: boolean; text: string } | null>(null);

  const startScan = async (dirOverride?: string) => {
    try {
      const res = await fetch('/api/import/scan', {
        method: 'POST',
        headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify({ osu_dir: dirOverride ?? osuDir }),
      }).then((r) => r.json());
      if (res.osu_dir) {
        setOsuDir(res.osu_dir);
      }
      if (res.scan) {
        setScanProg(res.scan);
        if (res.scan.result) {
          setScan(res.scan.result);
        } else {
          setScan(null);
        }
      }
    } catch (e) {
      setScan({ ok: false, error: String(e) });
    }
  };

  useEffect(() => {
    if (!open) return;
    let cancelled = false;
    (async () => {
      try {
        const st: ImportStatus = await fetch('/api/import/status').then((r) => r.json());
        if (cancelled) return;
        setStatus(st);
        const sDir = st.detected_stable_dir || '';
        const lDir = st.detected_lazer_dir || '';
        setDetectedStableDir(sDir);
        setDetectedLazerDir(lDir);

        let initialDir = osuDir;
        if (!initialDir) {
          if (clientTarget === 'lazer' && lDir) {
            initialDir = lDir;
          } else if (sDir) {
            initialDir = sDir;
            setClientTarget('stable');
          } else if (lDir) {
            initialDir = lDir;
            setClientTarget('lazer');
          }
          if (initialDir) setOsuDir(initialDir);
        }
        if (st.scan?.running) {
          setScanProg(st.scan);
        } else if (initialDir) {
          await startScan(initialDir);
        }
      } catch {
        // ignore
      }
    })();
    return () => {
      cancelled = true;
    };
  }, [open]);

  useEffect(() => {
    if (!open || !scanProg?.running) return;
    const id = window.setInterval(async () => {
      try {
        const sp: ScanProgress = await fetch('/api/import/scan-status').then((r) => r.json());
        setScanProg(sp);
        if (sp.osu_dir && !osuDir) {
          setOsuDir(sp.osu_dir);
        }
        if (!sp.running && sp.result) {
          setScan(sp.result);
          if (sp.result.ok) {
            const players = sp.result.players || [];
            const filterMissing =
              Boolean(playerFilter) &&
              playerFilter !== '__ALL__' &&
              !players.some((p) => p.name.toLowerCase() === playerFilter.toLowerCase());
            if (!playerFilter || filterMissing) {
              const total = sp.result.mania_scores_total || 0;
              const det = sp.result.detected_player || '';
              const detEntry = players.find(
                (p) => p.name.toLowerCase() === det.toLowerCase(),
              );
              // Only auto-select detected_player if it accounts for at least 50% of local scores;
              // otherwise default to __ALL__ so multi-username / offline players don't lose history.
              if (det && detEntry && total > 0 && detEntry.count / total >= 0.5) {
                setPlayerFilter(det);
              } else {
                setPlayerFilter('__ALL__');
              }
            }
          }
        }
      } catch {
        // ignore
      }
    }, 220);
    return () => window.clearInterval(id);
  }, [open, scanProg?.running, osuDir, playerFilter]);

  useEffect(() => {
    if (!open || !status?.running) return;
    const id = window.setInterval(async () => {
      try {
        const st: ImportStatus = await fetch('/api/import/status').then((r) => r.json());
        setStatus(st);
        if (!st.running) {
          onImportDone();
          startScan(osuDir);
        }
      } catch {
        // ignore
      }
    }, 600);
    return () => window.clearInterval(id);
  }, [open, status?.running, osuDir, onImportDone]);

  if (!open) return null;

  const handleSwitchClient = async (target: 'stable' | 'lazer') => {
    if (target === clientTarget) return;
    setClientTarget(target);
    setPlayerFilter('');
    setExcludedPlayers([]);
    setExcludeOpen(false);
    setExcludeQuery('');
    const nextDir = target === 'stable' ? detectedStableDir : detectedLazerDir;
    if (nextDir) {
      setOsuDir(nextDir);
      await startScan(nextDir);
    } else {
      setOsuDir('');
      setScan(null);
    }
  };

  const handleBrowseFolder = async () => {
    setBrowsing(true);
    try {
      const res = await fetch('/api/import/browse', {
        method: 'POST',
        headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify({ initial_dir: osuDir }),
      }).then((r) => r.json());
      if (res.ok && res.path) {
        setOsuDir(res.path);
        setPlayerFilter('');
        setExcludedPlayers([]);
        setExcludeOpen(false);
        setExcludeQuery('');
        await startScan(res.path);
      }
    } finally {
      setBrowsing(false);
    }
  };

  const handleStart = async (
    reanalyzeOnly = false,
    upgradeCachedOnly = false,
    recomputeAll = false,
  ) => {
    setExcludeOpen(false);
    const effectiveFilter = playerFilter || '__ALL__';
    const res = await fetch('/api/import/start', {
      method: 'POST',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify({
        osu_dir: osuDir,
        player_filter: effectiveFilter,
        exclude_players: effectiveFilter === '__ALL__' ? excludedPlayers : [],
        missing_download_mode: upgradeCachedOnly ? 'full_osz' : downloadMode,
        reanalyze_missing_only: reanalyzeOnly,
        upgrade_cached_to_osz_only: upgradeCachedOnly,
        recompute_all_existing: recomputeAll,
        client_target: clientTarget,
      }),
    }).then((r) => r.json());
    if (res.status) {
      setStatus(res.status);
    }
  };

  const handleOpenLazerOszDir = async () => {
    try {
      await fetch('/api/import/open-lazer-osz', { method: 'POST', body: '{}' });
    } catch {}
  };

  const handleRecoverScoresDb = async () => {
    if (!osuDir) return;
    setRecovering(true);
    setRecoverMsg(null);
    try {
      const res = await fetch('/api/import/recover-scores', {
        method: 'POST',
        headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify({ osu_dir: osuDir }),
      }).then((r) => r.json());
      if (res.ok) {
        setRecoverMsg({
          ok: true,
          text: `恢复成功！已自动备份原 scores.db；共合并恢复 ${res.total_scores} 条游戏内本地成绩（新增 ${res.recovered_added} 条，覆盖 ${res.total_beatmaps} 张谱面）。重新打开 osu!stable 即可看到全部本地排行榜与回放！`,
        });
      } else {
        setRecoverMsg({ ok: false, text: res.error || '恢复失败' });
      }
    } catch (e) {
      setRecoverMsg({ ok: false, text: String(e) });
    } finally {
      setRecovering(false);
    }
  };

  const handleCancel = async () => {
    const res = await fetch('/api/import/cancel', {
      method: 'POST',
      headers: { 'Content-Type': 'application/json' },
      body: '{}',
    }).then((r) => r.json());
    if (res.status) {
      setStatus(res.status);
    }
  };

  const isScanning = Boolean(scanProg?.running);
  const isImporting = Boolean(status?.running);
  const pct =
    status && status.total > 0 ? Math.min(100, Math.round((status.done / status.total) * 100)) : 0;

  const isAllPlayersMode = !playerFilter || playerFilter === '__ALL__';
  const excludedSet = new Set(excludedPlayers);
  const excludedScoreCount = (scan?.players || []).reduce(
    (acc, p) => (excludedSet.has(p.name) ? acc + p.count : acc),
    0,
  );
  const effectiveAllCount = Math.max(0, (scan?.mania_scores_total || 0) - excludedScoreCount);
  const excludeQueryLow = excludeQuery.trim().toLowerCase();
  const visibleExcludePlayers = (scan?.players || []).filter((p) => {
    if (!excludeQueryLow) return true;
    const displayName = p.name === 'Unknown' ? 'unknown 无用户名 离线' : p.name.toLowerCase();
    return displayName.includes(excludeQueryLow);
  });

  const toggleExcludePlayer = (name: string) => {
    setExcludedPlayers((prev) =>
      prev.includes(name) ? prev.filter((x) => x !== name) : [...prev, name],
    );
  };

  const hasSecondaryActions =
    !isImporting &&
    !isScanning &&
    ((scan?.existing_cached_only_in_db || 0) > 0 ||
      (scan?.existing_missing_in_db || 0) > 0 ||
      (scan?.existing_total_in_db || 0) > 0 ||
      clientTarget === 'lazer' ||
      (clientTarget === 'stable' && Boolean(osuDir)));

  return (
    <div className="modal-backdrop" onClick={() => !isImporting && onClose()}>
      <div className="modal-panel modal-panel-flex" onClick={(e) => e.stopPropagation()} style={{ maxWidth: 700 }}>
        {/* Pinned Header (never scrolls out of view!) */}
        <div className="modal-header-fixed">
          <div style={{ display: 'flex', alignItems: 'center', gap: 9 }}>
            <Database size={18} color="var(--lazer-cyan)" />
            <h3 style={{ fontSize: 17, fontWeight: 700 }}>导入本地 osu! 历史成绩与生涯回溯</h3>
          </div>
          <button
            type="button"
            className="lazer-btn"
            style={{ padding: '5px 8px' }}
            onClick={onClose}
            title="关闭弹窗（后台导入仍会继续）"
          >
            <X size={15} />
          </button>
        </div>

        {/* Scrollable Body */}
        <div className="modal-body-scroll">
          {/* Top Client Source Switcher (when both Stable & Lazer are installed!) */}
          <div className="form-field" style={{ marginBottom: 12 }}>
            <label>选择要导入回放的客户端</label>
            <div className="client-seg-grid" role="tablist" aria-label="选择要导入回放的客户端">
              <button
                type="button"
                role="tab"
                aria-selected={clientTarget === 'stable'}
                className={`client-seg-btn ${clientTarget === 'stable' ? 'active' : ''}`}
                onClick={() => handleSwitchClient('stable')}
                disabled={isImporting || isScanning}
              >
                <strong>
                  osu!stable{' '}
                  <em className={`client-detect-dot ${detectedStableDir ? 'ok' : ''}`}>
                    {detectedStableDir ? '已检测' : '未检测'}
                  </em>
                </strong>
                <span>读取 osu!.db / scores.db / Data\r · 完整 .osz 解压进 Songs</span>
              </button>
              <button
                type="button"
                role="tab"
                aria-selected={clientTarget === 'lazer'}
                className={`client-seg-btn ${clientTarget === 'lazer' ? 'active' : ''}`}
                onClick={() => handleSwitchClient('lazer')}
                disabled={isImporting || isScanning}
              >
                <strong>
                  osu!lazer{' '}
                  <em className={`client-detect-dot ${detectedLazerDir ? 'ok' : ''}`}>
                    {detectedLazerDir ? '已检测' : '未检测'}
                  </em>
                </strong>
                <span>读取 exports / 导出 .osr 回放 · 完整 .osz 保存至导出目录</span>
              </button>
            </div>
          </div>

          {/* Directory Row */}
          <div className="form-field" style={{ marginBottom: 12 }}>
            <label>
              <FolderOpen size={12} style={{ verticalAlign: '-1px', marginRight: 5 }} />
              {clientTarget === 'lazer'
                ? 'osu!lazer 数据目录或 .osr 回放文件夹'
                : 'osu!stable 安装目录（含 osu!.db / scores.db / Data\\r）'}
            </label>
            <div style={{ display: 'flex', gap: 8 }}>
              <input
                type="text"
                className="lazer-input"
                style={{ flex: 1 }}
                value={osuDir}
                onChange={(e) => setOsuDir(e.target.value)}
                placeholder={clientTarget === 'lazer' ? '例如 C:\\Users\\...\\AppData\\Roaming\\osu' : '例如 G:\\osu!'}
                disabled={isImporting || isScanning}
              />
              <button
                type="button"
                className="lazer-btn"
                onClick={handleBrowseFolder}
                disabled={browsing || isImporting || isScanning}
                title="打开系统文件夹选择窗口"
              >
                <FolderSearch size={13} color="var(--lazer-cyan)" />
                {browsing ? '选择中…' : '浏览目录'}
              </button>
              <button
                type="button"
                className="lazer-btn"
                onClick={() => startScan()}
                disabled={isScanning || isImporting}
              >
                <RefreshCw size={13} />
                {isScanning ? '扫描中…' : '重新扫描'}
              </button>
            </div>
          </div>

          {/* Live Scan Progress Bar */}
          {isScanning && scanProg && (
            <div
              style={{
                padding: '12px 14px',
                borderRadius: 14,
                background: 'var(--lazer-grad-soft)',
                border: '1px solid var(--border-strong)',
                marginBottom: 12,
              }}
            >
              <div style={{ display: 'flex', justifyContent: 'space-between', fontSize: 12.5, fontWeight: 700, marginBottom: 6 }}>
                <span>{scanProg.step_text || '正在扫描 osu! 本地数据…'}</span>
                <span>{scanProg.pct}%</span>
              </div>
              <div className="msd-track" style={{ height: 7 }}>
                <div
                  className="msd-fill"
                  style={{
                    width: `${Math.max(4, scanProg.pct)}%`,
                    background: 'var(--lazer-grad)',
                  }}
                />
              </div>
            </div>
          )}

          {/* Scan Error */}
          {!isScanning && scan && !scan.ok && (
            <div
              style={{
                padding: '10px 13px',
                borderRadius: 12,
                background: 'rgba(255, 102, 170, 0.12)',
                border: '1px solid rgba(255, 102, 170, 0.35)',
                color: 'var(--lazer-pink)',
                fontSize: 12.5,
                marginBottom: 12,
              }}
            >
              {scan.error || '目录扫描失败'}
            </div>
          )}

          {/* Scan Preview & Balanced 2-Column Options */}
          {!isScanning && scan?.ok && (
            <div
              style={{
                padding: '12px 14px',
                borderRadius: 14,
                background: 'var(--bg-surface-soft)',
                border: '1px solid var(--border-subtle)',
                marginBottom: 12,
                display: 'flex',
                flexDirection: 'column',
                gap: 10,
              }}
            >
              <div style={{ display: 'flex', gap: 7, flexWrap: 'wrap' }}>
                <span className="pill-tag" style={{ color: 'var(--lazer-cyan)' }}>
                  Mania 历史成绩 {scan.mania_scores_total} 条
                </span>
                <span className="pill-tag">回放文件 {scan.osr_total_files} 个</span>
                <span className="pill-tag" style={{ color: 'var(--lazer-mint)' }}>
                  本地匹配谱面 {scan.matched_local} 条
                </span>
                <span className="pill-tag" style={{ color: 'var(--lazer-gold)' }}>
                  本地缺失谱面 {scan.missing_local} 条 ({scan.unique_missing_maps ?? 0} 张不重复)
                </span>
                <span className="pill-tag" style={{ color: 'var(--lazer-pink)' }}>
                  预估下载占用:{' '}
                  {downloadMode === 'full_osz'
                    ? `约 ${formatBytes((scan.unique_missing_maps || 0) * 4_600_000)}`
                    : downloadMode === 'osu_only'
                      ? `约 ${formatBytes((scan.unique_missing_maps || 0) * 35_000)}`
                      : '0 B (不下载)'}
                </span>
                {(scan.realm_legacy_count || 0) > 0 && (
                  <span className="pill-tag" style={{ color: 'var(--lazer-cyan)' }}>
                    client.realm 旧版成绩 {scan.realm_legacy_count} 条
                  </span>
                )}
              </div>

              {(scan.osu_db_error || scan.scores_db_error || scan.realm_error) && (
                <div
                  style={{
                    padding: '8px 10px',
                    borderRadius: 10,
                    background: 'rgba(255, 102, 170, 0.12)',
                    border: '1px solid rgba(255, 102, 170, 0.35)',
                    color: 'var(--lazer-pink)',
                    fontSize: 12,
                  }}
                >
                  {scan.osu_db_error && <div>osu!.db 解析异常：{scan.osu_db_error}</div>}
                  {scan.scores_db_error && <div>scores.db 解析异常：{scan.scores_db_error}</div>}
                  {scan.realm_error && <div>client.realm 解析异常：{scan.realm_error}</div>}
                </div>
              )}

              <div className="form-grid" style={{ marginTop: 2, alignItems: 'stretch' }}>
                <div className="form-field">
                  <label>过滤玩家名（支持搜索，排除他人回放）</label>
                  <LazerDropdown
                    value={playerFilter || '__ALL__'}
                    disabled={isImporting}
                    searchable
                    onChange={(v) => setPlayerFilter(v)}
                    options={[
                      {
                        value: '__ALL__',
                        label:
                          excludedPlayers.length > 0
                            ? `全部玩家 (${effectiveAllCount} / ${scan.mania_scores_total} 条)`
                            : `全部玩家 (${scan.mania_scores_total} 条)`,
                        sub:
                          excludedPlayers.length > 0
                            ? `已排除 ${excludedPlayers.length} 个 ID (-${excludedScoreCount} 条)`
                            : '包含目录内所有本地回放',
                      },
                      ...(scan.players || []).map((p) => ({
                        value: p.name,
                        label:
                          p.name === 'Unknown'
                            ? `Unknown / 无用户名 (${p.count} 条)`
                            : `${p.name} (${p.count} 条)`,
                        sub:
                          p.name === scan.detected_player
                            ? '本机 osu! 账号'
                            : p.name === 'Unknown'
                              ? '离线或空用户名回放'
                              : undefined,
                      })),
                    ]}
                  />
                </div>

                <div className="form-field">
                  <label>
                    <CloudDownload size={12} style={{ verticalAlign: '-1px', marginRight: 4 }} />
                    本地缺失谱面处理方式
                  </label>
                  <LazerDropdown
                    value={downloadMode}
                    disabled={isImporting}
                    onChange={(v) => setDownloadMode(v as MissingDownloadMode)}
                    options={[
                      {
                        value: 'full_osz',
                        label: clientTarget === 'lazer' ? '下载完整 .osz 导出包' : '下载完整 .osz 到 Songs',
                        sub:
                          clientTarget === 'lazer'
                            ? '含音乐与 BG，保存至 data/lazer_osz 拖入 Lazer'
                            : '含音乐与 BG，按真实歌名命名并解压到 Songs',
                      },
                      {
                        value: 'osu_only',
                        label: '仅下载 .osu 文本缓存 (~30KB)',
                        sub: '只用于算段位，不改动游戏 Songs 目录',
                      },
                      {
                        value: 'none',
                        label: '不联网下载（纯离线）',
                        sub: '缺失谱面仅记入每日 PC，不污染巅峰榜',
                      },
                    ]}
                  />
                </div>
              </div>

              {isAllPlayersMode && (scan.players?.length || 0) > 1 && (
                <div className="exclude-players-box">
                  <div className="exclude-players-head">
                    <button
                      type="button"
                      className="exclude-players-toggle"
                      onClick={() => setExcludeOpen((v) => !v)}
                    >
                      <UserX size={13} color={excludedPlayers.length > 0 ? 'var(--lazer-pink)' : 'var(--lazer-cyan)'} />
                      <span className="exclude-players-title">排除不需要的玩家 ID</span>
                      <span className={`exclude-players-meta ${excludedPlayers.length > 0 ? 'active' : ''}`}>
                        {isImporting
                          ? excludedPlayers.length > 0
                            ? `已锁定排除 ${excludedPlayers.length} 个 (-${excludedScoreCount} 条) · 点击可展开查看`
                            : '导入中已锁定选择 · 点击可展开查看'
                          : excludedPlayers.length > 0
                            ? `已排除 ${excludedPlayers.length} 个 (-${excludedScoreCount} 条) · 将导入 ${effectiveAllCount} 条`
                            : `点击展开勾选（共 ${scan.players?.length || 0} 个 ID）`}
                      </span>
                      <ChevronDown
                        size={14}
                        className={`lazer-dd-chev ${excludeOpen ? 'open' : ''}`}
                      />
                    </button>
                    {excludedPlayers.length > 0 && (
                      <button
                        type="button"
                        className="exclude-players-clear"
                        disabled={isImporting}
                        onClick={() => setExcludedPlayers([])}
                      >
                        清空
                      </button>
                    )}
                  </div>

                  {!excludeOpen && excludedPlayers.length > 0 && (
                    <div className="exclude-players-summary-chips">
                      {excludedPlayers.map((name) => {
                        const found = (scan.players || []).find((p) => p.name === name);
                        return (
                          <button
                            key={name}
                            type="button"
                            className="exclude-player-chip excluded"
                            disabled={isImporting}
                            onClick={() => toggleExcludePlayer(name)}
                            title="点击取消排除"
                          >
                            <span>{name === 'Unknown' ? 'Unknown / 无用户名' : name}</span>
                            {found && <em className="exclude-player-cnt">{found.count}</em>}
                            <X size={11} />
                          </button>
                        );
                      })}
                    </div>
                  )}

                  {excludeOpen && (
                    <div className="exclude-players-body">
                      {(scan.players?.length || 0) > 6 && (
                        <div className="lazer-dd-search-row">
                          <Search size={12} color="var(--text-muted)" />
                          <input
                            type="text"
                            className="lazer-dd-search-input"
                            placeholder="搜索要排除的玩家名…"
                            value={excludeQuery}
                            onChange={(e) => setExcludeQuery(e.target.value)}
                            disabled={isImporting}
                          />
                          {excludeQuery && (
                            <button
                              type="button"
                              className="exclude-search-clear"
                              onClick={() => setExcludeQuery('')}
                              aria-label="清空搜索"
                            >
                              <X size={11} />
                            </button>
                          )}
                        </div>
                      )}
                      <div className="exclude-players-chips">
                        {visibleExcludePlayers.length === 0 ? (
                          <span className="exclude-players-empty">无匹配的玩家 ID</span>
                        ) : (
                          visibleExcludePlayers.map((p) => {
                            const isExcl = excludedSet.has(p.name);
                            return (
                              <button
                                key={p.name}
                                type="button"
                                className={`exclude-player-chip ${isExcl ? 'excluded' : ''}`}
                                disabled={isImporting}
                                onClick={() => toggleExcludePlayer(p.name)}
                                title={isExcl ? '点击取消排除' : '点击排除此玩家 ID'}
                              >
                                <span className="exclude-player-name">
                                  {p.name === 'Unknown' ? 'Unknown / 无用户名' : p.name}
                                </span>
                                <em className="exclude-player-cnt">{p.count}</em>
                                {isExcl && <X size={11} style={{ flexShrink: 0 }} />}
                              </button>
                            );
                          })
                        )}
                      </div>
                    </div>
                  )}
                </div>
              )}

              <div className="import-mode-hint-box">
                {downloadMode === 'full_osz'
                  ? clientTarget === 'lazer'
                    ? 'Lazer 模式：完整 .osz 将按「曲师 - 曲名」保存至 data/lazer_osz，下载完点下方「打开 Lazer .osz 目录」全选拖入 osu!lazer 即可（含音乐+BG）。'
                    : 'Stable 模式：自动从 Sayobot / Nerinyan / Mino 下载完整无视频 .osz，按真实歌名解压到 Songs，进游戏按 F5 即可直接游玩。'
                  : downloadMode === 'osu_only'
                    ? '轻量模式：仅拉取 .osu 文本到程序缓存用于定级，不会往游戏目录写入文件；日后随时可点下方「补下完整 .osz」升级。'
                    : '纯离线模式：缺失谱面仅记入历史流水与每日 PC（标为未定级），日后随时可切换下载模式并点「补算缺失谱面」。'}
              </div>
            </div>
          )}

          {/* Live Import Progress Area */}
          {status && status.phase !== 'idle' && (
            <div
              style={{
                padding: '12px 14px',
                borderRadius: 14,
                background: 'var(--lazer-grad-soft)',
                border: '1px solid var(--border-strong)',
                marginBottom: 12,
              }}
            >
              <div style={{ display: 'flex', justifyContent: 'space-between', fontSize: 12.5, fontWeight: 700, marginBottom: 6, gap: 8, flexWrap: 'wrap' }}>
                <span>
                  {isImporting
                    ? status.phase === 'recomputing_all'
                      ? '正在按标准 OD 与 Vibro 规则重算全部旧成绩…'
                      : status.phase === 'reanalyzing'
                        ? '正在补算缺失谱面…'
                        : status.phase === 'upgrading_osz'
                          ? '正在将仅缓存 .osu 的谱面升级为完整 .osz（含音乐+BG）…'
                          : '正在批量解析并导入历史成绩…'
                    : status.phase === 'done'
                      ? '导入完成！日历与巅峰榜已自动更新'
                      : status.phase === 'cancelled'
                        ? '已手动停止导入（已完成部分已保留）'
                        : `异常: ${status.last_error}`}
                </span>
                <span>
                  {status.done} / {status.total} ({pct}%)
                </span>
              </div>

              <div className="msd-track" style={{ height: 7, marginBottom: 8 }}>
                <div
                  className="msd-fill"
                  style={{
                    width: `${pct}%`,
                    background: 'var(--lazer-grad)',
                  }}
                />
              </div>

              <div
                style={{
                  display: 'flex',
                  justifyContent: 'space-between',
                  alignItems: 'center',
                  flexWrap: 'wrap',
                  gap: 8,
                  fontSize: 11.5,
                  color: 'var(--text-secondary)',
                  marginBottom: 8,
                }}
              >
                <span>
                  已耗时: <strong>{formatClock(status.elapsed_sec || 0)}</strong>
                  {isImporting && (
                    <>
                      {' · '}预计剩余:{' '}
                      <strong style={{ color: 'var(--lazer-cyan)' }}>
                        {(status.eta_sec || 0) > 0 ? formatClock(status.eta_sec || 0) : '计算中…'}
                      </strong>
                    </>
                  )}
                </span>
                <span>
                  已占用空间: <strong style={{ color: 'var(--lazer-pink)' }}>{formatBytes(status.downloaded_bytes || 0)}</strong>
                  {(status.estimated_total_bytes || 0) > 0 && (
                    <>
                      {' / '}预估总占用: <strong>{formatBytes(status.estimated_total_bytes || 0)}</strong>
                    </>
                  )}
                </span>
              </div>

              {status.current_dl?.active && (
                <div
                  style={{
                    padding: '8px 10px',
                    borderRadius: 10,
                    background: 'rgba(13, 15, 29, 0.48)',
                    border: '1px solid rgba(86, 204, 255, 0.30)',
                    marginBottom: 8,
                  }}
                >
                  <div style={{ display: 'flex', justifyContent: 'space-between', gap: 8, fontSize: 11, marginBottom: 4 }}>
                    <span style={{ color: 'var(--lazer-cyan)', fontWeight: 700, whiteSpace: 'nowrap', overflow: 'hidden', textOverflow: 'ellipsis' }}>
                      正在下载 ({status.current_dl.mirror}): {status.current_dl.song}
                    </span>
                    <span style={{ whiteSpace: 'nowrap', color: 'var(--text-secondary)' }}>
                      {formatBytes(status.current_dl.bytes)}
                      {status.current_dl.total_bytes > 0
                        ? ` / ${formatBytes(status.current_dl.total_bytes)} (${status.current_dl.pct}%)`
                        : ''}
                    </span>
                  </div>
                  <div className="msd-track" style={{ height: 5 }}>
                    <div
                      className="msd-fill"
                      style={{
                        width: `${
                          status.current_dl.total_bytes > 0
                            ? status.current_dl.pct
                            : Math.min(92, Math.max(12, Math.floor((status.current_dl.bytes / 4_000_000) * 100)))
                        }%`,
                        background: 'linear-gradient(90deg, #56ccff, #ff66aa)',
                      }}
                    />
                  </div>
                </div>
              )}

              {status.current_song && (
                <div style={{ fontSize: 11.5, color: 'var(--text-secondary)', whiteSpace: 'nowrap', overflow: 'hidden', textOverflow: 'ellipsis', marginBottom: 6 }}>
                  当前: {status.current_song}
                </div>
              )}

              <div style={{ display: 'flex', gap: 10, flexWrap: 'wrap', fontSize: 11.5, color: 'var(--text-secondary)' }}>
                <span>新导入: <strong>{status.imported}</strong></span>
                <span>已存在跳过: <strong>{status.skipped_existing}</strong></span>
                {(status.downloaded_osz || 0) > 0 && (
                  <span style={{ color: 'var(--lazer-cyan)' }}>
                    已下载完整 .osz: <strong>{status.downloaded_osz}</strong> 套
                  </span>
                )}
                <span>联网补全: <strong>{status.fetched_online}</strong></span>
                <span>谱面缺失: <strong>{status.missing_maps}</strong></span>
                {status.reanalyzed > 0 && <span>补算/升级成功: <strong>{status.reanalyzed}</strong></span>}
              </div>
            </div>
          )}
        </div>

        {/* Pinned, Edge-to-Edge Aligned Action Footer */}
        <div className="import-footer-stack">
          {recoverMsg && (
            <div
              style={{
                padding: '9px 12px',
                borderRadius: 11,
                fontSize: 12,
                lineHeight: 1.45,
                background: recoverMsg.ok ? 'rgba(60, 224, 184, 0.13)' : 'rgba(255, 102, 170, 0.13)',
                border: `1px solid ${recoverMsg.ok ? 'rgba(60, 224, 184, 0.42)' : 'rgba(255, 102, 170, 0.42)'}`,
                color: recoverMsg.ok ? 'var(--lazer-mint)' : 'var(--lazer-pink)',
              }}
            >
              {recoverMsg.text}
            </div>
          )}

          {hasSecondaryActions && (
            <div className="import-secondary-grid">
              {clientTarget === 'stable' && Boolean(osuDir) && (
                <button
                  type="button"
                  className="lazer-btn import-action-btn"
                  disabled={recovering}
                  onClick={handleRecoverScoresDb}
                  title="把 Data\r 里的所有 .osr 回放合并重建回 scores.db（自动备份原文件，需先关闭 osu!stable）"
                  style={{ borderColor: 'rgba(60, 224, 184, 0.42)', color: 'var(--lazer-mint)' }}
                >
                  <Database size={13} />
                  {recovering ? '正在重建 scores.db…' : '恢复游戏内成绩 (scores.db)'}
                </button>
              )}
              {(scan?.existing_cached_only_in_db || 0) > 0 && (
                <button
                  type="button"
                  className="lazer-btn import-action-btn"
                  onClick={() => handleStart(false, true)}
                  title="为之前仅缓存了 .osu 文本的记录补下完整 .osz（含音乐与 BG），不会被跳过"
                  style={{ borderColor: 'rgba(86, 204, 255, 0.38)', color: 'var(--lazer-cyan)' }}
                >
                  <CloudDownload size={13} />
                  补下完整 .osz ({scan?.existing_cached_only_in_db} 条缓存谱)
                </button>
              )}
              {(scan?.existing_missing_in_db || 0) > 0 && (
                <button
                  type="button"
                  className="lazer-btn import-action-btn"
                  onClick={() => handleStart(true, false, false)}
                  title="对之前标为“谱面缺失·未定级”的历史成绩重新匹配或联网补算"
                >
                  <RefreshCw size={13} />
                  补算缺失谱面 ({scan?.existing_missing_in_db} 条)
                </button>
              )}
              {(scan?.existing_total_in_db || 0) > 0 && (
                <button
                  type="button"
                  className="lazer-btn import-action-btn"
                  onClick={() => handleStart(false, false, true)}
                  title="用本地 .osr 回放按标准 OD（4K RC OD9 / LN OD8+V2 · 7K RC OD8.5 / LN OD5+V2 · Vibro OD7）重新折算全部旧成绩并分离 Vibro 震谱"
                  style={{ borderColor: 'rgba(255, 122, 89, 0.44)', color: '#ff9073' }}
                >
                  <RefreshCw size={13} />
                  重算旧成绩 ({scan?.existing_total_in_db} 条)
                </button>
              )}
              {clientTarget === 'lazer' && (
                <button
                  type="button"
                  className="lazer-btn import-action-btn"
                  onClick={handleOpenLazerOszDir}
                  title="打开保存的 Lazer 完整 .osz 文件夹，全选拖进 osu!lazer 即可批量导入"
                >
                  <FolderOpen size={13} />
                  打开 Lazer .osz 目录
                </button>
              )}
            </div>
          )}

          {isImporting ? (
            <button
              type="button"
              className="lazer-btn danger import-primary-full"
              disabled={Boolean(status?.cancelling)}
              onClick={handleCancel}
            >
              {status?.cancelling ? '正在停止当前导入任务…' : '停止当前导入任务'}
            </button>
          ) : (
            <button
              type="button"
              className="lazer-btn primary import-primary-full"
              disabled={!scan?.ok || isScanning}
              onClick={() => handleStart(false, false)}
            >
              <Play size={14} />
              开始导入 {clientTarget === 'lazer' ? 'osu!lazer' : 'osu!stable'} 历史成绩
            </button>
          )}
        </div>
      </div>
    </div>
  );
};
