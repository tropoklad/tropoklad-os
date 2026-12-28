using System;
using System.Collections.Generic;
using System.Diagnostics;
using System.Drawing;
using System.Drawing.Drawing2D;
using System.IO;
using System.Linq;
using System.Runtime.InteropServices;
using System.Text;
using System.Threading;
using System.Threading.Tasks;
using System.Web.Script.Serialization;
using System.Windows.Forms;
using Microsoft.Win32;

namespace Tropo.Terminal.Malysh;

/// <summary>Запуск малыша: одна копия на человека, своё окно без терминала, автозапуск.</summary>
static class Pet
{
    public const string Key = "--malysh";
    const string Shot = "--snimok", Name = "TropoMalysh", Startup = @"Software\Microsoft\Windows\CurrentVersion\Run";

    /// <summary>Зовёт малыша из терминала. Уже сидит: покажется.</summary>
    public static void Call() => Process.Start(new ProcessStartInfo(Application.ExecutablePath, Key) { UseShellExecute = false, CreateNoWindow = true })?.Dispose();

    /// <summary>Терминал рядом с малышом, для тех, кому нужен большой экран.</summary>
    public static void Terminal() => Process.Start(new ProcessStartInfo(Application.ExecutablePath) { UseShellExecute = true })?.Dispose();

    public static int Run(string[] args)
    {
        int code = 0;
        var thread = new Thread(() => code = Open(args));
        thread.SetApartmentState(ApartmentState.STA);
        thread.Start();
        thread.Join();
        return code;
    }

    static int Open(string[] args)
    {
        Application.EnableVisualStyles();
        Application.SetCompatibleTextRenderingDefault(false);
        if (args.Length == 4 && args[1] == Shot) return Snap(args[2], args[3]);
        using var call = new EventWaitHandle(false, EventResetMode.AutoReset, @"Local\" + Name, out bool first);
        if (!first)
        {
            call.Set();
            return 0;
        }
        FreeConsole();
        Directory.CreateDirectory(Kit.Home);
        using var nook = new Nook();
        RegisteredWaitHandle wait = ThreadPool.RegisterWaitForSingleObject(call, (_, _) => nook.Later(nook.Appear), null, -1, false);
        Application.Run(nook);
        wait.Unregister(null);
        return 0;
    }

    /// <summary>Картинка окна для проверок. Экран не снимает, рисует только само окно.</summary>
    static int Snap(string file, string state)
    {
        using var nook = new Nook(state);
        nook.Show();
        Application.DoEvents();
        using var picture = new Bitmap(nook.Width, nook.Height);
        nook.DrawToBitmap(picture, new Rectangle(Point.Empty, nook.Size));
        picture.Save(file);
        return 0;
    }

    public static bool Autostart
    {
        get
        {
            using RegistryKey? key = Registry.CurrentUser.OpenSubKey(Startup);
            return key?.GetValue(Name) is string line && line.StartsWith($"\"{Application.ExecutablePath}\"", StringComparison.OrdinalIgnoreCase);
        }
        set
        {
            using RegistryKey key = Registry.CurrentUser.CreateSubKey(Startup);
            if (value) key.SetValue(Name, $"\"{Application.ExecutablePath}\" {Key}");
            else key.DeleteValue(Name, false);
        }
    }

    [DllImport("kernel32.dll")] static extern bool FreeConsole();
}

/// <summary>Уголок малыша: монитор, он сам, табличка с железом и поле для просьбы. Рисунки общие с Linux, src/desktop/pet.</summary>
sealed class Nook : Form, IScreen
{
    enum Wait { None, Agree, Line, Secret }

    // Ряд рисунка, кадров, пауза, повторов (0 без конца), ряд и кадр покоя. То же, что moves в Desk.qml.
    static readonly Dictionary<string, int[]> Moves = new()
    {
        ["work"] = new[] { 0, 8, 110, 0, 0, 0 }, ["hands"] = new[] { 1, 6, 160, 0, 1, 0 }, ["ask"] = new[] { 2, 6, 130, 2, 1, 0 }, ["listen"] = new[] { 2, 6, 130, 1, 1, 0 },
        ["happy"] = new[] { 3, 8, 130, 3, 2, 2 }, ["trouble"] = new[] { 1, 1, 100, 1, 1, 0 }, ["sleep"] = new[] { 5, 6, 500, 1, 6, 0 },
    };

    static readonly Color Back = Color.FromArgb(0x04, 0x18, 0x0f), Edge = Color.FromArgb(0x1b, 0x5a, 0x48), Glass = Color.FromArgb(0x03, 0x0e, 0x0b), Mint = Color.FromArgb(0x7d, 0xf5, 0xbb),
        Dim = Color.FromArgb(0x5f, 0x9a, 0x82), Amber = Color.FromArgb(0xff, 0xd4, 0x79), Pale = Color.FromArgb(0xc8, 0xf7, 0xdf), Clear = Color.FromArgb(0xff, 0x00, 0xfe);

