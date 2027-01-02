export type SkillsetKey = 'jack' | 'chord' | 'tech' | 'stream' | 'ln' | 'vibro';

export interface SkillsetVisual {
  key: SkillsetKey;
  zh: string;
  en: string;
  fullEn: string;
  subtitle: string;
  color: string;
  softBg: string;
  watermark: string;
}

export const SKILLSET_ORDER: SkillsetKey[] = ['jack', 'chord', 'tech', 'stream', 'ln'];
export const ALL_SKILLSET_ORDER: SkillsetKey[] = ['jack', 'chord', 'tech', 'stream', 'ln', 'vibro'];

export const SKILLSET_VISUALS: Record<SkillsetKey, SkillsetVisual> = {
  jack: {
    key: 'jack',
    zh: '叠',
    en: 'Jack',
    fullEn: 'Jack',
    subtitle: '叠键 / Chordjack · Speedjack',
    color: '#ff66aa',
    softBg: 'rgba(255, 102, 170, 0.11)',
    watermark: 'JACK',
  },
  chord: {
    key: 'chord',
    zh: '切',
    en: 'Stream',
    fullEn: 'Stream',
    subtitle: '多押切谱 / Jumpstream · Handstream',
    color: '#56ccff',
    softBg: 'rgba(86, 204, 255, 0.13)',
    watermark: 'STREAM',
  },
  tech: {
    key: 'tech',
    zh: '技',
    en: 'Tech',
    fullEn: 'Technical',
    subtitle: '技术复合 / Technical',
    color: '#f5be5b',
    softBg: 'rgba(245, 190, 91, 0.13)',
    watermark: 'TECH',
  },
  stream: {
    key: 'stream',
    zh: '乱',
    en: 'Speed',
    fullEn: 'Speed',
    subtitle: '高速乱谱 / Stream · Speed',
    color: '#3ce0b8',
    softBg: 'rgba(60, 224, 184, 0.13)',
    watermark: 'SPEED',
  },
  ln: {
    key: 'ln',
    zh: '面',
    en: 'LN',
    fullEn: 'Long Note',
    subtitle: '长条面谱 / V2 97% 过段',
    color: '#b490ff',
    softBg: 'rgba(180, 144, 255, 0.13)',
    watermark: 'LN',
  },
  vibro: {
    key: 'vibro',
    zh: '震',
    en: 'Vibro',
    fullEn: 'Vibro',
    subtitle: '高速震谱 / OD7 过段',
    color: '#ff7a59',
    softBg: 'rgba(255, 122, 89, 0.14)',
    watermark: 'VIBRO',
  },
};

export interface DifficultyPrimary {
  family: 'rc' | 'ln';
  rawLabel: string;
  numeric: number | null;
  base: number | null;
  symbol: string;
  greekLower?: string | null;
  greekUpper?: string | null;
  danName?: string;
  shortName?: string;
  tier: string;
  shortTier: string;
  titlePrefix?: string | null;
  isOutOfBounds?: boolean;
}

export interface RateAnalysisBlock {
  rate: number;
  star: number;
  lnStar: number | null;
  estDiff: string;
  actualAlgorithm: string;
  primary: DifficultyPrimary | null;
  rc?: DifficultyPrimary | null;
  ln?: DifficultyPrimary | null;
  badge: string;
  msdOverall: number | null;
  msd?: Record<string, number> | null;
  graph?: number[];
}

export interface PatternClusterItem {
  pattern: string;
  subtype: string;
  bpm: number | null;
  baseBpm: number | null;
  amount: number;
  mixed: boolean;
}

export interface BeatmapAnalysis {
  md5: string;
  columnCount: number;
  od: number;
  totalNotes: number;
  lnRatio: number;
  isVibro: boolean;
  skillset: SkillsetKey;
  skillsetZh: string;
  skillsetEn: string;
  skillsetFullEn: string;
  subCategory: string;
  modeTag: string;
  confidence: number;
  base: RateAnalysisBlock;
  current: RateAnalysisBlock;
  topClusters: PatternClusterItem[];
}

export interface ActiveMapInfo {
  source: string;
  state: string;
  title: string;
  artist: string;
  version: string;
  mapper: string;
  keys: number;
  rate: number;
  mods_str: string;
  is_score_v2: boolean;
  osu_path: string;
  bg_path: string;
  live_time_ms: number;
  last_object_ms: number;
}

export interface DailyStatsRow {
  date_key: string;
  online_seconds: number;
  play_seconds: number;
  play_count: number;
  retry_count: number;
  completed_count: number;
}

export interface PlayRecord {
  id: number;
  played_at: number;
  date_key: string;
  client: string;
  beatmap_md5: string;
  beatmap_path: string;
  bg_path: string;
  title: string;
  artist: string;
  version: string;
  mapper: string;
  keys: number;
  skillset: SkillsetKey;
  sub_category: string;
  mode_tag: string;
  rate: number;
  mods_str: string;
  is_score_v2: number | boolean;
  score_algo: string;
  base_star: number;
  base_diff: string;
  base_badge: string;
  base_numeric: number | null;
  rate_star: number;
  rate_diff: string;
  rate_badge: string;
  rate_numeric: number | null;
  acc_v1: number;
  acc_v2: number;
  effective_acc: number;
  target_acc: number;
  status: 'passed' | 'interpolated' | 'practice' | 'missing_map';
  status_zh: string;
  achieved_numeric: number | null;
  achieved_symbol: string | null;
  achieved_tier: string | null;
  achieved_badge: string | null;
  achieved_full_badge: string | null;
  geki: number;
  n300: number;
  katu: number;
  n100: number;
  n50: number;
  miss: number;
  max_combo: number;
  score: number;
  duration_sec: number;
  rc_skillset?: SkillsetKey | '';
  rc_rate_diff?: string;
  rc_rate_badge?: string;
  rc_rate_numeric?: number | null;
  rc_achieved_numeric?: number | null;
  rc_achieved_symbol?: string | null;
  rc_achieved_tier?: string | null;
  rc_achieved_badge?: string | null;
  rc_achieved_full_badge?: string | null;
  rc_status?: string;
  rc_status_zh?: string;
  is_ln_rc_dual?: boolean;
  od_map?: number | null;
  od_target?: number | null;
  od_acc?: number | null;
  od_source?: string;
}

