using System;
using System.Collections.Generic;
using System.Diagnostics;
using System.IO;
using System.Net.Http;
using System.Runtime.InteropServices;
using System.Text;
using System.Threading.Tasks;
using System.Web.Script.Serialization;
using System.Windows;
using System.Windows.Controls;
using System.Windows.Input;
using System.Windows.Interop;
using System.Windows.Media;
using System.Windows.Media.Animation;
using System.Windows.Media.Effects;
using System.Windows.Media.Imaging;
using System.Windows.Shapes;
using System.Windows.Threading;

namespace ManiaSkillOverlay
{
    public class OverlayWindow : Window
    {
        private const int GWL_EXSTYLE = -20;
        private const int WS_EX_TRANSPARENT = 0x00000020;
        private const int WS_EX_LAYERED = 0x00080000;
        private const int WS_EX_TOOLWINDOW = 0x00000080;
        private const int WM_HOTKEY = 0x0312;

        private const uint MOD_CONTROL = 0x0002;
        private const uint MOD_SHIFT = 0x0004;
        private const int HOTKEY_ID_TOGGLE_VIS = 9101;   // Ctrl+Shift+O
        private const int HOTKEY_ID_CLICK_THRU = 9102;   // Ctrl+Shift+C
        private const int HOTKEY_ID_TOPMOST = 9103;      // Ctrl+Shift+T

        [DllImport("user32.dll")]
        private static extern int GetWindowLong(IntPtr hwnd, int index);

        [DllImport("user32.dll")]
        private static extern int SetWindowLong(IntPtr hwnd, int index, int newStyle);

        [DllImport("user32.dll")]
        private static extern bool RegisterHotKey(IntPtr hWnd, int id, uint fsModifiers, uint vk);

        [DllImport("user32.dll")]
        private static extern bool UnregisterHotKey(IntPtr hWnd, int id);

        [DllImport("user32.dll")]
        private static extern short GetAsyncKeyState(int vKey);

        private readonly string _baseUrl;
        private readonly string _posFile;
        private readonly HttpClient _http;
        private readonly JavaScriptSerializer _json;
        private readonly DispatcherTimer _timer;
        private readonly DispatcherTimer _keyTimer;

        private bool _isClickThrough = false;
        private bool _isOverlayVisible = true;
        private bool _polling = false;

        // UI Elements
        private Border _cardBorder;
        private Ellipse _statusDot;
        private TextBlock _statusText;
        private Border _skillPill;
        private TextBlock _skillPillText;
        private Button _btnThru;
        private Button _btnCal;
        private Button _btnClose;

        private TextBlock _songTitle;
        private TextBlock _songMeta;

        private Border _primaryBox;
        private TextBlock _curRateLabel;
        private TextBlock _curBadgeText;
        private TextBlock _curTierText;
        private TextBlock _curStarText;
        private TextBlock _curSubDiffText;

        private TextBlock _secHeaderLabel;
        private TextBlock _baseBadgeText;
        private TextBlock _baseSubDiffText;
        private TextBlock _baseDetailText;
        private TextBlock _liveAccText;

        private TextBlock _todayTimeText;
        private TextBlock _todayPcText;
        private Dictionary<string, Border> _todaySkillBoxes = new Dictionary<string, Border>();
        private Dictionary<string, TextBlock> _todaySkillTexts = new Dictionary<string, TextBlock>();

        // Collapsible containers for Song-Select vs Gameplay Focus Mode
        private Grid _midGrid;
        private Border _footBorder;

        // Auto-expanding Sunny Difficulty Density Curve (hidden in idle/silent state)
        private Border _curveBorder;
        private TextBlock _curveHeaderLeft;
        private TextBlock _curveHeaderRight;
        private Canvas _curveCanvas;
        private Polygon _curveArea;
        private Polyline _curveLine;
        private Line _curveCursor;
        private string _lastCurveSig = "";

        // Gameplay Focus Mode HUD (Per-Finger ACC + Live KPS / Result Summary)
        private Border _playHudBorder;
        private Border _resultTagPill;
        private TextBlock _kpsValueText;
        private Border _kpsPeakPill;
        private TextBlock _kpsPeakText;
        private TextBlock _playV1Text;
        private TextBlock _playV2Text;
        private TextBlock _leftHandText;
        private TextBlock _rightHandText;
        private System.Windows.Controls.Primitives.UniformGrid _laneGrid;
        private int _builtLaneCount = 0;
        private Border[] _laneBoxes = new Border[0];
        private TextBlock[] _laneAccTexts = new TextBlock[0];
        private Border[] _laneMissPills = new Border[0];
        private TextBlock[] _laneMissTexts = new TextBlock[0];

        // 120Hz zero-latency local key-press highlight & KPS tracker (active ONLY during play)
        private bool _inPlayMode = false;
        private int[] _activeVks = new int[] { 0x44, 0x46, 0x4A, 0x4B }; // default 4K D F J K
        private bool[] _prevKeyDown = new bool[10];
        private double[] _keyGlowLevel = new double[10];
        private readonly Queue<long> _localKpsTicks = new Queue<long>();
        private int _localPeakKps = 0;
        private int _backendKps = 0;
        private int _backendPeakKps = 0;
        private int _backendPressedMask = 0;
        private readonly Dictionary<FrameworkElement, bool> _animTargetVisible = new Dictionary<FrameworkElement, bool>();
        private readonly Dictionary<string, int[]> _keybindsByMode = new Dictionary<string, int[]>();

        public OverlayWindow(string baseUrl)
        {
            _baseUrl = baseUrl.TrimEnd('/');
            _posFile = System.IO.Path.Combine(AppDomain.CurrentDomain.BaseDirectory, "overlay_pos.json");
            _http = new HttpClient { Timeout = TimeSpan.FromMilliseconds(900) };
            _json = new JavaScriptSerializer { MaxJsonLength = 4 * 1024 * 1024 };

            Title = "Mania 生涯日历 · 置顶悬浮窗";
            Width = 414;
            SizeToContent = SizeToContent.Height;
            WindowStyle = WindowStyle.None;
            AllowsTransparency = true;
            Background = Brushes.Transparent;
            Topmost = true;
            ResizeMode = ResizeMode.NoResize;
            ShowInTaskbar = false;

            TryLoadWindowIcon();
            LoadSavedPosition();
            BuildUi();

            MouseLeftButtonDown += (s, e) =>
            {
                if (!_isClickThrough && e.ButtonState == MouseButtonState.Pressed)
                {
                    try { DragMove(); SavePosition(); } catch { }
                }
            };

            SourceInitialized += OnSourceInitialized;
            Closed += OnWindowClosed;

            _timer = new DispatcherTimer { Interval = TimeSpan.FromMilliseconds(450) };
            _timer.Tick += async (s, e) => await PollLiveAsync();
            _timer.Start();

            // 120Hz (~8ms) ultra-low-latency key highlight & KPS timer (started ONLY in play mode)
            _keyTimer = new DispatcherTimer(DispatcherPriority.Render) { Interval = TimeSpan.FromMilliseconds(8) };
            _keyTimer.Tick += OnFastKeyTick;

            var _ = PollLiveAsync();
        }

        private void AnimateSection(FrameworkElement el, bool show, int durationMs = 210)
        {
            if (el == null) return;
            bool prev;
            if (_animTargetVisible.TryGetValue(el, out prev) && prev == show)
            {
                return;
            }
            _animTargetVisible[el] = show;

            var st = el.LayoutTransform as ScaleTransform;
            if (st == null)
            {
                st = new ScaleTransform(1.0, show ? 0.0 : 1.0);
                el.LayoutTransform = st;
            }

            var ease = new CubicEase { EasingMode = EasingMode.EaseOut };
            if (show)
            {
                el.Visibility = Visibility.Visible;
                var scaleAnim = new DoubleAnimation(st.ScaleY, 1.0, TimeSpan.FromMilliseconds(durationMs)) { EasingFunction = ease };
                var opAnim = new DoubleAnimation(el.Opacity, 1.0, TimeSpan.FromMilliseconds(durationMs)) { EasingFunction = ease };
                st.BeginAnimation(ScaleTransform.ScaleYProperty, scaleAnim);
                el.BeginAnimation(OpacityProperty, opAnim);
            }
            else
            {
                if (el.Visibility != Visibility.Visible)
                {
                    st.ScaleY = 0.0;
                    el.Opacity = 0.0;
                    return;
                }
                int hideMs = Math.Max(120, durationMs - 50);
                var scaleAnim = new DoubleAnimation(st.ScaleY, 0.0, TimeSpan.FromMilliseconds(hideMs)) { EasingFunction = ease };
                var opAnim = new DoubleAnimation(el.Opacity, 0.0, TimeSpan.FromMilliseconds(hideMs)) { EasingFunction = ease };
                scaleAnim.Completed += (s, e) =>
                {
                    bool curTarget;
                    if (_animTargetVisible.TryGetValue(el, out curTarget) && !curTarget)
                    {
                        el.Visibility = Visibility.Collapsed;
                    }
                };
                st.BeginAnimation(ScaleTransform.ScaleYProperty, scaleAnim);
                el.BeginAnimation(OpacityProperty, opAnim);
            }
        }

