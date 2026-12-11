use serde::{Deserialize, Serialize};
use std::fs;
use std::path::PathBuf;

#[derive(Debug, Clone, Serialize, Deserialize)]
pub struct WindowState {
    #[serde(default = "default_width")]
    pub width: u32,
    #[serde(default = "default_height")]
    pub height: u32,
    #[serde(default)]
    pub x: Option<i32>,
    #[serde(default)]
    pub y: Option<i32>,
    #[serde(default)]
    pub maximized: bool,
}

fn default_width() -> u32 {
    1240
}
fn default_height() -> u32 {
    820
}

impl Default for WindowState {
    fn default() -> Self {
        Self {
            width: default_width(),
            height: default_height(),
            x: None,
            y: None,
            maximized: false,
        }
    }
}

pub const THEMES: [&str; 2] = ["blue", "phoenix"];
pub const SURFACES: [&str; 2] = ["normal", "amoled"];

fn default_theme() -> String {
    "blue".to_string()
}

/// Lower-case and validate a theme name; anything unknown becomes "blue".
pub fn normalize_theme(value: &str) -> String {
    let lowered = value.trim().to_ascii_lowercase();
    if THEMES.contains(&lowered.as_str()) {
        lowered
    } else {
        default_theme()
    }
}

/// A non-string or unknown theme must not make the whole settings file fail to parse
/// (`load_settings` falls back to defaults on any error and would reset every setting).
fn deserialize_theme<'de, D>(deserializer: D) -> Result<String, D::Error>
where
    D: serde::Deserializer<'de>,
{
    let value = serde_json::Value::deserialize(deserializer)?;
    Ok(match value.as_str() {
        Some(name) => normalize_theme(name),
        None => default_theme(),
    })
}

fn default_surface() -> String {
    "normal".to_string()
}

/// Lower-case and validate a surface name; anything unknown becomes "normal".
pub fn normalize_surface(value: &str) -> String {
    let lowered = value.trim().to_ascii_lowercase();
    if SURFACES.contains(&lowered.as_str()) {
        lowered
    } else {
        default_surface()
    }
}

/// Same tolerance as the theme: a bad `surface` must never reset the whole settings file.
fn deserialize_surface<'de, D>(deserializer: D) -> Result<String, D::Error>
where
    D: serde::Deserializer<'de>,
{
    let value = serde_json::Value::deserialize(deserializer)?;
    Ok(match value.as_str() {
        Some(name) => normalize_surface(name),
        None => default_surface(),
    })
}

#[derive(Debug, Clone, Serialize, Deserialize)]
pub struct DesktopSettings {
    #[serde(default)]
    pub minimize_to_tray_on_startup: bool,
    #[serde(default = "default_true")]
    pub minimize_to_tray_on_close: bool,
    #[serde(default = "default_true")]
    pub show_splash_screen: bool,
    #[serde(default = "default_true")]
    pub show_voice_overlay: bool,
    #[serde(default = "default_true")]
    pub show_startup_animation: bool,
    #[serde(default)]
    pub launch_at_startup: bool,
    #[serde(default)]
    pub always_on_top: bool,
    #[serde(default)]
    pub compact_sidebar: bool,
    #[serde(default = "default_true")]
    pub desktop_notifications: bool,
    #[serde(default = "default_true")]
    pub start_sound_enabled: bool,
    #[serde(default = "default_theme", deserialize_with = "deserialize_theme")]
    pub theme: String,
    #[serde(default = "default_surface", deserialize_with = "deserialize_surface")]
    pub surface: String,
    #[serde(default)]
    pub window_state: WindowState,
}

fn default_true() -> bool {
    true
}

impl Default for DesktopSettings {
    fn default() -> Self {
        Self {
            minimize_to_tray_on_startup: false,
            minimize_to_tray_on_close: true,
            show_splash_screen: true,
            show_voice_overlay: true,
            show_startup_animation: true,
            launch_at_startup: false,
            always_on_top: false,
            compact_sidebar: false,
            desktop_notifications: true,
            start_sound_enabled: true,
            theme: default_theme(),
            surface: default_surface(),
            window_state: WindowState::default(),
        }
    }
}

