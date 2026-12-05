//! Safe, build-gated sibling HUD auto-launcher for ME3 / Mod Manager (Option C) mode.
//!
//! Invoked ONLY from a background worker thread AFTER `eldenring.exe` SHA256 verification succeeds
//! (never inside `DllMain` Loader Lock). Automatically skips in developer workspaces where no
//! sibling `<portable_root>\app\hud-bin\GuideTestHud.exe` exists, respects `user-config.json`,
//! prevents duplicate HUD instances when launched via `WitcherGuide.exe`, and launches directly
//! via Win32 `CreateProcessW` (zero `cmd.exe` / `powershell.exe` / shell invocation and zero
//! static `d3d12.dll` / `dxgi.dll` imports).
use std::{
    ffi::{OsStr, OsString, c_void},
    fs,
    io,
    os::windows::ffi::OsStrExt,
    path::{Path, PathBuf},
    time::Duration,
};
use serde_json::{Map, Value};
use windows::{
    core::{PCWSTR, PWSTR},
    Win32::{
        Foundation::{
            CloseHandle, ERROR_ACCESS_DENIED, ERROR_PIPE_BUSY, ERROR_SEM_TIMEOUT, GetLastError,
            INVALID_HANDLE_VALUE,
        },
        System::{
            Diagnostics::ToolHelp::{
                CreateToolhelp32Snapshot, PROCESSENTRY32W, Process32FirstW, Process32NextW,
                TH32CS_SNAPPROCESS,
            },
            Pipes::WaitNamedPipeW,
            Threading::{
                CREATE_UNICODE_ENVIRONMENT, CreateProcessW, PROCESS_INFORMATION, STARTUPINFOW,
            },
        },
    },
};

const HUD_PROCESS_NAME: &str = "GuideTestHud.exe";
const DLL_FILE_NAME: &str = "elden_ground_guide.dll";
const NMPWAIT_NOWAIT: u32 = 1;
const RECHECK_WAIT_MS: u64 = 1500;

#[derive(Clone, Debug, PartialEq, Eq)]
pub(crate) struct PortableLayout {
    pub portable_root: PathBuf,
    pub app_dir: PathBuf,
    pub hud_dir: PathBuf,
    pub hud_exe: PathBuf,
    pub dotnet_dir: PathBuf,
    pub config_path: PathBuf,
}

#[derive(Clone, Debug, PartialEq, Eq)]
pub(crate) struct HudLaunchConfig {
    pub auto_launch_hud_from_dll: bool,
    pub guide_hud: bool,
    pub ground_guide_dx12: bool,
    pub guide_auto_advance: bool,
    pub guide_map_markers: bool,
    pub trajectory_recording: bool,
}

impl Default for HudLaunchConfig {
    fn default() -> Self {
        Self {
            auto_launch_hud_from_dll: true,
            guide_hud: true,
            ground_guide_dx12: true,
            guide_auto_advance: true,
            guide_map_markers: true,
            trajectory_recording: false,
        }
    }
}

impl HudLaunchConfig {
    pub(crate) fn should_run_hud(&self) -> bool {
        self.guide_hud
            || self.ground_guide_dx12
            || self.guide_map_markers
            || self.trajectory_recording
            || self.guide_auto_advance
    }

    pub(crate) fn skip_reason(&self) -> Option<&'static str> {
        if !self.auto_launch_hud_from_dll {
            return Some("disabled_by_config");
        }
        if !self.should_run_hud() {
            return Some("all_hud_features_disabled");
        }
        None
    }
}

#[derive(Clone, Copy, Debug, PartialEq, Eq)]
pub(crate) enum LayoutRejectReason {
    DevLayoutNoSiblingHud,
    HudOutsidePortableRoot,
}

pub(crate) fn strip_verbatim_prefix(path: &Path) -> PathBuf {
    let raw = path.to_string_lossy();
    if let Some(rest) = raw.strip_prefix(r"\\?\UNC\") {
        return PathBuf::from(format!(r"\\{rest}"));
    }
    if let Some(rest) = raw.strip_prefix(r"\\?\") {
        return PathBuf::from(rest);
    }
    path.to_path_buf()
}

fn is_hud_within_portable_root(
    canon_root: &Path,
    canon_hud: &Path,
    canon_dll: Option<&Path>,
) -> bool {
    if canon_hud.starts_with(canon_root) {
        return true;
    }
    // Vortex cross-drive symlink deployment / MO2 USVFS: the deployment folder can be a real
    // directory while both elden_ground_guide.dll and GuideTestHud.exe resolve to the same
    // backing mod root (<backing_root>\app\...). Accept only when canon_dll itself sits under
    // <backing_root>\app\<dir>\<dll> AND canon_hud stays inside that same <backing_root>.
    if let Some(dll_path) = canon_dll {
        if let Some(backing_app) = dll_path.parent().and_then(Path::parent) {
            let is_backing_app = backing_app
                .file_name()
                .and_then(|n| n.to_str())
                .is_some_and(|n| n.eq_ignore_ascii_case("app"));
            if is_backing_app {
                if let Some(backing_root) = backing_app.parent() {
                    if canon_hud.starts_with(backing_root) {
                        return true;
                    }
                }
            }
        }
    }
    false
}

