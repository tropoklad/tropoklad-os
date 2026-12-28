use std::ffi::OsString;
use std::time::Duration;

#[derive(Debug)]
pub struct Config {
    pub cores: u32,
    pub memory_mib: usize,
    pub runs: usize,
    pub timeout: Duration,
    pub window: bool,
    pub json: bool,
    pub command: Vec<OsString>,
}

pub const HELP: &str = "zamer.exe --yadra 2 --pamyat 4096 --raz 5 [--okno] [--json] [--timeout-ms 30000] -- программа.exe аргументы\n--yadra — логические процессоры; --pamyat — МБ (MiB) на всё дерево; --raz — повторы; --okno — до первого видимого окна; --json — машиночитаемый результат; --timeout-ms — предел одного запуска (по умолчанию 30000).";

pub fn parse(args: impl IntoIterator<Item = OsString>) -> Result<Config, String> {
    let mut args = args.into_iter();
    let mut cfg = Config {
        cores: 2,
        memory_mib: 4096,
        runs: 5,
        timeout: Duration::from_secs(30),
        window: false,
        json: false,
        command: vec![],
    };
    let mut seen: Vec<String> = vec![];
    while let Some(arg) = args.next() {
        let arg = arg.to_str().ok_or("Недопустимый параметр.")?;
        if arg == "--" {
            cfg.command.extend(args);
            break;
        }
        if seen.iter().any(|a| a == arg) {
            return Err(format!("Повтор параметра {arg}"));
        }
        seen.push(arg.into());
        let mut number = || -> Result<u64, String> {
            args.next()
                .and_then(|n| n.to_str()?.parse().ok())
                .ok_or_else(|| format!("{arg}: ожидается целое число"))
        };
        match arg {
            "--yadra" => cfg.cores = u32::try_from(number()?).map_err(|_| "Слишком много ядер")?,
            "--pamyat" => {
                cfg.memory_mib = usize::try_from(number()?).map_err(|_| "Слишком много памяти")?
            }
            "--raz" => {
                cfg.runs = usize::try_from(number()?).map_err(|_| "Слишком много повторов")?
            }
            "--timeout-ms" => cfg.timeout = Duration::from_millis(number()?),
            "--okno" => cfg.window = true,
            "--json" => cfg.json = true,
            _ => return Err(format!("Неизвестный параметр: {arg}")),
        }
    }
    if cfg.command.first().is_none_or(|s| s.is_empty()) {
        return Err("После -- укажи программу.".into());
    }
    if cfg.cores == 0 || cfg.cores > usize::BITS {
        return Err("Число ядер: от 1 до размера маски процессора.".into());
    }
    if cfg.memory_mib == 0 || cfg.memory_mib.checked_mul(1024 * 1024).is_none() {
        return Err("Недопустимый предел памяти.".into());
    }
    if cfg.runs == 0 || cfg.runs > 1000 {
        return Err("Число повторов: от 1 до 1000.".into());
    }
    if cfg.timeout.is_zero() || cfg.timeout > Duration::from_secs(3600) {
        return Err("Таймаут: от 1 мс до 1 часа.".into());
    }
    Ok(cfg)
}

/// Select exactly n allowed logical processors. No silent reduction.
pub fn select_affinity(allowed: usize, n: u32) -> Option<usize> {
    if n == 0 || n > allowed.count_ones() {
        return None;
    }
    let mut rest = allowed;
    let mut result = 0;
    for _ in 0..n {
        let bit = 1usize << rest.trailing_zeros();
        result |= bit;
        rest &= !bit;
    }
    Some(result)
}