        private void ResetFastKeyTracker()
        {
            _localKpsTicks.Clear();
            _localPeakKps = 0;
            _backendKps = 0;
            _backendPeakKps = 0;
            _backendPressedMask = 0;
            for (int i = 0; i < _prevKeyDown.Length; i++)
            {
                _prevKeyDown[i] = false;
                _keyGlowLevel[i] = 0.0;
            }
        }

        private void OnFastKeyTick(object sender, EventArgs e)
        {
            if (!_inPlayMode || _laneBoxes.Length == 0) return;

            long now = Stopwatch.GetTimestamp();
            long oneSecTicks = Stopwatch.Frequency;
            int n = Math.Min(_laneBoxes.Length, _activeVks.Length);

            for (int i = 0; i < n; i++)
            {
                int vk = _activeVks[i];
                bool localDown = vk > 0 && (GetAsyncKeyState(vk) & 0x8000) != 0;
                bool memDown = (_backendPressedMask & (1 << i)) != 0;
                bool down = localDown || memDown;
                if (localDown && !_prevKeyDown[i])
                {
                    _localKpsTicks.Enqueue(now);
                }
                _prevKeyDown[i] = localDown;

                if (down)
                {
                    _keyGlowLevel[i] = 1.0;
                }
                else if (_keyGlowLevel[i] > 0.0)
                {
                    // Smooth ~65ms release decay so fast taps feel crisp & tactile like MML
                    _keyGlowLevel[i] = Math.Max(0.0, _keyGlowLevel[i] - 0.14);
                }

                double g = _keyGlowLevel[i];
                if (g > 0.01)
                {
                    byte bgR = (byte)(26 + (int)(229 * g * 0.45));
                    byte bgG = (byte)(32 + (int)(70 * g * 0.45));
                    byte bgB = (byte)(54 + (int)(116 * g * 0.45));
                    byte bdA = (byte)(28 + (int)(210 * g));
                    _laneBoxes[i].Background = new SolidColorBrush(Color.FromArgb(228, bgR, bgG, bgB));
                    _laneBoxes[i].BorderBrush = new SolidColorBrush(Color.FromArgb(bdA, 86, 204, 255));
                }
                else
                {
                    int half = _laneBoxes.Length / 2;
                    string accentHex = (_laneBoxes.Length % 2 == 1 && i == half)
                        ? "#B490FF"
                        : (i < half ? "#FF66AA" : "#56CCFF");
                    _laneBoxes[i].Background = new LinearGradientBrush(
                        Color.FromArgb(220, 30, 36, 62),
                        Color.FromArgb(225, 21, 25, 45),
                        90.0);
                    _laneBoxes[i].BorderBrush = HexBrush(accentHex, 70);
                }
            }

            while (_localKpsTicks.Count > 0 && (now - _localKpsTicks.Peek()) > oneSecTicks)
            {
                _localKpsTicks.Dequeue();
            }
            int kps = Math.Max(_localKpsTicks.Count, _backendKps);
            if (kps > _localPeakKps) _localPeakKps = kps;
            int peak = Math.Max(_localPeakKps, _backendPeakKps);
            _kpsValueText.Text = string.Format("{0} KPS", kps);
            _kpsPeakText.Text = string.Format("峰值 {0}", peak);
        }

        private void TryLoadWindowIcon()
        {
            try
            {
                string ico = System.IO.Path.Combine(AppDomain.CurrentDomain.BaseDirectory, "app.ico");
                if (File.Exists(ico))
                {
                    Icon = BitmapFrame.Create(new Uri(ico, UriKind.Absolute));
                }
            }
            catch { }
        }

        private static SolidColorBrush HexBrush(string hex, byte alpha = 255)
        {
            Color c = (Color)ColorConverter.ConvertFromString(hex);
            c.A = alpha;
            var b = new SolidColorBrush(c);
            b.Freeze();
            return b;
        }

