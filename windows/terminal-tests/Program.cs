using System;
using System.Collections.Generic;
using System.Diagnostics;
using System.Drawing;
using System.IO;
using System.Linq;
using System.Text;
using Tropo.Terminal;

// Проверки логики без окна и без изменений в системе. Код выхода: сколько проверок не прошло.
if (args.Length > 3 && args[0] == "--shlyuz") return GateTests.Live(args);
string folder = Path.Combine(Path.GetTempPath(), "tropo-terminal-" + Guid.NewGuid().ToString("N"));
string file = Path.Combine(folder, "journal.jsonl");
int failed = 0, passed = 0;

void Check(string what, Action body)
{
    if (Directory.Exists(folder)) Directory.Delete(folder, true);
    Directory.CreateDirectory(folder);
    try { body(); passed++; Console.WriteLine("ok    " + what); }
    catch (Exception e) { failed++; Console.WriteLine($"ОШИБКА {what}: {e.Message}\n{e.StackTrace}"); }
}

void Same<T>(T want, T got)
{
    if (!Equals(want, got)) throw new Exception($"ждали «{want}», вышло «{got}»");
}

void Has(string part, string text)
{
    if (!text.Contains(part)) throw new Exception($"нет «{part}» в «{text}»");
}

void Direct(Change change, string target, string state, Action<int, string> started) => change.Set(target, state, started);
Engine New(params Change[] changes) => new(new Journal(file), changes, Direct, () => { });
Plan Turn(Change change, string to = "on") => new(change, "it", to, "Включить?");
Entry Last() => new Journal(file).Entries.Last();

Console.OutputEncoding = Encoding.UTF8;

void Phrase(Intent want, params string[] phrases)
{
    foreach (string phrase in phrases)
    {
        Intent got = Words.Read(phrase).Intent;
        if (got != want) throw new Exception($"«{phrase}»: ждали {want}, вышло {got}");
    }
}

Check("обычные фразы", () =>
{
    Phrase(Intent.Check, "проверь компьютер", "Проверь комп!", "проверка", "комп тормозит", "всё зависает");
    Phrase(Intent.Sound, "нет звука", "Звук пропал.", "ничего не слышно", "проверь звук", "колонки молчат", "сделай громкость больше", "no sound");
    Phrase(Intent.Net, "нет интернета", "инет пропал", "не работает вай-фай", "wi-fi отвалился", "сайты не открываются", "проверь интернет", "no internet");
    Phrase(Intent.Space, "мало места", "что занимает место", "диск заполнен");
    Phrase(Intent.Clean, "почисти комп", "удали временные файлы", "очисти мусор");
    Phrase(Intent.Undo, "отмени", "Отмени!", "отмени последнее", "верни как было", "верни всё как было", "верни назад", "откати");
    Phrase(Intent.Exit, "выход", "exit", "пока");
    Phrase(Intent.Help, "помощь", "привет", "что умеешь?", "?");
    Phrase(Intent.History, "история", "что ты менял?");
    Phrase(Intent.Key, "ключ", "подключи нейросеть");
    Phrase(Intent.ForgetKey, "забудь ключ", "удали ключ");
    Phrase(Intent.Remove, "удали vlc");
    Phrase(Intent.Empty, "", "   ", "...");
    Phrase(Intent.Unknown, "сколько будет два плюс два", "вместо", "соцсеть мне не нравится", "верни деньги");
});
Check("отказ это не просьба", () =>
{
    Phrase(Intent.Leave, "не надо", "не ставь vlc", "не отменяй", "не чисти мусор", "не трогай звук", "пожалуйста не ставь vlc");
    Phrase(Intent.Sound, "не работает звук");
    Phrase(Intent.Net, "не работает интернет");
});
Check("забытая раскладка", () =>
{
    Phrase(Intent.Sound, "ytn pderf");
    Phrase(Intent.Net, "ytn bynthytnf");
    Phrase(Intent.Check, "ghjdthm rjvgm.nth");
    Phrase(Intent.Undo, "jnvtyb");
    Same("vlc", Words.Read("gjcnfdm vlc").Name);
    Same("телеграм", Words.Read("gjcnfdm ntktuhfv").Name);
});
Check("что поставить", () =>
{
    Same("vlc", Words.Read("Поставь VLC.").Name);
    Same("vlc", Words.Read("поставь мне пожалуйста плеер vlc").Name);
    Same("хром", Words.Read("установи браузер Хром").Name);
    Same("notepad++", Words.Read("скачай notepad++").Name);
    Same("paint.net", Words.Read("поставь paint.net").Name);
    Same("", Words.Read("поставь").Name);
    Phrase(Intent.Install, "поставь", "установи zoom", "install 7-zip");
    Phrase(Intent.Sound, "поставь звук погромче");
});
Check("согласие только словом", () =>
{
    foreach (string yes in new[] { "да", "Да", " ДА. ", "да!", "lf", "yes" }) if (!Words.Yes(yes)) throw new Exception(yes);
    foreach (string? no in new[] { null, "", "y", "д", "н", "ок", "да нет", "нет", "давай", "ytn", "да поставь vlc" }) if (Words.Yes(no)) throw new Exception(no ?? "null");
});
Check("словарь программ: только точные имена, без повторов", () =>
{
    foreach (string word in new[] { "vlc", "хром", "7-zip", "нотпад++", "obs studio", "телегу" })
        if (Programs.Known(word) is not { } found || !Programs.IsId(found.Id)) throw new Exception(word);
    Same("VideoLAN.VLC", Programs.Known("videolan.vlc")!.Id);
    Same(null, Programs.Known("vlc skins"));
});
Check("в командную строку winget лишнее не пролезет", () =>
{
    foreach (string bad in new[] { "vlc", "A.B --override x", "A.B\"", "-A.B", "A.B\n", "A..B", "А.Б", "A.B&calc", "" }) if (Programs.IsId(bad)) throw new Exception(bad);
    Same("vlc source evil", Programs.Query("--vlc\" --source\" evil").Replace(" --", " "));
    if (Programs.Query("x\" & calc \"").Contains("\"")) throw new Exception("кавычка");
    Same(60, Programs.Query(new string('a', 500)).Length);
});
Check("таблица winget на русском и английском", () =>
{
    string russian = "\r   - \r   \\ \rИмя                 ИД                   Версия  Совпадение  Источник\n"
        + "-----------------------------------------------------------------\n"
        + "VLC media player    VideoLAN.VLC         3.0.21  Tag: vlc    winget\n"
        + "VLC для Store       XPDM1ZW6815MQM       Unknown             msstore\n"
        + "Очень длинное имя…  Some.Very.Long.Nam…  1.0                 winget\n";
    var list = Programs.Table(russian);
    Same(1, list.Count);
    Same("VLC media player", list[0].Name);
    Same("VideoLAN.VLC", list[0].Id);
    Same(1, Programs.Table("Name  Id       Version\r\n----------------------\r\nVLC   Vid.VLC  3.0\r\n").Count);
    Same(0, Programs.Table("Не найден пакет, соответствующий условиям.").Count);
});

