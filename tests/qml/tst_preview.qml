import QtQuick
import QtTest
import org.kde.plasma.plasma5support as P5
import "../../src/desktop/window" as Assistant

TestCase {
    name: "Preview"
    visible: true
    when: windowShown
    readonly property string payload: JSON.stringify("нет звука")
    readonly property string digest: "a".repeat(64)
    readonly property string offer: JSON.stringify({ask: "Включить звук?", digest: digest})
    property var shell

    function initTestCase() {
        shell = Array.from(talk.data).find(x => x instanceof P5.DataSource);
    }

    Assistant.Talk {
        id: talk
        property var sent: []
        function send(command: string, file: string, text: string) {
            sent.push({command, file, text});
        }
    }

    function init() {
        talk.sent = [];
        talk.start(["do", "--lines"], payload);
        verify(talk.busy);
        compare(talk.sent.length, 1);
        compare(talk.sent[0].text, payload);
        compare(talk.sent[0].command, talk.helper + " preview " + talk.sent[0].file);
    }

    function cleanup() { talk.finish("", false); }

    function reply(out, code = 0) {
        shell.newData(talk.sent[0].command, {"exit code": code, stdout: out});
    }

    function test_words() {
        reply('{"end":"Проверь динамики"}');
        compare(talk.result, "Проверь динамики");
        verify(!talk.busy && !talk.request);
        compare(talk.sent.length, 1);
    }

    function test_decline() {
        reply(offer);
        compare(talk.question, "Включить звук?");
        talk.answer(false);
        talk.answer(true);
        verify(!talk.busy && !talk.question && !talk.digest && !talk.request);
        compare(talk.sent.length, 1);
    }

    function test_once() {
        talk.start(["do", "--lines"], payload);
        reply(offer);
        compare(talk.sent.length, 1);
        talk.answer(true);
        talk.answer(true);
        compare(talk.sent.length, 2);
        const start = talk.sent[1];
        compare(start.text, payload);
        compare(start.command, talk.helper + " start " + start.file + " 'do' '--lines' '--approved' '" + digest + "'");
        verify(!talk.question && talk.busy && !talk.request);
        talk.hear('{"ask":"Другая починка?"}');
        compare(talk.question, "Другая починка?");
    }

    function test_fallback_data() {
        return [{tag: "unknown", out: '{"unknown":true}'}, {tag: "broken", out: '{"ask":'},
                {tag: "failed", out: offer, code: 1}, {tag: "invalid", out: '{"ask":"?","digest":"bad"}'}];
    }

    function test_fallback(row) {
        reply(row.out, row.code);
        compare(talk.sent.length, 2);
        const start = talk.sent[1];
        compare(start.command, talk.helper + " start " + start.file + " 'do' '--lines'");
        compare(start.text, payload);
        talk.hear(['{"fail":126}', '{"over":true}'].join("\n"));
        verify(talk.failed && !talk.busy && !talk.question);
        verify(talk.result.includes("Без пароля"));
    }

    function test_timeout() {
        tryVerify(() => talk.sent.length === 2, 3500);
        reply(offer);
        verify(!talk.question && talk.busy);
        compare(talk.sent.length, 2);
        shell.newData(talk.sent[1].command, {"exit code": 1});
        verify(!talk.busy && talk.failed);
    }

    Assistant.Password { id: bar; conversation: talk }

    function test_password() {
        talk.finish("", false);
        talk.joining = true;
        const waiting = JSON.stringify({running: true, password: "12-34"});
        shell.newData(talk.helper + " read join", {"exit code": 0, stdout: waiting});
        verify(talk.busy && !talk.joining);
        compare(talk.password, "12-34");
        verify(bar.visible);
        const items = Array.from(bar.contentItem.children);
        verify(items.some(item => item.text === "Жду пароль. Его окно может быть под этим"));
        items.find(item => item.text === "Отменить").clicked();
        compare(talk.sent[1].command, talk.helper + " cancel 12-34");
        verify(talk.busy);
        talk.hear('{"running": true}\n{"say":"Начал"}');
        verify(!bar.visible && !talk.password && talk.busy);
        compare(talk.live[0], "Начал");
        talk.cancelPassword();
        compare(talk.sent.length, 2);
    }

    function test_auth_warning_and_try() {
        reply('{"unknown":true}');
        verify(!bar.visible && !talk.authToken);
        talk.hear('{"running": true}\n{"auth_warning":"Осталась одна попытка. Ещё одна отмена или ошибка, и пароль закроется на 10 минут.","auth_token":"12-34"}');
        verify(bar.visible && !talk.password && talk.busy);
        compare(talk.authToken, "12-34");
        const items = Array.from(bar.contentItem.children);
        verify(items.some(item => item.text === talk.authWarning && item.visible));
        const attempt = items.find(item => item.text === "Всё равно попробовать");
        verify(attempt.visible && attempt.enabled);
        attempt.clicked();
        compare(talk.sent[2].command, talk.helper + " auth-answer 12-34 try");
        verify(!attempt.enabled);
        attempt.clicked();
        compare(talk.sent.length, 3);
        talk.hear('{"running":true,"password":"56-78"}');
        verify(!talk.authToken && !talk.authWarning && bar.visible);
        verify(!attempt.visible);
        verify(items.some(item => item.text === "Жду пароль. Его окно может быть под этим"));
        talk.hear('{"fail":126}\n{"over":true}');
        compare(talk.result, "Без пароля ничего не меняю.");
    }

    function test_auth_warning_cancel_and_escape() {
        reply('{"unknown":true}');
        const gate = '{"running": true}\n{"auth_warning":"Пароль закрыт до 13:45.","auth_token":"12-35"}';
        talk.hear(gate);
        const cancel = Array.from(bar.contentItem.children).find(item => item.text === "Отменить");
        verify(bar.visible && cancel.visible);
        cancel.clicked();
        compare(talk.sent[2].command, talk.helper + " auth-answer 12-35 cancel");
        talk.hear('{"end":"По твоему решению ничего не менял."}\n{"over":true}');
        verify(!bar.visible && !talk.busy);
        talk.busy = true;
        talk.hear(gate.replace("12-35", "12-36"));
        cancel.forceActiveFocus();
        keyClick(Qt.Key_Escape);
        tryVerify(() => talk.sent.length === 4);
        compare(talk.sent[3].command, talk.helper + " auth-answer 12-36 cancel");
    }

    function test_auth_after_refusal() {
        reply('{"unknown":true}');
        talk.hear('{"running":true,"password":"12-34"}');
        talk.hear('{"auth_locked":"Пароль закрыт до 13:45: было три отмены или ошибки."}\n{"fail":126}\n{"over":true}');
        verify(!bar.visible && !talk.busy && !talk.password);
        compare(talk.result, "Пароль закрыт до 13:45: было три отмены или ошибки.");
    }

    function test_auth_join() {
        talk.finish("", false);
        talk.joining = true;
        const gate = '{"running": true}\n{"auth_warning":"Пароль закрыт.","auth_token":"12-39"}';
        shell.newData(talk.helper + " read join", {"exit code": 0, stdout: gate});
        verify(talk.busy && bar.visible && !talk.password);
        compare(talk.authToken, "12-39");
    }

    function test_password_closed() {
        reply('{"unknown":true}');
        talk.hear('{"running": true}');
        verify(!talk.password);
        talk.hear('{"running":true,"password":"12-34"}');
        verify(!!talk.password);
        talk.hear('{"fail":126}\n{"over":true}');
        verify(!talk.busy && !talk.password && talk.failed);
        compare(talk.result, "Без пароля ничего не меняю.");
    }

    function test_reopen() {
        talk.finish("", false);
        talk.joining = true;
        const log = ['{"ask":"Другая починка?"}', '{"say":', '{"interrupted":true,"end":"Работа прервалась."}',
                     '{"fail":1}', '{"over": true}'].join("\n");
        shell.newData(talk.helper + " read join", {"exit code": 0, stdout: log});
        verify(!talk.busy && !talk.joining && !talk.question && talk.failed);
        compare(talk.result, "Работа прервалась.");
    }

    function test_closed() {
        talk.finish("", false);
        reply(offer);
        verify(!talk.question && !talk.busy);
        compare(talk.sent.length, 1);
    }

    function test_terminal() {
        talk.finish("", false);
        talk.terminal(["do"], payload);
        const last = talk.sent[1];
        compare(last.command, talk.helper + " terminal " + last.file + " 'do'");
        compare(last.text, payload);
        verify(!talk.busy);
    }
}
