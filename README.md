<div align="center">

# NexaPC

**A Windows toolkit for gamers with more games than SSD space.**

Move selected maps to your SSD, manage background apps while you play, and save your last great round.

[![Download NexaPC for Windows](https://img.shields.io/badge/Download_NexaPC-Windows_x64-ffffff?style=for-the-badge&labelColor=18191e)](https://github.com/mttqw/NexaPC/releases/latest)

[Getting started](#getting-started) · [Features](#features) · [Release history](https://github.com/mttqw/NexaPC/releases) · [Report a bug](https://github.com/mttqw/NexaPC/issues/new)

<img src="./NexaPC-EN.png" width="100%" alt="NexaPC 0.5.1 in dark mode showing Game Booster, SSD tools, game profiles and resource usage">

<sub>Windows 10 & 11 · English & Russian · Dark & light themes · Built with Rust and Slint</sub>

</div>

## Getting started

1. Open the [latest release](https://github.com/mttqw/NexaPC/releases/latest) and download **NexaPC.exe** under **Assets**.
2. Put the executable in its own folder, run it, and approve the Windows administrator prompt. No separate Python installation is required.
3. Click **EN** in the top bar to switch from Russian to English. NexaPC remembers your choice.

> [!TIP]
> Closing the window keeps NexaPC running in the system tray. To update, exit NexaPC from the tray, then replace the executable in the same folder.

## Features

### Keep your favorite maps on the fast drive

Pick the Counter-Strike 2 or World of Tanks maps you play most. NexaPC copies selected files to your SSD and links them back to the original game folder. The rest of the game stays on the HDD.

- Keep at least **10 GB free** on the system drive when caching files.
- Add or restore individual maps without rebuilding the entire cache.
- Restore files through NexaPC before deleting cached copies or moving the game.

### Set up once, play your way

| Tool | What you can do |
| :--- | :--- |
| **Game Booster** | Lower the priority of selected background apps during a game and restore it when you exit. |
| **Instant Replay** | Save the last 30, 60 or 120 seconds with NVIDIA NVENC. Trim clips without re-encoding. |
| **Mod Manager** | Switch between mod sets and restore backed-up originals. |
| **Cleanup & SSD** | Review temporary files and browser caches before choosing what to remove. |
| **Hardware Comparison** | Search for CPUs and GPUs, then compare individual components or two CPU/GPU combinations. |
| **Rust** | Track startup time and preload frequently read file ranges before launching the game. |

<details>
<summary><strong>Requirements and troubleshooting</strong></summary>

- **System:** Windows 10 or 11, 64-bit. System operations require administrator privileges.
- **Recording:** A compatible NVIDIA GPU with NVENC support and FFmpeg. Open **Clips (NVENC)** to set up FFmpeg.
- **Language:** Switch between **EN** and **RU** without restarting. Some system messages may remain in Russian.
- **Performance:** Results depend on your hardware, the game and the workload. SSD caching is most useful when disk reads are the bottleneck.

</details>

---

Found a bug? [Open an issue](https://github.com/mttqw/NexaPC/issues/new) with your NexaPC version, Windows version and steps to reproduce it.

<div align="center"><sub>Developed by <a href="https://github.com/mttqw">mttqw</a></sub></div>