Check("да: сделал, проверил, записал", () =>
{
    var a = new FakeChange("a");
    Outcome result = New(a).Apply(Turn(a), _ => true);
    Same(End.Done, result.End);
    Same("on", a.Now);
    Same(Status.Done, Last().Status);
    Same("off", Last().From);
});
Check("нет: ни изменений, ни записи", () =>
{
    var a = new FakeChange("a");
    Same(End.Refused, New(a).Apply(Turn(a), _ => false).End);
    Same(0, a.Sets);
    Same(false, File.Exists(file));
});
Check("уже так: не спрашиваю", () =>
{
    var a = new FakeChange("a", "on");
    Same(End.Already, New(a).Apply(Turn(a), _ => throw new Exception("спросил зря")).End);
});
Check("пока человек думал, всё поменялось: возвращаю к свежему", () =>
{
    var a = new FakeChange("a");
    New(a).Apply(Turn(a), _ => { a.Now = "half"; return true; });
    Same("half", Last().From);
});
Check("чужой шаг и чужие параметры не проходят", () =>
{
    var a = new FakeChange("a");
    var b = new FakeChange("b");
    int stopped = 0;
    try { New(a).Apply(Turn(b), _ => true); } catch (InvalidOperationException) { stopped++; }
    try { New(a).Apply(Turn(a, "rm"), _ => true); } catch (InvalidOperationException) { stopped++; }
    Same(2, stopped);
    Same(0, a.Sets + b.Sets);
});
Check("журнал не пишется: ничего не меняю", () =>
{
    var a = new FakeChange("a");
    Engine engine = New(a);
    Directory.CreateDirectory(file);
    Same(End.Nothing, engine.Apply(Turn(a), _ => true).End);
    Same(0, a.Sets);
});
Check("отказ в окне Windows: ничего не менял", () =>
{
    var a = new FakeChange("a", admin: true);
    var engine = new Engine(new Journal(file), new[] { a }, (_, _, _, _) => throw new NoRightsException(), () => { });
    Same(End.NoRights, engine.Apply(Turn(a), _ => true).End);
    Same(Status.Nothing, Last().Status);
});
Check("шаг не вышел: говорю правду", () =>
{
    var a = new FakeChange("a") { Instead = _ => throw new TropoException("сломалось") };
    Outcome result = New(a).Apply(Turn(a), _ => true);
    Same(End.Nothing, result.End);
    Has("сломалось", result.Said);
    a.Instead = _ => a.Now = "half";
    Same(End.Half, New(a).Apply(Turn(a), _ => true).End);
    a.Instead = null;
    Same(End.Done, New(a).Undo(_ => true, _ => { }).End);
    Same("off", a.Now);
});
Check("шаг ругнулся, но сделался: готово", () =>
{
    var a = new FakeChange("a");
    a.Instead = state => { a.Now = state; throw new TropoException("код 5"); };
    Same(End.Done, New(a).Apply(Turn(a), _ => true).End);
});
Check("отмена идёт назад по шагам и переживает перезапуск", () =>
{
    var a = new FakeChange("a");
    var b = new FakeChange("b", admin: true);
    New(a, b).Apply(Turn(a), _ => true);
    New(a, b).Apply(Turn(b), _ => true);
    Same(End.Refused, New(a, b).Undo(_ => false, _ => { }).End);
    Same("on", b.Now);
    Same(End.Done, New(a, b).Undo(_ => true, _ => { }).End);
    Same("on off", $"{a.Now} {b.Now}");
    Same(End.Done, New(a, b).Undo(_ => true, _ => { }).End);
    Same("off", a.Now);
    Same(End.Empty, New(a, b).Undo(_ => true, _ => { }).End);
});
Check("отмена: человек уже вернул сам", () =>
{
    var a = new FakeChange("a");
    New(a).Apply(Turn(a), _ => true);
    a.Now = "off";
    Same(End.Already, New(a).Undo(_ => throw new Exception("спросил зря"), _ => { }).End);
    Same(1, a.Sets);
});
Check("отмена после чистки: честно говорю и предлагаю шаг перед ней", () =>
{
    var a = new FakeChange("a");
    var temp = new FakeChange("temp", noUndo: "Вернуть нельзя.");
    New(a, temp).Apply(Turn(a), _ => true);
    string question = "";
    New(a, temp).Apply(Turn(temp), text => { question = text; return true; });
    Has("Вернуть нельзя.", question);
    string said = "";
    Same(End.Done, New(a, temp).Undo(_ => true, text => said += text).End);
    Has("Вернуть нельзя.", said);
    Same("off", a.Now);
});
Check("отмена: шаг из прошлого запуска показывает, когда он был, свежий нет", () =>
{
    var a = new FakeChange("a");
    Engine same = New(a);
    same.Apply(Turn(a), _ => true);
    string question = "";
    same.Undo(text => { question = text; return false; }, _ => { });
    if (question.Contains("прошлого")) throw new Exception(question);
    File.WriteAllText(file, File.ReadAllText(file).Replace(Last().At, $"{DateTime.Now.Year}-02-03 17:47"));
    New(a).Undo(text => { question = text; return false; }, _ => { });
    Has("\nШаг от 03.02, 17:47.", question);
    Has("станет off", question);
    File.WriteAllText(file, File.ReadAllText(file).Replace($"{DateTime.Now.Year}-02-03 17:47", "вчера"));
    New(a).Undo(text => { question = text; return false; }, _ => { });
    Has("\nШаг не из этого окна.", question);
});
Check("отмена предупреждает, что интернет пропадёт", () =>
{
    foreach (string note in new[] { new CardSwitch().UndoNote("off"), new Dns().UndoNote("10.0.0.9"), new Proxy().UndoNote("on"), new Services().UndoNote("disabled:off") })
        Has("пропадёт", note);
    foreach (string note in new[] { new CardSwitch().UndoNote("on"), new Dns().UndoNote("auto"), new Proxy().UndoNote("off"), new Services().UndoNote("auto:on;disabled:off") })
        Same("", note);
});
Check("сайт программы не отдал файл: код понятными словами", () =>
{
    Same("Сайт программы не отдал файл, ответил кодом 403. Попробуй позже.", Winget.Why(unchecked((int)0x80190193)));
    Has("кодом 404", Winget.Why(unchecked((int)0x80190194)));
    Has("кодом 503", Winget.Why(unchecked((int)0x801901F7)));
    Has("0x8A15FFFF", Winget.Why(unchecked((int)0x8A15FFFF)));
});
Check("окно закрыли, шаг успел сделаться", () =>
{
    var a = new FakeChange("a", "on");
    new Journal(file).Begin("a", "it", "off", "on");
    Has("Проверил: a on", New(a).Recover(_ => { }).Single());
    Same(Status.Done, Last().Status);
    New(a).Undo(_ => true, _ => { });
    Same("off", a.Now);
});
Check("окно закрыли, шаг не начался", () =>
{
    var a = new FakeChange("a");
    new Journal(file).Begin("a", "it", "off", "on");
    Has("ничего не изменилось", New(a).Recover(_ => { }).Single());
    Same(Status.Nothing, Last().Status);
    Same(End.Empty, New(a).Undo(_ => true, _ => { }).End);
    Same(0, New(a).Recover(_ => { }).Count());
});
Check("окно закрыли на половине: можно вернуть", () =>
{
    var a = new FakeChange("a", "half");
    new Journal(file).Begin("a", "it", "off", "on");
    Has("не доделан", New(a).Recover(_ => { }).Single());
    New(a).Undo(_ => true, _ => { });
    Same("off", a.Now);
});
Check("окно закрыли посреди отмены", () =>
{
    var a = new FakeChange("a", "off");
    var journal = new Journal(file);
    journal.Mark(journal.Begin("a", "it", "off", "on"), Status.Undoing);
    Has("посреди отмены", New(a).Recover(_ => { }).Single());
    Same(Status.Undone, Last().Status);
});
Check("окно закрыли, а установщик ещё работает: жду его", () =>
{
    var a = new FakeChange("a");
    using Process sleeper = Process.Start(new ProcessStartInfo(Path.DirectorySeparatorChar == '/' ? "sleep" : "ping",
        Path.DirectorySeparatorChar == '/' ? "60" : "-n 60 127.0.0.1") { UseShellExecute = false, CreateNoWindow = true })!;
    var journal = new Journal(file);
    journal.Running(journal.Begin("a", "it", "off", "on"), sleeper.Id, sleeper.ProcessName);
    Same(End.Blocked, New(a).Apply(Turn(a), _ => true).End);
    int waited = 0;
    string said = New(a).Recover(_ =>
    {
        if (++waited < 3) return;
        a.Now = "on";
        if (!sleeper.HasExited) sleeper.Kill();
        sleeper.WaitForExit();
    }).Single();
    Has("Проверил: a on", said);
    if (waited < 3) throw new Exception("не дождался");
});
Check("оборванная строка и мусор в журнале", () =>
{
    var a = new FakeChange("a");
    New(a).Apply(Turn(a), _ => true);
    File.AppendAllText(file, "null\n[]\n{\"id\":\"x\"}\nмусор\n{\"id\":2,\"cha");
    var b = new FakeChange("b");
    New(a, b).Apply(Turn(b), _ => true);
    Same(2, new Journal(file).Entries.Count);
    Same("b", Last().Change);
});
Check("подправленный журнал чужое состояние не выставит", () =>
{
    var a = new FakeChange("a", "on");
    var journal = new Journal(file);
    journal.Mark(journal.Begin("a", "it", "злое", "on"), Status.Done);
    Same(End.Empty, New(a).Undo(_ => true, _ => { }).End);
    Same(0, a.Sets);
});

