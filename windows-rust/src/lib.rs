//! Safe local intent routing and the creator AI response boundary.
pub mod gate;
pub mod windows;

#[derive(Debug, Clone, Copy, PartialEq, Eq)]
pub enum App {
    Calculator,
    Notepad,
    Explorer,
}

#[derive(Debug, Clone, Copy, PartialEq, Eq)]
pub enum Intent {
    Check,
    Sound,
    Net,
    Space,
    SoundSettings,
    NetworkSettings,
    StorageSettings,
    Open(App),
    History,
    About,
    EnableAi,
    DisableAi,
    Unknown,
    Exit,
}
impl Intent {
    pub fn needs_confirmation(self) -> bool {
        matches!(
            self,
            Self::SoundSettings | Self::NetworkSettings | Self::StorageSettings | Self::Open(_)
        )
    }
    pub fn label(self) -> &'static str {
        match self {
            Self::Check => "Диагностика компьютера",
            Self::Sound => "Проверка звука",
            Self::Net => "Проверка сети",
            Self::Space => "Проверка диска",
            Self::SoundSettings => "Открыть настройки звука",
            Self::NetworkSettings => "Открыть настройки сети",
            Self::StorageSettings => "Открыть настройки хранилища",
            Self::Open(App::Calculator) => "Открыть калькулятор",
            Self::Open(App::Notepad) => "Открыть Блокнот",
            Self::Open(App::Explorer) => "Открыть Проводник",
            Self::History => "История сеанса",
            Self::About => "Возможности",
            Self::EnableAi => "Разрешить обращение к ИИ",
            Self::DisableAi => "Отключить ИИ",
            Self::Unknown => "Неизвестная команда",
            Self::Exit => "Выход",
        }
    }
}

pub fn route(input: &str) -> Intent {
    let normalized = input.trim().to_lowercase().replace('ё', "е");
    route_normalized(&normalized.split_whitespace().collect::<Vec<_>>().join(" "))
}

fn route_normalized(s: &str) -> Intent {
    use Intent::*;
    match s {
        "проверь компьютер" | "диагностика" | "как дела у компьютера" => {
            Check
        }
        "нет звука" | "проверь звук" | "пропал звук" => Sound,
        "нет интернета" | "проверь интернет" | "проверь сеть" => {
            Net
        }
        "мало места" | "проверь диск" | "сколько места" => Space,
        "настройки звука" | "покажи настройки звука" => {
            SoundSettings
        }
        "настройки сети" | "покажи настройки сети" => {
            NetworkSettings
        }
        "настройки хранилища" => StorageSettings,
        "открой калькулятор" => Open(App::Calculator),
        "открой блокнот" => Open(App::Notepad),
        "открой проводник" => Open(App::Explorer),
        "история" => History,
        "помощь" | "что умеешь" | "что ты умеешь" | "ты кто" => {
            About
        }
        "ключ" | "включи ии" => EnableAi,
        "забудь ключ" | "выключи ии" => DisableAi,
        "выход" | "quit" | "exit" => Exit,
        _ => Unknown,
    }
}

pub fn confirmed(input: &str) -> bool {
    matches!(input.trim().to_lowercase().as_str(), "да" | "yes" | "lf")
}

#[cfg(test)]
mod tests {
    use super::*;
    #[test]
    fn local_intents() {
        assert_eq!(route("  НЕТ   ЗВУКА "), Intent::Sound);
        assert_eq!(route("проверь компьютер"), Intent::Check);
        assert_eq!(route("открой калькулятор"), Intent::Open(App::Calculator));
        assert_eq!(route("забудь ключ"), Intent::DisableAi);
    }
    #[test]
    fn no_shell_commands() {
        for s in [
            "открой powershell",
            "cmd.exe",
            "открой калькулятор & whoami",
            "удали всё",
        ] {
            assert_eq!(route(s), Intent::Unknown);
        }
    }
    #[test]
    fn confirmation_is_explicit() {
        assert!(confirmed(" ДА "));
        for s in ["д", "y", "да нет", "нет", ""] {
            assert!(!confirmed(s));
        }
        assert!(Intent::Open(App::Notepad).needs_confirmation());
        assert!(!Intent::Check.needs_confirmation());
    }
}
