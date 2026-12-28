#[cfg(windows)]
mod win;
use zamer::{HELP, parse, report};

fn main() -> std::process::ExitCode {
    let args: Vec<_> = std::env::args_os().skip(1).collect();
    if args.len() == 1 && (args[0] == "--help" || args[0] == "-h") {
        println!("{HELP}");
        return std::process::ExitCode::SUCCESS;
    }
    if args.len() == 1 && args[0] == "--version" {
        println!("zamer {}", env!("CARGO_PKG_VERSION"));
        return std::process::ExitCode::SUCCESS;
    }
    let cfg = match parse(args) {
        Ok(c) => c,
        Err(e) => {
            eprintln!("{e}\n{HELP}");
            return std::process::ExitCode::from(2);
        }
    };
    #[cfg(windows)]
    {
        let mut rows = Vec::new();
        for n in 0..cfg.runs {
            match win::measure(&cfg) {
                Ok(row) => rows.push(row),
                Err(e) => {
                    eprintln!("Запуск {}: {e}", n + 1);
                    return std::process::ExitCode::from(2);
                }
            }
        }
        println!("{}", report(&rows, &cfg));
        if rows.iter().all(|r| r.outcome.success()) {
            std::process::ExitCode::SUCCESS
        } else {
            std::process::ExitCode::from(1)
        }
    }
    #[cfg(not(windows))]
    {
        let _ = (cfg, report);
        eprintln!("Для замера нужна Windows 10 или новее.");
        std::process::ExitCode::from(2)
    }
}