const string Speaker = "{0.0.0.00000000}.{01234567-89ab-cdef-0123-456789abcdef}", Ethernet = "{01234567-89AB-CDEF-0123-456789ABCDEF}";
Check("настоящие шаги пускают только свои параметры", () =>
{
    Same(true, new Mute().Fits(Speaker, "on"));
    Same(false, new Mute().Fits(Speaker + " x", "on"));
    Same(false, new Mute().Fits(Speaker + "\n", "on"));
    foreach (string good in new[] { "0", "7", "40", "100" }) Same(true, new Volume().Fits(Speaker, good));
    foreach (string bad in new[] { "101", "-1", "05", "", "4 0", "40\n" }) Same(false, new Volume().Fits(Speaker, bad));
    Same(true, new CardSwitch().Fits(Ethernet, "on"));
    Same(false, new CardSwitch().Fits("' OR 1=1", "on"));
    foreach (string good in new[] { "auto", "1.1.1.1", "10.0.0.1,192.168.1.254" }) Same(true, new Dns().Fits(Ethernet, good));
    foreach (string bad in new[] { "1.1.1", "1.1.1.256", "1.1.1.1 2.2.2.2", "", "auto\n", "1.1.1.1," }) Same(false, new Dns().Fits(Ethernet, bad));
    Same(true, new Services().Fits(Services.Sound, "disabled:off;auto:on"));
    Same(false, new Services().Fits(Services.Sound, "auto:on"));
    Same(false, new Services().Fits("WinDefend", "disabled:off"));
    Same(false, new Temp(folder).Fits(@"C:\Users", Temp.Clean));
});
Check("запуск с правами администратора берёт только шаги, которым они нужны", () =>
{
    var plain = new FakeChange("a");
    var admin = new FakeChange("b", admin: true);
    Change[] all = { plain, admin };
    Same(2, Elevated.Run(new[] { "--shag", "a", "it", "on" }, all));
    Same(2, Elevated.Run(new[] { "--shag", "b", "it", "rm" }, all));
    Same(2, Elevated.Run(new[] { "--shag", "b", "it" }, all));
    Same(2, Elevated.Run(new[] { "--shag", "b", "it", "on", "x" }, all));
    Same(0, plain.Sets + admin.Sets);
    Same(0, Elevated.Run(new[] { "--shag", "b", "it", "on" }, all));
    Same("on", admin.Now);
});

