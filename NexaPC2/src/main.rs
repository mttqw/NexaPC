#![windows_subsystem = "windows"]

use base64::Engine;
use raw_window_handle::{HasWindowHandle, RawWindowHandle};
use serde_json::{Value, json};
use slint::{
    Color, ComponentHandle, Image, Model, Rgba8Pixel, SharedPixelBuffer, SharedString, VecModel,
};
use std::{
    cell::RefCell,
    collections::HashMap,
    env,
    error::Error,
    fs,
    io::{BufRead, BufReader, Write},
    os::windows::{ffi::OsStrExt, process::CommandExt},
    path::{Path, PathBuf},
    process::{Command, Stdio},
    ptr::{null, null_mut},
    rc::Rc,
    sync::{
        Arc,
        atomic::{AtomicBool, Ordering},
        mpsc,
    },
    thread,
    time::{Duration, Instant},
};
use windows_sys::Win32::UI::Input::KeyboardAndMouse::{
    GetAsyncKeyState, VK_CONTROL, VK_LBUTTON, VK_LWIN, VK_MENU, VK_RWIN, VK_SHIFT, VK_SNAPSHOT,
};
use windows_sys::Win32::{
    Foundation::*,
    Graphics::Dwm::DwmSetWindowAttribute,
    System::Threading::*,
    UI::{
        Shell::{IsUserAnAdmin, ShellExecuteW},
        WindowsAndMessaging::*,
    },
};
slint::include_modules!();
type Result<T> = std::result::Result<T, Box<dyn Error>>;
type Tx = mpsc::Sender<Value>;
fn wide(s: &str) -> Vec<u16> {
    s.encode_utf16().chain([0]).collect()
}
fn error(text: &str) {
    unsafe {
        MessageBoxW(
            null_mut(),
            wide(text).as_ptr(),
            wide("NexaPC").as_ptr(),
            MB_ICONERROR,
        );
    }
}
fn hwnd(ui: &MainWindow) -> HWND {
    native_handle(ui.window())
}
fn native_handle(window: &slint::Window) -> HWND {
    let handle = window.window_handle();
    if let Ok(h) = handle.window_handle() {
        if let RawWindowHandle::Win32(w) = h.as_raw() {
            return w.hwnd.get() as HWND;
        }
    }
    null_mut()
}
fn present(ui: &MainWindow, tx: &Tx) -> Result<()> {
    ui.show()?;
    ui.window().set_minimized(false);
    let h = hwnd(ui);
    if !h.is_null() {
        let mode: u32 = 2;
        unsafe {
            DwmSetWindowAttribute(h, 33, (&mode as *const u32).cast(), 4);
            SetForegroundWindow(h);
        }
        tx.send(json!({"op":"window","id":h as usize}))?;
    }
    tx.send(json!({"op":"resize","width":ui.get_view_width(),"height":ui.get_view_height()}))?;
    Ok(())
}

