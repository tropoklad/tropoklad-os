using System;
using System.Collections.Generic;
using System.ComponentModel;
using System.Diagnostics;
using System.Drawing;
using System.Drawing.Drawing2D;
using System.Drawing.Imaging;
using System.IO;
using System.Linq;
using System.Runtime.InteropServices;
using System.Threading;
using System.Threading.Tasks;
using System.Windows.Automation;
using System.Windows.Forms;

namespace Tropo.Terminal.Malysh;

/// <summary>Клавиши, которые агент знает. Других у него нет: ни Win, ни Alt+F4, ни Ctrl+Enter.</summary>
public static class Grip
{
    public static readonly Dictionary<string, int[]> Keys = new()
    {
        ["enter"] = new[] { 0x0D }, ["space"] = new[] { 0x20 }, ["tab"] = new[] { 0x09 }, ["shift+tab"] = new[] { 0x10, 0x09 }, ["esc"] = new[] { 0x1B },
        ["backspace"] = new[] { 0x08 }, ["delete"] = new[] { 0x2E }, ["up"] = new[] { 0x26 }, ["down"] = new[] { 0x28 }, ["left"] = new[] { 0x25 }, ["right"] = new[] { 0x27 },
        ["home"] = new[] { 0x24 }, ["end"] = new[] { 0x23 }, ["pageup"] = new[] { 0x21 }, ["pagedown"] = new[] { 0x22 },
        ["ctrl+a"] = new[] { 0x11, 0x41 }, ["ctrl+c"] = new[] { 0x11, 0x43 }, ["ctrl+v"] = new[] { 0x11, 0x56 }, ["ctrl+z"] = new[] { 0x11, 0x5A }, ["ctrl+y"] = new[] { 0x11, 0x59 },
        ["ctrl+f"] = new[] { 0x11, 0x46 }, ["ctrl+s"] = new[] { 0x11, 0x53 }, ["ctrl+n"] = new[] { 0x11, 0x4E }, ["ctrl+t"] = new[] { 0x11, 0x54 },
    };
}

/// <summary>
/// Стол человека для агента. Мышь и клавиши настоящие, поэтому перед каждым шагом смотрим, не взялся ли за них сам человек.
/// Видит только ту программу, в которой идёт работа: остальные окна закрашивает ещё до снимка.
/// </summary>
sealed class Room : IRoom
{
    const int Most = 350;

    readonly IScreen _screen;
    readonly IntPtr _pet;
    readonly Action _cancel;
    readonly Apps _apps = new();
    readonly Pointer _pointer;
    readonly int _me = Process.GetCurrentProcess().Id;
    Watch _watch;
    double _drift;
    /// <summary>Программа, в которой работаем. Чужое окно, что выскочило вперёд само, агенту не показываем.</summary>
    string _exe = "";

    /// <param name="pet">Окно малыша: в снимок не попадает, а щелчки, когда надо, проходят сквозь него.</param>
    /// <param name="cancel">Обрывает запрос к нейросети.</param>
    public Room(IScreen screen, IntPtr pet, Action cancel)
    {
        _screen = screen;
        _pet = pet;
        _cancel = cancel;
        _watch = Settle();
        _pointer = new Pointer(Cursor.Position);
    }

    public Rectangle Screen => SystemInformation.VirtualScreen;

    public void Dispose()
    {
        _pointer.Dispose();
        Win.Pass(_pet, false);
        Layer.Secret(_pet, false);
    }

    // ---------- человек рядом

    /// <summary>Ввод, которым отправили просьбу или ответили на вопрос, ещё заканчивается: ждём тишины.</summary>
    static Watch Settle()
    {
        for (var clock = Stopwatch.StartNew(); clock.ElapsedMilliseconds < 3000 && unchecked(Environment.TickCount - Win.LastInput()) < 300;) Thread.Sleep(20);
        Win.Pressed(Escape);
        return new Watch(Win.LastInput(), Cursor.Position);
    }

    const int Escape = 0x1B;