fn resolve_user_data_dir(
    override_dir: Option<&str>,
    app_data: Option<&str>,
    home: Option<&str>,
) -> PathBuf {
    if let Some(dir) = override_dir.map(str::trim).filter(|s| !s.is_empty()) {
        return PathBuf::from(dir);
    }
    #[cfg(windows)]
    {
        if let Some(roaming) = app_data.map(str::trim).filter(|s| !s.is_empty()) {
            return PathBuf::from(roaming).join("Aiden");
        }
        if let Some(user_home) = home.map(str::trim).filter(|s| !s.is_empty()) {
            return PathBuf::from(user_home)
                .join("AppData")
                .join("Roaming")
                .join("Aiden");
        }
    }
    #[cfg(not(windows))]
    {
        let _ = app_data;
        if let Some(user_home) = home.map(str::trim).filter(|s| !s.is_empty()) {
            return PathBuf::from(user_home).join(".aiden");
        }
    }
    PathBuf::from(".")
}

/// Writable per-user data directory (.env, config/, vosk_models/, logs/).
///
/// Uses `%APPDATA%\Aiden` (Roaming AppData) on Windows so user data stays cleanly
/// separated from the NSIS `currentUser` install directory (`%LOCALAPPDATA%\Aiden`).
pub fn user_data_dir() -> PathBuf {
    let override_dir = std::env::var("AIDEN_DATA_DIR").ok();
    let app_data = std::env::var("APPDATA").ok();
    let home = std::env::var("USERPROFILE")
        .or_else(|_| std::env::var("HOME"))
        .ok();
    resolve_user_data_dir(override_dir.as_deref(), app_data.as_deref(), home.as_deref())
}

pub fn settings_file_path() -> PathBuf {
    user_data_dir().join("config").join("desktop_settings.json")
}

pub fn parse_api_port_from_env_text(contents: &str) -> Option<u16> {
    for raw_line in contents.lines() {
        let line = raw_line.trim();
        if line.is_empty() || line.starts_with('#') {
            continue;
        }
        if let Some(rest) = line.strip_prefix("API_PORT") {
            let rest = rest.trim_start();
            if let Some(val) = rest.strip_prefix('=') {
                let cleaned = val
                    .split('#')
                    .next()
                    .unwrap_or("")
                    .trim()
                    .trim_matches('"')
                    .trim_matches('\'');
                if let Ok(port) = cleaned.parse::<u16>() {
                    if port >= 1024 {
                        return Some(port);
                    }
                }
            }
        }
    }
    None
}

pub fn read_configured_api_port() -> u16 {
    if let Ok(env_val) = std::env::var("API_PORT") {
        if let Ok(port) = env_val.trim().parse::<u16>() {
            if port >= 1024 {
                return port;
            }
        }
    }
    let env_path = user_data_dir().join(".env");
    if let Ok(contents) = fs::read_to_string(env_path) {
        if let Some(port) = parse_api_port_from_env_text(&contents) {
            return port;
        }
    }
    5000
}

pub fn load_settings() -> DesktopSettings {
    let path = settings_file_path();
    match fs::read_to_string(&path) {
        Ok(contents) => serde_json::from_str(&contents).unwrap_or_default(),
        Err(_) => DesktopSettings::default(),
    }
}

pub fn save_settings(settings: &DesktopSettings) -> Result<(), String> {
    let path = settings_file_path();
    if let Some(parent) = path.parent() {
        fs::create_dir_all(parent).map_err(|e| e.to_string())?;
    }
    let json = serde_json::to_string_pretty(settings).map_err(|e| e.to_string())?;
    let tmp = path.with_extension("json.tmp");
    fs::write(&tmp, json).map_err(|e| e.to_string())?;
    fs::rename(&tmp, &path).or_else(|_| {
        fs::copy(&tmp, &path)?;
        let _ = fs::remove_file(&tmp);
        Ok::<(), std::io::Error>(())
    }).map_err(|e| e.to_string())?;
    Ok(())
}

