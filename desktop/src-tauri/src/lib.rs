mod settings;
mod sidecar;
mod tray;
mod updater;

use std::sync::atomic::{AtomicBool, AtomicU64, Ordering};
use std::sync::Mutex;
use std::time::Duration;

use serde::Serialize;
use tauri::{AppHandle, LogicalSize, Manager, PhysicalPosition, PhysicalSize, RunEvent, WindowEvent};

use settings::{
    apply_windows_startup, is_elevated, is_scheduled_task_installed, is_task_installed, register_admin_mode, run_task, should_hand_off_to_admin_task, task_command, unregister_admin_mode, TASK_OPEN, load_settings, merge_settings,
    save_settings, user_data_dir, DesktopSettings,
};
use sidecar::{http_origin_for_port, ws_origin_for_port, BackendManager};

struct AppState {
    settings: Mutex<DesktopSettings>,
    launched_background: AtomicBool,
    splash_finished: AtomicBool,
    geometry_restored: AtomicBool,
    geometry_save_seq: AtomicU64,
}

#[derive(Serialize)]
struct DesktopInfo {
    version: String,
    data_dir: String,
    is_elevated: bool,
    maximized: bool,
    startup_task_installed: bool,
    admin_mode_installed: bool,
    api_port: u16,
}

#[derive(Serialize)]
struct BackendOriginInfo {
    http_origin: String,
    ws_origin: String,
    port: u16,
}

pub fn dispatch_frontend_event(app: &AppHandle, detail: serde_json::Value) {
    if let Ok(json) = serde_json::to_string(&detail) {
        let script = format!(
            "window.dispatchEvent(new CustomEvent('aiden-desktop', {{ detail: {json} }}));"
        );
        if let Some(main) = app.get_webview_window("main") {
            let _ = main.eval(&script);
        }
        if let Some(overlay) = app.get_webview_window("overlay") {
            let _ = overlay.eval(&script);
        }
    }
}

fn sync_overlay_bounds(overlay: &tauri::WebviewWindow) {
    let _ = overlay.set_ignore_cursor_events(true);
    let monitor = overlay
        .primary_monitor()
        .ok()
        .flatten()
        .or_else(|| overlay.current_monitor().ok().flatten());
    if let Some(m) = monitor {
        let pos = m.position();
        let size = m.size();
        let _ = overlay.set_position(PhysicalPosition::new(pos.x, pos.y));
        let _ = overlay.set_size(PhysicalSize::new(size.width, size.height));
    }
}

#[tauri::command]
fn desktop_overlay_show(app: AppHandle, startup: Option<bool>) -> bool {
    let state = app.state::<AppState>();
    // Voice sessions don't overlap the startup splash while Aiden is greeting on launch.
    // The startup entrance is the exception: it is meant to play while Aiden is starting.
    if !startup.unwrap_or(false) && !state.splash_finished.load(Ordering::SeqCst) {
        return false;
    }
    let enabled = state
        .settings
        .lock()
        .map(|g| g.show_voice_overlay)
        .unwrap_or(true);
    if !enabled {
        return false;
    }
    if let Some(overlay) = app.get_webview_window("overlay") {
        sync_overlay_bounds(&overlay);
        let _ = overlay.set_always_on_top(true);
        let _ = overlay.show();
        return true;
    }
    false
}

/// Hide the launch splash without opening the main window (the startup entrance takes over).
#[tauri::command]
fn desktop_hide_splash(app: AppHandle) {
    if let Some(splash) = app.get_webview_window("splash") {
        let _ = splash.hide();
    }
}

#[tauri::command]
fn desktop_overlay_hide(app: AppHandle) {
    if let Some(overlay) = app.get_webview_window("overlay") {
        let _ = overlay.hide();
    }
}