/// Quote arbitrary UTF-16 Windows arguments using CRT backslash/quote rules.
/// Windows CreateProcessW does not invoke cmd.exe.
pub fn quote_arg(arg: &[u16]) -> Vec<u16> {
    const QUOTE: u16 = b'"' as u16;
    const SLASH: u16 = b'\\' as u16;
    let mut result = vec![QUOTE];
    let mut slashes = 0;
    for &ch in arg {
        if ch == SLASH {
            slashes += 1;
            continue;
        }
        let count = if ch == QUOTE {
            slashes * 2 + 1
        } else {
            slashes
        };
        result.extend(std::iter::repeat_n(SLASH, count));
        slashes = 0;
        result.push(ch);
    }
    result.extend(std::iter::repeat_n(SLASH, slashes * 2));
    result.push(QUOTE);
    result
}

#[derive(Clone, Copy, Debug, PartialEq, Eq)]
pub enum Outcome {
    Exited,
    Window,
    Failed,
    Timeout,
    NoWindow,
    MemoryLimit,
}
impl Outcome {
    pub fn key(self) -> &'static str {
        match self {
            Self::Exited => "exited",
            Self::Window => "window",
            Self::Failed => "failed",
            Self::Timeout => "timeout",
            Self::NoWindow => "no_window",
            Self::MemoryLimit => "memory_limit",
        }
    }
    pub fn russian(self) -> &'static str {
        match self {
            Self::Exited => "вышла",
            Self::Window => "окно",
            Self::Failed => "ошибка программы",
            Self::Timeout => "таймаут",
            Self::NoWindow => "окна нет",
            Self::MemoryLimit => "лимит памяти",
        }
    }
    pub fn success(self) -> bool {
        matches!(self, Self::Exited | Self::Window)
    }
}

#[derive(Debug)]
pub struct Measurement {
    pub outcome: Outcome,
    pub elapsed_ms: f64,
    pub cpu_ms: f64,
    pub peak_bytes: u64,
    pub total_processes: u32,
    /// Only the root process's natural exit code, not our forced exit.
    pub exit_code: Option<u32>,
    pub memory_limit_notification: bool,
}

#[derive(Debug, PartialEq)]
pub struct Stats {
    pub min: f64,
    pub mean: f64,
    pub max: f64,
}

pub fn stats(values: impl IntoIterator<Item = f64>) -> Option<Stats> {
    let mut min = f64::INFINITY;
    let mut max = f64::NEG_INFINITY;
    let mut sum = 0.0;
    let mut n = 0;
    for v in values {
        min = min.min(v);
        max = max.max(v);
        sum += v;
        n += 1;
    }
    (n != 0).then(|| Stats {
        min,
        mean: sum / f64::from(n),
        max,
    })
}

