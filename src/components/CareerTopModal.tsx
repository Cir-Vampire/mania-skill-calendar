import React, { useEffect, useState } from 'react';
import { Calendar, Trophy, X } from 'lucide-react';
import {
  ALL_SKILLSET_ORDER,
  KeyModeFilter,
  PlayRecord,
  SKILLSET_VISUALS,
  SkillsetKey,
  formatTierPill,
} from '../types';

interface CareerTopModalProps {
  open: boolean;
  initialSkillset: SkillsetKey;
  initialKeyMode: KeyModeFilter;
  onClose: () => void;
  onJumpToDate: (dateKey: string) => void;
}

const KEY_OPTS: Array<{ value: KeyModeFilter; label: string }> = [
  { value: '4', label: '4K' },
  { value: '6', label: '6K' },
  { value: '7', label: '7K' },
  { value: 'all', label: '全部键数' },
];

export const CareerTopModal: React.FC<CareerTopModalProps> = ({
  open,
  initialSkillset,
  initialKeyMode,
  onClose,
  onJumpToDate,
}) => {
  const [skillset, setSkillset] = useState<SkillsetKey>(initialSkillset);
  const [keyMode, setKeyMode] = useState<KeyModeFilter>(initialKeyMode);
  const [dedupMap, setDedupMap] = useState<boolean>(true);
  const [loading, setLoading] = useState<boolean>(false);
  const [plays, setPlays] = useState<PlayRecord[]>([]);

  useEffect(() => {
    if (open) {
      setSkillset(initialSkillset);
      setKeyMode(initialKeyMode);
    }
  }, [open, initialSkillset, initialKeyMode]);

  useEffect(() => {
    if (!open) return;
    let cancelled = false;
    setLoading(true);
    const kq = keyMode === 'all' ? '' : `&keys=${encodeURIComponent(keyMode)}`;
    fetch(`/api/career/top?skillset=${encodeURIComponent(skillset)}${kq}&limit=50&dedup=${dedupMap ? '1' : '0'}`)
      .then((r) => r.json())
      .then((data) => {
        if (!cancelled) {
          setPlays(Array.isArray(data?.plays) ? data.plays : []);
        }
      })
      .catch(() => {
        if (!cancelled) setPlays([]);
      })
      .finally(() => {
        if (!cancelled) setLoading(false);
      });
    return () => {
      cancelled = true;
    };
  }, [open, skillset, keyMode, dedupMap]);

  if (!open) return null;

  const vis = SKILLSET_VISUALS[skillset] || SKILLSET_VISUALS.jack;

  return (
    <div className="modal-backdrop" onClick={onClose}>
      <div
        className="modal-panel modal-panel-flex"
        onClick={(e) => e.stopPropagation()}
        style={{ maxWidth: 780, maxHeight: '88vh' }}
      >
        {/* Pinned Header */}
        <div className="modal-header-fixed">
          <div style={{ display: 'flex', alignItems: 'center', gap: 9 }}>
            <Trophy size={18} color={vis.color} />
            <h3 style={{ fontSize: 17, fontWeight: 700 }}>
              生涯最强谱面排行 · {keyMode === 'all' ? '全键数' : `${keyMode}K`} · {vis.zh} ({vis.en})
            </h3>
          </div>
          <button type="button" className="lazer-btn" style={{ padding: '5px 8px' }} onClick={onClose}>
            <X size={15} />
          </button>
        </div>

        {/* Sticky Filter Bar: 5 Skillsets + 4K/6K/7K/All + Dedup */}
        <div className="top-modal-controls">
          <div className="plays-sort-bar" role="tablist" aria-label="选择键型">
            {ALL_SKILLSET_ORDER.map((sk) => {
              const v = SKILLSET_VISUALS[sk];
              const active = skillset === sk;
              return (
                <button
                  key={sk}
                  type="button"
                  role="tab"
                  aria-selected={active}
                  className={`sort-chip-btn ${active ? 'active' : ''}`}
                  onClick={() => setSkillset(sk)}
                  style={
                    active
                      ? { background: v.softBg, borderColor: `${v.color}66`, color: v.color }
                      : undefined
                  }
                >
                  {v.zh} · {v.en}
                </button>
              );
            })}
          </div>

          <div style={{ display: 'flex', alignItems: 'center', gap: 8, flexWrap: 'wrap' }}>
            <div className="plays-sort-bar" role="tablist" aria-label="选择键数">
              {KEY_OPTS.map((opt) => (
                <button
                  key={opt.value}
                  type="button"
                  role="tab"
                  aria-selected={keyMode === opt.value}
                  className={`sort-chip-btn ${keyMode === opt.value ? 'active' : ''}`}
                  onClick={() => setKeyMode(opt.value)}
                >
                  {opt.label}
                </button>
              ))}
            </div>

            <label
              style={{
                display: 'inline-flex',
                alignItems: 'center',
                gap: 5,
                fontSize: 11.5,
                color: 'var(--text-secondary)',
                cursor: 'pointer',
                userSelect: 'none',
              }}
            >
              <input
                type="checkbox"
                checked={dedupMap}
                onChange={(e) => setDedupMap(e.target.checked)}
                style={{ accentColor: 'var(--lazer-pink)' }}
              />
              同谱仅留最强
            </label>
          </div>
        </div>

        {/* Scrollable Ranked Plays */}
        <div className="modal-body-scroll" style={{ paddingBottom: 16 }}>
          {loading ? (
            <div style={{ padding: '36px 0', textAlign: 'center', color: 'var(--text-muted)', fontSize: 13 }}>
              正在加载 {keyMode === 'all' ? '全键数' : `${keyMode}K`} · {vis.zh} 最强谱面排行…
            </div>
          ) : plays.length === 0 ? (
            <div
              style={{
                padding: '36px 16px',
                textAlign: 'center',
                borderRadius: 14,
                background: 'var(--bg-surface-soft)',
                border: '1px dashed var(--border-subtle)',
                color: 'var(--text-muted)',
                fontSize: 13,
              }}
            >
              当前「{keyMode === 'all' ? '全部键数' : `${keyMode}K`} · {vis.zh} ({vis.en})」还没有定级记录。
            </div>
          ) : (
            <div style={{ display: 'flex', flexDirection: 'column', gap: 8 }}>
              {plays.map((p, idx) => {
                const rank = idx + 1;
                const rankCls =
                  rank === 1 ? 'rank-1' : rank === 2 ? 'rank-2' : rank === 3 ? 'rank-3' : '';
                return (
                  <div className="play-row-card top-rank-card" key={`${p.id}-${idx}`}>
                    <div className={`top-rank-num ${rankCls}`}>#{rank}</div>

                    <div className="play-thumb-wrap top-rank-thumb">
                      {p.bg_path ? (
                        <img
                          src={`/api/thumb?path=${encodeURIComponent(p.bg_path)}&md5=${encodeURIComponent(p.beatmap_md5 || '')}`}
                          alt=""
                          loading="lazy"
                          className="play-thumb-img"
                          onError={(e) => {
                            (e.currentTarget as HTMLImageElement).style.display = 'none';
                          }}
                        />
                      ) : null}
                      <div
                        className="play-thumb-fallback"
                        style={{ background: `linear-gradient(135deg, ${vis.softBg}, rgba(18, 22, 40, 0.9))`, color: vis.color }}
                      >
                        {vis.zh}
                      </div>
                    </div>

                    <div style={{ minWidth: 0, flex: 1 }}>
                      <div style={{ display: 'flex', alignItems: 'center', gap: 6, flexWrap: 'wrap', marginBottom: 2 }}>
                        <span className="pill-tag" style={{ padding: '1px 7px', fontSize: 10.5 }}>
                          {p.keys}K
                        </span>
                        <span style={{ fontSize: 11, color: 'var(--text-muted)' }}>
                          {p.rate.toFixed(2)}x ({p.mods_str}) · {p.rate_star.toFixed(2)} ★
                        </span>
                        {p.is_ln_rc_dual && (
                          <span
                            className="pill-tag"
                            style={{
                              padding: '1px 7px',
                              fontSize: 10,
                              background: 'rgba(180, 144, 255, 0.14)',
                              borderColor: 'rgba(180, 144, 255, 0.42)',
                              color: '#b490ff',
                            }}
                          >
                            LN·常规双轨
                          </span>
                        )}
                      </div>

                      <div className="play-song-name" style={{ whiteSpace: 'nowrap', overflow: 'hidden', textOverflow: 'ellipsis' }}>
                        {p.title}
                      </div>
                      <div className="play-song-ver" style={{ whiteSpace: 'nowrap', overflow: 'hidden', textOverflow: 'ellipsis' }}>
                        [{p.version}] {p.artist ? `· ${p.artist}` : ''} ·{' '}
                        <strong>
                          {p.od_target != null && p.od_acc != null
                            ? `OD${p.od_target}${p.score_algo === 'ScoreV2' ? '+V2' : ''} ${p.effective_acc.toFixed(2)}%`
                            : `${p.score_algo === 'ScoreV2' ? 'V2' : 'V1'} ${p.effective_acc.toFixed(2)}%`}
                        </strong>{' '}
                        · {p.date_key}
                      </div>
                    </div>

                    <div className="play-badges-col" style={{ width: 158 }}>
                      <div
                        className="play-achieved-pill has-badge"
                        style={{
                          background: vis.softBg,
                          borderColor: `${vis.color}55`,
                          color: vis.color,
                        }}
                      >
                        <div className="play-achieved-main">
                          {p.achieved_badge || '—'}
                          {p.achieved_tier ? ` · ${formatTierPill(p.achieved_tier)}` : ''}
                        </div>
                        <div className="play-achieved-sub">
                          {p.status === 'passed' ? '段位达标' : '准度折算'}
                        </div>
                      </div>
                    </div>

                    <button
                      type="button"
                      className="lazer-btn"
                      style={{ padding: '6px 9px', fontSize: 11 }}
                      title={`跳转到 ${p.date_key} 查看当日全部记录`}
                      onClick={() => {
                        onJumpToDate(p.date_key);
                        onClose();
                      }}
                    >
                      <Calendar size={12} />
                      当日
                    </button>
                  </div>
                );
              })}
            </div>
          )}
        </div>
      </div>
    </div>
  );
};
