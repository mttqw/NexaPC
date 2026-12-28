use std::{env, path::PathBuf, process::Command};
fn main() {
    let out = PathBuf::from(env::var_os("OUT_DIR").unwrap());
    println!("cargo:rerun-if-changed=ui/city.png");
    println!("cargo:rerun-if-changed=ui/NexaPC.ico");
    println!("cargo:rerun-if-changed=ui/app.slint");
    let src = image::open("ui/city.png").unwrap().into_luma8();
    let mono = image::imageops::resize(&src, 1920, 1080, image::imageops::FilterType::Lanczos3);
    mono.save("ui/mono.png").unwrap();
    std::fs::write(out.join("app.rc"), "1 ICON \"ui/NexaPC.ico\"\n").unwrap();
    let obj = out.join("app.o");
    let rc = Command::new(env::var_os("WINDRES").unwrap_or_else(|| "windres".into()))
        .arg(out.join("app.rc"))
        .args(["-O", "coff", "-o"])
        .arg(&obj)
        .status()
        .unwrap();
    assert!(rc.success());
    println!("cargo:rustc-link-arg={}", obj.display());
    slint_build::compile("ui/app.slint").unwrap();
}