    readonly Bitmap _hero = Picture("hero.png"), _desk = Picture("desk.png");
    readonly Paper _paper = new() { BackColor = Glass, Name = "Ответ" };
    readonly TextBox _field = new() { BorderStyle = BorderStyle.None, BackColor = Glass, ForeColor = Pale, AccessibleName = "Просьба для Тропо" };
    readonly Button _yes, _no, _stop, _wipe, _fold, _away, _voice;
    VoiceTurn? _voiceTurn;
    bool _recognizing, _voiceDiscard;
    readonly System.Windows.Forms.Timer _step = new(), _second = new() { Interval = 1000 };
    readonly NotifyIcon? _tray;
    readonly ContextMenuStrip _menu = new();
    readonly Gauges _gauges = new();
    readonly Reminders _reminders;
    readonly Brain _brain = Kit.Brain();
    readonly Gate _gate = Kit.Gate();
    Kit? _kit;
    readonly string _file = Path.Combine(Kit.Home, "malysh.json");

    List<Gauge> _rows = new();
    string _mood = "sleep";
    int _frame, _px = 3;
    bool _small, _shaded, _reading, _placed;
    DateTime _calm = DateTime.MaxValue;
    Point? _spot, _grab;
    Font? _font;

    // Разговор идёт в своём потоке, а окно тем временем живёт. Между ними только эти поля.
    readonly AutoResetEvent _given = new(false);
    volatile Wait _wait;
    volatile bool _working, _closing;
    string? _answer;

    public Nook(string demo = "")
    {
        _reminders = new Reminders(Path.Combine(Kit.Home, "reminders.json"));
        Text = "Тропо";
        FormBorderStyle = FormBorderStyle.None;
        StartPosition = FormStartPosition.Manual;
        ShowInTaskbar = false;
        TopMost = true;
        DoubleBuffered = true;
        KeyPreview = true;
        AutoScaleMode = AutoScaleMode.None;
        BackColor = TransparencyKey = Clear;
        _yes = Make("Да", "Да", () => Give("да"));
        _no = Make("Нет", "Нет", () => Give("нет"));
        _stop = Make("Стоп", "Остановить", Halt);
        _wipe = Make("Убрать", "Убрать ответ", () => { _paper.Wipe(); Mood("sleep"); });
        _fold = Make("–", "Свернуть", () => Fold(true));
        _away = Make("×", "Убрать к часам", Away);
        _voice = Make("Голос", "Начать голосовой ввод", Speak);
        Controls.AddRange(new Control[] { _field, _yes, _no, _stop, _wipe, _fold, _away, _voice, _paper });
        _field.KeyDown += (_, e) =>
        {
            if (e.KeyCode != Keys.Enter) return;
            e.SuppressKeyPress = true;
            Send();
        };
        _step.Tick += (_, _) => Step();
        _second.Tick += (_, _) => Second();
        Remember();
        Choices();
        if (demo == "")
        {
            _tray = new NotifyIcon { Icon = Icon.ExtractAssociatedIcon(Application.ExecutablePath), Text = "Тропо", Visible = true, ContextMenuStrip = _menu };
            _tray.MouseClick += (_, e) => { if (e.Button == MouseButtons.Left) Appear(); };
            SystemEvents.DisplaySettingsChanged += Moved;
            SystemEvents.SessionSwitch += SessionChanged;
            Greet();
        }
        else Demo(demo);
    }

    protected override bool ShowWithoutActivation => true;

    protected override CreateParams CreateParams
    {
        get
        {
            CreateParams make = base.CreateParams;
            make.ExStyle |= 0x80;   // в Alt+Tab малышу делать нечего
            return make;
        }
    }

    static Bitmap Picture(string name)
    {
        using Stream stream = typeof(Nook).Assembly.GetManifestResourceStream("pet." + name) ?? throw new TropoException($"В программе не хватает рисунка {name}.");
        using var picture = new Bitmap(stream);
        return new Bitmap(picture);   // копия: исходный держал бы поток открытым
    }

    Button Make(string text, string about, Action act)
    {
        var button = new Button { Text = text, AccessibleName = about, FlatStyle = FlatStyle.Flat, BackColor = Edge, ForeColor = Pale, Visible = false, TabStop = true, Cursor = Cursors.Hand, UseVisualStyleBackColor = false, Padding = Padding.Empty };
        button.FlatAppearance.BorderSize = 0;
        button.FlatAppearance.MouseOverBackColor = Color.FromArgb(0x2f, 0xae, 0x7d);
        button.Click += (_, _) => act();
        return button;
    }

    // ---------- место и размер

    protected override void OnHandleCreated(EventArgs e)
    {
        base.OnHandleCreated(e);
        Arrange();
        _second.Start();
        Second();
    }

    protected override void WndProc(ref Message m)
    {
        base.WndProc(ref m);
        if (m.Msg == 0x2E0) Arrange();   // другой монитор, другой масштаб
    }