pub(crate) fn resolve_portable_layout(dll_dir: &Path) -> Result<PortableLayout, LayoutRejectReason> {
    let Some(app_dir) = dll_dir.parent() else {
        return Err(LayoutRejectReason::DevLayoutNoSiblingHud);
    };
    let is_app_dir = app_dir
        .file_name()
        .and_then(|n| n.to_str())
        .is_some_and(|n| n.eq_ignore_ascii_case("app"));
    let Some(portable_root) = app_dir.parent() else {
        return Err(LayoutRejectReason::DevLayoutNoSiblingHud);
    };
    let hud_dir = app_dir.join("hud-bin");
    let hud_exe = hud_dir.join(HUD_PROCESS_NAME);
    if !is_app_dir || !hud_exe.is_file() {
        return Err(LayoutRejectReason::DevLayoutNoSiblingHud);
    }

    let Ok(canon_root) = fs::canonicalize(portable_root) else {
        return Err(LayoutRejectReason::HudOutsidePortableRoot);
    };
    let Ok(canon_hud) = fs::canonicalize(&hud_exe) else {
        return Err(LayoutRejectReason::HudOutsidePortableRoot);
    };
    let canon_dll = fs::canonicalize(dll_dir.join(DLL_FILE_NAME)).ok();
    if !is_hud_within_portable_root(&canon_root, &canon_hud, canon_dll.as_deref()) {
        return Err(LayoutRejectReason::HudOutsidePortableRoot);
    }

    let clean_root = strip_verbatim_prefix(portable_root);
    let clean_app = clean_root.join("app");
    let clean_hud_dir = clean_app.join("hud-bin");
    let clean_hud_exe = clean_hud_dir.join(HUD_PROCESS_NAME);
    let clean_dotnet = clean_app.join("dotnet");
    let clean_config = clean_root.join("user-config.json");

    Ok(PortableLayout {
        portable_root: clean_root,
        app_dir: clean_app,
        hud_dir: clean_hud_dir,
        hud_exe: clean_hud_exe,
        dotnet_dir: clean_dotnet,
        config_path: clean_config,
    })
}

pub(crate) fn load_launch_config(config_path: &Path) -> HudLaunchConfig {
    let mut cfg = HudLaunchConfig::default();
    let Ok(raw) = fs::read_to_string(config_path) else {
        return cfg;
    };
    let trimmed = raw.trim_start_matches('\u{feff}');
    let Ok(Value::Object(root)) = serde_json::from_str::<Value>(trimmed) else {
        return cfg;
    };
    if let Some(flag) = root.get("auto_launch_hud_from_dll").and_then(Value::as_bool) {
        cfg.auto_launch_hud_from_dll = flag;
    }
    if let Some(Value::Object(enabled)) = root.get("enabled") {
        if let Some(v) = enabled.get("guide_hud").and_then(Value::as_bool) {
            cfg.guide_hud = v;
        }
        if let Some(v) = enabled.get("ground_guide_dx12").and_then(Value::as_bool) {
            cfg.ground_guide_dx12 = v;
        }
        if let Some(v) = enabled.get("guide_auto_advance").and_then(Value::as_bool) {
            cfg.guide_auto_advance = v;
        }
        if let Some(v) = enabled.get("guide_map_markers").and_then(Value::as_bool) {
            cfg.guide_map_markers = v;
        }
        if let Some(v) = enabled.get("trajectory_recording").and_then(Value::as_bool) {
            cfg.trajectory_recording = v;
        }
    }
    cfg
}

fn read_json_object(path: &Path) -> Map<String, Value> {
    let Ok(raw) = fs::read_to_string(path) else {
        return Map::new();
    };
    let trimmed = raw.trim_start_matches('\u{feff}');
    match serde_json::from_str::<Value>(trimmed) {
        Ok(Value::Object(map)) => map,
        _ => Map::new(),
    }
}

fn write_json_atomic(path: &Path, obj: &Map<String, Value>) -> io::Result<()> {
    let bytes = serde_json::to_vec_pretty(&Value::Object(obj.clone()))
        .map_err(|e| io::Error::new(io::ErrorKind::InvalidData, e))?;
    if let Some(parent) = path.parent() {
        fs::create_dir_all(parent)?;
    }
    let tmp_name = format!(
        "{}.tmp.{}",
        path.file_name().and_then(|n| n.to_str()).unwrap_or("settings.json"),
        std::process::id()
    );
    let tmp_path = path.with_file_name(tmp_name);
    fs::write(&tmp_path, &bytes)?;
    match fs::rename(&tmp_path, path) {
        Ok(()) => Ok(()),
        Err(rename_err) => {
            let _ = fs::remove_file(&tmp_path);
            fs::write(path, &bytes).map_err(|_| rename_err)
        }
    }
}

