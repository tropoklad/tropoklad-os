use std::{
    io,
    mem::{size_of, zeroed},
    os::windows::{ffi::OsStrExt, io::AsRawHandle},
    ptr::{null, null_mut},
    thread,
    time::{Duration, Instant},
};
use windows_sys::Win32::{
    Foundation::{
        CloseHandle, HANDLE, HANDLE_FLAG_INHERIT, HWND, INVALID_HANDLE_VALUE, LPARAM, RECT,
        SetHandleInformation,
    },
    System::{
        IO::{CreateIoCompletionPort, GetQueuedCompletionStatus},
        JobObjects::*,
        SystemServices::{JOB_OBJECT_MSG_JOB_MEMORY_LIMIT, JOB_OBJECT_MSG_PROCESS_MEMORY_LIMIT},
        Threading::*,
    },
    UI::WindowsAndMessaging::{
        EnumWindows, GetWindowRect, GetWindowThreadProcessId, IsWindowVisible,
    },
};
use zamer::{Config, Measurement, Outcome, quote_arg, select_affinity};

struct Handle(HANDLE);
impl Handle {
    fn new(raw: HANDLE, context: &str) -> Result<Self, String> {
        if raw.is_null() || raw == INVALID_HANDLE_VALUE {
            Err(last(context))
        } else {
            Ok(Self(raw))
        }
    }
}
impl Drop for Handle {
    fn drop(&mut self) {
        unsafe {
            CloseHandle(self.0);
        }
    }
}
fn last(context: &str) -> String {
    format!("{context}: {}", io::Error::last_os_error())
}
fn check(ok: i32, context: &str) -> Result<(), String> {
    if ok == 0 { Err(last(context)) } else { Ok(()) }
}

struct AttrList {
    _buffer: Vec<usize>,
    ptr: LPPROC_THREAD_ATTRIBUTE_LIST,
}
impl AttrList {
    fn create() -> Result<Self, String> {
        let mut bytes = 0;
        unsafe {
            InitializeProcThreadAttributeList(null_mut(), 2, 0, &mut bytes);
        }
        if bytes == 0 {
            return Err(last("Размер списка атрибутов"));
        }
        let mut buffer = vec![0usize; bytes.div_ceil(size_of::<usize>())];
        let ptr = buffer.as_mut_ptr().cast();
        check(
            unsafe { InitializeProcThreadAttributeList(ptr, 2, 0, &mut bytes) },
            "Список атрибутов",
        )?;
        Ok(Self {
            _buffer: buffer,
            ptr,
        })
    }
    fn add<T>(&self, kind: u32, data: &T) -> Result<(), String> {
        check(
            unsafe {
                UpdateProcThreadAttribute(
                    self.ptr,
                    0,
                    kind as usize,
                    (data as *const T).cast(),
                    size_of::<T>(),
                    null_mut(),
                    null(),
                )
            },
            "Атрибут запуска",
        )
    }
}
impl Drop for AttrList {
    fn drop(&mut self) {
        unsafe {
            DeleteProcThreadAttributeList(self.ptr);
        }
    }
}
fn set_info<T>(job: HANDLE, class: JOBOBJECTINFOCLASS, value: &T) -> Result<(), String> {
    check(
        unsafe {
            SetInformationJobObject(
                job,
                class,
                (value as *const T).cast(),
                size_of::<T>() as u32,
            )
        },
        "Настройка Job Object",
    )
}
fn query<T: Default>(job: HANDLE, class: JOBOBJECTINFOCLASS) -> Result<T, String> {
    let mut value = T::default();
    check(
        unsafe {
            QueryInformationJobObject(
                job,
                class,
                (&mut value as *mut T).cast(),
                size_of::<T>() as u32,
                null_mut(),
            )
        },
        "Счётчики Job Object",
    )?;
    Ok(value)
}
fn accounting(job: HANDLE) -> Result<JOBOBJECT_BASIC_ACCOUNTING_INFORMATION, String> {
    query(job, JobObjectBasicAccountingInformation)
}
fn no_processes(job: HANDLE) -> Result<(), String> {
    let deadline = Instant::now() + Duration::from_secs(5);
    while accounting(job)?.ActiveProcesses != 0 {
        if Instant::now() >= deadline {
            return Err("Job Object ещё не завершил процессы; закрываю дескриптор.".into());
        }
        thread::sleep(Duration::from_millis(5));
    }
    Ok(())
}
fn memory_notice(port: HANDLE) -> bool {
    let mut found = false;
    // Limit the work per poll; messages are hints, not the source of accounting.
    for _ in 0..1024 {
        let mut message = 0u32;
        let mut key = 0usize;
        let mut overlapped = null_mut();
        let ok =
            unsafe { GetQueuedCompletionStatus(port, &mut message, &mut key, &mut overlapped, 0) };
        if ok == 0 {
            break;
        }
        if matches!(
            message,
            JOB_OBJECT_MSG_JOB_MEMORY_LIMIT | JOB_OBJECT_MSG_PROCESS_MEMORY_LIMIT
        ) {
            found = true;
        }
    }
    found
}
struct WindowScan {
    job: HANDLE,
    found: bool,
}
unsafe extern "system" fn window_cb(hwnd: HWND, param: LPARAM) -> i32 {
    // All state lives on the calling thread for the duration of EnumWindows.
    let scan = unsafe { &mut *(param as *mut WindowScan) };
    if unsafe { IsWindowVisible(hwnd) } == 0 {
        return 1;
    }
    let mut rect = RECT::default();
    if unsafe { GetWindowRect(hwnd, &mut rect) } == 0
        || rect.right <= rect.left
        || rect.bottom <= rect.top
    {
        return 1;
    }
    let mut pid = 0;
    unsafe {
        GetWindowThreadProcessId(hwnd, &mut pid);
    }
    if pid == 0 {
        return 1;
    }
    let raw = unsafe { OpenProcess(PROCESS_QUERY_LIMITED_INFORMATION, 0, pid) };
    if raw.is_null() {
        return 1;
    }
    let process = Handle(raw);
    let mut member = 0;
    if unsafe { IsProcessInJob(process.0, scan.job, &mut member) } != 0 && member != 0 {
        scan.found = true;
        return 0;
    }
    1
}
fn has_window(job: HANDLE) -> bool {
    let mut scan = WindowScan { job, found: false };
    unsafe {
        EnumWindows(Some(window_cb), (&mut scan as *mut WindowScan) as LPARAM);
    }
    scan.found
}