struct Instance(HANDLE, HANDLE);
impl Drop for Instance {
    fn drop(&mut self) {
        unsafe {
            CloseHandle(self.0);
            CloseHandle(self.1);
        }
    }
}
fn instance(exe: &Path, tray: bool) -> Result<Option<Instance>> {
    unsafe {
        if IsUserAnAdmin() == 0 {
            let path: Vec<u16> = exe.as_os_str().encode_wide().chain([0]).collect();
            let rc = ShellExecuteW(
                null_mut(),
                wide("runas").as_ptr(),
                path.as_ptr(),
                wide(if tray { "--tray" } else { "" }).as_ptr(),
                null(),
                SW_SHOWNORMAL,
            );
            if rc as isize <= 32 {
                return Err("Для работы с системными файлами требуется подтверждение UAC.".into());
            }
            return Ok(None);
        }
        let event = CreateEventW(
            null(),
            0,
            0,
            wide(r"Local\NexaPCSuite.ShowWindow.1").as_ptr(),
        );
        if event.is_null() {
            return Err(std::io::Error::last_os_error().into());
        }
        let lock = CreateMutexW(null(), 0, wide(r"Local\NexaPCSuite.Singleton.1").as_ptr());
        let existing = GetLastError() == ERROR_ALREADY_EXISTS;
        if lock.is_null() {
            CloseHandle(event);
            return Err(std::io::Error::last_os_error().into());
        }
        let guard = Instance(lock, event);
        if existing {
            if !tray {
                SetEvent(event);
            }
            return Ok(None);
        }
        Ok(Some(guard))
    }
}
// Sample a tapered arc once; fade it before reaching the navigation edges.
fn rail_glow() -> Image {
    let (w, h) = (222, 768);
    let mut pixels = Vec::with_capacity(w * h * 4);
    for y in 0..h {
        let t = ((y as f32 / h as f32 - 0.045) / 0.54).clamp(0., 1.);
        let cx = 207. - 188. * t.powf(2.6);
        let gain = (std::f32::consts::PI * t).sin().powi(2);
        let normal = (1.0 + 1.18_f32.powi(2) * t.powf(3.2)).sqrt();
        for x in 0..w {
            let d = ((x as f32 - cx) / normal).powi(2);
            let edge = (x.min(w - 1 - x) as f32 / 32.0).min(1.0);
            let fade = edge * edge * (3.0 - 2.0 * edge);
            let alpha = (gain * fade * 37.0 * (-d / 1400.0).exp()).round() as u8;
            pixels.extend_from_slice(&[255, 255, 255, alpha]);
        }
    }
    rgba(&pixels, w as u32, h as u32)
}
fn icon_table() -> HashMap<&'static str, Image> {
    include_str!("../ui/icons.txt")
        .lines()
        .zip(include_bytes!("../ui/icons.bin").chunks_exact(48 * 48 * 4))
        .map(|(id, b)| (id, rgba(b, 48, 48)))
        .chain([("rail-glow", rail_glow())])
        .collect()
}
fn rgba(data: &[u8], w: u32, h: u32) -> Image {
    Image::from_rgba8(SharedPixelBuffer::<Rgba8Pixel>::clone_from_slice(
        data, w, h,
    ))
}
fn color(s: &str) -> Color {
    u32::from_str_radix(s.trim_start_matches('#'), 16)
        .map(|n| Color::from_argb_encoded(n | 0xff000000))
        .unwrap_or_default()
}
fn compact_name(s: &str) -> String {
    s.to_lowercase()
        .replace("гб", "gb")
        .chars()
        .filter(|c| c.is_alphanumeric())
        .collect()
}
fn setup_search(ui: &MainWindow) {
    let data: Value =
        serde_json::from_str(include_str!("../engine/catalog.json")).expect("catalog");
    let mut lists = HashMap::new();
    for key in ["gpu", "cpu"] {
        let rows = data[key]
            .as_array()
            .unwrap()
            .iter()
            .map(|r| {
                let label = string(&r[1]);
                (SharedString::from(label), compact_name(label))
            })
            .collect::<Vec<_>>();
        lists.insert(key, rows);
    }
    ui.on_lookup(move |kind, query| {
        let query = compact_name(&query);
        let found = lists[kind.as_str()]
            .iter()
            .filter(|(_, key)| key.contains(&query))
            .map(|(name, _)| name.clone())
            .collect::<Vec<_>>();
        Rc::new(VecModel::from(found)).into()
    });
}
fn string(v: &Value) -> &str {
    v.as_str().unwrap_or_default()
}
fn int(v: &Value) -> i32 {
    v.as_i64().unwrap_or_default() as i32
}
fn num(v: &Value) -> f32 {
    v.as_f64().unwrap_or_default() as f32
}
fn item(v: &Value, icons: &HashMap<&str, Image>) -> Item {
    let iw = int(&v["iw"]);
    let ih = int(&v["ih"]);
    let data = string(&v["pixels"]);
    let pic = if data.is_empty() {
        icons.get(string(&v["icon"])).cloned().unwrap_or_default()
    } else if let Ok(b) = base64::engine::general_purpose::STANDARD.decode(data) {
        if iw > 0 && ih > 0 && b.len() == 16 * iw as usize * ih as usize {
            rgba(&b, 2 * iw as u32, 2 * ih as u32)
        } else {
            Image::default()
        }
    } else {
        Image::default()
    };
    Item {
        uid: int(&v["id"]),
        kind: string(&v["kind"]).into(),
        left: int(&v["x"]),
        top: int(&v["y"]),
        w: int(&v["w"]),
        h: int(&v["h"]),
        text: string(&v["text"]).into(),
        hint: string(&v["hint"]).into(),
        size: int(&v["size"]),
        bold: v["bold"] == true,
        center: v["center"] == true,
        bg: color(string(&v["bg"])),
        ink: color(string(&v["ink"])),
        line: color(string(&v["line"])),
        radius: num(&v["radius"]),
        border: num(&v["border"]),
        pic,
        iw,
        ih,
        photo: !data.is_empty(),
        checked: v["checked"] == true,
        progress: num(&v["progress"]),
        fill: color(string(&v["fill"])),
        enabled: v["enabled"] == true,
        interactive: v["interactive"] == true,
        choices: Rc::new(VecModel::from(
            v["choices"]
                .as_array()
                .into_iter()
                .flatten()
                .map(|c| SharedString::from(string(c)))
                .collect::<Vec<_>>(),
        ))
        .into(),
    }
}
fn meters(v: &Value) -> slint::ModelRc<MeterData> {
    let mut rows = vec![];
    let en = v["english"] == true;
    let labels = if en {
        ["Free C:", "Free F:", "RAM", "CPU"]
    } else {
        ["Свободно C:", "Свободно F:", "ОЗУ", "ЦП"]
    };
    for (i, label) in labels.iter().enumerate() {
        let (s, level) = if v.is_null() {
            ("—".to_string(), 0.)
        } else if i < 2 {
            (
                if en {
                    string(&v["disks"][i][0]).replace(" ГБ", " GB")
                } else {
                    string(&v["disks"][i][0]).to_string()
                },
                num(&v["disks"][i][1]),
            )
        } else {
            let pct = num(&v[if i == 2 { "ram" } else { "cpu" }]);
            (format!("{pct:.0}%"), pct / 100.)
        };
        let own = &v["nexa"];
        let usage = match i {
            1 => own["io"].as_f64().map(|kb| {
                if kb >= 1024. {
                    format!("{:.1} МБ/с", kb / 1024.)
                } else {
                    format!("{kb:.0} КБ/с")
                }
            }),
            2 => own["ram"].as_f64().map(|mb| format!("{mb:.0} МБ")),
            3 => own["cpu"].as_f64().map(|p| format!("{p:.1}%")),
            _ => None,
        };
        rows.push(MeterData {
            usage: usage
                .map(|s| {
                    if en {
                        s.replace("МБ", "MB")
                            .replace("КБ", "KB")
                            .replace("/с", "/s")
                    } else {
                        s
                    }
                })
                .unwrap_or_else(|| "—".into())
                .into(),
            name: (*label).into(),
            value: s.into(),
            level,
        });
    }
    Rc::new(VecModel::from(rows)).into()
}
struct DesktopBanner {
    window: DesktopNotice,
    corner: (i32, i32),
    last_frame: Option<(i32, u8)>,
    timeout: slint::Timer,
}
impl DesktopBanner {
    fn new(icons: Rc<HashMap<&'static str, Image>>) -> Result<Self> {
        let window = DesktopNotice::new()?;
        window
            .global::<Theme>()
            .on_glyph(move |s| icons.get(s.as_str()).cloned().unwrap_or_default());
        let weak = window.as_weak();
        window.on_close_notice(move || {
            if let Some(w) = weak.upgrade() {
                w.set_shown(false);
            }
        });
        let _ = window.get_progress();
        Ok(Self {
            window,
            corner: (0, 0),
            last_frame: None,
            timeout: Default::default(),
        })
    }
    fn tick(&mut self) {
        let w = &self.window;
        if !w.window().is_visible() {
            return;
        }
        let progress = w.get_progress().clamp(0., 1.);
        if progress <= 0. && !w.get_shown() {
            let _ = w.hide();
            self.last_frame = None;
            return;
        }
        let scale = w.window().scale_factor();
        // Limit travel to the work area so a second monitor never gets a stray frame.
        let travel = if unsafe { GetSystemMetrics(SM_CMONITORS) } > 1 {
            20.
        } else {
            84.
        };
        let x = self.corner.0 - ((408. - (1. - progress) * travel) * scale).round() as i32;
        let alpha = (progress * 255.).round() as u8;
        if self.last_frame == Some((x, alpha)) {
            return;
        }
        let h = native_handle(w.window());
        if h.is_null() {
            return;
        }
        unsafe {
            SetWindowPos(
                h,
                HWND_TOPMOST,
                x,
                self.corner.1 - ((20. + w.get_logical_height()) * scale).round() as i32,
                0,
                0,
                SWP_NOACTIVATE | SWP_NOSIZE,
            );
            SetLayeredWindowAttributes(h, 0, alpha, LWA_ALPHA);
        }
        self.last_frame = Some((x, alpha));
    }
    fn display(&mut self, text: &str, failed: bool, dark: bool, motion: bool) {
        let w = &self.window;
        w.set_message(text.into());
        w.set_failed(failed);
        w.global::<Theme>().set_dark(dark);
        w.global::<Theme>().set_motion(motion);
        let configure = || unsafe {
            let h = native_handle(w.window());
            if h.is_null() {
                return;
            }
            let style = GetWindowLongW(h, GWL_EXSTYLE) as u32;
            SetWindowLongW(
                h,
                GWL_EXSTYLE,
                ((style | WS_EX_TOOLWINDOW | WS_EX_NOACTIVATE | WS_EX_LAYERED) & !WS_EX_APPWINDOW)
                    as i32,
            );
            let radius = 2u32;
            DwmSetWindowAttribute(h, 33, (&radius as *const u32).cast(), 4);
            if !w.window().is_visible() && motion {
                SetLayeredWindowAttributes(h, 0, 0, LWA_ALPHA);
            }
        };
        unsafe {
            let mut work: RECT = std::mem::zeroed();
            if SystemParametersInfoW(SPI_GETWORKAREA, 0, (&mut work as *mut RECT).cast(), 0) != 0 {
                self.corner = (work.right, work.bottom);
            } else {
                self.corner = (GetSystemMetrics(SM_CXSCREEN), GetSystemMetrics(SM_CYSCREEN));
            }
        }
        if !w.window().is_visible() {
            configure();
            let scale = w.window().scale_factor();
            w.window().set_position(slint::PhysicalPosition::new(
                self.corner.0 - (408. * scale) as i32,
                self.corner.1 - ((20. + w.get_logical_height()) * scale) as i32,
            ));
            if w.show().is_err() {
                return;
            }
            configure();
        }
        w.invoke_refresh_surface();
        w.window().request_redraw();
        let redraw = w.as_weak();
        slint::Timer::single_shot(Duration::from_millis(45), move || {
            if let Some(w) = redraw.upgrade().filter(|w| w.window().is_visible()) {
                w.invoke_refresh_surface();
                w.window().request_redraw();
            }
        });
        w.set_shown(true);
        self.last_frame = None;
        let weak = w.as_weak();
        self.timeout.start(
            slint::TimerMode::SingleShot,
            Duration::from_millis(if failed { 6100 } else { 3500 }),
            move || {
                if let Some(w) = weak.upgrade() {
                    w.set_shown(false);
                }
            },
        );
        self.tick();
    }
}
#[link(name = "winmm")]
unsafe extern "system" {
    fn PlaySoundW(data: *const u8, module: HMODULE, flags: u32) -> i32;
}
fn play_notice() {
    static SOUND: &[u8] = include_bytes!("../ui/notify.wav");
    // SND_MEMORY | SND_ASYNC | SND_NODEFAULT. The buffer lives for the whole process.
    unsafe {
        PlaySoundW(SOUND.as_ptr(), null_mut(), 4 | 1 | 2);
    }
}
fn show_tray(panel: &TrayPanel, x: i32, y: i32) -> Result<()> {
    use windows_sys::Win32::Graphics::Gdi::{
        GetMonitorInfoW, MONITOR_DEFAULTTONEAREST, MONITORINFO, MonitorFromPoint,
    };
    let window = panel.window();
    let mut monitor = MONITORINFO::default();
    monitor.cbSize = std::mem::size_of::<MONITORINFO>() as u32;
    unsafe {
        let screen = MonitorFromPoint(POINT { x, y }, MONITOR_DEFAULTTONEAREST);
        if GetMonitorInfoW(screen, &mut monitor) == 0 {
            return Err(std::io::Error::last_os_error().into());
        }
        let work = monitor.rcWork;
        let place = || {
            let scale = window.scale_factor();
            let w = (292. * scale).round() as i32;
            let h = (488. * scale).round() as i32;
            let left = (x - w + 16).min(work.right - w - 6).max(work.left + 6);
            let top = if y - h - 8 >= work.top {
                y - h - 8
            } else {
                y + 8
            };
            slint::PhysicalPosition::new(left, top.min(work.bottom - h - 6).max(work.top + 6))
        };
        window.set_position(place());
        panel.show()?;
        let handle = native_handle(window);
        if handle.is_null() {
            panel.hide()?;
            return Err("Tray window unavailable".into());
        }
        let style = GetWindowLongW(handle, GWL_EXSTYLE) as u32;
        let desired = (style | WS_EX_TOOLWINDOW) & !WS_EX_APPWINDOW;
        if desired != style {
            SetWindowLongW(handle, GWL_EXSTYLE, desired as i32);
        }
        let radius = 2u32;
        DwmSetWindowAttribute(handle, 33, (&radius as *const u32).cast(), 4);
        window.set_position(place());
        SetForegroundWindow(handle);
    }
    panel.invoke_prepare();
    window.request_redraw();
    let weak = panel.as_weak();
    slint::Timer::single_shot(Duration::from_millis(35), move || {
        if let Some(panel) = weak.upgrade().filter(|p| p.window().is_visible()) {
            panel.invoke_refresh_surface();
            panel.window().request_redraw();
        }
    });
    Ok(())
}

