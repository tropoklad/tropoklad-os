use std::io::Write;
use std::process::{Command, Stdio};

fn run(input: &str) -> String {
    let mut child = Command::new(env!("CARGO_BIN_EXE_tropo-rust"))
        .stdin(Stdio::piped())
        .stdout(Stdio::piped())
        .spawn()
        .expect("start");
    child
        .stdin
        .take()
        .unwrap()
        .write_all(input.as_bytes())
        .unwrap();
    let result = child.wait_with_output().unwrap();
    assert!(result.status.success());
    String::from_utf8(result.stdout).unwrap()
}

#[test]
fn cancel_prevents_action() {
    let text = run("открой калькулятор\nнет\nистория\nвыход\n");
    assert!(text.contains("Отменено"));
    assert!(text.contains("История пуста"));
    assert!(!text.contains("Запрос на открытие отправлен"));
}

#[test]
fn ai_consent_and_revocation_offline() {
    let text = run("ключ\nда\nнеизвестная команда\nзабудь ключ\nнеизвестная команда\nвыход\n");
    assert!(text.contains("Сеть не использована"));
    assert!(text.contains("Встроенный шлюз пока не подключён"));
    assert!(text.contains("Не понял. ИИ отключён"));
}

#[test]
fn version_flag() {
    let result = Command::new(env!("CARGO_BIN_EXE_tropo-rust"))
        .arg("--version")
        .output()
        .unwrap();
    assert!(result.status.success());
    assert!(
        String::from_utf8(result.stdout)
            .unwrap()
            .contains(env!("CARGO_PKG_VERSION"))
    );
}
