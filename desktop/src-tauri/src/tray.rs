use tauri::image::Image;
use tauri::menu::{Menu, MenuItem, PredefinedMenuItem};
use tauri::tray::{MouseButton, MouseButtonState, TrayIconBuilder, TrayIconEvent};
use tauri::{AppHandle, Manager};

use crate::sidecar::{local_http_request_on, BackendManager};
use crate::{dispatch_frontend_event, emit_backend_origin, show_main_window};

pub fn setup_tray(app: &AppHandle) -> tauri::Result<()> {
    let open_item = MenuItem::with_id(app, "open", "Open Aiden", true, None::<&str>)?;
    let boost_item = MenuItem::with_id(app, "boost", "Boost PC / Restore Apps", true, None::<&str>)?;
    let wake_item = MenuItem::with_id(app, "wake_word", "Toggle Wake Word", true, None::<&str>)?;
    let sep1 = PredefinedMenuItem::separator(app)?;
    let settings_item = MenuItem::with_id(app, "settings", "Settings…", true, None::<&str>)?;
    let restart_item = MenuItem::with_id(app, "restart", "Restart Aiden Engine", true, None::<&str>)?;
    let update_item = MenuItem::with_id(app, "check_updates", "Check for Updates…", true, None::<&str>)?;
    let sep2 = PredefinedMenuItem::separator(app)?;
    let quit_item = MenuItem::with_id(app, "quit", "Quit Aiden", true, None::<&str>)?;

    let menu = Menu::with_items(
        app,
        &[
            &open_item,
            &boost_item,
            &wake_item,
            &sep1,
            &settings_item,
            &restart_item,
            &update_item,
            &sep2,
            &quit_item,
        ],
    )?;

    let icon = Image::from_bytes(include_bytes!("../icons/icon.png"))
        .or_else(|_| Image::from_bytes(include_bytes!("../icons/icon.ico")))?;

    TrayIconBuilder::with_id("aiden-tray")
        .icon(icon)
        .tooltip("Aiden AI Assistant")
        .menu(&menu)
        .show_menu_on_left_click(false)
        .on_menu_event(|app, event| match event.id().as_ref() {
            "open" => {
                show_main_window(app);
            }
            "boost" => {
                let handle = app.clone();
                std::thread::spawn(move || {
                    let port = handle.state::<BackendManager>().active_port();
                    let active = local_http_request_on(port, "GET", "/api/v1/booster/status", None)
                        .map(|resp| resp.contains("\"active\":true") || resp.contains("\"active\": true"))
                        .unwrap_or(false);
                    let (endpoint, ok_msg) = if active {
                        ("/api/v1/booster/restore", "Restored apps from Game Booster")
                    } else {
                        ("/api/v1/booster/boost", "PC boosted for gaming")
                    };
                    let ok = local_http_request_on(port, "POST", endpoint, Some("{}"))
                        .map(|r| r.contains("200 OK"))
                        .unwrap_or(false);
                    dispatch_frontend_event(
                        &handle,
                        serde_json::json!({
                            "type": "tray-notice",
                            "level": if ok { "success" } else { "error" },
                            "message": if ok { ok_msg } else { "Game Booster action could not reach Aiden engine" }
                        }),
                    );
                });
            }
            "wake_word" => {
                let handle = app.clone();
                std::thread::spawn(move || {
                    let port = handle.state::<BackendManager>().active_port();
                    let resp = local_http_request_on(port, "POST", "/api/v1/system/wake-word/toggle", Some("{}"));
                    if let Some(body) = resp.filter(|r| r.contains("200 OK")) {
                        let enabled = body.contains("\"enabled\":true") || body.contains("\"enabled\": true");
                        dispatch_frontend_event(
                            &handle,
                            serde_json::json!({
                                "type": "tray-notice",
                                "level": "success",
                                "message": if enabled { "Wake word listening enabled" } else { "Wake word listening paused" }
                            }),
                        );
                    }
                });
            }
            "settings" => {
                show_main_window(app);
                dispatch_frontend_event(app, serde_json::json!({ "type": "open-settings", "section": "application" }));
            }
            "restart" => {
                let handle = app.clone();
                std::thread::spawn(move || {
                    dispatch_frontend_event(
                        &handle,
                        serde_json::json!({
                            "type": "tray-notice",
                            "level": "success",
                            "message": "Restarting Aiden engine…"
                        }),
                    );
                    let backend = handle.state::<BackendManager>();
                    if backend.restart(&handle).is_ok() {
                        emit_backend_origin(&handle);
                    }
                });
            }
            "check_updates" => {
                tauri::async_runtime::spawn(crate::updater::check(app.clone(), true));
            }
            "quit" => {
                let backend = app.state::<BackendManager>();
                backend.shutdown();
                app.exit(0);
            }
            _ => {}
        })
        .on_tray_icon_event(|tray, event| {
            if let TrayIconEvent::Click {
                button: MouseButton::Left,
                button_state: MouseButtonState::Up,
                ..
            } = event
            {
                let app = tray.app_handle();
                if let Some(main) = app.get_webview_window("main") {
                    if main.is_visible().unwrap_or(false) && !main.is_minimized().unwrap_or(false) {
                        let _ = main.set_focus();
                    } else {
                        show_main_window(app);
                    }
                }
            }
        })
        .build(app)?;

    Ok(())
}
