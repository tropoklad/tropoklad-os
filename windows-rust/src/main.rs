use std::io::{self, Write};
use tropo_rust::{
    Intent, confirmed,
    gate::{Gate, GateError, NoLiveTransport},
    route, windows,
};

fn prompt(text: &str) -> io::Result<Option<String>> {
    print!("{text}");
    io::stdout().flush()?;
    let mut line = String::new();
    if io::stdin().read_line(&mut line)? == 0 {
        return Ok(None);
    }
    Ok(Some(line.trim().to_string()))
}
fn main() -> io::Result<()> {
    if std::env::args().nth(1).as_deref() == Some("--version") {
        println!("Тропо Rust {}", env!("CARGO_PKG_VERSION"));
        return Ok(());
    }
    println!(
        "Тропо Rust {} | прототип для Windows",
        env!("CARGO_PKG_VERSION")
    );
    println!("Напиши «помощь» для списка команд. «выход» завершает работу.");
    let mut history: Vec<&'static str> = Vec::new();
    let mut gate = Gate::new(NoLiveTransport);
    while let Some(line) = prompt("Ты: ")? {
        let mut intent = route(&line);
        if intent == Intent::Unknown {
            intent = match gate.choose(&line) {
                Ok(i) => i,
                Err(GateError::ConsentRequired) => {
                    println!("Тропо: Не понял. ИИ отключён; напиши «помощь».");
                    continue;
                }
                Err(GateError::Unavailable) => {
                    println!(
                        "Тропо: Встроенный шлюз пока не подключён в этой сборке. Работаю офлайн."
                    );
                    continue;
                }
                Err(e) => {
                    println!("Тропо: Ответ ИИ не принят: {e:?}. Действие не выполнено.");
                    continue;
                }
            };
        }
        match intent {
            Intent::Exit => break,
            Intent::About => {
                println!(
                    "Тропо: проверь компьютер | нет звука | нет интернета | мало места | настройки звука | настройки сети | настройки хранилища | открой калькулятор | открой блокнот | открой проводник | история | ключ | забудь ключ | выход"
                );
                println!(
                    "В этой версии: только диагностика и открытие окон, без изменения системных настроек."
                );
            }
            Intent::History => {
                if history.is_empty() {
                    println!("Тропо: История пуста.");
                } else {
                    for (n, item) in history.iter().enumerate() {
                        println!("{}. {}", n + 1, item);
                    }
                }
            }
            Intent::EnableAi => {
                println!(
                    "Тропо: В будущей интеграции фраза будет передаваться шлюзу автора и сторонней модели. Пока живой шлюз отключён."
                );
                if prompt("Разрешить обращение к шлюзу в этом сеансе? (да/нет): ")?
                    .as_deref()
                    .is_some_and(confirmed)
                {
                    gate.consent(true);
                    println!("Тропо: Согласие принято для сеанса. Сеть не использована.");
                } else {
                    gate.consent(false);
                    println!("Тропо: ИИ отключён.");
                }
            }
            Intent::DisableAi => {
                gate.consent(false);
                println!("Тропо: ИИ отключён.");
            }
            Intent::Unknown => println!("Тропо: Не понял, ничего не сделал."),
            action => {
                if action.needs_confirmation() {
                    let msg = format!("Тропо: {}? (да/нет): ", action.label());
                    if !prompt(&msg)?.as_deref().is_some_and(confirmed) {
                        println!("Тропо: Отменено.");
                        continue;
                    }
                }
                match windows::execute(action) {
                    Ok(text) => {
                        println!("Тропо: {text}");
                        history.push(action.label());
                    }
                    Err(e) => println!("Тропо: {e}"),
                }
            }
        }
    }
    Ok(())
}
