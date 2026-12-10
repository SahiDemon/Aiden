# Release and executable builds

Run these from the repository root after completing [setup](../../docs/setup.md):

```powershell
# Desktop app installer: dashboard, backend sidecar, Tauri shell
pwsh -NoProfile -ExecutionPolicy Bypass -File .\scripts\release\build_desktop.ps1

# Same, reusing the existing dashboard build
pwsh -NoProfile -ExecutionPolicy Bypass -File .\scripts\release\build_desktop.ps1 -SkipDashboard

# Personal backend executable, without the desktop app
.\scripts\release\build_exe.ps1
```

`build_desktop.ps1` needs Rust (stable, MSVC toolchain), Node.js and the project's Python environment (or `-PythonExe` / `AIDEN_PYTHON`). It runs five steps: dashboard build, desktop assets, PyInstaller sidecar, a secret leak audit plus a check that all nine sound effects are bundled, and `tauri build`. The installer lands in `dist/release/Aiden-Setup.exe`. Sound files are not in Git; set `AIDEN_SOUNDS_DIR` when building from a checkout without `sounds/`.

Build Rust with `--release` only. A debug `cargo build` creates a multi-gigabyte `target/debug` folder.

Both build scripts keep scratch data off the system drive through `build_env.ps1`. Temp files and the npm, pip and PyInstaller caches go to `build-cache` at the root of the repo's drive (for example `F:uild-cache`), or to `AIDEN_BUILD_ROOT` when it's set. Cargo output already stays inside the repo. Nothing changes on CI, or when the repo is on C: and `AIDEN_BUILD_ROOT` is unset.

PyInstaller definitions live in [`packaging/`](../../packaging/README.md). Generated output is ignored by Git.

The personal `build_exe.ps1` workflow can copy your private `.env`; do not redistribute that output. See [security](../../SECURITY.md).

## Publishing a release

Releases are built by GitHub Actions ([`release.yml`](../../.github/workflows/release.yml)), not on a personal PC:

1. Bump the version in `desktop/src-tauri/tauri.conf.json`, `desktop/src-tauri/Cargo.toml` and `desktop/package.json`, and add a `## <version>` section to [`docs/CHANGELOG.md`](../../docs/CHANGELOG.md). Merge that to `main`.
2. Tag it and push the tag:

   ```powershell
   git tag v2.1.0
   git push origin v2.1.0
   ```

The workflow checks that the tag matches the app version, installs Python, Node and Rust, downloads the sound effects from the `build-assets` release, runs `build_desktop.ps1` (including the secret leak audit), and publishes `Aiden-Setup.exe`, its `.sig` and `latest.json` to a GitHub Release whose notes come from the changelog. You can also run it from the Actions tab with an existing tag.

## Auto-update

The desktop app checks `releases/latest/download/latest.json` a few seconds after it starts, and again from the tray menu (**Check for Updates…**). When a newer version exists, an animated update window offers it; **Update now** downloads the installer, verifies its signature, closes the backend and runs the installer, which reopens Aiden.

Updates must be signed with the updater key. The public key is in `tauri.conf.json`; the private key and its password are the `TAURI_SIGNING_PRIVATE_KEY` and `TAURI_SIGNING_PRIVATE_KEY_PASSWORD` repository secrets. A local build signs with `~/.tauri/aiden-updater.key` when it exists, and otherwise builds an unsigned installer that still installs but can't be served as an update. If the private key is lost, installed copies can't verify new updates and users have to reinstall once from the release page.

## Installer

The NSIS installer is a one-click installer built from a customised Tauri template in [`desktop/src-tauri/nsis/`](../../desktop/src-tauri/nsis/installer.nsi): no wizard pages, a single branded progress window, per-user install with no admin prompt, and Aiden opens when it finishes. Updates run the same installer in passive mode.