        private void BuildUi()
        {
            var fontFamily = new FontFamily("Segoe UI, Microsoft YaHei UI");

            _cardBorder = new Border
            {
                Margin = new Thickness(10),
                CornerRadius = new CornerRadius(16),
                Background = new LinearGradientBrush(
                    Color.FromArgb(244, 18, 22, 40),
                    Color.FromArgb(246, 13, 15, 29),
                    35.0),
                BorderBrush = new LinearGradientBrush(
                    Color.FromArgb(185, 255, 102, 170),
                    Color.FromArgb(185, 86, 204, 255),
                    20.0),
                BorderThickness = new Thickness(1.25),
                Padding = new Thickness(14, 11, 14, 12),
                Effect = new DropShadowEffect
                {
                    Color = Colors.Black,
                    BlurRadius = 16,
                    ShadowDepth = 4,
                    Opacity = 0.55
                }
            };

            var root = new StackPanel();

            // 1. Top Header Bar (Minimalist osu!lazer: neutral + pink accent)
            var topGrid = new Grid();
            topGrid.ColumnDefinitions.Add(new ColumnDefinition { Width = new GridLength(1, GridUnitType.Star) });
            topGrid.ColumnDefinitions.Add(new ColumnDefinition { Width = GridLength.Auto });

            var statusStack = new StackPanel { Orientation = Orientation.Horizontal, VerticalAlignment = VerticalAlignment.Center };
            _statusDot = new Ellipse
            {
                Width = 8,
                Height = 8,
                Fill = HexBrush("#7D8597"),
                Margin = new Thickness(0, 0, 6, 0),
                VerticalAlignment = VerticalAlignment.Center
            };
            _statusText = new TextBlock
            {
                Text = "等待 osu! 启动…",
                Foreground = HexBrush("#B8C0D8"),
                FontFamily = fontFamily,
                FontSize = 11.5,
                FontWeight = FontWeights.SemiBold,
                VerticalAlignment = VerticalAlignment.Center
            };
            _skillPill = new Border
            {
                CornerRadius = new CornerRadius(8),
                Background = HexBrush("#FF66AA", 34),
                BorderBrush = HexBrush("#FF66AA", 105),
                BorderThickness = new Thickness(1),
                Padding = new Thickness(7, 1.5, 7, 1.5),
                Margin = new Thickness(8, 0, 0, 0),
                VerticalAlignment = VerticalAlignment.Center
            };
            _skillPillText = new TextBlock
            {
                Text = "待机",
                Foreground = HexBrush("#FF7EB6"),
                FontFamily = fontFamily,
                FontSize = 10.5,
                FontWeight = FontWeights.Bold
            };
            _skillPill.Child = _skillPillText;

            statusStack.Children.Add(_statusDot);
            statusStack.Children.Add(_statusText);
            statusStack.Children.Add(_skillPill);
            Grid.SetColumn(statusStack, 0);

            var btnStack = new StackPanel { Orientation = Orientation.Horizontal, VerticalAlignment = VerticalAlignment.Center };
            _btnThru = MakeHeaderButton("穿透", "Ctrl+Shift+C 切换鼠标点击穿透");
            _btnThru.Click += (s, e) => ToggleClickThrough();
            _btnCal = MakeHeaderButton("日历", "打开主生涯日历窗口");
            _btnCal.Click += async (s, e) =>
            {
                try { await _http.GetAsync(_baseUrl + "/api/open-main"); } catch { }
            };
            _btnClose = MakeHeaderButton("✕", "关闭置顶悬浮窗 (Ctrl+Shift+O 可隐藏)");
            _btnClose.Click += async (s, e) => await CloseOverlayCleanlyAsync();

            btnStack.Children.Add(_btnThru);
            btnStack.Children.Add(_btnCal);
            btnStack.Children.Add(_btnClose);
            Grid.SetColumn(btnStack, 1);

            topGrid.Children.Add(statusStack);
            topGrid.Children.Add(btnStack);
            root.Children.Add(topGrid);

            // 2. Song Title & Version
            _songTitle = new TextBlock
            {
                Text = "在 osu! 中选择任意 Mania 谱面即可实时分析",
                Foreground = Brushes.White,
                FontFamily = fontFamily,
                FontSize = 13.5,
                FontWeight = FontWeights.Bold,
                TextTrimming = TextTrimming.CharacterEllipsis,
                Margin = new Thickness(0, 8, 0, 2)
            };
            _songMeta = new TextBlock
            {
                Text = "Ctrl+Shift+O 隐藏/呼出 · Ctrl+Shift+C 点击穿透",
                Foreground = HexBrush("#8E97B4"),
                FontFamily = fontFamily,
                FontSize = 11,
                TextTrimming = TextTrimming.CharacterEllipsis,
                Margin = new Thickness(0, 0, 0, 9)
            };
            root.Children.Add(_songTitle);
            root.Children.Add(_songMeta);

            // 3. Dual-Rate Difficulty Panel (Auto-fit Viewbox so 7K Azimuth/Stellium never clips!)
            _midGrid = new Grid { Margin = new Thickness(0, 0, 0, 9) };
            var midGrid = _midGrid;
            midGrid.ColumnDefinitions.Add(new ColumnDefinition { Width = new GridLength(1.22, GridUnitType.Star) });
            midGrid.ColumnDefinitions.Add(new ColumnDefinition { Width = new GridLength(8) });
            midGrid.ColumnDefinitions.Add(new ColumnDefinition { Width = new GridLength(1.0, GridUnitType.Star) });

            _primaryBox = new Border
            {
                CornerRadius = new CornerRadius(12),
                Background = new LinearGradientBrush(
                    Color.FromArgb(220, 44, 26, 54),
                    Color.FromArgb(220, 24, 34, 58),
                    25.0),
                BorderBrush = new LinearGradientBrush(
                    Color.FromArgb(150, 255, 102, 170),
                    Color.FromArgb(140, 86, 204, 255),
                    15.0),
                BorderThickness = new Thickness(1.15),
                Padding = new Thickness(10, 7, 10, 8)
            };
            var pStack = new StackPanel();
            var pTop = new DockPanel();
            _curRateLabel = new TextBlock
            {
                Text = "当前 1.00x",
                Foreground = HexBrush("#A3ADC8"),
                FontFamily = fontFamily,
                FontSize = 10.5,
                FontWeight = FontWeights.SemiBold
            };
            _curStarText = new TextBlock
            {
                Text = "— ★",
                Foreground = HexBrush("#FF7EB6"),
                FontFamily = fontFamily,
                FontSize = 11,
                FontWeight = FontWeights.Bold,
                HorizontalAlignment = HorizontalAlignment.Right
            };
            DockPanel.SetDock(_curStarText, Dock.Right);
            pTop.Children.Add(_curStarText);
            pTop.Children.Add(_curRateLabel);

            var badgeRow = new StackPanel { Orientation = Orientation.Horizontal };
            _curBadgeText = new TextBlock
            {
                Text = "—",
                Foreground = Brushes.White,
                FontFamily = fontFamily,
                FontSize = 19,
                FontWeight = FontWeights.ExtraBold,
                VerticalAlignment = VerticalAlignment.Bottom
            };
            _curTierText = new TextBlock
            {
                Text = "",
                Foreground = HexBrush("#FF7EB6"),
                FontFamily = fontFamily,
                FontSize = 10.5,
                FontWeight = FontWeights.Bold,
                Margin = new Thickness(6, 0, 0, 2),
                VerticalAlignment = VerticalAlignment.Bottom
            };
            badgeRow.Children.Add(_curBadgeText);
            badgeRow.Children.Add(_curTierText);

            var curViewbox = new Viewbox
            {
                Stretch = Stretch.Uniform,
                StretchDirection = StretchDirection.DownOnly,
                HorizontalAlignment = HorizontalAlignment.Left,
                Margin = new Thickness(0, 3, 0, 0),
                Child = badgeRow
            };

            _curSubDiffText = new TextBlock
            {
                Text = "",
                Foreground = HexBrush("#66CCFF"),
                FontFamily = fontFamily,
                FontSize = 10.5,
                FontWeight = FontWeights.SemiBold,
                Margin = new Thickness(0, 3, 0, 0),
                Visibility = Visibility.Collapsed
            };

            pStack.Children.Add(pTop);
            pStack.Children.Add(curViewbox);
            pStack.Children.Add(_curSubDiffText);
            _primaryBox.Child = pStack;
            Grid.SetColumn(_primaryBox, 0);

            var secBox = new Border
            {
                CornerRadius = new CornerRadius(12),
                Background = HexBrush("#1B1F30", 195),
                BorderBrush = HexBrush("#FFFFFF", 24),
                BorderThickness = new Thickness(1),
                Padding = new Thickness(10, 7, 10, 8)
            };
            var sStack = new StackPanel();
            _secHeaderLabel = new TextBlock
            {
                Text = "原速 1.00x",
                Foreground = HexBrush("#8E97B4"),
                FontFamily = fontFamily,
                FontSize = 10.5,
                FontWeight = FontWeights.SemiBold
            };
            _baseBadgeText = new TextBlock
            {
                Text = "—",
                Foreground = HexBrush("#E8ECF8"),
                FontFamily = fontFamily,
                FontSize = 13.5,
                FontWeight = FontWeights.Bold
            };
            var baseViewbox = new Viewbox
            {
                Stretch = Stretch.Uniform,
                StretchDirection = StretchDirection.DownOnly,
                HorizontalAlignment = HorizontalAlignment.Left,
                Margin = new Thickness(0, 3, 0, 1),
                Child = _baseBadgeText
            };
            _baseSubDiffText = new TextBlock
            {
                Text = "",
                Foreground = HexBrush("#66CCFF"),
                FontFamily = fontFamily,
                FontSize = 10,
                FontWeight = FontWeights.SemiBold,
                Visibility = Visibility.Collapsed
            };
            _baseDetailText = new TextBlock
            {
                Text = "等待选图",
                Foreground = HexBrush("#8E97B4"),
                FontFamily = fontFamily,
                FontSize = 10.5,
                TextTrimming = TextTrimming.CharacterEllipsis
            };
            _liveAccText = new TextBlock
            {
                Text = "",
                Foreground = HexBrush("#66CCFF"),
                FontFamily = fontFamily,
                FontSize = 10.5,
                FontWeight = FontWeights.Bold,
                Visibility = Visibility.Collapsed
            };
            sStack.Children.Add(_secHeaderLabel);
            sStack.Children.Add(baseViewbox);
            sStack.Children.Add(_baseSubDiffText);
            sStack.Children.Add(_baseDetailText);
            sStack.Children.Add(_liveAccText);
            secBox.Child = sStack;
            Grid.SetColumn(secBox, 2);

            midGrid.Children.Add(_primaryBox);
            midGrid.Children.Add(secBox);
            root.Children.Add(midGrid);

            // 4. Today's Play Time, PC & Restrained 5-Skillset Strip
            _footBorder = new Border
            {
                CornerRadius = new CornerRadius(10),
                Background = HexBrush("#10131F", 215),
                BorderBrush = HexBrush("#FFFFFF", 20),
                BorderThickness = new Thickness(1),
                Padding = new Thickness(9, 6, 9, 7)
            };
            var footBorder = _footBorder;
            var footStack = new StackPanel();

            var statRow = new DockPanel { Margin = new Thickness(0, 0, 0, 5) };
            _todayPcText = new TextBlock
            {
                Text = "今日 PC 0",
                Foreground = HexBrush("#66CCFF"),
                FontFamily = fontFamily,
                FontSize = 10.5,
                FontWeight = FontWeights.Bold,
                HorizontalAlignment = HorizontalAlignment.Right
            };
            DockPanel.SetDock(_todayPcText, Dock.Right);
            _todayTimeText = new TextBlock
            {
                Text = "今日时长 0m",
                Foreground = HexBrush("#B8C0D8"),
                FontFamily = fontFamily,
                FontSize = 10.5,
                FontWeight = FontWeights.SemiBold
            };
            statRow.Children.Add(_todayPcText);
            statRow.Children.Add(_todayTimeText);
            footStack.Children.Add(statRow);

            var skillGrid = new System.Windows.Controls.Primitives.UniformGrid { Columns = 5 };
            string[,] defs = new string[,]
            {
                { "jack", "叠" },
                { "chord", "切" },
                { "tech", "技" },
                { "stream", "乱" },
                { "ln", "面" }
            };
            for (int i = 0; i < 5; i++)
            {
                string sk = defs[i, 0];
                string zh = defs[i, 1];
                var pill = new Border
                {
                    CornerRadius = new CornerRadius(6),
                    Background = HexBrush("#1A1E2E", 175),
                    BorderBrush = HexBrush("#FFFFFF", 22),
                    BorderThickness = new Thickness(1),
                    Margin = new Thickness(i == 0 ? 0 : 2, 0, i == 4 ? 0 : 2, 0),
                    Padding = new Thickness(3, 2.5, 3, 2.5)
                };
                var tb = new TextBlock
                {
                    Text = zh + " —",
                    Foreground = HexBrush("#7C849E"),
                    FontFamily = fontFamily,
                    FontSize = 10,
                    FontWeight = FontWeights.Bold,
                    HorizontalAlignment = HorizontalAlignment.Center
                };
                var vb = new Viewbox
                {
                    Stretch = Stretch.Uniform,
                    StretchDirection = StretchDirection.DownOnly,
                    Child = tb
                };
                pill.Child = vb;
                _todaySkillBoxes[sk] = pill;
                _todaySkillTexts[sk] = tb;
                skillGrid.Children.Add(pill);
            }
            footStack.Children.Add(skillGrid);
            footBorder.Child = footStack;
            root.Children.Add(footBorder);

            // 5. Gameplay & Result Focus HUD: osu!lazer Blue-Pink Glass Redesign
            _playHudBorder = new Border
            {
                Visibility = Visibility.Collapsed,
                CornerRadius = new CornerRadius(13),
                Background = new LinearGradientBrush(
                    Color.FromArgb(236, 28, 33, 60),
                    Color.FromArgb(238, 17, 20, 38),
                    35.0),
                BorderBrush = new LinearGradientBrush(
                    Color.FromArgb(180, 255, 102, 170),
                    Color.FromArgb(180, 86, 204, 255),
                    15.0),
                BorderThickness = new Thickness(1.2),
                Padding = new Thickness(11, 9, 11, 10),
                Margin = new Thickness(0, 8, 0, 0)
            };
            var hudStack = new StackPanel();

            var kpsRow = new DockPanel { Margin = new Thickness(0, 0, 0, 9) };

            // Left Zone: Mode / Live KPS + Peak KPS Capsule
            var kpsLeft = new StackPanel { Orientation = Orientation.Horizontal, VerticalAlignment = VerticalAlignment.Center };
            _resultTagPill = new Border
            {
                Visibility = Visibility.Collapsed,
                CornerRadius = new CornerRadius(9),
                Background = new LinearGradientBrush(
                    Color.FromRgb(255, 102, 170),
                    Color.FromRgb(86, 204, 255),
                    12.0),
                Padding = new Thickness(9, 3.5, 9, 3.5),
                Margin = new Thickness(0, 0, 7, 0),
                VerticalAlignment = VerticalAlignment.Center
            };
            _resultTagPill.Child = new TextBlock
            {
                Text = "本局结算",
                Foreground = Brushes.White,
                FontFamily = fontFamily,
                FontSize = 11.5,
                FontWeight = FontWeights.ExtraBold
            };
            _kpsValueText = new TextBlock
            {
                Text = "0 KPS",
                Foreground = HexBrush("#56CCFF"),
                FontFamily = fontFamily,
                FontSize = 17,
                FontWeight = FontWeights.ExtraBold,
                VerticalAlignment = VerticalAlignment.Center,
                Margin = new Thickness(0, 0, 7, 0)
            };
            _kpsPeakPill = new Border
            {
                CornerRadius = new CornerRadius(8),
                Background = HexBrush("#56CCFF", 26),
                BorderBrush = HexBrush("#56CCFF", 90),
                BorderThickness = new Thickness(1),
                Padding = new Thickness(7, 2.5, 7, 2.5),
                VerticalAlignment = VerticalAlignment.Center
            };
            _kpsPeakText = new TextBlock
            {
                Text = "峰值 0",
                Foreground = HexBrush("#A8E4FF"),
                FontFamily = fontFamily,
                FontSize = 10.5,
                FontWeight = FontWeights.Bold
            };
            _kpsPeakPill.Child = _kpsPeakText;

            kpsLeft.Children.Add(_resultTagPill);
            kpsLeft.Children.Add(_kpsValueText);
            kpsLeft.Children.Add(_kpsPeakPill);

            // Right Zone: Two-Tone V1/V2 + Left/Right Hand Micro-Pills
            var accRight = new StackPanel { HorizontalAlignment = HorizontalAlignment.Right };
            var vRow = new StackPanel { Orientation = Orientation.Horizontal, HorizontalAlignment = HorizontalAlignment.Right, Margin = new Thickness(0, 0, 0, 4) };
            _playV1Text = new TextBlock
            {
                Text = "V1 100.00%",
                Foreground = HexBrush("#FFFFFF"),
                FontFamily = fontFamily,
                FontSize = 11.5,
                FontWeight = FontWeights.ExtraBold
            };
            var vSep = new TextBlock
            {
                Text = " · ",
                Foreground = HexBrush("#6E7899"),
                FontFamily = fontFamily,
                FontSize = 11
            };
            _playV2Text = new TextBlock
            {
                Text = "V2 100.00%",
                Foreground = HexBrush("#66CCFF"),
                FontFamily = fontFamily,
                FontSize = 11.5,
                FontWeight = FontWeights.Bold
            };
            vRow.Children.Add(_playV1Text);
            vRow.Children.Add(vSep);
            vRow.Children.Add(_playV2Text);

            var handRow = new StackPanel { Orientation = Orientation.Horizontal, HorizontalAlignment = HorizontalAlignment.Right };
            var leftPill = new Border
            {
                CornerRadius = new CornerRadius(6),
                Background = HexBrush("#FF66AA", 26),
                BorderBrush = HexBrush("#FF66AA", 85),
                BorderThickness = new Thickness(1),
                Padding = new Thickness(6, 1.5, 6, 1.5),
                Margin = new Thickness(0, 0, 5, 0)
            };
            _leftHandText = new TextBlock
            {
                Text = "左手 —",
                Foreground = HexBrush("#FF9EC8"),
                FontFamily = fontFamily,
                FontSize = 9.5,
                FontWeight = FontWeights.Bold
            };
            leftPill.Child = _leftHandText;

            var rightPill = new Border
            {
                CornerRadius = new CornerRadius(6),
                Background = HexBrush("#56CCFF", 24),
                BorderBrush = HexBrush("#56CCFF", 85),
                BorderThickness = new Thickness(1),
                Padding = new Thickness(6, 1.5, 6, 1.5)
            };
            _rightHandText = new TextBlock
            {
                Text = "右手 —",
                Foreground = HexBrush("#9CE0FF"),
                FontFamily = fontFamily,
                FontSize = 9.5,
                FontWeight = FontWeights.Bold
            };
            rightPill.Child = _rightHandText;

            handRow.Children.Add(leftPill);
            handRow.Children.Add(rightPill);
            accRight.Children.Add(vRow);
            accRight.Children.Add(handRow);

            DockPanel.SetDock(accRight, Dock.Right);
            kpsRow.Children.Add(accRight);
            kpsRow.Children.Add(kpsLeft);
            hudStack.Children.Add(kpsRow);

            _laneGrid = new System.Windows.Controls.Primitives.UniformGrid { Columns = 4 };
            hudStack.Children.Add(_laneGrid);
            _playHudBorder.Child = hudStack;
            root.Children.Add(_playHudBorder);
            EnsureLaneBoxes(4);

            // 6. Auto-Expanding Sunny Difficulty Density Curve (hidden in idle/silent state)
            _curveBorder = new Border
            {
                Visibility = Visibility.Collapsed,
                CornerRadius = new CornerRadius(11),
                Background = HexBrush("#101424", 225),
                BorderBrush = HexBrush("#FFFFFF", 24),
                BorderThickness = new Thickness(1),
                Padding = new Thickness(9, 6, 9, 7),
                Margin = new Thickness(0, 8, 0, 0)
            };
            var curveStack = new StackPanel();
            var curveHead = new DockPanel { Margin = new Thickness(0, 0, 0, 4) };
            _curveHeaderRight = new TextBlock
            {
                Text = "",
                Foreground = HexBrush("#8E97B4"),
                FontFamily = fontFamily,
                FontSize = 10,
                FontWeight = FontWeights.SemiBold,
                HorizontalAlignment = HorizontalAlignment.Right
            };
            DockPanel.SetDock(_curveHeaderRight, Dock.Right);
            _curveHeaderLeft = new TextBlock
            {
                Text = "Sunny 难度密度分布",
                Foreground = HexBrush("#B8C0D8"),
                FontFamily = fontFamily,
                FontSize = 10,
                FontWeight = FontWeights.Bold
            };
            curveHead.Children.Add(_curveHeaderRight);
            curveHead.Children.Add(_curveHeaderLeft);
            curveStack.Children.Add(curveHead);

            _curveCanvas = new Canvas
            {
                Width = 346,
                Height = 56,
                ClipToBounds = true
            };
            _curveArea = new Polygon
            {
                Fill = new LinearGradientBrush(
                    Color.FromArgb(110, 255, 102, 170),
                    Color.FromArgb(14, 86, 204, 255),
                    90.0)
            };
            _curveLine = new Polyline
            {
                Stroke = new LinearGradientBrush(
                    Color.FromRgb(255, 102, 170),
                    Color.FromRgb(86, 204, 255),
                    0.0),
                StrokeThickness = 1.9,
                StrokeLineJoin = PenLineJoin.Round
            };
            _curveCursor = new Line
            {
                X1 = 0,
                X2 = 0,
                Y1 = 0,
                Y2 = 56,
                Stroke = HexBrush("#FFFFFF", 220),
                StrokeThickness = 1.6,
                Visibility = Visibility.Collapsed
            };
            _curveCanvas.Children.Add(_curveArea);
            _curveCanvas.Children.Add(_curveLine);
            _curveCanvas.Children.Add(_curveCursor);
            curveStack.Children.Add(_curveCanvas);
            _curveBorder.Child = curveStack;
            root.Children.Add(_curveBorder);

            _cardBorder.Child = root;
            Content = _cardBorder;
        }

