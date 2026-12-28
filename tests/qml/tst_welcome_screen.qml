import QtQuick
import QtTest

TestCase {
    name: "WelcomeScreen"
    when: windowShown

    function test_screenChange() {
        const component = Qt.createComponent("../../src/desktop/window/welcome.qml");
        compare(component.status, Component.Ready, component.errorString());
        const win = createTemporaryObject(component, null);
        verify(win);
        win.availableWidth = 0;
        win.availableHeight = 0;
        compare(win.width, win.u * 46);
        compare(win.height, win.u * 36);
        verify(win.minimumWidth > 0 && win.minimumHeight > 0);
        win.availableWidth = 320;
        win.availableHeight = 240;
        compare(win.width, 288);
        compare(win.height, 192);
        verify(win.minimumWidth <= win.width && win.minimumHeight <= win.height);
        win.close();
    }
}