struct Renderer {
    panel: TrayPanel,
    opened_at: Option<Instant>,
    desktop: DesktopBanner,
    icons: Rc<HashMap<&'static str, Image>>,
    cells: Rc<VecModel<Item>>,
    previous: Vec<Value>,
    fade: slint::Timer,
}
impl Renderer {
    fn tick(&mut self) {
        self.desktop.tick();
        if let Some(start) = self.opened_at {
            let window = self.panel.window();
            if !window.is_visible() {
                self.opened_at = None;
            } else if start.elapsed() > Duration::from_millis(175)
                && unsafe { GetForegroundWindow() } != native_handle(window)
            {
                let _ = self.panel.hide();
                self.opened_at = None;
            }
        }
    }
    fn update(&mut self, ui: &MainWindow, mut v: Value, tx: &Tx) {
        if let Some(game) = v["detected_game"].as_str() {
            self.panel.set_detected_game(game.into());
            self.panel.set_effects(string(&v["effects"]).into());
            self.panel.set_enabled_boost(v["active"] == true);
        }
        if let Some(number) = v["update"].as_str() {
            ui.set_release_version(number.into());
            ui.set_release_notes(string(&v["notes"]).into());
            ui.set_download_progress(-1);
        }
        if let Some(percent) = v["download"].as_i64() {
            ui.set_download_progress(percent as i32);
        }
        if let Some(en) = v["english"].as_bool() {
            ui.global::<Theme>().set_english(en);
            self.desktop.window.global::<Theme>().set_english(en);
        }
        if let Some(uk) = v["ukrainian"].as_bool() {
            ui.global::<Theme>().set_ukrainian(uk);
            self.desktop.window.global::<Theme>().set_ukrainian(uk);
        }
        if let Some(enabled) = v["sound"].as_bool() {
            ui.set_sound(enabled);
        }
        if let Some(note) = v["notice"].as_str() {
            if ui.get_sound() {
                play_notice();
            }
            let failed = v["problem"] == true;
            if ui.window().is_visible() && unsafe { GetForegroundWindow() } == hwnd(ui) {
                self.desktop.window.set_shown(false);
                notice(ui, note, failed);
            } else {
                ui.set_alert_shown(false);
                self.desktop.display(
                    note,
                    failed,
                    ui.global::<Theme>().get_dark(),
                    ui.global::<Theme>().get_motion(),
                );
            }
        }
        if let Some(ev) = v["event"].as_str() {
            match ev {
                "tray-panel" => {
                    self.panel
                        .global::<Theme>()
                        .set_dark(ui.global::<Theme>().get_dark());
                    self.panel
                        .global::<Theme>()
                        .set_english(ui.global::<Theme>().get_english());
                    self.panel
                        .global::<Theme>()
                        .set_ukrainian(ui.global::<Theme>().get_ukrainian());
                    self.panel.set_boost(ui.get_boost());
                    self.panel.set_sound(ui.get_sound());
                    self.panel.set_recording(v["recording"] == true);
                    self.panel.set_enabled_boost(v["active"] == true);
                    if show_tray(&self.panel, int(&v["x"]), int(&v["y"])).is_ok() {
                        self.opened_at = Some(Instant::now());
                    } else {
                        let _ = tx.send(json!({"op":"open"}));
                    }
                }
                "show" => {
                    let _ = present(ui, tx);
                }
                "hide" => {
                    let _ = ui.hide();
                }
                "exit" => {
                    let _ = slint::quit_event_loop();
                }
                _ => {}
            }
        }
        if v.get("status").is_some() {
            ui.set_status(string(&v["status"]).into());
            ui.set_problem(v["problem"] == true);
            ui.set_automatic(v["auto"] == true);
            ui.set_busy(v["busy"] == true);
            ui.set_boost(string(&v["boost"]).into());
            self.panel.set_boost(ui.get_boost());
        }
        if v.get("disks").is_some() {
            ui.set_meters(meters(&v));
        }
        if v.get("page").is_some() {
            let cuts = v["cuts"]
                .as_array()
                .into_iter()
                .flatten()
                .map(int)
                .collect::<Vec<_>>();
            ui.set_cuts(Rc::new(VecModel::from(cuts)).into());
            // Cover before changing the page so clearing pending never exposes a stale frame.
            if v["transition"] == true && ui.global::<Theme>().get_motion() {
                ui.set_covered(true);
            }
            ui.set_page(int(&v["page"]));
            ui.set_help(v["help"] == true);
            ui.global::<Theme>().set_dark(v["dark"] == true);
            ui.set_location(string(&v["path"]).into());
            ui.set_total_height(int(&v["height"]));
            if let Value::Array(rows) = v["content"].take() {
                if v["transition"] == true {
                    self.cells.set_vec(
                        rows.iter()
                            .map(|r| item(r, &self.icons))
                            .collect::<Vec<_>>(),
                    );
                } else {
                    while self.cells.row_count() > rows.len() {
                        self.cells.remove(self.cells.row_count() - 1);
                    }
                    for (i, r) in rows.iter().enumerate() {
                        if i >= self.cells.row_count() {
                            self.cells.push(item(r, &self.icons));
                        } else if self.previous.get(i) != Some(r) {
                            self.cells.set_row_data(i, item(r, &self.icons));
                        }
                    }
                }
                self.previous = rows;
            }
            if v["reset"] == true {
                ui.invoke_reset();
            }
            if v["transition"] == true && ui.global::<Theme>().get_motion() {
                let w = ui.as_weak();
                self.fade.start(
                    slint::TimerMode::SingleShot,
                    Duration::from_millis(16),
                    move || {
                        if let Some(ui) = w.upgrade() {
                            ui.set_covered(false);
                        }
                    },
                );
            }
        }
    }
}