    void Moved(object sender, EventArgs e) => Later(Arrange);

    void SessionChanged(object sender, SessionSwitchEventArgs e)
    {
        if (e.Reason is SessionSwitchReason.SessionLock or SessionSwitchReason.SessionLogoff) Later(CancelVoice);
    }

    /// <summary>Свёрнутый: только он сам, без стола, прозрачное вокруг.</summary>
    static readonly Rectangle Bust = new(0, 20, 38, 43);

    void Arrange()
    {
        _px = Math.Max(2, (int)Math.Round(3 * GetDpiForWindow(Handle) / 96.0));
        int P(double units) => (int)Math.Round(units * _px);
        Size size = _small ? new(Bust.Width * _px, Bust.Height * _px) : new(128 * _px, 72 * _px);
        Rectangle area = System.Windows.Forms.Screen.FromPoint(_spot ?? Point.Empty).WorkingArea;
        // Место помним по правому нижнему углу: сворачивается малыш туда же, где сидел.
        Point corner = _spot ?? new(area.Right - P(3), area.Bottom - P(3));
        corner = new(Math.Max(area.Left + size.Width, Math.Min(area.Right, corner.X)), Math.Max(area.Top + size.Height, Math.Min(area.Bottom, corner.Y)));
        _placed = false;
        Bounds = new Rectangle(corner.X - size.Width, corner.Y - size.Height, size.Width, size.Height);
        _placed = true;
        float letter = Math.Max(11, 4.2f * _px);
        if (_font?.Size != letter)
        {
            Font? old = _font;
            _font = new Font("Segoe UI", letter, GraphicsUnit.Pixel);
            foreach (Control control in Controls) control.Font = _font;
            old?.Dispose();
        }
        _paper.Bounds = new(P(8), P(8), P(76), P(38)); // место для кнопок, в том числе голосового ввода
        _paper.Edge = P(1);
        _yes.Bounds = new(P(8), P(47), P(16), P(8));
        _no.Bounds = new(P(26), P(47), P(16), P(8));
        _wipe.Bounds = _stop.Bounds = new(P(64), P(47), P(20), P(8));
        _voice.Bounds = new(P(8), P(47), P(24), P(8));
        _fold.Bounds = new(P(110), P(1.5), P(8), P(6));
        _away.Bounds = new(P(119), P(1.5), P(8), P(6));
        _field.Bounds = new(P(6), P(67.5) - _field.PreferredHeight / 2, P(82), _field.PreferredHeight);
        _paper.Visible = _field.Visible = !_small;
        Invalidate(true);
    }

    bool Asks => _wait == Wait.Agree;
    bool Busy => _working && !Asks;
    bool Told => !_working && _paper.Full;

    void Buttons()
    {
        _yes.Visible = _no.Visible = Asks && !_small;
        _stop.Visible = (Busy || _voiceTurn != null) && !_small;
        _wipe.Visible = Told && _voiceTurn == null && !_small;
        _voice.Visible = !_working && _wait == Wait.None && !_small;
        _voice.Enabled = !_recognizing;
        _voice.Text = _voiceTurn == null ? "Голос" : "Готово";
        _voice.AccessibleName = _voiceTurn == null ? "Начать голосовой ввод" : "Закончить запись";
        _field.Enabled = _voiceTurn == null;
        bool near = !_small && Bounds.Contains(Cursor.Position);
        _fold.Visible = _away.Visible = near;
        _field.UseSystemPasswordChar = _wait == Wait.Secret;
        Arrange();
    }

    protected override void OnLocationChanged(EventArgs e)
    {
        base.OnLocationChanged(e);
        if (_placed && _grab != null) _spot = new(Right, Bottom);
    }

    void Fold(bool small)
    {
        if (small) CancelVoice();
        _small = small;
        Buttons();
        Keep();
    }

    public void Appear()
    {
        _shaded = false;
        Show();
        if (_small) Fold(false);
        Activate();
        _field.Focus();
    }

    void Away()
    {
        CancelVoice();
        Hide();
        _tray?.ShowBalloonTip(4000, "Тропо", "Я тут, у часов. Нажми на значок, и вернусь.", ToolTipIcon.None);
    }

    protected override void OnMouseDown(MouseEventArgs e)
    {
        base.OnMouseDown(e);
        if (e.Button == MouseButtons.Left) _grab = e.Location;
        if (e.Button == MouseButtons.Right) _menu.Show(Cursor.Position);
    }

    protected override void OnMouseMove(MouseEventArgs e)
    {
        base.OnMouseMove(e);
        if (!_fold.Visible && !_small) Buttons();
        if (_grab is not { } from || Math.Abs(e.X - from.X) + Math.Abs(e.Y - from.Y) < 5) return;
        ReleaseCapture();
        SendMessage(Handle, 0xA1, new IntPtr(2), IntPtr.Zero);   // дальше окно таскает сама Windows
        _grab = null;
        _spot = new(Right, Bottom);
        Keep();
    }

