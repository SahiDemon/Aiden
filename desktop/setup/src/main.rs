//! Aiden Setup: the small animated installer published as `Aiden-Setup.exe`.
//!
//! It reads `latest.json` from the newest GitHub Release, downloads the signed NSIS
//! package with live progress, verifies its signature with the same public key the
//! in-app updater uses, closes a running Aiden, runs the package silently (per user,
//! no admin prompt) and then opens Aiden. The window (`ui/`) only animates what this
//! file reports through `window.__aidenSetup(event)`.
//!
//! Test hooks (environment variables, all optional):
//! - `AIDEN_SETUP_MANIFEST`: read this `latest.json` URL instead of the latest release.
//! - `AIDEN_SETUP_DRY_RUN=1`: download and verify, but don't close or install anything.
//! - `AIDEN_SETUP_THROTTLE_KBPS`: cap the download speed, to watch the stages.
//! - `AIDEN_SETUP_SIMULATE=disk`: report too little free disk space.

#![cfg_attr(not(debug_assertions), windows_subsystem = "windows")]

use std::fs::{self, File, OpenOptions};
use std::io::Write;
use std::os::windows::ffi::OsStrExt;
use std::os::windows::process::CommandExt;
use std::path::{Path, PathBuf};
use std::process::Command;
use std::sync::atomic::{AtomicBool, Ordering};
use std::sync::Mutex;
use std::time::{Duration, Instant, SystemTime, UNIX_EPOCH};

use base64::Engine;
use futures_util::StreamExt;
use serde::Deserialize;
use serde_json::json;
use tauri::{AppHandle, Manager, WindowEvent};

const MANIFEST_URL: &str = "https://github.com/SahiDemon/Aiden/releases/latest/download/latest.json";
/// Fast mirror of the release files on Cloudflare R2. GitHub stays the fallback for everything.
const MIRROR_BASE: &str = "https://pub-0339ea9dc1f14977b02963e83fd5efa3.r2.dev";
const MIRROR_MANIFEST_URL: &str = "https://pub-0339ea9dc1f14977b02963e83fd5efa3.r2.dev/latest/latest.json";
const GITHUB_DOWNLOAD_BASE: &str = "https://github.com/SahiDemon/Aiden/releases/download";
const RELEASES_URL: &str = "https://github.com/SahiDemon/Aiden/releases/latest";
const UNINSTALL_KEY: &str = r"Software\Microsoft\Windows\CurrentVersion\Uninstall\Aiden";
const PUBKEY: &str = env!("AIDEN_UPDATER_PUBKEY");
const CREATE_NO_WINDOW: u32 = 0x0800_0000;
const DETACHED_PROCESS: u32 = 0x0000_0008;
/// Typical time a silent install takes. It only shapes the install progress curve.
const EXPECTED_INSTALL_SECS: f64 = 24.0;
/// After this long, tell the person security software may be scanning the files.
const SLOW_INSTALL_SECS: u64 = 70;
const INSTALL_TIMEOUT_SECS: u64 = 15 * 60;
const DOWNLOAD_ATTEMPTS: u32 = 5;
const MB: u64 = 1024 * 1024;

// ---------------------------------------------------------------------------
// State, events and logging

struct Setup {
    running: AtomicBool,
    cancel: AtomicBool,
    /// True once nothing can be cancelled any more (closing Aiden, installing).
    committed: AtomicBool,
    log: Mutex<Option<File>>,
}

impl Setup {
    fn new() -> Self {
        let log = OpenOptions::new().create(true).append(true).open(log_path()).ok();
        Self {
            running: AtomicBool::new(false),
            cancel: AtomicBool::new(false),
            committed: AtomicBool::new(false),
            log: Mutex::new(log),
        }
    }

    fn log(&self, message: impl AsRef<str>) {
        if let Ok(mut guard) = self.log.lock() {
            if let Some(file) = guard.as_mut() {
                let now = SystemTime::now().duration_since(UNIX_EPOCH).unwrap_or_default();
                let (h, m, sec) = ((now.as_secs() / 3600) % 24, (now.as_secs() / 60) % 60, now.as_secs() % 60);
                let _ = writeln!(file, "{h:02}:{m:02}:{sec:02}.{:03} UTC  {}", now.subsec_millis(), message.as_ref());
            }
        }
    }
}