fn restore_window_geometry(main: &tauri::WebviewWindow, cfg: &DesktopSettings) {
    let ws = &cfg.window_state;
    let width = ws.width.clamp(900, 3840) as f64;
    let height = ws.height.clamp(620, 2160) as f64;
    let _ = main.set_size(LogicalSize::new(width, height));

    let mut positioned = false;
    if let (Some(x), Some(y)) = (ws.x, ws.y) {
        if x > -30000 && y > -30000 {
            if let Ok(monitors) = main.available_monitors() {
                let fits_monitor = monitors.iter().any(|m| {
                    let pos = m.position();
                    let size = m.size();
                    x >= pos.x - 40
                        && y >= pos.y - 40
                        && x < pos.x + size.width as i32 - 80
                        && y < pos.y + size.height as i32 - 80
                });
                if fits_monitor {
                    let _ = main.set_position(PhysicalPosition::new(x, y));
                    positioned = true;
                }
            }
        }
    }
    if !positioned {
        let _ = main.center();
    }
    let _ = main.set_always_on_top(cfg.always_on_top);
    if ws.maximized {
        let _ = main.maximize();
    }
}

pub fn show_main_window(app: &AppHandle) {
    let state = app.state::<AppState>();
    if !state.splash_finished.swap(true, Ordering::SeqCst) {
        if let Some(splash) = app.get_webview_window("splash") {
            let _ = splash.hide();
            let _ = splash.close();
        }
    }

    if let Some(main) = app.get_webview_window("main") {
        if !state.geometry_restored.swap(true, Ordering::SeqCst) {
            let cfg = state.settings.lock().map(|g| g.clone()).unwrap_or_default();
            restore_window_geometry(&main, &cfg);
        } else if let Ok(cfg) = state.settings.lock() {
            let _ = main.set_always_on_top(cfg.always_on_top);
        }
        let _ = main.unminimize();
        let _ = main.show();
        let _ = main.set_focus();
        let maximized = main.is_maximized().unwrap_or(false);
        dispatch_frontend_event(
            app,
            serde_json::json!({ "type": "window-state", "maximized": maximized }),
        );
    }
}

#[tauri::command]
fn desktop_finish_splash(app: AppHandle, setup_required: Option<bool>) {
    let state = app.state::<AppState>();
    if state.splash_finished.swap(true, Ordering::SeqCst) {
        return;
    }

    let minimize_on_startup = {
        let bg = state.launched_background.load(Ordering::SeqCst);
        let cfg = state.settings.lock().map(|g| g.clone()).unwrap_or_default();
        bg || cfg.minimize_to_tray_on_startup
    };

    let force_open = setup_required.unwrap_or(false);

    if let Some(splash) = app.get_webview_window("splash") {
        let _ = splash.hide();
        let _ = splash.close();
    }

    if force_open || !minimize_on_startup {
        show_main_window(&app);
    }
    updater::schedule_startup_check(&app);
}

#[tauri::command]
fn desktop_minimize(app: AppHandle) {
    if let Some(main) = app.get_webview_window("main") {
        let _ = main.minimize();
    }
}

#[tauri::command]
fn desktop_toggle_maximize(app: AppHandle) -> bool {
    if let Some(main) = app.get_webview_window("main") {
        let was_max = main.is_maximized().unwrap_or(false);
        if was_max {
            let _ = main.unmaximize();
        } else {
            let _ = main.maximize();
        }
        let now_max = main.is_maximized().unwrap_or(!was_max);
        dispatch_frontend_event(
            &app,
            serde_json::json!({ "type": "window-state", "maximized": now_max }),
        );
        return now_max;
    }
    false
}

#[tauri::command]
fn desktop_close(app: AppHandle) {
    flush_window_geometry(&app);
    let minimize_on_close = app
        .state::<AppState>()
        .settings
        .lock()
        .map(|g| g.minimize_to_tray_on_close)
        .unwrap_or(true);

    if minimize_on_close {
        if let Some(main) = app.get_webview_window("main") {
            let _ = main.hide();
        }
    } else {
        let backend = app.state::<BackendManager>();
        backend.shutdown();
        app.exit(0);
    }
}

#[tauri::command]
fn desktop_hide_to_tray(app: AppHandle) {
    flush_window_geometry(&app);
    if let Some(main) = app.get_webview_window("main") {
        let _ = main.hide();
    }
}

#[tauri::command]
fn desktop_start_dragging(app: AppHandle) {
    if let Some(main) = app.get_webview_window("main") {
        let _ = main.start_dragging();
    }
}

