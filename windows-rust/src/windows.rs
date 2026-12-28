use crate::{App, Intent};

/// All invocations are fixed by the code. No user text or AI output is
/// interpolated into shell commands.
pub fn execute(intent: Intent) -> Result<String, String> {
    #[cfg(windows)]
    {
        match intent {
            Intent::Check => powershell(CHECK),
            Intent::Sound => powershell(SOUND),
            Intent::Net => powershell(NET),
            Intent::Space => powershell(SPACE),
            Intent::SoundSettings => open("explorer.exe", &["ms-settings:sound"]),
            Intent::NetworkSettings => open("explorer.exe", &["ms-settings:network"]),
            Intent::StorageSettings => open("explorer.exe", &["ms-settings:storagesense"]),
            Intent::Open(App::Calculator) => open("System32\\calc.exe", &[]),
            Intent::Open(App::Notepad) => open("System32\\notepad.exe", &[]),
            Intent::Open(App::Explorer) => open("explorer.exe", &[]),
            _ => Err("Действие не реализовано как системная операция.".into()),
        }
    }
    #[cfg(not(windows))]
    {
        let _ = (intent, App::Calculator);
        Err("Для этой операции нужна Windows; система не изменена.".into())
    }
}
#[cfg(windows)]
const CHECK: &str = r#"
$os = Get-CimInstance Win32_OperatingSystem -ErrorAction Stop
$ram = [math]::Round($os.FreePhysicalMemory / 1MB, 2)
Write-Output ("Windows: " + $os.Caption)
Write-Output ("Свободная RAM, ГБ: " + $ram)
Get-CimInstance Win32_LogicalDisk -Filter 'DriveType=3' | Select-Object DeviceID,@{N='FreeGB';E={[math]::Round($_.FreeSpace/1GB,2)}} | Format-Table -AutoSize | Out-String
"#;
#[cfg(windows)]
const SOUND: &str = r#"
Get-Service AudioSrv,AudioEndpointBuilder -ErrorAction Stop | Select-Object Name,Status | Format-Table -AutoSize | Out-String
Get-CimInstance Win32_SoundDevice | Select-Object Name,Status | Format-Table -AutoSize | Out-String
"#;
#[cfg(windows)]
const NET: &str = r#"
Get-NetAdapter -ErrorAction Stop | Select-Object Name,Status,LinkSpeed | Format-Table -AutoSize | Out-String
Get-NetIPConfiguration | Select-Object InterfaceAlias,@{N='Gateway';E={$_.IPv4DefaultGateway.NextHop}} | Format-Table -AutoSize | Out-String
"#;
#[cfg(windows)]
const SPACE: &str = r#"
Get-CimInstance Win32_LogicalDisk -Filter 'DriveType=3' -ErrorAction Stop | Select-Object DeviceID,@{N='SizeGB';E={[math]::Round($_.Size/1GB,2)}},@{N='FreeGB';E={[math]::Round($_.FreeSpace/1GB,2)}} | Format-Table -AutoSize | Out-String
"#;

#[cfg(windows)]
fn system_path(path: &str) -> Result<std::path::PathBuf, String> {
    let root = std::env::var_os("SystemRoot").ok_or("Не найден SystemRoot.")?;
    Ok(std::path::PathBuf::from(root).join(path))
}
#[cfg(windows)]
fn powershell(script: &str) -> Result<String, String> {
    use std::process::Command;
    // The command text is fixed, not interpolated with user input.
    // The UTF-8 output setting prevents mojibake in the Russian console.
    let script = format!(
        "[Console]::OutputEncoding=[Text.UTF8Encoding]::new($false);$ErrorActionPreference='Stop';\n{}",
        script
    );
    let output = Command::new(system_path(
        "System32\\WindowsPowerShell\\v1.0\\powershell.exe",
    )?)
    .args(["-NoProfile", "-NonInteractive", "-Command", &script])
    .output()
    .map_err(|e| format!("Не удалось запустить диагностику: {e}"))?;
    if !output.status.success() {
        return Err(format!(
            "Диагностика завершилась ошибкой: {}",
            String::from_utf8_lossy(&output.stderr).trim()
        ));
    }
    Ok(String::from_utf8_lossy(&output.stdout).trim().to_owned())
}
#[cfg(windows)]
fn open(path: &str, args: &[&str]) -> Result<String, String> {
    std::process::Command::new(system_path(path)?)
        .args(args)
        .spawn()
        .map_err(|e| format!("Не удалось отправить запрос Windows: {e}"))?;
    Ok("Запрос на открытие отправлен Windows; окно не проверено.".into())
}