    protected override void OnMouseUp(MouseEventArgs e)
    {
        base.OnMouseUp(e);
        if (_grab != null && e.Button == MouseButtons.Left)
        {
            if (_small) Fold(false);
            else _field.Focus();
        }
        _grab = null;
    }

    void Remember()
    {
        try
        {
            if (!File.Exists(_file)) return;
            var saved = new JavaScriptSerializer().Deserialize<Dictionary<string, object>>(File.ReadAllText(_file, Encoding.UTF8));
            _small = saved.TryGetValue("small", out object small) && small is true;
            TopMost = !(saved.TryGetValue("top", out object top) && top is false);
            if (saved.TryGetValue("x", out object x) && saved.TryGetValue("y", out object y)) _spot = new(Convert.ToInt32(x), Convert.ToInt32(y));
        }
        catch (Exception e) when (e is IOException or UnauthorizedAccessException or ArgumentException or InvalidOperationException or FormatException or InvalidCastException or OverflowException or NullReferenceException) { }
    }

    void Keep()
    {
        var saved = new Dictionary<string, object> { ["small"] = _small, ["top"] = TopMost };
        if (_spot is { } spot) (saved["x"], saved["y"]) = (spot.X, spot.Y);
        try { File.WriteAllText(_file, new JavaScriptSerializer().Serialize(saved), new UTF8Encoding(false)); }
        catch (Exception e) when (e is IOException or UnauthorizedAccessException) { }   // место забудется, и только
    }

    void Choices()
    {
        ToolStripMenuItem Item(string text, Action act)
        {
            var item = new ToolStripMenuItem(text);
            item.Click += (_, _) => act();
            _menu.Items.Add(item);
            return item;
        }
        Item("Показать", Appear);
        Item("Свернуть", () => Fold(true));
        ToolStripMenuItem top = Item("Поверх окон", () => { TopMost = !TopMost; Keep(); });
        ToolStripMenuItem start = Item("Появляться вместе с Windows", () => Pet.Autostart = !Pet.Autostart);
        _menu.Items.Add(new ToolStripSeparator());
        Item("Подключить нейросеть", () => { CancelVoice(); Appear(); Begin("ключ"); });
        Item("Открыть терминал", Pet.Terminal);
        _menu.Items.Add(new ToolStripSeparator());
        Item("Выйти", Close);
        _menu.Opening += (_, _) => (top.Checked, start.Checked) = (TopMost, Pet.Autostart);
    }

    protected override void OnFormClosing(FormClosingEventArgs e)
    {
        // Поломку чинят на полпути: дожидаемся, иначе не узнаем, чем кончилось. Выключение Windows не держим.
        if (_working && _wait == Wait.None && e.CloseReason == CloseReason.UserClosing && !_brainBusy)
        {
            e.Cancel = true;
            _paper.Add("Доделаю и тогда закрывай.", Amber);
            return;
        }
        _closing = true;
        Halt();
        base.OnFormClosing(e);
    }

    protected override void Dispose(bool disposing)
    {
        if (disposing)
        {
            _voiceTurn?.Cancel();
            SystemEvents.DisplaySettingsChanged -= Moved;
            SystemEvents.SessionSwitch -= SessionChanged;
            _tray?.Dispose();
            _step.Dispose();
            _second.Dispose();
            _menu.Dispose();
            _hero.Dispose();
            _desk.Dispose();
        }
        base.Dispose(disposing);
    }

    // ---------- живёт

    void Mood(string mood)
    {
        // О беде и радости помнит минуту, потом снова дремлет.
        _calm = mood is "happy" or "trouble" ? DateTime.UtcNow.AddMinutes(1) : DateTime.MaxValue;
        if (mood == _mood) return;
        (_mood, _frame) = (mood, 0);
        _step.Interval = Moves[mood][2];
        _step.Start();
        Invalidate();
    }

    void Step()
    {
        int[] move = Moves[_mood];
        _frame++;
        if (move[3] == 0) _frame %= move[1];
        else if (_frame >= move[1] * move[3]) _step.Stop();   // показал и замер: в покое ничего не рисуем
        Invalidate(Hero);
    }

    void Second()
    {
        if (DateTime.UtcNow > _calm) Mood("sleep");
        if (_reminders.Due() is { Length: > 0 } due)
        {
            if (!Visible) Show();
            if (_small) Fold(false);
            _paper.Add("Напоминание: " + due, Amber);
            Mood("happy");
            System.Media.SystemSounds.Asterisk.Play();
            Buttons();
        }
        // Игра или фильм на весь экран: уходим и сами возвращаемся.
        bool full = !_working && Win.FullScreen;
        if (full && Visible) { CancelVoice(); Hide(); _shaded = true; }
        else if (!full && _shaded) { Show(); _shaded = false; }
        if (_fold.Visible && !Bounds.Contains(Cursor.Position)) Buttons();
        if (!Visible || _small || _reading) return;
        _reading = true;
        Task.Run(() =>
        {
            List<Gauge> rows = _gauges.Read();
            Later(() => { _rows = rows; Invalidate(Board); });
            Thread.Sleep(1000);
            _reading = false;
        });
    }