#[tauri::command]
fn desktop_get_info(app: AppHandle) -> DesktopInfo {
    let maximized = app
        .get_webview_window("main")
        .and_then(|w| w.is_maximized().ok())
        .unwrap_or(false);
    let port = app.state::<BackendManager>().active_port();
    DesktopInfo {
        version: env!("CARGO_PKG_VERSION").to_string(),
        data_dir: user_data_dir().display().to_string(),
        is_elevated: is_elevated(),
        maximized,
        startup_task_installed: is_scheduled_task_installed(),
        admin_mode_installed: is_task_installed(TASK_OPEN) || is_scheduled_task_installed(),
        api_port: port,
    }
}

#[tauri::command]
fn desktop_get_backend_origin(app: AppHandle) -> BackendOriginInfo {
    let port = app.state::<BackendManager>().active_port();
    BackendOriginInfo {
        http_origin: http_origin_for_port(port),
        ws_origin: ws_origin_for_port(port),
        port,
    }
}

#[tauri::command]
fn desktop_get_settings(app: AppHandle) -> DesktopSettings {
    let fresh = load_settings();
    if let Ok(mut guard) = app.state::<AppState>().settings.lock() {
        *guard = fresh.clone();
    }
    fresh
}

#[tauri::command]
fn desktop_save_settings(app: AppHandle, updates: serde_json::Value) -> Result<DesktopSettings, String> {
    let state = app.state::<AppState>();
    let next = {
        let guard = state.settings.lock().map_err(|e| e.to_string())?;
        merge_settings(&guard, &updates)
    };

    if updates.get("launch_at_startup").is_some() {
        apply_windows_startup(next.launch_at_startup)?;
    }

    {
        let mut guard = state.settings.lock().map_err(|e| e.to_string())?;
        save_settings(&next)?;
        *guard = next.clone();
    }

    if let Some(main) = app.get_webview_window("main") {
        let _ = main.set_always_on_top(next.always_on_top);
    }
    if !next.show_voice_overlay {
        if let Some(overlay) = app.get_webview_window("overlay") {
            let _ = overlay.hide();
        }
    }

    dispatch_frontend_event(
        &app,
        serde_json::json!({ "type": "settings-updated", "settings": next }),
    );
    Ok(next)
}

pub fn emit_backend_origin(app: &AppHandle) {
    let port = app.state::<BackendManager>().active_port();
    dispatch_frontend_event(
        app,
        serde_json::json!({
            "type": "backend-origin-ready",
            "http_origin": http_origin_for_port(port),
            "ws_origin": ws_origin_for_port(port),
            "port": port,
            "reason": "restart",
        }),
    );
}

#[tauri::command]
async fn desktop_restart_backend(app: AppHandle) -> Result<(), String> {
    let handle = app.clone();
    let result = tauri::async_runtime::spawn_blocking(move || {
        let backend = handle.state::<BackendManager>();
        backend.restart(&handle)
    })
    .await
    .map_err(|e| format!("Failed to join backend restart task: {e}"))?;
    if result.is_ok() {
        emit_backend_origin(&app);
    }
    result
}

#[tauri::command]
fn desktop_open_data_dir() -> Result<(), String> {
    let dir = user_data_dir();
    let _ = std::fs::create_dir_all(&dir);
    open_folder(&dir)
}

#[tauri::command]
fn desktop_open_logs_dir() -> Result<(), String> {
    let dir = user_data_dir().join("logs");
    let _ = std::fs::create_dir_all(&dir);
    open_folder(&dir)
}

/// Enable Admin mode: registers the elevated startup tasks after ONE UAC prompt.
#[tauri::command]
async fn desktop_enable_admin_mode(app: AppHandle) -> Result<(), String> {
    // The logon task is only enabled when the user already chose "Launch Aiden when Windows starts".
    let start_at_logon = app
        .state::<AppState>()
        .settings
        .lock()
        .map(|s| s.launch_at_startup)
        .unwrap_or(false);
    tauri::async_runtime::spawn_blocking(move || register_admin_mode(start_at_logon))
        .await
        .map_err(|e| e.to_string())?
}

