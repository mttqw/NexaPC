use super::*;
use slint::platform::{
    Platform, PointerEventButton, WindowAdapter, WindowEvent,
    software_renderer::{MinimalSoftwareWindow, RepaintBufferType},
};
use slint::{LogicalPosition, PhysicalSize, Rgb8Pixel};
use std::cell::Cell;

#[test]
fn sidebar_usage() {
    let rows = meters(&json!({"nexa":{"io":2048,"ram":123.4,"cpu":2.45}}));
    assert_eq!(rows.row_data(1).unwrap().usage, "2.0 МБ/с");
    assert_eq!(rows.row_data(2).unwrap().usage, "123 МБ");
    assert_eq!(rows.row_data(3).unwrap().usage, "2.5%");
}

struct Offscreen(Rc<MinimalSoftwareWindow>, Rc<Cell<u64>>);
impl Platform for Offscreen {
    fn create_window_adapter(
        &self,
    ) -> std::result::Result<Rc<dyn WindowAdapter>, slint::PlatformError> {
        Ok(self.0.clone())
    }
    fn duration_since_start(&self) -> Duration {
        Duration::from_millis(self.1.get())
    }
}

#[test]
fn title_drag_and_reveal() {
    let window = MinimalSoftwareWindow::new(RepaintBufferType::NewBuffer);
    let clock = Rc::new(Cell::new(1));
    slint::platform::set_platform(Box::new(Offscreen(window.clone(), clock.clone()))).unwrap();
    let ui = MainWindow::new().unwrap();
    setup_search(&ui);
    assert_eq!(ui.invoke_lookup("gpu".into(), "".into()).row_count(), 3492);
    assert_eq!(ui.invoke_lookup("cpu".into(), "".into()).row_count(), 5545);
    assert!(
        ui.invoke_lookup("cpu".into(), "i5 12400f".into())
            .row_count()
            > 0
    );
    assert!(
        ui.invoke_lookup("gpu".into(), "3050 6 гб".into())
            .row_count()
            > 0
    );
    let icons = icon_table();
    ui.global::<Theme>()
        .on_glyph(move |s| icons.get(s.as_str()).cloned().unwrap_or_default());
    let version = env!("CARGO_PKG_VERSION");
    ui.set_version(version.into());
    ui.set_meters(meters(&json!({"disks":[["52.4 ГБ",0.43],["218.3 ГБ",0.27]],"ram":61,"cpu":24,"nexa":{"io":4,"ram":112,"cpu":0.4}})));
    let english = std::env::var_os("NEXA_EN_PREVIEW").is_some();
    ui.global::<Theme>()
        .set_ukrainian(std::env::var_os("NEXA_UK_PREVIEW").is_some());
    if english {
        ui.global::<Theme>().set_english(true);
        ui.set_meters(meters(&json!({"english":true,"disks":[["52.4 GB",0.43],["218.3 GB",0.27]],"ram":61,"cpu":24,"nexa":{"io":4,"ram":112,"cpu":0.4}})));
        ui.set_status("Ready".into());
        ui.set_boost("Off".into());
    } else {
        ui.set_status("Готово к работе".into());
        ui.set_boost("Выкл".into());
    }
    let events = Rc::new(RefCell::new(Vec::new()));
    let out = events.clone();
    ui.on_chrome(move |s| out.borrow_mut().push(s.to_string()));
    window.set_size(PhysicalSize::new(1150, 798));
    ui.show().unwrap();
    let frame = |ms: u64| {
        clock.set(ms);
        slint::platform::update_timers_and_animations();
        let size = ui.window().size();
        let mut pixels = vec![Rgb8Pixel::default(); (size.width * size.height) as usize];
        ui.window().request_redraw();
        window.draw_if_needed(|r| {
            r.render(&mut pixels, size.width as usize);
        });
        pixels
    };
    frame(10);
    ui.set_zoom(true);
    for height in [644, 728, 798, 864, 1040] {
        window.set_size(PhysicalSize::new(1150, height));
        frame(20);
        assert!(ui.get_nav_gap() >= 5.);
    }
    ui.window().dispatch_event(WindowEvent::PointerScrolled {
        position: LogicalPosition::new(110., 150.),
        delta_x: 0.,
        delta_y: -120.,
    });
    frame(310);
    assert_eq!(ui.get_nav_progress(), 0.);
    ui.set_zoom(false);
    window.set_size(PhysicalSize::new(1150, 798));
    frame(510);
    let wheel = |delta_y| {
        ui.window().dispatch_event(WindowEvent::PointerScrolled {
            position: LogicalPosition::new(110., 150.),
            delta_x: 0.,
            delta_y,
        })
    };
    assert_eq!(ui.get_nav_progress(), 0.);
    wheel(-120.);
    frame(511);
    frame(570);
    assert!((0.01..0.99).contains(&ui.get_nav_progress()));
    let lower = frame(730);
    assert_eq!(ui.get_nav_progress(), 1.);
    wheel(120.);
    frame(731);
    frame(950);
    assert_eq!(ui.get_nav_progress(), 0.);
    assert_eq!(ui.get_page(), -1);
    let button = PointerEventButton::Left;
    let position = LogicalPosition::new(370., 30.);
    ui.window()
        .dispatch_event(WindowEvent::PointerPressed { position, button });
    let position = LogicalPosition::new(420., 40.);
    ui.window()
        .dispatch_event(WindowEvent::PointerMoved { position });
    ui.window()
        .dispatch_event(WindowEvent::PointerReleased { position, button });
    let e = events.borrow();
    assert!(
        e.iter().any(|k| k == "grab")
            && e.iter().any(|k| k == "drag")
            && e.iter().any(|k| k == "release"),
        "{:?}",
        e
    );
    ui.set_cuts(Rc::new(VecModel::from(vec![184, 434])).into());
    ui.set_covered(true);
    frame(951);
    frame(1080);
    ui.set_covered(false);
    frame(1090);
    let mid = frame(1274);
    let end = frame(1550);
    let energy = |p: &[Rgb8Pixel], start: usize| {
        p[start * 1150..(start + 70) * 1150]
            .iter()
            .map(|v| v.r as u64)
            .sum::<u64>()
    };
    assert!(energy(&mid, 575) < energy(&end, 575));
    assert_eq!(energy(&mid, 110), energy(&end, 110));
    ui.set_release_version("0.6.4".into());
    ui.set_release_notes(if english {
        "Updated game profiles\nImproved sidebar layout".into()
    } else {
        "Обновлены профили игр\nУлучшено боковое меню".into()
    });
    let update_preview = frame(1551);
    ui.set_release_version("".into());
    notice(
        &ui,
        if english {
            "Boost enabled"
        } else {
            "Ускорение включено"
        },
        false,
    );
    assert!(ui.get_alert_shown());
    frame(1560);
    frame(1630);
    assert!((0.01..0.99).contains(&ui.get_notice_progress()));
    let notification = frame(1890);
    assert_eq!(ui.get_notice_progress(), 1.);
    if let Some(folder) = std::env::var_os("NEXA_TEST_PREVIEW") {
        let export = |file: &str, pixels: &[Rgb8Pixel]| {
            let rgb: Vec<u8> = pixels.iter().flat_map(|p| [p.r, p.g, p.b]).collect();
            let mut output = png::Encoder::new(
                fs::File::create(Path::new(&folder).join(file)).unwrap(),
                ui.window().size().width,
                ui.window().size().height,
            );
            output.set_color(png::ColorType::Rgb);
            output.set_depth(png::BitDepth::Eight);
            output
                .write_header()
                .unwrap()
                .write_image_data(&rgb)
                .unwrap();
        };
        assert!(
            end[18 * 1150..44 * 1150]
                .chunks_exact(1150)
                .any(|row| row[920..953].iter().any(|p| p.r > 180))
        );
        export("NexaPC.png", &end);
        export("update.png", &update_preview);
        ui.set_zoom(true);
        ui.set_alert_shown(false);
        window.set_size(PhysicalSize::new(1366, 728));
        export("maximized.png", &frame(1891));
        assert!(ui.get_nav_gap() >= 5.);
        ui.set_zoom(false);
        ui.set_alert_shown(true);
        window.set_size(PhysicalSize::new(1150, 798));
        export("lower.png", &lower);
        export("notice.png", &notification);
        window.set_size(PhysicalSize::new(1000, 644));
        ui.global::<Theme>().set_dark(false);
        ui.set_sound(false);
        export("compact.png", &frame(1900));
        ui.global::<Theme>().set_dark(true);
        window.set_size(PhysicalSize::new(1150, 798));
        ui.set_alert_shown(false);
        let first = if Path::new(&folder).join("section4.json").exists() {
            4
        } else {
            7
        };
        for (i, page) in [first, 10, 9, 12].into_iter().enumerate() {
            let path = Path::new(&folder).join(format!("section{page}.json"));
            if !path.exists() {
                continue;
            }
            let data: Value = serde_json::from_slice(&fs::read(path).unwrap()).unwrap();
            let glyphs = icon_table();
            let rows: Vec<_> = data["content"]
                .as_array()
                .unwrap()
                .iter()
                .map(|v| item(v, &glyphs))
                .collect();
            ui.set_controls(Rc::new(VecModel::from(rows)).into());
            ui.set_total_height(int(&data["height"]));
            if page == 9 {
                wheel(-120.);
            }
            ui.set_page(page);
            frame(1950 + i as u64 * 500);
            export(&format!("section{page}.png"), &frame(2250 + i as u64 * 500));
            if page == 9 {
                let selected = Rc::new(RefCell::new(String::new()));
                let last = selected.clone();
                ui.on_route(move |op, _, value| {
                    if op == "input" {
                        *last.borrow_mut() = value.to_string();
                    }
                });
                let position = LogicalPosition::new(405., 355.);
                ui.window()
                    .dispatch_event(WindowEvent::PointerPressed { position, button });
                ui.window()
                    .dispatch_event(WindowEvent::PointerReleased { position, button });
                frame(3251);
                export("catalog.png", &frame(3253));
                for c in "3050 6".chars() {
                    ui.window().dispatch_event(WindowEvent::KeyPressed {
                        text: c.to_string().into(),
                    });
                    ui.window().dispatch_event(WindowEvent::KeyReleased {
                        text: c.to_string().into(),
                    });
                }
                export("search.png", &frame(3270));
                ui.window().dispatch_event(WindowEvent::KeyPressed {
                    text: slint::platform::Key::Return.into(),
                });
                frame(3280);
                assert!(
                    selected.borrow().contains("3050"),
                    "got {:?}",
                    selected.borrow()
                );
            }
        }
        ui.set_page(-1);
        ui.set_controls(Default::default());
        ui.set_alert_shown(true);
        wheel(120.);
        frame(3800);
        frame(4100);
    }
    frame(4600);
    assert!(!ui.get_alert_shown());
    frame(4680);
    let exiting = ui.get_notice_progress();
    assert!((0.01..0.99).contains(&exiting), "{exiting}");
    notice(&ui, "Готово", false);
    frame(4681);
    assert!((ui.get_notice_progress() - exiting).abs() < 0.06);
    frame(4950);
    assert_eq!(ui.get_notice_progress(), 1.);
    ui.set_alert_shown(false);
    frame(4951);
    frame(5200);
    assert_eq!(ui.get_notice_progress(), 0.);
    ui.global::<Theme>().set_motion(false);
    ui.set_alert_shown(true);
    assert_eq!(ui.get_notice_progress(), 1.);
    ui.set_alert_shown(false);
    assert_eq!(ui.get_notice_progress(), 0.);
    ui.global::<Theme>().set_motion(true);
    frame(5300);

    // Changing the selected page must not change the footprint of the home label.
    for (i, scale) in [1.0f32, 1.25, 1.5].into_iter().enumerate() {
        let px = |n: f32| (n * scale).round() as usize;
        let width = px(1150.);
        ui.window().dispatch_event(WindowEvent::ScaleFactorChanged {
            scale_factor: scale,
        });
        window.set_size(PhysicalSize::new(width as u32, px(798.) as u32));
        let start = 5500 + 2000 * i as u64;
        ui.set_page(-1);
        frame(start);
        let home = frame(start + 400);
        ui.set_page(7);
        frame(start + 410);
        let rust = frame(start + 850);
        let footprint = |buf: &[Rgb8Pixel], active: bool| {
            let mut dots = Vec::new();
            for y in px(72.)..px(92.) {
                for x in px(56.)..px(172.) {
                    let r = buf[y * width + x].r;
                    if if active { r < 133 } else { r > 83 } {
                        dots.push((x, y));
                    }
                }
            }
            assert!(dots.len() > 60);
            dots
        };
        let dark = footprint(&home, true);
        let light = footprint(&rust, false);
        let common = dark.iter().filter(|p| light.contains(p)).count();
        assert!(
            common * 100 >= 95 * dark.len().max(light.len()),
            "DPI {scale}: {common} shared / {} / {}",
            dark.len(),
            light.len()
        );

        ui.set_total_height(2048);
        ui.invoke_reset();
        frame(start + 900);
        frame(start + 930);
        ui.window().dispatch_event(WindowEvent::PointerScrolled {
            position: LogicalPosition::new(550., 360.),
            delta_x: 0.,
            delta_y: -97.,
        });
        frame(start + 940);
        frame(start + 980);
        let mid = ui.get_scroll_offset();
        assert!(mid < 0. && mid > -97., "mid scroll {mid}");
        assert!((mid * scale - (mid * scale).round()).abs() < 0.001);
        frame(start + 1100);
        assert!((ui.get_scroll_offset() + 97.).abs() < 0.6);
        ui.invoke_reset();
        frame(start + 1101);
        assert_eq!(ui.get_scroll_offset(), 0.);
    }
}

