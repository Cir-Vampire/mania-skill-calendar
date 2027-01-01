import React from 'react';
import { Activity, Disc3, Gauge, Layers, Sparkles } from 'lucide-react';
import {
  ActiveMapInfo,
  BeatmapAnalysis,
  SKILLSET_VISUALS,
  SkillsetKey,
  formatTierPill,
} from '../types';

interface LiveBannerProps {
  activeMap: ActiveMapInfo | null;
  analysis: BeatmapAnalysis | null;
  loading: boolean;
  liveAcc: {
    acc_v1: number;
    acc_v2: number;
    total_hits: number;
    ratio_ma: number;
  } | null;
  previewRate: number;
  onChangePreviewRate: (rate: number) => void;
  onOpenSongDrawer: () => void;
}

const MSD_LABELS: Array<[string, string]> = [
  ['Chordjack', 'Chordjack'],
  ['JackSpeed', 'Speedjack'],
  ['Jumpstream', 'Jumpstream'],
  ['Handstream', 'Handstream'],
  ['Technical', 'Technical'],
  ['Stream', 'Stream'],
];

function buildStrainPath(points: number[], width = 440, height = 84): { line: string; area: string; maxVal: number } {
  if (!points || points.length < 2) {
    return { line: '', area: '', maxVal: 0 };
  }
  const maxVal = Math.max(4, ...points) * 1.06;
  const padX = 4;
  const padTop = 6;
  const padBot = 6;
  const plotW = width - padX * 2;
  const plotH = height - padTop - padBot;

  const coords = points.map((v, idx) => {
    const x = padX + (idx / (points.length - 1)) * plotW;
    const y = padTop + plotH - Math.min(1, Math.max(0, v / maxVal)) * plotH;
    return [Number(x.toFixed(1)), Number(y.toFixed(1))];
  });

  const line = coords.map(([x, y], i) => `${i === 0 ? 'M' : 'L'}${x},${y}`).join(' ');
  const area = `${line} L${coords[coords.length - 1][0]},${height - padBot} L${coords[0][0]},${height - padBot} Z`;
  return { line, area, maxVal: Number((maxVal / 1.06).toFixed(2)) };
}