fn log(app: &AppHandle, message: impl AsRef<str>) {
    app.state::<Setup>().log(message);
}

fn emit(app: &AppHandle, payload: serde_json::Value) {
    if let Some(win) = app.get_webview_window("setup") {
        if let Ok(json) = serde_json::to_string(&payload) {
            let _ = win.eval(format!("window.__aidenSetup && window.__aidenSetup({json});"));
        }
    }
}

fn work_dir() -> PathBuf {
    let base = std::env::var("LOCALAPPDATA").unwrap_or_else(|_| std::env::temp_dir().to_string_lossy().into_owned());
    let dir = PathBuf::from(base).join("AidenSetup");
    let _ = fs::create_dir_all(&dir);
    dir
}

fn log_path() -> PathBuf {
    work_dir().join("setup.log")
}

fn env_flag(name: &str) -> bool {
    std::env::var(name).map(|v| v == "1").unwrap_or(false)
}

fn dry_run() -> bool {
    env_flag("AIDEN_SETUP_DRY_RUN")
}

// ---------------------------------------------------------------------------
// Errors

#[derive(Debug)]
struct Failure {
    kind: &'static str,
    message: String,
}

impl Failure {
    fn new(kind: &'static str, message: impl Into<String>) -> Self {
        Self { kind, message: message.into() }
    }
    fn cancelled() -> Self {
        Self::new("cancelled", "Setup was cancelled.")
    }
}

fn network_failure(err: impl std::fmt::Display) -> Failure {
    Failure::new(
        "network",
        format!("Aiden Setup couldn't reach GitHub. Check your internet connection, then try again. ({err})"),
    )
}

// ---------------------------------------------------------------------------
// Machine facts

#[derive(Deserialize)]
struct Manifest {
    version: String,
    platforms: std::collections::HashMap<String, Platform>,
}

#[derive(Deserialize)]
struct Platform {
    signature: String,
    url: String,
}

struct Installed {
    version: String,
    dir: PathBuf,
}

fn installed() -> Option<Installed> {
    let key = winreg::RegKey::predef(winreg::enums::HKEY_CURRENT_USER).open_subkey(UNINSTALL_KEY).ok()?;
    let version: String = key.get_value("DisplayVersion").ok()?;
    let location: String = key.get_value("InstallLocation").unwrap_or_default();
    let location = location.trim().trim_matches('"').to_string();
    let dir = if location.is_empty() { default_install_dir() } else { PathBuf::from(location) };
    Some(Installed { version, dir })
}

fn default_install_dir() -> PathBuf {
    PathBuf::from(std::env::var("LOCALAPPDATA").unwrap_or_else(|_| ".".into())).join("Aiden")
}

fn install_dir() -> PathBuf {
    installed().map(|i| i.dir).unwrap_or_else(default_install_dir)
}

/// Compares dotted versions numerically ("2.10.0" > "2.9.1"); pre-release tags are ignored.
fn compare_versions(a: &str, b: &str) -> std::cmp::Ordering {
    let parts = |v: &str| -> Vec<u64> {
        v.trim_start_matches('v')
            .split(['-', '+'])
            .next()
            .unwrap_or("")
            .split('.')
            .map(|p| p.parse().unwrap_or(0))
            .collect()
    };
    let (pa, pb) = (parts(a), parts(b));
    for i in 0..pa.len().max(pb.len()) {
        let ord = pa.get(i).unwrap_or(&0).cmp(pb.get(i).unwrap_or(&0));
        if ord != std::cmp::Ordering::Equal {
            return ord;
        }
    }
    std::cmp::Ordering::Equal
}

fn free_bytes(path: &Path) -> Option<u64> {
    // Walk up to a folder that exists: the install folder may not be there yet.
    let mut probe = path.to_path_buf();
    while !probe.exists() {
        probe = probe.parent()?.to_path_buf();
    }
    let wide: Vec<u16> = probe.as_os_str().encode_wide().chain(Some(0)).collect();
    let mut free: u64 = 0;
    let ok = unsafe {
        windows_sys::Win32::Storage::FileSystem::GetDiskFreeSpaceExW(
            wide.as_ptr(),
            &mut free,
            std::ptr::null_mut(),
            std::ptr::null_mut(),
        )
    };
    (ok != 0).then_some(free)
}