    void Tick()
    {
        Application.DoEvents();
        Thread.Sleep(10);
        if (_watch.Touched(Win.LastInput(), Cursor.Position)) throw Stopped();
        // Вопрос о правах Windows показывает на отдельном столе, туда программам нельзя.
        if (Win.Locked) throw new StopException("Windows сама что-то спрашивает. Ответь ей, я туда не лезу.");
    }

    static StopException Stopped() => new(Win.Pressed(Escape) ? "Остановился: ты нажал Esc." : "Остановился: ты взялся за мышь или клавиши. Дальше ты сам. Продолжить: повтори просьбу.");

    /// <summary>
    /// Свой ввод Windows записывает туда же, куда и ввод человека. Поэтому после каждого своего нажатия берём новую точку отсчёта.
    /// </summary>
    void Own(Action input)
    {
        if (_watch.Touched(Win.LastInput(), Cursor.Position)) throw Stopped();
        int before = Win.LastInput();
        input();
        // Время ввода Windows обновляет чуть позже самого ввода: ждём, иначе приняли бы своё нажатие за чужое.
        for (var clock = Stopwatch.StartNew(); clock.ElapsedMilliseconds < 5 || Win.LastInput() == before && clock.ElapsedMilliseconds < 30;) Thread.Sleep(1);
        _watch = new Watch(Win.LastInput(), Cursor.Position);
    }

    /// <summary>Пауза, в которой человек по-прежнему главный.</summary>
    public void Rest(int milliseconds) => Wait(milliseconds);

    void Wait(int milliseconds)
    {
        for (var clock = Stopwatch.StartNew(); clock.ElapsedMilliseconds < milliseconds;) Tick();
    }

    /// <summary>Делает долгое дело в стороне, а сам в это время следит за человеком.</summary>
    public T Run<T>(Func<T> work)
    {
        Tick();
        Task<T> task = Task.Run(work);
        try { while (!task.IsCompleted) Tick(); }
        catch (StopException)
        {
            _cancel();
            throw;
        }
        return task.GetAwaiter().GetResult();
    }

    public void Say(string text)
    {
        _screen.Busy(text);
        // Пока думает, подпись у курсора только закрывала бы то, что под ней. Слова есть на мониторе.
        _pointer.Say(text is "Думаю" or "Жду" ? "" : text);
        Tick();
    }

    public bool Agree(string question, Rectangle? box)
    {
        _pointer.Say("Жду твоего ответа");
        if (box is { Width: > 0, Height: > 0 } place) _pointer.Outline(place, 255);
        bool yes = _screen.Agree(question);
        _pointer.Clear();
        _watch = Settle();
        _drift = 0;
        _pointer.Place(Cursor.Position);
        if (yes && Mine().FirstOrDefault() is { } pane) Raise(pane);
        return yes;
    }

    // ---------- окна

    static bool Same(string one, string two) => one.Equals(two, StringComparison.OrdinalIgnoreCase);

    static bool Real(Pane pane) => !pane.Through && pane.Kind is not ("Shell_TrayWnd" or "Shell_SecondaryTrayWnd" or "Progman" or "WorkerW");

    /// <summary>Окна рабочей программы сверху вниз. Вперёд ставим то, что сейчас под вводом.</summary>
    List<Pane> Mine() => _exe == "" ? new() : Win.Panes().Where(p => Real(p) && Same(p.Exe, _exe)).ToList();

    Pane? Main()
    {
        List<Pane> mine = Mine();
        IntPtr front = Win.Foreground;
        return mine.FirstOrDefault(p => p.Handle == front) ?? mine.FirstOrDefault(p => p.Box.Width > 150 && p.Box.Height > 80);
    }

    bool Raise(Pane pane)
    {
        bool up = false;
        Own(() => up = Win.Raise(pane.Handle));
        return up;
    }