pub fn merge_settings(current: &DesktopSettings, updates: &serde_json::Value) -> DesktopSettings {
    let mut next = current.clone();
    if let Some(obj) = updates.as_object() {
        if let Some(v) = obj.get("minimize_to_tray_on_startup").and_then(|v| v.as_bool()) {
            next.minimize_to_tray_on_startup = v;
        }
        if let Some(v) = obj.get("minimize_to_tray_on_close").and_then(|v| v.as_bool()) {
            next.minimize_to_tray_on_close = v;
        }
        if let Some(v) = obj.get("show_splash_screen").and_then(|v| v.as_bool()) {
            next.show_splash_screen = v;
        }
        if let Some(v) = obj.get("show_voice_overlay").and_then(|v| v.as_bool()) {
            next.show_voice_overlay = v;
        }
        if let Some(v) = obj.get("show_startup_animation").and_then(|v| v.as_bool()) {
            next.show_startup_animation = v;
        }
        if let Some(v) = obj.get("launch_at_startup").and_then(|v| v.as_bool()) {
            next.launch_at_startup = v;
        }
        if let Some(v) = obj.get("always_on_top").and_then(|v| v.as_bool()) {
            next.always_on_top = v;
        }
        if let Some(v) = obj.get("compact_sidebar").and_then(|v| v.as_bool()) {
            next.compact_sidebar = v;
        }
        if let Some(v) = obj.get("desktop_notifications").and_then(|v| v.as_bool()) {
            next.desktop_notifications = v;
        }
        if let Some(v) = obj.get("start_sound_enabled").and_then(|v| v.as_bool()) {
            next.start_sound_enabled = v;
        }
        if let Some(v) = obj.get("theme").and_then(|v| v.as_str()) {
            let lowered = v.trim().to_ascii_lowercase();
            if THEMES.contains(&lowered.as_str()) {
                next.theme = lowered;
            }
        }
        if let Some(v) = obj.get("surface").and_then(|v| v.as_str()) {
            let lowered = v.trim().to_ascii_lowercase();
            if SURFACES.contains(&lowered.as_str()) {
                next.surface = lowered;
            }
        }
        if let Some(ws) = obj.get("window_state").and_then(|v| v.as_object()) {
            if let Some(w) = ws.get("width").and_then(|v| v.as_u64()) {
                if (640..=7680).contains(&w) {
                    next.window_state.width = w as u32;
                }
            }
            if let Some(h) = ws.get("height").and_then(|v| v.as_u64()) {
                if (480..=4320).contains(&h) {
                    next.window_state.height = h as u32;
                }
            }
            if let Some(x) = ws.get("x") {
                next.window_state.x = x.as_i64().map(|n| n as i32);
            }
            if let Some(y) = ws.get("y") {
                next.window_state.y = y.as_i64().map(|n| n as i32);
            }
            if let Some(m) = ws.get("maximized").and_then(|v| v.as_bool()) {
                next.window_state.maximized = m;
            }
        }
    }
    next
}

#[cfg(windows)]
pub fn is_elevated() -> bool {
    use std::mem::size_of;
    use std::ptr::null_mut;
    use windows_sys::Win32::Foundation::{CloseHandle, HANDLE};
    use windows_sys::Win32::Security::{
        GetTokenInformation, TokenElevation, TOKEN_ELEVATION, TOKEN_QUERY,
    };
    use windows_sys::Win32::System::Threading::{GetCurrentProcess, OpenProcessToken};

    unsafe {
        let mut token: HANDLE = null_mut();
        if OpenProcessToken(GetCurrentProcess(), TOKEN_QUERY, &mut token) == 0 {
            return false;
        }
        let mut elevation = TOKEN_ELEVATION { TokenIsElevated: 0 };
        let mut size: u32 = 0;
        let ok = GetTokenInformation(
            token,
            TokenElevation,
            &mut elevation as *mut _ as *mut _,
            size_of::<TOKEN_ELEVATION>() as u32,
            &mut size,
        );
        CloseHandle(token);
        ok != 0 && elevation.TokenIsElevated != 0
    }
}

#[cfg(not(windows))]
pub fn is_elevated() -> bool {
    false
}

/// Scheduled task that starts Aiden elevated at logon (Admin mode).
pub const TASK_LOGON: &str = "AidenDesktop";
/// Scheduled task (no trigger) that opens an elevated Aiden on demand.
pub const TASK_OPEN: &str = "AidenDesktopOpen";