    Rectangle Hero => _small ? ClientRectangle : new(88 * _px, 0, 40 * _px, 72 * _px);
    Rectangle Board => new(90 * _px, 3 * _px, 37 * _px, (6 * _rows.Count + 3) * _px);

    protected override void OnPaint(PaintEventArgs e)
    {
        Graphics g = e.Graphics;
        int px = _px;
        g.InterpolationMode = InterpolationMode.NearestNeighbor;
        g.PixelOffsetMode = PixelOffsetMode.Half;
        int[] move = Moves[_mood];
        bool moving = move[3] == 0 || _frame < move[1] * move[3];
        var hero = moving ? new Rectangle(40 * (_frame % move[1]), 72 * move[0], 40, 72) : new Rectangle(40 * move[5], 72 * move[4], 40, 72);
        if (_small)
        {
            hero = new(hero.X + Bust.X, hero.Y + Bust.Y, Bust.Width, Bust.Height);
            g.DrawImage(_hero, ClientRectangle, hero, GraphicsUnit.Pixel);
            return;
        }
        using (var back = new SolidBrush(Back))
        using (var edge = new SolidBrush(Edge))
        {
            // Углы ступеньками: рисунок из крупных точек, и край у него такой же.
            foreach ((int cut, int grow, Brush fill) in new[] { (0, 0, edge), (0, 1, (Brush)back) })
                for (int i = cut; i < 4; i++)
                {
                    int inset = new[] { 4, 2, 1, 0 }[i] * px + grow, y = i * px + grow;
                    g.FillRectangle(fill, inset, y, Width - 2 * inset, Height - 2 * y);
                }
        }
        using (var glass = new SolidBrush(Glass)) g.FillRectangle(glass, 6 * px, 6 * px, 80 * px, 50 * px);
        g.DrawImage(_desk, new Rectangle(0, 0, 128 * px, 72 * px), new Rectangle(0, 0, 128, 72), GraphicsUnit.Pixel);
        Plate(g);
        g.DrawImage(_hero, Hero, hero, GraphicsUnit.Pixel);
        var frame = new Rectangle(4 * px, 64 * px, 86 * px, 7 * px);
        using (var glass = new SolidBrush(Glass)) g.FillRectangle(glass, frame);
        using (var line = new Pen(_wait is Wait.Line or Wait.Secret ? Amber : Edge)) g.DrawRectangle(line, frame);
    }

    void Plate(Graphics g)
    {
        if (_rows.Count == 0) return;
        int px = _px;
        var box = new Rectangle(90 * px, 3 * px, 36 * px, (6 * _rows.Count + 2) * px);
        using var glass = new SolidBrush(Glass);
        using var edge = new Pen(Edge);
        using var font = new Font("Consolas", Math.Max(9, 3.4f * px), GraphicsUnit.Pixel);
        using var bold = new Font(font, FontStyle.Bold);
        g.FillRectangle(glass, box);
        g.DrawRectangle(edge, box);
        for (int i = 0; i < _rows.Count; i++)
        {
            Gauge row = _rows[i];
            int y = box.Top + px + 6 * px * i, left = box.Left + 2 * px, width = box.Width - 4 * px;
            const TextFormatFlags right = TextFormatFlags.Right | TextFormatFlags.NoPadding, plain = TextFormatFlags.NoPadding;
            TextRenderer.DrawText(g, row.Title, font, new Point(left, y), Dim, plain);
            if (row.Heat is { } heat) TextRenderer.DrawText(g, heat + "°", bold, new Rectangle(left, y, width - 9 * px, 5 * px), heat >= row.Hot ? Color.FromArgb(0xff, 0x7b, 0x6b) : heat >= row.Warm ? Amber : Mint, right);
            if (row.Load is not { } load) continue;
            TextRenderer.DrawText(g, load + "%", font, new Rectangle(left, y, width, 5 * px), row.Lit > 9 ? Amber : Color.FromArgb(0xa9, 0xdc, 0xc5), right);
            float cell = (width - 18) / 10f;
            for (int k = 0; k < 10; k++)
            {
                using var lamp = new SolidBrush(k >= row.Lit ? Color.FromArgb(0x12, 0x3a, 0x2f) : row.Lit > 9 ? Amber : Color.FromArgb(0x2f, 0xae, 0x7d));
                g.FillRectangle(lamp, left + k * (cell + 2), y + 4.4f * px, cell, Math.Max(2, px * 0.7f));
            }
        }
    }

    // ---------- разговор

