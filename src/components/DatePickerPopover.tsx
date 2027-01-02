import React, { useEffect, useMemo, useRef, useState } from 'react';
import { CalendarDays, ChevronLeft, ChevronRight } from 'lucide-react';

interface DatePickerPopoverProps {
  value: string;
  minDate?: string;
  maxDate?: string;
  onChange: (dateKey: string) => void;
  align?: 'left' | 'right';
  alignOffset?: number;
  disabled?: boolean;
  ariaLabel?: string;
  title?: string;
}

const DAY_MS = 86_400_000;
const WEEKDAYS = ['一', '二', '三', '四', '五', '六', '日'];
const FALLBACK_MIN = '1900-01-01';
const FALLBACK_MAX = '2999-12-31';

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

function todayKey(): string {
  const now = new Date();
  return `${now.getFullYear()}-${pad2(now.getMonth() + 1)}-${pad2(now.getDate())}`;
}

function daysInMonth(year: number, month: number): number {
  return new Date(Date.UTC(year, month, 0)).getUTCDate();
}

function clampKey(key: string, minKey: string, maxKey: string): string {
  if (key < minKey) return minKey;
  if (key > maxKey) return maxKey;
  return key;
}

function buildCells(year: number, month: number): Array<{ key: string; day: number; inMonth: boolean }> {
  const firstDow = (new Date(Date.UTC(year, month - 1, 1)).getUTCDay() + 6) % 7;
  const dim = daysInMonth(year, month);
  const cells: Array<{ key: string; day: number; inMonth: boolean }> = [];
  for (let i = firstDow - 1; i >= 0; i -= 1) {
    const ts = Date.UTC(year, month - 1, 1) - (i + 1) * DAY_MS;
    const d = new Date(ts);
    cells.push({
      key: dateKeyFromTs(ts),
      day: d.getUTCDate(),
      inMonth: false,
    });
  }
  for (let d = 1; d <= dim; d += 1) {
    cells.push({ key: `${year}-${pad2(month)}-${pad2(d)}`, day: d, inMonth: true });
  }
  let next = 1;
  while (cells.length % 7 !== 0) {
    const ts = Date.UTC(year, month, next);
    cells.push({ key: dateKeyFromTs(ts), day: next, inMonth: false });
    next += 1;
  }
  return cells;
}