    /// <summary>Рабочее окно впереди. Ввод иначе ушёл бы в чужую программу.</summary>
    Pane Front()
    {
        if (Win.Front() is { } front && Same(front.Exe, _exe)) return front;
        Pane pane = Main() ?? throw new StopException("Окно, в котором я работал, закрылось. Остановился.");
        if (!Raise(pane)) throw new StopException("Окно, в котором я работал, не выходит вперёд. Остановился.");
        return pane;
    }

    public Result Start(string name)
    {
        List<App> found = Run(() => _apps.Find(name));
        var (app, no) = Pick(found);
        if (app == null) return no!;
        Say("Открываю " + app.Name);
        return Open(() => Apps.Start(app));
    }

    /// <summary>Что из найденного запускать. Запрет смотрим до запуска: иначе окно командной строки откроется и останется на столе.</summary>
    public static (App? App, Result? No) Pick(List<App> found)
    {
        if (found.Count == 0) return (null, new("такой программы на компьютере нет", false));
        List<App> free = found.Where(a => Permit.Start(a) == "").ToList();
        if (free.Count == 0) return (null, new(Permit.Start(found[0]), false, human: true));
        return found.Count == 1 ? (free[0], null) : (null, new("подходит несколько, назови точно: " + string.Join(", ", free.Take(6).Select(a => a.Name)), false));
    }

    public Result Site(string address)
    {
        Say("Открываю " + new Uri(address).Host);
        return Open(() => Process.Start(new ProcessStartInfo(address) { UseShellExecute = true })?.Dispose());
    }

    Result Open(Action start)
    {
        List<Pane> before = Win.Panes();
        Pane? old = Win.Front();
        Pane? shown = Run(() =>
        {
            start();
            for (var clock = Stopwatch.StartNew(); clock.Elapsed.TotalSeconds < 15; Thread.Sleep(150))
            {
                if (Win.Panes().FirstOrDefault(p => Real(p) && p.Process != _me && p.Box.Width > 150 && p.Box.Height > 80 && before.All(b => b.Handle != p.Handle)) is { } fresh) return fresh;
                if (Win.Front() is { } now && Real(now) && now.Process != _me && (now.Handle != old?.Handle || now.Title != old.Title)) return now;
            }
            return null;
        });
        if (shown == null) return new("открыть попросил, но окна не видно. Посмотри список открытых и switch_to", false);
        Result entered = Enter(shown);
        Wait(900);   // первые мгновения окно ещё рисуется
        return entered;
    }

    public Result Take(string program)
    {
        string name = program.Trim().ToLowerInvariant();
        Pane? pane = name == "" ? null : Win.Panes().FirstOrDefault(p => Real(p) && p.Process != _me && p.Program == name && p.Box.Width > 150 && p.Box.Height > 80);
        return pane == null ? new("такая программа не открыта. Открыты: " + string.Join(", ", Opened()), false) : Enter(pane);
    }

    Result Enter(Pane pane)
    {
        string no = Permit.Enter(pane.Exe, Win.Elevated(pane.Process));
        if (no != "") return new(no, false, human: true);
        _exe = pane.Exe;
        if (!Raise(pane)) return new("окно не вышло вперёд", false);
        Wait(200);
        return new("");
    }

    string[] Opened() => Win.Panes().Where(p => Real(p) && p.Process != _me && p.Title != "" && p.Box.Width > 150 && p.Box.Height > 80 && Permit.Enter(p.Exe, Win.Elevated(p.Process)) == "")
        .Select(p => p.Program).Distinct().Take(20).ToArray();

    // ---------- глаза