        private static string GetFingerLabel(int col, int totalKeys)
        {
            if (totalKeys == 4)
            {
                string[] n4 = { "L1", "L2", "R1", "R2" };
                return col < 4 ? n4[col] : (col + 1).ToString();
            }
            if (totalKeys == 6)
            {
                string[] n6 = { "L1", "L2", "L3", "R1", "R2", "R3" };
                return col < 6 ? n6[col] : (col + 1).ToString();
            }
            if (totalKeys == 7)
            {
                string[] n7 = { "L1", "L2", "L3", "S", "R1", "R2", "R3" };
                return col < 7 ? n7[col] : (col + 1).ToString();
            }
            return (col + 1).ToString();
        }

        private void EnsureLaneBoxes(int keys)
        {
            int k = Math.Max(1, Math.Min(10, keys));
            if (_builtLaneCount == k) return;
            _builtLaneCount = k;
            _laneGrid.Children.Clear();
            _laneGrid.Columns = k;
            _laneBoxes = new Border[k];
            _laneAccTexts = new TextBlock[k];
            _laneMissPills = new Border[k];
            _laneMissTexts = new TextBlock[k];
            var fontFamily = new FontFamily("Segoe UI, Microsoft YaHei UI");
            int half = k / 2;

            for (int i = 0; i < k; i++)
            {
                // Left hand = rose pink, center thumb (7K S) = violet, right hand = sky cyan
                string accentHex = (k % 2 == 1 && i == half)
                    ? "#B490FF"
                    : (i < half ? "#FF66AA" : "#56CCFF");

                var box = new Border
                {
                    CornerRadius = new CornerRadius(9),
                    Background = new LinearGradientBrush(
                        Color.FromArgb(220, 30, 36, 62),
                        Color.FromArgb(225, 21, 25, 45),
                        90.0),
                    BorderBrush = HexBrush(accentHex, 70),
                    BorderThickness = new Thickness(1),
                    Margin = new Thickness(i == 0 ? 0 : 2.5, 0, i == k - 1 ? 0 : 2.5, 0),
                    Padding = new Thickness(3, 0, 3, 5),
                    ClipToBounds = true
                };
                var sp = new StackPanel();
                var topAccent = new Border
                {
                    Height = 2.5,
                    Background = HexBrush(accentHex, 200),
                    CornerRadius = new CornerRadius(2),
                    Margin = new Thickness(6, 0, 6, 4)
                };
                var lbl = new TextBlock
                {
                    Text = GetFingerLabel(i, k),
                    Foreground = HexBrush(accentHex, 225),
                    FontFamily = fontFamily,
                    FontSize = 9.5,
                    FontWeight = FontWeights.Bold,
                    HorizontalAlignment = HorizontalAlignment.Center
                };
                var accTb = new TextBlock
                {
                    Text = "100%",
                    Foreground = HexBrush("#56CCFF"),
                    FontFamily = fontFamily,
                    FontSize = k >= 7 ? 11 : 13.5,
                    FontWeight = FontWeights.ExtraBold,
                    HorizontalAlignment = HorizontalAlignment.Center,
                    Margin = new Thickness(0, 2, 0, 2)
                };
                var accVb = new Viewbox
                {
                    Stretch = Stretch.Uniform,
                    StretchDirection = StretchDirection.DownOnly,
                    Child = accTb
                };
                var missPill = new Border
                {
                    CornerRadius = new CornerRadius(6),
                    Background = HexBrush("#FFFFFF", 12),
                    Padding = new Thickness(6, 0.5, 6, 0.5),
                    HorizontalAlignment = HorizontalAlignment.Center
                };
                var missTb = new TextBlock
                {
                    Text = "0m",
                    Foreground = HexBrush("#7E87A3"),
                    FontFamily = fontFamily,
                    FontSize = 9.5,
                    FontWeight = FontWeights.Bold,
                    HorizontalAlignment = HorizontalAlignment.Center
                };
                missPill.Child = missTb;

                sp.Children.Add(topAccent);
                sp.Children.Add(lbl);
                sp.Children.Add(accVb);
                sp.Children.Add(missPill);
                box.Child = sp;

                _laneBoxes[i] = box;
                _laneAccTexts[i] = accTb;
                _laneMissPills[i] = missPill;
                _laneMissTexts[i] = missTb;
                _laneGrid.Children.Add(box);
            }
        }

