//! Test-only executable, never included in the release build.
fn main() {
    match std::env::args().nth(1).as_deref() {
        Some("ok") => {}
        Some("fail") => std::process::exit(7),
        Some("wait") => std::thread::sleep(std::time::Duration::from_secs(60)),
        Some("child") => {
            // Intentionally leave child to test Job Object cleanup.
            #[allow(clippy::zombie_processes)]
            let _child = std::process::Command::new(std::env::current_exe().unwrap())
                .arg("wait")
                .spawn()
                .unwrap();
            // The root exits while its child stays active.
        }
        Some("mark-wait") => {
            let path = std::env::args_os().nth(2).unwrap();
            std::fs::write(path, std::process::id().to_string()).unwrap();
            std::thread::sleep(std::time::Duration::from_secs(60));
        }
        Some("memory") => {
            #[cfg(windows)]
            {
                use windows_sys::Win32::System::Memory::{
                    MEM_COMMIT, MEM_RELEASE, MEM_RESERVE, PAGE_READWRITE, VirtualAlloc, VirtualFree,
                };
                let ptr = unsafe {
                    VirtualAlloc(
                        std::ptr::null(),
                        512 * 1024 * 1024,
                        MEM_COMMIT | MEM_RESERVE,
                        PAGE_READWRITE,
                    )
                };
                if ptr.is_null() {
                    std::process::exit(13);
                }
                unsafe {
                    VirtualFree(ptr, 0, MEM_RELEASE);
                }
                std::process::exit(99);
            }
            #[cfg(not(windows))]
            std::process::exit(13);
        }
        _ => std::process::exit(2),
    }
}