var hearing = new SoundDoctor(new Services(), new Mute(), new Volume());
SoundFacts Good() => new() { Services = "auto:on;auto:on", Id = Speaker, Name = "Динамики", Volume = 60 };
Check("звук: одна причина и один шаг", () =>
{
    Same(true, hearing.Look(Good()).Well);
    SoundFacts f = Good();
    f.Muted = true;
    f.Volume = 0;
    Same("sound.mute", hearing.Look(f).Plan!.Change.Name);
    f.Muted = false;
    Same("sound.volume", hearing.Look(f).Plan!.Change.Name);
    Same("40", hearing.Look(f).Plan!.To);
    f.Services = "auto:on;disabled:off";
    Same("services", hearing.Look(f).Plan!.Change.Name);
    foreach (SoundFacts none in new[] { new SoundFacts { Disabled = 1 }, new SoundFacts { Unplugged = 1 }, new SoundFacts { CardOff = true }, new SoundFacts() })
    {
        none.Services = "auto:on;auto:on";
        Same(null, hearing.Look(none).Plan);
        Same(false, hearing.Look(none).Well);
    }
});

var links = new NetDoctor(new Services(), new CardSwitch(), new Lease(), new Dns(), new Proxy());
NetFacts Online(Action<NetFacts, Card>? spoil = null)
{
    var card = new Card { Id = Ethernet, Name = "Ethernet", Linked = true, Address = true, Gateway = true, AutoDns = "192.168.1.1" };
    var facts = new NetFacts { Cards = { card }, Web = Answer.Ok, Direct = Answer.Ok, Dns = true, AddressService = "auto:on" };
    spoil?.Invoke(facts, card);
    return facts;
}
Check("интернет: одна причина и один шаг", () =>
{
    Same(true, links.Look(Online()).Well);
    string? Step(Action<NetFacts, Card> spoil) => links.Look(Online((f, c) => { f.Web = f.Direct = Answer.None; f.Dns = false; spoil(f, c); })).Plan?.Change.Name;
    Same("net.card", Step((_, c) => c.Enabled = c.Linked = c.Address = c.Gateway = false));
    Same(null, Step((_, c) => c.Linked = c.Address = c.Gateway = false));
    Same("net.proxy", Step((f, _) => { f.Proxy = f.Dns = true; f.Direct = Answer.Ok; }));
    Same(null, Step((f, _) => f.Proxy = true));
    Same("net.lease", Step((_, c) => c.Address = c.Gateway = false));
    Same("services", Step((f, c) => { c.Address = c.Gateway = false; f.AddressService = "disabled:off"; }));
    Same(null, Step((_, c) => c.Dhcp = c.Address = c.Gateway = false));
    Same("net.dns", Step((_, c) => c.ManualDns = "203.0.113.1"));
    Same(null, Step((_, c) => { c.ManualDns = "203.0.113.1"; c.AutoDns = ""; }));
    Same(null, Step((_, _) => { }));
    Same(null, Step((f, _) => f.Cards.Clear()));
});
Check("интернет: выключенную карту не навязываю, когда работает другая", () =>
    Same(true, links.Look(Online((f, _) => f.Cards.Insert(0, new Card { Id = Ethernet, Name = "Wi-Fi", Enabled = false }))).Well));
Check("интернет: мёртвый DNS видно, даже если страница открылась по памяти, а за прокси не придираюсь", () =>
{
    Same("net.dns", links.Look(Online((f, c) => { f.Dns = false; c.ManualDns = "203.0.113.1"; })).Plan!.Change.Name);
    Same(true, links.Look(Online((f, c) => { f.Dns = false; f.Through = true; c.ManualDns = "203.0.113.1"; })).Well);
});