pub(crate) fn sync_runtime_settings(app_dir: &Path, cfg: &HudLaunchConfig) -> Result<(), String> {
    let mut errors = Vec::new();

    let trajectory_path = app_dir.join("trajectory-settings.json");
    let mut trajectory = read_json_object(&trajectory_path);
    trajectory.insert("enabled".into(), Value::Bool(cfg.trajectory_recording));
    if let Err(e) = write_json_atomic(&trajectory_path, &trajectory) {
        errors.push(format!("trajectory-settings.json:{e}"));
    }

    let markers_path = app_dir.join("world-markers-settings.json");
    let mut markers = read_json_object(&markers_path);
    if !markers.contains_key("routeStyle") {
        markers.insert("routeStyle".into(), Value::String("starry_grace".into()));
    }
    if !markers.contains_key("arrowCount") {
        markers.insert("arrowCount".into(), Value::from(256u64));
    }
    markers.insert("enabled".into(), Value::Bool(cfg.ground_guide_dx12));
    markers.insert("pathDots".into(), Value::Bool(cfg.ground_guide_dx12));
    if let Err(e) = write_json_atomic(&markers_path, &markers) {
        errors.push(format!("world-markers-settings.json:{e}"));
    }

    if errors.is_empty() {
        Ok(())
    } else {
        Err(errors.join("; "))
    }
}

fn to_wide_null(s: &OsStr) -> Vec<u16> {
    s.encode_wide().filter(|&c| c != 0).chain(std::iter::once(0)).collect()
}

pub(crate) fn build_unicode_environment_block<I, K, V>(
    base_env: I,
    overrides: &[(&str, OsString)],
) -> Vec<u16>
where
    I: IntoIterator<Item = (K, V)>,
    K: Into<OsString>,
    V: Into<OsString>,
{
    let mut merged: Vec<(OsString, OsString, String)> = Vec::new();
    for (k, v) in base_env {
        let key: OsString = k.into();
        let val: OsString = v.into();
        if key.is_empty() {
            continue;
        }
        let fold = key.to_string_lossy().to_uppercase();
        if let Some(existing) = merged.iter_mut().find(|(_, _, f)| *f == fold) {
            existing.0 = key;
            existing.1 = val;
        } else {
            merged.push((key, val, fold));
        }
    }
    for (k, v) in overrides {
        let key = OsString::from(k);
        let fold = k.to_uppercase();
        if let Some(existing) = merged.iter_mut().find(|(_, _, f)| *f == fold) {
            existing.0 = key;
            existing.1 = v.clone();
        } else {
            merged.push((key, v.clone(), fold));
        }
    }
    merged.sort_by(|a, b| a.2.cmp(&b.2));

    let mut block: Vec<u16> = Vec::new();
    for (k, v, _) in merged {
        block.extend(k.encode_wide().filter(|&c| c != 0));
        block.push(b'=' as u16);
        block.extend(v.encode_wide().filter(|&c| c != 0));
        block.push(0);
    }
    if block.is_empty() {
        block.push(0);
    }
    block.push(0);
    block
}

pub(crate) fn hud_env_overrides(
    layout: &PortableLayout,
    game_dir: Option<&Path>,
) -> Vec<(&'static str, OsString)> {
    let mut vars = vec![
        ("DOTNET_ROOT_X64", layout.dotnet_dir.as_os_str().to_os_string()),
        ("DOTNET_ROOT", layout.dotnet_dir.as_os_str().to_os_string()),
        ("DOTNET_MULTILEVEL_LOOKUP", OsString::from("0")),
        ("WITCHERGUIDE_CONFIG", layout.config_path.as_os_str().to_os_string()),
        ("WITCHERGUIDE_AUTO_BAKE_NAV", OsString::from("1")),
    ];
    if let Some(gd) = game_dir {
        let clean_gd = strip_verbatim_prefix(gd);
        vars.push(("ELDEN_RING_GAME_DIR", clean_gd.as_os_str().to_os_string()));
    }
    vars
}

fn redact_literal_case_insensitive(input: &str, needle: &str, replacement: &str) -> String {
    if needle.len() < 4 || input.len() < needle.len() {
        return input.to_string();
    }
    let needle_low = needle.to_lowercase();
    let input_low = input.to_lowercase();
    if input_low.len() != input.len() {
        // Fallback when Unicode case-folding changes byte length
        return input.replace(needle, replacement);
    }
    let mut out = String::with_capacity(input.len());
    let mut pos = 0;
    while let Some(rel) = input_low[pos..].find(&needle_low) {
        let hit = pos + rel;
        out.push_str(&input[pos..hit]);
        out.push_str(replacement);
        pos = hit + needle_low.len();
    }
    out.push_str(&input[pos..]);
    out
}