#[cfg(windows)]
fn run_schtasks(args: &[&str]) -> Option<bool> {
    use std::os::windows::process::CommandExt;
    use std::process::Command;

    const CREATE_NO_WINDOW: u32 = 0x08000000;
    Command::new("schtasks.exe")
        .args(args)
        .creation_flags(CREATE_NO_WINDOW)
        .output()
        .ok()
        .map(|o| o.status.success())
}

#[cfg(windows)]
pub fn is_task_installed(name: &str) -> bool {
    run_schtasks(&["/Query", "/TN", name]).unwrap_or(false)
}

#[cfg(not(windows))]
pub fn is_task_installed(_name: &str) -> bool {
    false
}

pub fn is_scheduled_task_installed() -> bool {
    is_task_installed(TASK_LOGON)
}

/// Start a scheduled task now (used to hand a normal launch over to the elevated instance).
#[cfg(windows)]
pub fn run_task(name: &str) -> bool {
    run_schtasks(&["/Run", "/TN", name]).unwrap_or(false)
}

#[cfg(not(windows))]
pub fn run_task(_name: &str) -> bool {
    false
}

/// Standard base64 (RFC 4648) used for PowerShell -EncodedCommand.
pub fn base64_encode(bytes: &[u8]) -> String {
    const TABLE: &[u8; 64] = b"ABCDEFGHIJKLMNOPQRSTUVWXYZabcdefghijklmnopqrstuvwxyz0123456789+/";
    let mut out = String::with_capacity((bytes.len() + 2) / 3 * 4);
    for chunk in bytes.chunks(3) {
        let b = [chunk[0], *chunk.get(1).unwrap_or(&0), *chunk.get(2).unwrap_or(&0)];
        let n = ((b[0] as u32) << 16) | ((b[1] as u32) << 8) | b[2] as u32;
        out.push(TABLE[(n >> 18) as usize & 63] as char);
        out.push(TABLE[(n >> 12) as usize & 63] as char);
        out.push(if chunk.len() > 1 { TABLE[(n >> 6) as usize & 63] as char } else { '=' });
        out.push(if chunk.len() > 2 { TABLE[n as usize & 63] as char } else { '=' });
    }
    out
}

/// PowerShell command that runs the bundled registration script.
/// The script is embedded in the binary and passed with -EncodedCommand: no temp file an
/// unprivileged process could swap before the elevated PowerShell reads it.
pub fn admin_mode_command(exe: &str, start_at_logon: bool, unregister: bool) -> String {
    let script = include_str!("../../../scripts/windows/register_elevated_startup.ps1");
    // Drop the <# ... #> help block first, then comment lines, to keep the encoded command short.
    let script = match (script.find("<#"), script.find("#>")) {
        (Some(a), Some(b)) if b > a => format!("{}{}", &script[..a], &script[b + 2..]),
        _ => script.to_string(),
    };
    let body: String = script
        .lines()
        .filter(|l| !l.trim_start().starts_with('#') && !l.trim().is_empty())
        .collect::<Vec<_>>()
        .join("\n");
    let quoted = exe.replace('\'', "''");
    let mut flags = String::new();
    if start_at_logon {
        flags.push_str(" -StartAtLogon");
    }
    if unregister {
        flags.push_str(" -Unregister");
    }
    format!("$sb = [scriptblock]::Create(@'\n{body}\n'@); & $sb -InstalledExe '{quoted}'{flags}")
}