    void Greet()
    {
        _paper.Add("Привет! Я Тропо. Пиши мне в поле снизу: «открой калькулятор», «нет звука», «таймер 10 минут».", Mint);
        if (!_brain.Ready) _paper.Add("Напишешь «ключ», подключим нейросеть. Тогда поговорим, и смогу сам поработать мышью.", Dim);
        Hint("Напиши Тропо…");
        // Прошлый раз выключили посреди шага: Engine расскажет, что вышло на самом деле.
        if (File.Exists(Path.Combine(Kit.Home, "journal.jsonl"))) Start(() =>
        {
            Fixer().Recover();
            return true;
        }, quiet: true);
    }

    void Send()
    {
        if (_voiceTurn != null) return;
        string text = _field.Text.Trim();
        if (_wait != Wait.None)
        {
            _field.Clear();
            Give(text);
            return;
        }
        if (text == "" || _working) return;   // ещё занят: написанное остаётся в поле
        _field.Clear();
        Begin(text);
    }

    void Speak()
    {
        if (_voiceTurn is { } current)
        {
            if (!_recognizing) current.Finish();
            return;
        }
        if (_working || _wait != Wait.None) return;
        if (_field.Text.Trim() != "")
        {
            _paper.Add("Сначала отправь или очисти написанное в поле.", Amber);
            Buttons();
            return;
        }
        if (!Voice.Ready)
        {
            _paper.Add("Для голоса нужен отдельный TinyASR. Пока он не установлен, пиши словами.", Amber);
            Buttons();
            return;
        }
        var turn = new VoiceTurn();
        _voiceTurn = turn;
        _recognizing = _voiceDiscard = false;
        _paper.Busy = "Микрофон открыт. Готово — закончить, Стоп — отменить";
        Mood("listen");
        Buttons();
        new Thread(() => turn.Run(() => Later(() =>
        {
            if (_voiceTurn != turn || _voiceDiscard) return;
            _recognizing = true;
            _paper.Busy = "Разбираю голос, микрофон закрыт";
            Buttons();
        }), (text, error) => Later(() =>
        {
            if (_voiceTurn != turn) return;
            _voiceTurn = null;
            _recognizing = false;
            _paper.Busy = "";
            if (_voiceDiscard) text = error = "";
            if (error != "") _paper.Add(error, Amber);
            if (text != "")
            {
                _field.Text = text; // Только черновик, не вызываем Send, Begin или Give.
                _field.SelectionStart = _field.TextLength;
                _paper.Add("Проверь слова в поле и сам нажми Enter.", Mint);
            }
            Mood(error == "" ? "sleep" : "trouble");
            Buttons();
            if (Visible && !_small) _field.Focus();
        }))) { IsBackground = true, Name = "голос" }.Start();
    }

    void CancelVoice()
    {
        if (_voiceTurn == null) return;
        _voiceDiscard = true;
        _voiceTurn.Cancel();
        // Не запускаем новую запись, пока старая не освободила микрофон.
        _recognizing = true;
        _paper.Busy = "Останавливаю голос";
        Buttons();
    }

    protected override void OnKeyDown(KeyEventArgs e)
    {
        if (e.KeyCode == Keys.Escape && _voiceTurn != null)
        {
            CancelVoice();
            e.SuppressKeyPress = true;
        }
        base.OnKeyDown(e);
    }

    volatile bool _brainBusy;

    void Begin(string text)
    {
        if (_working || _voiceTurn != null) return;
        _brain.Load();   // ключ могли сменить в терминале
        _paper.Wipe();
        _paper.Add("› " + Memory.Hide(text), Dim);
        Start(() =>
        {
            var chat = new Chat(this, _brain, new Memory(Path.Combine(Kit.Home, "memory.json")), new Reach(_reminders), Repair, Drive, () => Chat.Facts(DateTime.Now, Gauges.Words(_rows)), Puzzle);
            return chat.Hear(text);
        });
    }

    void Start(Func<bool> work, bool quiet = false)
    {
        _working = true;
        if (!quiet) Mood("work");
        new Thread(() =>
        {
            bool well = false;
            try { well = work(); }
            catch (Exception e) when (Engine.Known(e)) { Say(e.Message.Trim(), Tone.Warn); }
            _working = _brainBusy = false;
            Later(() =>
            {
                _paper.Busy = "";
                if (!quiet) Mood(well ? "happy" : "trouble");
                Hint("Напиши Тропо…");
                Buttons();
            });
        }) { IsBackground = false, Name = "разговор" }.Start();
        Buttons();
    }

    /// <summary>Починка и установка идут тем же путём, что в терминале: вопрос, запись, шаг, проверка, «отмени».</summary>
    void Repair(Wish wish)
    {
        if (wish.Intent == Intent.Malysh) Say("Я уже тут.");
        else if (wish.Intent == Intent.Help) Say("Пиши обычными словами:\n• открой калькулятор, папку загрузки, сайт\n• громкость 30, пауза, следующий трек\n• таймер 10 минут, напомни через час позвонить\n• нет звука, нет интернета, мало места, проверь компьютер\n• поставь vlc, отмени, история"
            + (_brain.Ready ? "\n• сделай: любое дело в программах, я возьму мышь" : "\n• ключ: подключит нейросеть, тогда поговорим и поработаю мышью"));
        else Fixer().Act(wish);
    }