#[test]
fn tray_mouse_action() {
    let window = MinimalSoftwareWindow::new(RepaintBufferType::NewBuffer);
    slint::platform::set_platform(Box::new(Offscreen(window.clone(), Rc::new(Cell::new(1)))))
        .unwrap();
    let panel = TrayPanel::new().unwrap();
    let icons = icon_table();
    panel
        .global::<Theme>()
        .on_glyph(move |s| icons.get(s.as_str()).cloned().unwrap_or_default());
    let action = Rc::new(RefCell::new(String::new()));
    let clicked = action.clone();
    panel.on_choose(move |name| *clicked.borrow_mut() = name.to_string());
    let english = std::env::var_os("NEXA_EN_PREVIEW").is_some();
    panel.global::<Theme>().set_english(english);
    panel.set_enabled_boost(true);
    panel.set_boost(if english { "On" } else { "Вкл" }.into());
    panel.set_detected_game("Counter-Strike 2".into());
    panel.set_effects(if english { "CPU ↑  ·  GPU ↑  ·  Quiet match" } else { "CPU ↑  ·  GPU ↑  ·  Тихий матч" }.into());
    panel.set_sound(true);
    window.set_size(PhysicalSize::new(292, 488));
    panel.show().unwrap();
    panel.invoke_prepare();
    let mut pixels = vec![Rgb8Pixel::default(); 292 * 488];
    window.draw_if_needed(|r| {
        r.render(&mut pixels, 292);
    });
    if let Some(folder) = std::env::var_os("NEXA_TEST_PREVIEW") {
        let rgb: Vec<_> = pixels.iter().flat_map(|p| [p.r, p.g, p.b]).collect();
        let mut encoder = png::Encoder::new(
            fs::File::create(Path::new(&folder).join("tray.png")).unwrap(),
            292,
            488,
        );
        encoder.set_color(png::ColorType::Rgb);
        encoder.set_depth(png::BitDepth::Eight);
        encoder
            .write_header()
            .unwrap()
            .write_image_data(&rgb)
            .unwrap();
    }
    for (y, expected) in [
        (130., "open"),
        (165., "boost"),
        (235., "mouse"),
        (277., "clips"),
        (466., "exit"),
    ] {
        let position = LogicalPosition::new(125., y);
        let button = PointerEventButton::Left;
        panel
            .window()
            .dispatch_event(WindowEvent::PointerPressed { position, button });
        panel
            .window()
            .dispatch_event(WindowEvent::PointerReleased { position, button });
        assert_eq!(&*action.borrow(), expected);
    }
}