        private void UpdateCurve(object graphObj, double rate, int totalNotes, bool showCursor, double progress)
        {
            var arr = graphObj as System.Collections.ArrayList;
            if (arr == null)
            {
                var objArr = graphObj as object[];
                if (objArr != null) arr = new System.Collections.ArrayList(objArr);
            }
            if (arr == null || arr.Count < 2)
            {
                AnimateSection(_curveBorder, false, 180);
                return;
            }

            AnimateSection(_curveBorder, true, 220);
            int n = arr.Count;
            double maxV = 4.0;
            double[] vals = new double[n];
            for (int i = 0; i < n; i++)
            {
                double v = 0;
                try { v = Convert.ToDouble(arr[i]); } catch { v = 0; }
                if (double.IsNaN(v) || double.IsInfinity(v) || v < 0) v = 0;
                vals[i] = v;
                if (v > maxV) maxV = v;
            }

            string sig = string.Format("{0}|{1:0.00}|{2:0.00}|{3}", n, maxV, rate, totalNotes);
            if (_lastCurveSig != sig)
            {
                _lastCurveSig = sig;
                _curveHeaderLeft.Text = string.Format("Sunny 难度密度分布 ({0:0.00}x)", rate);
                _curveHeaderRight.Text = string.Format("峰值 {0:0.00} ★ · {1} Notes", maxV, totalNotes);

                double w = _curveCanvas.Width;
                double h = _curveCanvas.Height;
                double padTop = 4;
                double padBot = 3;
                double plotH = h - padTop - padBot;
                double scaleMax = maxV * 1.06;

                var linePts = new PointCollection(n);
                var areaPts = new PointCollection(n + 2);
                for (int i = 0; i < n; i++)
                {
                    double x = (i / (double)(n - 1)) * w;
                    double norm = Math.Max(0.0, Math.Min(1.0, vals[i] / scaleMax));
                    double y = padTop + plotH - norm * plotH;
                    var pt = new Point(x, y);
                    linePts.Add(pt);
                    areaPts.Add(pt);
                }
                areaPts.Add(new Point(w, h - padBot));
                areaPts.Add(new Point(0, h - padBot));

                _curveLine.Points = linePts;
                _curveArea.Points = areaPts;
            }

            if (showCursor)
            {
                double cx = Math.Max(0.0, Math.Min(1.0, progress)) * _curveCanvas.Width;
                _curveCursor.X1 = cx;
                _curveCursor.X2 = cx;
                _curveCursor.Visibility = Visibility.Visible;
            }
            else
            {
                _curveCursor.Visibility = Visibility.Collapsed;
            }
        }