fn drive_of(path: &Path) -> String {
    path.components().next().map(|c| c.as_os_str().to_string_lossy().to_uppercase()).unwrap_or_default()
}

fn ensure_disk_space(app: &AppHandle, package_bytes: u64) -> Result<(), Failure> {
    let target = install_dir();
    let staging = work_dir();
    // The unpacked app is roughly three times the compressed package.
    let need_install = (package_bytes * 3).max(900 * MB);
    let need_staging = package_bytes + 64 * MB;
    let same_drive = drive_of(&target) == drive_of(&staging);
    let simulate = std::env::var("AIDEN_SETUP_SIMULATE").map(|v| v == "disk").unwrap_or(false);

    let check = |path: &Path, need: u64| -> Result<(), Failure> {
        let free = if simulate { Some(120 * MB) } else { free_bytes(path) };
        log(app, format!("Disk: {} has {:?} MB free, needs {} MB", path.display(), free.map(|f| f / MB), need / MB));
        match free {
            Some(free) if free < need => Err(Failure::new(
                "disk",
                format!(
                    "Aiden needs about {:.1} GB free on drive {}, and only {:.1} GB is free. Free up some space, then try again.",
                    need as f64 / 1024.0 / MB as f64,
                    drive_of(path),
                    free as f64 / 1024.0 / MB as f64
                ),
            )),
            _ => Ok(()),
        }
    };
    if same_drive {
        check(&target, need_install + need_staging)
    } else {
        check(&staging, need_staging)?;
        check(&target, need_install)
    }
}

fn aiden_running() -> bool {
    Command::new("tasklist")
        .args(["/FI", "IMAGENAME eq Aiden.exe", "/NH", "/FO", "CSV"])
        .creation_flags(CREATE_NO_WINDOW)
        .output()
        .map(|o| String::from_utf8_lossy(&o.stdout).to_ascii_lowercase().contains("\"aiden.exe\""))
        .unwrap_or(false)
}

fn taskkill(args: &[&str]) {
    let _ = Command::new("taskkill").args(args).creation_flags(CREATE_NO_WINDOW).output();
}

/// Asks Aiden to close, then makes sure it and its backend are gone.
async fn close_aiden(app: &AppHandle) {
    if !aiden_running() {
        return;
    }
    log(app, "Aiden is running; closing it");
    emit(app, json!({ "stage": "closing" }));
    // Aiden hides to the tray when asked to close, so give it a moment, then end it.
    // Its backend runs in a job object and goes with it.
    taskkill(&["/IM", "Aiden.exe"]);
    for _ in 0..4 {
        tokio::time::sleep(Duration::from_millis(300)).await;
        if !aiden_running() {
            break;
        }
    }
    if aiden_running() {
        log(app, "Aiden didn't close by itself; ending it");
        taskkill(&["/F", "/T", "/IM", "Aiden.exe"]);
    }
    taskkill(&["/F", "/T", "/IM", "aiden-backend.exe"]);
    // Give Windows a moment to release the file handles.
    tokio::time::sleep(Duration::from_millis(700)).await;
}

// ---------------------------------------------------------------------------
// Network

fn client() -> Result<reqwest::Client, Failure> {
    reqwest::Client::builder()
        .user_agent(concat!("AidenSetup/", env!("CARGO_PKG_VERSION")))
        .connect_timeout(Duration::from_secs(15))
        .read_timeout(Duration::from_secs(30))
        .build()
        .map_err(network_failure)
}

/// The GitHub release URL of a file that the mirror serves as `<base>/<tag>/<file>`.
fn github_fallback_url(url: &str) -> Option<String> {
    let rest = url.strip_prefix(MIRROR_BASE)?.trim_start_matches('/');
    Some(format!("{GITHUB_DOWNLOAD_BASE}/{rest}"))
}

