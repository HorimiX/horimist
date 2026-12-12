fn main() {
    #[allow(unused_mut)]
    let mut windows = tauri_build::WindowsAttributes::new();
    // The resource compiler cannot read a path with an apostrophe: tauri-winres writes it escaped as \', which RC.EXE
    // takes literally, and it expands 8.3 short names first. A checkout under "Hori's recomp" has one, so the icon
    // goes in from a copy in the temp folder.
    #[cfg(windows)]
    {
        let icon = std::path::Path::new(env!("CARGO_MANIFEST_DIR")).join("icons").join("icon.ico");
        println!("cargo:rerun-if-changed=icons/icon.ico");
        if icon.to_string_lossy().contains('\'') {
            let copy = std::env::temp_dir().join("horimist-build-icon.ico");
            if !copy.to_string_lossy().contains('\'') && std::fs::copy(&icon, &copy).is_ok() {
                windows = windows.window_icon_path(copy);
            }
        }
    }
    tauri_build::try_build(tauri_build::Attributes::new().windows_attributes(windows)).expect("tauri build");
}
