fn main() {
    // Empreinte de build injectée par scripts/build_native.sh (src/update.rs) : recompiler quand elle change.
    println!("cargo:rerun-if-env-changed=NOVA_STUDIO_BUILD");
    println!("cargo:rerun-if-env-changed=NOVA_STUDIO_VERSION_CODE");
    tauri_build::build()
}
