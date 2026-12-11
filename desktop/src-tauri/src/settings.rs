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

#[cfg(windows)]
pub fn is_scheduled_task_installed() -> bool {
    use std::os::windows::process::CommandExt;
    use std::process::Command;

    const CREATE_NO_WINDOW: u32 = 0x08000000;
    Command::new("schtasks.exe")
        .args(["/Query", "/TN", "AidenDesktop"])
        .creation_flags(CREATE_NO_WINDOW)
        .output()
        .map(|o| o.status.success())
        .unwrap_or(false)
}

#[cfg(not(windows))]
pub fn is_scheduled_task_installed() -> bool {
    false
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

    if is_scheduled_task_installed() {
        return Ok(());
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

