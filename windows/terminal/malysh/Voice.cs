using System;
using System.Collections.Generic;
using System.ComponentModel;
using System.Diagnostics;
using System.IO;
using System.Linq;
using System.Runtime.InteropServices;
using System.Text;
using System.Threading;
using System.Web.Script.Serialization;

namespace Tropo.Terminal.Malysh;

/// <summary>Голос без сети. Слова только в поле малыша: отправляет их человек.</summary>
static class Voice
{
    internal const int Rate = 16000, Longest = 15, Capacity = Rate * 2 * Longest;
    static string Folder => Path.Combine(Kit.Home, "voice");
    static string Helper => Path.Combine(Folder, "tropo-tinyasr.exe");
    static string Model => Path.Combine(Folder, "en-ru-uk.tzf");
    static string Vad => Path.Combine(Folder, "silero_vad.onnx");
    public static bool Ready => File.Exists(Helper) && File.Exists(Model) && File.Exists(Vad);

    internal static byte[] Wave(byte[] pcm)
    {
        if (pcm.Length > Capacity || pcm.Length % 2 != 0) throw new ArgumentException("Неверная длина звука.");
        using var buffer = new MemoryStream(44 + pcm.Length);
        using var writer = new BinaryWriter(buffer, Encoding.ASCII);
        writer.Write(Encoding.ASCII.GetBytes("RIFF"));
        writer.Write(36 + pcm.Length);
        writer.Write(Encoding.ASCII.GetBytes("WAVEfmt "));
        writer.Write(16);
        writer.Write((short)1);
        writer.Write((short)1);
        writer.Write(Rate);
        writer.Write(Rate * 2);
        writer.Write((short)2);
        writer.Write((short)16);
        writer.Write(Encoding.ASCII.GetBytes("data"));
        writer.Write(pcm.Length);
        writer.Write(pcm);
        return buffer.ToArray();
    }

    internal static bool Audible(byte[] pcm)
    {
        if (pcm.Length < Rate * 2 * 4 / 10) return false;
        const int block = Rate * 30 / 1000;
        for (int i = 0; i + block * 2 <= pcm.Length; i += block * 2)
        {
            double total = 0, squares = 0;
            for (int j = i; j < i + block * 2; j += 2)
            {
                short v = unchecked((short)(pcm[j] | pcm[j + 1] << 8));
                total += v;
                squares += (double)v * v;
            }
            double mean = total / block;
            if (squares / block - mean * mean >= 90 * 90) return true;
        }
        return false;
    }

    internal static string Text(string jsonl)
    {
        if (jsonl.Length > 100000) throw new ArgumentException("Слишком длинный ответ.");
        var words = new List<string>();
        var json = new JavaScriptSerializer { MaxJsonLength = 100000 };
        foreach (string line in jsonl.Split(new[] { '\r', '\n' }, StringSplitOptions.RemoveEmptyEntries))
        {
            var rows = json.Deserialize<Dictionary<string, object>[]>(line);
            if (rows == null) throw new ArgumentException("Нет слов в ответе.");
            foreach (var row in rows)
                if (row != null && row.TryGetValue("text", out object value) && value is string word) words.Add(word);
                else throw new ArgumentException("Нет слов в ответе.");
        }
        string text = string.Join(" ", string.Join(" ", words).Split((char[]?)null, StringSplitOptions.RemoveEmptyEntries));
        return new string(text.Where(c => !char.IsControl(c)).Take(500).ToArray());
    }

    internal static string Hear(byte[] pcm, CancellationToken cancel)
    {
        if (!Audible(pcm)) throw new TropoException("Ничего не расслышал. Скажи ещё раз, чуть громче и дольше.");
        if (!Ready) throw new TropoException("Модель голоса не найдена.");
        cancel.ThrowIfCancellationRequested();
        using var deadline = CancellationTokenSource.CreateLinkedTokenSource(cancel);
        deadline.CancelAfter(20000);
        using var mind = new Process
        {
            StartInfo = new ProcessStartInfo
            {
                FileName = Helper, Arguments = $"\"{Model}\" \"{Vad}\" {Math.Max(1, Math.Min(2, Environment.ProcessorCount))}",
                UseShellExecute = false, CreateNoWindow = true, WorkingDirectory = Folder,
                RedirectStandardInput = true, RedirectStandardOutput = true, RedirectStandardError = true,
                StandardOutputEncoding = Encoding.UTF8, StandardErrorEncoding = Encoding.UTF8,
            },
        };
        mind.Start();
        using var stopped = deadline.Token.Register(() =>
        {
            try { if (!mind.HasExited) mind.Kill(); }
            catch (Exception e) when (e is Win32Exception or InvalidOperationException) { }
        });
        var output = mind.StandardOutput.ReadToEndAsync();
        var error = mind.StandardError.ReadToEndAsync();
        try
        {
            byte[] wave = Wave(pcm);
            try { mind.StandardInput.BaseStream.Write(wave, 0, wave.Length); }
            finally { Array.Clear(wave, 0, wave.Length); }
            mind.StandardInput.Close();
            mind.WaitForExit();
        }
        catch (IOException) when (deadline.IsCancellationRequested) { }
        finally
        {
            if (!mind.HasExited) mind.Kill();
            mind.WaitForExit();
        }
        cancel.ThrowIfCancellationRequested();
        if (deadline.IsCancellationRequested) throw new TropoException("Компьютер не успел разобрать голос. Напиши словами.");
        if (mind.ExitCode != 0) throw new TropoException("Распознавание не сработало. Проверь модель и напиши словами.");
        _ = error.GetAwaiter().GetResult();
        string text = Text(output.GetAwaiter().GetResult());
        return text.Length == 0 ? throw new TropoException("Не разобрал. Скажи ещё раз.") : text;
    }

