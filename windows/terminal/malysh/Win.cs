using System;
using System.Collections.Generic;
using System.ComponentModel;
using System.Drawing;
using System.IO;
using System.Linq;
using System.Runtime.InteropServices;
using System.Text;
using System.Threading;
using System.Windows.Forms;

namespace Tropo.Terminal.Malysh;

/// <summary>Окно на столе человека.</summary>
sealed class Pane
{
    public IntPtr Handle;
    public int Process;
    public string Exe = "", Kind = "", Title = "";
    public Rectangle Box;
    /// <summary>Прозрачная накладка вроде счётчика кадров: щелчки проходят насквозь.</summary>
    public bool Through;

    /// <summary>Имя программы без пути: «chrome».</summary>
    public string Program => Path.GetFileNameWithoutExtension(Exe).ToLowerInvariant();
}

/// <summary>Окна Windows и ввод: всё, что идёт мимо .NET.</summary>
static class Win
{
    /// <summary>Видимые окна сверху вниз.</summary>
    public static List<Pane> Panes()
    {
        var found = new List<Pane>();
        EnumWindows((window, _) =>
        {
            if (Read(window) is { } pane) found.Add(pane);
            return true;
        }, IntPtr.Zero);
        return found;
    }

    public static Pane? Front() => Read(GetForegroundWindow());

    static Pane? Read(IntPtr window)
    {
        if (window == IntPtr.Zero || !IsWindowVisible(window) || IsIconic(window)) return null;
        if (DwmGetWindowAttribute(window, 14, out int cloaked, 4) == 0 && cloaked != 0) return null;
        if (DwmGetWindowAttribute(window, 9, out Box box, 16) != 0 && !GetWindowRect(window, out box)) return null;
        if (box.Right <= box.Left || box.Bottom <= box.Top) return null;
        var kind = new StringBuilder(256);
        GetClassName(window, kind, kind.Capacity);
        var title = new StringBuilder(256);
        GetWindowText(window, title, title.Capacity);
        IntPtr inner = window;
        // Программы из Магазина живут внутри чужой рамки: нужен хозяин начинки, а не рамки.
        if (kind.ToString() == "ApplicationFrameWindow" && FindWindowEx(window, IntPtr.Zero, "Windows.UI.Core.CoreWindow", null) is var core && core != IntPtr.Zero) inner = core;
        GetWindowThreadProcessId(inner, out int process);
        return new Pane { Handle = window, Process = process, Exe = Owner(process), Through = (GetWindowLong(window, -20) & 0x20) != 0, Kind = kind.ToString(), Title = title.ToString(), Box = Rectangle.FromLTRB(box.Left, box.Top, box.Right, box.Bottom) };
    }

    /// <summary>Окно рисует само себя. Не умеет или масштаб у него свой: null.</summary>
    public static Bitmap? Draw(Pane pane)
    {
        if (!GetWindowRect(pane.Handle, out Box all) || GetDpiForWindow(pane.Handle) is var dpi && GetDpiForMonitor(MonitorFromWindow(pane.Handle, 2), 0, out int real, out _) == 0 && dpi != real) return null;
        if (!PicturePolicy.CanDraw(all.Right - all.Left, all.Bottom - all.Top)) return null;
        using var whole = new Bitmap(all.Right - all.Left, all.Bottom - all.Top, System.Drawing.Imaging.PixelFormat.Format32bppRgb);
        using (Graphics canvas = Graphics.FromImage(whole))
        {
            IntPtr dc = canvas.GetHdc();
            bool drawn = PrintWindow(pane.Handle, dc, 2);
            canvas.ReleaseHdc(dc);
            if (!drawn) return null;
        }
        // Вокруг окна у Windows невидимая кайма: оставляем только то, что видит человек.
        Rectangle seen = Rectangle.Intersect(new Rectangle(pane.Box.Left - all.Left, pane.Box.Top - all.Top, pane.Box.Width, pane.Box.Height), new Rectangle(Point.Empty, whole.Size));
        if (seen.Width <= 0 || seen.Height <= 0) return null;
        // Игры и плееры вместо себя рисуют пустоту.
        Color first = whole.GetPixel(seen.Left + seen.Width / 2, seen.Top + seen.Height / 2);
        bool empty = true;
        for (int i = 1; i < 40 && empty; i++)
            for (int j = 1; j < 40 && empty; j++) empty = whole.GetPixel(seen.Left + seen.Width * i / 40, seen.Top + seen.Height * j / 40) == first;
        return empty ? null : whole.Clone(seen, whole.PixelFormat);
    }

    static string Owner(int process)
    {
        IntPtr handle = OpenProcess(0x1000, false, process);
        if (handle == IntPtr.Zero) return "";
        try
        {
            var path = new StringBuilder(1024);
            int size = path.Capacity;
            return QueryFullProcessImageName(handle, 0, path, ref size) ? path.ToString() : "";
        }
        finally { CloseHandle(handle); }
    }