    public View Look(bool allowPicture, IntPtr pictureWindow, View? failedPicture)
    {
        if (_exe != "") Wait(450);   // программа отвечает на нажатие не сразу
        if (Main() is not { } main)
        {
            _exe = "";
            return new View { Open = Opened() };
        }
        Front();
        // Меню и выпавшие списки это отдельные окна поверх главного.
        List<Pane> panes = Mine(), seen = panes.TakeWhile(p => p.Handle != main.Handle).Take(3).Append(main).ToList();
        var view = new View { Exe = _exe, Title = main.Title, Window = main.Handle, Area = Rectangle.Intersect(seen.Select(p => p.Box).Aggregate(Rectangle.Union), Screen) };
        bool[] whole = { true };
        view.Things = Run(() => seen.SelectMany(p => Read(p, view.Area, whole)).OrderBy(t => t.Password ? 0 : 1).Take(Most).ToList());   // пароль не должен потеряться за концом списка
        // Рядом с паролем снимок не делаем вовсе. Окно не дочитали: пароля могли и не заметить.
        PicturePolicy.Capture(view, allowPicture, pictureWindow != IntPtr.Zero && main.Handle == pictureWindow, failedPicture, whole[0], () =>
        {
            // Отказ GDI+ (включая нехватку памяти) не должен ронять работу по списку.
            try { return Picture(view.Area, seen); }
            catch (Exception e) when (e is ExternalException or ArgumentException or InvalidOperationException or OutOfMemoryException or NotSupportedException)
            { return new byte[0]; }
        });
        return view;
    }

    static readonly string[] Kinds = Permit.Pressable.Concat(new[] { "Text", "StatusBar", "Header", "TitleBar" }).ToArray();

    static readonly Lazy<Condition> Worth = new(() => new AndCondition(
        new PropertyCondition(AutomationElement.IsOffscreenProperty, false),
        new OrCondition(Kinds.Select(k => (Condition)new PropertyCondition(AutomationElement.ControlTypeProperty, (ControlType)typeof(ControlType).GetField(k).GetValue(null))).ToArray())));

    static readonly Condition Hidden = new AndCondition(new PropertyCondition(AutomationElement.IsPasswordProperty, true), new PropertyCondition(AutomationElement.IsOffscreenProperty, false));

    static List<Thing> Read(Pane pane, Rectangle area, bool[] whole)
    {
        var found = new List<Thing>();
        try
        {
            var cache = new CacheRequest { AutomationElementMode = AutomationElementMode.Full };
            foreach (AutomationProperty property in Live.Properties) cache.Add(property);
            AutomationElement window = AutomationElement.FromHandle(pane.Handle);
            // Поле пароля ищем отдельно: в длинном списке оно могло бы не поместиться.
            if (window.FindFirst(TreeScope.Descendants, Hidden) is { } password) found.Add(new Live(password, pane.Exe));
            using (cache.Activate())
            {
                AutomationElementCollection elements = window.FindAll(TreeScope.Descendants, Worth.Value);
                // Берём заголовок из того же кэша, второго обхода UI Automation нет.
                Rectangle titleBox = Rectangle.Empty;
                foreach (AutomationElement element in elements)
                    if (element.Cached.ControlType == ControlType.TitleBar && element.Cached.BoundingRectangle is System.Windows.Rect r
                        && !r.IsEmpty && !double.IsInfinity(r.Width) && !double.IsInfinity(r.Height))
                    {
                        titleBox = new((int)r.X, (int)r.Y, (int)r.Width, (int)r.Height);
                        break;
                    }
                foreach (AutomationElement element in elements)
                {
                    if (element.Cached.ControlType == ControlType.TitleBar) continue;
                    // Список полон, но поле с паролем на виду ищем до конца.
                    if (found.Count >= Most && !Permit.Private((element.Cached.ControlType?.ProgrammaticName ?? "").Replace("ControlType.", ""), element.Cached.Name ?? "")) continue;
                    var thing = new Live(element, pane.Exe, cached: true);
                    thing.TitleBar = !titleBox.IsEmpty && titleBox.Contains(thing.Box);
                    if (thing.Box.Width > 1 && thing.Box.Height > 1 && thing.Box.IntersectsWith(area)) found.Add(thing);
                }
            }
        }
        catch (Exception e) when (Gone(e)) { whole[0] = false; }   // окно закрылось, пока читали: увидим в следующий раз
        return found;
    }

