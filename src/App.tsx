import React, { useCallback, useEffect, useMemo, useRef, useState } from 'react';
import {
  ArrowUpCircle,
  Clock,
  Database,
  FolderSearch,
  Gamepad2,
  Layers2,
  Loader2,
  Moon,
  Pin,
  PinOff,
  RefreshCw,
  Settings,
  Sun,
} from 'lucide-react';
import {
  AppSettings,
  CalendarMonthResponse,
  CareerPeaksResponse,
  DayDetailResponse,
  KeyModeFilter,
  LivePayload,
  SkillsetKey,
  UpdateCheckResponse,
  formatDurationZh,
} from './types';
import { LiveBanner } from './components/LiveBanner';
import { CareerPeaksRow } from './components/CareerPeaksRow';
import { CalendarPanel } from './components/CalendarPanel';
import { DayInspector } from './components/DayInspector';
import { SongDrawerModal } from './components/SongDrawerModal';
import { SettingsModal } from './components/SettingsModal';
import { ImportModal } from './components/ImportModal';
import { CareerTopModal } from './components/CareerTopModal';
import { UpdateModal } from './components/UpdateModal';
import { SkillTrendSection } from './components/SkillTrendSection';

const TRIANGLES = Array.from({ length: 22 }, (_, i) => ({
  id: i,
  left: `${(i * 4.7 + 2) % 97}%`,
  size: 26 + ((i * 23) % 86),
  duration: `${13 + (i % 7) * 2.6}s`,
  delay: `-${(i * 1.9) % 16}s`,
  bg:
    i % 3 === 0
      ? 'linear-gradient(180deg, rgba(255, 102, 170, 0.85), rgba(143, 123, 255, 0.35))'
      : i % 3 === 1
        ? 'linear-gradient(180deg, rgba(86, 204, 255, 0.85), rgba(143, 123, 255, 0.32))'
        : 'linear-gradient(180deg, rgba(255, 102, 170, 0.65), rgba(86, 204, 255, 0.65))',
}));

function getLocalTodayKey(): string {
  const now = new Date();
  return `${now.getFullYear()}-${String(now.getMonth() + 1).padStart(2, '0')}-${String(now.getDate()).padStart(2, '0')}`;
}

function readStoredKeyMode(storageKey: string, fallback: KeyModeFilter): KeyModeFilter {
  try {
    const saved = window.localStorage.getItem(storageKey);
    if (saved === '4' || saved === '6' || saved === '7' || saved === 'all') return saved;
  } catch {}
  return fallback;
}