    Talk Fixer()
    {
        if (_kit == null)
        {
            _kit = new Kit(this, _brain, _gate);
            _kit.Talk.Lost = "Такое пока не умею. Могу открыть программу, папку или сайт, поставить громкость и таймер, починить звук и интернет, поставить программу. Поговорить и поработать мышью смогу со своей нейросетью: «ключ».";
        }
        return _kit.Talk;
    }

    /// <summary>Сам не понял, а своего ключа у человека нет: спрашивает через наш сервер.</summary>
    bool Puzzle(string text) => Fixer().Hear(text);

    Result Drive(string task)
    {
        Later(() =>
        {
            Mood("hands");
            _paper.Wipe();   // разрешение получено: на мониторе теперь само дело
            _paper.Add("› " + task, Dim);
        });
        _brainBusy = true;
        IntPtr me = (IntPtr)Invoke(new Func<IntPtr>(() => Handle));
        using var room = new Room(this, me, _brain.Cancel);
        return new Work(room, (talk, tools) => _brain.Forgotten ? throw new StopException("Ключ забыли в другом окне, поэтому остановился.") : room.Run(() => _brain.Ask(talk, tools)), room.Rest).Run(task);
    }

    void Halt()
    {
        CancelVoice();
        _brain.Cancel();
        if (_wait != Wait.None) Give(null);
    }

    void Give(string? answer)
    {
        if (_wait == Wait.None) return;
        _answer = answer;
        _wait = Wait.None;
        _given.Set();
        Buttons();
    }

    /// <summary>Ждёт ответа человека. Окно закрыли или нажали «Стоп»: null.</summary>
    string? Await(Wait what, string hint)
    {
        if (_closing) return null;
        _given.Reset();
        _wait = what;
        Later(() =>
        {
            if (!Visible) Show();
            if (_small) _small = false;
            Mood(what == Wait.Agree ? "ask" : "listen");
            _paper.Busy = "";
            Hint(hint);
            Buttons();
            _paper.Follow();
        });
        _given.WaitOne();
        Later(() =>
        {
            Mood(_brainBusy ? "hands" : "work");
            Hint("Напиши Тропо…");
        });
        return _answer;
    }

    void Hint(string text)
    {
        if (_field.IsHandleCreated) SendMessage(_field.Handle, 0x1501, new IntPtr(1), text);
        else _field.HandleCreated += (_, _) => SendMessage(_field.Handle, 0x1501, new IntPtr(1), text);
    }

    public void Later(Action act)
    {
        if (!IsHandleCreated || IsDisposed) return;
        try { BeginInvoke(act); }
        catch (InvalidOperationException) { }   // окно как раз закрылось
    }

    public void Say(string text, Tone tone = Tone.Plain) => Later(() =>
    {
        _paper.Busy = "";
        if (text != "") _paper.Add(text, tone switch { Tone.Warn => Amber, Tone.Good => Mint, Tone.Dim => Dim, _ => Pale });
        Buttons();
    });

    void IScreen.Busy(string text) => Later(() => _paper.Busy = text + "…");

    public bool Agree(string question)
    {
        Say(question);
        string? answer = Await(Wait.Agree, "Да или нет?");
        if (Words.Yes(answer)) return true;
        if (answer is { Length: > 0 } && answer.Trim().ToLowerInvariant() is not ("нет" or "ytn" or "no")) Say("Согласие это только слово «да», поэтому считаю ответ за «нет».", Tone.Dim);
        return false;
    }

    public string? Line(string prompt)
    {
        Say(prompt.TrimEnd(' ', ':'));
        return Await(Wait.Line, "Ответь тут…");
    }

    public string Secret(string prompt)
    {
        Say(prompt.TrimEnd(' ', ':'));
        return Await(Wait.Secret, "Вставь сюда…") ?? "";
    }

    // ---------- для снимка

    void Demo(string state)
    {
        _rows = new() { new("Проц", 23), new("Видео", 41, 62, 75, 84), new("Память", 58), new("Диск", 71, 44, 65, 74) };
        _reading = true;
        _spot = null;
        _small = state == "small";
        _mood = state is "ask" or "hands" ? state : state == "small" ? "sleep" : "happy";
        _frame = 1;
        if (state == "ask")
        {
            (_wait, _working) = (Wait.Agree, true);
            _paper.Add("› нет звука", Dim);
            _paper.Add("Звук выключен: значок динамика перечёркнут.\nВключить звук?", Pale);
        }
        else if (state == "hands")
        {
            _working = true;
            _paper.Add("› сделай: посчитай 12 на 34 в калькуляторе", Dim);
            _paper.Busy = "Жму «Равно»…";
        }
        else Greet();
        HandleCreated += (_, _) => Buttons();
        Hint("Напиши Тропо…");
    }

