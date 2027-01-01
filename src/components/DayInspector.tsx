import React, { useMemo, useState } from 'react';
import { ArrowDownWideNarrow, ArrowUpNarrowWide, Clock, Flame, Gamepad2, Layers, Trash2, Trophy } from 'lucide-react';
import {
  ALL_SKILLSET_ORDER,
  DayDetailResponse,
  KeyModeFilter,
  PlayRecord,
  SKILLSET_ORDER,
  SKILLSET_VISUALS,
  SkillsetKey,
  formatDurationZh,
  formatTierPill,
} from '../types';

type SortMode = 'time' | 'dan' | 'skillset';
type SortDir = 'desc' | 'asc';

interface DayInspectorProps {
  detail: DayDetailResponse | null;
  keyMode: KeyModeFilter;
  onChangeKeyMode: (mode: KeyModeFilter) => void;
  onDeletePlay: (id: number) => void;
  onRetagPlay: (id: number, skillset: SkillsetKey) => void;
  onOpenManualModal: () => void;
}

const DAY_KEY_OPTIONS: Array<{ value: KeyModeFilter; label: string }> = [
  { value: '4', label: '4K' },
  { value: '6', label: '6K' },
  { value: '7', label: '7K' },
  { value: 'all', label: '全部' },
];

function playDifficultyScore(p: PlayRecord): number {
  if (p.status === 'missing_map') return -9999;
  if (p.achieved_numeric != null && Number.isFinite(p.achieved_numeric)) {
    return 1000 + p.achieved_numeric;
  }
  if (p.rate_numeric != null && Number.isFinite(p.rate_numeric)) {
    return p.rate_numeric;
  }
  return -100 + (p.rate_star || 0);
}

