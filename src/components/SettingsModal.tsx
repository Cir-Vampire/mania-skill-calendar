import React, { useEffect, useState } from 'react';
import { Save, X } from 'lucide-react';
import { AppSettings } from '../types';

interface SettingsModalProps {
  open: boolean;
  settings: AppSettings | null;
  onClose: () => void;
  onSave: (patch: Partial<AppSettings>) => Promise<void>;
}

const ALGORITHMS = ['Mixed', 'Roxy', 'Azusa', 'XDC1', 'Sunny', 'Daniel', 'Polaris', 'Companella', 'Proj7k'];

export const SettingsModal: React.FC<SettingsModalProps> = ({ open, settings, onClose, onSave }) => {
  const [form, setForm] = useState<Partial<AppSettings>>({});
  const [saving, setSaving] = useState(false);

  useEffect(() => {
    if (open && settings) {
      setForm({ ...settings });
    }
  }, [open, settings]);

  if (!open || !settings) return null;

  const disc = settings.discovered_dirs || {};

  return (
    <div className="modal-backdrop" onClick={onClose}>
      <div className="modal-panel" onClick={(e) => e.stopPropagation()}>
        <div className="section-header-row">
          <div className="section-title-group">
            <div className="section-accent-bar" />
            <h2>段位算法、分数阈值与目录设置</h2>
          </div>
          <button type="button" className="lazer-btn" onClick={onClose} style={{ padding: '5px 10px' }}>
            <X size={15} />
          </button>
        </div>

        <div className="form-grid">
          <div className="form-field">
            <label>MMA 难度估计算法（推荐 Mixed 自动路由最优）</label>
            <select
              className="lazer-select"
              value={form.estimator_algorithm || 'Mixed'}
              onChange={(e) => setForm({ ...form, estimator_algorithm: e.target.value })}
            >
              {ALGORITHMS.map((a) => (
                <option key={a} value={a} style={{ background: '#1c2033', color: '#fff' }}>
                  {a}
                </option>
              ))}
            </select>
          </div>

          <div className="form-field">
            <label>常规键型（叠/切/技/乱）ScoreV1 过段线 (%)</label>
            <input
              className="lazer-input"
              type="number"
              step={0.1}
              min={80}
              max={100}
              value={form.rc_pass_acc ?? 96.0}
              onChange={(e) => setForm({ ...form, rc_pass_acc: Number(e.target.value) })}
            />
          </div>

          <div className="form-field">
            <label>面条键型（LN）ScoreV2 过段线 (%)</label>
            <input
              className="lazer-input"
              type="number"
              step={0.1}
              min={80}
              max={100}
              value={form.ln_pass_acc ?? 97.0}
              onChange={(e) => setForm({ ...form, ln_pass_acc: Number(e.target.value) })}
            />
          </div>

          <div className="form-field">
            <label>未达过段线时的准度折算窗口 (%)</label>
            <input
              className="lazer-input"
              type="number"
              step={0.5}
              min={0}
              max={10}
              value={form.interp_window_pct ?? 4.0}
              onChange={(e) => setForm({ ...form, interp_window_pct: Number(e.target.value) })}
            />
          </div>

          <div className="form-field">
            <label>每低 1% 准度向下折算的段位数值 (1.0 = 1大段)</label>
            <input
              className="lazer-input"
              type="number"
              step={0.05}
              min={0.1}
              max={1.0}
              value={form.interp_slope_per_pct ?? 0.35}
              onChange={(e) => setForm({ ...form, interp_slope_per_pct: Number(e.target.value) })}
            />
          </div>

          <div className="form-field">
            <label>tosu 兼容端点（若运行 tosu 则优先零开销复用）</label>
            <input
              className="lazer-input"
              value={form.tosu_endpoint || '127.0.0.1:24050'}
              onChange={(e) => setForm({ ...form, tosu_endpoint: e.target.value })}
            />
          </div>
        </div>

        <div className="form-field" style={{ marginTop: 12 }}>
          <label>
            自定义 osu!stable Songs 歌曲目录（留空则自动识别；当前已探测:{' '}
            {disc.stable_songs_dir || '未检测到 osu!stable 目录'}）
          </label>
          <input
            className="lazer-input"
            placeholder="例如 D:\Games\osu!\Songs （留空自动读取）"
            value={form.custom_songs_dir || ''}
            onChange={(e) => setForm({ ...form, custom_songs_dir: e.target.value })}
          />
        </div>

        <div className="form-field" style={{ marginTop: 12 }}>
          <label>
            自定义 osu!lazer 数据 files 目录（留空则自动识别；当前已探测:{' '}
            {disc.lazer_files_dir || '未检测到 osu!lazer 目录'}）
          </label>
          <input
            className="lazer-input"
            placeholder="例如 C:\Users\你的用户名\AppData\Roaming\osu\files （留空自动读取）"
            value={form.custom_lazer_files_dir || ''}
            onChange={(e) => setForm({ ...form, custom_lazer_files_dir: e.target.value })}
          />
        </div>

        <div style={{ marginTop: 14, display: 'flex', flexDirection: 'column', gap: 8 }}>
          <label style={{ display: 'inline-flex', alignItems: 'center', gap: 8, fontSize: 12.5, cursor: 'pointer' }}>
            <input
              type="checkbox"
              checked={form.ln_dual_track_rc !== false}
              onChange={(e) => setForm({ ...form, ln_dual_track_rc: e.target.checked })}
            />
            LN 谱面双轨计分：同时按常规难度（V1 ≥ 96%，含准度折算）计入对应常规键型巅峰与日历（不重复记 PC）
          </label>

          <label style={{ display: 'inline-flex', alignItems: 'center', gap: 8, fontSize: 12.5, cursor: 'pointer' }}>
            <input
              type="checkbox"
              checked={Boolean(form.strict_ln_sv2)}
              onChange={(e) => setForm({ ...form, strict_ln_sv2: e.target.checked })}
            />
            严格校验：osu!stable 下游玩面条（LN）必须开启 ScoreV2 Mod 才计入段位（关闭时自动用 305 权重换算 V2 准度）
          </label>

          <label style={{ display: 'inline-flex', alignItems: 'center', gap: 8, fontSize: 12.5, cursor: 'pointer' }}>
            <input
              type="checkbox"
              checked={form.prefer_tosu !== false}
              onChange={(e) => setForm({ ...form, prefer_tosu: e.target.checked })}
            />
            若检测到本机已启动 tosu (24050)，优先复用 tosu 数据源以进一步节省内存读取开销
          </label>
        </div>

        <div style={{ display: 'flex', justifyContent: 'flex-end', gap: 10, marginTop: 18 }}>
          <button type="button" className="lazer-btn" onClick={onClose}>
            取消
          </button>
          <button
            type="button"
            className="lazer-btn primary"
            disabled={saving}
            onClick={async () => {
              setSaving(true);
              try {
                await onSave(form);
                onClose();
              } finally {
                setSaving(false);
              }
            }}
          >
            <Save size={14} /> 保存并应用
          </button>
        </div>
      </div>
    </div>
  );
};