/// Run the registration script elevated: ONE UAC prompt (ShellExecute "runas"), then none.
#[cfg(windows)]
fn run_admin_script(start_at_logon: bool, unregister: bool) -> Result<(), String> {
    use std::ffi::OsStr;
    use std::os::windows::ffi::OsStrExt;
    use windows_sys::Win32::Foundation::{CloseHandle, WAIT_TIMEOUT};
    use windows_sys::Win32::System::Threading::{GetExitCodeProcess, WaitForSingleObject};
    use windows_sys::Win32::UI::Shell::{ShellExecuteExW, SEE_MASK_NOCLOSEPROCESS, SHELLEXECUTEINFOW};

    fn to_wide(s: &str) -> Vec<u16> {
        OsStr::new(s).encode_wide().chain(std::iter::once(0)).collect()
    }

    let exe = std::env::current_exe().map_err(|e| e.to_string())?;
    let command = admin_mode_command(&exe.display().to_string(), start_at_logon, unregister);
    let utf16: Vec<u8> = command.encode_utf16().flat_map(|u| u.to_le_bytes()).collect();
    let params = format!(
        "-NoProfile -NonInteractive -ExecutionPolicy Bypass -WindowStyle Hidden -EncodedCommand {}",
        base64_encode(&utf16)
    );
    let verb = to_wide("runas");
    let file = to_wide("powershell.exe");
    let params_w = to_wide(&params);

    unsafe {
        let mut info: SHELLEXECUTEINFOW = std::mem::zeroed();
        info.cbSize = std::mem::size_of::<SHELLEXECUTEINFOW>() as u32;
        info.fMask = SEE_MASK_NOCLOSEPROCESS;
        info.lpVerb = verb.as_ptr();
        info.lpFile = file.as_ptr();
        info.lpParameters = params_w.as_ptr();
        info.nShow = 0; // SW_HIDE
        if ShellExecuteExW(&mut info) == 0 {
            return Err("Administrator permission was declined, so nothing was changed.".into());
        }
        if info.hProcess.is_null() {
            return Ok(());
        }
        let wait = WaitForSingleObject(info.hProcess, 60_000);
        let mut code: u32 = 1;
        if wait != WAIT_TIMEOUT {
            GetExitCodeProcess(info.hProcess, &mut code);
        }
        CloseHandle(info.hProcess);
        if wait == WAIT_TIMEOUT {
            return Err("Changing Admin mode timed out.".into());
        }
        if code != 0 {
            return Err(format!("Changing Admin mode failed (exit code {code})."));
        }
    }
    Ok(())
}

/// Register Admin mode. The logon task is created disabled unless `start_at_logon` is true.
#[cfg(windows)]
pub fn register_admin_mode(start_at_logon: bool) -> Result<(), String> {
    run_admin_script(start_at_logon, false)
}

/// Remove Admin mode (both tasks). The caller re-applies the plain startup entry afterwards.
#[cfg(windows)]
pub fn unregister_admin_mode() -> Result<(), String> {
    run_admin_script(false, true)
}

#[cfg(not(windows))]
pub fn register_admin_mode(_start_at_logon: bool) -> Result<(), String> {
    Err("Admin mode is only available on Windows.".into())
}

#[cfg(not(windows))]
pub fn unregister_admin_mode() -> Result<(), String> {
    Err("Admin mode is only available on Windows.".into())
}

/// The program a scheduled task runs (its `<Command>`), read from the task XML.
#[cfg(windows)]
pub fn task_command(name: &str) -> Option<String> {
    use std::os::windows::process::CommandExt;
    use std::process::Command;

    const CREATE_NO_WINDOW: u32 = 0x08000000;
    let out = Command::new("schtasks.exe")
        .args(["/Query", "/TN", name, "/XML"])
        .creation_flags(CREATE_NO_WINDOW)
        .output()
        .ok()?;
    if !out.status.success() {
        return None;
    }
    parse_task_command(&String::from_utf8_lossy(&out.stdout))
}

#[cfg(not(windows))]
pub fn task_command(_name: &str) -> Option<String> {
    None
}

pub fn parse_task_command(xml: &str) -> Option<String> {
    let start = xml.find("<Command>")? + "<Command>".len();
    let end = xml[start..].find("</Command>")? + start;
    let raw = xml[start..end].trim().trim_matches('"');
    Some(raw.replace("&amp;", "&").replace("&apos;", "'").replace("&quot;", "\"").replace("&lt;", "<").replace("&gt;", ">"))
}

