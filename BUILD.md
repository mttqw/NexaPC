# Build NexaPC on Windows

Install standard 64-bit CPython 3.12 with Tcl/Tk, a recent Rust toolchain, and a 64-bit MinGW-w64 toolchain with GCC and GNU windres on PATH. Use PowerShell from the repository root.

```powershell
rustup toolchain install stable-x86_64-pc-windows-gnu
py -3.12 -m venv .venv
.\.venv\Scripts\python.exe -m pip install -r requirements.txt
.\.venv\Scripts\python.exe -X utf8 NexaPC2\prepare.py
.\.venv\Scripts\python.exe -X utf8 NexaPC2\runtime.py
Set-Location NexaPC2
..\.venv\Scripts\python.exe -I -X utf8 -m pytest -q test_service.py test_flow.py
cargo +stable-x86_64-pc-windows-gnu build --release --locked --target x86_64-pc-windows-gnu
```

The executable is written to `NexaPC2/target/x86_64-pc-windows-gnu/release/nexapc.exe`. Packaged Python dependencies and generated UI assets are created locally by the build steps. FFmpeg and PresentMon are optional runtime tools for recording and FPS tracking.