    /// <summary>Одна запись: один буфер на 15 секунд, без файлов. waveInReset возвращает и неполный буфер.</summary>
    internal static byte[] Record(WaitHandle stop, CancellationToken cancel)
    {
        byte[] pcm = new byte[Capacity];
        try
        {
            GCHandle pin = GCHandle.Alloc(pcm, GCHandleType.Pinned);
            IntPtr header = IntPtr.Zero, mic = IntPtr.Zero;
            bool prepared = false;
            int size = Marshal.SizeOf<WaveHeader>();
            uint count;
            try
            {
                header = Marshal.AllocHGlobal(size);
                cancel.ThrowIfCancellationRequested();
                var format = new WaveFormat { Format = 1, Channels = 1, Rate = Rate, Bytes = Rate * 2, Align = 2, Bits = 16, Extra = 0 };
                Check(waveInOpen(out mic, uint.MaxValue, ref format, IntPtr.Zero, IntPtr.Zero, 0));
                Marshal.StructureToPtr(new WaveHeader { Data = pin.AddrOfPinnedObject(), Length = Capacity, Recorded = 0, User = UIntPtr.Zero,
                    Flags = 0, Loops = 0, Next = IntPtr.Zero, Reserved = UIntPtr.Zero }, header, false);
                Check(waveInPrepareHeader(mic, header, size));
                prepared = true;
                Check(waveInAddBuffer(mic, header, size));
                cancel.ThrowIfCancellationRequested();
                if (!stop.WaitOne(0))
                {
                    Check(waveInStart(mic));
                    stop.WaitOne(Longest * 1000);
                }
                Check(waveInReset(mic));
                count = Math.Min((uint)Capacity, Marshal.PtrToStructure<WaveHeader>(header).Recorded) & ~1u;
            }
            finally
            {
                if (mic != IntPtr.Zero)
                {
                    waveInReset(mic);
                    if (prepared) waveInUnprepareHeader(mic, header, size);
                    waveInClose(mic);
                }
                if (header != IntPtr.Zero) Marshal.FreeHGlobal(header);
                pin.Free();
            }
            cancel.ThrowIfCancellationRequested();
            return pcm.Take((int)count).ToArray();
        }
        finally { Array.Clear(pcm, 0, pcm.Length); }
    }

    static void Check(uint code)
    {
        if (code != 0) throw new TropoException("Не вышло открыть микрофон. Проверь разрешение Windows и устройство ввода.");
    }

    [StructLayout(LayoutKind.Sequential, Pack = 2)]
    struct WaveFormat
    {
        public ushort Format, Channels;
        public uint Rate, Bytes;
        public ushort Align, Bits, Extra;
    }

    [StructLayout(LayoutKind.Sequential)]
    struct WaveHeader
    {
        public IntPtr Data;
        public uint Length, Recorded;
        public UIntPtr User;
        public uint Flags, Loops;
        public IntPtr Next;
        public UIntPtr Reserved;
    }

    [DllImport("winmm.dll")] static extern uint waveInOpen(out IntPtr device, uint id, ref WaveFormat format, IntPtr callback, IntPtr instance, uint flags);
    [DllImport("winmm.dll")] static extern uint waveInPrepareHeader(IntPtr device, IntPtr header, int size);
    [DllImport("winmm.dll")] static extern uint waveInAddBuffer(IntPtr device, IntPtr header, int size);
    [DllImport("winmm.dll")] static extern uint waveInStart(IntPtr device);
    [DllImport("winmm.dll")] static extern uint waveInReset(IntPtr device);
    [DllImport("winmm.dll")] static extern uint waveInUnprepareHeader(IntPtr device, IntPtr header, int size);
    [DllImport("winmm.dll")] static extern uint waveInClose(IntPtr device);
}

/// <summary>Микрофон закрыт прежде, чем запускается распознаватель. Стоп отменяет и распознавание.</summary>
sealed class VoiceTurn
{
    readonly ManualResetEvent _stop = new(false);
    readonly CancellationTokenSource _cancel = new();
    readonly object _lock = new();
    readonly Func<WaitHandle, CancellationToken, byte[]> _record;
    readonly Func<byte[], CancellationToken, string> _hear;
    bool _done;
    public VoiceTurn(Func<WaitHandle, CancellationToken, byte[]>? record = null, Func<byte[], CancellationToken, string>? hear = null)
    {
        _record = record ?? Voice.Record;
        _hear = hear ?? Voice.Hear;
    }
    public void Finish() { lock (_lock) { if (!_done) _stop.Set(); } }
    public void Cancel() { lock (_lock) { if (!_done) { _cancel.Cancel(); _stop.Set(); } } }
    public void Run(Action thinking, Action<string, string> result)
    {
        string text = "", error = "";
        byte[]? pcm = null;
        try
        {
            pcm = _record(_stop, _cancel.Token);
            _cancel.Token.ThrowIfCancellationRequested();
            thinking();
            text = _hear(pcm, _cancel.Token);
        }
        catch (OperationCanceledException) { }
        catch (Exception e) when (e is TropoException or IOException or Win32Exception or ArgumentException or InvalidOperationException or UnauthorizedAccessException)
        {
            error = e is TropoException ? e.Message : "Голос не сработал. Напиши словами.";
        }
        finally
        {
            if (pcm != null) Array.Clear(pcm, 0, pcm.Length);
            lock (_lock)
            {
                if (_cancel.IsCancellationRequested) text = error = "";
                _done = true;
                _stop.Dispose();
                _cancel.Dispose();
            }
            result(text, error);
        }
    }
}