    /// <summary>
    /// Снимок рабочего окна. Просим само окно нарисовать себя: чужих окон, малыша и курсора на нём нет вовсе.
    /// Не все программы так умеют, тогда снимаем экран и чужое закрашиваем.
    /// </summary>
    byte[] Picture(Rectangle area, List<Pane> panes)
    {
        using var shot = new Bitmap(area.Width, area.Height, PixelFormat.Format24bppRgb);
        using (Graphics canvas = Graphics.FromImage(shot))
        {
            canvas.Clear(Color.Gray);
            foreach (Pane pane in Enumerable.Reverse(panes))
            {
                using Bitmap? own = Win.Draw(pane);
                if (own == null) return Screenshot(area);
                canvas.DrawImageUnscaled(own, pane.Box.X - area.X, pane.Box.Y - area.Y);
            }
        }
        return Pack(shot);
    }

    byte[] Screenshot(Rectangle area)
    {
        using var shot = new Bitmap(area.Width, area.Height, PixelFormat.Format24bppRgb);
        Hide(true);
        try
        {
            Win.Frame();
            // Чужие окна закрашиваем по списку, снятому прямо перед снимком: сами в кадр они не попадут.
            List<Rectangle> strangers = Win.Panes().TakeWhile(p => p.Handle != Win.Foreground || !Same(p.Exe, _exe)).Where(p => !p.Through && p.Process != _me && !Same(p.Exe, _exe)).Select(p => p.Box).ToList();
            using Graphics canvas = Graphics.FromImage(shot);
            canvas.CopyFromScreen(area.Location, Point.Empty, area.Size);
            foreach (Rectangle box in strangers) canvas.FillRectangle(Brushes.Gray, box.X - area.X, box.Y - area.Y, box.Width, box.Height);
            // Меню бывает шире окна, и рядом с ним в кадр попал бы стол с тем, что под ним.
            using var outside = new Region(new Rectangle(Point.Empty, area.Size));
            foreach (Pane pane in Mine()) outside.Exclude(new Rectangle(pane.Box.X - area.X, pane.Box.Y - area.Y, pane.Box.Width, pane.Box.Height));
            canvas.FillRegion(Brushes.Gray, outside);
        }
        catch (Win32Exception) { return new byte[0]; }
        finally { Hide(false); }
        return Pack(shot);
    }

    void Hide(bool on)
    {
        _pointer.Secret(on);
        Layer.Secret(_pet, on);
    }

    /// <summary>Уменьшает до размера, который нейросети видят целиком, и жмёт в JPEG.</summary>
    static byte[] Pack(Bitmap shot)
    {
        double scale = Math.Min(1, Math.Min(1568.0 / Math.Max(shot.Width, shot.Height), Math.Sqrt(1.15e6 / ((double)shot.Width * shot.Height))));
        using var small = new Bitmap(Math.Max(1, (int)(shot.Width * scale)), Math.Max(1, (int)(shot.Height * scale)), PixelFormat.Format24bppRgb);
        using (Graphics canvas = Graphics.FromImage(small))
        {
            canvas.InterpolationMode = InterpolationMode.HighQualityBicubic;
            canvas.PixelOffsetMode = PixelOffsetMode.HighQuality;
            canvas.DrawImage(shot, 0, 0, small.Width, small.Height);
        }
        using var packed = new MemoryStream();
        using var options = new EncoderParameters(1);
        options.Param[0] = new EncoderParameter(System.Drawing.Imaging.Encoder.Quality, 80L);
        small.Save(packed, ImageCodecInfo.GetImageEncoders().First(c => c.FormatID == ImageFormat.Jpeg.Guid), options);
        return packed.ToArray();
    }

    public Thing? Again(Thing thing) => Run(() => Try(() =>
    {
        var now = new Live(((Live)thing).Element, thing.Program);
        return now.Name == thing.Name && now.Kind == thing.Kind && now.Box.Width > 1 && now.Box.Height > 1 && !now.Element.Current.IsOffscreen ? now : null;
    }));