    static readonly Lazy<bool> Me = new(() => Raised(System.Diagnostics.Process.GetCurrentProcess().Id));

    /// <summary>Программа с большими правами, чем у нас: Windows не пускает туда ввод. Не узнали: считаем, что да.</summary>
    public static bool Elevated(int process) => !Me.Value && Raised(process);

    static bool Raised(int process)
    {
        IntPtr handle = OpenProcess(0x1000, false, process), token = IntPtr.Zero;
        try
        {
            return handle == IntPtr.Zero || !OpenProcessToken(handle, 8, out token) || !GetTokenInformation(token, 20, out int raised, 4, out _) || raised != 0;
        }
        finally
        {
            if (token != IntPtr.Zero) CloseHandle(token);
            if (handle != IntPtr.Zero) CloseHandle(handle);
        }
    }

    public static bool Raise(IntPtr window)
    {
        if (GetForegroundWindow() == window) return true;
        // Вперёд Windows пускает того, кто последним что-то нажимал. Пустое движение мыши за нажатие считается.
        Send(Mouse(0));
        SetForegroundWindow(window);
        for (int i = 0; i < 20 && GetForegroundWindow() != window; i++) Thread.Sleep(25);
        return GetForegroundWindow() == window;
    }

    public static IntPtr Foreground => GetForegroundWindow();
    public static Pane? At(Point at) => Read(GetAncestor(WindowFromPoint(at), 2));

    /// <summary>Щелчки проходят сквозь окно, пока агент нажимает то, что под ним.</summary>
    public static void Pass(IntPtr window, bool on)
    {
        int style = GetWindowLong(window, -20);
        SetWindowLong(window, -20, on ? style | 0x20 : style & ~0x20);
    }

    /// <summary>Ждёт, пока Windows нарисует следующий кадр.</summary>
    public static void Frame()
    {
        DwmFlush();
        DwmFlush();
    }

    /// <summary>Игра, показ или фильм на весь экран: малыш не должен висеть поверх.</summary>
    public static bool FullScreen => SHQueryUserNotificationState(out int state) == 0 && state is 3 or 4;

    public static int LastInput()
    {
        var last = new Last { Size = 8 };
        return GetLastInputInfo(ref last) ? last.Time : 0;
    }

    /// <summary>Вопрос о правах Windows показывает на отдельном столе, туда программам нельзя.</summary>
    public static bool Locked
    {
        get
        {
            IntPtr desktop = OpenInputDesktop(0, false, 1);
            if (desktop == IntPtr.Zero) return true;
            CloseDesktop(desktop);
            return false;
        }
    }

    public static bool Pressed(int key) => (GetAsyncKeyState(key) & 0x8001) != 0;

    // ---------- ввод

    public static void MouseTo(Point at)
    {
        Rectangle all = SystemInformation.VirtualScreen;
        int Whole(int value, int start, int size) => (int)Math.Round(((value - start) * 65536.0 + 32768) / size);
        Send(Mouse(0x1 | 0x8000 | 0x4000, Whole(at.X, all.Left, all.Width), Whole(at.Y, all.Top, all.Height)));
    }

    public static void Button(bool right, bool down)
    {
        // Левша поменял кнопки местами: жмём ту, что для Windows главная.
        if (SystemInformation.MouseButtonsSwapped) right = !right;
        Send(Mouse(right ? down ? 0x8 : 0x10 : down ? 0x2 : 0x4));
    }

    public static void Wheel(int notches) => Send(Mouse(0x800, data: notches * 120));

    public static void Key(int key, bool down)
    {
        bool extra = key is >= 0x21 and <= 0x28 or 0x2D or 0x2E or 0x5B or >= 0xAD and <= 0xB7;
        Send(new Packet { Kind = 1, Key = new KeyPart { Code = (short)key, Scan = (short)MapVirtualKey(key, 0), Flags = (extra ? 1 : 0) | (down ? 0 : 2) } });
    }

    public static void Chord(params int[] keys)
    {
        try
        {
            foreach (int key in keys) Key(key, true);
            Thread.Sleep(30);
        }
        finally { foreach (int key in keys.Reverse()) Key(key, false); }
    }

    public static void Letter(char letter)
    {
        Send(new Packet { Kind = 1, Key = new KeyPart { Scan = (short)letter, Flags = 4 } }, new Packet { Kind = 1, Key = new KeyPart { Scan = (short)letter, Flags = 6 } });
    }

    static Packet Mouse(int flags, int x = 0, int y = 0, int data = 0) => new() { Mouse = new MousePart { X = x, Y = y, Data = data, Flags = flags } };

    static void Send(params Packet[] packets)
    {
        if (SendInput(packets.Length, packets, Marshal.SizeOf(typeof(Packet))) != packets.Length) throw new StopException("Windows не дала мне мышь и клавиши. Так бывает, когда впереди окно с правами администратора.");
    }