async fn fetch_manifest(app: &AppHandle, client: &reqwest::Client) -> Result<Manifest, Failure> {
    let custom = std::env::var("AIDEN_SETUP_MANIFEST").ok();
    if custom.is_none() {
        // Try the fast mirror once; any problem means we use GitHub below.
        log(app, format!("Reading {MIRROR_MANIFEST_URL}"));
        let mirrored = async {
            let resp = client.get(MIRROR_MANIFEST_URL).timeout(Duration::from_secs(6)).send().await?.error_for_status()?;
            resp.json::<Manifest>().await
        }
        .await;
        match mirrored {
            Ok(manifest) => return Ok(manifest),
            Err(err) => log(app, format!("Mirror unavailable, using GitHub: {err}")),
        }
    }
    let url = custom.unwrap_or_else(|| MANIFEST_URL.to_string());
    let mut last = String::new();
    for attempt in 1..=3u32 {
        log(app, format!("Reading {url} (attempt {attempt})"));
        match client.get(&url).send().await.and_then(|r| r.error_for_status()) {
            Ok(resp) => {
                return resp
                    .json::<Manifest>()
                    .await
                    .map_err(|e| Failure::new("network", format!("The release information on GitHub couldn't be read. ({e})")));
            }
            Err(err) => {
                log(app, format!("Manifest request failed: {err}"));
                if err.status().map(|s| s.is_client_error()).unwrap_or(false) {
                    return Err(Failure::new("network", format!("GitHub has no Aiden release to install right now. ({err})")));
                }
                last = err.to_string();
                tokio::time::sleep(Duration::from_millis(900 * attempt as u64)).await;
            }
        }
    }
    Err(network_failure(last))
}

/// Downloads `url` to `dest`, resuming after dropped connections. A failed or
/// cancelled download leaves nothing behind.
async fn download(app: &AppHandle, client: &reqwest::Client, url: &str, dest: &Path, version: &str) -> Result<u64, Failure> {
    let partial = dest.with_extension("part");
    let result = download_to(app, client, url, dest, &partial, version).await;
    if result.is_err() {
        let _ = fs::remove_file(&partial);
    }
    result
}

/// Removes packages and partial downloads an earlier run left behind.
fn clean_work_dir() {
    if let Ok(entries) = fs::read_dir(work_dir()) {
        for entry in entries.flatten() {
            let name = entry.file_name().to_string_lossy().to_lowercase();
            if name.ends_with(".part") || name.ends_with("-setup.exe") {
                let _ = fs::remove_file(entry.path());
            }
        }
    }
}