export const LiveBanner: React.FC<LiveBannerProps> = ({
  activeMap,
  analysis,
  loading,
  liveAcc,
  previewRate,
  onChangePreviewRate,
  onOpenSongDrawer,
}) => {
  const skKey: SkillsetKey = analysis?.skillset || 'jack';
  const skVis = SKILLSET_VISUALS[skKey] || SKILLSET_VISUALS.jack;

  const bgUrl = activeMap?.bg_path
    ? `/api/bg?path=${encodeURIComponent(activeMap.bg_path)}`
    : undefined;

  const cur = analysis?.current;
  const base = analysis?.base;
  const graphPts = cur?.graph || [];
  const { line, area, maxVal } = buildStrainPath(graphPts);
  const msd = cur?.msd || null;

  const isPreview = !activeMap || activeMap.state === 'preview';
  const curBadgeStr = loading ? '计算中…' : cur?.badge || '—';
  const baseBadgeStr = base?.badge || '—';
  const curFontSize = curBadgeStr.length > 13 ? 19 : curBadgeStr.length > 9 ? 22 : 26;
  const baseFontSize = baseBadgeStr.length > 13 ? 16 : baseBadgeStr.length > 9 ? 19 : 21;

  const showCurRcSub = Boolean(analysis?.skillset === 'ln' && cur?.rc?.rawLabel);
  const showBaseRcSub = Boolean(analysis?.skillset === 'ln' && base?.rc?.rawLabel);
  const showCurLnSub = Boolean(analysis?.skillset !== 'ln' && cur?.ln?.rawLabel && (analysis?.lnRatio || 0) >= 0.15);
  const showBaseLnSub = Boolean(analysis?.skillset !== 'ln' && base?.ln?.rawLabel && (analysis?.lnRatio || 0) >= 0.15);

  return (
    <section className="live-hero-card">
      {bgUrl && <div className="live-hero-bg" style={{ backgroundImage: `url("${bgUrl}")` }} />}
      <div className="live-hero-mask" />

      <div className="live-hero-grid">
        {/* Left: Beatmap Identity & Dual-Rate Difficulty Showcase */}
        <div className="hero-main-col">
          <div>
            <div className="song-badges-row">
              <span
                className="pill-tag"
                style={{
                  background: skVis.softBg,
                  borderColor: `${skVis.color}55`,
                  color: skVis.color,
                }}
              >
                <Sparkles size={12} />
                {analysis ? `${skVis.zh} · ${skVis.fullEn}` : '等待谱面'}
              </span>

            {activeMap && (
              <span className="pill-tag">
                <Layers size={12} />
                {activeMap.keys}K · {analysis?.modeTag || 'Mania'}
                {analysis ? ` · LN ${(analysis.lnRatio * 100).toFixed(0)}%` : ''}
              </span>
            )}

            {analysis?.subCategory && analysis.subCategory !== 'Uncategorised' && (
              <span className="pill-tag">{analysis.subCategory}</span>
            )}

            {cur?.actualAlgorithm && (
              <span className="pill-tag" title="MMA Mixed 路由实际命中的估算子算法">
                {cur.actualAlgorithm}
              </span>
            )}
          </div>

          <h2 className="song-title-main">
            {activeMap ? activeMap.title : '正在等待 osu! 选歌或开启本地谱面预览'}
          </h2>
          <p className="song-sub-meta">
            {activeMap ? (
              <>
                {activeMap.artist || 'Unknown Artist'} · <strong>[{activeMap.version || 'Normal'}]</strong>
                {activeMap.mapper ? ` // Mapped by ${activeMap.mapper}` : ''}
                {` · ${activeMap.source}`}
              </>
            ) : (
              '启动 osu!stable 或 osu!lazer 后切歌会自动实时解析；也可点击右侧「选曲预览 / 录入」浏览本地谱面'
            )}
          </p>

          {/* Dual Rate Cards: Current Modded Rate vs Base 1.00x */}
          <div className="dual-rate-cards">
            <div className="rate-box featured">
              <div className="rate-box-top">
                <span>
                  <Gauge size={12} style={{ verticalAlign: '-2px', marginRight: 4 }} />
                  当前速度 {cur ? `${cur.rate.toFixed(2)}x` : `${(activeMap?.rate || 1).toFixed(2)}x`}
                  {activeMap?.mods_str && activeMap.mods_str !== 'NM' ? ` (${activeMap.mods_str})` : ''}
                </span>
                <span className="star-pill">{cur ? `${cur.star.toFixed(2)} ★` : '— ★'}</span>
              </div>

              <div className="greek-hero-line">
                <span
                  className="greek-hero-badge"
                  style={{ color: 'var(--lazer-pink)', fontSize: curFontSize }}
                >
                  {curBadgeStr}
                </span>
                {cur?.primary?.tier && (
                  <span className="greek-tier-chip accent-pink">
                    {formatTierPill(cur.primary.tier)}
                  </span>
                )}
              </div>

              {(showCurRcSub || showCurLnSub) && (
                <div className="dual-sub-diff">
                  {showCurRcSub && (
                    <span>
                      常规 (RC): <strong>{cur?.rc?.symbol || cur?.rc?.rawLabel}</strong>
                      {cur?.rc?.tier ? ` · ${formatTierPill(cur.rc.tier)}` : ''}
                    </span>
                  )}
                  {showCurLnSub && (
                    <span>
                      面条 (LN): <strong>{cur?.ln?.symbol || cur?.ln?.rawLabel}</strong>
                      {cur?.ln?.tier ? ` · ${formatTierPill(cur.ln.tier)}` : ''}
                    </span>
                  )}
                </div>
              )}

              <div className="rate-box-foot">
                <span style={{ overflow: 'hidden', textOverflow: 'ellipsis', whiteSpace: 'nowrap' }}>
                  {cur?.estDiff || '选择谱面后显示段位'}
                </span>
                {cur?.msdOverall != null && <span style={{ flexShrink: 0 }}>MSD {cur.msdOverall.toFixed(2)}</span>}
              </div>
            </div>

            <div className="rate-box">
              <div className="rate-box-top">
                <span>原速基准 1.00x</span>
                <span className="star-pill neutral">
                  {base ? `${base.star.toFixed(2)} ★` : '— ★'}
                </span>
              </div>

              <div className="greek-hero-line">
                <span className="greek-hero-badge" style={{ fontSize: baseFontSize }}>
                  {baseBadgeStr}
                </span>
                {base?.primary?.tier && (
                  <span className="greek-tier-chip" style={{ background: 'var(--bg-surface-soft)' }}>
                    {formatTierPill(base.primary.tier)}
                  </span>
                )}
              </div>

              {(showBaseRcSub || showBaseLnSub) && (
                <div className="dual-sub-diff">
                  {showBaseRcSub && (
                    <span>
                      常规 (RC): <strong>{base?.rc?.symbol || base?.rc?.rawLabel}</strong>
                      {base?.rc?.tier ? ` · ${formatTierPill(base.rc.tier)}` : ''}
                    </span>
                  )}
                  {showBaseLnSub && (
                    <span>
                      面条 (LN): <strong>{base?.ln?.symbol || base?.ln?.rawLabel}</strong>
                      {base?.ln?.tier ? ` · ${formatTierPill(base.ln.tier)}` : ''}
                    </span>
                  )}
                </div>
              )}

              <div className="rate-box-foot">
                <span style={{ overflow: 'hidden', textOverflow: 'ellipsis', whiteSpace: 'nowrap' }}>
                  {base?.estDiff || '1.00x 无模组难度'}
                </span>
                <span style={{ flexShrink: 0 }}>{skKey === 'ln' ? 'V2 97%' : 'V1 96%'}</span>
              </div>
            </div>
          </div>

          {/* Live in-game accuracy or Offline rate slider */}
          </div>
          {liveAcc && liveAcc.total_hits > 0 ? (
            <div className="rate-slider-bar">
              <Activity size={15} color="var(--lazer-pink)" />
              <span style={{ fontSize: 12.5, fontWeight: 700 }}>
                实时判定 ({liveAcc.total_hits}):
              </span>
              <span className="pill-tag">ScoreV1: {liveAcc.acc_v1.toFixed(2)}%</span>
              <span className="pill-tag" style={{ color: 'var(--lazer-cyan)' }}>
                ScoreV2: {liveAcc.acc_v2.toFixed(2)}%
              </span>
              <span style={{ fontSize: 11.5, color: 'var(--text-muted)' }}>
                MA {liveAcc.ratio_ma}:1
              </span>
            </div>
          ) : (
            <div className="rate-slider-bar">
              <Disc3 size={15} color="var(--lazer-pink)" />
              {isPreview && activeMap ? (
                <>
                  <span style={{ fontSize: 12, fontWeight: 700 }}>倍速试算: {previewRate.toFixed(2)}x</span>
                  <input
                    type="range"
                    min={0.7}
                    max={1.8}
                    step={0.05}
                    value={previewRate}
                    onChange={(e) => onChangePreviewRate(Number(e.target.value))}
                    style={{ width: 120, accentColor: 'var(--lazer-pink)' }}
                  />
                  {[0.75, 1.0, 1.1, 1.2, 1.5].map((r) => (
                    <button
                      key={r}
                      type="button"
                      className={`rate-quick-btn ${Math.abs(previewRate - r) < 0.01 ? 'active' : ''}`}
                      onClick={() => onChangePreviewRate(r)}
                    >
                      {r.toFixed(2).replace(/\.00$/, '.0')}x
                    </button>
                  ))}
                </>
              ) : (
                <span style={{ fontSize: 12, color: 'var(--text-secondary)' }}>
                  游戏内开启 DT / HT 或 Lazer 自定义倍速时，上方会自动同步倍速难度
                </span>
              )}
              <button
                type="button"
                className="lazer-btn"
                style={{ marginLeft: 'auto', padding: '4px 11px', fontSize: 11.5 }}
                onClick={onOpenSongDrawer}
              >
                切换预览 / 录入
              </button>
            </div>
          )}
        </div>

        {/* Right: Strain Difficulty Distribution Graph & Etterna MSD Breakdown */}
        <div className="hero-analytics-col">
          <div className="strain-graph-box">
            <div className="strain-graph-header">
              <span>Sunny 难度密度分布 ({cur ? `${cur.rate.toFixed(2)}x` : '1.00x'})</span>
              <span>{maxVal > 0 ? `峰值 ${maxVal.toFixed(2)} ★ · ${analysis?.totalNotes || 0} Notes` : '暂无曲线'}</span>
            </div>
            <svg viewBox="0 0 440 84" width="100%" height="84" style={{ display: 'block' }}>
              <defs>
                <linearGradient id="strainGrad" x1="0" y1="0" x2="1" y2="1">
                  <stop offset="0%" stopColor="var(--lazer-pink)" stopOpacity="0.48" />
                  <stop offset="100%" stopColor="var(--lazer-cyan)" stopOpacity="0.06" />
                </linearGradient>
                <linearGradient id="strainStroke" x1="0" y1="0" x2="1" y2="0">
                  <stop offset="0%" stopColor="var(--lazer-pink)" />
                  <stop offset="100%" stopColor="var(--lazer-cyan)" />
                </linearGradient>
              </defs>
              {line ? (
                <>
                  <path d={area} fill="url(#strainGrad)" />
                  <path
                    d={line}
                    fill="none"
                    stroke="url(#strainStroke)"
                    strokeWidth="2.3"
                    strokeLinecap="round"
                    strokeLinejoin="round"
                  />
                </>
              ) : (
                <text x="220" y="46" textAnchor="middle" fill="var(--text-muted)" fontSize="12">
                  选中 osu!mania 谱面后自动绘制整曲难度分布
                </text>
              )}
            </svg>
          </div>

          <div className="msd-bars-grid">
            {MSD_LABELS.map(([mKey, label]) => {
              const val = msd && Number.isFinite(msd[mKey]) ? msd[mKey] : 0;
              const pct = Math.min(100, Math.max(0, (val / 42) * 100));
              return (
                <div className="msd-bar-item" key={mKey}>
                  <div className="msd-bar-label">
                    <span>{label}</span>
                    <span>{val > 0 ? val.toFixed(2) : '—'}</span>
                  </div>
                  <div className="msd-track">
                    <div
                      className="msd-fill"
                      style={{
                        width: `${pct}%`,
                        background: 'linear-gradient(90deg, var(--lazer-pink), var(--lazer-cyan))',
                      }}
                    />
                  </div>
                </div>
              );
            })}
          </div>
        </div>
      </div>
    </section>
  );
};