export const DatePickerPopover: React.FC<DatePickerPopoverProps> = ({
  value,
  minDate,
  maxDate,
  onChange,
  align = 'left',
  alignOffset = 0,
  disabled = false,
  ariaLabel = '选择日期',
  title = '点击选择日期（支持键盘方向键与数字输入）',
}) => {
  const minKey = minDate || FALLBACK_MIN;
  const maxKey = maxDate || FALLBACK_MAX;
  const minYear = Number(minKey.slice(0, 4)) || 1900;
  const maxYear = Number(maxKey.slice(0, 4)) || 2999;

  const [open, setOpen] = useState(false);
  const [viewYear, setViewYear] = useState(2026);
  const [viewMonth, setViewMonth] = useState(1);
  const [cursorKey, setCursorKey] = useState('2026-01-01');
  const [yearText, setYearText] = useState('2026');
  const [monthText, setMonthText] = useState('01');
  const [dayText, setDayText] = useState('01');
  const rootRef = useRef<HTMLDivElement | null>(null);
  const panelRef = useRef<HTMLDivElement | null>(null);

  const displayValue = value || '';

  const syncFromKey = (key: string) => {
    const parts = key.split('-');
    const y = Number(parts[0]) || 2026;
    const m = Number(parts[1]) || 1;
    const d = Number(parts[2]) || 1;
    setCursorKey(key);
    setViewYear(y);
    setViewMonth(m);
    setYearText(String(y));
    setMonthText(pad2(m));
    setDayText(pad2(d));
  };

  const openPicker = () => {
    if (disabled) return;
    const base = clampKey(value || todayKey(), minKey, maxKey);
    syncFromKey(base);
    setOpen(true);
  };

  useEffect(() => {
    if (!open) return;
    const focusTimer = window.setTimeout(() => panelRef.current?.focus(), 0);
    const onDocMouseDown = (ev: MouseEvent) => {
      if (rootRef.current && !rootRef.current.contains(ev.target as Node)) {
        setOpen(false);
      }
    };
    const onDocKeyDown = (ev: KeyboardEvent) => {
      if (ev.key === 'Escape') setOpen(false);
    };
    document.addEventListener('mousedown', onDocMouseDown);
    document.addEventListener('keydown', onDocKeyDown);
    return () => {
      window.clearTimeout(focusTimer);
      document.removeEventListener('mousedown', onDocMouseDown);
      document.removeEventListener('keydown', onDocKeyDown);
    };
  }, [open]);

  const cells = useMemo(() => buildCells(viewYear, viewMonth), [viewYear, viewMonth]);
  const today = todayKey();

  const keyFromTexts = (yT: string, mT: string, dT: string): string | null => {
    const y = Number(yT);
    const m = Number(mT);
    const d = Number(dT);
    if (!Number.isInteger(y) || !Number.isInteger(m) || !Number.isInteger(d)) return null;
    if (y < minYear || y > maxYear) return null;
    if (m < 1 || m > 12) return null;
    if (d < 1 || d > daysInMonth(y, m)) return null;
    return `${y}-${pad2(m)}-${pad2(d)}`;
  };

  const applyTexts = (yT: string, mT: string, dT: string): string | null => {
    const raw = keyFromTexts(yT, mT, dT);
    if (!raw) return null;
    const key = clampKey(raw, minKey, maxKey);
    const parts = key.split('-');
    setCursorKey(key);
    setViewYear(Number(parts[0]));
    setViewMonth(Number(parts[1]));
    return key;
  };

  const currentCandidateKey = (): string => {
    const raw = keyFromTexts(yearText, monthText, dayText);
    return raw ? clampKey(raw, minKey, maxKey) : cursorKey;
  };

  const commit = (key?: string) => {
    const target = clampKey(key || cursorKey, minKey, maxKey);
    onChange(target);
    setOpen(false);
  };

  const moveByDays = (delta: number) => {
    const ts = parseDateKey(cursorKey) ?? parseDateKey(today) ?? 0;
    syncFromKey(clampKey(dateKeyFromTs(ts + delta * DAY_MS), minKey, maxKey));
  };

  const moveByMonths = (delta: number) => {
    const base = currentCandidateKey();
    const parts = base.split('-').map(Number);
    let y = parts[0];
    let m = parts[1] + delta;
    while (m < 1) {
      m += 12;
      y -= 1;
    }
    while (m > 12) {
      m -= 12;
      y += 1;
    }
    const d = Math.min(parts[2], daysInMonth(y, m));
    const cand = `${y}-${pad2(m)}-${pad2(d)}`;
    syncFromKey(clampKey(cand, minKey, maxKey));
  };

  const stepField = (field: 'year' | 'month' | 'day', delta: number) => {
    const base = currentCandidateKey();
    const parts = base.split('-').map(Number);
    let y = parts[0];
    let m = parts[1];
    let d = parts[2];
    if (field === 'year') {
      y = Math.min(maxYear, Math.max(minYear, y + delta));
      d = Math.min(d, daysInMonth(y, m));
    } else if (field === 'month') {
      m += delta;
      while (m < 1) {
        m += 12;
        y -= 1;
      }
      while (m > 12) {
        m -= 12;
        y += 1;
      }
      if (y < minYear || y > maxYear) return;
      d = Math.min(d, daysInMonth(y, m));
    } else {
      const ts = Date.UTC(y, m - 1, d) + delta * DAY_MS;
      syncFromKey(clampKey(dateKeyFromTs(ts), minKey, maxKey));
      return;
    }
    syncFromKey(clampKey(`${y}-${pad2(m)}-${pad2(d)}`, minKey, maxKey));
  };

  const handleFieldChange = (field: 'year' | 'month' | 'day', raw: string) => {
    const clean = raw.replace(/[^\d]/g, '').slice(0, field === 'year' ? 4 : 2);
    const nt = {
      year: field === 'year' ? clean : yearText,
      month: field === 'month' ? clean : monthText,
      day: field === 'day' ? clean : dayText,
    };
    if (field === 'year') setYearText(clean);
    else if (field === 'month') setMonthText(clean);
    else setDayText(clean);
    applyTexts(nt.year, nt.month, nt.day);
  };

  const handleFieldBlur = () => {
    syncFromKey(cursorKey);
  };

  const handleFieldKeyDown = (
    field: 'year' | 'month' | 'day',
    e: React.KeyboardEvent<HTMLInputElement>,
  ) => {
    if (e.key === 'ArrowUp') {
      e.preventDefault();
      e.stopPropagation();
      stepField(field, 1);
    } else if (e.key === 'ArrowDown') {
      e.preventDefault();
      e.stopPropagation();
      stepField(field, -1);
    } else if (e.key === 'Enter') {
      e.preventDefault();
      e.stopPropagation();
      const raw = keyFromTexts(yearText, monthText, dayText);
      if (raw) {
        const key = clampKey(raw, minKey, maxKey);
        onChange(key);
        setOpen(false);
      } else {
        syncFromKey(cursorKey);
      }
    } else if (e.key === 'Escape') {
      e.preventDefault();
      e.stopPropagation();
      setOpen(false);
    }
  };

  const handlePanelKeyDown = (e: React.KeyboardEvent<HTMLDivElement>) => {
    const target = e.target as HTMLElement;
    if (target.tagName === 'INPUT') return;
    if (e.key === 'ArrowLeft') {
      e.preventDefault();
      moveByDays(-1);
    } else if (e.key === 'ArrowRight') {
      e.preventDefault();
      moveByDays(1);
    } else if (e.key === 'ArrowUp') {
      e.preventDefault();
      moveByDays(-7);
    } else if (e.key === 'ArrowDown') {
      e.preventDefault();
      moveByDays(7);
    } else if (e.key === 'PageUp') {
      e.preventDefault();
      moveByMonths(-1);
    } else if (e.key === 'PageDown') {
      e.preventDefault();
      moveByMonths(1);
    } else if (e.key === 'Enter' && target.tagName !== 'BUTTON') {
      e.preventDefault();
      commit(currentCandidateKey());
    } else if (e.key === 'Escape') {
      e.preventDefault();
      setOpen(false);
    }
  };

  return (
    <div className="dp-root" ref={rootRef}>
      <button
        type="button"
        className={`dp-trigger ${open ? 'open' : ''}`}
        onClick={() => (open ? setOpen(false) : openPicker())}
        disabled={disabled}
        aria-label={ariaLabel}
        aria-expanded={open}
        title={title}
      >
        <CalendarDays size={13} />
        <span>{displayValue || '选择日期'}</span>
      </button>

      {open && (
        <div
          ref={panelRef}
          className={`dp-popover ${align === 'right' ? 'align-right' : ''}`}
          style={alignOffset ? { marginLeft: `${alignOffset}px` } : undefined}
          tabIndex={-1}
          role="dialog"
          aria-label={ariaLabel}
          onKeyDown={handlePanelKeyDown}
        >
          <div className="dp-head">
            <button
              type="button"
              className="dp-nav-btn"
              tabIndex={-1}
              onClick={() => moveByMonths(-1)}
              title="上一月 (PageUp)"
            >
              <ChevronLeft size={15} />
            </button>
            <div className="dp-fields">
              <label className="dp-field">
                <input
                  type="text"
                  inputMode="numeric"
                  aria-label="年份"
                  value={yearText}
                  maxLength={4}
                  onChange={(e) => handleFieldChange('year', e.target.value)}
                  onBlur={handleFieldBlur}
                  onKeyDown={(e) => handleFieldKeyDown('year', e)}
                  onFocus={(e) => e.currentTarget.select()}
                />
                <span>年</span>
              </label>
              <label className="dp-field">
                <input
                  type="text"
                  inputMode="numeric"
                  aria-label="月份"
                  value={monthText}
                  maxLength={2}
                  onChange={(e) => handleFieldChange('month', e.target.value)}
                  onBlur={handleFieldBlur}
                  onKeyDown={(e) => handleFieldKeyDown('month', e)}
                  onFocus={(e) => e.currentTarget.select()}
                />
                <span>月</span>
              </label>
              <label className="dp-field">
                <input
                  type="text"
                  inputMode="numeric"
                  aria-label="日期"
                  value={dayText}
                  maxLength={2}
                  onChange={(e) => handleFieldChange('day', e.target.value)}
                  onBlur={handleFieldBlur}
                  onKeyDown={(e) => handleFieldKeyDown('day', e)}
                  onFocus={(e) => e.currentTarget.select()}
                />
                <span>日</span>
              </label>
            </div>
            <button
              type="button"
              className="dp-nav-btn"
              tabIndex={-1}
              onClick={() => moveByMonths(1)}
              title="下一月 (PageDown)"
            >
              <ChevronRight size={15} />
            </button>
          </div>

          <div className="dp-weekdays">
            {WEEKDAYS.map((w) => (
              <span key={w}>{w}</span>
            ))}
          </div>

          <div className="dp-grid">
            {cells.map((c) => {
              const isSelected = c.key === cursorKey;
              const isToday = c.key === today;
              const outOfRange = c.key < minKey || c.key > maxKey;
              return (
                <button
                  key={c.key}
                  type="button"
                  tabIndex={-1}
                  disabled={outOfRange}
                  className={`dp-day ${c.inMonth ? '' : 'outside'} ${isSelected ? 'selected' : ''} ${
                    isToday ? 'today' : ''
                  } ${outOfRange ? 'disabled' : ''}`}
                  onClick={() => commit(c.key)}
                  title={c.key}
                >
                  {c.day}
                </button>
              );
            })}
          </div>

          <div className="dp-foot">
            <span className="dp-hint">↑↓←→ 日期 · PgUp/PgDn 月份 · 可输入数字</span>
            <button
              type="button"
              className="dp-quick-btn"
              tabIndex={-1}
              onClick={() => commit(clampKey(today, minKey, maxKey))}
            >
              今天
            </button>
          </div>
        </div>
      )}
    </div>
  );
};