thread_local! {
    static NOTICE: slint::Timer = slint::Timer::default();
}
fn notice(ui: &MainWindow, text: &str, error: bool) {
    ui.set_alert_text(text.into());
    ui.set_alert_error(error);
    ui.set_alert_shown(true);
    let weak = ui.as_weak();
    NOTICE.with(|timer| {
        timer.start(
            slint::TimerMode::SingleShot,
            Duration::from_millis(if error { 6100 } else { 3000 }),
            move || {
                if let Some(u) = weak.upgrade() {
                    u.set_alert_shown(false);
                }
            },
        )
    });
}

fn snip(ui: &MainWindow) {
    ui.set_alert_shown(false);
    let result = unsafe {
        ShellExecuteW(
            null_mut(),
            wide("open").as_ptr(),
            wide("ms-screenclip:").as_ptr(),
            null(),
            null(),
            SW_SHOWNORMAL,
        )
    };
    if result as usize <= 32 {
        notice(ui, "Не удалось открыть «Ножницы» Windows", true);
    }
}
fn pressed(k: u16) -> bool {
    unsafe { GetAsyncKeyState(k as i32) < 0 }
}
fn print_screen(ui: &MainWindow, last: &mut Option<Instant>) {
    let h = hwnd(ui);
    if h.is_null()
        || unsafe { GetForegroundWindow() } != h
        || last.is_some_and(|t| t.elapsed() < Duration::from_millis(550))
    {
        return;
    }
    if [VK_SHIFT, VK_CONTROL, VK_LWIN, VK_RWIN, VK_MENU]
        .into_iter()
        .any(pressed)
    {
        return;
    }
    *last = Some(Instant::now());
    snip(ui);
}

