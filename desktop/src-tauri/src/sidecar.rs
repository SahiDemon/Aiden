use std::io::{Read, Write};
use std::net::{SocketAddr, TcpStream};
use std::path::PathBuf;
use std::process::{Child, Command, Stdio};
use std::sync::Mutex;
use std::time::{Duration, Instant};

use tauri::{AppHandle, Manager};

use crate::settings::{read_configured_api_port, user_data_dir};

#[cfg(windows)]
struct JobObject {
    handle: windows_sys::Win32::Foundation::HANDLE,
}

#[cfg(windows)]
unsafe impl Send for JobObject {}

#[cfg(windows)]
impl JobObject {
    fn new() -> Option<Self> {
        use std::mem::{size_of, zeroed};
        use std::ptr::null_mut;
        use windows_sys::Win32::Foundation::CloseHandle;
        use windows_sys::Win32::System::JobObjects::{
            CreateJobObjectW, JobObjectExtendedLimitInformation, SetInformationJobObject,
            JOBOBJECT_EXTENDED_LIMIT_INFORMATION, JOB_OBJECT_LIMIT_KILL_ON_JOB_CLOSE,
            JOB_OBJECT_LIMIT_SILENT_BREAKAWAY_OK,
        };

        unsafe {
            let handle = CreateJobObjectW(null_mut(), null_mut());
            if handle.is_null() {
                return None;
            }
            let mut info: JOBOBJECT_EXTENDED_LIMIT_INFORMATION = zeroed();
            // Kill the sidecar if the desktop shell crashes, while allowing user-launched apps
            // (Chrome, games, restored Game Booster apps) to break away so they stay open.
            info.BasicLimitInformation.LimitFlags =
                JOB_OBJECT_LIMIT_KILL_ON_JOB_CLOSE | JOB_OBJECT_LIMIT_SILENT_BREAKAWAY_OK;
            let ok = SetInformationJobObject(
                handle,
                JobObjectExtendedLimitInformation,
                &info as *const _ as *const _,
                size_of::<JOBOBJECT_EXTENDED_LIMIT_INFORMATION>() as u32,
            );
            if ok == 0 {
                CloseHandle(handle);
                return None;
            }
            Some(Self { handle })
        }
    }

    fn assign(&self, child: &Child) {
        use std::os::windows::io::AsRawHandle;
        use windows_sys::Win32::Foundation::HANDLE;
        use windows_sys::Win32::System::JobObjects::AssignProcessToJobObject;

        unsafe {
            let raw = child.as_raw_handle() as HANDLE;
            let _ = AssignProcessToJobObject(self.handle, raw);
        }
    }
}

#[cfg(windows)]
impl Drop for JobObject {
    fn drop(&mut self) {
        unsafe {
            windows_sys::Win32::Foundation::CloseHandle(self.handle);
        }
    }
}

struct RunningBackend {
    child: Child,
    port: u16,
    #[cfg(windows)]
    _job: Option<JobObject>,
}

pub struct BackendManager {
    inner: Mutex<Option<RunningBackend>>,
}

impl BackendManager {
    pub fn new() -> Self {
        Self {
            inner: Mutex::new(None),
        }
    }

    pub fn active_port(&self) -> u16 {
        if let Ok(mut guard) = self.inner.lock() {
            if let Some(running) = guard.as_mut() {
                if let Ok(None) = running.child.try_wait() {
                    return running.port;
                }
                *guard = None;
            }
        }
        read_configured_api_port()
    }

    pub fn ensure_started(&self, app: &AppHandle, background: bool) -> Result<(), String> {
        let mut guard = self.inner.lock().map_err(|e| e.to_string())?;
        if let Some(running) = guard.as_mut() {
            if let Ok(None) = running.child.try_wait() {
                return Ok(());
            }
            *guard = None;
        }

        let port = read_configured_api_port();
        // If an external Aiden API server is already alive on the configured port (e.g. dev mode), attach cleanly.
        if is_backend_serving_on(port) {
            return Ok(());
        }

        let launched = spawn_backend(app, background, port)?;
        *guard = Some(launched);
        Ok(())
    }