    public Thing? Under(Point at)
    {
        // Малыш сидит поверх окон: смотрим сквозь него.
        Win.Pass(_pet, true);
        try
        {
            return Run(() => Try(() =>
            {
                AutomationElement? element = AutomationElement.FromPoint(new System.Windows.Point(at.X, at.Y));
                Live? first = null;
                // Внутри кнопки часто лежит картинка или надпись: ищем саму кнопку.
                for (int step = 0; element != null && step < 5; step++, element = TreeWalker.ControlViewWalker.GetParent(element))
                {
                    var thing = new Live(element, _exe);
                    first ??= thing;
                    if (Permit.Pressable.Contains(thing.Kind)) return thing;
                }
                return first;
            }));
        }
        finally { Win.Pass(_pet, false); }
    }

    public Thing? Focus() => Run(() => Try(() => Win.Front() is { } front && Same(front.Exe, _exe) && AutomationElement.FocusedElement is { } element ? new Live(element, _exe) { Lines = Long(element, front.Kind) } : null));

    /// <summary>Поле на несколько строк. Страница в браузере и в программах на его основе тоже зовётся документом, а поля сайтов Windows не различает: там отвечаем «нет».</summary>
    static bool Long(AutomationElement element, string window)
    {
        if (window.StartsWith("Chrome", StringComparison.Ordinal) || window.StartsWith("Mozilla", StringComparison.Ordinal)) return false;
        if (element.Current.ControlType == ControlType.Document) return true;
        return element.Current.ControlType == ControlType.Edit && element.Current.NativeWindowHandle is not 0 and var handle && Win.Multiline(new IntPtr(handle));
    }

    static Live? Try(Func<Live?> look)
    {
        try { return look(); }
        catch (Exception e) when (Gone(e)) { return null; }
    }

    static bool Gone(Exception e) => e is ElementNotAvailableException or ElementNotEnabledException or COMException or InvalidOperationException or TimeoutException or Win32Exception or ArgumentException;

    // ---------- руки

    void Glide(Point end)
    {
        Point from = Cursor.Position;
        double dx = end.X - from.X, dy = end.Y - from.Y, far = Math.Sqrt(dx * dx + dy * dy), time = Math.Max(250, Math.Min(800, 250 + far * 0.4));
        for (var clock = Stopwatch.StartNew(); ;)
        {
            double t = Math.Min(1, clock.ElapsedMilliseconds / time), eased = t * t * (3 - 2 * t);
            var at = new Point((int)Math.Round(from.X + dx * eased), (int)Math.Round(from.Y + dy * eased));
            Own(() => Win.MouseTo(at));
            // Мышь не там, куда её поставили: значит, её ведёт ещё и человек.
            Point real = Cursor.Position;
            _drift = _drift * 0.9 + Math.Abs(real.X - at.X) + Math.Abs(real.Y - at.Y);
            if (_drift > 25) throw Stopped();
            _pointer.Place(real);
            Tick();
            if (t >= 1) return;
        }
    }

    public bool Click(Rectangle box, bool twice, bool right)
    {
        Front();
        box = Rectangle.Intersect(box, Screen);
        var at = new Point(box.Left + box.Width / 2, box.Top + box.Height / 2);
        Glide(at);
        Wait(120);
        Win.Pass(_pet, true);
        try
        {
            if (Win.At(at) is not { } under || !Same(under.Exe, _exe)) return false;
            Own(() =>
            {
                for (int i = 0; i < (twice ? 2 : 1); i++)
                {
                    Win.Button(right, true);
                    Thread.Sleep(40);
                    Win.Button(right, false);
                    Thread.Sleep(60);
                }
            });
        }
        finally { Win.Pass(_pet, false); }
        for (var clock = Stopwatch.StartNew(); clock.ElapsedMilliseconds < 250; Tick()) _pointer.Ring(Math.Max(0.01, clock.ElapsedMilliseconds / 250.0));
        _pointer.Ring(0);
        return true;
    }