/// Turn Admin mode off: removes both scheduled tasks (one UAC prompt) and restores plain startup.
#[tauri::command]
async fn desktop_disable_admin_mode(app: AppHandle) -> Result<(), String> {
    tauri::async_runtime::spawn_blocking(unregister_admin_mode)
        .await
        .map_err(|e| e.to_string())??;
    let launch_at_startup = app
        .state::<AppState>()
        .settings
        .lock()
        .map(|s| s.launch_at_startup)
        .unwrap_or(false);
    apply_windows_startup(launch_at_startup)
}

#[tauri::command]
fn desktop_quit(app: AppHandle) {
    let backend = app.state::<BackendManager>();
    backend.shutdown();
    app.exit(0);
}

fn open_folder(path: &std::path::Path) -> Result<(), String> {
    #[cfg(windows)]
    {
        std::process::Command::new("explorer.exe")
            .arg(path)
            .spawn()
            .map_err(|e| e.to_string())?;
        return Ok(());
    }
    #[cfg(not(windows))]
    {
        let _ = path;
        Ok(())
    }
}

fn capture_window_geometry(app: &AppHandle, main: &tauri::WebviewWindow) -> bool {
    let state = app.state::<AppState>();
    if !state.geometry_restored.load(Ordering::SeqCst) {
        return false;
    }
    if !main.is_visible().unwrap_or(false) || main.is_minimized().unwrap_or(false) {
        return false;
    }

    let maximized = main.is_maximized().unwrap_or(false);
    let scale = main.scale_factor().unwrap_or(1.0).max(0.5);

    if let Ok(mut cfg) = state.settings.lock() {
        cfg.window_state.maximized = maximized;
        if !maximized {
            if let Ok(size) = main.inner_size() {
                let logical_w = (size.width as f64 / scale).round() as u32;
                let logical_h = (size.height as f64 / scale).round() as u32;
                if logical_w >= 900 && logical_h >= 620 {
                    cfg.window_state.width = logical_w;
                    cfg.window_state.height = logical_h;
                }
            }
            if let Ok(pos) = main.outer_position() {
                if pos.x > -30000 && pos.y > -30000 {
                    cfg.window_state.x = Some(pos.x);
                    cfg.window_state.y = Some(pos.y);
                }
            }
        }
        return true;
    }
    false
}

fn schedule_geometry_save(app: &AppHandle, main: &tauri::WebviewWindow) {
    if !capture_window_geometry(app, main) {
        return;
    }
    let state = app.state::<AppState>();
    let seq = state.geometry_save_seq.fetch_add(1, Ordering::SeqCst) + 1;
    let handle = app.clone();
    std::thread::spawn(move || {
        std::thread::sleep(Duration::from_millis(400));
        let st = handle.state::<AppState>();
        if st.geometry_save_seq.load(Ordering::SeqCst) == seq {
            if let Ok(cfg) = st.settings.lock() {
                let _ = save_settings(&cfg);
            }
        }
    });
}

fn flush_window_geometry(app: &AppHandle) {
    if let Some(main) = app.get_webview_window("main") {
        let _ = capture_window_geometry(app, &main);
    }
    if let Ok(cfg) = app.state::<AppState>().settings.lock() {
        let _ = save_settings(&cfg);
    }
}