    pub fn restart(&self, app: &AppHandle) -> Result<(), String> {
        self.shutdown();
        std::thread::sleep(Duration::from_millis(350));
        let port = read_configured_api_port();
        let mut guard = self.inner.lock().map_err(|e| e.to_string())?;
        let launched = spawn_backend(app, false, port)?;
        *guard = Some(launched);
        Ok(())
    }

    pub fn shutdown(&self) {
        let mut owned = if let Ok(mut guard) = self.inner.lock() {
            guard.take()
        } else {
            None
        };

        let target_port = owned
            .as_ref()
            .map(|r| r.port)
            .unwrap_or_else(read_configured_api_port);

        // Ask the backend to shut down gracefully on its actually-running port first so
        // cloudflared, wake word, and logs flush cleanly even if .env API_PORT was edited.
        if is_backend_serving_on(target_port) {
            let _ = local_http_request_on(target_port, "POST", "/api/v1/desktop/shutdown", Some("{}"));
            let deadline = Instant::now() + Duration::from_millis(2200);
            while Instant::now() < deadline {
                if let Some(ref mut running) = owned {
                    if let Ok(Some(_)) = running.child.try_wait() {
                        return;
                    }
                } else if !is_backend_serving_on(target_port) {
                    return;
                }
                std::thread::sleep(Duration::from_millis(80));
            }
        }

        if let Some(mut running) = owned {
            let _ = running.child.kill();
            let _ = running.child.wait();
        }
    }
}

pub fn http_origin_for_port(port: u16) -> String {
    format!("http://127.0.0.1:{port}")
}

pub fn ws_origin_for_port(port: u16) -> String {
    format!("ws://127.0.0.1:{port}")
}

fn is_backend_serving_on(port: u16) -> bool {
    let addr: SocketAddr = format!("127.0.0.1:{port}").parse().unwrap();
    if let Ok(mut stream) = TcpStream::connect_timeout(&addr, Duration::from_millis(200)) {
        let _ = stream.set_read_timeout(Some(Duration::from_millis(450)));
        let req = format!(
            "GET /api/v1/startup/status HTTP/1.1\r\nHost: 127.0.0.1:{port}\r\nConnection: close\r\n\r\n"
        );
        if stream.write_all(req.as_bytes()).is_err() {
            return false;
        }
        let mut response = Vec::with_capacity(1024);
        let mut chunk = [0u8; 512];
        while response.len() < 4096 {
            match stream.read(&mut chunk) {
                Ok(0) => break,
                Ok(n) => response.extend_from_slice(&chunk[..n]),
                Err(_) => break,
            }
        }
        let text = String::from_utf8_lossy(&response);
        return text.contains("200 OK") && text.contains("\"stage\"");
    }
    false
}

fn find_bundled_backend(app: &AppHandle) -> Option<PathBuf> {
    if let Ok(resource_dir) = app.path().resource_dir() {
        let candidate = resource_dir.join("backend").join("aiden-backend.exe");
        if candidate.is_file() {
            return Some(candidate);
        }
    }
    if let Ok(exe_path) = std::env::current_exe() {
        if let Some(parent) = exe_path.parent() {
            let candidate = parent.join("backend").join("aiden-backend.exe");
            if candidate.is_file() {
                return Some(candidate);
            }
        }
    }
    None
}

fn find_dev_python_and_root() -> Option<(PathBuf, PathBuf)> {
    let mut dir = std::env::current_dir().ok()?;
    for _ in 0..5 {
        let main_py = dir.join("src").join("main.py");
        if main_py.is_file() {
            for venv in [".venv", "venv"] {
                let py = dir.join(venv).join("Scripts").join("python.exe");
                if py.is_file() {
                    return Some((py, dir));
                }
            }
            if let Ok(override_py) = std::env::var("AIDEN_DEV_PYTHON") {
                let py = PathBuf::from(override_py);
                if py.is_file() {
                    return Some((py, dir));
                }
            }
        }
        if !dir.pop() {
            break;
        }
    }
    None
}