async fn download_to(
    app: &AppHandle,
    client: &reqwest::Client,
    url: &str,
    dest: &Path,
    partial: &Path,
    version: &str,
) -> Result<u64, Failure> {
    let state = app.state::<Setup>();
    let mut file = File::create(partial).map_err(|e| Failure::new("disk", format!("Couldn't write the download: {e}")))?;
    let throttle = std::env::var("AIDEN_SETUP_THROTTLE_KBPS").ok().and_then(|v| v.parse::<u64>().ok());

    let mut received: u64 = 0;
    let mut total: Option<u64> = None;
    let mut attempt = 0;
    let mut disk_checked = false;
    let started = Instant::now();
    let mut speed_mark = (Instant::now(), 0u64);
    let mut speed: f64 = 0.0;
    let mut last_emit = Instant::now() - Duration::from_secs(1);

    'attempts: loop {
        attempt += 1;
        let mut request = client.get(url);
        if received > 0 {
            request = request.header(reqwest::header::RANGE, format!("bytes={received}-"));
        }
        let resp = match request.send().await.and_then(|r| r.error_for_status()) {
            Ok(resp) => resp,
            Err(err) => {
                log(app, format!("Download request failed (attempt {attempt}): {err}"));
                if attempt >= DOWNLOAD_ATTEMPTS || err.status().map(|s| s.is_client_error()).unwrap_or(false) {
                    return Err(network_failure(err));
                }
                emit(app, json!({ "stage": "downloading", "reconnecting": true }));
                tokio::time::sleep(Duration::from_secs(1 << attempt.min(4))).await;
                continue;
            }
        };

        if received > 0 && resp.status() != reqwest::StatusCode::PARTIAL_CONTENT {
            // The server ignored the range: start over.
            log(app, "Server didn't resume; starting the download again");
            received = 0;
            file = File::create(partial).map_err(|e| Failure::new("disk", e.to_string()))?;
        }
        if total.is_none() {
            total = resp.content_length().map(|len| len + received);
            log(app, format!("Package size: {:?} bytes", total));
        }
        if !disk_checked {
            disk_checked = true;
            ensure_disk_space(app, total.unwrap_or(260 * MB))?;
        }

        let mut stream = resp.bytes_stream();
        while let Some(chunk) = stream.next().await {
            if state.cancel.load(Ordering::SeqCst) {
                return Err(Failure::cancelled());
            }
            let chunk = match chunk {
                Ok(chunk) => chunk,
                Err(err) => {
                    log(app, format!("Connection dropped at {received} bytes: {err}"));
                    if attempt >= DOWNLOAD_ATTEMPTS {
                        return Err(network_failure(err));
                    }
                    emit(app, json!({ "stage": "downloading", "reconnecting": true }));
                    tokio::time::sleep(Duration::from_secs(1 << attempt.min(4))).await;
                    continue 'attempts;
                }
            };
            file.write_all(&chunk).map_err(|e| Failure::new("disk", format!("Couldn't write the download: {e}")))?;
            received += chunk.len() as u64;

            if let Some(kbps) = throttle {
                let expected = Duration::from_secs_f64(received as f64 / (kbps as f64 * 1024.0));
                if let Some(wait) = expected.checked_sub(started.elapsed()) {
                    tokio::time::sleep(wait).await;
                }
            }

            let window = speed_mark.0.elapsed();
            if window >= Duration::from_millis(500) {
                let instant = (received - speed_mark.1) as f64 / window.as_secs_f64();
                speed = if speed == 0.0 { instant } else { speed * 0.7 + instant * 0.3 };
                speed_mark = (Instant::now(), received);
            }
            if last_emit.elapsed() >= Duration::from_millis(90) {
                last_emit = Instant::now();
                emit(
                    app,
                    json!({ "stage": "downloading", "version": version, "received": received, "total": total, "speed": speed as u64 }),
                );
            }
        }
        break;
    }

    file.sync_all().ok();
    drop(file);
    if let Some(total) = total {
        if received != total {
            return Err(network_failure(format!("got {received} of {total} bytes")));
        }
    }
    emit(app, json!({ "stage": "downloading", "version": version, "received": received, "total": received, "speed": 0 }));
    let _ = fs::remove_file(dest);
    fs::rename(partial, dest).map_err(|e| Failure::new("disk", e.to_string()))?;
    log(app, format!("Downloaded {received} bytes in {:.1}s", started.elapsed().as_secs_f64()));
    Ok(received)
}

fn verify_signature(path: &Path, signature_b64: &str) -> Result<(), String> {
    let b64 = base64::engine::general_purpose::STANDARD;
    let decode = |s: &str| -> Result<String, String> {
        let bytes = b64.decode(s.trim()).map_err(|e| e.to_string())?;
        String::from_utf8(bytes).map_err(|e| e.to_string())
    };
    let public_key = minisign_verify::PublicKey::decode(&decode(PUBKEY)?).map_err(|e| e.to_string())?;
    let signature = minisign_verify::Signature::decode(&decode(signature_b64)?).map_err(|e| e.to_string())?;
    let data = fs::read(path).map_err(|e| e.to_string())?;
    public_key.verify(&data, &signature, true).map_err(|e| e.to_string())
}

// ---------------------------------------------------------------------------
// Install

