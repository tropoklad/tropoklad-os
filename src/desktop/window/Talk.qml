// Разговор окна с командой tropo: запуск с правами, ответы, ключи. Общий для «Тропо» и «Знакомства».
import QtQuick
import org.kde.plasma.plasma5support as P5

Item {
    id: talk

    readonly property string helper: "/usr/lib/tropo/window"
    readonly property string folder: Application.arguments[Application.arguments.length - 1]    // личная папка для разговора
    property bool busy: false
    property bool joining: false
    property string password: ""
    property string authWarning: ""     // отдельное ожидание до запуска pkexec
    property string authToken: ""
    property bool authResponding: false
    property string previewSource: ""
    property string request: ""
    property string digest: ""
    property string previous: ""
    property var live: []               // что агент говорит прямо сейчас
    property string question: ""        // чего он ждёт от человека
    property var selection: null
    property int asked: 0               // на сколько вопросов уже ответили
    property string result: ""
    property bool failed: false
    property string reportPath: ""   // куда сохранён последний отчёт, если его собирали из этого окна
    signal over
    signal crewRows(var rows)

    function quote(text: string): string {
        return "'" + text.replace(/'/g, "'\\''") + "'";
    }

    // Ключ или просьбу кладём в личную папку, а не в команду: команды видны всем программам.
    function start(args: var, key: string) {
        if (key && args.length === 2 && args[0] === "do" && args[1] === "--lines")
            run("preview", [], key);
        else
            run("start", args, key);
    }

    // Без прав: пароль команда спросит сама и только за то, что иначе не прочитать. Так ходит отчёт:
    // без пароля он всё равно собирается, просто без журнала служб.
    function plain(args: var, key: string) {
        run("plain", args, key);
    }

    function run(how: string, args: var, key: string) {
        if (busy)
            return;
        joining = false;
        busy = true;
        previous = "";
        failed = false;
        live = [];
        question = "";
        asked = 0;
        result = "";
        launch(how, args, key);
    }

    function launch(how: string, args: var, key: string) {
        // Два окна могут заполнять формы одновременно, ещё до захвата замка помощником.
        const file = key ? name() : "";
        const command = [helper, how, file, ...args.map(quote)].filter(Boolean).join(" ");
        if (how === "preview") {
            request = key;
            previewSource = command;
            deadline.start();
        }
        send(command, file, key);
    }

    function previewed(out: string) {
        if (!previewSource)
            return;
        deadline.stop();
        previewSource = "";
        let reply;
        try {
            reply = JSON.parse(out);
        } catch (x) {
            reply = null;
        }
        if (typeof reply?.end === "string" && reply.end)
            finish(reply.end, false);
        else if (typeof reply?.ask === "string" && reply.ask && /^[a-f0-9]{64}$/.test(reply.digest)) {
            digest = reply.digest;
            question = reply.ask;
        } else {
            proceed();
        }
    }

    function proceed() {
        const payload = request;
        const args = ["do", "--lines"];
        if (digest)
            args.push("--approved", digest);
        request = digest = "";
        launch("start", args, payload);
    }

    // Обычный Codex в терминале. Просьба тоже файлом: команда с правами остаётся в журнале целиком.
    function terminal(args: var, text: string) {
        const file = text ? name() : "";
        send(helper + " terminal " + (file ? file + " " : "") + args.map(quote).join(" "), file, text);
    }

    function name(): string {
        return "key-" + Date.now() + "-" + Math.floor(Math.random() * 1e9);
    }

    function send(command: string, file: string, text: string) {
        if (!text) {
            shell.connectSource(command);
            return;
        }
        const put = new XMLHttpRequest();
        put.onreadystatechange = () => {
            if (put.readyState === XMLHttpRequest.DONE)
                shell.connectSource(command);
        };
        put.open("PUT", "file://" + folder + "/" + file);
        put.send(text + "\n");
    }

    function connectCodex(url: string, model: string, key: string) {
        const site = url.trim() || "https://api.openai.com/v1";
        if (site.startsWith("http"))
            start(["codex", "connect", "--lines", "--url", site, "--model", model.trim()], key.trim());
        else                                // вдруг в поле адреса попал ключ: в команду его не пускаем
            finish("Адрес сервиса должен начинаться с https://", true);
    }

    function choose(answer: string) {
        if (!selection)
            return;
        asked += 1;
        selection = null;
        shell.connectSource(helper + " answer " + quote(answer));
    }

    function answer(yes: bool) {
        if (!question)
            return;
        if (digest) {
            question = "";
            if (yes)
                proceed();
            else
                finish("По твоему решению ничего не менял.", false);
            return;
        }
        asked += 1;
        question = "";
        shell.connectSource(helper + " answer " + (yes ? "да" : "нет"));
    }

    function cancelPassword() {
        if (password)
            send(helper + " cancel " + password, "", "");
    }

    function answerAuth(again: bool) {
        if (authToken && !authResponding) {
            authResponding = true;
            send(helper + " auth-answer " + authToken + (again ? " try" : " cancel"), "", "");
        }
    }

    // Окно открыли, а прошлый разговор ещё идёт: подхватываем.
    function join() {
        if (busy || joining)
            return;
        previous = "";
        joining = true;
        shell.connectSource(helper + " read join");
    }

    function finish(text: string, bad: bool) {
        joining = false;
        deadline.stop();
        previewSource = request = digest = "";
        poll.stop();
        password = "";
        authWarning = authToken = "";
        authResponding = false;
        busy = false;
        question = "";
        selection = null;
        result = text;
        failed = bad;
        over();
    }

    function hear(out: string) {
        if (out === previous)
            return;
        previous = out;
        const said = [], asks = [], plain = [];
        let done = false, fail = 0, end = "", auth = "", warning = "", token = "", locked = "";
        for (const line of out.split("\n").filter(Boolean)) {
            let e;
            try {
                e = JSON.parse(line);
            } catch (x) {
                plain.push(line);           // отмена и согласие отвечают обычным текстом
                continue;
            }
            if (!e || typeof e !== "object") {
                plain.push(line);
                continue;
            }
            if (typeof e.auth_warning === "string" && typeof e.auth_token === "string" && /^[0-9]+-[0-9]+$/.test(e.auth_token)) {
                warning = e.auth_warning;
                token = e.auth_token;
            }
            if (typeof e.auth_locked === "string")
                locked = e.auth_locked;
            if (e.running && typeof e.password === "string" && /^[0-9]+-[0-9]+$/.test(e.password))
                auth = e.password;
            if (e.crew !== undefined)
                crewRows(e.crew);
            if (e.say !== undefined) {
                // Ход закачки: одна строка, новая встаёт на место прежней.
                if (String(e.say).startsWith("Скачано ") && String(said[said.length - 1]).startsWith("Скачано "))
                    said.pop();
                said.push(e.say);
            }
            if (Array.isArray(e.models))
                asks.push(e);
            if (e.ask !== undefined)
                asks.push(e.ask);
            if (e.confirmed)
                asked = Math.max(asked, asks.length);
            if (e.end !== undefined)
                end = String(e.end ?? "");
            if (e.fail !== undefined)
                fail = e.fail;
            if (e.over)
                done = true;
            if (e.report !== undefined)
                talk.reportPath = e.report;
        }
        password = done ? "" : auth;
        if (authToken !== token || done || auth)
            authResponding = false;
        authToken = done || auth ? "" : token;
        authWarning = authToken ? warning : "";
        if (JSON.stringify(said) !== JSON.stringify(live))
            live = said;
        const pending = !done && asks.length > asked ? asks[asks.length - 1] : "";
        if (pending)
            asked = asks.length - 1;
        question = typeof pending === "string" ? pending : "";
        const next = pending && typeof pending === "object" ? pending : null;
        if (JSON.stringify(next) !== JSON.stringify(selection))
            selection = next;
        // При ошибке записи оставляем отчёт для копирования.
        if (done && said[0] === "Собираю отчёт…" && end.startsWith("Не смог сохранить отчёт") && asks.length) {
            reportPath = "";
            finish(end.replace("Отчёт выше, скопируй его оттуда.", "Скопируй текст ниже.") + "\n\n" + asks[0], true);
            return;
        }
        if (done) {
            const message = end || plain.join("\n") || (fail ? "Не вышло." : "Готово.");
            finish(fail === 126 || fail === 127 ? locked || "Без пароля ничего не меняю." : message, fail !== 0);
        }
    }

    P5.DataSource {
        id: shell
        engine: "executable"
        onNewData: (source, data) => {
            disconnectSource(source);
            if (source === talk.previewSource) {
                talk.previewed(data["exit code"] === 0 ? data.stdout : "");
            } else if (source.startsWith(talk.helper + " start ") || source.startsWith(talk.helper + " plain ")) {
                if (!talk.busy)
                    return;
                if (data["exit code"] === 0)
                    poll.start();
                else if (data["exit code"] === 1)
                    talk.finish("Тропо занят другим делом. Закончит, попробуй ещё раз.", true);
                else
                    talk.finish("Не удалось начать работу. Проверь свободное место и попробуй снова.", true);
            } else if (source.startsWith(talk.helper + " terminal ")) {
                if (data["exit code"] !== 0 && !talk.busy)
                    talk.finish("Не удалось открыть терминал для Codex.", true);
            } else if (source.startsWith(talk.helper + " auth-answer ")) {
                if (data["exit code"] !== 0)
                    talk.authResponding = false;
            } else if (source.startsWith(talk.helper + " answer ") && data["exit code"] !== 0 && talk.busy) {
                talk.asked = Math.max(0, talk.asked - 1);
                talk.previous = "";
                talk.live = talk.live.concat(["Ответ не дошёл. Попробуй ещё раз."]);
            } else if (source === talk.helper + " read" || source === talk.helper + " read join") {
                const initial = source.endsWith(" join");
                if (initial ? !talk.joining : !talk.busy)
                    return;
                talk.joining = false;
                if (data["exit code"] !== 0 || (!initial && !data.stdout)) {
                    talk.finish("Не удалось узнать, как идёт работа. Открой Тропо ещё раз.", true);
                    return;
                }
                if (initial && data.stdout
                        && (!data.stdout.includes('{"over": true}') || data.stdout.includes('"interrupted":true'))) {
                    talk.busy = true;
                    poll.start();
                }
                if (talk.busy || (!talk.result && data.stdout.includes("Проверяю обновления Arch…")))
                    talk.hear(data.stdout);
            }
        }
    }

    Timer {
        id: poll
        interval: 700
        repeat: true
        onTriggered: shell.connectSource(talk.helper + " read")
    }

    Timer {
        id: deadline
        interval: 3000
        onTriggered: talk.previewed("")
    }
}