/// Hand a normal launch over to the elevated on-demand task only when this IS the installed exe the task
/// runs (a dev or target\release build must not start the installed app) and no arguments would be dropped.
pub fn should_hand_off_to_admin_task(
    args_after_program: &[String],
    elevated: bool,
    task_exe: Option<&str>,
    current_exe: &str,
) -> bool {
    if elevated || !args_after_program.is_empty() {
        return false;
    }
    match task_exe {
        Some(task) => task.trim().eq_ignore_ascii_case(current_exe.trim()),
        None => false,
    }
}

#[cfg(windows)]
pub fn apply_windows_startup(enabled: bool) -> Result<(), String> {
    use std::ffi::OsStr;
    use std::os::windows::ffi::OsStrExt;
    use std::ptr::null_mut;
    use windows_sys::Win32::System::Registry::{
        RegCloseKey, RegDeleteValueW, RegOpenKeyExW, RegSetValueExW, HKEY, HKEY_CURRENT_USER,
        KEY_SET_VALUE, REG_BINARY, REG_SZ,
    };

    // With Admin mode installed the logon task replaces the HKCU Run entry: toggle it instead.
    if is_scheduled_task_installed() {
        let flag = if enabled { "/ENABLE" } else { "/DISABLE" };
        return match run_schtasks(&["/Change", "/TN", TASK_LOGON, flag]) {
            Some(true) => Ok(()),
            _ => Err("Could not change the Admin mode startup task. Enable Admin mode again to manage it.".into()),
        };
    }

    fn to_wide(s: &str) -> Vec<u16> {
        OsStr::new(s).encode_wide().chain(std::iter::once(0)).collect()
    }

    let subkey = to_wide("Software\\Microsoft\\Windows\\CurrentVersion\\Run");
    let value_name = to_wide("Aiden");

    unsafe {
        let mut hkey: HKEY = null_mut();
        let status = RegOpenKeyExW(HKEY_CURRENT_USER, subkey.as_ptr(), 0, KEY_SET_VALUE, &mut hkey);
        if status != 0 {
            return Err(format!("Failed to open HKCU Run key (code {status})"));
        }

        let result = if enabled {
            let exe = std::env::current_exe().map_err(|e| e.to_string())?;
            let cmd = format!("\"{}\" --background", exe.display());
            let data = to_wide(&cmd);
            let byte_len = (data.len() * 2) as u32;
            let rc = RegSetValueExW(
                hkey,
                value_name.as_ptr(),
                0,
                REG_SZ,
                data.as_ptr() as *const u8,
                byte_len,
            );
            if rc == 0 {
                // Also mark Aiden as enabled in Task Manager's StartupApproved\Run key
                // so a previously disabled entry cannot silently block Windows startup.
                let approved_key = to_wide(
                    "Software\\Microsoft\\Windows\\CurrentVersion\\Explorer\\StartupApproved\\Run",
                );
                let mut h_approved: HKEY = null_mut();
                if RegOpenKeyExW(
                    HKEY_CURRENT_USER,
                    approved_key.as_ptr(),
                    0,
                    KEY_SET_VALUE,
                    &mut h_approved,
                ) == 0
                {
                    let enabled_bytes: [u8; 12] = [2, 0, 0, 0, 0, 0, 0, 0, 0, 0, 0, 0];
                    let _ = RegSetValueExW(
                        h_approved,
                        value_name.as_ptr(),
                        0,
                        REG_BINARY,
                        enabled_bytes.as_ptr(),
                        enabled_bytes.len() as u32,
                    );
                    RegCloseKey(h_approved);
                }
                Ok(())
            } else {
                Err(format!("Failed to write startup registry value (code {rc})"))
            }
        } else {
            let _ = RegDeleteValueW(hkey, value_name.as_ptr());
            Ok(())
        };

        RegCloseKey(hkey);
        result
    }
}

