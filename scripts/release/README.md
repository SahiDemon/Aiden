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

PyInstaller definitions live in [`packaging/`](../../packaging/README.md). Generated output is ignored by Git.

The personal `build_exe.ps1` workflow can copy your private `.env`; do not redistribute that output. See [security](../../SECURITY.md).
