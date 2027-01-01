import React, { useEffect, useState } from 'react';
import { Play, Search, X } from 'lucide-react';
import { PreviewMapEntry } from '../types';

interface SongDrawerModalProps {
  open: boolean;
  selectedDate: string;
  onClose: () => void;
  onSelectPreview: (osuPath: string, rate: number) => Promise<void>;
  onRecordManualPlay: (payload: {
    osu_path: string;
    rate: number;
    acc_pct: number;
    is_score_v2: boolean;
    date_key: string;
  }) => Promise<void>;
}

export const SongDrawerModal: React.FC<SongDrawerModalProps> = ({
  open,
  selectedDate,
  onClose,
  onSelectPreview,
  onRecordManualPlay,
}) => {
  const [query, setQuery] = useState('');
  const [maps, setMaps] = useState<PreviewMapEntry[]>([]);
  const [loading, setLoading] = useState(false);
  const [pickedPath, setPickedPath] = useState('');
  const [rate, setRate] = useState(1.0);
  const [accPct, setAccPct] = useState(96.4);
  const [isSv2, setIsSv2] = useState(false);
  const [submitting, setSubmitting] = useState(false);

  useEffect(() => {
    if (!open) return;
    let cancelled = false;
    setLoading(true);
    fetch(`/api/preview-maps?q=${encodeURIComponent(query)}&limit=100`)
      .then((r) => r.json())
      .then((d) => {
        if (!cancelled) {
          const list: PreviewMapEntry[] = d.maps || [];
          setMaps(list);
          if (list.length > 0 && !pickedPath) {
            setPickedPath(list[0].osu_path);
          }
        }
      })
      .catch(() => {})
      .finally(() => {
        if (!cancelled) setLoading(false);
      });
    return () => {
      cancelled = true;
    };
  }, [open, query]);

  if (!open) return null;

  return (
    <div className="modal-backdrop" onClick={onClose}>
      <div className="modal-panel" onClick={(e) => e.stopPropagation()}>
        <div className="section-header-row">
          <div className="section-title-group">
            <div className="section-accent-bar" />
            <h2>本地谱面实时难度试算 & 成绩录入</h2>
          </div>
          <button type="button" className="lazer-btn" onClick={onClose} style={{ padding: '5px 10px' }}>
            <X size={15} />
          </button>
        </div>

        <p style={{ fontSize: 12.5, color: 'var(--text-secondary)', marginBottom: 12 }}>
          支持从自动探测到的 <strong>osu! Songs</strong> 目录以及工作区谱包中选歌，试算任意倍速下的 MMA 段位，或手动补录单次成绩到{' '}
          <strong>{selectedDate}</strong>。
        </p>

        <div style={{ display: 'flex', gap: 8, marginBottom: 10 }}>
          <div style={{ position: 'relative', flex: 1 }}>
            <Search
              size={14}
              style={{ position: 'absolute', left: 11, top: '50%', transform: 'translateY(-50%)', color: 'var(--text-muted)' }}
            />
            <input
              className="lazer-input"
              style={{ width: '100%', paddingLeft: 32 }}
              placeholder="搜索曲名、谱师或难度名…"
              value={query}
              onChange={(e) => setQuery(e.target.value)}
            />
          </div>
        </div>

        <div
          style={{
            maxHeight: 240,
            overflowY: 'auto',
            borderRadius: 13,
            border: '1px solid var(--border-subtle)',
            background: 'var(--bg-surface-soft)',
            padding: 6,
            marginBottom: 14,
          }}
        >
          {loading ? (
            <div style={{ padding: 18, textAlign: 'center', fontSize: 12.5, color: 'var(--text-muted)' }}>正在扫描本地 Mania 谱面…</div>
          ) : maps.length === 0 ? (
            <div style={{ padding: 18, textAlign: 'center', fontSize: 12.5, color: 'var(--text-muted)' }}>
              未找到匹配的 .osu 谱面（可在右上角「设置」中指定自定义 osu! Songs 路径）
            </div>
          ) : (
            maps.map((m) => {
              const active = pickedPath === m.osu_path;
              return (
                <div
                  key={m.osu_path}
                  onClick={() => setPickedPath(m.osu_path)}
                  style={{
                    padding: '8px 10px',
                    borderRadius: 9,
                    cursor: 'pointer',
                    background: active ? 'rgba(255, 102, 170, 0.16)' : 'transparent',
                    border: active ? '1px solid rgba(255, 102, 170, 0.45)' : '1px solid transparent',
                    display: 'flex',
                    justifyContent: 'space-between',
                    alignItems: 'center',
                    gap: 8,
                    marginBottom: 3,
                  }}
                >
                  <div style={{ minWidth: 0 }}>
                    <div style={{ fontSize: 13, fontWeight: 700, whiteSpace: 'nowrap', overflow: 'hidden', textOverflow: 'ellipsis' }}>
                      {m.title} <span style={{ color: 'var(--lazer-pink)' }}>[{m.version}]</span>
                    </div>
                    <div style={{ fontSize: 11, color: 'var(--text-muted)' }}>
                      {m.artist} · {m.keys}K · {m.source}
                    </div>
                  </div>
                  <button
                    type="button"
                    className="lazer-btn"
                    style={{ padding: '4px 10px', fontSize: 11, flexShrink: 0 }}
                    onClick={async (e) => {
                      e.stopPropagation();
                      setPickedPath(m.osu_path);
                      setSubmitting(true);
                      try {
                        await onSelectPreview(m.osu_path, rate);
                        onClose();
                      } finally {
                        setSubmitting(false);
                      }
                    }}
                  >
                    <Play size={11} /> 仅预览难度
                  </button>
                </div>
              );
            })
          )}
        </div>

        <div className="form-grid">
          <div className="form-field">
            <label>游玩倍速 (Rate): {rate.toFixed(2)}x</label>
            <input
              type="range"
              min={0.7}
              max={1.8}
              step={0.05}
              value={rate}
              onChange={(e) => setRate(Number(e.target.value))}
              style={{ accentColor: 'var(--lazer-pink)', marginTop: 6 }}
            />
          </div>

          <div className="form-field">
            <label>游玩准确率 (%): {accPct.toFixed(2)}%</label>
            <input
              className="lazer-input"
              type="number"
              min={60}
              max={100}
              step={0.05}
              value={accPct}
              onChange={(e) => setAccPct(Number(e.target.value))}
            />
          </div>
        </div>

        <div style={{ display: 'flex', alignItems: 'center', justifyContent: 'space-between', marginTop: 14, flexWrap: 'wrap', gap: 10 }}>
          <label style={{ display: 'inline-flex', alignItems: 'center', gap: 7, fontSize: 12.5, cursor: 'pointer' }}>
            <input type="checkbox" checked={isSv2} onChange={(e) => setIsSv2(e.target.checked)} />
            使用 ScoreV2 计分模式（面条 LN 谱面会自动启用 V2 97% 判定）
          </label>

          <div style={{ display: 'flex', gap: 8 }}>
            <button
              type="button"
              className="lazer-btn"
              disabled={!pickedPath || submitting}
              onClick={async () => {
                if (!pickedPath) return;
                setSubmitting(true);
                try {
                  await onSelectPreview(pickedPath, rate);
                  onClose();
                } finally {
                  setSubmitting(false);
                }
              }}
            >
              加载到顶部看板
            </button>
            <button
              type="button"
              className="lazer-btn primary"
              disabled={!pickedPath || submitting}
              onClick={async () => {
                if (!pickedPath) return;
                setSubmitting(true);
                try {
                  await onRecordManualPlay({
                    osu_path: pickedPath,
                    rate,
                    acc_pct: accPct,
                    is_score_v2: isSv2,
                    date_key: selectedDate,
                  });
                  onClose();
                } finally {
                  setSubmitting(false);
                }
              }}
            >
              {submitting ? '正在计算段位…' : `记录成绩到 ${selectedDate}`}
            </button>
          </div>
        </div>
      </div>
    </div>
  );
};