#[cfg(not(windows))]
pub fn apply_windows_startup(_enabled: bool) -> Result<(), String> {
    Ok(())
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn base64_encode_matches_rfc4648_vectors() {
        assert_eq!(base64_encode(b""), "");
        assert_eq!(base64_encode(b"f"), "Zg==");
        assert_eq!(base64_encode(b"fo"), "Zm8=");
        assert_eq!(base64_encode(b"foo"), "Zm9v");
        assert_eq!(base64_encode(b"foobar"), "Zm9vYmFy");
    }

    #[test]
    fn admin_mode_command_embeds_script_and_quotes_the_exe() {
        let cmd = admin_mode_command("C:\\Users\\o'brien\\Aiden.exe", true, false);
        assert!(cmd.contains("-InstalledExe 'C:\\Users\\o''brien\\Aiden.exe'"));
        assert!(cmd.contains("AidenDesktopOpen") && cmd.contains("RunLevel Highest") || cmd.contains("-RunLevel"));
        assert!(!cmd.contains("<#"), "help block must be stripped");
        assert!(cmd.starts_with("$sb = [scriptblock]::Create(@'"));
        assert!(cmd.ends_with("-StartAtLogon"));
        let off = admin_mode_command("C:\\a\\Aiden.exe", false, true);
        assert!(off.ends_with("'C:\\a\\Aiden.exe' -Unregister"));
    }

    #[test]
    fn parse_task_command_unquotes_and_unescapes() {
        let xml = "<Exec><Command>\"C:\\Program Files\\Aiden &amp; Co\\Aiden.exe\"</Command></Exec>";
        assert_eq!(parse_task_command(xml).unwrap(), "C:\\Program Files\\Aiden & Co\\Aiden.exe");
        assert!(parse_task_command("<Exec/>").is_none());
    }

    #[test]
    fn hand_off_only_for_the_installed_exe_without_args() {
        let none: Vec<String> = vec![];
        let args = vec!["--background".to_string()];
        let installed = r"C:\Users\me\AppData\Local\Aiden\Aiden.exe";
        assert!(should_hand_off_to_admin_task(&none, false, Some(installed), &installed.to_lowercase()));
        // dev / target\release build: not the task's exe
        assert!(!should_hand_off_to_admin_task(&none, false, Some(installed), r"F:\repo\target\release\Aiden.exe"));
        // arguments would be dropped, already elevated, or no task
        assert!(!should_hand_off_to_admin_task(&args, false, Some(installed), installed));
        assert!(!should_hand_off_to_admin_task(&none, true, Some(installed), installed));
        assert!(!should_hand_off_to_admin_task(&none, false, None, installed));
    }

    #[test]
    fn merge_settings_updates_tray_and_clamps_window_bounds() {
        let base = DesktopSettings::default();
        assert!(!base.minimize_to_tray_on_startup);
        assert!(base.minimize_to_tray_on_close);
        assert!(base.show_splash_screen);
        assert!(base.show_startup_animation);
        let no_anim = merge_settings(&base, &serde_json::json!({ "show_startup_animation": false }));
        assert!(!no_anim.show_startup_animation);

        let updated = merge_settings(
            &base,
            &serde_json::json!({
                "minimize_to_tray_on_startup": true,
                "always_on_top": true,
                "window_state": { "width": 1500, "height": 950, "x": 100, "y": 50, "maximized": true }
            }),
        );
        assert!(updated.minimize_to_tray_on_startup);
        assert!(updated.always_on_top);
        assert_eq!(updated.window_state.width, 1500);
        assert_eq!(updated.window_state.height, 950);
        assert_eq!(updated.window_state.x, Some(100));
        assert!(updated.window_state.maximized);

        // Out-of-bounds width/height must be ignored
        let clamped = merge_settings(
            &updated,
            &serde_json::json!({ "window_state": { "width": 100, "height": 99999 } }),
        );
        assert_eq!(clamped.window_state.width, 1500);
        assert_eq!(clamped.window_state.height, 950);
    }

    #[test]
    fn theme_defaults_to_blue_and_tolerates_junk_without_resetting_settings() {
        assert_eq!(DesktopSettings::default().theme, "blue");
        let bad_type: DesktopSettings =
            serde_json::from_str(r#"{"theme":5,"always_on_top":true}"#).unwrap();
        assert_eq!(bad_type.theme, "blue");
        assert!(bad_type.always_on_top);
        let unknown: DesktopSettings = serde_json::from_str(r#"{"theme":"neon"}"#).unwrap();
        assert_eq!(unknown.theme, "blue");
        let phoenix: DesktopSettings = serde_json::from_str(r#"{"theme":"Phoenix"}"#).unwrap();
        assert_eq!(phoenix.theme, "phoenix");
        let missing: DesktopSettings = serde_json::from_str(r#"{}"#).unwrap();
        assert_eq!(missing.theme, "blue");
    }

    #[test]
    fn merge_settings_accepts_only_valid_themes() {
        let base = DesktopSettings::default();
        let phoenix = merge_settings(&base, &serde_json::json!({ "theme": "phoenix" }));
        assert_eq!(phoenix.theme, "phoenix");
        let junk = merge_settings(&phoenix, &serde_json::json!({ "theme": "neon" }));
        assert_eq!(junk.theme, "phoenix");
        let wrong_type = merge_settings(&phoenix, &serde_json::json!({ "theme": 7 }));
        assert_eq!(wrong_type.theme, "phoenix");
        assert_eq!(normalize_theme(" BLUE "), "blue");
    }

    #[test]
    fn surface_defaults_to_normal_and_tolerates_junk_without_resetting_settings() {
        assert_eq!(DesktopSettings::default().surface, "normal");
        let bad_type: DesktopSettings =
            serde_json::from_str(r#"{"surface":5,"always_on_top":true}"#).unwrap();
        assert_eq!(bad_type.surface, "normal");
        assert!(bad_type.always_on_top);
        let unknown: DesktopSettings = serde_json::from_str(r#"{"surface":"neon"}"#).unwrap();
        assert_eq!(unknown.surface, "normal");
        let amoled: DesktopSettings = serde_json::from_str(r#"{"surface":"AMOLED"}"#).unwrap();
        assert_eq!(amoled.surface, "amoled");
        let missing: DesktopSettings = serde_json::from_str(r#"{}"#).unwrap();
        assert_eq!(missing.surface, "normal");
    }

    #[test]
    fn merge_settings_accepts_only_valid_surfaces_and_keeps_theme() {
        let base = DesktopSettings::default();
        let amoled = merge_settings(&base, &serde_json::json!({ "surface": "amoled", "theme": "phoenix" }));
        assert_eq!(amoled.surface, "amoled");
        assert_eq!(amoled.theme, "phoenix");
        let junk = merge_settings(&amoled, &serde_json::json!({ "surface": "neon" }));
        assert_eq!(junk.surface, "amoled");
        let wrong_type = merge_settings(&amoled, &serde_json::json!({ "surface": 7 }));
        assert_eq!(wrong_type.surface, "amoled");
        let theme_only = merge_settings(&amoled, &serde_json::json!({ "theme": "blue" }));
        assert_eq!(theme_only.surface, "amoled");
        assert_eq!(normalize_surface(" AMOLED "), "amoled");
    }

    #[test]
    fn parse_api_port_handles_comments_quotes_and_bounds() {
        assert_eq!(parse_api_port_from_env_text("API_PORT=5055\n"), Some(5055));
        assert_eq!(parse_api_port_from_env_text("API_PORT = \"6123\" # custom\n"), Some(6123));
        assert_eq!(parse_api_port_from_env_text("# API_PORT=5055\nOTHER=1\n"), None);
        assert_eq!(parse_api_port_from_env_text("API_PORT=80\n"), None);
    }

    #[test]
    fn resolve_user_data_dir_separates_roaming_appdata_from_local_install_dir() {
        assert_eq!(
            resolve_user_data_dir(
                Some("  C:\\CustomData\\Aiden  "),
                Some("C:\\Users\\Test\\AppData\\Roaming"),
                Some("C:\\Users\\Test"),
            ),
            PathBuf::from("C:\\CustomData\\Aiden")
        );

        #[cfg(windows)]
        {
            assert_eq!(
                resolve_user_data_dir(
                    Some("   "),
                    Some("C:\\Users\\Test\\AppData\\Roaming"),
                    Some("C:\\Users\\Test"),
                ),
                PathBuf::from("C:\\Users\\Test\\AppData\\Roaming").join("Aiden")
            );
            assert_eq!(
                resolve_user_data_dir(None, None, Some("C:\\Users\\Test")),
                PathBuf::from("C:\\Users\\Test")
                    .join("AppData")
                    .join("Roaming")
                    .join("Aiden")
            );
        }
    }
}

