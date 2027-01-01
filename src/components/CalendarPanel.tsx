import React, { useState } from 'react';
import { ChevronDown, ChevronLeft, ChevronRight, ChevronsLeft, ChevronsRight, Crown, Sparkles } from 'lucide-react';
import {
  ALL_SKILLSET_ORDER,
  CalendarDaySummary,
  CalendarMonthResponse,
  SKILLSET_ORDER,
  SKILLSET_VISUALS,
  formatDurationZh,
} from '../types';

interface CalendarPanelProps {
  year: number;
  month: number;
  todayKey: string;
  selectedDate: string;
  monthData: CalendarMonthResponse | null;
  onChangeYearMonth: (year: number, month: number) => void;
  onJumpToday: () => void;
  onSelectDate: (dateKey: string) => void;
}

const WEEKDAYS = ['周一', '周二', '周三', '周四', '周五', '周六', '周日'];
const MONTHS = ['1 月', '2 月', '3 月', '4 月', '5 月', '6 月', '7 月', '8 月', '9 月', '10 月', '11 月', '12 月'];

type PickerMode = 'day' | 'month' | 'year';

function buildMonthCells(year: number, month: number): Array<{ dateKey: string; day: number; inMonth: boolean }> {
  const firstDay = new Date(year, month - 1, 1);
  const startDow = (firstDay.getDay() + 6) % 7;
  const daysInMonth = new Date(year, month, 0).getDate();
  const prevMonthDays = new Date(year, month - 1, 0).getDate();

  const cells: Array<{ dateKey: string; day: number; inMonth: boolean }> = [];

  for (let i = startDow - 1; i >= 0; i -= 1) {
    const d = prevMonthDays - i;
    const pm = month === 1 ? 12 : month - 1;
    const py = month === 1 ? year - 1 : year;
    cells.push({
      dateKey: `${py}-${String(pm).padStart(2, '0')}-${String(d).padStart(2, '0')}`,
      day: d,
      inMonth: false,
    });
  }

  for (let d = 1; d <= daysInMonth; d += 1) {
    cells.push({
      dateKey: `${year}-${String(month).padStart(2, '0')}-${String(d).padStart(2, '0')}`,
      day: d,
      inMonth: true,
    });
  }

  while (cells.length % 7 !== 0) {
    const nextDay = cells.length - (startDow + daysInMonth) + 1;
    const nm = month === 12 ? 1 : month + 1;
    const ny = month === 12 ? year + 1 : year;
    cells.push({
      dateKey: `${ny}-${String(nm).padStart(2, '0')}-${String(nextDay).padStart(2, '0')}`,
      day: nextDay,
      inMonth: false,
    });
  }

  return cells;
}