fn snapshot(ui: &MainWindow, path: &Path) -> Result<()> {
    let pixels = ui.window().take_snapshot()?;
    let mut out = png::Encoder::new(fs::File::create(path)?, pixels.width(), pixels.height());
    out.set_color(png::ColorType::Rgba);
    out.set_depth(png::BitDepth::Eight);
    out.write_header()?.write_image_data(pixels.as_bytes())?;
    Ok(())
}
fn check_window(ui: &MainWindow, tx: Tx, folder: PathBuf, ready: Arc<AtomicBool>) {
    let weak = ui.as_weak();
    thread::spawn(move || {
        for _ in 0..600 {
            if ready.load(Ordering::Acquire) {
                break;
            }
            thread::sleep(Duration::from_millis(100));
        }
        for i in [-1, 0, 1, 2, 3, 4, 5, 6, -1] {
            if weak
                .upgrade_in_event_loop(move |ui| ui.invoke_select(i))
                .is_err()
            {
                return;
            }
            thread::sleep(Duration::from_millis(70));
            let trace = folder.join("check.log");
            let _ = weak.upgrade_in_event_loop(move |ui| {
                if let Ok(mut log) = fs::OpenOptions::new().append(true).open(trace) {
                    let _ = writeln!(
                        log,
                        "motion {i}: {:.1}, dim {:.2}",
                        ui.get_indicator_y(),
                        ui.get_dim()
                    );
                }
            });
            thread::sleep(Duration::from_millis(130));
            let trace = folder.join("check.log");
            let _ = weak.upgrade_in_event_loop(move |ui| {
                if let Ok(mut log) = fs::OpenOptions::new().append(true).open(trace) {
                    let _ = writeln!(
                        log,
                        "reveal {i}: {:.1}, dim {:.2}",
                        ui.get_indicator_y(),
                        ui.get_dim()
                    );
                }
            });
            thread::sleep(Duration::from_millis(460));
            let dir = folder.clone();
            let _ = weak.upgrade_in_event_loop(move |ui| {
                let path = dir.join(format!("screen-{i}.png"));
                let mut log = fs::OpenOptions::new()
                    .create(true)
                    .append(true)
                    .open(dir.join("check.log"))
                    .unwrap();
                let _ = writeln!(
                    log,
                    "{i} / {}: {} cells, {:?}, {}",
                    ui.get_page(),
                    ui.get_controls().row_count(),
                    snapshot(&ui, &path),
                    ui.get_status()
                );
            });
        }
        let _ = tx.send(json!({"op":"exit"}));
    });
}
fn run() -> Result<()> {
    let args: Vec<_> = env::args().collect();
    let flag = |name: &str| args.iter().any(|a| a == name);
    let tray = flag("--tray");
    let check = flag("--check");
    let test = flag("--test") || check;
    let path = env::current_exe()?;
    let dir = path.parent().unwrap().to_path_buf();
    let parent = dir.parent().unwrap_or(&dir);
    let root = if parent.join("start.bat").is_file() && parent.join("data").is_dir() {
        parent
    } else {
        dir.as_path()
    };
    let instance = if test {
        None
    } else {
        let Some(guard) = instance(&path, tray)? else {
            return Ok(());
        };
        Some(guard)
    };
    let runtime = tempfile::Builder::new().prefix(".nexa-").tempdir_in(&dir)?;
    let local = root.join(".venv/Scripts/python.exe");
    let portable = flag("--portable") || !local.is_file() || root == dir;
    let service = runtime.path().join("engine.pyz");
    fs::write(&service, include_bytes!("../engine.pyz"))?;
    // Keep glyphs on the physical pixel grid, including at fractional Windows DPI.
    if std::env::var_os("SLINT_BACKEND").is_none() {
        slint::BackendSelector::new()
            .backend_name("winit".into())
            .renderer_name("software".into())
            .select()?;
    }
    let ui = MainWindow::new()?;
    setup_search(&ui);
    let version = env!("CARGO_PKG_VERSION");
    ui.set_version(version.into());
    let icons = Rc::new(icon_table());
    let glyphs = icons.clone();
    ui.global::<Theme>()
        .on_glyph(move |s| glyphs.get(s.as_str()).cloned().unwrap_or_default());
    let mut enabled: i32 = 1;
    unsafe {
        SystemParametersInfoW(0x1042, 0, (&mut enabled as *mut i32).cast(), 0);
    }
    ui.global::<Theme>().set_motion(enabled != 0);
    ui.set_meters(meters(&Value::Null));
    let renderer = Rc::new(RefCell::new(Renderer {
        panel: TrayPanel::new()?,
        opened_at: None,
        desktop: DesktopBanner::new(icons.clone())?,
        icons,
        cells: Rc::new(VecModel::default()),
        previous: vec![],
        fade: Default::default(),
    }));
    ui.set_controls(renderer.borrow().cells.clone().into());
    let python = if portable {
        let packed = &include_bytes!("../runtime.tar.gz")[..];
        tar::Archive::new(flate2::read::GzDecoder::new(packed)).unpack(runtime.path())?;
        runtime.path().join("python.exe")
    } else {
        local
    };
    let mut cmd = Command::new(python);
    cmd.env("NEXA_VERSION", version)
        .env("NEXA_DATA_ROOT", root)
        .env("NEXA_BINARY", &path)
        .env("NEXA_WINDOW_PID", std::process::id().to_string());

    cmd.current_dir(root)
        .args(["-I", "-B", "-u", "-X", "utf8"])
        .arg(service);
    if test {
        cmd.arg("--test");
    } else if tray {
        cmd.arg("--tray");
    }
    let log = fs::OpenOptions::new()
        .append(true)
        .create(true)
        .open(dir.join(if test { "check.log" } else { "service.log" }))?;
    let mut child = cmd
        .creation_flags(CREATE_NO_WINDOW)
        .stdin(Stdio::piped())
        .stdout(Stdio::piped())
        .stderr(log)
        .spawn()?;
    let mut input = child.stdin.take().unwrap();
    let output = BufReader::new(child.stdout.take().unwrap());
    let (tx, rx) = mpsc::channel::<Value>();
    thread::spawn(move || {
        for msg in rx {
            if writeln!(input, "{msg}").is_err() {
                break;
            }
        }
    });
    if check && flag("--check-tray") {
        let panel = renderer.borrow().panel.as_weak();
        let log_path = dir.join("tray-check.log");
        thread::spawn(move || {
            for index in 0..3 {
                thread::sleep(Duration::from_millis(360));
                let _ = panel.upgrade_in_event_loop(move |p| {
                    p.set_boost("Off".into());
                    show_tray(&p, 500 + index * 80, 620).unwrap();
                });
                thread::sleep(Duration::from_millis(140));
                let path = log_path.clone();
                let _ = panel.upgrade_in_event_loop(move |p| {
                    use windows_sys::Win32::Graphics::Gdi::{GetDC, GetPixel, ReleaseDC};
                    let h = native_handle(p.window());
                    if h.is_null() {
                        return;
                    }
                    let scale = p.window().scale_factor();
                    unsafe {
                        let dc = GetDC(h);
                        let pixels = [(6, 25), (118, 10), (5, 200), (285, 380)].map(|(x, y)| {
                            GetPixel(dc, (x as f32 * scale) as i32, (y as f32 * scale) as i32)
                        });
                        ReleaseDC(h, dc);
                        let mut log = fs::OpenOptions::new()
                            .create(true)
                            .append(true)
                            .open(path)
                            .unwrap();
                        writeln!(log, "{index} {:?} {pixels:x?}", p.window().is_visible()).unwrap();
                    }
                    let _ = p.hide();
                });
            }
        });
    }
    let weak = ui.as_weak();
    let pipes = tx.clone();
    let updates = slint::Timer::default();
    let ready = Arc::new(AtomicBool::new(false));
    let running = ready.clone();
    let (push, pop) = mpsc::channel::<Value>();
    let reader = thread::spawn(move || {
        for line in output.lines().map_while(std::result::Result::ok) {
            if let Ok(v) = serde_json::from_str::<Value>(&line) {
                if push.send(v).is_err() {
                    break;
                }
            }
        }
    });
    {
        let r = renderer.borrow();
        let glyphs = r.icons.clone();
        let weak = r.panel.as_weak();
        let pipe = tx.clone();
        r.panel
            .global::<Theme>()
            .on_glyph(move |s| glyphs.get(s.as_str()).cloned().unwrap_or_default());
        r.panel.on_choose(move |action| {
            if let Some(panel) = weak.upgrade() {
                let _ = panel.hide();
            }
            if !action.is_empty() {
                let _ = pipe.send(json!({"op":"tray-action","value":action.as_str()}));
            }
        });
        r.panel
            .window()
            .on_close_requested(|| slint::CloseRequestResponse::HideWindow);
    }
    let mut last_print = None;
    let mut held = false;
    let event = instance.as_ref().map(|g| g.1);
    updates.start(slint::TimerMode::Repeated,Duration::from_millis(16),move||{
        if let Some(ui)=weak.upgrade(){
            renderer.borrow_mut().tick();
            if ui.window().is_visible() && ui.get_zoom()!=ui.window().is_maximized(){
                ui.set_zoom(ui.window().is_maximized());
            }
            if let Some(e)=event{if unsafe{WaitForSingleObject(e,0)}==WAIT_OBJECT_0 {let _=pipes.send(json!({"op":"open"}));}}
            if !test && ui.window().is_visible() {
                let down=pressed(VK_SNAPSHOT);
                if held && !down {print_screen(&ui,&mut last_print);}
                held=down;
            }
            for _ in 0..24{
                match pop.try_recv(){
                    Ok(v)=>{
                        let end=v["event"]=="exit";
                        if !test && v["event"]=="print" {print_screen(&ui,&mut last_print);}
                        if v.get("status").is_some(){running.store(true,Ordering::Release);}
                        renderer.borrow_mut().update(&ui,v,&pipes);
                        if end{return}
                    },
                    Err(mpsc::TryRecvError::Empty)=>break,
                    Err(_)=>{
                        if !test{error("Сервис NexaPC остановился. Проверьте NexaPC2\\service.log и data\\nexa2.log.")}
                        let _=slint::quit_event_loop();
                        break
                    }
                }
            }
        }
    });
    let sender = tx.clone();
    let view = ui.as_weak();

    let swap = slint::Timer::default();
    ui.on_route(move |op, id, value| {
        if op == "transition" {
            let pipe = sender.clone();
            swap.start(
                slint::TimerMode::SingleShot,
                Duration::from_millis(110),
                move || {
                    let _ = pipe.send(json!({"op":"page","id":id}));
                },
            );
            return;
        }
        if op == "page" {
            swap.stop();
        }
        if op == "screenshot" {
            if !test {
                if let Some(u) = view.upgrade() {
                    snip(&u);
                }
            }
            return;
        }
        let _ = sender.send(json!({"op":op.as_str(),"id":id,"value":value.as_str()}));
    });
    let resize = tx.clone();
    ui.on_resized(move |w, h| {
        if w > 0 && h > 0 {
            let _ = resize.send(json!({"op":"resize","width":w,"height":h}));
        }
    });
    let weak = ui.as_weak();
    let close_notice = ui.as_weak();
    ui.on_dismiss(move || {
        if let Some(u) = close_notice.upgrade() {
            u.set_alert_shown(false);
        }
    });
    let mut origin = None;
    ui.on_chrome(move |action| {
        if let Some(u) = weak.upgrade() {
            match action.as_str() {
                "min" => u.window().set_minimized(true),
                "max" => {
                    let z = !u.window().is_maximized();
                    u.window().set_maximized(z);
                    u.set_zoom(z);
                }
                "grab" => {
                    let mut p = POINT::default();
                    if unsafe { GetCursorPos(&mut p) } != 0 {
                        let pos = u.window().position();
                        origin = Some((p.x, p.y, pos.x, pos.y));
                    }
                }
                "release" => origin = None,
                "drag" => {
                    if let Some((x, y, wx, wy)) = origin {
                        let mut p = POINT::default();
                        if pressed(VK_LBUTTON)
                            && unsafe { GetCursorPos(&mut p) } != 0
                            && ((p.x - x).abs() > 2 || (p.y - y).abs() > 2)
                        {
                            if u.window().is_maximized() {
                                u.window().set_maximized(false);
                                u.set_zoom(false);
                                let left = p.x - u.window().size().width as i32 / 2;
                                origin = Some((p.x, p.y, left, p.y - 25));
                                u.window()
                                    .set_position(slint::PhysicalPosition::new(left, p.y - 25));
                            } else {
                                u.window().set_position(slint::PhysicalPosition::new(
                                    wx + p.x - x,
                                    wy + p.y - y,
                                ));
                            }
                        }
                    }
                }
                _ => {}
            }
        }
    });
    let close = tx.clone();
    ui.window().on_close_requested(move || {
        let _ = close.send(json!({"op":"hide"}));
        slint::CloseRequestResponse::KeepWindowShown
    });
    if !tray || test {
        present(&ui, &tx)?;
    }
    if check {
        check_window(&ui, tx.clone(), dir.clone(), ready);
    }
    slint::run_event_loop_until_quit()?;
    updates.stop();
    let _ = tx.send(json!({"op":"exit"}));
    let _ = reader.join();
    let exit = child.wait()?;
    if !exit.success() {
        std::process::exit(1);
    }
    Ok(())
}
#[cfg(test)]
mod tests;

fn main() {
    if let Err(e) = run() {
        error(&e.to_string());
        std::process::exit(1);
    }
}