export const App: React.FC = () => {
  const initialToday = getLocalTodayKey();
  const [year, setYear] = useState<number>(() => new Date().getFullYear());
  const [month, setMonth] = useState<number>(() => new Date().getMonth() + 1);
  const [selectedDate, setSelectedDate] = useState<string>(initialToday);
  // Three independent key-count selectors: career peaks, day status/calendar, and trend chart
  const [careerKeyMode, setCareerKeyMode] = useState<KeyModeFilter>(() =>
    readStoredKeyMode('mania_cal_key_mode', '4'),
  );
  const [dayKeyMode, setDayKeyMode] = useState<KeyModeFilter>(() =>
    readStoredKeyMode('mania_day_key_mode', '4'),
  );

  const [live, setLive] = useState<LivePayload | null>(null);
  const [monthData, setMonthData] = useState<CalendarMonthResponse | null>(null);
  const [dayDetail, setDayDetail] = useState<DayDetailResponse | null>(null);
  const [career, setCareer] = useState<CareerPeaksResponse | null>(null);
  const [settings, setSettings] = useState<AppSettings | null>(null);

  const [theme, setTheme] = useState<'dark' | 'light'>('dark');
  const [previewRate, setPreviewRate] = useState<number>(1.0);
  const [drawerOpen, setDrawerOpen] = useState<boolean>(false);
  const [settingsOpen, setSettingsOpen] = useState<boolean>(false);
  const [importOpen, setImportOpen] = useState<boolean>(false);
  const [topRankSkill, setTopRankSkill] = useState<SkillsetKey | null>(null);

  const [updateOpen, setUpdateOpen] = useState<boolean>(false);
  const [updateChecking, setUpdateChecking] = useState<boolean>(false);
  const [updateInfo, setUpdateInfo] = useState<UpdateCheckResponse | null>(null);
  const [trendRefreshKey, setTrendRefreshKey] = useState<number>(0);

  const lastSeqRef = useRef<number>(-1);

  useEffect(() => {
    document.documentElement.setAttribute('data-theme', theme);
  }, [theme]);

  // Lock background page scroll whenever any modal is open so mouse wheel never scrolls behind!
  useEffect(() => {
    const anyModal = drawerOpen || settingsOpen || importOpen || topRankSkill !== null || updateOpen;
    document.body.classList.toggle('modal-open', anyModal);
    return () => {
      document.body.classList.remove('modal-open');
    };
  }, [drawerOpen, settingsOpen, importOpen, topRankSkill, updateOpen]);

  const checkUpdate = useCallback(async (force = false, silent = false) => {
    if (!silent) setUpdateChecking(true);
    try {
      const res: UpdateCheckResponse = await fetch(`/api/update/check${force ? '?force=1' : ''}`).then((r) =>
        r.json(),
      );
      setUpdateInfo(res);
    } catch {
      setUpdateInfo({
        ok: false,
        current_version: '',
        has_update: false,
        is_latest: false,
        error: '检查更新请求失败，请确认本地服务正在运行后重试。',
        checked_at: Math.floor(Date.now() / 1000),
      });
    } finally {
      if (!silent) setUpdateChecking(false);
    }
  }, []);

  // Silent background check once on startup (never blocks the UI)
  useEffect(() => {
    const timer = window.setTimeout(() => {
      checkUpdate(false, true);
    }, 1500);
    return () => window.clearTimeout(timer);
  }, [checkUpdate]);

  const handleOpenUpdate = useCallback(() => {
    setUpdateOpen(true);
    if (!updateInfo) {
      checkUpdate(false);
    }
  }, [updateInfo, checkUpdate]);

  const handleChangeCareerKeyMode = useCallback((mode: KeyModeFilter) => {
    setCareerKeyMode(mode);
    try {
      window.localStorage.setItem('mania_cal_key_mode', mode);
    } catch {}
  }, []);

  const handleChangeDayKeyMode = useCallback((mode: KeyModeFilter) => {
    setDayKeyMode(mode);
    try {
      window.localStorage.setItem('mania_day_key_mode', mode);
    } catch {}
  }, []);

  const refreshCalendarAndDay = useCallback(
    async (y: number, m: number, dKey: string, km: KeyModeFilter = dayKeyMode) => {
      const kq = km === 'all' ? '' : `&keys=${encodeURIComponent(km)}`;
      try {
        const [calRes, dayRes] = await Promise.all([
          fetch(`/api/calendar?year=${y}&month=${m}${kq}`).then((r) => r.json()),
          fetch(`/api/day?date=${encodeURIComponent(dKey)}${kq}`).then((r) => r.json()),
        ]);
        setMonthData(calRes);
        setDayDetail(dayRes);
      } catch {
        // ignore transient network errors
      }
    },
    [dayKeyMode],
  );

  const refreshCareerPeaks = useCallback(
    async (km: KeyModeFilter = careerKeyMode) => {
      const kqOnly = km === 'all' ? '' : `?keys=${encodeURIComponent(km)}`;
      try {
        const carRes = await fetch(`/api/career${kqOnly}`).then((r) => r.json());
        setCareer(carRes);
      } catch {
        // ignore transient network errors
      }
    },
    [careerKeyMode],
  );

  const refreshAllData = useCallback(
    async (y: number, m: number, dKey: string) => {
      await Promise.all([refreshCalendarAndDay(y, m, dKey), refreshCareerPeaks()]);
    },
    [refreshCalendarAndDay, refreshCareerPeaks],
  );

  // Initial settings & calendar load
  useEffect(() => {
    fetch('/api/settings')
      .then((r) => r.json())
      .then((st: AppSettings) => {
        setSettings(st);
        if (st.theme === 'light' || st.theme === 'dark') {
          setTheme(st.theme);
        }
      })
      .catch(() => {});
  }, []);

  // Calendar + selected-day detail follow the independent Day key-count mode
  useEffect(() => {
    refreshCalendarAndDay(year, month, selectedDate, dayKeyMode);
  }, [year, month, selectedDate, dayKeyMode, refreshCalendarAndDay]);

  // Career peak hall of fame follows its own key-count mode
  useEffect(() => {
    refreshCareerPeaks(careerKeyMode);
  }, [careerKeyMode, refreshCareerPeaks]);

  // Adaptive Live Polling (slows down automatically during active osu! gameplay or hidden tab!)
  useEffect(() => {
    let timerId: number | undefined;
    let cancelled = false;

    const tick = async () => {
      if (cancelled) return;
      let nextDelay = 650;
      if (document.visibilityState === 'hidden') {
        nextDelay = 2200;
      } else {
        try {
          const data: LivePayload = await fetch('/api/live').then((r) => r.json());
          if (!cancelled) {
            setLive(data);
            if (data.connection?.state === 'play') {
              nextDelay = 1200; // Gameplay Quiet Mode in UI
            }
            if (data.seq !== lastSeqRef.current) {
              lastSeqRef.current = data.seq;
              refreshAllData(year, month, selectedDate);
              setTrendRefreshKey((v) => v + 1);
            }
          }
        } catch {
          nextDelay = 1800;
        }
      }
      if (!cancelled) {
        timerId = window.setTimeout(tick, nextDelay);
      }
    };

    tick();
    return () => {
      cancelled = true;
      if (timerId) window.clearTimeout(timerId);
    };
  }, [year, month, selectedDate, refreshAllData]);

  const handleToggleTheme = async () => {
    const next = theme === 'dark' ? 'light' : 'dark';
    setTheme(next);
    try {
      await fetch('/api/settings', {
        method: 'POST',
        headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify({ theme: next }),
      });
    } catch {}
  };

  const handleToggleOverlay = async () => {
    try {
      const res = await fetch('/api/overlay', {
        method: 'POST',
        headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify({ action: 'toggle' }),
      }).then((r) => r.json());
      if (live && res.overlay) {
        setLive({ ...live, overlay: res.overlay });
      }
    } catch {}
  };

  const handleSelectPreview = async (osuPath: string, rate: number) => {
    setPreviewRate(rate);
    await fetch('/api/preview-select', {
      method: 'POST',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify({ osu_path: osuPath, rate }),
    });
    const fresh: LivePayload = await fetch('/api/live').then((r) => r.json());
    setLive(fresh);
  };

  const handleChangePreviewRate = async (newRate: number) => {
    setPreviewRate(newRate);
    if (live?.active_map?.osu_path && (!live.connection.connected || live.active_map.state === 'preview')) {
      await handleSelectPreview(live.active_map.osu_path, newRate);
    }
  };

  const handleRecordManualPlay = async (payload: {
    osu_path: string;
    rate: number;
    acc_pct: number;
    is_score_v2: boolean;
    date_key: string;
  }) => {
    await fetch('/api/manual-play', {
      method: 'POST',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify(payload),
    });
    await refreshAllData(year, month, selectedDate);
    setTrendRefreshKey((v) => v + 1);
  };

  const handleDeletePlay = async (id: number) => {
    await fetch('/api/play-delete', {
      method: 'POST',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify({ id }),
    });
    await refreshAllData(year, month, selectedDate);
    setTrendRefreshKey((v) => v + 1);
  };

  const handleRetagPlay = async (id: number, skillset: SkillsetKey) => {
    await fetch('/api/play-retag', {
      method: 'POST',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify({ id, skillset }),
    });
    await refreshAllData(year, month, selectedDate);
    setTrendRefreshKey((v) => v + 1);
  };

  const handleSaveSettings = async (patch: Partial<AppSettings>) => {
    const res = await fetch('/api/settings', {
      method: 'POST',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify(patch),
    }).then((r) => r.json());
    if (res.settings) {
      setSettings(res.settings);
      setTrendRefreshKey((v) => v + 1);
    }
  };

  const handleJumpToDate = (dateKey: string) => {
    const parts = dateKey.split('-').map(Number);
    if (parts.length === 3) {
      setYear(parts[0]);
      setMonth(parts[1]);
      setSelectedDate(dateKey);
    }
  };

  const isPlayingInGame = Boolean(live?.connection?.connected && live?.connection?.state === 'play');
  const overlayRunning = Boolean(live?.overlay?.running);

  const connectionLabel = useMemo(() => {
    const conn = live?.connection;
    if (!conn || !conn.connected) {
      if (conn?.phase === 'scanning') return '正在扫描 osu! 内存锚点…';
      return 'osu! 未启动 · 离线预览态';
    }
    const stMap: Record<string, string> = {
      selectPlay: '选歌中',
      play: '游玩中 (静默省流)',
      resultScreen: '结算界面',
      menu: '主菜单',
      edit: '编辑器',
    };
    const stZh = stMap[conn.state] || conn.state;
    return `osu!${conn.client || 'stable'} · ${stZh}${conn.transport === 'tosu' ? ' (tosu)' : ''}`;
  }, [live?.connection]);

  return (
    <div className={`app-shell ${isPlayingInGame ? 'gameplay-quiet' : ''}`}>
      {/* osu!lazer Blue-Pink Aurora + Floating Triangles (auto-paused during active gameplay) */}
      <div className="lazer-aurora" aria-hidden="true" />
      <div className="lazer-triangles" aria-hidden="true">
        {TRIANGLES.map((t) => (
          <div
            key={t.id}
            className="lazer-tri"
            style={{
              left: t.left,
              width: t.size,
              height: t.size,
              background: t.bg,
              animationDuration: t.duration,
              animationDelay: t.delay,
            }}
          />
        ))}
      </div>

      {/* Top osu!lazer Header */}
      <header className="lazer-topbar">
        <div className="lazer-topbar-inner">
          <div className="brand-group">
            <div className="osu-logo-disc">
              <img src="/icon.gif" alt="Mania 生涯日历" className="osu-logo-img" />
            </div>
            <div className="brand-titles">
              <h1>Mania 生涯日历</h1>
              <p>osu!mania 实时双倍速难度 · 五键型每日最佳与生涯巅峰</p>
            </div>
            <div className="conn-pill">
              <span
                className={`conn-dot ${
                  live?.connection?.connected
                    ? live.connection.transport === 'tosu'
                      ? 'tosu'
                      : 'live'
                    : ''
                }`}
              />
              {connectionLabel}
            </div>
          </div>

          <div className="topbar-stats">
            <div className="stat-capsule" title="今日 osu! 在线时长 / 谱面净打图时长">
              <Clock size={14} color="var(--lazer-pink)" />
              今日时长:{' '}
              <strong>{formatDurationZh(live?.today_stats?.online_seconds || 0)}</strong>
              <span style={{ fontSize: 11, color: 'var(--text-muted)' }}>
                (净打图 {formatDurationZh(live?.today_stats?.play_seconds || 0)})
              </span>
            </div>
            <div className="stat-capsule" title="今日累计游玩次数 (Play Count)">
              <Gamepad2 size={14} color="var(--lazer-cyan)" />
              今日 PC: <strong>{live?.today_stats?.play_count || 0}</strong>
            </div>
          </div>

          <div className="topbar-actions">
            <button
              type="button"
              className={`lazer-btn ${overlayRunning ? 'active-cyan' : 'primary'}`}
              onClick={handleToggleOverlay}
              title="开启或关闭局内置顶悬浮小窗（全局快捷键 Ctrl+Shift+O 可随时隐藏/呼出）"
            >
              {overlayRunning ? <PinOff size={14} /> : <Pin size={14} />}
              {overlayRunning ? '关闭置顶窗' : '开启置顶悬浮窗'}
            </button>

            <button type="button" className="lazer-btn" onClick={() => setImportOpen(true)}>
              <Database size={14} color="var(--lazer-cyan)" />
              导入历史成绩
            </button>

            <button type="button" className="lazer-btn" onClick={() => setDrawerOpen(true)}>
              <FolderSearch size={14} />
              选曲预览 / 录入
            </button>

            <button
              type="button"
              className={`lazer-btn update-version-btn ${updateInfo?.has_update ? 'has-update' : ''}`}
              onClick={handleOpenUpdate}
              title={
                updateInfo?.has_update
                  ? `发现新版本 v${updateInfo.latest_version}，点击查看更新详情`
                  : '点击检查当前是否为 GitHub 最新 Release 版本'
              }
            >
              {updateChecking ? (
                <Loader2 size={14} className="update-spin" />
              ) : updateInfo?.has_update ? (
                <ArrowUpCircle size={14} />
              ) : (
                <RefreshCw size={14} />
              )}
              {settings?.app_version || updateInfo?.current_version
                ? `v${settings?.app_version || updateInfo?.current_version}`
                : '检查更新'}
            </button>

            <button
              type="button"
              className="lazer-btn"
              onClick={handleToggleTheme}
              title="切换 osu!lazer 清新暗色 / 清新亮色主题"
              style={{ padding: '7px 11px' }}
            >
              {theme === 'dark' ? <Sun size={15} /> : <Moon size={15} />}
            </button>

            <button
              type="button"
              className="lazer-btn"
              onClick={() => setSettingsOpen(true)}
              title="段位算法、过段线与目录设置"
              style={{ padding: '7px 11px' }}
            >
              <Settings size={15} />
            </button>
          </div>
        </div>
      </header>

      {/* Main Content */}
      <main className="main-container">
        {/* 1. Real-Time Song Select & Dual-Rate Difficulty Hero Card */}
        <LiveBanner
          activeMap={live?.active_map || null}
          analysis={live?.analysis || null}
          loading={Boolean(live?.analysis_loading)}
          liveAcc={live?.live_acc || null}
          previewRate={previewRate}
          onChangePreviewRate={handleChangePreviewRate}
          onOpenSongDrawer={() => setDrawerOpen(true)}
        />

        {/* 2. Career Peak Hall of Fame (叠 / 切 / 技 / 乱 / 面) + 4K/6K/7K Key Mode Switcher */}
        <CareerPeaksRow
          career={career}
          keyMode={careerKeyMode}
          onChangeKeyMode={handleChangeCareerKeyMode}
          onOpenSkillRank={(sk) => setTopRankSkill(sk)}
        />

        {/* 3. Monthly Skill Calendar + Selected Day Inspector */}
        <div className="calendar-workspace">
          <CalendarPanel
            year={year}
            month={month}
            todayKey={live?.today_key || initialToday}
            selectedDate={selectedDate}
            monthData={monthData}
            onChangeYearMonth={(ny, nm) => {
              setYear(ny);
              setMonth(nm);
            }}
            onJumpToday={() => {
              const tk = live?.today_key || getLocalTodayKey();
              handleJumpToDate(tk);
            }}
            onSelectDate={(dk) => setSelectedDate(dk)}
          />

          <DayInspector
            detail={dayDetail}
            keyMode={dayKeyMode}
            onChangeKeyMode={handleChangeDayKeyMode}
            onDeletePlay={handleDeletePlay}
            onRetagPlay={handleRetagPlay}
            onOpenManualModal={() => setDrawerOpen(true)}
          />
        </div>

        {/* 4. Skillset Skill Progression Trend Chart */}
        <SkillTrendSection refreshKey={trendRefreshKey} />

        {/* Footer Attribution & Performance Notice */}
        <footer
          style={{
            display: 'flex',
            justifyContent: 'space-between',
            alignItems: 'center',
            flexWrap: 'wrap',
            gap: 8,
            fontSize: 11.5,
            color: 'var(--text-muted)',
            padding: '4px 4px 0',
          }}
        >
          <span style={{ display: 'inline-flex', alignItems: 'center', gap: 6 }}>
            <Layers2 size={13} />
            难度与键型引擎基于 LeoBlackMT/osumania_map_analyser (Mixed / Roxy / Azusa / XDC1 / Sunny / Interlude / MinaCalc)
          </span>
          <span>
            性能保护已开启：游玩过程中自动进入低频静默采样并暂停背景计算与动效，零卡顿零注入只读
          </span>
        </footer>
      </main>

      <SongDrawerModal
        open={drawerOpen}
        selectedDate={selectedDate}
        onClose={() => setDrawerOpen(false)}
        onSelectPreview={handleSelectPreview}
        onRecordManualPlay={handleRecordManualPlay}
      />

      <SettingsModal
        open={settingsOpen}
        settings={settings}
        onClose={() => setSettingsOpen(false)}
        onSave={handleSaveSettings}
      />

      <ImportModal
        open={importOpen}
        onClose={() => setImportOpen(false)}
        onImportDone={() => {
          refreshAllData(year, month, selectedDate);
          setTrendRefreshKey((v) => v + 1);
        }}
      />

      <CareerTopModal
        open={topRankSkill !== null}
        initialSkillset={topRankSkill || 'jack'}
        initialKeyMode={careerKeyMode}
        onClose={() => setTopRankSkill(null)}
        onJumpToDate={handleJumpToDate}
      />

      <UpdateModal
        open={updateOpen}
        checking={updateChecking}
        info={updateInfo}
        onRecheck={() => checkUpdate(true)}
        onClose={() => setUpdateOpen(false)}
      />
    </div>
  );
};