function buildCatgirlSummary(
  targetSummary: CalendarDaySummary | undefined,
  isToday: boolean,
  targetDate: string,
  keysFilter: number | null,
  monthActiveDays: number,
): { title: string; mood: string; message: string; bestText: string; pcText: string; durText: string } {
  const dayLabel = isToday ? '今天' : targetDate;
  const totalPc = targetSummary?.total_play_count ?? targetSummary?.play_count ?? 0;
  const keyPc = targetSummary?.key_play_count ?? totalPc;
  const durSec = targetSummary?.online_seconds || targetSummary?.play_seconds || 0;
  const peakSks = targetSummary?.career_peak_skillsets || [];

  // Find strongest skillset badge on that day
  let bestSkillText = '';
  let bestNum = -999;
  for (const sk of ALL_SKILLSET_ORDER) {
    const rec = targetSummary?.best_by_skillset?.[sk];
    if (rec && rec.achieved_symbol) {
      const n = rec.achieved_numeric ?? 0;
      if (n > bestNum) {
        bestNum = n;
        const vis = SKILLSET_VISUALS[sk];
        bestSkillText = `${vis.zh}·${rec.achieved_badge || rec.achieved_symbol} (${rec.effective_acc.toFixed(2)}%)`;
      }
    }
  }

  const keyPrefix = keysFilter ? `${keysFilter}K ` : '';
  const pcText =
    keysFilter && keyPc !== totalPc ? `${keysFilter}K ${keyPc} 局 · 总 ${totalPc} PC` : `${totalPc} PC`;
  const durText = durSec > 0 ? formatDurationZh(durSec) : '暂无记录';

  if (peakSks.length > 0) {
    const peakNames = peakSks.map((sk) => SKILLSET_VISUALS[sk]?.zh || sk).join(' / ');
    return {
      title: isToday ? '本喵的今日状态播报' : `本喵的 ${targetDate} 回忆小记`,
      mood: '超神爆发喵！',
      message: `主人${dayLabel}简直太强了喵！！一举刷新了【${peakNames}】的生涯最高纪录，本喵的尾巴都要开心得摇成螺旋桨啦 (*≧▽≦)/ ~♥ ${bestSkillText ? `最强发挥是 ${bestSkillText}，` : ''}请务必多喝点水、放松一下手腕哦！`,
      bestText: bestSkillText || '刷新巅峰',
      pcText,
      durText,
    };
  }

  if (keyPc >= 20 || totalPc >= 25) {
    return {
      title: isToday ? '本喵的今日状态播报' : `本喵的 ${targetDate} 回忆小记`,
      mood: '手感火热喵✧',
      message: `主人${dayLabel}火力全开打了 ${keyPrefix}${keyPc} 局喵（当日总计 ${totalPc} PC）！${bestSkillText ? `最亮眼的是 ${bestSkillText} 呢～` : ''}这么努力打音游的主人最帅气啦，不过手指酸了要乖乖伸个懒腰休息一下喵 (=^･ω･^=)✧`,
      bestText: bestSkillText || '高强度拉练',
      pcText,
      durText,
    };
  }

  if (keyPc >= 1) {
    return {
      title: isToday ? '本喵的今日状态播报' : `本喵的 ${targetDate} 回忆小记`,
      mood: '稳步热手中～',
      message: `主人${dayLabel}打了 ${keyPrefix}${keyPc} 局喵～${bestSkillText ? `拿下了 ${bestSkillText} 的好成绩呢！` : ''}手感正在慢慢热起来，要不要趁热再推几张心仪的谱面呀？本喵会一直蹲在屏幕旁边给你加油的 (ฅ´ω\`ฅ)`,
      bestText: bestSkillText || '小试牛刀',
      pcText,
      durText,
    };
  }

  if (totalPc > 0 && keysFilter) {
    return {
      title: isToday ? '本喵的今日状态播报' : `本喵的 ${targetDate} 回忆小记`,
      mood: '换键数玩耍中',
      message: `主人${dayLabel}虽然没打 ${keysFilter}K，但打了其他键数共 ${totalPc} PC 喵～想看详细战绩可以切到右上角「全部键数」或者对应键数看看哦 ヽ(✿ﾟ▽ﾟ)ノ`,
      bestText: '其他键数活跃',
      pcText,
      durText,
    };
  }

  return {
    title: isToday ? '本喵的今日状态播报' : `本喵的 ${targetDate} 回忆小记`,
    mood: isToday ? '等你开打喵～' : '摸鱼休息日',
    message: isToday
      ? `主人今天还没有打音游喵～键盘都在桌上悄悄想你啦！本月已经活跃了 ${monthActiveDays} 天，快打开 osu! 热热手，哪怕打两首当日常签到本喵也很开心哦 (｡･ω･｡)ﾉ♡`
      : `主人 ${targetDate} 这一天好好休息了喵～适当摸鱼养精蓄锐也是变强的秘诀，偶尔给手指放个假也不错呢 (´-ω-´)zzZ`,
    bestText: '暂无定级',
    pcText,
    durText,
  };
}