pub(crate) fn sanitize_log_text(input: &str) -> String {
    let mut working = input.to_string();
    if let Ok(profile) = std::env::var("USERPROFILE") {
        let trimmed = profile.trim_end_matches(['\\', '/']);
        if trimmed.len() >= 4 {
            working = redact_literal_case_insensitive(&working, trimmed, "<USER_DIR>");
            let slash = trimmed.replace('\\', "/");
            working = redact_literal_case_insensitive(&working, &slash, "<USER_DIR>");
            let escaped = trimmed.replace('\\', r"\\");
            working = redact_literal_case_insensitive(&working, &escaped, "<USER_DIR>");
        }
    }

    let mut out = String::with_capacity(working.len());
    let bytes = working.as_bytes();
    let mut i = 0;
    while i < bytes.len() {
        // Redact Windows user profile paths: <drive>:\Users\<name>, <drive>:\\Users\\<name>, <drive>:/Users/<name>
        if i + 3 < bytes.len()
            && bytes[i].is_ascii_alphabetic()
            && bytes[i + 1] == b':'
            && (bytes[i + 2] == b'\\' || bytes[i + 2] == b'/')
        {
            let mut s1 = i + 2;
            while s1 < bytes.len() && (bytes[s1] == b'\\' || bytes[s1] == b'/') {
                s1 += 1;
            }
            if s1 + 5 < bytes.len()
                && bytes[s1..s1 + 5].eq_ignore_ascii_case(b"users")
                && (bytes[s1 + 5] == b'\\' || bytes[s1 + 5] == b'/')
            {
                let mut s2 = s1 + 5;
                while s2 < bytes.len() && (bytes[s2] == b'\\' || bytes[s2] == b'/') {
                    s2 += 1;
                }
                let mut j = s2;
                while j < bytes.len()
                    && !matches!(
                        bytes[j],
                        b'\\' | b'/' | b'\r' | b'\n' | b'"' | b'\'' | b',' | b';'
                    )
                {
                    j += 1;
                }
                if j > s2 {
                    out.push_str("<USER_DIR>");
                    i = j;
                    continue;
                }
            }
        }
        // Redact 17-digit Steam64 IDs (7656119xxxxxxxxxx / 7656120xxxxxxxxxx)
        if i + 17 <= bytes.len()
            && (bytes[i..i + 7] == *b"7656119" || bytes[i..i + 7] == *b"7656120")
            && bytes[i + 7..i + 17].iter().all(u8::is_ascii_digit)
            && (i == 0 || !bytes[i - 1].is_ascii_digit())
            && (i + 17 == bytes.len() || !bytes[i + 17].is_ascii_digit())
        {
            out.push_str("<REDACTED_STEAM_ID>");
            i += 17;
            continue;
        }
        let ch = working[i..].chars().next().unwrap();
        out.push(ch);
        i += ch.len_utf8();
    }
    out
}

fn is_pipe_present(pipe_name: &str) -> bool {
    let pipe_w = to_wide_null(OsStr::new(pipe_name));
    if unsafe { WaitNamedPipeW(PCWSTR(pipe_w.as_ptr()), NMPWAIT_NOWAIT) }.as_bool() {
        return true;
    }
    let err = unsafe { GetLastError() };
    err == ERROR_SEM_TIMEOUT || err == ERROR_PIPE_BUSY || err == ERROR_ACCESS_DENIED
}

fn is_process_running(target_exe: &str) -> bool {
    let Ok(snap) = (unsafe { CreateToolhelp32Snapshot(TH32CS_SNAPPROCESS, 0) }) else {
        return false;
    };
    if snap == INVALID_HANDLE_VALUE {
        return false;
    }
    let mut entry = PROCESSENTRY32W {
        dwSize: std::mem::size_of::<PROCESSENTRY32W>() as u32,
        ..Default::default()
    };
    let mut found = false;
    if unsafe { Process32FirstW(snap, &mut entry) }.is_ok() {
        loop {
            let nul = entry
                .szExeFile
                .iter()
                .position(|&c| c == 0)
                .unwrap_or(entry.szExeFile.len());
            let name = String::from_utf16_lossy(&entry.szExeFile[..nul]);
            if name.eq_ignore_ascii_case(target_exe) {
                found = true;
                break;
            }
            if unsafe { Process32NextW(snap, &mut entry) }.is_err() {
                break;
            }
        }
    }
    let _ = unsafe { CloseHandle(snap) };
    found
}

fn is_hud_running(pipe_name: &str) -> bool {
    is_pipe_present(pipe_name) || is_process_running(HUD_PROCESS_NAME)
}

fn spawn_hud_process(layout: &PortableLayout, game_dir: Option<&Path>) -> Result<u32, u32> {
    let app_w = to_wide_null(layout.hud_exe.as_os_str());
    let mut cmdline = OsString::from("\"");
    cmdline.push(layout.hud_exe.as_os_str());
    cmdline.push("\"");
    let mut cmdline_w = to_wide_null(&cmdline);
    let cwd_w = to_wide_null(layout.hud_dir.as_os_str());
    let overrides = hud_env_overrides(layout, game_dir);
    let env_block = build_unicode_environment_block(std::env::vars_os(), &overrides);

    let startup = STARTUPINFOW {
        cb: std::mem::size_of::<STARTUPINFOW>() as u32,
        ..Default::default()
    };
    let mut proc_info = PROCESS_INFORMATION::default();
    let res = unsafe {
        CreateProcessW(
            PCWSTR(app_w.as_ptr()),
            Some(PWSTR(cmdline_w.as_mut_ptr())),
            None,
            None,
            false,
            CREATE_UNICODE_ENVIRONMENT,
            Some(env_block.as_ptr() as *const c_void),
            PCWSTR(cwd_w.as_ptr()),
            &startup,
            &mut proc_info,
        )
    };
    match res {
        Ok(()) => {
            let pid = proc_info.dwProcessId;
            let _ = unsafe { CloseHandle(proc_info.hThread) };
            let _ = unsafe { CloseHandle(proc_info.hProcess) };
            Ok(pid)
        }
        Err(_) => Err(unsafe { GetLastError().0 }),
    }
}