pub fn report(runs: &[Measurement], cfg: &Config) -> String {
    use std::fmt::Write;
    let ok: Vec<_> = runs.iter().filter(|r| r.outcome.success()).collect();
    let metrics = [
        (
            "time_ms",
            "Время, мс",
            stats(ok.iter().map(|r| r.elapsed_ms)),
        ),
        ("cpu_ms", "CPU, мс", stats(ok.iter().map(|r| r.cpu_ms))),
        (
            "peak_mib",
            "Пик памяти, MiB",
            stats(ok.iter().map(|r| r.peak_bytes as f64 / 1048576.0)),
        ),
    ];
    let mut out = String::new();
    if cfg.json {
        let _ = write!(
            out,
            "{{\"cores\":{},\"memory_mib\":{},\"window_mode\":{},\"timeout_ms\":{},\"runs\":[",
            cfg.cores,
            cfg.memory_mib,
            cfg.window,
            cfg.timeout.as_millis()
        );
        for (i, r) in runs.iter().enumerate() {
            if i != 0 {
                out.push(',');
            }
            let code = r.exit_code.map_or("null".into(), |x| x.to_string());
            let _ = write!(
                out,
                "{{\"run\":{},\"status\":\"{}\",\"elapsed_ms\":{:.3},\"cpu_ms\":{:.3},\"peak_bytes\":{},\"total_processes\":{},\"exit_code\":{},\"memory_limit_notification\":{}}}",
                i + 1,
                r.outcome.key(),
                r.elapsed_ms,
                r.cpu_ms,
                r.peak_bytes,
                r.total_processes,
                code,
                r.memory_limit_notification
            );
        }
        let _ = write!(out, "],\"successful\":{},\"summary\":{{", ok.len());
        for (i, (key, _, value)) in metrics.iter().enumerate() {
            if i != 0 {
                out.push(',');
            }
            let _ = write!(out, "\"{key}\":");
            if let Some(s) = value {
                let _ = write!(
                    out,
                    "{{\"best\":{:.3},\"mean\":{:.3},\"worst\":{:.3}}}",
                    s.min, s.mean, s.max
                );
            } else {
                out.push_str("null");
            }
        }
        out.push_str("}}");
    } else {
        let mode = if cfg.window {
            "до первого окна"
        } else {
            "до выхода дерева"
        };
        let _ = writeln!(
            out,
            "Замер {mode}: {} ядер, {} MiB, {} запусков, {} успешных",
            cfg.cores,
            cfg.memory_mib,
            runs.len(),
            ok.len()
        );
        let _ = writeln!(
            out,
            "Раз | Итог | Время, мс | CPU, мс | Пик, MiB | Процессы | Код"
        );
        for (i, r) in runs.iter().enumerate() {
            let code = r.exit_code.map_or("—".into(), |v| format!("0x{v:08X}"));
            let _ = writeln!(
                out,
                "{} | {} | {:.1} | {:.1} | {:.1} | {} | {}",
                i + 1,
                r.outcome.russian(),
                r.elapsed_ms,
                r.cpu_ms,
                r.peak_bytes as f64 / 1048576.,
                r.total_processes,
                code
            );
        }
        let _ = writeln!(
            out,
            "\nПоказатель | Лучший | Средний | Худший (только успешные)"
        );
        for (_, label, s) in metrics {
            if let Some(s) = s {
                let _ = writeln!(out, "{label} | {:.1} | {:.1} | {:.1}", s.min, s.mean, s.max);
            } else {
                let _ = writeln!(out, "{label} | — | — | —");
            }
        }
    }
    out
}

#[cfg(test)]
mod tests {
    use super::*;
    fn args(s: &[&str]) -> Vec<OsString> {
        s.iter().map(OsString::from).collect()
    }
    #[test]
    fn parses_and_preserves_args() {
        let c = parse(args(&[
            "--yadra", "2", "--pamyat", "4096", "--raz", "5", "--okno", "--json", "--", "a b.exe",
            "x y", "--okno",
        ]))
        .unwrap();
        assert_eq!(c.command, args(&["a b.exe", "x y", "--okno"]));
        assert!(c.window && c.json);
    }
    #[test]
    fn invalid_input() {
        for a in [
            &["--raz", "0", "--", "app"][..],
            &["--yadra", "0", "--", "app"],
            &["--pamyat", "0", "--", "app"],
            &["--json", "--json", "--", "app"],
            &["--timeout-ms", "0", "--", "app"],
            &["app"],
            &["--"],
        ] {
            assert!(parse(args(a)).is_err());
        }
    }
    #[test]
    fn affinity_exact() {
        assert_eq!(select_affinity(0b10110, 2), Some(0b110));
        assert_eq!(select_affinity(0b10110, 4), None);
    }
    #[test]
    fn quotes_windows_arguments() {
        let q = |a: &str| {
            String::from_utf16(&quote_arg(&a.encode_utf16().collect::<Vec<_>>())).unwrap()
        };
        assert_eq!(q(""), "\"\"");
        assert_eq!(q("a b"), "\"a b\"");
        assert_eq!(q("a\"b"), "\"a\\\"b\"");
        assert_eq!(q("a\\"), "\"a\\\\\"");
    }
    #[test]
    fn statistics() {
        assert_eq!(
            stats([5., 1., 3.]),
            Some(Stats {
                min: 1.,
                mean: 3.,
                max: 5.
            })
        );
        assert_eq!(stats([]), None);
    }
}