    [DllImport("user32.dll")] static extern int GetDpiForWindow(IntPtr window);
    [DllImport("user32.dll")] static extern bool ReleaseCapture();
    [DllImport("user32.dll")] static extern IntPtr SendMessage(IntPtr window, int message, IntPtr w, IntPtr l);
    [DllImport("user32.dll", CharSet = CharSet.Unicode)] static extern IntPtr SendMessage(IntPtr window, int message, IntPtr w, string l);
}

/// <summary>Монитор малыша: строки разговора, колесо листает, правая кнопка копирует.</summary>
sealed class Paper : Control
{
    readonly List<(string Text, Color Ink)> _rows = new();
    string _busy = "";
    int _top;
    bool _follow;

    public int Edge = 3;

    public Paper()
    {
        SetStyle(ControlStyles.OptimizedDoubleBuffer | ControlStyles.AllPaintingInWmPaint | ControlStyles.UserPaint | ControlStyles.ResizeRedraw, true);
        SetStyle(ControlStyles.Selectable, false);
        AccessibleRole = AccessibleRole.StaticText;
        ContextMenuStrip = new ContextMenuStrip();
        ContextMenuStrip.Items.Add("Копировать", null, (_, _) =>
        {
            try { if (Full) Clipboard.SetText(string.Join(Environment.NewLine, _rows.Select(r => r.Text))); }
            catch (ExternalException) { }   // буфер занят другой программой
        });
    }

    public bool Full => _rows.Count > 0;

    /// <summary>Пошли вопросы и ответы: дальше показываем последнюю строку. Обычный ответ читают с начала, его не листаем.</summary>
    public void Follow()
    {
        _follow = true;
        ToLast();
    }

    public string Busy
    {
        get => _busy;
        set
        {
            if (_busy == value) return;
            _busy = value;
            Invalidate();
        }
    }

    public void Add(string text, Color ink)
    {
        text = string.Join("\n", text.Split('\n').Select(l => l.TrimStart()));   // отступы для широкого терминала здесь только мешают
        _rows.Add((text, ink));
        if (_rows.Count > 200) _rows.RemoveAt(0);
        AccessibleName = string.Join("\n", _rows.Select(r => r.Text));
        if (_follow) ToLast();
        Invalidate();
    }

    public void Wipe()
    {
        _rows.Clear();
        _top = 0;
        _follow = false;
        Busy = "";
        AccessibleName = "";
        Invalidate();
    }

    const TextFormatFlags Wrap = TextFormatFlags.WordBreak | TextFormatFlags.NoPadding | TextFormatFlags.NoPrefix | TextFormatFlags.TextBoxControl;

    int High(string text) => TextRenderer.MeasureText(text, Font, new Size(Width - 3 * Edge, int.MaxValue), Wrap).Height + Edge;
    int Whole => _rows.Sum(r => High(r.Text));
    int Room => Height - (_busy == "" ? 0 : High(_busy));

    /// <summary>Показывает последнюю строку с её начала: в ней вопрос.</summary>
    void ToLast()
    {
        if (_rows.Count == 0) return;
        _top = Math.Max(0, Math.Min(Whole - High(_rows[_rows.Count - 1].Text), Whole - Room));
        Invalidate();
    }

    protected override void OnMouseWheel(MouseEventArgs e)
    {
        base.OnMouseWheel(e);
        _top = Math.Max(0, Math.Min(Whole - Room, _top - e.Delta / 3));
        Invalidate();
    }

    protected override void OnPaint(PaintEventArgs e)
    {
        int whole = Whole, room = Room;
        _top = Math.Max(0, Math.Min(_top, whole - room));
        int y = -_top;
        foreach ((string text, Color ink) in _rows)
        {
            int high = High(text);
            if (y + high > 0 && y < room) TextRenderer.DrawText(e.Graphics, text, Font, new Rectangle(0, y, Width - 3 * Edge, high), ink, Wrap);
            y += high;
        }
        if (whole > room)
        {
            using var thumb = new SolidBrush(Color.FromArgb(0x2f, 0xae, 0x7d));
            int size = Math.Max(4 * Edge, room * room / whole);
            e.Graphics.FillRectangle(thumb, Width - Edge, (room - size) * _top / Math.Max(1, whole - room), Edge, size);
        }
        if (_busy == "") return;
        using var back = new SolidBrush(BackColor);
        e.Graphics.FillRectangle(back, 0, room, Width, Height - room);
        TextRenderer.DrawText(e.Graphics, _busy, Font, new Rectangle(0, room, Width - 3 * Edge, Height - room), Color.FromArgb(0xff, 0xd4, 0x79), Wrap);
    }
}