    public void Type(string text)
    {
        IntPtr window = Front().Handle;
        foreach (char letter in text)
        {
            // Окно сменилось посреди слова: остаток ушёл бы в чужое.
            if (Win.Foreground != window) throw new StopException("Пока я печатал, вперёд вышло другое окно. Остановился.");
            Own(() =>
            {
                if (letter == '\n') Win.Chord(0x0D);
                else Win.Letter(letter);
            });
            Tick();
        }
    }

    public void Key(string key)
    {
        Front();
        Own(() => Win.Chord(Grip.Keys[key]));
        if (key == "esc") Win.Pressed(Escape);
        Wait(100);
    }

    public long Copied() => Win.GetClipboardSequenceNumber();

    public void Scroll(bool down)
    {
        Rectangle box = Rectangle.Intersect(Front().Box, Screen);
        var middle = new Point(box.Left + box.Width / 2, box.Top + box.Height / 2);
        // Колесо крутит то, что под мышью. Она уже в окне: значит, над нужным местом.
        if (Win.At(Cursor.Position) is not { } under || !Same(under.Exe, _exe)) Glide(middle);
        for (int i = 0; i < 5; i++)
        {
            Own(() => Win.Wheel(down ? -1 : 1));
            Wait(40);
        }
    }

    /// <summary>Кнопка или надпись настоящей программы.</summary>
    sealed class Live : Thing
    {
        public static readonly AutomationProperty[] Properties =
        {
            AutomationElement.NameProperty, AutomationElement.ControlTypeProperty, AutomationElement.AutomationIdProperty, AutomationElement.BoundingRectangleProperty, AutomationElement.IsPasswordProperty,
            AutomationElement.IsEnabledProperty, AutomationElement.HasKeyboardFocusProperty, ValuePattern.ValueProperty, TogglePattern.ToggleStateProperty, SelectionItemPattern.IsSelectedProperty,
        };

        public Live(AutomationElement element, string program, bool cached = false) : this(element, program, Ask(element, cached)) { }

        Live(AutomationElement element, string program, Func<AutomationProperty, object?> get)
            : base(program, (get(AutomationElement.ControlTypeProperty) as ControlType)?.ProgrammaticName.Replace("ControlType.", "") ?? "", get(AutomationElement.AutomationIdProperty) as string ?? "",
                get(AutomationElement.NameProperty) as string ?? "", Whole(get(AutomationElement.BoundingRectangleProperty)), get(AutomationElement.IsPasswordProperty) as bool? == true)
        {
            Element = element;
            Can = get(AutomationElement.IsEnabledProperty) as bool? != false;
            Focus = get(AutomationElement.HasKeyboardFocusProperty) as bool? == true;
            if (Password) return;   // значение такого поля не читаем вовсе
            Text = get(ValuePattern.ValueProperty) as string ?? "";
            ToggleState? state = get(TogglePattern.ToggleStateProperty) as ToggleState?;
            On = state == ToggleState.On || get(SelectionItemPattern.IsSelectedProperty) as bool? == true;
            Off = state == ToggleState.Off;
            if (Text == "" && Kind is "Document" or "Edit") Text = Body(element);
        }

        public AutomationElement Element { get; }

        static Func<AutomationProperty, object?> Ask(AutomationElement element, bool cached) => property =>
        {
            object? value = cached ? element.GetCachedPropertyValue(property, true) : element.GetCurrentPropertyValue(property, true);
            return value == AutomationElement.NotSupported ? null : value;
        };

        static string Body(AutomationElement element)
        {
            try { return element.TryGetCurrentPattern(TextPattern.Pattern, out object text) ? ((TextPattern)text).DocumentRange.GetText(1500) : ""; }
            catch (Exception e) when (Gone(e)) { return ""; }
        }

        static Rectangle Whole(object? box) => box is not System.Windows.Rect r || r.IsEmpty || double.IsInfinity(r.Width) ? Rectangle.Empty : new((int)r.X, (int)r.Y, (int)r.Width, (int)r.Height);
    }
}
