import QtQuick
import QtQuick.Controls as QQC
import QtTest

TestCase {
    name: "AppStream"
    when: windowShown

    function findGoal(item) {
        if (item instanceof QQC.TextField && item.maximumLength === 8000)
            return item;
        for (const child of item.children) {
            const field = findGoal(child);
            if (field)
                return field;
        }
        return null;
    }

    function test_draft_data() {
        return [{tag: "valid", pkg: "krita"}, {tag: "invalid", pkg: ""}];
    }

    function test_draft(data) {
        const component = Qt.createComponent("../../src/desktop/window/main.qml");
        compare(component.status, Component.Ready, component.errorString());
        const args = ["--appstream", data.pkg, "/tmp"];
        const win = createTemporaryObject(component, null, {launchArguments: args});
        verify(win);
        const field = findGoal(win.contentItem);
        verify(field);
        compare(field.text, data.pkg ? "поставь krita" : "");
        if (!data.pkg)
            compare(field.placeholderText, "Не понял ссылку");
        compare(win.wish, "");
        verify(!win.busy);
        win.close();
    }
}