export interface LivePayload {
  seq: number;
  today_key: string;
  connection: {
    connected: boolean;
    transport: string;
    client: string | null;
    state: string;
    phase: string;
    discovered_dirs: {
      stable_game_dir?: string;
      stable_songs_dir?: string;
      lazer_files_dir?: string;
    };
  };
  active_map: ActiveMapInfo | null;
  analysis_loading: boolean;
  analysis: BeatmapAnalysis | null;
  live_acc: {
    geki: number;
    n300: number;
    katu: number;
    n100: number;
    n50: number;
    miss: number;
    total_hits: number;
    acc_v1: number;
    acc_v2: number;
    ratio_ma: number;
  } | null;
  today_stats: DailyStatsRow;
  today_best: Record<SkillsetKey, PlayRecord | null>;
  last_recorded_play: PlayRecord | null;
  overlay: {
    running: boolean;
    topmost: boolean;
    click_through: boolean;
  };
}

export interface CalendarDaySummary {
  date_key: string;
  online_seconds: number;
  play_seconds: number;
  play_count: number;
  total_play_count?: number;
  key_play_count?: number;
  completed_count: number;
  total_logged: number;
  best_by_skillset: Partial<Record<SkillsetKey, PlayRecord>>;
  career_peak_skillsets: SkillsetKey[];
}

export interface CalendarMonthResponse {
  year: number;
  month: number;
  keys_filter?: number | null;
  days: Record<string, CalendarDaySummary>;
}

export interface DayDetailResponse {
  date_key: string;
  stats: DailyStatsRow;
  best_by_skillset: Record<SkillsetKey, PlayRecord | null>;
  plays: PlayRecord[];
}

export type KeyModeFilter = 'all' | '4' | '6' | '7';

export interface CareerPeaksResponse {
  keys_filter?: number | null;
  key_counts?: Record<string, number>;
  peaks: Record<SkillsetKey, PlayRecord | null>;
  totals: {
    total_online_seconds: number;
    total_play_seconds: number;
    total_pc: number;
    active_days: number;
    total_recorded_plays: number;
  };
}

export interface TrendPoint {
  date: string;
  numeric: number;
  symbol: string;
  badge: string;
  tier: string;
  status: string;
  title: string;
  version: string;
  bg_path: string;
  beatmap_md5: string;
  rate: number;
  acc: number;
  is_ln_rc_dual: boolean;
}

export interface TrendSkillsetData {
  daily: TrendPoint[];
}

export interface SkillTrendResponse {
  keys_filter?: number | null;
  key_counts?: Record<string, number>;
  available_start: string;
  available_end: string;
  skillsets: Record<SkillsetKey, TrendSkillsetData>;
}

export interface AppSettings {
  estimator_algorithm: string;
  theme: 'dark' | 'light';
  overlay_enabled: boolean;
  overlay_topmost: boolean;
  overlay_click_through: boolean;
  custom_songs_dir: string;
  custom_lazer_files_dir: string;
  prefer_tosu: boolean;
  tosu_endpoint: string;
  ln_dual_track_rc?: boolean;
  rc_pass_acc: number;
  ln_pass_acc: number;
  interp_window_pct: number;
  interp_slope_per_pct: number;
  min_completion_ratio: number;
  strict_ln_sv2: boolean;
  app_version?: string;
  discovered_dirs?: {
    stable_game_dir?: string;
    stable_songs_dir?: string;
    lazer_files_dir?: string;
  };
}

export interface UpdateAsset {
  name: string;
  size: number;
  download_url: string;
}

export interface UpdateCheckResponse {
  ok: boolean;
  current_version: string;
  has_update?: boolean;
  is_latest?: boolean;
  latest_version?: string;
  tag_name?: string;
  release_name?: string;
  release_url?: string;
  published_at?: string;
  notes?: string;
  assets?: UpdateAsset[];
  error?: string;
  checked_at?: number;
  cached?: boolean;
  auto_update_mode?: 'git' | 'zip';
}

export interface UpdateApplyState {
  ok?: boolean;
  phase: 'idle' | 'checking' | 'downloading' | 'installing' | 'restarting' | 'error' | string;
  progress?: number;
  message?: string;
  error?: string;
  target_version?: string;
  mode?: 'git' | 'zip' | string;
  already_running?: boolean;
  state?: UpdateApplyState;
}

export interface PreviewMapEntry {
  osu_path: string;
  bg_path: string;
  title: string;
  artist: string;
  version: string;
  mapper: string;
  keys: number;
  source: string;
}

export function formatDurationZh(seconds: number, compact = false): string {
  const s = Math.max(0, Math.floor(seconds || 0));
  if (s < 60) return `${s}s`;
  const h = Math.floor(s / 3600);
  const m = Math.floor((s % 3600) / 60);
  if (h > 0) {
    return compact ? `${h}h${m > 0 ? `${m}m` : ''}` : `${h}h ${String(m).padStart(2, '0')}m`;
  }
  return `${m}m`;
}

export function formatTierPill(tier?: string | null): string {
  if (!tier) return '';
  const low = tier.toLowerCase();
  if (low === 'mid/high') return 'MID+';
  if (low === 'mid/low') return 'MID-';
  return tier.toUpperCase();
}