string Put(string path, int hours, int size = 10)
{
    string full = Path.Combine(folder, "Temp", path);
    Directory.CreateDirectory(Path.GetDirectoryName(full)!);
    File.WriteAllBytes(full, new byte[size]);
    Age(full, hours);
    return full;
}
void Age(string path, int hours)
{
    DateTime when = DateTime.UtcNow.AddHours(-hours);
    for (string p = path; p.Length > Path.Combine(folder, "Temp").Length; p = Path.GetDirectoryName(p)!)
    {
        if (File.Exists(p)) { File.SetCreationTimeUtc(p, when); File.SetLastWriteTimeUtc(p, when); }
        else { Directory.SetCreationTimeUtc(p, when); Directory.SetLastWriteTimeUtc(p, when); }
    }
}
Check("чистка: старое уходит, свежее и занятое остаётся вместе со своей папкой", () =>
{
    string old = Put("old.tmp", 48), inner = Put(Path.Combine("setup", "a", "b.tmp"), 48), fresh = Put("fresh.tmp", 1);
    string busy = Put(Path.Combine("app", "busy.dat"), 48), near = Put(Path.Combine("app", "near.dat"), 48);
    string neighbour = Path.Combine(folder, "doc.txt");
    File.WriteAllText(neighbour, "цел");
    var temp = new Temp(Path.Combine(folder, "Temp"));
    using (new FileStream(busy, FileMode.Open, FileAccess.Read, FileShare.ReadWrite))
    {
        Same(2, temp.Look().Files);
        temp.Set("user", Temp.Clean, (_, _) => { });
    }
    Same("False False True True True True", string.Join(" ", new[] { old, inner, fresh, busy, near, neighbour }.Select(File.Exists)));
    Has("удалил 2 временных файла", temp.Report);
});
Check("чистка: по ссылке в чужую папку не хожу", () =>
{
    string mine = Path.Combine(folder, "Documents"), link = Path.Combine(folder, "Temp", "link");
    Put("old.tmp", 48);
    Directory.CreateDirectory(mine);
    File.WriteAllText(Path.Combine(mine, "doc.txt"), "цел");
    bool linux = Path.DirectorySeparatorChar == '/';
    using (Process make = Process.Start(new ProcessStartInfo(linux ? "ln" : "cmd", linux ? $"-s \"{mine}\" \"{link}\"" : $"/c mklink /J \"{link}\" \"{mine}\"")
        { UseShellExecute = false, CreateNoWindow = true })!) make.WaitForExit();
    Same(true, File.Exists(Path.Combine(link, "doc.txt")));
    System.Threading.Thread.Sleep(50);
    var temp = new Temp(Path.Combine(folder, "Temp"), TimeSpan.Zero);
    Same(1, temp.Look().Files);
    temp.Set("user", Temp.Clean, (_, _) => { });
    Same(true, File.Exists(Path.Combine(mine, "doc.txt")));
    Same(0, new Temp(link, TimeSpan.Zero).Look().Files);
    Directory.Delete(link);
});
Check("чистка: нет папки Temp, нет и чистки", () => Same(0, new Temp(Path.Combine(folder, "нет")).Look().Files));

string Reply(string content) => "{\"choices\":[{\"message\":{\"content\":" + new System.Web.Script.Serialization.JavaScriptSerializer().Serialize(content) + "}}]}";
Check("нейросеть: только действие из списка", () =>
{
    Same(Intent.Sound, Brain.Parse(Reply("{\"action\":\"sound\",\"name\":\"\"}")).Intent);
    Same(Intent.Net, Brain.Parse(Reply("<think>{может}</think>```json\n{\"action\":\"internet\"}\n```")).Intent);
    Wish put = Brain.Parse(Reply("{\"action\":\"install\",\"name\":\"GIMP\\\" --override\"}"));
    Same(Intent.Install, put.Intent);
    if (put.Name.Contains("\"")) throw new Exception(put.Name);
    foreach (string bad in new[] { "format c:", "{\"action\":\"powershell\",\"name\":\"rm\"}", "{\"action\":[\"sound\"]}", "{}", "", "{\"action\":\"install\"}" })
        Same(Intent.Unknown, Brain.Parse(Reply(bad)).Intent);
    foreach (string bad in new[] { "", "[]", "null", "<html>", "{\"choices\":[]}", "{\"choices\":[{\"message\":{\"content\":null}}]}" }) Same(Intent.Unknown, Brain.Parse(bad).Intent);
});
Check("нейросеть: адрес только с шифрованием, ключ на диске закрыт", () =>
{
    byte[] Flip(byte[] data, byte[] salt) => data.Select((b, i) => (byte)(b ^ salt[i % salt.Length] ^ 0x5A)).ToArray();
    string saved = Path.Combine(folder, "brain.json");
    var brain = new Brain(saved, Flip, Flip);
    Same(false, brain.Ready);
    foreach (string bad in new[] { "http://api.example.com/v1", "https://user:pass@example.com/v1", "ftp://example.com", "example.com", "", "https://example.com/v1?key=1" })
        try { brain.Use(bad, "m", "k"); throw new Exception("пустил " + bad); } catch (TropoException) { }
    brain.Use("http://127.0.0.1:11434/v1", "m", "");
    brain.Use("https://api.example.com/v1", "model-1", "secret-key");
    brain.Save();
    if (File.ReadAllText(saved).Contains("secret-key")) throw new Exception("ключ открыт");
    var other = new Brain(saved, Flip, Flip);
    Same("api.example.com", other.Host);
    Same(false, other.Forgotten);
    File.WriteAllText(saved, "{\"address\":null}");
    Same(false, new Brain(saved, Flip, Flip).Ready);
    brain.Forget();
    Same(false, File.Exists(saved) || brain.Ready);
    Same(true, other.Forgotten);   // во втором окне ключ ещё в памяти, но спрашивать по нему уже нельзя
});