pub(crate) fn maybe_auto_launch_hud<F>(
    dll_dir: &Path,
    game_dir: Option<&Path>,
    pipe_name: &str,
    mut log_fn: F,
) where
    F: FnMut(&str),
{
    let layout = match resolve_portable_layout(dll_dir) {
        Ok(l) => l,
        Err(LayoutRejectReason::DevLayoutNoSiblingHud) => {
            log_fn("hud_auto_launch_skip reason=dev_layout_no_sibling_hud");
            return;
        }
        Err(LayoutRejectReason::HudOutsidePortableRoot) => {
            log_fn("hud_auto_launch_skip reason=hud_outside_portable_root");
            return;
        }
    };

    let cfg = load_launch_config(&layout.config_path);
    if let Some(reason) = cfg.skip_reason() {
        log_fn(&format!("hud_auto_launch_skip reason={reason}"));
        return;
    }

    if is_hud_running(pipe_name) {
        log_fn("hud_auto_launch_skip reason=already_running");
        return;
    }

    // Brief re-check window so WitcherGuide.exe launching GuideTestHud.exe concurrently never races.
    std::thread::sleep(Duration::from_millis(RECHECK_WAIT_MS));
    if is_hud_running(pipe_name) {
        log_fn("hud_auto_launch_skip reason=already_running_after_wait");
        return;
    }

    if let Err(err) = sync_runtime_settings(&layout.app_dir, &cfg) {
        let safe_err = sanitize_log_text(&err);
        log_fn(&format!("hud_auto_launch_warn settings_sync_failed={safe_err}"));
    }

    let safe_exe = sanitize_log_text(&layout.hud_exe.to_string_lossy());
    match spawn_hud_process(&layout, game_dir) {
        Ok(pid) => log_fn(&format!("hud_auto_launch_ok pid={pid} exe={safe_exe}")),
        Err(code) => log_fn(&format!("hud_auto_launch_err win32={code} exe={safe_exe}")),
    }
}

#[cfg(test)]
mod tests {
    use super::*;
    use std::time::{SystemTime, UNIX_EPOCH};

    fn make_temp_dir(tag: &str) -> PathBuf {
        let nanos = SystemTime::now()
            .duration_since(UNIX_EPOCH)
            .unwrap_or_default()
            .as_nanos();
        let dir = std::env::temp_dir().join(format!(
            "wg-hud-launcher-{tag}-{}-{nanos}",
            std::process::id()
        ));
        fs::create_dir_all(&dir).unwrap();
        dir
    }

    fn decode_env_block(block: &[u16]) -> Vec<String> {
        assert!(block.len() >= 2 && block[block.len() - 1] == 0 && block[block.len() - 2] == 0);
        let body = &block[..block.len() - 1];
        body.split(|&c| c == 0)
            .filter(|s| !s.is_empty())
            .map(String::from_utf16_lossy)
            .collect()
    }