async fn run_installer(app: &AppHandle, package: &Path) -> Result<(), Failure> {
    let started = Instant::now();
    let mut warned_slow = false;
    emit(app, json!({ "stage": "installing", "progress": 0.0 }));

    if dry_run() {
        log(app, "Dry run: skipping the real install");
        while started.elapsed().as_secs_f64() < 7.0 {
            let t = started.elapsed().as_secs_f64() / 7.0;
            emit(app, json!({ "stage": "installing", "progress": t }));
            tokio::time::sleep(Duration::from_millis(120)).await;
        }
        return Ok(());
    }

    log(app, format!("Running {} /S", package.display()));
    let mut child = Command::new(package)
        .arg("/S")
        .creation_flags(CREATE_NO_WINDOW)
        .spawn()
        .map_err(|e| Failure::new("install", format!("Windows didn't let the installer start. Your antivirus may have blocked it. ({e})")))?;

    let status = loop {
        match child.try_wait() {
            Ok(Some(status)) => break status,
            Ok(None) => {}
            Err(e) => return Err(Failure::new("install", e.to_string())),
        }
        let secs = started.elapsed().as_secs();
        if secs > INSTALL_TIMEOUT_SECS {
            let _ = child.kill();
            return Err(Failure::new("install", "The install took too long and was stopped. Restart your PC, then try again."));
        }
        // Silent NSIS reports no progress, so ease toward 96% over the usual install time.
        let t = started.elapsed().as_secs_f64() / EXPECTED_INSTALL_SECS;
        let progress = 0.96 * (1.0 - (-2.1 * t).exp());
        let slow = secs >= SLOW_INSTALL_SECS;
        if slow && !warned_slow {
            warned_slow = true;
            log(app, "Install is slow; security software may be scanning");
        }
        emit(app, json!({ "stage": "installing", "progress": progress, "slow": slow }));
        tokio::time::sleep(Duration::from_millis(120)).await;
    };

    log(app, format!("Installer finished with {:?} after {:.1}s", status.code(), started.elapsed().as_secs_f64()));
    if !status.success() {
        let code = status.code().unwrap_or(-1);
        let message = match code {
            1 => "The install was cancelled before it finished. Try again.".to_string(),
            2 => "The installer stopped early. A newer Aiden may already be installed, or Aiden is still open. Close it and try again.".to_string(),
            _ => format!("The installer stopped with code {code}. Try again."),
        };
        return Err(Failure::new("install", message));
    }
    if !install_dir().join("Aiden.exe").exists() {
        return Err(Failure::new("install", "The installer finished, but Aiden.exe isn't there. Your antivirus may have removed it."));
    }
    emit(app, json!({ "stage": "installing", "progress": 1.0 }));
    Ok(())
}

async fn run_setup(app: AppHandle, reinstall: bool) -> Result<(), Failure> {
    let state = app.state::<Setup>();
    emit(&app, json!({ "stage": "preparing" }));
    let now = SystemTime::now().duration_since(UNIX_EPOCH).map(|d| d.as_secs()).unwrap_or(0);
    state.log(format!("=== Aiden Setup {} started (unix {now}) ===", env!("CARGO_PKG_VERSION")));

    clean_work_dir();
    let current = installed();
    if let Some(i) = &current {
        state.log(format!("Installed: {} in {}", i.version, i.dir.display()));
    }
    let client = client()?;
    let manifest = fetch_manifest(&app, &client).await?;
    state.log(format!("Latest release: {}", manifest.version));

    if let Some(i) = &current {
        let newer_or_same = compare_versions(&i.version, &manifest.version) != std::cmp::Ordering::Less;
        if newer_or_same && !reinstall && i.dir.join("Aiden.exe").exists() {
            state.log("Already up to date; opening Aiden");
            emit(&app, json!({ "stage": "done", "version": i.version, "upToDate": true }));
            return Ok(());
        }
    }
    let upgrade = current.is_some();

    let platform = manifest
        .platforms
        .get("windows-x86_64-nsis")
        .or_else(|| manifest.platforms.get("windows-x86_64"))
        .ok_or_else(|| Failure::new("network", "This release has no Windows installer yet. Try again in a few minutes."))?;
    if state.cancel.load(Ordering::SeqCst) {
        return Err(Failure::cancelled());
    }

    emit(&app, json!({ "stage": "downloading", "version": manifest.version, "received": 0, "total": null, "speed": 0, "upgrade": upgrade }));
    let package = work_dir().join(format!("Aiden_{}_x64-setup.exe", manifest.version));
    if let Err(first) = download(&app, &client, &platform.url, &package, &manifest.version).await {
        match github_fallback_url(&platform.url) {
            Some(fallback) if first.kind != "cancelled" => {
                log(&app, format!("Mirror download failed, trying GitHub: {}", first.message));
                download(&app, &client, &fallback, &package, &manifest.version).await?;
            }
            _ => return Err(first),
        }
    }

    emit(&app, json!({ "stage": "verifying" }));
    let verified = {
        let package = package.clone();
        let signature = platform.signature.clone();
        match tauri::async_runtime::spawn_blocking(move || verify_signature(&package, &signature)).await {
            Ok(result) => result,
            Err(e) => Err(e.to_string()),
        }
    };
    if let Err(detail) = verified {
        state.log(format!("Signature check failed: {detail}"));
        let _ = fs::remove_file(&package);
        return Err(Failure::new(
            "verify",
            "The download didn't pass Aiden's signature check, so it was deleted and nothing was installed. Try again; if it keeps happening, your network may be changing downloads.",
        ));
    }
    state.log("Signature verified");
    if state.cancel.load(Ordering::SeqCst) {
        let _ = fs::remove_file(&package);
        return Err(Failure::cancelled());
    }

    // From here on the install can't be cancelled halfway.
    state.committed.store(true, Ordering::SeqCst);
    if !dry_run() {
        close_aiden(&app).await;
    }
    let result = run_installer(&app, &package).await;
    let _ = fs::remove_file(&package);
    result?;

    state.log("Setup finished");
    emit(&app, json!({ "stage": "done", "version": manifest.version, "upgrade": upgrade }));
    Ok(())
}

