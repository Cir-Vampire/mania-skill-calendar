import React, { useEffect, useMemo, useRef, useState } from 'react';
import {
  AlertTriangle,
  CalendarRange,
  Keyboard,
  Layers,
  Loader2,
  RefreshCw,
  TrendingUp,
} from 'lucide-react';
import {
  ALL_SKILLSET_ORDER,
  KeyModeFilter,
  SKILLSET_ORDER,
  SKILLSET_VISUALS,
  SkillTrendResponse,
  SkillsetKey,
  SkillsetVisual,
  TrendPoint,
} from '../types';
import { DatePickerPopover } from './DatePickerPopover';

interface SkillTrendSectionProps {
  refreshKey?: number;
}

type RangePreset = '30d' | '90d' | '180d' | '365d' | 'all' | 'custom';
const PRESET_DAYS: Record<Exclude<RangePreset, 'all' | 'custom'>, number> = {
  '30d': 30,
  '90d': 90,
  '180d': 180,
  '365d': 365,
};
const PRESET_OPTIONS: Array<{ value: Exclude<RangePreset, 'custom'>; label: string }> = [
  { value: '30d', label: '近30天' },
  { value: '90d', label: '近90天' },
  { value: '180d', label: '近半年' },
  { value: '365d', label: '近1年' },
  { value: 'all', label: '全部' },
];
const KEY_MODE_OPTIONS: Array<{ value: KeyModeFilter; label: string }> = [
  { value: '4', label: '4K' },
  { value: '6', label: '6K' },
  { value: '7', label: '7K' },
  { value: 'all', label: '全部键数' },
];
const SKILL_STORAGE_KEY = 'mania_trend_skillsets';
const TREND_KEYMODE_STORAGE_KEY = 'mania_trend_key_mode';
const GREEK_NAMES = [
  'Alpha',
  'Beta',
  'Gamma',
  'Delta',
  'Epsilon',
  'Zeta',
  'Eta',
  'Theta',
  'Iota',
  'Kappa',
];

const DAY_MS = 86_400_000;
const VIEW_W = 1200;
const VIEW_H = 420;
// Keep left y-axis label gutter and right plot margin visually balanced.
const PLOT = { left: 52, right: 22, top: 22, bottom: 34 };
const PLOT_H = VIEW_H - PLOT.top - PLOT.bottom;
const BASE_Y = PLOT.top + PLOT_H;

interface SeriesPoint extends TrendPoint {
  peak: number;
}

interface TrendSeries {
  sk: SkillsetKey;
  vis: SkillsetVisual;
  points: SeriesPoint[];
  peakPoint: SeriesPoint | null;
  first: SeriesPoint | null;
  gain: number;
}

interface HoverRow {
  sk: SkillsetKey;
  vis: SkillsetVisual;
  point: SeriesPoint;
}

interface XY {
  x: number;
  y: number;
}

function pad2(n: number): string {
  return String(n).padStart(2, '0');
}

function parseDateKey(key: string): number | null {
  const m = /^(\d{4})-(\d{2})-(\d{2})$/.exec(key || '');
  if (!m) return null;
  return Date.UTC(Number(m[1]), Number(m[2]) - 1, Number(m[3]));
}

function dateKeyFromTs(ts: number): string {
  const d = new Date(ts);
  return `${d.getUTCFullYear()}-${pad2(d.getUTCMonth() + 1)}-${pad2(d.getUTCDate())}`;
}

function clampDateKey(key: string, lo: string, hi: string): string {
  if (!key) return hi;
  if (key < lo) return lo;
  if (key > hi) return hi;
  return key;
}

function formatZhDate(key: string): string {
  const m = /^(\d{4})-(\d{2})-(\d{2})$/.exec(key || '');
  if (!m) return key;
  return `${m[1]}年${Number(m[2])}月${Number(m[3])}日`;
}

function niceStep(raw: number): number {
  if (!Number.isFinite(raw) || raw <= 0) return 1;
  const exp = Math.floor(Math.log10(raw));
  const frac = raw / Math.pow(10, exp);
  const nice = frac < 1.5 ? 1 : frac < 3.5 ? 2 : frac < 7.5 ? 5 : 10;
  return nice * Math.pow(10, exp);
}

function axisGradeName(v: number, keyMode: KeyModeFilter, onlyLn: boolean): string {
  const base = Math.round(v);
  const is7K = keyMode === '7';
  if (onlyLn) {
    if (is7K) {
      if (base === 11) return 'LN Gamma';
      if (base === 12) return 'LN Azimuth';
      if (base === 13) return 'LN Zenith';
      if (base === 14) return 'LN Stellium';
      return base >= 0 ? `LN ${base}` : '';
    }
    return base >= 1 ? `LN ${base}` : '';
  }
  if (is7K) {
    if (base === 11) return 'Gamma';
    if (base === 12) return 'Azimuth';
    if (base === 13) return 'Zenith';
    if (base === 14) return 'Stellium';
    if (base >= 15) return 'Stellium+';
    return base >= 1 ? `Lv.${base}` : '';
  }
  if (base >= 11) return GREEK_NAMES[Math.min(GREEK_NAMES.length - 1, base - 11)];
  if (base >= 1) return `Rf.${base}`;
  return `In.${Math.max(1, Math.min(3, base + 3))}`;
}