export const CalendarPanel: React.FC<CalendarPanelProps> = ({
  year,
  month,
  todayKey,
  selectedDate,
  monthData,
  onChangeYearMonth,
  onJumpToday,
  onSelectDate,
}) => {
  const [pickerMode, setPickerMode] = useState<PickerMode>('day');
  const [yearPageStart, setYearPageStart] = useState<number>(() => Math.floor(year / 12) * 12);

  const cells = buildMonthCells(year, month);
  const daysMap = monthData?.days || {};
  const todayYear = Number(todayKey.slice(0, 4)) || new Date().getFullYear();
  const todayMonth = Number(todayKey.slice(5, 7)) || new Date().getMonth() + 1;
  const monthActiveDays = Object.values(daysMap).filter(
    (d) => (d.total_play_count ?? d.play_count ?? 0) > 0 || (d.online_seconds || 0) >= 60,
  ).length;
  const focusDate = daysMap[selectedDate] || selectedDate.startsWith(`${year}-${String(month).padStart(2, '0')}-`)
    ? selectedDate
    : todayKey;
  const catgirlNote = buildCatgirlSummary(
    daysMap[focusDate],
    focusDate === todayKey,
    focusDate,
    monthData?.keys_filter ?? null,
    monthActiveDays,
  );

  const handleStepBack = () => {
    if (pickerMode === 'year') {
      setYearPageStart(yearPageStart - 12);
    } else if (pickerMode === 'month') {
      onChangeYearMonth(year - 1, month);
    } else {
      if (month === 1) onChangeYearMonth(year - 1, 12);
      else onChangeYearMonth(year, month - 1);
    }
  };

  const handleStepForward = () => {
    if (pickerMode === 'year') {
      setYearPageStart(yearPageStart + 12);
    } else if (pickerMode === 'month') {
      onChangeYearMonth(year + 1, month);
    } else {
      if (month === 12) onChangeYearMonth(year + 1, 1);
      else onChangeYearMonth(year, month + 1);
    }
  };

  const handleHeaderClick = () => {
    if (pickerMode === 'day') {
      setPickerMode('month');
    } else if (pickerMode === 'month') {
      setYearPageStart(Math.floor(year / 12) * 12);
      setPickerMode('year');
    } else {
      setPickerMode('day');
    }
  };

  return (
    <div className="panel-card calendar-panel-card">
      <div className="cal-toolbar">
        <div className="section-title-group">
          <div className="section-accent-bar" />
          <h2>每日键型状态日历</h2>
        </div>

        <div className="cal-month-nav">
          {pickerMode === 'day' && (
            <button
              type="button"
              className="lazer-btn"
              onClick={() => onChangeYearMonth(year - 1, month)}
              style={{ padding: '6px 8px' }}
              title="上一年"
            >
              <ChevronsLeft size={15} />
            </button>
          )}
          <button
            type="button"
            className="lazer-btn"
            onClick={handleStepBack}
            style={{ padding: '6px 9px' }}
            title={pickerMode === 'year' ? '前 12 年' : pickerMode === 'month' ? '上一年' : '上一月'}
          >
            <ChevronLeft size={15} />
          </button>

          <button
            type="button"
            className="cal-title-btn"
            onClick={handleHeaderClick}
            title="点击快速切换 月份 / 年份 视图"
          >
            {pickerMode === 'day' && `${year} 年 ${month} 月`}
            {pickerMode === 'month' && `${year} 年`}
            {pickerMode === 'year' && `${yearPageStart} – ${yearPageStart + 11}`}
            <ChevronDown size={14} style={{ opacity: 0.7 }} />
          </button>

          <button
            type="button"
            className="lazer-btn"
            onClick={handleStepForward}
            style={{ padding: '6px 9px' }}
            title={pickerMode === 'year' ? '后 12 年' : pickerMode === 'month' ? '下一年' : '下一月'}
          >
            <ChevronRight size={15} />
          </button>
          {pickerMode === 'day' && (
            <button
              type="button"
              className="lazer-btn"
              onClick={() => onChangeYearMonth(year + 1, month)}
              style={{ padding: '6px 8px' }}
              title="下一年"
            >
              <ChevronsRight size={15} />
            </button>
          )}

          <button
            type="button"
            className="lazer-btn"
            onClick={() => {
              setPickerMode('day');
              onJumpToday();
            }}
            style={{ fontSize: 12 }}
          >
            今天
          </button>
        </div>
      </div>

      {/* Year Picker Grid (12-year jump) */}
      {pickerMode === 'year' && (
        <div className="cal-picker-grid">
          {Array.from({ length: 12 }, (_, idx) => yearPageStart + idx).map((y) => (
            <button
              key={y}
              type="button"
              className={`cal-picker-item ${y === year ? 'active' : ''} ${y === todayYear ? 'current' : ''}`}
              onClick={() => {
                onChangeYearMonth(y, month);
                setPickerMode('month');
              }}
            >
              <strong>{y}</strong>
              <span>{y === todayYear ? '今年' : '选择月份'}</span>
            </button>
          ))}
        </div>
      )}

      {/* Month Picker Grid (12-month jump) */}
      {pickerMode === 'month' && (
        <div className="cal-picker-grid">
          {MONTHS.map((label, idx) => {
            const mNum = idx + 1;
            const isCur = year === todayYear && mNum === todayMonth;
            return (
              <button
                key={mNum}
                type="button"
                className={`cal-picker-item ${mNum === month ? 'active' : ''} ${isCur ? 'current' : ''}`}
                onClick={() => {
                  onChangeYearMonth(year, mNum);
                  setPickerMode('day');
                }}
              >
                <strong>{label}</strong>
                <span>{isCur ? '本月' : `${year}.${String(mNum).padStart(2, '0')}`}</span>
              </button>
            );
          })}
        </div>
      )}

      {/* Day Grid */}
      {pickerMode === 'day' && (
        <>
          <div className="cal-weekdays">
            {WEEKDAYS.map((w) => (
              <div key={w}>{w}</div>
            ))}
          </div>

          <div className="cal-grid">
            {cells.map((c) => {
              const summary = daysMap[c.dateKey];
              const isToday = c.dateKey === todayKey;
              const isSelected = c.dateKey === selectedDate;
              const hasPeak = (summary?.career_peak_skillsets?.length || 0) > 0;
              const keysFilter = monthData?.keys_filter ?? null;
              const totalPc = summary?.total_play_count ?? summary?.play_count ?? 0;
              const keyPc = summary?.key_play_count ?? summary?.play_count ?? 0;
              const durSec = summary?.online_seconds || summary?.play_seconds || 0;

              return (
                <div
                  key={c.dateKey}
                  className={`cal-cell ${!c.inMonth ? 'outside' : ''} ${isToday ? 'today' : ''} ${
                    isSelected ? 'selected' : ''
                  }`}
                  onClick={() => c.inMonth && onSelectDate(c.dateKey)}
                >
                  <div className="cal-cell-top">
                    <span style={{ color: isToday ? 'var(--lazer-cyan)' : undefined }}>
                      {c.day}
                      {isToday ? ' · 今' : ''}
                    </span>
                    {hasPeak && (
                      <span className="peak-crown" title="这一天刷新了生涯最高水平！">
                        <Crown size={13} />
                      </span>
                    )}
                  </div>

                  <div className="cal-cell-badges">
                    {summary &&
                      SKILLSET_ORDER.map((sk) => {
                        const rec = summary.best_by_skillset?.[sk];
                        if (!rec || !rec.achieved_symbol) return null;
                        const vis = SKILLSET_VISUALS[sk];
                        return (
                          <span
                            key={sk}
                            className="mini-skill-chip"
                            style={{
                              background: vis.softBg,
                              borderColor: `${vis.color}4a`,
                              color: vis.color,
                            }}
                            title={`${vis.zh}最佳: ${rec.achieved_full_badge} (${rec.effective_acc.toFixed(2)}%)`}
                          >
                            {vis.zh} {rec.achieved_symbol}
                          </span>
                        );
                      })}
                  </div>

                  <div className="cal-cell-foot">
                    <span>{durSec > 0 ? formatDurationZh(durSec, true) : ''}</span>
                    <span
                      title={
                        keysFilter
                          ? `${keysFilter}K 实际游玩 ${keyPc} 局 · 当日总 PC ${totalPc}`
                          : `当日总 PC ${totalPc}`
                      }
                    >
                      {keysFilter
                        ? totalPc > 0 || keyPc > 0
                          ? keyPc === totalPc
                            ? `${keyPc} PC`
                            : `${keysFilter}K ${keyPc} · 总${totalPc}`
                          : ''
                        : totalPc > 0
                          ? `${totalPc} PC`
                          : ''}
                    </span>
                  </div>
                </div>
              );
            })}
          </div>

          {/* Catgirl Daily Status Summary Card (vertically centered in remaining space) */}
          <div className="catgirl-summary-slot">
            <div className="catgirl-summary-card">
              <div className="catgirl-summary-head">
                <div className="catgirl-title-wrap">
                  <span className="catgirl-avatar" aria-hidden="true">ฅ</span>
                  <strong>{catgirlNote.title}</strong>
                  <span className="catgirl-mood-pill">
                    <Sparkles size={11} />
                    {catgirlNote.mood}
                  </span>
                </div>
                <span className="catgirl-month-tag">本月已活跃 {monthActiveDays} 天</span>
              </div>

              <p className="catgirl-summary-text">{catgirlNote.message}</p>

              <div className="catgirl-summary-metrics">
                <span className="pill-tag">状态日期 · {focusDate}</span>
                <span className="pill-tag" style={{ color: 'var(--lazer-cyan)' }}>
                  游玩 · {catgirlNote.pcText}
                </span>
                <span className="pill-tag">时长 · {catgirlNote.durText}</span>
                <span className="pill-tag" style={{ color: 'var(--lazer-pink)' }}>
                  最佳 · {catgirlNote.bestText}
                </span>
              </div>
            </div>
          </div>
        </>
      )}
    </div>
  );
};