// ---------------------------------------------------------------------------
// Commands for the window

#[tauri::command]
fn setup_start(app: AppHandle) {
    let state = app.state::<Setup>();
    if state.running.swap(true, Ordering::SeqCst) {
        return;
    }
    state.cancel.store(false, Ordering::SeqCst);
    state.committed.store(false, Ordering::SeqCst);
    let reinstall = std::env::args().any(|a| a == "--reinstall") || env_flag("AIDEN_SETUP_REINSTALL");
    let handle = app.clone();
    tauri::async_runtime::spawn(async move {
        let result = run_setup(handle.clone(), reinstall).await;
        let state = handle.state::<Setup>();
        state.running.store(false, Ordering::SeqCst);
        if let Err(failure) = result {
            state.log(format!("Failed ({}): {}", failure.kind, failure.message));
            emit(
                &handle,
                json!({ "stage": "error", "kind": failure.kind, "message": failure.message, "log": log_path().display().to_string() }),
            );
        }
    });
}

/// Returns false when the install is already under way and can't be stopped.
#[tauri::command]
fn setup_cancel(app: AppHandle) -> bool {
    let state = app.state::<Setup>();
    if state.committed.load(Ordering::SeqCst) && state.running.load(Ordering::SeqCst) {
        return false;
    }
    state.cancel.store(true, Ordering::SeqCst);
    state.log("Cancel requested");
    true
}

#[tauri::command]
fn setup_busy(app: AppHandle) -> bool {
    app.state::<Setup>().running.load(Ordering::SeqCst)
}

#[tauri::command]
fn setup_launch(app: AppHandle) -> bool {
    if dry_run() {
        return true;
    }
    let exe = install_dir().join("Aiden.exe");
    let ok = Command::new(&exe).creation_flags(DETACHED_PROCESS).spawn().is_ok();
    log(&app, format!("Opening {} -> {ok}", exe.display()));
    ok
}

#[tauri::command]
fn setup_exit(app: AppHandle) {
    let state = app.state::<Setup>();
    if state.running.load(Ordering::SeqCst) && state.committed.load(Ordering::SeqCst) {
        return;
    }
    app.exit(0);
}

/// Theme saved by the main app (`theme` in desktop_settings.json): "blue" (default) or "phoenix".
fn theme_from_settings_json(contents: &str) -> String {
    let theme = serde_json::from_str::<serde_json::Value>(contents)
        .ok()
        .and_then(|v| v.get("theme").and_then(|t| t.as_str().map(|s| s.trim().to_ascii_lowercase())));
    match theme.as_deref() {
        Some("phoenix") => "phoenix".to_string(),
        _ => "blue".to_string(),
    }
}

/// Surface saved by the main app (`surface` in desktop_settings.json): "normal" (default) or "amoled".
fn surface_from_settings_json(contents: &str) -> String {
    let surface = serde_json::from_str::<serde_json::Value>(contents)
        .ok()
        .and_then(|v| v.get("surface").and_then(|t| t.as_str().map(|s| s.trim().to_ascii_lowercase())));
    match surface.as_deref() {
        Some("amoled") => "amoled".to_string(),
        _ => "normal".to_string(),
    }
}