/**
 * Monotone cubic Hermite spline (PCHIP) converted to SVG cubic Béziers.
 * Produces a smooth curve without overshooting local extrema.
 */
function buildSmoothPath(pts: XY[]): string {
  const n = pts.length;
  if (n === 0) return '';
  if (n === 1) return `M${pts[0].x.toFixed(1)},${pts[0].y.toFixed(1)}`;
  if (n === 2) {
    return `M${pts[0].x.toFixed(1)},${pts[0].y.toFixed(1)} L${pts[1].x.toFixed(1)},${pts[1].y.toFixed(1)}`;
  }
  const dx: number[] = [];
  const slope: number[] = [];
  for (let i = 0; i < n - 1; i += 1) {
    const h = Math.max(1e-6, pts[i + 1].x - pts[i].x);
    dx.push(h);
    slope.push((pts[i + 1].y - pts[i].y) / h);
  }
  const m = new Array<number>(n).fill(0);
  m[0] = slope[0];
  m[n - 1] = slope[n - 2];
  for (let i = 1; i < n - 1; i += 1) {
    if (slope[i - 1] * slope[i] <= 0) {
      m[i] = 0;
    } else {
      const w1 = 2 * dx[i] + dx[i - 1];
      const w2 = dx[i] + 2 * dx[i - 1];
      m[i] = (w1 + w2) / (w1 / slope[i - 1] + w2 / slope[i]);
    }
  }
  let d = `M${pts[0].x.toFixed(1)},${pts[0].y.toFixed(1)}`;
  for (let i = 0; i < n - 1; i += 1) {
    const h = dx[i] / 3;
    const c1x = pts[i].x + h;
    const c1y = pts[i].y + m[i] * h;
    const c2x = pts[i + 1].x - h;
    const c2y = pts[i + 1].y - m[i + 1] * h;
    d += ` C${c1x.toFixed(1)},${c1y.toFixed(1)} ${c2x.toFixed(1)},${c2y.toFixed(1)} ${pts[i + 1].x.toFixed(1)},${pts[i + 1].y.toFixed(1)}`;
  }
  return d;
}

/** Downsample daily points into weekly / bi-weekly buckets (keeping the best in each bucket) on long ranges. */
function bucketDailyPoints(points: SeriesPoint[], startTs: number, spanDays: number): SeriesPoint[] {
  const bucketDays = spanDays > 730 ? 14 : spanDays > 60 ? 7 : 1;
  if (bucketDays <= 1 || points.length <= 2) return points;
  const buckets = new Map<number, SeriesPoint>();
  for (const p of points) {
    const ts = parseDateKey(p.date) ?? startTs;
    const idx = Math.floor((ts - startTs) / (bucketDays * DAY_MS));
    const prev = buckets.get(idx);
    if (!prev || p.numeric > prev.numeric) buckets.set(idx, p);
  }
  return Array.from(buckets.entries())
    .sort((a, b) => a[0] - b[0])
    .map(([, p]) => p);
}

/** Keep only a small evenly-spaced subset of points so the chart doesn't get crowded with dots. */
function samplePoints(points: SeriesPoint[], maxCount: number): SeriesPoint[] {
  if (points.length <= maxCount) return points;
  const idxSet = new Set<number>([0, points.length - 1]);
  for (let i = 1; i < maxCount - 1; i += 1) {
    idxSet.add(Math.round((i * (points.length - 1)) / (maxCount - 1)));
  }
  return Array.from(idxSet)
    .sort((a, b) => a - b)
    .map((i) => points[i]);
}

function readStoredTrendKeyMode(): KeyModeFilter {
  try {
    const saved = window.localStorage.getItem(TREND_KEYMODE_STORAGE_KEY);
    if (saved === '4' || saved === '6' || saved === '7' || saved === 'all') return saved;
  } catch {}
  return '4';
}

function readStoredSkillsets(): SkillsetKey[] {
  try {
    const raw = window.localStorage.getItem(SKILL_STORAGE_KEY);
    if (raw) {
      const parsed = JSON.parse(raw);
      if (Array.isArray(parsed)) {
        const valid = ALL_SKILLSET_ORDER.filter((k) => parsed.includes(k));
        if (valid.length > 0) return valid;
      }
    }
  } catch {}
  return [...SKILLSET_ORDER];
}

