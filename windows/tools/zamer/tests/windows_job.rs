#![cfg(all(windows, feature = "test-fixture"))]
use std::process::Command;

fn run(case: &str, timeout: &str, memory: &str) -> (i32, String) {
    let out = Command::new(env!("CARGO_BIN_EXE_zamer"))
        .args([
            "--yadra",
            "1",
            "--pamyat",
            memory,
            "--raz",
            "1",
            "--timeout-ms",
            timeout,
            "--json",
            "--",
            env!("CARGO_BIN_EXE_zamer-fixture"),
            case,
        ])
        .output()
        .unwrap();
    let status = out.status.code().unwrap();
    let stdout = String::from_utf8_lossy(&out.stdout).into_owned();
    assert!(
        status == 0 || status == 1,
        "zamer failed: {}",
        String::from_utf8_lossy(&out.stderr)
    );
    assert!(stdout.starts_with("{"), "{stdout}");
    (status, stdout)
}
#[test]
fn exits() {
    let (s, t) = run("ok", "5000", "256");
    assert_eq!(s, 0);
    assert!(t.contains("\"status\":\"exited\""));
}
#[test]
fn fails() {
    let (s, t) = run("fail", "5000", "256");
    assert_eq!(s, 1);
    assert!(t.contains("\"exit_code\":7"));
}
#[test]
fn times_out() {
    let (s, t) = run("wait", "500", "256");
    assert_eq!(s, 1);
    assert!(t.contains("\"status\":\"timeout\""));
}
#[test]
fn child_is_in_job() {
    let (s, t) = run("child", "1200", "256");
    assert_eq!(s, 1);
    assert!(t.contains("\"status\":\"timeout\""));
    assert!(t.contains("\"total_processes\":2"), "{t}");
}
#[test]
fn memory_is_limited() {
    let (s, t) = run("memory", "5000", "64");
    assert_eq!(s, 1);
    // Windows completion-port memory notifications are best effort.
    assert!(
        t.contains("\"status\":\"memory_limit\"") || t.contains("\"exit_code\":13"),
        "{t}"
    );
    assert!(!t.contains("\"exit_code\":99"), "{t}");
}

#[test]
fn killing_zamer_kills_measured_process() {
    use std::{
        fs, thread,
        time::{Duration, Instant},
    };
    use windows_sys::Win32::{
        Foundation::{CloseHandle, WAIT_OBJECT_0},
        System::Threading::{OpenProcess, PROCESS_SYNCHRONIZE, WaitForSingleObject},
    };
    let path = std::env::temp_dir().join(format!("zamer-test-{}-pid.txt", std::process::id()));
    let _ = fs::remove_file(&path);
    let mut zamer = Command::new(env!("CARGO_BIN_EXE_zamer"))
        .args([
            "--yadra",
            "1",
            "--pamyat",
            "256",
            "--raz",
            "1",
            "--timeout-ms",
            "20000",
            "--",
            env!("CARGO_BIN_EXE_zamer-fixture"),
        ])
        .arg("mark-wait")
        .arg(&path)
        .current_dir(
            std::path::Path::new(env!("CARGO_BIN_EXE_zamer-fixture"))
                .parent()
                .unwrap(),
        )
        .spawn()
        .unwrap();
    // Always kill the wrapper before asserting, so a failed test cannot leak a process.
    let deadline = Instant::now() + Duration::from_secs(5);
    let pid = loop {
        if let Ok(s) = fs::read_to_string(&path)
            && let Ok(pid) = s.parse::<u32>()
        {
            break Some(pid);
        }
        if Instant::now() >= deadline {
            break None;
        }
        thread::sleep(Duration::from_millis(20));
    };
    let handle = pid.map_or(std::ptr::null_mut(), |n| unsafe {
        OpenProcess(PROCESS_SYNCHRONIZE, 0, n)
    });
    let _ = zamer.kill();
    let _ = zamer.wait();
    let _ = fs::remove_file(path);
    assert!(
        !handle.is_null(),
        "fixture did not start or could not open process"
    );
    let waited = unsafe { WaitForSingleObject(handle, 5000) };
    unsafe {
        CloseHandle(handle);
    }
    assert_eq!(
        waited, WAIT_OBJECT_0,
        "measured process survived wrapper termination"
    );
}
