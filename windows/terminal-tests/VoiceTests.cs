using System;
using System.Linq;
using Tropo.Terminal.Malysh;

static class VoiceTests
{
    static void Same<T>(T expected, T actual)
    {
        if (!Equals(expected, actual)) throw new Exception($"Ожидалось {expected}, вышло {actual}");
    }

    public static void Run(Action<string, Action> check)
    {
        check("голос: WAV в памяти, 16 кГц, один канал, предел и тишина", () =>
        {
            byte[] pcm = new byte[Voice.Rate * 2];
            for (int i = 0; i < pcm.Length; i += 2)
            {
                short v = (short)(i % 4 == 0 ? 3000 : -3000);
                pcm[i] = (byte)v;
                pcm[i + 1] = (byte)(v >> 8);
            }
            byte[] wav = Voice.Wave(pcm);
            Same(44 + pcm.Length, wav.Length);
            Same("RIFF", System.Text.Encoding.ASCII.GetString(wav, 0, 4));
            Same(16000, BitConverter.ToInt32(wav, 24));
            Same(1, (int)BitConverter.ToInt16(wav, 22));
            Same(pcm.Length, BitConverter.ToInt32(wav, 40));
            Same(true, Voice.Audible(pcm));
            Same(false, Voice.Audible(new byte[Voice.Rate * 2]));
            Same(false, Voice.Audible(pcm.Take(100).ToArray()));
            Same("Открой Firefox.", Voice.Text("[{\"text\":\"Открой\"}]\n[{\"text\":\"Firefox.\"}]"));
            Same("", Voice.Text("[]"));
            Same(500, Voice.Text("[{\"text\":\"" + new string('я', 600) + "\"}]").Length);
        });

        check("голос: стоп до распознавания, нормальный результат только строкой", () =>
        {
            byte[] samples = { 1, 2, 3, 4 };
            bool heard = false;
            var canceled = new VoiceTurn((stop, token) => samples, (_, _) => { heard = true; return "да"; });
            canceled.Cancel();
            canceled.Run(() => { }, (text, error) => { Same("", text); Same("", error); });
            Same(false, heard);
            Same(true, samples.All(b => b == 0));
            var ordinary = new VoiceTurn((stop, token) => new byte[] { 1, 2 }, (_, _) => "открой калькулятор");
            ordinary.Finish();
            ordinary.Run(() => { }, (text, error) => { Same("открой калькулятор", text); Same("", error); });
        });

    }
}