export const SkillTrendSection: React.FC<SkillTrendSectionProps> = ({ refreshKey = 0 }) => {
  const [keyMode, setKeyMode] = useState<KeyModeFilter>(() => readStoredTrendKeyMode());
  const [data, setData] = useState<SkillTrendResponse | null>(null);
  const [loading, setLoading] = useState<boolean>(false);
  const [error, setError] = useState<string>('');
  const [reloadTick, setReloadTick] = useState<number>(0);
  const [selected, setSelected] = useState<SkillsetKey[]>(() => readStoredSkillsets());
  const [preset, setPreset] = useState<RangePreset>('90d');
  const [customStart, setCustomStart] = useState<string>('');
  const [customEnd, setCustomEnd] = useState<string>('');
  const [hoverDate, setHoverDate] = useState<string | null>(null);
  const svgRef = useRef<SVGSVGElement | null>(null);

  const keyCounts = data?.key_counts || {};

  const handleTrendKeyMode = (mode: KeyModeFilter) => {
    setKeyMode(mode);
    try {
      window.localStorage.setItem(TREND_KEYMODE_STORAGE_KEY, mode);
    } catch {}
  };

  useEffect(() => {
    try {
      window.localStorage.setItem(SKILL_STORAGE_KEY, JSON.stringify(selected));
    } catch {}
  }, [selected]);

  useEffect(() => {
    let cancelled = false;
    setLoading(true);
    setError('');
    const query = keyMode === 'all' ? '' : `?keys=${encodeURIComponent(keyMode)}`;
    fetch(`/api/trend${query}`, { cache: 'no-store' })
      .then((r) => {
        if (!r.ok) throw new Error(`HTTP ${r.status}`);
        return r.json();
      })
      .then((res: SkillTrendResponse) => {
        if (cancelled) return;
        setData(res);
      })
      .catch(() => {
        if (cancelled) return;
        setError('无法读取趋势数据，请确认本地服务正在运行。');
      })
      .finally(() => {
        if (!cancelled) setLoading(false);
      });
    return () => {
      cancelled = true;
    };
  }, [keyMode, refreshKey, reloadTick]);

  const availStart = data?.available_start || '';
  const availEnd = data?.available_end || '';

  const effRange = useMemo(() => {
    if (!availStart || !availEnd) return { start: '', end: '' };
    if (preset === 'all') return { start: availStart, end: availEnd };
    if (preset === 'custom') {
      let s = clampDateKey(customStart || availEnd, availStart, availEnd);
      let e = clampDateKey(customEnd || availEnd, availStart, availEnd);
      if (s > e) {
        const t = s;
        s = e;
        e = t;
      }
      return { start: s, end: e };
    }
    const days = PRESET_DAYS[preset];
    const endTs = parseDateKey(availEnd) ?? 0;
    const startKey = dateKeyFromTs(endTs - (days - 1) * DAY_MS);
    return { start: startKey < availStart ? availStart : startKey, end: availEnd };
  }, [availStart, availEnd, preset, customStart, customEnd]);

  useEffect(() => {
    setHoverDate(null);
  }, [effRange.start, effRange.end, selected]);

  const series: TrendSeries[] = useMemo(() => {
    if (!data) return [];
    return selected.map((sk) => {
      const vis = SKILLSET_VISUALS[sk];
      const raw = (data.skillsets?.[sk]?.daily || []).filter(
        (p) =>
          (!effRange.start || p.date >= effRange.start) &&
          (!effRange.end || p.date <= effRange.end),
      );
      let running = -Infinity;
      const points: SeriesPoint[] = raw.map((p) => {
        running = Math.max(running, p.numeric);
        return { ...p, peak: running };
      });
      let peakPoint: SeriesPoint | null = null;
      for (const p of points) {
        if (!peakPoint || p.numeric > peakPoint.numeric) peakPoint = p;
      }
      const first = points[0] || null;
      return {
        sk,
        vis,
        points,
        peakPoint,
        first,
        gain: peakPoint && first ? peakPoint.numeric - first.numeric : 0,
      };
    });
  }, [data, selected, effRange]);

  const hasAnyPoint = series.some((s) => s.points.length > 0);
  const activeSeriesCount = series.reduce((n, s) => n + (s.points.length > 0 ? 1 : 0), 0);
  const onlyLn = selected.every((sk) => sk === 'ln');
  const plotLeft = onlyLn && keyMode === '7' ? 68 : keyMode === '7' ? 60 : PLOT.left;
  const plotW = VIEW_W - plotLeft - PLOT.right;
  const startTs = parseDateKey(effRange.start) ?? 0;
  const endTs = parseDateKey(effRange.end) ?? 0;
  const span = Math.max(0, endTs - startTs);
  const spanDays = effRange.start && effRange.end ? Math.round(span / DAY_MS) + 1 : 0;
  // Only short single-series ranges include daily-best values in the y-domain;
  // otherwise the domain follows the cumulative peak lines so curves fill the plot.
  const includeDailyInDomain = activeSeriesCount <= 1 && spanDays > 0 && spanDays <= 60;

  // Tight y-domain based on cumulative peak lines so the progression curves fill
  // the plot height (short single-series ranges also include the daily-best line).
  const yInfo = useMemo(() => {
    const vals: number[] = [];
    for (const s of series) {
      for (const p of s.points) {
        vals.push(p.peak);
        if (includeDailyInDomain) vals.push(p.numeric);
      }
    }
    if (!vals.length) return { min: 0, max: 1, ticks: [0.25, 0.5, 0.75], step: 0.25 };
    let lo = Math.min(...vals);
    let hi = Math.max(...vals);
    if (hi - lo < 0.4) {
      const mid = (hi + lo) / 2;
      lo = mid - 0.3;
      hi = mid + 0.3;
    } else {
      const pad = (hi - lo) * 0.06;
      lo -= pad;
      hi += pad;
    }
    let step = niceStep((hi - lo) / 5);
    let ticks: number[] = [];
    for (let attempt = 0; attempt < 5; attempt += 1) {
      ticks = [];
      const start = Math.ceil((lo - 1e-9) / step) * step;
      for (let v = start; v <= hi + 1e-9; v += step) {
        ticks.push(Number(v.toFixed(6)));
      }
      if (ticks.length >= 4) break;
      step /= 2;
    }
    return { min: lo, max: hi, ticks, step };
  }, [series, includeDailyInDomain]);

  const xOfKey = (key: string): number => {
    const ts = parseDateKey(key);
    if (ts === null) return plotLeft;
    if (span <= 0) return plotLeft + plotW / 2;
    return plotLeft + ((ts - startTs) / span) * plotW;
  };
  const yOfValue = (v: number): number => {
    const ratio = (v - yInfo.min) / Math.max(1e-9, yInfo.max - yInfo.min);
    return PLOT.top + PLOT_H - Math.min(1, Math.max(0, ratio)) * PLOT_H;
  };

  const xTicks = useMemo(() => {
    const s = parseDateKey(effRange.start);
    const e = parseDateKey(effRange.end);
    if (s === null || e === null) return [] as Array<{ x: number; label: string }>;
    const days = Math.round((e - s) / DAY_MS) + 1;
    const count = days <= 4 ? days : 10;
    const out: Array<{ x: number; label: string }> = [];
    for (let i = 0; i < count; i += 1) {
      if (count === 1) {
        out.push({ x: plotLeft + plotW / 2, label: effRange.start });
      } else {
        const ts = s + ((e - s) * i) / (count - 1);
        out.push({ x: plotLeft + (plotW * i) / (count - 1), label: dateKeyFromTs(ts) });
      }
    }
    return out;
  }, [effRange.start, effRange.end, plotLeft, plotW]);

  // Finer unlabeled subdivisions between labeled x-axis ticks
  const minorXTicks = useMemo(() => {
    const s = parseDateKey(effRange.start);
    const e = parseDateKey(effRange.end);
    if (s === null || e === null || e <= s) return [] as number[];
    const days = Math.round((e - s) / DAY_MS) + 1;
    const count = days <= 4 ? days : 10;
    if (count <= 1) return [] as number[];
    const sub = 4;
    const out: number[] = [];
    for (let i = 0; i < count - 1; i += 1) {
      for (let k = 1; k < sub; k += 1) {
        out.push(plotLeft + (plotW * (i + k / sub)) / (count - 1));
      }
    }
    return out;
  }, [effRange.start, effRange.end, plotLeft, plotW]);

  const allDates = useMemo(() => {
    const set = new Set<string>();
    for (const s of series) {
      for (const p of s.points) set.add(p.date);
    }
    return Array.from(set).sort();
  }, [series]);

  const hoverRows: HoverRow[] = useMemo(() => {
    if (!hoverDate) return [];
    const rows: HoverRow[] = [];
    for (const s of series) {
      const point = s.points.find((p) => p.date === hoverDate);
      if (point) rows.push({ sk: s.sk, vis: s.vis, point });
    }
    return rows;
  }, [hoverDate, series]);

  const hoverX = hoverDate ? xOfKey(hoverDate) : 0;

  const handleMouseMove = (e: React.MouseEvent<SVGSVGElement>) => {
    const svg = svgRef.current;
    if (!svg || !allDates.length) return;
    const rect = svg.getBoundingClientRect();
    if (rect.width <= 0) return;
    const x = ((e.clientX - rect.left) / rect.width) * VIEW_W;
    let best = allDates[0];
    let bestDist = Infinity;
    for (const d of allDates) {
      const dist = Math.abs(xOfKey(d) - x);
      if (dist < bestDist) {
        bestDist = dist;
        best = d;
      }
    }
    if (best !== hoverDate) setHoverDate(best);
  };

  const toggleSkill = (sk: SkillsetKey) => {
    setSelected((prev) => {
      if (prev.includes(sk)) {
        if (prev.length <= 1) return prev;
        return prev.filter((k) => k !== sk);
      }
      return ALL_SKILLSET_ORDER.filter((k) => prev.includes(k) || k === sk);
    });
  };

  const selectPreset = (p: Exclude<RangePreset, 'custom'>) => {
    setPreset(p);
    setCustomStart('');
    setCustomEnd('');
    setHoverDate(null);
  };

  const handlePickDate = (which: 'start' | 'end', value: string) => {
    if (!value || !availStart || !availEnd) return;
    let s = which === 'start' ? value : effRange.start;
    let e = which === 'end' ? value : effRange.end;
    s = clampDateKey(s, availStart, availEnd);
    e = clampDateKey(e, availStart, availEnd);
    if (s > e) {
      if (which === 'start') e = s;
      else s = e;
    }
    setCustomStart(s);
    setCustomEnd(e);
    setPreset('custom');
    setHoverDate(null);
  };

  const selectedLabel = selected.map((sk) => SKILLSET_VISUALS[sk].zh).join(' / ');
  const tickDecimals = yInfo.step >= 0.1 ? 1 : 2;
  const singleMode = activeSeriesCount <= 1;

  // Pre-compute SVG paths for every visible series: smooth cumulative-peak curve,
  // smooth daily-best curve (connecting each series' own points) and sampled dots.
  const chartSeries = series.flatMap((s) => {
    if (!s.points.length) return [];
    const bucketed = bucketDailyPoints(s.points, startTs, spanDays);
    // Running peak across the displayed (aggregated) points so dots always lie on the dashed line
    let bucketPeak = -Infinity;
    const displayPoints: SeriesPoint[] = bucketed.map((p) => {
      bucketPeak = Math.max(bucketPeak, p.numeric);
      return { ...p, peak: bucketPeak };
    });
    const inDomain = (p: SeriesPoint) =>
      p.numeric >= yInfo.min - 1e-6 && p.numeric <= yInfo.max + 1e-6;
    const visibleDaily = displayPoints.filter(inDomain);
    // Breakthrough dots (new high among displayed points) stay large; ordinary daily-best
    // dots are shown smaller and sampled much more densely than before.
    const recordDots = visibleDaily.filter((p) => p.numeric >= p.peak - 1e-9);
    const otherDots = samplePoints(
      visibleDaily.filter((p) => p.numeric < p.peak - 1e-9),
      singleMode ? 36 : 24,
    );
    const dots = [...recordDots, ...otherDots].sort((a, b) => a.date.localeCompare(b.date));

    const recordPts: XY[] = [];
    let lastPeak = -Infinity;
    for (const p of s.points) {
      if (p.peak > lastPeak + 1e-9) {
        recordPts.push({ x: xOfKey(p.date), y: yOfValue(p.peak) });
        lastPeak = p.peak;
      }
    }
    const pathPts: XY[] = [];
    if (recordPts.length) {
      const firstRec = recordPts[0];
      if (firstRec.x > plotLeft + 0.5) {
        pathPts.push({ x: plotLeft, y: firstRec.y });
      }
      pathPts.push(...recordPts);
      const lastRec = recordPts[recordPts.length - 1];
      if (span <= 0) {
        pathPts.push({ x: VIEW_W - PLOT.right, y: lastRec.y });
      } else {
        const endX = xOfKey(effRange.end);
        if (endX > lastRec.x + 0.5) {
          pathPts.push({ x: endX, y: lastRec.y });
        }
      }
    }
    const peakPath = buildSmoothPath(pathPts);
    const dailyPath = buildSmoothPath(
      visibleDaily.map((p) => ({
        x: xOfKey(p.date),
        y: yOfValue(p.numeric),
      })),
    );
    const area = peakPath
      ? `${peakPath} L${VIEW_W - PLOT.right},${BASE_Y} L${plotLeft},${BASE_Y} Z`
      : '';
    return [{ s, dots, peakPath, dailyPath, area }];
  });

  return (
    <section className="trend-section">
      <div className="section-header-row" style={{ flexWrap: 'wrap' }}>
        <div className="section-title-group">
          <div className="section-accent-bar" />
          <h2>键型实力趋势图</h2>
        </div>
        <div className="keymode-toolbar-right">
          <div className="keymode-switcher" role="tablist" aria-label="切换趋势图键数模式">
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
                  onClick={() => handleTrendKeyMode(opt.value)}
                  title={
                    opt.value === 'all'
                      ? '趋势图合并显示所有键数的成绩'
                      : `趋势图仅显示 ${opt.label} 成绩`
                  }
                >
                  <span>{opt.label}</span>
                  {cnt > 0 && <span className="keymode-count">{cnt}</span>}
                </button>
              );
            })}
          </div>
          <button
            type="button"
            className="lazer-btn"
            onClick={() => setReloadTick((v) => v + 1)}
            disabled={loading}
            title="重新读取趋势数据"
            style={{ height: 34, padding: '0 12px', lineHeight: 1 }}
          >
            <RefreshCw size={13} className={loading ? 'update-spin' : ''} />
            刷新
          </button>
        </div>
      </div>

      <div className="trend-card">
        <div className="trend-toolbar">
          <div className="trend-selector-group">
            <span className="trend-toolbar-label">
              <Layers size={13} color="var(--lazer-pink)" />
              键型
            </span>
            <div className="trend-skill-chips" role="group" aria-label="选择要显示的键型">
              {ALL_SKILLSET_ORDER.map((sk) => {
                const vis = SKILLSET_VISUALS[sk];
                const active = selected.includes(sk);
                return (
                  <button
                    key={sk}
                    type="button"
                    className={`trend-skill-chip ${active ? 'active' : ''}`}
                    style={
                      active
                        ? {
                            background: vis.softBg,
                            borderColor: `${vis.color}88`,
                            color: vis.color,
                            boxShadow: `0 4px 16px ${vis.color}22`,
                          }
                        : undefined
                    }
                    onClick={() => toggleSkill(sk)}
                    aria-pressed={active}
                    title={`${active ? '隐藏' : '显示'} ${vis.zh} · ${vis.fullEn} 的趋势曲线（至少保留一个键型）`}
                  >
                    <span
                      className="trend-chip-dot"
                      style={{
                        background: active ? vis.color : 'transparent',
                        borderColor: `${vis.color}99`,
                      }}
                    />
                    <span>{vis.zh}</span>
                    <span className="trend-chip-en">{vis.en}</span>
                  </button>
                );
              })}
            </div>
          </div>

          <div className="trend-selector-group">
            <span className="trend-toolbar-label">
              <CalendarRange size={13} color="var(--lazer-cyan)" />
              时间
            </span>
            <div
              className="trend-preset-group"
              role="group"
              aria-label="选择时间范围"
              title="预设时间段以最近一次有效成绩日期为终点向前推算；也可在右侧直接选择具体起止日期"
            >
              {PRESET_OPTIONS.map((opt) => (
                <button
                  key={opt.value}
                  type="button"
                  className={`trend-preset-btn ${preset === opt.value ? 'active' : ''}`}
                  onClick={() => selectPreset(opt.value)}
                >
                  {opt.label}
                </button>
              ))}
            </div>
            <div className="trend-date-range" title="选择具体起止日期（自动切换为自定义范围）">
              <DatePickerPopover
                value={effRange.start}
                minDate={availStart || undefined}
                maxDate={availEnd || undefined}
                onChange={(v) => handlePickDate('start', v)}
                align="left"
                disabled={!availStart}
                ariaLabel="开始日期"
                title="选择开始日期：可鼠标点击，也可用方向键 / 直接输入年、月、日"
              />
              <span className="trend-date-sep">~</span>
              <DatePickerPopover
                value={effRange.end}
                minDate={availStart || undefined}
                maxDate={availEnd || undefined}
                onChange={(v) => handlePickDate('end', v)}
                align="right"
                disabled={!availStart}
                ariaLabel="结束日期"
                title="选择结束日期：可鼠标点击，也可用方向键 / 直接输入年、月、日"
              />
            </div>
          </div>
        </div>

        {error && !data && (
          <div className="trend-empty-box error">
            <AlertTriangle size={20} />
            <div>
              <strong>趋势数据加载失败</strong>
              <p>{error}</p>
            </div>
            <button type="button" className="lazer-btn" onClick={() => setReloadTick((v) => v + 1)}>
              <RefreshCw size={13} /> 重试
            </button>
          </div>
        )}

        {!error && !data && loading && (
          <div className="trend-empty-box">
            <Loader2 size={22} className="update-spin" />
            <div>
              <strong>正在汇总键型实力趋势…</strong>
              <p>统计每日最佳达标 / 折算成绩，首次加载可能需要几秒。</p>
            </div>
          </div>
        )}

        {data && (
          <>
            <div
              className="trend-stats-grid"
              style={{ gridTemplateColumns: `repeat(auto-fit, minmax(${series.length <= 2 ? 220 : 172}px, 1fr))` }}
            >
              {series.map((s) => (
                <div
                  key={s.sk}
                  className="trend-stat-card"
                  style={{
                    borderColor: `${s.vis.color}3d`,
                    background: `linear-gradient(150deg, ${s.vis.softBg} 0%, var(--bg-surface) 72%)`,
                  }}
                >
                  <div className="trend-stat-head">
                    <span className="trend-stat-skill">
                      <span style={{ color: s.vis.color }}>{s.vis.zh}</span>
                      <span className="trend-stat-en">{s.vis.en}</span>
                    </span>
                    <span className="trend-stat-days">{s.points.length} 天</span>
                  </div>
                  {s.peakPoint ? (
                    <>
                      <div className="trend-stat-main">
                        <strong style={{ color: s.vis.color }}>
                          {s.peakPoint.badge || s.peakPoint.symbol || '—'}
                        </strong>
                        <span className="trend-stat-numeric">
                          {s.peakPoint.numeric.toFixed(2)}
                        </span>
                      </div>
                      <div className="trend-stat-foot">
                        <span title={`区间最高成绩日期：${s.peakPoint.date}`}>
                          {s.peakPoint.date}
                        </span>
                        <span title="相对区间内首次每日最佳记录的提升幅度">
                          区间提升{' '}
                          <strong style={{ color: s.gain > 0.005 ? s.vis.color : 'var(--text-muted)' }}>
                            {s.gain >= 0 ? '+' : ''}
                            {s.gain.toFixed(2)}
                          </strong>
                        </span>
                      </div>
                    </>
                  ) : (
                    <div className="trend-stat-empty">所选时间范围内暂无 {s.vis.zh} 记录</div>
                  )}
                </div>
              ))}
            </div>

            <div className="trend-chart-head">
              <div className="trend-chart-title">
                <TrendingUp size={15} color="var(--lazer-pink)" />
                <span>
                  {selectedLabel} · {effRange.start === effRange.end ? effRange.start : `${effRange.start} ~ ${effRange.end}`}
                </span>
              </div>
              <div className="trend-chart-legend">
                <span className="trend-legend-item">
                  <i className="trend-legend-line solid" />
                  区间累计巅峰
                </span>
                <span className="trend-legend-item">
                  <i className="trend-legend-line dashed" />
                  每日最佳
                </span>
              </div>
            </div>

            <div className="trend-chart-wrap">
              {!hasAnyPoint ? (
                <div className="trend-empty-box compact">
                  <TrendingUp size={20} />
                  <div>
                    <strong>该时间范围内没有符合条件的最佳成绩</strong>
                    <p>尝试切换到更早的时间段（例如「全部」），或确认已导入对应键数的历史成绩。</p>
                  </div>
                </div>
              ) : (
                <>
                  <svg
                    ref={svgRef}
                    className="trend-chart-svg"
                    viewBox={`0 0 ${VIEW_W} ${VIEW_H}`}
                    onMouseMove={handleMouseMove}
                    onMouseLeave={() => setHoverDate(null)}
                    role="img"
                    aria-label="各键型实力进步趋势图"
                  >
                    <defs>
                      {series.map((s) => (
                        <linearGradient
                          key={s.sk}
                          id={`trendArea-${s.sk}`}
                          x1="0"
                          y1="0"
                          x2="0"
                          y2="1"
                        >
                          <stop
                            offset="0%"
                            stopColor={s.vis.color}
                            stopOpacity={singleMode ? 0.2 : 0.1}
                          />
                          <stop offset="100%" stopColor={s.vis.color} stopOpacity="0.015" />
                        </linearGradient>
                      ))}
                    </defs>

                    {yInfo.ticks.map((v) => {
                      const y = yOfValue(v);
                      const grade = axisGradeName(v, keyMode, onlyLn);
                      return (
                        <g key={`y-${v}`}>
                          <line
                            x1={plotLeft}
                            x2={VIEW_W - PLOT.right}
                            y1={y}
                            y2={y}
                            stroke="var(--border-subtle)"
                            strokeWidth="1"
                            strokeDasharray="3 6"
                          />
                          <text
                            x={plotLeft - 8}
                            y={y + 1}
                            textAnchor="end"
                            fill="var(--text-secondary)"
                            fontSize="11"
                            fontWeight="700"
                          >
                            {v.toFixed(tickDecimals)}
                          </text>
                          {grade && (
                            <text
                              x={plotLeft - 8}
                              y={y + 12}
                              textAnchor="end"
                              fill="var(--text-muted)"
                              fontSize="9.3"
                              fontWeight="600"
                            >
                              {grade}
                            </text>
                          )}
                        </g>
                      );
                    })}

                    <line
                      x1={plotLeft}
                      x2={plotLeft}
                      y1={PLOT.top}
                      y2={BASE_Y}
                      stroke="var(--border-subtle)"
                      strokeWidth="1.2"
                    />
                    <line
                      x1={plotLeft}
                      x2={VIEW_W - PLOT.right}
                      y1={BASE_Y}
                      y2={BASE_Y}
                      stroke="var(--border-subtle)"
                      strokeWidth="1.2"
                    />

                    {minorXTicks.map((x, idx) => (
                      <line
                        key={`minor-x-${idx}`}
                        x1={x}
                        x2={x}
                        y1={BASE_Y}
                        y2={BASE_Y + 4}
                        stroke="var(--text-muted)"
                        strokeWidth="1"
                        opacity="0.55"
                      />
                    ))}

                    {xTicks.map((t, idx) => (
                      <g key={`x-${idx}-${t.label}`}>
                        <line
                          x1={t.x}
                          x2={t.x}
                          y1={PLOT.top}
                          y2={BASE_Y}
                          stroke="var(--border-subtle)"
                          strokeWidth="1"
                          strokeDasharray="2 6"
                          opacity="0.45"
                        />
                        <text
                          x={t.x}
                          y={BASE_Y + 20}
                          textAnchor={
                            idx === 0 ? 'start' : idx === xTicks.length - 1 ? 'end' : 'middle'
                          }
                          fill="var(--text-muted)"
                          fontSize="10.5"
                          fontWeight="600"
                        >
                          {t.label}
                        </text>
                      </g>
                    ))}

                    {chartSeries.map(({ s, area }) =>
                      area ? (
                        <path
                          key={`area-${s.sk}`}
                          className="trend-area"
                          d={area}
                          fill={`url(#trendArea-${s.sk})`}
                        />
                      ) : null,
                    )}

                    {chartSeries.map(({ s, dots, peakPath, dailyPath }) => (
                      <g key={s.sk}>
                        {dailyPath && (
                          <path
                            d={dailyPath}
                            fill="none"
                            stroke={s.vis.color}
                            strokeWidth="1.1"
                            strokeDasharray="3 4"
                            strokeLinecap="round"
                            strokeOpacity="0.42"
                          />
                        )}
                        {peakPath && (
                          <path
                            d={peakPath}
                            fill="none"
                            stroke={s.vis.color}
                            strokeWidth={singleMode ? 2.3 : 1.9}
                            strokeLinecap="round"
                            strokeLinejoin="round"
                            strokeOpacity={singleMode ? 0.68 : 0.55}
                          />
                        )}
                        {dots.map((p) => {
                          const isBreakthrough = p.numeric >= p.peak - 1e-9;
                          return (
                            <circle
                              key={`${s.sk}-${p.date}`}
                              cx={xOfKey(p.date)}
                              cy={yOfValue(p.numeric)}
                              r={
                                isBreakthrough
                                  ? singleMode
                                    ? 3.2
                                    : 2.7
                                  : singleMode
                                    ? 1.7
                                    : 1.35
                              }
                              fill={s.vis.color}
                              stroke={isBreakthrough ? 'var(--bg-root)' : 'none'}
                              strokeWidth={isBreakthrough ? 1 : 0}
                              opacity={isBreakthrough ? 0.95 : 0.62}
                            />
                          );
                        })}
                      </g>
                    ))}

                    {hoverDate && hoverRows.length > 0 && (
                      <g pointerEvents="none">
                        <line
                          x1={hoverX}
                          x2={hoverX}
                          y1={PLOT.top}
                          y2={BASE_Y}
                          stroke="var(--text-secondary)"
                          strokeWidth="1"
                          strokeDasharray="3 4"
                          opacity="0.55"
                        />
                        {hoverRows.map((r) => {
                          if (
                            r.point.numeric < yInfo.min - 1e-6 ||
                            r.point.numeric > yInfo.max + 1e-6
                          ) {
                            return null;
                          }
                          return (
                            <g key={r.sk}>
                              <circle
                                cx={hoverX}
                                cy={yOfValue(r.point.numeric)}
                                r="7"
                                fill={r.vis.color}
                                opacity="0.2"
                              />
                              <circle
                                cx={hoverX}
                                cy={yOfValue(r.point.numeric)}
                                r="3.8"
                                fill={r.vis.color}
                                stroke="var(--bg-surface-elevated)"
                                strokeWidth="1.6"
                              />
                            </g>
                          );
                        })}
                      </g>
                    )}
                  </svg>

                  {hoverDate && hoverRows.length > 0 && (
                    <div
                      className="trend-tooltip"
                      style={{
                        left: `${Math.min(90, Math.max(10, (hoverX / VIEW_W) * 100))}%`,
                        transform:
                          hoverX > VIEW_W * 0.62
                            ? 'translateX(-104%)'
                            : hoverX < VIEW_W * 0.26
                              ? 'translateX(4%)'
                              : 'translateX(-50%)',
                      }}
                    >
                      <div className="trend-tooltip-date">{formatZhDate(hoverDate)}</div>
                      {hoverRows.map((r) => (
                        <div className="trend-tooltip-row" key={r.sk}>
                          <div
                            className="trend-tooltip-thumb"
                            style={{ background: r.vis.softBg, color: r.vis.color }}
                          >
                            <span className="trend-tooltip-thumb-fallback">{r.vis.zh}</span>
                            {r.point.bg_path ? (
                              <img
                                className="trend-tooltip-thumb-img"
                                src={`/api/thumb?path=${encodeURIComponent(r.point.bg_path)}&md5=${encodeURIComponent(r.point.beatmap_md5 || '')}`}
                                alt=""
                                loading="lazy"
                                onError={(e) => {
                                  e.currentTarget.style.display = 'none';
                                }}
                              />
                            ) : null}
                          </div>
                          <div className="trend-tooltip-main">
                            <div className="trend-tooltip-top">
                              <strong style={{ color: r.vis.color }}>
                                {r.vis.zh} · {r.point.badge || r.point.symbol || r.vis.en}
                              </strong>
                              <span className="trend-tooltip-num">
                                {r.point.numeric.toFixed(2)}
                              </span>
                            </div>
                            <div className="trend-tooltip-sub">
                              {r.point.status === 'passed' ? '达标' : '折算'} ·{' '}
                              {r.point.rate.toFixed(2)}x · {r.point.acc.toFixed(2)}%
                              {r.point.is_ln_rc_dual ? ' · LN 副轨' : ''}
                            </div>
                            {(r.point.title || r.point.version) && (
                              <div className="trend-tooltip-song">
                                {r.point.title}
                                {r.point.version ? ` [${r.point.version}]` : ''}
                              </div>
                            )}
                          </div>
                        </div>
                      ))}
                    </div>
                  )}
                </>
              )}
            </div>

            <div className="trend-footnote">
              实线为所选时间区间内累计最高实力（贴合 y 轴起止、仅连接刷新纪录的节点并平滑过渡），虚线连接各键型自己的每日最佳记录；大圆点表示刷新当时最高纪录的突破成绩，小圆点为其他每日最佳记录（长区间自动按周 / 双周聚合降噪）。悬停可查看任意一天的谱面缩略图与完整成绩，预设时间段以最近一次有效成绩日期为终点，也可在日期框中自行指定起止时间。
            </div>
          </>
        )}
      </div>
    </section>
  );
};
