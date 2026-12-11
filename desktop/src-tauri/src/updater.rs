//! Signed in-app updates from GitHub Releases, shown in an animated update window.
//!
//! Flow: check `latest.json` → show the update window → download with live progress →
//! stop the backend → hand over to the branded passive NSIS installer, which relaunches Aiden.

use std::sync::atomic::{AtomicBool, Ordering};
use std::sync::Mutex;
use std::time::Duration;

use tauri::{AppHandle, Manager, WebviewUrl, WebviewWindowBuilder};
use tauri_plugin_updater::{Update, UpdaterExt};

use crate::sidecar::BackendManager;

pub(crate) const WINDOW_LABEL: &str = "updater";
const STARTUP_CHECK_DELAY: Duration = Duration::from_secs(8);

#[derive(Default)]
pub struct UpdateState {
    pending: Mutex<Option<Update>>,
    busy: AtomicBool,
    dismissed: AtomicBool,
}

fn push_stage(app: &AppHandle, payload: serde_json::Value) {
    if let Some(win) = app.get_webview_window(WINDOW_LABEL) {
        if let Ok(json) = serde_json::to_string(&payload) {
            let _ = win.eval(&format!(
                "window.__aidenUpdate && window.__aidenUpdate({json});"
            ));
        }
    }
}

fn open_window(app: &AppHandle) -> Option<tauri::WebviewWindow> {
    if let Some(win) = app.get_webview_window(WINDOW_LABEL) {
        let _ = win.show();
        let _ = win.set_focus();
        return Some(win);
    }
    WebviewWindowBuilder::new(app, WINDOW_LABEL, WebviewUrl::App("update.html".into()))
        .title("Updating Aiden")
        .inner_size(560.0, 360.0)
        .resizable(false)
        .maximizable(false)
        .minimizable(false)
        .decorations(false)
        .transparent(true)
        .shadow(false)
        .always_on_top(true)
        .skip_taskbar(false)
        .center()
        .focused(true)
        .build()
        .ok()
}

/// Check once, a few seconds after the main window appears.
pub fn schedule_startup_check(app: &AppHandle) {
    let handle = app.clone();
    tauri::async_runtime::spawn(async move {
        tokio_sleep(STARTUP_CHECK_DELAY).await;
        check(handle, false).await;
    });
}

async fn tokio_sleep(d: Duration) {
    let _ = tauri::async_runtime::spawn_blocking(move || std::thread::sleep(d)).await;
}

/// `manual` checks (tray menu) also report "up to date" and errors; startup checks stay silent.
pub async fn check(app: AppHandle, manual: bool) {
    let state = app.state::<UpdateState>();
    if state.busy.load(Ordering::SeqCst) {
        let _ = open_window(&app);
        return;
    }
    if !manual && state.dismissed.load(Ordering::SeqCst) {
        return;
    }
    if manual {
        let _ = open_window(&app);
        tokio_sleep(Duration::from_millis(350)).await;
        push_stage(&app, serde_json::json!({ "stage": "checking" }));
    }

    let result = match app.updater() {
        Ok(updater) => updater.check().await,
        Err(e) => Err(e),
    };

    match result {
        Ok(Some(update)) => {
            let version = update.version.clone();
            let current = update.current_version.clone();
            let notes = update.body.clone().unwrap_or_default();
            if let Ok(mut slot) = state.pending.lock() {
                *slot = Some(update);
            }
            let _ = open_window(&app);
            tokio_sleep(Duration::from_millis(350)).await;
            push_stage(
                &app,
                serde_json::json!({
                    "stage": "available",
                    "version": version,
                    "current": current,
                    "notes": notes,
                    "auto": !manual,
                }),
            );
        }
        Ok(None) => {
            if manual {
                push_stage(
                    &app,
                    serde_json::json!({ "stage": "uptodate", "current": app.package_info().version.to_string() }),
                );
            }
        }
        Err(e) => {
            if manual {
                push_stage(&app, serde_json::json!({ "stage": "error", "message": e.to_string() }));
            }
        }
    }
}

#[tauri::command]
pub fn desktop_update_later(app: AppHandle) {
    let state = app.state::<UpdateState>();
    if state.busy.load(Ordering::SeqCst) {
        return;
    }
    state.dismissed.store(true, Ordering::SeqCst);
    if let Some(win) = app.get_webview_window(WINDOW_LABEL) {
        let _ = win.close();
    }
}

#[tauri::command]
pub fn desktop_update_check(app: AppHandle) {
    tauri::async_runtime::spawn(check(app, true));
}

#[tauri::command]
pub fn desktop_update_install(app: AppHandle) {
    let state = app.state::<UpdateState>();
    if state.busy.swap(true, Ordering::SeqCst) {
        return;
    }
    let update = state.pending.lock().ok().and_then(|mut slot| slot.take());
    let Some(update) = update else {
        state.busy.store(false, Ordering::SeqCst);
        push_stage(&app, serde_json::json!({ "stage": "error", "message": "No update is waiting." }));
        return;
    };

    let handle = app.clone();
    tauri::async_runtime::spawn(async move {
        let mut received: u64 = 0;
        let mut last_pct: i64 = -1;
        let progress_app = handle.clone();
        let finish_app = handle.clone();
        push_stage(&handle, serde_json::json!({ "stage": "downloading", "received": 0, "total": null }));

        let bytes = update
            .download(
                move |chunk, total| {
                    received += chunk as u64;
                    let pct = total
                        .filter(|t| *t > 0)
                        .map(|t| ((received as f64 / t as f64) * 100.0) as i64)
                        .unwrap_or(-1);
                    if pct != last_pct {
                        last_pct = pct;
                        push_stage(
                            &progress_app,
                            serde_json::json!({ "stage": "downloading", "received": received, "total": total }),
                        );
                    }
                },
                move || push_stage(&finish_app, serde_json::json!({ "stage": "verifying" })),
            )
            .await;

        let bytes = match bytes {
            Ok(b) => b,
            Err(e) => {
                handle.state::<UpdateState>().busy.store(false, Ordering::SeqCst);
                push_stage(&handle, serde_json::json!({ "stage": "error", "message": e.to_string() }));
                return;
            }
        };

        push_stage(&handle, serde_json::json!({ "stage": "installing" }));
        tokio_sleep(Duration::from_millis(1400)).await;

        // Free the install folder: the backend sidecar runs from it.
        handle.state::<BackendManager>().shutdown();

        if let Err(e) = update.install(bytes) {
            handle.state::<UpdateState>().busy.store(false, Ordering::SeqCst);
            push_stage(&handle, serde_json::json!({ "stage": "error", "message": e.to_string() }));
            let _ = handle.state::<BackendManager>().ensure_started(&handle, true);
            return;
        }
        // On Windows `install` launches the installer and exits; elsewhere restart ourselves.
        handle.restart();
    });
}
