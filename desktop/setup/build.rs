fn main() {
    // Share the updater public key with the main app so both trust the same signer.
    let conf_path = "../src-tauri/tauri.conf.json";
    println!("cargo:rerun-if-changed={conf_path}");
    println!("cargo:rerun-if-changed=ui");
    let raw = std::fs::read_to_string(conf_path).expect("read desktop/src-tauri/tauri.conf.json");
    let conf: serde_json::Value = serde_json::from_str(&raw).expect("parse tauri.conf.json");
    let pubkey = conf["plugins"]["updater"]["pubkey"]
        .as_str()
        .expect("plugins.updater.pubkey in tauri.conf.json");
    println!("cargo:rustc-env=AIDEN_UPDATER_PUBKEY={pubkey}");
    tauri_build::build()
}