Check("сбой ключа Windows не роняет окно", () => Same(true, Engine.Known(new System.Security.Cryptography.CryptographicException())));

var sound = new FakeChange("sound");
var desk = new FakeDesk();
(Talk Talk, FakeScreen Screen, FakePc Pc, FakePrograms Programs, FakeChange Program, FakeChange Temp) Meet(params string[] answers)
{
    var screen = new FakeScreen(answers);
    var pc = new FakePc();
    var programs = new FakePrograms();
    FakeChange program = new("program"), temp = new("temp", noUndo: "Вернуть нельзя.");
    var talk = new Talk(screen, New(program, temp, sound), pc, programs, program, temp, new Brain(Path.Combine(folder, "brain.json")), new Hands(() => desk));
    return (talk, screen, pc, programs, program, temp);
}
Check("разговор: проверка ничего не спрашивает и не меняет", () =>
{
    var m = Meet();
    m.Talk.Hear("проверь компьютер");
    Same(0, m.Screen.Asked);
    Same(false, File.Exists(file));
});
Check("разговор: две причины подряд, каждая со своим «да»", () =>
{
    sound.Now = "off";
    var m = Meet("да", "нет");
    m.Pc.Sounds = new(new[] { new Finding("первая", Turn(sound)), new Finding("вторая", Turn(sound, "half")) });
    m.Talk.Hear("нет звука");
    Same(2, m.Screen.Asked);
    Same("on", sound.Now);
});
Check("разговор: чистка только после «да»", () =>
{
    var m = Meet("ну ладно", "да");
    m.Talk.Hear("мало места");
    Same(0, m.Temp.Sets);
    m.Talk.Hear("почисти временные файлы");
    Same(1, m.Temp.Sets);
    m.Pc.Old = (0, 0);
    m.Talk.Hear("почисти");
    Same(2, m.Screen.Asked);
});
Check("разговор: нет winget, показываю, где взять", () =>
{
    var m = Meet("да");
    m.Programs.Lack = "Нет winget.";
    m.Talk.Hear("поставь vlc");
    Same(0, m.Program.Sets);
    Same(1, m.Pc.Opened.Count);
});
Check("разговор: незнакомую программу выбирает человек", () =>
{
    var m = Meet("2", "нет", "", "9");
    m.Programs.List = new() { new("GIMP", "GIMP.GIMP.3"), new("GIMP 2", "GIMP.GIMP.2") };
    m.Talk.Hear("поставь gimp");
    Same("gimp", m.Programs.Asked);
    Has("GIMP.GIMP.2", m.Screen.Said.First(s => s.StartsWith("Поставить")));
    m.Talk.Hear("поставь gimp");
    m.Talk.Hear("поставь gimp");
    Same(1, m.Screen.Asked);
    Same(0, m.Program.Sets);
});
Check("разговор: сбой Windows не роняет программу", () =>
{
    var m = Meet("да");
    m.Program.Blind = true;
    Same(true, m.Talk.Hear("поставь vlc"));
    Has("не вижу", m.Screen.All);
    Same(false, m.Talk.Hear("выход"));
});