export const DayInspector: React.FC<DayInspectorProps> = ({
  detail,
  keyMode,
  onChangeKeyMode,
  onDeletePlay,
  onRetagPlay,
  onOpenManualModal,
}) => {
  const [sortMode, setSortMode] = useState<SortMode>('time');
  const [sortDir, setSortDir] = useState<SortDir>('desc');
  const [skillFilter, setSkillFilter] = useState<SkillsetKey | 'all'>('all');

  const dateKey = detail?.date_key || '—';
  const stats = detail?.stats;
  const plays = detail?.plays || [];

  const handleSelectSort = (mode: SortMode) => {
    if (sortMode === mode) {
      setSortDir((prev) => (prev === 'desc' ? 'asc' : 'desc'));
    } else {
      setSortMode(mode);
      setSortDir('desc');
    }
  };

  const filteredPlays = useMemo(() => {
    if (skillFilter === 'all') return plays;
    return plays.filter((p) => p.skillset === skillFilter);
  }, [plays, skillFilter]);

  const sortedPlays = useMemo(() => {
    const arr = [...filteredPlays];
    const dirMul = sortDir === 'desc' ? -1 : 1;
    if (sortMode === 'time') {
      arr.sort((a, b) => (a.played_at - b.played_at || a.id - b.id) * dirMul);
    } else if (sortMode === 'dan') {
      arr.sort((a, b) => {
        const diff = playDifficultyScore(a) - playDifficultyScore(b);
        if (Math.abs(diff) > 1e-6) return diff * dirMul;
        return (a.effective_acc - b.effective_acc) * dirMul;
      });
    } else {
      arr.sort((a, b) => {
        const idxA = ALL_SKILLSET_ORDER.indexOf(a.skillset);
        const idxB = ALL_SKILLSET_ORDER.indexOf(b.skillset);
        if (idxA !== idxB) return idxA - idxB;
        const diff = playDifficultyScore(a) - playDifficultyScore(b);
        if (Math.abs(diff) > 1e-6) return diff * dirMul;
        return (a.played_at - b.played_at) * dirMul;
      });
    }
    return arr;
  }, [filteredPlays, sortMode, sortDir]);

  const groupedBySkillset = useMemo(() => {
    if (sortMode !== 'skillset') return null;
    const groups: Array<{ sk: SkillsetKey; items: PlayRecord[] }> = [];
    for (const sk of ALL_SKILLSET_ORDER) {
      const items = sortedPlays.filter((p) => p.skillset === sk);
      if (items.length > 0) {
        groups.push({ sk, items });
      }
    }
    return groups;
  }, [sortMode, sortedPlays]);

  const vibroPlayCount = useMemo(
    () => plays.filter((p) => p.skillset === 'vibro').length,
    [plays],
  );

  const renderPlayCard = (p: PlayRecord) => {
    const vis = SKILLSET_VISUALS[p.skillset] || SKILLSET_VISUALS.stream;
    const timeStr = new Date(p.played_at * 1000).toLocaleTimeString('zh-CN', {
      hour: '2-digit',
      minute: '2-digit',
    });

    const hasOdRecalc = p.od_target != null && p.od_acc != null && p.od_source && p.od_source !== '';
    const odTagText =
      p.od_source === 'replay'
        ? '回放重判'
        : p.od_source === 'estimated'
          ? 'OD折算'
          : p.od_source === 'exact'
            ? '原图同OD'
            : '';

    return (
      <div className="play-row-card" key={p.id}>
        <div className="play-row-top">
          <div className="play-thumb-wrap" title={p.title}>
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
              style={{
                background: `linear-gradient(135deg, ${vis.softBg}, rgba(18, 22, 40, 0.92))`,
                color: vis.color,
              }}
            >
              {vis.zh}
            </div>
          </div>

          <div style={{ minWidth: 0, flex: 1 }}>
            <div style={{ display: 'flex', alignItems: 'center', gap: 6, marginBottom: 3, flexWrap: 'wrap' }}>
              <select
                value={p.skillset}
                onChange={(e) => onRetagPlay(p.id, e.target.value as SkillsetKey)}
                title="如复合谱键型归类有偏差，可手动修正键型并自动重算段位"
                className="play-skill-select"
                style={{
                  background: vis.softBg,
                  borderColor: `${vis.color}55`,
                  color: vis.color,
                }}
              >
                {ALL_SKILLSET_ORDER.map((k) => (
                  <option key={k} value={k} style={{ background: '#1a1e2e', color: '#fff' }}>
                    {SKILLSET_VISUALS[k].zh} · {SKILLSET_VISUALS[k].en}
                  </option>
                ))}
              </select>

              <span style={{ fontSize: 11, color: 'var(--text-muted)' }}>
                {timeStr} · {p.keys}K · {p.rate.toFixed(2)}x ({p.mods_str})
              </span>
            </div>

            <div className="play-song-name">{p.title}</div>
            <div className="play-song-ver">
              [{p.version}] · 谱面难度: <strong>{p.rate_badge || p.rate_diff}</strong> (
              {p.rate_star.toFixed(2)} ★
              {Math.abs(p.rate - 1.0) > 0.005 ? ` / 原速 ${p.base_star.toFixed(2)} ★` : ''})
            </div>
          </div>

                  <div className="play-badges-col">
                    <div
                      className={`play-achieved-pill ${p.achieved_badge ? 'has-badge' : ''}`}
                      style={
                        p.achieved_badge
                          ? {
                              background: vis.softBg,
                              borderColor: `${vis.color}55`,
                              color: vis.color,
                            }
                          : undefined
                      }
                    >
                      <div className="play-achieved-main">
                        {p.achieved_badge || '仅记 PC'}
                        {p.achieved_tier ? ` · ${formatTierPill(p.achieved_tier)}` : ''}
                      </div>
                      <div className="play-achieved-sub">{p.status_zh}</div>
                    </div>

                    {p.skillset === 'ln' && p.rc_achieved_badge && p.rc_skillset && (
                      <div
                        className="play-rc-dual-pill"
                        title={`常规计入: ${p.rc_achieved_badge}${p.rc_achieved_tier ? ` · ${formatTierPill(p.rc_achieved_tier)}` : ''} (${p.rc_status === 'passed' ? '达标' : '折算'})`}
                        style={{
                          background: SKILLSET_VISUALS[p.rc_skillset].softBg,
                          borderColor: `${SKILLSET_VISUALS[p.rc_skillset].color}48`,
                          color: SKILLSET_VISUALS[p.rc_skillset].color,
                        }}
                      >
                        常规: {p.rc_achieved_badge}
                        {p.rc_achieved_tier ? ` · ${formatTierPill(p.rc_achieved_tier)}` : ''}
                        {' '}({p.rc_status === 'passed' ? '达标' : '折算'})
                      </div>
                    )}
                  </div>
        </div>

        <div className="play-row-bottom">
          <div style={{ display: 'flex', alignItems: 'center', gap: 6, flexWrap: 'wrap' }}>
            <strong>
              {hasOdRecalc
                ? `OD${p.od_target}${p.score_algo === 'ScoreV2' ? '+V2' : ''} ${p.effective_acc.toFixed(2)}%`
                : `${p.score_algo === 'ScoreV2' ? 'V2' : 'V1'} ${p.effective_acc.toFixed(2)}%`}
            </strong>
            {hasOdRecalc && odTagText && (
              <span
                className="od-source-chip"
                title={
                  p.od_map != null
                    ? `原图 OD${p.od_map} -> 目标 OD${p.od_target} (${odTagText})`
                    : odTagText
                }
              >
                {odTagText}
              </span>
            )}
            <span style={{ color: 'var(--text-muted)' }}>
              (原 V1 {p.acc_v1.toFixed(2)}% / V2 {p.acc_v2.toFixed(2)}%)
            </span>
          </div>

          <div style={{ display: 'flex', alignItems: 'center', gap: 8 }}>
            <span className="judgments-inline">
              {p.geki}/{p.n300}/{p.katu}/{p.n100}/{p.n50}/{p.miss}
            </span>
            <button
              type="button"
              onClick={() => onDeletePlay(p.id)}
              title="删除此条记录"
              style={{
                background: 'transparent',
                border: 'none',
                color: 'var(--text-muted)',
                cursor: 'pointer',
                display: 'grid',
                placeItems: 'center',
              }}
            >
              <Trash2 size={13} />
            </button>
          </div>
        </div>
      </div>
    );
  };

  return (
    <div className="panel-card">
      <div className="section-header-row" style={{ marginBottom: 4 }}>
        <div className="section-title-group">
          <div className="section-accent-bar" />
          <h2>{dateKey} 当日状态</h2>
        </div>
        <button
          type="button"
          className="lazer-btn"
          style={{ padding: '5px 11px', fontSize: 11.5 }}
          onClick={onOpenManualModal}
        >
          + 录入 / 模拟成绩
        </button>
      </div>

      {/* Daily Time & PC Strip */}
      <div className="day-summary-strip">
        <div className="day-metric-box">
          <span>
            <Clock size={11} style={{ verticalAlign: '-1px', marginRight: 3 }} />
            当日游戏时长
          </span>
          <strong>{formatDurationZh(stats?.online_seconds || 0)}</strong>
        </div>
        <div className="day-metric-box">
          <span>
            <Flame size={11} style={{ verticalAlign: '-1px', marginRight: 3 }} />
            净打图时长
          </span>
          <strong>{formatDurationZh(stats?.play_seconds || 0)}</strong>
        </div>
        <div className="day-metric-box">
          <span>
            <Gamepad2 size={11} style={{ verticalAlign: '-1px', marginRight: 3 }} />
            当日 PC (完局 {plays.length})
          </span>
          <strong style={{ color: 'var(--lazer-cyan)' }}>
            {Math.max(stats?.play_count || 0, plays.length)}
          </strong>
        </div>
      </div>

      {/* 5-Skillset Best Matrix for Selected Day (clickable to filter play list!) */}
      <div
        style={{
          display: 'flex',
          justifyContent: 'space-between',
          alignItems: 'center',
          fontSize: 12,
          fontWeight: 700,
          color: 'var(--text-secondary)',
          marginBottom: 7,
        }}
      >
        <span>当日五键型最佳水平（点击可筛选下方列表）</span>
        <div style={{ display: 'flex', alignItems: 'center', gap: 6 }}>
          {vibroPlayCount > 0 && (
            <button
              type="button"
              className={`sort-chip-btn ${skillFilter === 'vibro' ? 'active' : ''}`}
              onClick={() => setSkillFilter(skillFilter === 'vibro' ? 'all' : 'vibro')}
              style={{
                padding: '1px 8px',
                fontSize: 10.5,
                color: SKILLSET_VISUALS.vibro.color,
                borderColor: `${SKILLSET_VISUALS.vibro.color}55`,
                background: skillFilter === 'vibro' ? SKILLSET_VISUALS.vibro.softBg : undefined,
              }}
            >
              震 · Vibro ({vibroPlayCount})
            </button>
          )}
          {skillFilter !== 'all' && (
            <button
              type="button"
              className="sort-chip-btn active"
              onClick={() => setSkillFilter('all')}
              style={{ padding: '1px 8px', fontSize: 10.5 }}
            >
              显示全部
            </button>
          )}
        </div>
      </div>
      <div className="day-best-five">
        {SKILLSET_ORDER.map((sk) => {
          const vis = SKILLSET_VISUALS[sk];
          const best = detail?.best_by_skillset?.[sk] || null;
          const sym = best?.achieved_symbol || '—';
          const isFiltered = skillFilter === sk;
          return (
            <div
              key={sk}
              className={`day-skill-slot ${best ? 'active' : ''} ${isFiltered ? 'filtered' : ''}`}
              onClick={() => setSkillFilter((prev) => (prev === sk ? 'all' : sk))}
              title={`点击仅查看当日 ${vis.zh} (${vis.en}) 成绩`}
              style={
                best || isFiltered
                  ? {
                      borderColor: isFiltered ? vis.color : `${vis.color}55`,
                      background: vis.softBg,
                      boxShadow: isFiltered ? `0 0 0 2px ${vis.color}40` : undefined,
                      cursor: 'pointer',
                    }
                  : { cursor: 'pointer' }
              }
            >
              <span className="slot-zh" style={best || isFiltered ? { color: vis.color } : undefined}>
                {vis.zh} · {vis.en}
              </span>
              <span
                className="slot-val"
                style={{
                  color: best ? vis.color : 'var(--text-muted)',
                  fontSize: sym.length > 6 ? 11.5 : 14,
                }}
              >
                {sym}
              </span>
              <span className="slot-acc">
                {best
                  ? `${formatTierPill(best.achieved_tier)} · ${best.effective_acc.toFixed(1)}%`
                  : '无记录'}
              </span>
            </div>
          );
        })}
      </div>

      {/* Play History Header + Key Mode Switcher + Sort Controls */}
      <div className="plays-toolbar">
        <div className="plays-toolbar-title">
          <span>
            游玩流水记录 ({filteredPlays.length}
            {skillFilter !== 'all' ? ` / ${plays.length}` : ''})
          </span>
        </div>

        <div className="plays-controls-right">
          <div className="plays-sort-bar" role="group" aria-label="当日记录键数切换">
            {DAY_KEY_OPTIONS.map((opt) => (
              <button
                key={opt.value}
                type="button"
                className={`sort-chip-btn ${keyMode === opt.value ? 'active' : ''}`}
                onClick={() => onChangeKeyMode(opt.value)}
                title={opt.value === 'all' ? '查看全部键数成绩' : `仅查看 ${opt.label} 成绩`}
              >
                {opt.label}
              </button>
            ))}
          </div>

          <div className="plays-sort-bar" role="group" aria-label="成绩排序方式">
          <button
            type="button"
            className={`sort-chip-btn ${sortMode === 'time' ? 'active' : ''}`}
            onClick={() => handleSelectSort('time')}
            title="按游玩时间排序（再次点击切换正/倒序）"
          >
            <Clock size={11} />
            时间
            {sortMode === 'time' && (sortDir === 'desc' ? ' ↓' : ' ↑')}
          </button>
          <button
            type="button"
            className={`sort-chip-btn ${sortMode === 'dan' ? 'active' : ''}`}
            onClick={() => handleSelectSort('dan')}
            title="按段位难易程度排行（再次点击切换难→易 / 易→难）"
          >
            <Trophy size={11} />
            段位
            {sortMode === 'dan' && (sortDir === 'desc' ? ' 难→易' : ' 易→难')}
          </button>
          <button
            type="button"
            className={`sort-chip-btn ${sortMode === 'skillset' ? 'active' : ''}`}
            onClick={() => handleSelectSort('skillset')}
            title="按五键型分组展示（再次点击切换组内难易正/倒序）"
          >
            <Layers size={11} />
            键型分组
            {sortMode === 'skillset' &&
              (sortDir === 'desc' ? <ArrowDownWideNarrow size={11} /> : <ArrowUpNarrowWide size={11} />)}
          </button>
        </div>
        </div>
      </div>

      {sortedPlays.length === 0 ? (
        <div
          style={{
            padding: '28px 16px',
            textAlign: 'center',
            borderRadius: 14,
            background: 'var(--bg-surface-soft)',
            border: '1px dashed var(--border-subtle)',
            color: 'var(--text-muted)',
            fontSize: 12.5,
          }}
        >
          {plays.length === 0
            ? '这一天还没有游玩结算记录。打开 osu! 打完一首歌进入结算界面后会自动记录于此！'
            : '当前筛选键型下暂无游玩记录，点击上方「显示全部」即可查看全部成绩。'}
        </div>
      ) : groupedBySkillset ? (
        <div className="plays-list">
          {groupedBySkillset.map(({ sk, items }) => {
            const vis = SKILLSET_VISUALS[sk];
            return (
              <div key={sk} className="plays-skill-group">
                <div
                  className="plays-skill-group-header"
                  style={{ borderColor: `${vis.color}44`, background: vis.softBg }}
                >
                  <span style={{ color: vis.color, fontWeight: 700 }}>
                    {vis.zh} · {vis.en}
                  </span>
                  <span style={{ fontSize: 11, color: 'var(--text-secondary)' }}>
                    {items.length} 首
                  </span>
                </div>
                <div className="plays-skill-group-items">{items.map(renderPlayCard)}</div>
              </div>
            );
          })}
        </div>
      ) : (
        <div className="plays-list">{sortedPlays.map(renderPlayCard)}</div>
      )}
    </div>
  );
};