fn spawn_backend(app: &AppHandle, background: bool, port: u16) -> Result<RunningBackend, String> {
    let data_dir = user_data_dir();
    let _ = std::fs::create_dir_all(&data_dir);
    let pid_str = std::process::id().to_string();

    let mut cmd = if let Some(backend_exe) = find_bundled_backend(app) {
        let mut c = Command::new(&backend_exe);
        if let Some(parent) = backend_exe.parent() {
            c.current_dir(parent);
        }
        c.env("AIDEN_DATA_DIR", &data_dir);
        c
    } else if let Some((python_exe, repo_root)) = find_dev_python_and_root() {
        let mut c = Command::new(python_exe);
        c.current_dir(repo_root);
        c.args(["-m", "src.main"]);
        c
    } else {
        return Err("Could not locate aiden-backend.exe or a local Python .venv.".to_string());
    };

    cmd.args(["--desktop-host", "--parent-pid", &pid_str]);
    if background {
        cmd.arg("--background");
    }
    cmd.stdin(Stdio::null())
        .stdout(Stdio::null())
        .stderr(Stdio::null());

    #[cfg(windows)]
    {
        use std::os::windows::process::CommandExt;
        const CREATE_NO_WINDOW: u32 = 0x08000000;
        cmd.creation_flags(CREATE_NO_WINDOW);
    }

    let child = cmd
        .spawn()
        .map_err(|e| format!("Failed to start Aiden backend: {e}"))?;

    #[cfg(windows)]
    let job = {
        let j = JobObject::new();
        if let Some(ref job_obj) = j {
            job_obj.assign(&child);
        }
        j
    };

    Ok(RunningBackend {
        child,
        port,
        #[cfg(windows)]
        _job: job,
    })
}

pub fn local_http_request_on(port: u16, method: &str, path: &str, body: Option<&str>) -> Option<String> {
    let addr: SocketAddr = format!("127.0.0.1:{port}").parse().ok()?;
    let mut stream = TcpStream::connect_timeout(&addr, Duration::from_secs(2)).ok()?;
    let _ = stream.set_read_timeout(Some(Duration::from_secs(5)));
    let payload = body.unwrap_or("");
    let request = if body.is_some() {
        format!(
            "{method} {path} HTTP/1.1\r\nHost: 127.0.0.1:{port}\r\nContent-Type: application/json\r\nContent-Length: {}\r\nConnection: close\r\n\r\n{payload}",
            payload.len()
        )
    } else {
        format!("{method} {path} HTTP/1.1\r\nHost: 127.0.0.1:{port}\r\nConnection: close\r\n\r\n")
    };
    stream.write_all(request.as_bytes()).ok()?;
    let mut response = String::new();
    let _ = stream.read_to_string(&mut response);
    Some(response)
}

#[cfg(test)]
mod tests {
    use super::*;
    use std::net::TcpListener;

    #[test]
    fn origin_formatters_and_startup_probe_respect_custom_port() {
        assert_eq!(http_origin_for_port(5055), "http://127.0.0.1:5055");
        assert_eq!(ws_origin_for_port(5055), "ws://127.0.0.1:5055");

        let listener = TcpListener::bind("127.0.0.1:0").expect("bind ephemeral port");
        let port = listener.local_addr().unwrap().port();
        let server = std::thread::spawn(move || {
            if let Ok((mut stream, _)) = listener.accept() {
                let mut buf = [0u8; 512];
                let _ = stream.read(&mut buf);
                let resp = "HTTP/1.1 200 OK\r\nContent-Type: application/json\r\nConnection: close\r\n\r\n{\"stage\":\"ready\"}";
                let _ = stream.write_all(resp.as_bytes());
            }
        });

        assert!(is_backend_serving_on(port));
        let _ = server.join();
    }
}