pub fn measure(cfg: &Config) -> Result<Measurement, String> {
    let mut available = 0usize;
    let mut system = 0usize;
    check(
        unsafe { GetProcessAffinityMask(GetCurrentProcess(), &mut available, &mut system) },
        "Маска процессоров",
    )?;
    let affinity = select_affinity(available, cfg.cores).ok_or_else(|| {
        format!(
            "Доступно {} логических процессоров в текущей группе, запрошено {}.",
            available.count_ones(),
            cfg.cores
        )
    })?;

    // Each run owns a fresh job, not inherited by the child. No breakaway flag.
    let job = Handle::new(
        unsafe { CreateJobObjectW(null(), null()) },
        "CreateJobObjectW",
    )?;
    let mut limits = JOBOBJECT_EXTENDED_LIMIT_INFORMATION::default();
    limits.BasicLimitInformation.LimitFlags = JOB_OBJECT_LIMIT_KILL_ON_JOB_CLOSE
        | JOB_OBJECT_LIMIT_JOB_MEMORY
        | JOB_OBJECT_LIMIT_AFFINITY;
    limits.BasicLimitInformation.Affinity = affinity;
    limits.JobMemoryLimit = cfg.memory_mib * 1024 * 1024;
    set_info(job.0, JobObjectExtendedLimitInformation, &limits)?;
    let port = Handle::new(
        unsafe { CreateIoCompletionPort(INVALID_HANDLE_VALUE, null_mut(), 0, 1) },
        "Порт событий",
    )?;
    let association = JOBOBJECT_ASSOCIATE_COMPLETION_PORT {
        CompletionKey: job.0,
        CompletionPort: port.0,
    };
    set_info(
        job.0,
        JobObjectAssociateCompletionPortInformation,
        &association,
    )?;

    // No child stdout/stderr can spoil --json or the table. Inherit just NUL.
    let nul = std::fs::OpenOptions::new()
        .read(true)
        .write(true)
        .open("NUL")
        .map_err(|e| format!("NUL: {e}"))?;
    let nul_handle = nul.as_raw_handle() as HANDLE;
    check(
        unsafe { SetHandleInformation(nul_handle, HANDLE_FLAG_INHERIT, HANDLE_FLAG_INHERIT) },
        "Наследование NUL",
    )?;
    let inherit = [nul_handle];
    let jobs = [job.0];
    let attrs = AttrList::create()?;
    attrs.add(PROC_THREAD_ATTRIBUTE_JOB_LIST, &jobs)?;
    attrs.add(PROC_THREAD_ATTRIBUTE_HANDLE_LIST, &inherit)?;

    let mut command = Vec::new();
    for (i, arg) in cfg.command.iter().enumerate() {
        let wide: Vec<_> = arg.encode_wide().collect();
        if wide.contains(&0) {
            return Err("Нулевой символ в аргументе.".into());
        }
        if i != 0 {
            command.push(b' ' as u16);
        }
        command.extend(quote_arg(&wide));
    }
    command.push(0);
    if command.len() > 32767 {
        return Err("Командная строка слишком длинная.".into());
    }
    let mut startup = STARTUPINFOEXW::default();
    startup.StartupInfo.cb = size_of::<STARTUPINFOEXW>() as u32;
    startup.StartupInfo.dwFlags = STARTF_USESTDHANDLES;
    startup.StartupInfo.hStdInput = nul_handle;
    startup.StartupInfo.hStdOutput = nul_handle;
    startup.StartupInfo.hStdError = nul_handle;
    startup.lpAttributeList = attrs.ptr;
    let mut pi: PROCESS_INFORMATION = unsafe { zeroed() };
    let start = Instant::now();
    // JOB_LIST binds the child atomically at creation, eliminating the gap
    // between CreateProcess and AssignProcessToJobObject if zamer is killed.
    check(
        unsafe {
            CreateProcessW(
                null(),
                command.as_mut_ptr(),
                null(),
                null(),
                1,
                CREATE_SUSPENDED | CREATE_NEW_PROCESS_GROUP | EXTENDED_STARTUPINFO_PRESENT,
                null(),
                null(),
                &startup.StartupInfo,
                &mut pi,
            )
        },
        "Запуск программы в Job Object",
    )?;
    let process = Handle::new(pi.hProcess, "Процесс")?;
    let main_thread = Handle::new(pi.hThread, "Поток")?;
    if unsafe { ResumeThread(main_thread.0) } == u32::MAX {
        return Err(last("ResumeThread"));
    }
    drop(main_thread);
    let mut memory = false;
    let (mut outcome, mut root_code) = loop {
        memory |= memory_notice(port.0);
        if memory {
            break (Outcome::MemoryLimit, None);
        }
        if cfg.window && has_window(job.0) {
            break (Outcome::Window, None);
        }
        let info = accounting(job.0)?;
        if info.ActiveProcesses == 0 {
            let mut code = 0;
            check(
                unsafe { GetExitCodeProcess(process.0, &mut code) },
                "Код выхода",
            )?;
            let result = if code != 0 {
                Outcome::Failed
            } else if cfg.window {
                Outcome::NoWindow
            } else {
                Outcome::Exited
            };
            break (result, Some(code));
        }
        let elapsed = start.elapsed();
        if elapsed >= cfg.timeout {
            break (Outcome::Timeout, None);
        }
        // Poll resolution is documented; no CPU-consuming spin loop.
        thread::sleep(Duration::from_millis(10).min(cfg.timeout - elapsed));
    };
    let elapsed_ms = start.elapsed().as_secs_f64() * 1000.0;
    if accounting(job.0)?.ActiveProcesses != 0 {
        check(unsafe { TerminateJobObject(job.0, 1) }, "Остановка дерева")?;
        no_processes(job.0)?;
    }
    memory |= memory_notice(port.0);
    if memory {
        outcome = Outcome::MemoryLimit;
        if root_code == Some(0) {
            root_code = None;
        }
    }
    let info = accounting(job.0)?;
    let final_limits: JOBOBJECT_EXTENDED_LIMIT_INFORMATION =
        query(job.0, JobObjectExtendedLimitInformation)?;
    let cpu_ms = (info.TotalUserTime as f64 + info.TotalKernelTime as f64) / 10_000.0;
    Ok(Measurement {
        outcome,
        elapsed_ms,
        cpu_ms,
        peak_bytes: final_limits.PeakJobMemoryUsed as u64,
        total_processes: info.TotalProcesses,
        exit_code: root_code,
        memory_limit_notification: memory,
    })
}