        private static SolidColorBrush AccColorBrush(double acc)
        {
            if (acc >= 99.0) return HexBrush("#56CCFF");
            if (acc >= 97.0) return HexBrush("#3CE0B8");
            if (acc >= 95.0) return HexBrush("#F5BE5B");
            return HexBrush("#FF66AA");
        }

        private Button MakeHeaderButton(string text, string tooltip)
        {
            var btn = new Button
            {
                Content = text,
                ToolTip = tooltip,
                Cursor = Cursors.Hand,
                Foreground = HexBrush("#D6DCF0"),
                Background = HexBrush("#FFFFFF", 20),
                BorderBrush = HexBrush("#FFFFFF", 30),
                BorderThickness = new Thickness(1),
                FontSize = 10,
                FontWeight = FontWeights.SemiBold,
                Padding = new Thickness(6, 2, 6, 2),
                Margin = new Thickness(4, 0, 0, 0)
            };
            var template = new ControlTemplate(typeof(Button));
            var borderFactory = new FrameworkElementFactory(typeof(Border));
            borderFactory.SetValue(Border.CornerRadiusProperty, new CornerRadius(6));
            borderFactory.SetBinding(Border.BackgroundProperty, new System.Windows.Data.Binding("Background") { RelativeSource = System.Windows.Data.RelativeSource.TemplatedParent });
            borderFactory.SetBinding(Border.BorderBrushProperty, new System.Windows.Data.Binding("BorderBrush") { RelativeSource = System.Windows.Data.RelativeSource.TemplatedParent });
            borderFactory.SetBinding(Border.BorderThicknessProperty, new System.Windows.Data.Binding("BorderThickness") { RelativeSource = System.Windows.Data.RelativeSource.TemplatedParent });
            borderFactory.SetBinding(Border.PaddingProperty, new System.Windows.Data.Binding("Padding") { RelativeSource = System.Windows.Data.RelativeSource.TemplatedParent });
            var contentFactory = new FrameworkElementFactory(typeof(ContentPresenter));
            contentFactory.SetValue(ContentPresenter.HorizontalAlignmentProperty, HorizontalAlignment.Center);
            contentFactory.SetValue(ContentPresenter.VerticalAlignmentProperty, VerticalAlignment.Center);
            borderFactory.AppendChild(contentFactory);
            template.VisualTree = borderFactory;
            btn.Template = template;
            return btn;
        }

        private void OnSourceInitialized(object sender, EventArgs e)
        {
            IntPtr hwnd = new WindowInteropHelper(this).Handle;
            int exStyle = GetWindowLong(hwnd, GWL_EXSTYLE);
            SetWindowLong(hwnd, GWL_EXSTYLE, exStyle | WS_EX_TOOLWINDOW | WS_EX_LAYERED);

            HwndSource src = HwndSource.FromHwnd(hwnd);
            if (src != null)
            {
                src.AddHook(WndProc);
            }
            RegisterHotKey(hwnd, HOTKEY_ID_TOGGLE_VIS, MOD_CONTROL | MOD_SHIFT, 0x4F);
            RegisterHotKey(hwnd, HOTKEY_ID_CLICK_THRU, MOD_CONTROL | MOD_SHIFT, 0x43);
            RegisterHotKey(hwnd, HOTKEY_ID_TOPMOST, MOD_CONTROL | MOD_SHIFT, 0x54);
        }

        private void OnWindowClosed(object sender, EventArgs e)
        {
            IntPtr hwnd = new WindowInteropHelper(this).Handle;
            if (hwnd != IntPtr.Zero)
            {
                UnregisterHotKey(hwnd, HOTKEY_ID_TOGGLE_VIS);
                UnregisterHotKey(hwnd, HOTKEY_ID_CLICK_THRU);
                UnregisterHotKey(hwnd, HOTKEY_ID_TOPMOST);
            }
            SavePosition();
        }

        private IntPtr WndProc(IntPtr hwnd, int msg, IntPtr wParam, IntPtr lParam, ref bool handled)
        {
            if (msg == WM_HOTKEY)
            {
                int id = wParam.ToInt32();
                if (id == HOTKEY_ID_TOGGLE_VIS)
                {
                    _isOverlayVisible = !_isOverlayVisible;
                    Opacity = _isOverlayVisible ? 1.0 : 0.0;
                    handled = true;
                }
                else if (id == HOTKEY_ID_CLICK_THRU)
                {
                    ToggleClickThrough();
                    handled = true;
                }
                else if (id == HOTKEY_ID_TOPMOST)
                {
                    Topmost = !Topmost;
                    handled = true;
                }
            }
            return IntPtr.Zero;
        }

        private void ToggleClickThrough()
        {
            _isClickThrough = !_isClickThrough;
            IntPtr hwnd = new WindowInteropHelper(this).Handle;
            if (hwnd != IntPtr.Zero)
            {
                int ex = GetWindowLong(hwnd, GWL_EXSTYLE);
                if (_isClickThrough)
                    SetWindowLong(hwnd, GWL_EXSTYLE, ex | WS_EX_TRANSPARENT | WS_EX_LAYERED);
                else
                    SetWindowLong(hwnd, GWL_EXSTYLE, ex & ~WS_EX_TRANSPARENT);
            }
            _cardBorder.Opacity = _isClickThrough ? 0.80 : 1.0;
            _btnThru.Content = _isClickThrough ? "穿透中" : "穿透";
        }

        private async Task CloseOverlayCleanlyAsync()
        {
            try
            {
                var content = new StringContent("{\"action\":\"close\"}", Encoding.UTF8, "application/json");
                await _http.PostAsync(_baseUrl + "/api/overlay", content);
            }
            catch { }
            Close();
        }

        private void LoadSavedPosition()
        {
            Left = SystemParameters.WorkArea.Right - 438;
            Top = 36;
            try
            {
                if (File.Exists(_posFile))
                {
                    var d = _json.Deserialize<Dictionary<string, object>>(File.ReadAllText(_posFile));
                    if (d != null && d.ContainsKey("left") && d.ContainsKey("top"))
                    {
                        double l = Convert.ToDouble(d["left"]);
                        double t = Convert.ToDouble(d["top"]);
                        if (l >= -100 && l < SystemParameters.VirtualScreenWidth - 80 &&
                            t >= -20 && t < SystemParameters.VirtualScreenHeight - 60)
                        {
                            Left = l;
                            Top = t;
                        }
                    }
                }
            }
            catch { }
        }

        private void SavePosition()
        {
            try
            {
                File.WriteAllText(_posFile, string.Format("{{\"left\":{0},\"top\":{1}}}", (int)Left, (int)Top));
            }
            catch { }
        }

        private static string Str(Dictionary<string, object> d, string key, string def = "")
        {
            if (d == null || !d.ContainsKey(key) || d[key] == null) return def;
            return Convert.ToString(d[key]);
        }

        private static double Num(Dictionary<string, object> d, string key, double def = 0.0)
        {
            if (d == null || !d.ContainsKey(key) || d[key] == null) return def;
            try { return Convert.ToDouble(d[key]); } catch { return def; }
        }

        private static Dictionary<string, object> Sub(Dictionary<string, object> d, string key)
        {
            if (d == null || !d.ContainsKey(key)) return null;
            return d[key] as Dictionary<string, object>;
        }

