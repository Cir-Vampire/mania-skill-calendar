import React, { useState } from 'react';
import { Award, CalendarCheck2, Clock, Gamepad2, Keyboard, Trophy, X, Zap } from 'lucide-react';
import {
  CareerPeaksResponse,
  KeyModeFilter,
  SKILLSET_ORDER,
  SKILLSET_VISUALS,
  SkillsetKey,
  formatDurationZh,
  formatTierPill,
} from '../types';

interface CareerPeaksRowProps {
  career: CareerPeaksResponse | null;
  keyMode: KeyModeFilter;
  onChangeKeyMode: (mode: KeyModeFilter) => void;
  onOpenSkillRank: (skillset: SkillsetKey) => void;
}

const KEY_MODE_OPTIONS: Array<{ value: KeyModeFilter; label: string }> = [
  { value: '4', label: '4K' },
  { value: '6', label: '6K' },
  { value: '7', label: '7K' },
  { value: 'all', label: '全部键数' },
];

export const CareerPeaksRow: React.FC<CareerPeaksRowProps> = ({
  career,
  keyMode,
  onChangeKeyMode,
  onOpenSkillRank,
}) => {
  const [vibroOpen, setVibroOpen] = useState<boolean>(false);
  const totals = career?.totals;
  const keyCounts = career?.key_counts || {};
  const modeTitleSuffix = keyMode === 'all' ? '全键数' : `${keyMode}K 专属`;
  const vibroPeak = career?.peaks?.vibro || null;
  const vibroVis = SKILLSET_VISUALS.vibro;

  return (
    <section>
      <div className="section-header-row" style={{ flexWrap: 'wrap' }}>
        <div className="section-title-group">
          <div className="section-accent-bar" />
          <h2>生涯最高水平 · {modeTitleSuffix}巅峰榜</h2>
        </div>

        <div className="keymode-toolbar-right">
          {/* Prominent 4K / 6K / 7K / All Segmented Switcher */}
          <div className="keymode-switcher" role="tablist" aria-label="切换 Mania 键数模式">
            <span className="keymode-prefix">
              <Keyboard size={13} color="var(--lazer-cyan)" />
              键数
            </span>
            {KEY_MODE_OPTIONS.map((opt) => {
              const active = keyMode === opt.value;
              const cnt =
                opt.value === 'all'
                  ? Object.values(keyCounts).reduce((a, b) => a + b, 0)
                  : keyCounts[opt.value] || 0;
              return (
                <button
                  key={opt.value}
                  type="button"
                  role="tab"
                  aria-selected={active}
                  className={`keymode-btn ${active ? 'active' : ''}`}
                  onClick={() => onChangeKeyMode(opt.value)}
                  title={
                    opt.value === 'all'
                      ? '合并显示所有键数的成绩与日历'
                      : `仅显示 ${opt.label} 段位巅峰、日历标记与每日成绩`
                  }
                >
                  <span>{opt.label}</span>
                  {cnt > 0 && <span className="keymode-count">{cnt}</span>}
                </button>
              );
            })}
          </div>

          <div className="career-meta-grid" aria-label="键型与生涯统计">
            <button
              type="button"
              className={`career-shell-pill vibro-pill-trigger ${vibroPeak ? 'has-peak' : ''}`}
              onClick={() => setVibroOpen(true)}
              title="点击查看独立的 Vibro（震谱）键型峰值与过段标准（已与常规键型隔离，防止误算常规实力）"
            >
              <Zap size={13} color={vibroVis.color} />
              <span>Vibro</span>
              {vibroPeak?.achieved_symbol && (
                <span className="vibro-pill-badge">{vibroPeak.achieved_symbol}</span>
              )}
            </button>
            {totals && (
              <div className="career-shell-pill career-stats-capsule">
                <span className="career-stat-seg accent-pink">
                  <CalendarCheck2 size={13} />
                  <span className="career-stat-label">活跃</span>
                  <strong>{totals.active_days} 天</strong>
                </span>
                <i className="career-stat-divider" aria-hidden="true" />
                <span className="career-stat-seg accent-cyan">
                  <Clock size={13} />
                  <span className="career-stat-label">生涯总时长</span>
                  <strong>{formatDurationZh(totals.total_online_seconds)}</strong>
                </span>
                <i className="career-stat-divider" aria-hidden="true" />
                <span className="career-stat-seg accent-gold">
                  <Gamepad2 size={13} />
                  <span className="career-stat-label">生涯总 PC</span>
                  <strong>{totals.total_pc}</strong>
                </span>
              </div>
            )}
          </div>
        </div>
      </div>

      <div className="career-grid">
        {SKILLSET_ORDER.map((sk) => {
          const vis = SKILLSET_VISUALS[sk];
          const peak = career?.peaks?.[sk] || null;
          const badgeText = peak?.achieved_badge || '';
          const badgeSize = badgeText.length > 12 ? 17 : badgeText.length > 8 ? 20 : 23;

          return (
            <div
              key={sk}
              className={`career-card ${peak ? 'has-peak' : ''}`}
              style={
                peak
                  ? {
                      borderColor: `${vis.color}48`,
                      background: `linear-gradient(150deg, ${vis.softBg} 0%, var(--bg-surface) 64%)`,
                    }
                  : undefined
              }
              onClick={() => onOpenSkillRank(sk)}
              title={`点击查看 ${modeTitleSuffix} ${vis.zh} (${vis.fullEn}) 最强谱面难度排行`}
            >
              <div className="career-watermark" style={{ color: vis.color }}>
                {vis.watermark}
              </div>

              <div className="career-card-head">
                <div className="skill-zh-avatar" style={{ minWidth: 0 }}>
                  <div
                    className="skill-zh-circle"
                    style={{
                      background: vis.softBg,
                      color: vis.color,
                      borderColor: `${vis.color}55`,
                      flexShrink: 0,
                    }}
                  >
                    {vis.zh}
                  </div>
                  <div style={{ minWidth: 0 }}>
                    <div style={{ lineHeight: 1.15 }}>{vis.en}</div>
                    <div
                      style={{
                        fontSize: 10.5,
                        color: 'var(--text-muted)',
                        fontWeight: 400,
                        whiteSpace: 'nowrap',
                        overflow: 'hidden',
                        textOverflow: 'ellipsis',
                      }}
                    >
                      {vis.subtitle}
                    </div>
                  </div>
                </div>

                {peak && (
                  <span
                    className="pill-tag"
                    style={{
                      fontSize: 10.5,
                      padding: '2px 8px',
                      color: peak.status === 'passed' ? vis.color : 'var(--text-secondary)',
                      borderColor: peak.status === 'passed' ? `${vis.color}55` : undefined,
                      background: peak.status === 'passed' ? vis.softBg : undefined,
                    }}
                  >
                    <Award size={11} />
                    {peak.is_ln_rc_dual
                      ? peak.status === 'passed'
                        ? 'LN·达标'
                        : 'LN·折算'
                      : peak.status === 'passed'
                        ? '达标'
                        : '折算'}
                  </span>
                )}
              </div>

              <div className="career-peak-value">
                {peak ? (
                  <>
                    <span
                      className="big-badge"
                      style={{ color: vis.color, fontSize: badgeSize }}
                    >
                      {badgeText}
                    </span>
                    {peak.achieved_tier && (
                      <span
                        className="greek-tier-chip"
                        style={{
                          background: vis.softBg,
                          color: vis.color,
                          border: `1px solid ${vis.color}44`,
                        }}
                      >
                        {formatTierPill(peak.achieved_tier)}
                      </span>
                    )}
                  </>
                ) : (
                  <span className="big-badge" style={{ color: 'var(--text-muted)', fontSize: 17 }}>
                    尚未解锁
                  </span>
                )}
              </div>

              <div className="career-card-foot">
                {peak ? (
                  <>
                    <div className="career-song-line">
                      {peak.title} [{peak.version}]
                    </div>
                    <div style={{ display: 'flex', justifyContent: 'space-between' }}>
                      <span>
                        {peak.rate.toFixed(2)}x · {peak.score_algo === 'ScoreV2' ? 'V2' : 'V1'}{' '}
                        {peak.effective_acc.toFixed(2)}%
                      </span>
                      <span>{peak.date_key}</span>
                    </div>
                  </>
                ) : (
                  <span>{sk === 'ln' ? 'ScoreV2 ≥97% 过段认证' : '常规 ScoreV1 ≥96% 过段认证'}</span>
                )}
              </div>
            </div>
          );
        })}
      </div>
      {vibroOpen && (
        <div className="modal-backdrop" onClick={() => setVibroOpen(false)}>
          <div
            className="modal-panel vibro-popup-panel"
            onClick={(e) => e.stopPropagation()}
            style={{ maxWidth: 460 }}
          >
            <div className="modal-header-fixed" style={{ padding: '14px 18px' }}>
              <div style={{ display: 'flex', alignItems: 'center', gap: 9 }}>
                <Zap size={17} color={vibroVis.color} />
                <h3 style={{ fontSize: 16, fontWeight: 700 }}>
                  特殊键型 · Vibro ({modeTitleSuffix})
                </h3>
              </div>
              <button
                type="button"
                className="lazer-btn"
                style={{ padding: '5px 8px' }}
                onClick={() => setVibroOpen(false)}
              >
                <X size={15} />
              </button>
            </div>

            <div style={{ padding: '14px 18px 18px', display: 'flex', flexDirection: 'column', gap: 12 }}>
              <div
                className={`career-card ${vibroPeak ? 'has-peak' : ''}`}
                style={{
                  borderColor: `${vibroVis.color}55`,
                  background: `linear-gradient(150deg, ${vibroVis.softBg} 0%, var(--bg-surface) 66%)`,
                  cursor: 'pointer',
                }}
                onClick={() => {
                  setVibroOpen(false);
                  onOpenSkillRank('vibro');
                }}
              >
                <div className="career-watermark" style={{ color: vibroVis.color }}>
                  {vibroVis.watermark}
                </div>

                <div className="career-card-head">
                  <div className="skill-zh-avatar" style={{ minWidth: 0 }}>
                    <div
                      className="skill-zh-circle"
                      style={{
                        background: vibroVis.softBg,
                        color: vibroVis.color,
                        borderColor: `${vibroVis.color}55`,
                        flexShrink: 0,
                      }}
                    >
                      {vibroVis.zh}
                    </div>
                    <div style={{ minWidth: 0 }}>
                      <div style={{ lineHeight: 1.15 }}>{vibroVis.en}</div>
                      <div style={{ fontSize: 10.5, color: 'var(--text-muted)', fontWeight: 400 }}>
                        {vibroVis.subtitle}
                      </div>
                    </div>
                  </div>
                  <span
                    className="pill-tag"
                    style={{
                      fontSize: 10.5,
                      padding: '2px 8px',
                      color: vibroVis.color,
                      borderColor: `${vibroVis.color}55`,
                      background: vibroVis.softBg,
                    }}
                  >
                    OD7 · ScoreV1
                  </span>
                </div>

                <div className="career-peak-value">
                  {vibroPeak ? (
                    <>
                      <span className="big-badge" style={{ color: vibroVis.color, fontSize: 22 }}>
                        {vibroPeak.achieved_badge || '—'}
                      </span>
                      {vibroPeak.achieved_tier && (
                        <span
                          className="greek-tier-chip"
                          style={{
                            background: vibroVis.softBg,
                            color: vibroVis.color,
                            border: `1px solid ${vibroVis.color}44`,
                          }}
                        >
                          {formatTierPill(vibroPeak.achieved_tier)}
                        </span>
                      )}
                    </>
                  ) : (
                    <span className="big-badge" style={{ color: 'var(--text-muted)', fontSize: 16 }}>
                      尚未解锁 Vibro 成绩
                    </span>
                  )}
                </div>

                <div className="career-card-foot">
                  {vibroPeak ? (
                    <>
                      <div className="career-song-line">
                        {vibroPeak.title} [{vibroPeak.version}]
                      </div>
                      <div style={{ display: 'flex', justifyContent: 'space-between' }}>
                        <span>
                          {vibroPeak.rate.toFixed(2)}x ·{' '}
                          {vibroPeak.od_target != null
                            ? `OD${vibroPeak.od_target} ${vibroPeak.effective_acc.toFixed(2)}%`
                            : `V1 ${vibroPeak.effective_acc.toFixed(2)}%`}
                        </span>
                        <span>{vibroPeak.date_key}</span>
                      </div>
                    </>
                  ) : (
                    <span>参考 ManiaMapAnalysis (MML) 判据自动识别并隔离，避免污染常规叠键巅峰</span>
                  )}
                </div>
              </div>

              <div className="import-mode-hint-box" style={{ fontSize: 11.5 }}>
                Vibro 震谱按 OD7 ScoreV1 独立计算，不计入常规五键型（叠/切/技/乱/面）。你也可以在右侧每日记录中随时手动将谱面改标为「震 · Vibro」。
              </div>

              <button
                type="button"
                className="lazer-btn primary"
                style={{ width: '100%', justifyContent: 'center' }}
                onClick={() => {
                  setVibroOpen(false);
                  onOpenSkillRank('vibro');
                }}
              >
                <Trophy size={14} />
                查看 Vibro 最强谱面排行
              </button>
            </div>
          </div>
        </div>
      )}
    </section>
  );
};
