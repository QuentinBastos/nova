use std::{env, path::PathBuf, process::Command};

fn main() {
    // Empreinte de build injectée par scripts/build_native.sh (src/update.rs) : recompiler quand elle change.
    println!("cargo:rerun-if-env-changed=NOVA_STUDIO_BUILD");
    println!("cargo:rerun-if-env-changed=NOVA_STUDIO_VERSION_CODE");
    println!("cargo:rustc-check-cfg=cfg(nova_listen)");
    if env::var("CARGO_CFG_TARGET_OS").is_ok_and(|os| os == "macos") {
        // Sans elle, l'appli marche quand même : la machine maison écrit le texte pendant qu'on dicte, comme avant.
        if let Err(why) = listen() {
            println!("cargo:warning=dictée de macOS absente de cette construction : {why}");
            // Fichier qui n'existe pas : nouvel essai à chaque construction (Xcode mis à jour entre-temps).
            println!(
                "cargo:rerun-if-changed={}/absente",
                env::var("OUT_DIR").unwrap_or_default()
            );
        }
    }
    tauri_build::build()
}

/// Compile src/listen.swift (reconnaissance vocale de macOS 26) en bibliothèque liée à l'appli. Il faut un Xcode qui la
/// connaît (26 et plus) ; l'appli construite s'ouvre dès macOS 13, où elle ne s'en sert pas.
fn listen() -> Result<(), String> {
    println!("cargo:rerun-if-changed=src/listen.swift");
    let arch = match env::var("CARGO_CFG_TARGET_ARCH").as_deref() {
        Ok("aarch64") => "arm64",
        Ok("x86_64") => "x86_64",
        other => return Err(format!("architecture {other:?}")),
    };
    let target = format!("{arch}-apple-macosx13.0");
    let out = PathBuf::from(env::var("OUT_DIR").map_err(|e| e.to_string())?);
    let swiftc = |args: &[&str]| {
        let done = Command::new("xcrun")
            .arg("swiftc")
            .args(args)
            .output()
            .map_err(|e| format!("swiftc introuvable ({e})"))?;
        if done.status.success() {
            return Ok(String::from_utf8_lossy(&done.stdout).into_owned());
        }
        let said = String::from_utf8_lossy(&done.stderr);
        let first = said.lines().find(|l| l.contains("error")).unwrap_or("swiftc a échoué");
        Err(first.to_string())
    };
    let library = out.join("libnova_listen.a");
    swiftc(&[
        "-parse-as-library",
        "-emit-library",
        "-static",
        "-O",
        "-module-name",
        "NovaListen",
        "-target",
        &target,
        "-o",
        &library.to_string_lossy(),
        "src/listen.swift",
    ])?;
    // Bibliothèques de Swift que le code compilé demande : celles de macOS, et celles de compatibilité de Xcode.
    let info = swiftc(&["-print-target-info", "-target", &target])?;
    let info: serde_json::Value = serde_json::from_str(&info).map_err(|e| e.to_string())?;
    for path in info["paths"]["runtimeLibraryPaths"].as_array().into_iter().flatten() {
        println!("cargo:rustc-link-search=native={}", path.as_str().unwrap_or_default());
    }
    println!("cargo:rustc-link-search=native={}", out.display());
    println!("cargo:rustc-link-lib=static=nova_listen");
    // Construite pour un macOS plus ancien (cargo seul, sans tauri build), l'appli cherche là la bibliothèque de Swift.
    println!("cargo:rustc-link-arg=-Wl,-rpath,/usr/lib/swift");
    println!("cargo:rustc-cfg=nova_listen");
    Ok(())
}