        private static string FormatDuration(int sec)
        {
            if (sec < 60) return sec + "s";
            int h = sec / 3600;
            int m = (sec % 3600) / 60;
            return h > 0 ? string.Format("{0}h {1:00}m", h, m) : string.Format("{0}m", m);
        }

        private async Task PollLiveAsync()
        {
            if (_polling) return;
            _polling = true;
            try
            {
                string raw = await _http.GetStringAsync(_baseUrl + "/api/live");
                var root = _json.Deserialize<Dictionary<string, object>>(raw);
                if (root == null) return;

                var conn = Sub(root, "connection");
                bool connected = conn != null && conn.ContainsKey("connected") && Convert.ToBoolean(conn["connected"]);
                string client = Str(conn, "client", "osu!");
                string state = Str(conn, "state", "offline");
                string transport = Str(conn, "transport", "none");

                bool isActivelyPlaying = connected && state == "play";
                bool showPlayHud = connected && (state == "play" || state == "resultScreen");
                _timer.Interval = TimeSpan.FromMilliseconds(isActivelyPlaying ? 60 : 450);

                // Parse player's osu! keybinds from /api/live for 120Hz zero-latency highlight & KPS
                var kbMap = Sub(root, "keybinds");
                if (kbMap != null)
                {
                    foreach (var kv in kbMap)
                    {
                        var list = kv.Value as System.Collections.ArrayList;
                        if (list == null && kv.Value is object[]) list = new System.Collections.ArrayList((object[])kv.Value);
                        if (list != null && list.Count > 0)
                        {
                            int[] vks = new int[list.Count];
                            for (int i = 0; i < list.Count; i++)
                            {
                                try { vks[i] = Convert.ToInt32(list[i]); } catch { vks[i] = 0; }
                            }
                            _keybindsByMode[kv.Key] = vks;
                        }
                    }
                }

                if (isActivelyPlaying && !_inPlayMode)
                {
                    _inPlayMode = true;
                    ResetFastKeyTracker();
                    _keyTimer.Start();
                }
                else if (!isActivelyPlaying && _inPlayMode)
                {
                    _inPlayMode = false;
                    _keyTimer.Stop();
                    // Freeze peak KPS during resultScreen; only clear when returning to song select!
                    if (state != "resultScreen")
                    {
                        ResetFastKeyTracker();
                    }
                    else
                    {
                        _localKpsTicks.Clear();
                        _backendKps = 0;
                        _backendPressedMask = 0;
                        int half = _laneBoxes.Length / 2;
                        for (int i = 0; i < _laneBoxes.Length; i++)
                        {
                            string accentHex = (_laneBoxes.Length % 2 == 1 && i == half)
                                ? "#B490FF"
                                : (i < half ? "#FF66AA" : "#56CCFF");
                            _laneBoxes[i].Background = new LinearGradientBrush(
                                Color.FromArgb(220, 30, 36, 62),
                                Color.FromArgb(225, 21, 25, 45),
                                90.0);
                            _laneBoxes[i].BorderBrush = HexBrush(accentHex, 70);
                        }
                    }
                }
                else if (!showPlayHud && (_localPeakKps > 0 || _backendPeakKps > 0))
                {
                    ResetFastKeyTracker();
                }

                // Smooth animated mode switching:
                // - Stay on Gameplay Focus HUD (Per-Finger ACC + Peak KPS + Curve) through BOTH `play` AND `resultScreen`
                //   until the player exits the result screen back to Song Select!
                AnimateSection(_songTitle, !showPlayHud, 190);
                AnimateSection(_songMeta, !showPlayHud, 190);
                AnimateSection(_midGrid, !showPlayHud, 210);
                AnimateSection(_footBorder, !showPlayHud, 210);
                AnimateSection(_playHudBorder, showPlayHud, 220);

                if (connected)
                {
                    _statusDot.Fill = transport == "tosu" ? HexBrush("#66CCFF") : HexBrush("#FF66AA");
                    string stateZh = state == "play" ? "游玩中" : (state == "resultScreen" ? "结算画面" : "选歌中");
                    _statusText.Text = string.Format("osu!{0} · {1}", client, stateZh);
                }
                else
                {
                    _statusDot.Fill = HexBrush("#7D8597");
                    _statusText.Text = Str(conn, "phase") == "scanning" ? "正在扫描 osu! 内存…" : "osu! 未运行 · 预览态";
                }

                var activeMap = Sub(root, "active_map");
                var analysis = Sub(root, "analysis");
                bool loading = root.ContainsKey("analysis_loading") && Convert.ToBoolean(root["analysis_loading"]);

                if (activeMap != null)
                {
                    _songTitle.Text = Str(activeMap, "title", "Unknown");
                    double rate = Num(activeMap, "rate", 1.0);
                    int keys = (int)Num(activeMap, "keys", 4);
                    string ver = Str(activeMap, "version", "");
                    string mods = Str(activeMap, "mods_str", "NM");
                    _songMeta.Text = string.Format("[{0}] · {1}K · {2} ({3:0.00}x)", ver, keys, mods, rate);
                }
                else
                {
                    _songTitle.Text = "在 osu! 中选择任意 Mania 谱面即可实时显示难度";
                    _songMeta.Text = "Ctrl+Shift+O 隐藏/显示 · Ctrl+Shift+C 点击穿透";
                }

                if (analysis != null)
                {
                    string sk = Str(analysis, "skillset", "stream");
                    string skZh = Str(analysis, "skillsetZh", "乱");
                    string skEn = Str(analysis, "skillsetEn", "Speed").ToUpperInvariant();
                    double lnRatio = Num(analysis, "lnRatio", 0.0);

                    _skillPillText.Text = string.Format("{0} · {1}", skZh, skEn);

                    var curBlk = Sub(analysis, "current");
                    var baseBlk = Sub(analysis, "base");
                    var curPri = Sub(curBlk, "primary");
                    var basePri = Sub(baseBlk, "primary");
                    var curRc = Sub(curBlk, "rc");
                    var baseRc = Sub(baseBlk, "rc");
                    var curLn = Sub(curBlk, "ln");
                    var baseLn = Sub(baseBlk, "ln");

                    double cRate = Num(curBlk, "rate", 1.0);
                    _curRateLabel.Text = Math.Abs(cRate - 1.0) < 0.001 ? "当前原速 1.00x" : string.Format("当前倍速 {0:0.00}x", cRate);
                    _curStarText.Text = string.Format("{0:0.00} ★", Num(curBlk, "star", 0));
                    _curBadgeText.Text = Str(curBlk, "badge", "—");
                    _curTierText.Text = Str(curPri, "tier", "");

                    // Dual LN + RC display!
                    if (sk == "ln" && curRc != null && !string.IsNullOrEmpty(Str(curRc, "symbol")))
                    {
                        string rcSym = Str(curRc, "symbol");
                        string rcTier = Str(curRc, "tier");
                        _curSubDiffText.Text = string.Format("常规 (RC): {0}{1}", rcSym, rcTier != "" ? " · " + rcTier : "");
                        _curSubDiffText.Visibility = Visibility.Visible;
                    }
                    else if (sk != "ln" && lnRatio >= 0.15 && curLn != null && !string.IsNullOrEmpty(Str(curLn, "symbol")))
                    {
                        string lnSym = Str(curLn, "symbol");
                        string lnTier = Str(curLn, "tier");
                        _curSubDiffText.Text = string.Format("面条 (LN): {0}{1}", lnSym, lnTier != "" ? " · " + lnTier : "");
                        _curSubDiffText.Visibility = Visibility.Visible;
                    }
                    else
                    {
                        _curSubDiffText.Visibility = Visibility.Collapsed;
                    }

                    _secHeaderLabel.Text = "原速 1.00x";
                    string bTier = Str(basePri, "tier");
                    _baseBadgeText.Text = Str(baseBlk, "badge", "—") + (bTier != "" ? " · " + bTier : "");
                    if (sk == "ln" && baseRc != null && !string.IsNullOrEmpty(Str(baseRc, "symbol")))
                    {
                        string bRcSym = Str(baseRc, "symbol");
                        string bRcTier = Str(baseRc, "tier");
                        _baseSubDiffText.Text = string.Format("常规: {0}{1}", bRcSym, bRcTier != "" ? " · " + bRcTier : "");
                        _baseSubDiffText.Visibility = Visibility.Visible;
                    }
                    else
                    {
                        _baseSubDiffText.Visibility = Visibility.Collapsed;
                    }
                    _baseDetailText.Text = string.Format("{0:0.00} ★ · {1}", Num(baseBlk, "star", 0), Str(analysis, "subCategory", ""));

                    // Update Sunny Density Curve (pops out when map is selected; hidden in silent/idle state)
                    object graphObj = (curBlk != null && curBlk.ContainsKey("graph")) ? curBlk["graph"] : null;
                    var telForCurve = Sub(root, "live_telemetry");
                    double prog = telForCurve != null ? Num(telForCurve, "progress", 0.0) : 0.0;
                    if (prog <= 0.0 && activeMap != null && showPlayHud)
                    {
                        double lms = Num(activeMap, "live_time_ms", 0);
                        double endms = Num(activeMap, "last_object_ms", 0);
                        if (endms > 0 && lms > 0) prog = Math.Max(0.0, Math.Min(1.0, lms / endms));
                    }
                    UpdateCurve(graphObj, cRate, (int)Num(analysis, "totalNotes", 0), showPlayHud, prog);
                }
                else if (loading)
                {
                    _curBadgeText.Text = "分析中…";
                    _curTierText.Text = "";
                    _curSubDiffText.Visibility = Visibility.Collapsed;
                    AnimateSection(_curveBorder, false, 180);
                }
                else
                {
                    AnimateSection(_curveBorder, false, 180);
                }

                // Update Gameplay & Result Focus HUD
                var liveAcc = Sub(root, "live_acc");
                if (showPlayHud)
                {
                    bool isResult = state == "resultScreen";
                    _resultTagPill.Visibility = isResult ? Visibility.Visible : Visibility.Collapsed;
                    _kpsValueText.Visibility = isResult ? Visibility.Collapsed : Visibility.Visible;

                    var tel = Sub(root, "live_telemetry");
                    int kCount = tel != null ? (int)Num(tel, "keys", 4) : (activeMap != null ? (int)Num(activeMap, "keys", 4) : 4);
                    EnsureLaneBoxes(kCount);
                    int[] mappedVks;
                    if (_keybindsByMode.TryGetValue(kCount.ToString(), out mappedVks) && mappedVks.Length >= kCount)
                    {
                        _activeVks = mappedVks;
                    }

                    if (liveAcc != null && Num(liveAcc, "total_hits", 0) > 0)
                    {
                        _playV1Text.Text = string.Format("V1 {0:0.00}%", Num(liveAcc, "acc_v1", 0));
                        _playV2Text.Text = string.Format("V2 {0:0.00}%", Num(liveAcc, "acc_v2", 0));
                    }
                    else
                    {
                        _playV1Text.Text = "V1 —";
                        _playV2Text.Text = "V2 —";
                    }

                    if (tel != null)
                    {
                        _backendKps = (int)Num(tel, "kps", 0);
                        _backendPeakKps = (int)Num(tel, "peak_kps", 0);
                        _backendPressedMask = (int)Num(tel, "pressed_mask", 0);
                        int peakDisp = Math.Max(_localPeakKps, _backendPeakKps);
                        _kpsPeakText.Text = isResult
                            ? string.Format("峰值 {0} KPS", peakDisp)
                            : string.Format("峰值 {0}", peakDisp);

                        object lObj = tel.ContainsKey("left_acc") ? tel["left_acc"] : null;
                        object rObj = tel.ContainsKey("right_acc") ? tel["right_acc"] : null;
                        _leftHandText.Text = lObj != null ? string.Format("左手 {0:0.00}%", Convert.ToDouble(lObj)) : "左手 —";
                        _rightHandText.Text = rObj != null ? string.Format("右手 {0:0.00}%", Convert.ToDouble(rObj)) : "右手 —";

                        var lanesArr = tel.ContainsKey("lanes") ? (tel["lanes"] as System.Collections.ArrayList) : null;
                        if (lanesArr == null && tel.ContainsKey("lanes") && tel["lanes"] is object[])
                        {
                            lanesArr = new System.Collections.ArrayList((object[])tel["lanes"]);
                        }
                        if (lanesArr != null)
                        {
                            for (int i = 0; i < Math.Min(lanesArr.Count, _laneBoxes.Length); i++)
                            {
                                var ld = lanesArr[i] as Dictionary<string, object>;
                                if (ld == null) continue;
                                int tot = (int)Num(ld, "total", 0);
                                int miss = (int)Num(ld, "miss", 0);
                                double v1 = Num(ld, "acc_v1", 100.0);

                                _laneAccTexts[i].Text = tot > 0 ? string.Format("{0:0.0}%", v1) : "—";
                                _laneAccTexts[i].Foreground = tot > 0 ? AccColorBrush(v1) : HexBrush("#6E7690");
                                _laneMissTexts[i].Text = string.Format("{0}m", miss);
                                _laneMissTexts[i].Foreground = miss > 0 ? HexBrush("#FF7EB6") : HexBrush("#7E87A3");
                                if (i < _laneMissPills.Length && _laneMissPills[i] != null)
                                {
                                    _laneMissPills[i].Background = miss > 0 ? HexBrush("#FF66AA", 34) : HexBrush("#FFFFFF", 12);
                                }
                            }
                        }
                    }
                    else
                    {
                        _leftHandText.Text = "左手 —";
                        _rightHandText.Text = "右手 —";
                    }
                }

                // Live Accuracy during ResultScreen
                if (connected && state == "resultScreen" && liveAcc != null && Num(liveAcc, "total_hits", 0) > 0)
                {
                    double v1 = Num(liveAcc, "acc_v1", 0);
                    double v2 = Num(liveAcc, "acc_v2", 0);
                    _liveAccText.Text = string.Format("V1 {0:0.00}% | V2 {1:0.00}%", v1, v2);
                    _liveAccText.Visibility = Visibility.Visible;
                    _baseDetailText.Visibility = Visibility.Collapsed;
                }
                else
                {
                    _liveAccText.Visibility = Visibility.Collapsed;
                    _baseDetailText.Visibility = Visibility.Visible;
                }

                // Today stats & restrained 5-skillset best badges
                var tStats = Sub(root, "today_stats");
                if (tStats != null)
                {
                    int onSec = (int)Num(tStats, "online_seconds", 0);
                    int plSec = (int)Num(tStats, "play_seconds", 0);
                    int pc = (int)Num(tStats, "play_count", 0);
                    _todayTimeText.Text = string.Format("今日时长 {0} (净打图 {1})", FormatDuration(onSec), FormatDuration(plSec));
                    _todayPcText.Text = string.Format("今日 PC {0}", pc);
                }

                var tBest = Sub(root, "today_best");
                string[,] mapDefs = new string[,]
                {
                    { "jack", "叠" },
                    { "chord", "切" },
                    { "tech", "技" },
                    { "stream", "乱" },
                    { "ln", "面" }
                };
                for (int i = 0; i < 5; i++)
                {
                    string sk = mapDefs[i, 0];
                    string zh = mapDefs[i, 1];
                    var rec = Sub(tBest, sk);
                    if (rec != null && !string.IsNullOrEmpty(Str(rec, "achieved_symbol")))
                    {
                        string sym = Str(rec, "achieved_symbol");
                        _todaySkillTexts[sk].Text = zh + " " + sym;
                        _todaySkillTexts[sk].Foreground = HexBrush("#F4F6FC");
                        _todaySkillBoxes[sk].Background = HexBrush("#FF66AA", 34);
                        _todaySkillBoxes[sk].BorderBrush = HexBrush("#FF66AA", 110);
                    }
                    else
                    {
                        _todaySkillTexts[sk].Text = zh + " —";
                        _todaySkillTexts[sk].Foreground = HexBrush("#6E7690");
                        _todaySkillBoxes[sk].Background = HexBrush("#1A1E2E", 160);
                        _todaySkillBoxes[sk].BorderBrush = HexBrush("#FFFFFF", 20);
                    }
                }
            }
            catch
            {
                _statusDot.Fill = HexBrush("#EF476F");
                _statusText.Text = "正在重连本地服务…";
            }
            finally
            {
                _polling = false;
            }
        }
    }

    public static class Program
    {
        [STAThread]
        public static void Main(string[] args)
        {
            string url = args.Length > 0 ? args[0] : "http://127.0.0.1:8788";
            var app = new Application();
            app.Run(new OverlayWindow(url));
        }
    }
}