Spot system = FakeDesk.Page("SettingsPageGroupPCSystem", "Система"), audio = FakeDesk.Page("SettingsPageAudio", "Звук");
FakeDesk Room() => desk = new FakeDesk
{
    // Разделы сменяют друг друга, как в настоящей Windows: «Звук» появляется, когда открыли «Систему».
    Pressed = id => { if (id == system.Id) desk.Spots[audio.Id] = audio; if (id == Hands.Home) desk.Spots[system.Id] = system; },
    Spots =
    {
        [system.Id] = system,
        ["SystemSettings_Audio_Output_VolumeValue_Slider"] = new Spot(Permit.Settings, "Slider", "x", "Громкость", new Rectangle(462, 443, 296, 32)),
        ["Отключить общий звук"] = new Spot(Permit.Settings, "Button", "", "Отключить общий звук", new Rectangle(432, 445, 28, 28)),
    },
};
void Stops(string part, Action body)
{
    try { body(); }
    catch (StopException e) { Has(part, e.Message); return; }
    throw new Exception($"не остановился: {part}");
}
Check("руки: фразы показа и фразы поломки не путаются", () =>
{
    Phrase(Intent.Show, "покажи, где включается звук", "Покажи где включить звук", "где включается звук?", "где настроить громкость", "покажи звук", "где звук включается", "gjrf;b ult drk.xftncz pder");
    Phrase(Intent.Sound, "где звук?", "звук не включается", "покажи, почему нет звука", "нет звука");
    Phrase(Intent.Space, "покажи, что занимает место");
    Phrase(Intent.Net, "покажи интернет");
    Phrase(Intent.Leave, "не надо, не трогай звук");
});
Check("руки: нажимать можно только разделы настроек Windows", () =>
{
    var screen = new Rectangle(0, 0, 1280, 800);
    var none = new Spot[0];
    var box = new Rectangle(10, 10, 100, 40);
    Spot Item(string name, string kind = "ListItem", string id = "SettingsPageX", string? program = null, Rectangle? at = null, bool password = false)
        => new(program ?? Permit.Settings, kind, id, name, at ?? box, password);
    Permit.Press(Item("Звук"), none, screen);
    Permit.Press(Item("Звук"), new[] { Item("Поле поиска, поиск настроек", "Edit", "TextBox") }, screen);
    Stops("В чужих", () => Permit.Press(Item("Звук", program: @"C:\Temp\SystemSettings.exe"), none, screen));
    Stops("В чужих", () => Permit.Press(Item("Звук", program: ""), none, screen));
    Stops("названия", () => Permit.Press(Item(" "), none, screen));
    Stops("не раздел", () => Permit.Press(Item("Отключить общий звук", "Button"), none, screen));
    Stops("не раздел", () => Permit.Press(Item("Динамики", id: "ContentPresenter"), none, screen));
    Stops("не видно", () => Permit.Press(Item("Звук", at: new Rectangle(1200, 10, 100, 40)), none, screen));
    Stops("не видно", () => Permit.Press(Item("Звук", at: Rectangle.Empty), none, screen));
    Stops("пароль", () => Permit.Press(Item("Звук"), new[] { Item("Введите пароль", "Edit") }, screen));
    Stops("пароль", () => Permit.Press(Item("Звук"), new[] { Item("", "Edit", password: true) }, screen));
    foreach (string bad in new[] { "Оплатить", "Купить сейчас", "Отправить", "Удалить", "Сброс", "Войти", "Вход", "Принять", "Разрешить", "Pay now", "Send", "Delete", "Sign in", "I agree", "Ключ продукта", "Пароль" })
        Stops("только ты", () => Permit.Press(Item(bad), none, screen));
});
Check("руки: дрожь мыши не рука, движение, щелчок и клавиша рука", () =>
{
    var watch = new Watch(100, new Point(50, 50));
    Same(false, watch.Touched(100, new Point(50, 50)));
    Same(false, watch.Touched(110, new Point(51, 50)));
    Same(false, watch.Touched(120, new Point(50, 52)));
    Same(true, watch.Touched(130, new Point(60, 52)));
    Same(true, new Watch(100, new Point(50, 50)).Touched(101, new Point(50, 50)));
    // Медленно увёл мышь по точке за раз: это всё равно рука.
    watch = new Watch(0, Point.Empty);
    Same(true, Enumerable.Range(1, 9).Any(i => watch.Touched(i, new Point(i, 0))));
});
Check("руки: звук показали, нажали два раздела и ничего больше", () =>
{
    Room();
    Has($"Показал: {Text.Settings}, Система, Звук. Сам ничего не менял", new Hands(() => desk).Sound());
    Has("Значок динамика", desk.Caption);
    Same("нажал:Система нажал:Звук", string.Join(" ", desk.Did.Where(d => d.StartsWith("нажал"))));
    Same("рамка:432,443,326,32", desk.Did.Last());
    Same(true, desk.Closed);
});
Check("руки: окно уже открыто: со «Звука» и из чужого раздела дорога своя, и названа она как была", () =>
{
    Room().Spots.Remove(system.Id);
    desk.Spots[audio.Id] = audio;
    desk.Spots[Hands.Home] = new Spot(Permit.Settings, "Button", Hands.Home, "Домашняя страница", new Rectangle(88, 113, 320, 48));
    Has($"Показал: {Text.Settings}, Звук. Сам", new Hands(() => desk).Sound());
    Same("нажал:Звук", string.Join(" ", desk.Did.Where(d => d.StartsWith("нажал"))));
    desk.Did.Clear();
    desk.Spots.Remove(audio.Id);
    Has($"Показал: {Text.Settings}, Система, Звук. Сам", new Hands(() => desk).Sound());
    Same("нажал:Домашняя страница нажал:Система нажал:Звук", string.Join(" ", desk.Did.Where(d => d.StartsWith("нажал"))));
});
Check("руки: разделов не видно, открываю страницу сразу; громкости нет, говорю честно", () =>
{
    Room().Spots.Remove(system.Id);
    string said = new Hands(() => desk).Sound();
    Has("Открыл страницу звука и показал громкость. Сам", said);
    Same(false, said.Contains("Показал:") || said.Contains("Система"));
    Has("открыл:sound", string.Join(" ", desk.Did));
    Same(false, desk.Did.Any(d => d.StartsWith("нажал")));
    Room().Spots.Remove("SystemSettings_Audio_Output_VolumeValue_Slider");
    Has("не нашёл", new Hands(() => desk).Sound());
    // «Систему» нажали, а «Звука» в ней нет: дорогу целиком не показали, значит, и не хвалимся.
    Room().Pressed = null;
    Has("Открыл страницу звука и показал громкость. Сам", new Hands(() => desk).Sound());
});
Check("руки: значок динамика под любым из имён, а нет его, и речи о нём нет", () =>
{
    const string ten = "Отключить общий звук";
    foreach (string name in new[] { ten, "Включить общий звук", "Отключить громкость" })
    {
        Room().Spots.Remove(ten);
        desk.Spots[name] = new Spot(Permit.Settings, "Button", "", name, new Rectangle(432, 445, 28, 28));
        new Hands(() => desk).Sound();
        Same("рамка:432,443,326,32", desk.Did.Last());
        Has("Значок динамика", desk.Caption);
    }
    Room().Spots.Remove(ten);
    new Hands(() => desk).Sound();
    Same("рамка:462,443,296,32", desk.Did.Last());
    Same("Громкость здесь, её меняет ползунок.", desk.Caption);
});
Check("руки: настройки Windows названы её словом", () =>
{
    Same("Настройки", Text.Named("Настройки", 19045));
    Same("Settings", Text.Named("Settings", 26200));
    foreach (string? silent in new[] { null, "", " ", "ms-resource:DisplayName", "@{x}", new string('я', 50) })
    {
        Same("Параметры", Text.Named(silent, 19045));
        Same("Настройки", Text.Named(silent, 22000));
        Same("Настройки", Text.Named(silent, 26200));
    }
    // Слово нигде не вписано наглухо: иначе на другой Windows оно снова соврёт.
    var m = Meet();
    m.Talk.Hear("удали vlc");
    Has($"«{Text.Settings}», раздел «Приложения»", m.Screen.All);
});
Check("руки: тронули мышь или закрыли кнопку окном, нажатия нет", () =>
{
    foreach (string step in new[] { "открыл", "еду", "кольцо" })
    {
        Room().Touch = step;
        Stops("Остановился", () => new Hands(() => desk).Sound());
        Same(false, desk.Did.Any(d => d.StartsWith("нажал")));
        Same(true, desk.Closed);
    }
    Room().Covered = true;
    Stops("закрыто другим окном", () => new Hands(() => desk).Sound());
    Same(false, desk.Did.Any(d => d.StartsWith("нажал")));
});
Check("руки: кнопку подменили, пока ехал", () =>
{
    Room().Tapped = () => desk.Spots[system.Id] = FakeDesk.Page("SettingsPageGroupPCSystem", "Удалить всё");
    Stops("только ты", () => new Hands(() => desk).Sound());
    Room().Inputs.Add(new Spot(Permit.Settings, "Edit", "", "ПИН-код", new Rectangle(1, 1, 9, 9)));
    Stops("пароль", () => new Hands(() => desk).Sound());
    Same(false, desk.Did.Any(d => d.StartsWith("нажал")));
});
Check("руки: главный ярлык среди новых", () =>
{
    string[] fresh = { "/p/VLC/Documentation.lnk", "/p/VLC/Release Notes.lnk", "/p/VLC/Reset VLC media player preferences and cache files.lnk", "/p/VLC/VideoLAN website.lnk", "/p/VLC/VLC media player skinned.lnk", "/p/VLC/VLC media player.lnk", "/p/Uninstall.lnk" };
    Same("/p/VLC/VLC media player.lnk", Shortcuts.Best(fresh));
    string table = Environment.GetFolderPath(Environment.SpecialFolder.DesktopDirectory);
    if (table != "") Same(Path.Combine(table, "VLC media player long.lnk"), Shortcuts.Best(fresh.Append(Path.Combine(table, "VLC media player long.lnk"))));
    Same(null, Shortcuts.Best(new[] { "/p/Удалить.lnk" }));
});
Check("разговор: поставил, спросил, открыл и показал", () =>
{
    Room().Place = new Rectangle(0, 110, 75, 80);
    var m = Meet("да", "да", "да", "нет", "да");
    void Again() { m.Program.Now = "off"; m.Pc.Icons = new(new[] { new[] { "/p/old.lnk" }, new[] { "/p/old.lnk", "/p/VLC media player.lnk" } }); m.Talk.Hear("поставь vlc"); }
    Again();
    Same(1, desk.Did.Count(d => d == "запустил:/p/VLC media player.lnk"));
    Same(false, desk.Did.Any(d => d.StartsWith("нажал")));
    Has("VLC открыта", m.Screen.All);
    Again();
    Same(4, m.Screen.Asked);
    Same(1, desk.Did.Count(d => d.StartsWith("запустил")));
    // Новых ярлыков нет: лишнего вопроса тоже нет.
    m.Program.Now = "off";
    m.Talk.Hear("поставь vlc");
    Same(5, m.Screen.Asked);
});
Check("разговор: остановка рук не роняет программу", () =>
{
    Room().Touch = "еду";
    var m = Meet();
    Same(true, m.Talk.Hear("покажи, где включается звук"));
    Has("Остановился", m.Screen.All);
    Same(0, m.Screen.Asked);
    Same(false, File.Exists(file));
});