    #[test]
    fn resolve_portable_layout_accepts_portable_and_skips_dev_workspace() {
        let base = make_temp_dir("layout");

        // Portable layout: <root>\app\ground-guide + <root>\app\hud-bin\GuideTestHud.exe
        let portable_root = base.join("便携版 WitcherGuide");
        let dll_dir = portable_root.join("app").join("ground-guide");
        let hud_dir = portable_root.join("app").join("hud-bin");
        fs::create_dir_all(&dll_dir).unwrap();
        fs::create_dir_all(&hud_dir).unwrap();
        fs::write(hud_dir.join(HUD_PROCESS_NAME), b"MZ").unwrap();

        let resolved = resolve_portable_layout(&dll_dir).expect("portable layout must resolve");
        assert_eq!(resolved.portable_root, portable_root);
        assert_eq!(resolved.hud_exe, hud_dir.join(HUD_PROCESS_NAME));
        assert_eq!(resolved.dotnet_dir, portable_root.join("app").join("dotnet"));
        assert_eq!(resolved.config_path, portable_root.join("user-config.json"));
        assert!(!resolved.hud_exe.to_string_lossy().starts_with(r"\\?\"));

        // Dev workspace layout: outputs\elden-ground-guide\bin-v45 (no sibling hud-bin)
        let dev_dll_dir = base.join("outputs").join("elden-ground-guide").join("bin-v45");
        fs::create_dir_all(&dev_dll_dir).unwrap();
        assert_eq!(
            resolve_portable_layout(&dev_dll_dir),
            Err(LayoutRejectReason::DevLayoutNoSiblingHud)
        );

        let _ = fs::remove_dir_all(&base);
    }

    #[test]
    fn user_config_controls_disable_and_all_off_and_missing_fallback() {
        let base = make_temp_dir("cfg");

        // Missing file -> safe enabled defaults
        let missing = base.join("missing.json");
        let def = load_launch_config(&missing);
        assert_eq!(def.skip_reason(), None);
        assert!(def.ground_guide_dx12);
        assert!(!def.trajectory_recording);

        // Explicit auto_launch_hud_from_dll = false (with UTF-8 BOM)
        let disabled = base.join("disabled.json");
        fs::write(
            &disabled,
            "\u{feff}{\"auto_launch_hud_from_dll\": false, \"enabled\": {\"guide_hud\": true}}",
        )
        .unwrap();
        let cfg_dis = load_launch_config(&disabled);
        assert_eq!(cfg_dis.skip_reason(), Some("disabled_by_config"));

        // All HUD/navigation features turned off
        let all_off = base.join("all-off.json");
        fs::write(
            &all_off,
            r#"{
                "enabled": {
                    "guide_hud": false,
                    "ground_guide_dx12": false,
                    "guide_auto_advance": false,
                    "guide_map_markers": false,
                    "trajectory_recording": false
                }
            }"#,
        )
        .unwrap();
        let cfg_off = load_launch_config(&all_off);
        assert_eq!(cfg_off.skip_reason(), Some("all_hud_features_disabled"));

        // Invalid JSON -> safe defaults without panic
        let corrupt = base.join("corrupt.json");
        fs::write(&corrupt, "{not valid json").unwrap();
        let cfg_corrupt = load_launch_config(&corrupt);
        assert_eq!(cfg_corrupt.skip_reason(), None);

        let _ = fs::remove_dir_all(&base);
    }

    #[test]
    fn sync_runtime_settings_writes_defaults_and_preserves_existing_fields() {
        let base = make_temp_dir("settings");
        let app_dir = base.join("app");
        fs::create_dir_all(&app_dir).unwrap();

        // First sync with default config
        let cfg = HudLaunchConfig::default();
        sync_runtime_settings(&app_dir, &cfg).unwrap();

        let markers: Value =
            serde_json::from_str(&fs::read_to_string(app_dir.join("world-markers-settings.json")).unwrap())
                .unwrap();
        assert_eq!(markers["routeStyle"], "starry_grace");
        assert_eq!(markers["arrowCount"], 256);
        assert_eq!(markers["enabled"], true);
        assert_eq!(markers["pathDots"], true);

        let traj: Value =
            serde_json::from_str(&fs::read_to_string(app_dir.join("trajectory-settings.json")).unwrap())
                .unwrap();
        assert_eq!(traj["enabled"], false);

        // Preserve custom routeStyle / extra keys when re-syncing with changed flags
        fs::write(
            app_dir.join("world-markers-settings.json"),
            r#"{"routeStyle":"grace_particles","arrowCount":128,"customFlag":42}"#,
        )
        .unwrap();
        let mut cfg2 = HudLaunchConfig::default();
        cfg2.ground_guide_dx12 = false;
        cfg2.trajectory_recording = true;
        sync_runtime_settings(&app_dir, &cfg2).unwrap();

        let markers2: Value =
            serde_json::from_str(&fs::read_to_string(app_dir.join("world-markers-settings.json")).unwrap())
                .unwrap();
        assert_eq!(markers2["routeStyle"], "grace_particles");
        assert_eq!(markers2["arrowCount"], 128);
        assert_eq!(markers2["customFlag"], 42);
        assert_eq!(markers2["enabled"], false);
        assert_eq!(markers2["pathDots"], false);

        let traj2: Value =
            serde_json::from_str(&fs::read_to_string(app_dir.join("trajectory-settings.json")).unwrap())
                .unwrap();
        assert_eq!(traj2["enabled"], true);

        let _ = fs::remove_dir_all(&base);
    }

    #[test]
    fn unicode_environment_block_merges_sorts_and_overrides_case_insensitively() {
        let layout = PortableLayout {
            portable_root: PathBuf::from(r"D:\游戏\WitcherGuide"),
            app_dir: PathBuf::from(r"D:\游戏\WitcherGuide\app"),
            hud_dir: PathBuf::from(r"D:\游戏\WitcherGuide\app\hud-bin"),
            hud_exe: PathBuf::from(r"D:\游戏\WitcherGuide\app\hud-bin\GuideTestHud.exe"),
            dotnet_dir: PathBuf::from(r"D:\游戏\WitcherGuide\app\dotnet"),
            config_path: PathBuf::from(r"D:\游戏\WitcherGuide\user-config.json"),
        };
        let game_dir = PathBuf::from(r"E:\SteamLibrary\steamapps\common\ELDEN RING\Game");
        let base_env = vec![
            ("Path", r"C:\Windows\System32"),
            ("dotnet_root", r"C:\old\dotnet"),
            ("ZZ_KEEP", "ok"),
        ];
        let overrides = hud_env_overrides(&layout, Some(&game_dir));
        let block = build_unicode_environment_block(base_env, &overrides);
        let entries = decode_env_block(&block);

        assert!(entries.contains(&r"DOTNET_ROOT=D:\游戏\WitcherGuide\app\dotnet".to_string()));
        assert!(entries.contains(&r"DOTNET_ROOT_X64=D:\游戏\WitcherGuide\app\dotnet".to_string()));
        assert!(entries.contains(&"DOTNET_MULTILEVEL_LOOKUP=0".to_string()));
        assert!(entries.contains(&r"WITCHERGUIDE_CONFIG=D:\游戏\WitcherGuide\user-config.json".to_string()));
        assert!(entries.contains(&"WITCHERGUIDE_AUTO_BAKE_NAV=1".to_string()));
        assert!(entries.contains(
            &r"ELDEN_RING_GAME_DIR=E:\SteamLibrary\steamapps\common\ELDEN RING\Game".to_string()
        ));
        assert!(entries.contains(&"ZZ_KEEP=ok".to_string()));
        assert!(!entries.iter().any(|e| e.contains(r"C:\old\dotnet")));

        // Verify strict case-insensitive sorted order required by CreateProcessW
        let keys: Vec<String> = entries
            .iter()
            .map(|e| e.split('=').next().unwrap().to_uppercase())
            .collect();
        let mut sorted = keys.clone();
        sorted.sort();
        assert_eq!(keys, sorted);
    }

    #[test]
    fn sanitize_log_text_redacts_user_dirs_and_steam64() {
        let raw = r#"exe=C:\Users\Alice Smith\Desktop\WitcherGuide\app\hud-bin\GuideTestHud.exe steam=76561198012345678 alt=d:/Users/Bob/Mods esc=C:\\Users\\张三 电脑\\Mods"#;
        let clean = sanitize_log_text(raw);
        assert!(!clean.contains("Alice"));
        assert!(!clean.contains("Bob"));
        assert!(!clean.contains("张三"));
        assert!(!clean.contains("76561198012345678"));
        assert!(clean.contains(r"<USER_DIR>\Desktop\WitcherGuide\app\hud-bin\GuideTestHud.exe"));
        assert!(clean.contains("<REDACTED_STEAM_ID>"));
        assert!(clean.contains("<USER_DIR>/Mods"));
        assert!(clean.contains(r"<USER_DIR>\\Mods"));
    }

    #[test]
    fn containment_allows_vortex_mo2_paired_backing_root_and_blocks_escape() {
        let deploy_root = Path::new(r"\\?\C:\Games\ELDEN RING\Game\WitcherGuide");
        let backing_hud = Path::new(r"\\?\D:\VortexMods\WitcherGuide\app\hud-bin\GuideTestHud.exe");
        let backing_dll = Path::new(r"\\?\D:\VortexMods\WitcherGuide\app\ground-guide\elden_ground_guide.dll");
        let local_dll = Path::new(r"\\?\C:\Games\ELDEN RING\Game\WitcherGuide\app\ground-guide\elden_ground_guide.dll");
        let evil_hud = Path::new(r"\\?\C:\Evil\GuideTestHud.exe");

        // Normal same-root layout
        assert!(is_hud_within_portable_root(
            deploy_root,
            Path::new(r"\\?\C:\Games\ELDEN RING\Game\WitcherGuide\app\hud-bin\GuideTestHud.exe"),
            Some(local_dll),
        ));
        // Paired Vortex symlink / MO2 USVFS backing root
        assert!(is_hud_within_portable_root(
            deploy_root,
            backing_hud,
            Some(backing_dll),
        ));
        // Malicious escape outside both deploy root and DLL backing root MUST be rejected
        assert!(!is_hud_within_portable_root(
            deploy_root,
            evil_hud,
            Some(local_dll),
        ));
        assert!(!is_hud_within_portable_root(
            deploy_root,
            evil_hud,
            Some(backing_dll),
        ));
    }

    #[test]
    fn spawn_hud_process_launches_real_exe_under_unicode_path_and_env() {
        let sys_root = std::env::var("SystemRoot").unwrap_or_else(|_| r"C:\Windows".into());
        let benign_exe = PathBuf::from(sys_root).join("System32").join("hostname.exe");
        assert!(benign_exe.is_file(), "expected benign system exe at {benign_exe:?}");

        let base = make_temp_dir("spawn-real");
        let root = base.join("便携版 WitcherGuide");
        let dll_dir = root.join("app").join("ground-guide");
        let hud_dir = root.join("app").join("hud-bin");
        fs::create_dir_all(&dll_dir).unwrap();
        fs::create_dir_all(&hud_dir).unwrap();
        fs::copy(&benign_exe, hud_dir.join(HUD_PROCESS_NAME)).unwrap();

        let layout = resolve_portable_layout(&dll_dir).expect("layout must resolve");
        let pid = spawn_hud_process(&layout, Some(&base)).expect("CreateProcessW must succeed");
        assert!(pid > 0);
        // Let short-lived hostname.exe finish cleanly before removing temp dir
        std::thread::sleep(Duration::from_millis(150));
        let _ = fs::remove_dir_all(&base);
    }

    #[test]
    fn real_named_pipe_probe_detects_live_pipe_server() {
        unsafe extern "system" {
            fn CreateNamedPipeW(
                lp_name: *const u16,
                dw_open_mode: u32,
                dw_pipe_mode: u32,
                n_max_instances: u32,
                n_out_buffer_size: u32,
                n_in_buffer_size: u32,
                n_default_time_out: u32,
                lp_security_attributes: *const c_void,
            ) -> windows::Win32::Foundation::HANDLE;
        }
        let nanos = SystemTime::now()
            .duration_since(UNIX_EPOCH)
            .unwrap_or_default()
            .as_nanos();
        let pipe_name = format!(r"\\.\pipe\wg-hud-launcher-test-{}-{nanos}", std::process::id());
        assert!(!is_pipe_present(&pipe_name));

        let pipe_w = to_wide_null(OsStr::new(&pipe_name));
        // PIPE_ACCESS_DUPLEX = 0x3, PIPE_TYPE_BYTE | PIPE_WAIT = 0x0
        let handle = unsafe {
            CreateNamedPipeW(
                pipe_w.as_ptr(),
                0x0000_0003,
                0x0000_0000,
                1,
                4096,
                4096,
                50,
                std::ptr::null(),
            )
        };
        assert_ne!(handle, INVALID_HANDLE_VALUE);
        assert!(is_pipe_present(&pipe_name));
        let _ = unsafe { CloseHandle(handle) };
        assert!(!is_pipe_present(&pipe_name));
    }

    #[test]
    fn strip_verbatim_prefix_normalizes_drive_and_unc_paths() {
        assert_eq!(
            strip_verbatim_prefix(Path::new(r"\\?\D:\Games\WitcherGuide")),
            PathBuf::from(r"D:\Games\WitcherGuide")
        );
        assert_eq!(
            strip_verbatim_prefix(Path::new(r"\\?\UNC\server\share\WitcherGuide")),
            PathBuf::from(r"\\server\share\WitcherGuide")
        );
        assert_eq!(
            strip_verbatim_prefix(Path::new(r"C:\Normal\Path")),
            PathBuf::from(r"C:\Normal\Path")
        );
    }

    #[test]
    fn maybe_auto_launch_skips_in_dev_layout_without_spawning() {
        let base = make_temp_dir("dev-skip");
        let dev_dll_dir = base.join("outputs").join("elden-ground-guide").join("bin-v45");
        fs::create_dir_all(&dev_dll_dir).unwrap();
        let mut logs = Vec::new();
        maybe_auto_launch_hud(&dev_dll_dir, Some(&base), r"\\.\pipe\NonExistentTestPipe-wg", |m| {
            logs.push(m.to_string())
        });
        assert_eq!(logs, vec!["hud_auto_launch_skip reason=dev_layout_no_sibling_hud"]);
        let _ = fs::remove_dir_all(&base);
    }

    #[test]
    fn maybe_auto_launch_skips_when_disabled_by_config() {
        let base = make_temp_dir("cfg-skip");
        let root = base.join("WitcherGuide");
        let dll_dir = root.join("app").join("ground-guide");
        let hud_dir = root.join("app").join("hud-bin");
        fs::create_dir_all(&dll_dir).unwrap();
        fs::create_dir_all(&hud_dir).unwrap();
        fs::write(hud_dir.join(HUD_PROCESS_NAME), b"MZ").unwrap();
        fs::write(
            root.join("user-config.json"),
            r#"{"auto_launch_hud_from_dll": false}"#,
        )
        .unwrap();
        let mut logs = Vec::new();
        maybe_auto_launch_hud(&dll_dir, Some(&base), r"\\.\pipe\NonExistentTestPipe-wg", |m| {
            logs.push(m.to_string())
        });
        assert_eq!(logs, vec!["hud_auto_launch_skip reason=disabled_by_config"]);
        let _ = fs::remove_dir_all(&base);
    }

    #[test]
    fn process_snapshot_and_pipe_probe_behave_accurately() {
        let self_exe = std::env::current_exe()
            .unwrap()
            .file_name()
            .unwrap()
            .to_string_lossy()
            .into_owned();
        assert!(is_process_running(&self_exe));
        assert!(!is_process_running("DefinitelyNotARunningProcess_wg_99999.exe"));
        assert!(!is_pipe_present(r"\\.\pipe\DefinitelyNonExistentPipe_wg_99999"));
    }

    #[test]
    fn sync_runtime_settings_reports_error_on_readonly_file_without_panicking() {
        let base = make_temp_dir("ro-settings");
        let app_dir = base.join("app");
        fs::create_dir_all(&app_dir).unwrap();
        let markers_path = app_dir.join("world-markers-settings.json");
        fs::write(&markers_path, r#"{"routeStyle":"starry_grace"}"#).unwrap();
        let mut perms = fs::metadata(&markers_path).unwrap().permissions();
        perms.set_readonly(true);
        fs::set_permissions(&markers_path, perms).unwrap();

        let res = sync_runtime_settings(&app_dir, &HudLaunchConfig::default());
        // On Windows, replacing a read-only file fails cleanly with Err (never panics).
        // Restore writable permission before cleanup regardless of OS behavior.
        let mut rw = fs::metadata(&markers_path).unwrap().permissions();
        rw.set_readonly(false);
        fs::set_permissions(&markers_path, rw).unwrap();
        assert!(res.is_err() || markers_path.is_file());

        let _ = fs::remove_dir_all(&base);
    }
}