fn settings_file_path() -> PathBuf {
    let base = match std::env::var("AIDEN_DATA_DIR").ok().filter(|s| !s.trim().is_empty()) {
        Some(dir) => PathBuf::from(dir),
        None => PathBuf::from(std::env::var("APPDATA").unwrap_or_else(|_| ".".into())).join("Aiden"),
    };
    base.join("config").join("desktop_settings.json")
}

#[tauri::command]
fn setup_theme() -> String {
    std::fs::read_to_string(settings_file_path())
        .map(|c| theme_from_settings_json(&c))
        .unwrap_or_else(|_| "blue".to_string())
}

#[tauri::command]
fn setup_surface() -> String {
    std::fs::read_to_string(settings_file_path())
        .map(|c| surface_from_settings_json(&c))
        .unwrap_or_else(|_| "normal".to_string())
}

#[tauri::command]
fn setup_open_log() {
    let path = log_path();
    let _ = Command::new("explorer").arg(format!("/select,{}", path.display())).spawn();
}

#[tauri::command]
fn setup_open_releases() {
    let _ = Command::new("rundll32").args(["url.dll,FileProtocolHandler", RELEASES_URL]).spawn();
}

fn main() {
    tauri::Builder::default()
        .manage(Setup::new())
        .on_window_event(|window, event| {
            if let WindowEvent::CloseRequested { api, .. } = event {
                // Alt+F4 and the taskbar close go through the same path as the close button.
                api.prevent_close();
                emit(window.app_handle(), json!({ "type": "closeRequested" }));
            }
        })
        .invoke_handler(tauri::generate_handler![
            setup_start,
            setup_cancel,
            setup_busy,
            setup_launch,
            setup_exit,
            setup_theme,
            setup_surface,
            setup_open_log,
            setup_open_releases
        ])
        .run(tauri::generate_context!())
        .expect("error while running Aiden Setup");
}

#[cfg(test)]
mod tests {
    use super::{compare_versions, surface_from_settings_json, theme_from_settings_json};
    use std::cmp::Ordering::*;

    #[test]
    fn theme_copy_matches_the_shared_source() {
        assert_eq!(
            include_str!("../ui/theme.css"),
            include_str!("../../shared/theme.css"),
            "desktop/setup/ui/theme.css must be an exact copy of desktop/shared/theme.css"
        );
    }

    #[test]
    fn theme_from_settings_defaults_to_blue() {
        assert_eq!(theme_from_settings_json(r#"{"theme":"phoenix"}"#), "phoenix");
        assert_eq!(theme_from_settings_json(r#"{"theme":" Phoenix "}"#), "phoenix");
        assert_eq!(theme_from_settings_json(r#"{"theme":"neon"}"#), "blue");
        assert_eq!(theme_from_settings_json(r#"{"theme":5}"#), "blue");
        assert_eq!(theme_from_settings_json("{}"), "blue");
        assert_eq!(theme_from_settings_json("not json"), "blue");
    }

    #[test]
    fn surface_from_settings_defaults_to_normal() {
        assert_eq!(surface_from_settings_json(r#"{"surface":"amoled"}"#), "amoled");
        assert_eq!(surface_from_settings_json(r#"{"surface":" AMOLED "}"#), "amoled");
        assert_eq!(surface_from_settings_json(r#"{"surface":"neon"}"#), "normal");
        assert_eq!(surface_from_settings_json(r#"{"surface":5}"#), "normal");
        assert_eq!(surface_from_settings_json("{}"), "normal");
        assert_eq!(surface_from_settings_json("not json"), "normal");
    }

    #[test]
    fn compare_versions_orders_numerically() {
        assert_eq!(compare_versions("2.10.0", "2.9.1"), Greater);
        assert_eq!(compare_versions("2.1.0", "2.1.1"), Less);
        assert_eq!(compare_versions("v2.1.0", "2.1.0"), Equal);
        assert_eq!(compare_versions("2.1", "2.1.0"), Equal);
        assert_eq!(compare_versions("2.2.0-beta", "2.1.9"), Greater);
    }
}