#[cfg_attr(mobile, tauri::mobile_entry_point)]
pub fn run() {
    // Admin mode: a normal (non-elevated) launch hands over to the elevated on-demand task, which
    // already exists only after the user enabled Admin mode. If the task can't be started, carry on
    // non-elevated. `--no-elevate` opts out.
    #[cfg(windows)]
    {
        let args: Vec<String> = std::env::args().skip(1).collect();
        let no_elevate = args.iter().any(|a| a.eq_ignore_ascii_case("--no-elevate"));
        if !no_elevate && !is_elevated() && args.is_empty() {
            // Only the installed exe the task runs may hand over; a dev/target build must start itself.
            let current = std::env::current_exe().map(|p| p.display().to_string()).unwrap_or_default();
            let task_exe = task_command(TASK_OPEN);
            if should_hand_off_to_admin_task(&args, false, task_exe.as_deref(), &current) && run_task(TASK_OPEN) {
                std::process::exit(0);
            }
        }
    }

    let launched_background = std::env::args().any(|a| a.eq_ignore_ascii_case("--background"));
    let initial_settings = load_settings();

    let app = tauri::Builder::default()
        .plugin(tauri_plugin_single_instance::init(|app, _args, _cwd| {
            show_main_window(app);
        }))
        .plugin(tauri_plugin_updater::Builder::new().build())
        .manage(BackendManager::new())
        .manage(updater::UpdateState::default())
        .manage(AppState {
            settings: Mutex::new(initial_settings.clone()),
            launched_background: AtomicBool::new(launched_background),
            splash_finished: AtomicBool::new(false),
            geometry_restored: AtomicBool::new(false),
            geometry_save_seq: AtomicU64::new(0),
        })
        .invoke_handler(tauri::generate_handler![
            desktop_finish_splash,
            desktop_overlay_show,
            desktop_hide_splash,
            desktop_overlay_hide,
            desktop_minimize,
            desktop_toggle_maximize,
            desktop_close,
            desktop_hide_to_tray,
            desktop_start_dragging,
            desktop_get_info,
            desktop_get_backend_origin,
            desktop_get_settings,
            desktop_save_settings,
            desktop_restart_backend,
            desktop_open_data_dir,
            desktop_open_logs_dir,
            desktop_quit,
            desktop_enable_admin_mode,
            desktop_disable_admin_mode,
            updater::desktop_update_check,
            updater::desktop_update_install,
            updater::desktop_update_later,
        ])
        .setup(move |app| {
            let handle = app.handle().clone();
            tray::setup_tray(&handle)?;

            let backend = app.state::<BackendManager>();
            let _ = backend.ensure_started(&handle, launched_background);

            // Configure splash vs direct startup based on saved Application Settings.
            let cfg = load_settings();
            if cfg.show_splash_screen {
                if let Some(splash) = app.get_webview_window("splash") {
                    let _ = splash.center();
                    let _ = splash.show();
                }
            } else {
                app.state::<AppState>().splash_finished.store(true, Ordering::SeqCst);
                if let Some(splash) = app.get_webview_window("splash") {
                    let _ = splash.close();
                }
                if !(launched_background || cfg.minimize_to_tray_on_startup) {
                    show_main_window(&handle);
                }
                updater::schedule_startup_check(&handle);
            }

            if let Some(overlay) = app.get_webview_window("overlay") {
                sync_overlay_bounds(&overlay);
                let _ = overlay.hide();
            }

            if let Some(main) = app.get_webview_window("main") {
                let main_handle = handle.clone();
                let main_win = main.clone();
                main.on_window_event(move |event| match event {
                    WindowEvent::CloseRequested { api, .. } => {
                        flush_window_geometry(&main_handle);
                        let hide = main_handle
                            .state::<AppState>()
                            .settings
                            .lock()
                            .map(|g| g.minimize_to_tray_on_close)
                            .unwrap_or(true);
                        if hide {
                            api.prevent_close();
                            let _ = main_win.hide();
                        } else {
                            let backend = main_handle.state::<BackendManager>();
                            backend.shutdown();
                        }
                    }
                    WindowEvent::Resized(_) => {
                        let maximized = main_win.is_maximized().unwrap_or(false);
                        dispatch_frontend_event(
                            &main_handle,
                            serde_json::json!({ "type": "window-state", "maximized": maximized }),
                        );
                        schedule_geometry_save(&main_handle, &main_win);
                    }
                    WindowEvent::Moved(_) => {
                        schedule_geometry_save(&main_handle, &main_win);
                    }
                    _ => {}
                });
            }

            Ok(())
        })
        .build(tauri::generate_context!())
        .expect("error while building Aiden desktop application");

    app.run(|app_handle, event| {
        if let RunEvent::Exit = event {
            flush_window_geometry(app_handle);
            let backend = app_handle.state::<BackendManager>();
            backend.shutdown();
        }
    });
}