    [StructLayout(LayoutKind.Sequential)]
    struct MousePart { public int X, Y, Data, Flags, Time; public IntPtr Extra; }

    [StructLayout(LayoutKind.Sequential)]
    struct KeyPart { public short Code, Scan; public int Flags, Time; public IntPtr Extra; }

    [StructLayout(LayoutKind.Explicit)]
    struct Union { [FieldOffset(0)] public MousePart Mouse; [FieldOffset(0)] public KeyPart Key; }

    [StructLayout(LayoutKind.Sequential)]
    struct Packet
    {
        public int Kind;
        Union _data;
        public MousePart Mouse { set => _data.Mouse = value; }
        public KeyPart Key { set => _data.Key = value; }
    }

    [StructLayout(LayoutKind.Sequential)]
    struct Last { public int Size, Time; }

    [StructLayout(LayoutKind.Sequential)]
    struct Box { public int Left, Top, Right, Bottom; }

    delegate bool Each(IntPtr window, IntPtr data);

    [DllImport("user32.dll")] static extern bool EnumWindows(Each each, IntPtr data);
    [DllImport("user32.dll")] static extern bool IsWindowVisible(IntPtr window);
    [DllImport("user32.dll")] static extern bool IsIconic(IntPtr window);
    [DllImport("user32.dll")] static extern bool GetWindowRect(IntPtr window, out Box box);
    [DllImport("user32.dll", CharSet = CharSet.Unicode)] static extern int GetClassName(IntPtr window, StringBuilder text, int size);
    [DllImport("user32.dll", CharSet = CharSet.Unicode)] static extern int GetWindowText(IntPtr window, StringBuilder text, int size);
    [DllImport("user32.dll", CharSet = CharSet.Unicode)] static extern IntPtr FindWindowEx(IntPtr parent, IntPtr after, string kind, string? title);
    [DllImport("user32.dll")] static extern int GetWindowThreadProcessId(IntPtr window, out int process);
    [DllImport("user32.dll")] static extern IntPtr GetForegroundWindow();
    [DllImport("user32.dll")] static extern bool SetForegroundWindow(IntPtr window);
    [DllImport("user32.dll")] static extern IntPtr WindowFromPoint(Point at);
    [DllImport("user32.dll")] static extern IntPtr GetAncestor(IntPtr window, int which);
    [DllImport("user32.dll")] static extern bool GetLastInputInfo(ref Last last);
    [DllImport("user32.dll")] static extern short GetAsyncKeyState(int key);
    [DllImport("user32.dll")] static extern IntPtr OpenInputDesktop(int flags, bool inherit, int access);
    [DllImport("user32.dll")] static extern bool CloseDesktop(IntPtr desktop);
    [DllImport("user32.dll", SetLastError = true)] static extern int SendInput(int count, Packet[] packets, int size);
    [DllImport("user32.dll")] static extern int MapVirtualKey(int key, int kind);
    [DllImport("user32.dll")] static extern bool PrintWindow(IntPtr window, IntPtr dc, int how);
    [DllImport("user32.dll")] static extern int GetDpiForWindow(IntPtr window);
    [DllImport("user32.dll")] static extern IntPtr MonitorFromWindow(IntPtr window, int otherwise);
    [DllImport("shcore.dll")] static extern int GetDpiForMonitor(IntPtr monitor, int kind, out int x, out int y);
    [DllImport("user32.dll")] static extern int GetWindowLong(IntPtr window, int what);
    [DllImport("user32.dll")] public static extern uint GetClipboardSequenceNumber();
    /// <summary>ES_MULTILINE у обычного поля Windows.</summary>
    public static bool Multiline(IntPtr field) => (GetWindowLong(field, -16) & 4) != 0;
    [DllImport("user32.dll")] static extern int SetWindowLong(IntPtr window, int what, int value);
    [DllImport("dwmapi.dll")] static extern int DwmFlush();
    [DllImport("dwmapi.dll")] static extern int DwmGetWindowAttribute(IntPtr window, int what, out Box box, int size);
    [DllImport("dwmapi.dll")] static extern int DwmGetWindowAttribute(IntPtr window, int what, out int value, int size);
    [DllImport("shell32.dll")] static extern int SHQueryUserNotificationState(out int state);
    [DllImport("kernel32.dll")] static extern IntPtr OpenProcess(int access, bool inherit, int process);
    [DllImport("kernel32.dll")] static extern bool CloseHandle(IntPtr handle);
    [DllImport("kernel32.dll", CharSet = CharSet.Unicode)] static extern bool QueryFullProcessImageName(IntPtr process, int flags, StringBuilder path, ref int size);
    [DllImport("advapi32.dll")] static extern bool OpenProcessToken(IntPtr process, int access, out IntPtr token);
    [DllImport("advapi32.dll")] static extern bool GetTokenInformation(IntPtr token, int what, out int value, int size, out int needed);
}