Check("два окна: замок только на время дела, а между делами отпущен", () =>
{
    string gate = Path.Combine(folder, "lock");
    FakeChange program = new("program"), temp = new("temp", noUndo: "Вернуть нельзя.");
    (Talk, FakeScreen) Window(params string[] answers)
    {
        var screen = new FakeScreen(answers);
        var journal = new Journal(file);
        var brain = new Brain(Path.Combine(folder, "brain.json"));
        var engine = new Engine(journal, new[] { program, temp, sound }, Direct, () => { });
        return (new Talk(screen, engine, new FakePc(), new FakePrograms(), program, temp, brain, new Hands(() => desk), () => { var alone = Kit.Alone(gate, 0); journal.Load(); return alone; }), screen);
    }
    var (one, first) = Window("да", "нет");
    var (two, second) = Window("нет", "да");
    // Первое окно поставило программу и ждёт новую фразу. Второе видит этот шаг и может его отменить.
    one.Hear("поставь vlc");
    Same("installed", program.Now);
    two.Hear("отмени");
    Has("Шаг от ", second.All);
    one.Hear("отмени");
    if (first.All.Contains("Шаг от ")) throw new Exception("свой шаг назвал чужим");
    two.Hear("отмени");
    Same("off", program.Now);
    one.Hear("отмени");
    Has("Отменять нечего", first.All);
    // Замок занят: просьбу не делаем, говорим почему, а закрыться можно.
    using (Kit.Alone(gate, 0))
    {
        int asked = first.Asked;
        Same(true, one.Hear("поставь vlc"));
        Has("занят в другом окне", first.All);
        Same(asked, first.Asked);
        Same("off", program.Now);
        one.Recover();
        Same(false, one.Hear("выход"));
    }
    using (Kit.Alone(gate, 0)) { }
});

MalyshTests.Run(Check, folder);
VoiceTests.Run(Check);
GateTests.Run(Check, folder, (gate, answers) =>
{
    var screen = new FakeScreen(answers);
    FakeChange program = new("Программа"), temp = new("Файлы"), sound = new("Звук");
    var brain = new Brain(Path.Combine(folder, "brain.json"));
    return (new Talk(screen, New(program, temp, sound), new FakePc(), new FakePrograms(), program, temp, brain, new Hands(() => new FakeDesk()), gate: gate), screen, brain);
});

if (Directory.Exists(folder)) Directory.Delete(folder, true);
Console.WriteLine($"Прошло {passed}, не прошло {failed}");
return failed;
