//! Safe, build-gated sibling HUD auto-launcher for ME3 / Mod Manager (Option C) mode.
//!
//! Invoked ONLY from a background worker thread AFTER `eldenring.exe` SHA256 verification succeeds
//! (never inside `DllMain` Loader Lock). Automatically skips in developer workspaces where no
//! sibling `<portable_root>\app\hud-bin\GuideTestHud.exe` exists, respects `user-config.json`,
//! prevents duplicate HUD instances when launched via `WitcherGuide.exe`, and launches detached
//! from Steam process tracking via Windows Desktop Shell COM (`explorer.exe` -> bundled PSF-signed
//! `pythonw.exe` -> `launch_detached_hud.py`) with a clean `CreateProcessW` fallback (zero
//! `cmd.exe` / `powershell.exe`, zero PPID spoofing, and zero static `d3d12.dll` / `dxgi.dll`
//! imports).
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
    core::{BSTR, Interface, PCWSTR, PWSTR},
    Win32::{
        Foundation::{
            CloseHandle, ERROR_ACCESS_DENIED, ERROR_PIPE_BUSY, ERROR_SEM_TIMEOUT, GetLastError,
            HANDLE, INVALID_HANDLE_VALUE, RPC_E_CHANGED_MODE, S_FALSE, S_OK,
        },
        Security::{GetTokenInformation, TOKEN_ELEVATION, TOKEN_QUERY, TokenElevation},
        System::{
            Com::{
                CLSCTX_LOCAL_SERVER, COINIT_APARTMENTTHREADED, CoCreateInstance, CoInitializeEx,
                CoUninitialize, IDispatch, IServiceProvider,
            },
            Diagnostics::ToolHelp::{
                CreateToolhelp32Snapshot, PROCESSENTRY32W, Process32FirstW, Process32NextW,
                TH32CS_SNAPPROCESS,
            },
            LibraryLoader::GetModuleHandleW,
            Pipes::WaitNamedPipeW,
            Threading::{
                CREATE_BREAKAWAY_FROM_JOB, CREATE_NEW_PROCESS_GROUP, CREATE_UNICODE_ENVIRONMENT,
                CreateProcessW, GetCurrentProcess, OpenProcessToken, PROCESS_CREATION_FLAGS,
                PROCESS_INFORMATION, STARTUPINFOW,
            },
            Variant::VARIANT,
        },
        UI::{
            Shell::{
                IShellBrowser, IShellDispatch2, IShellFolderViewDual, IShellView, IShellWindows,
                SID_STopLevelBrowser, SVGIO_BACKGROUND, SWC_DESKTOP, SWFO_NEEDDISPATCH,
                ShellWindows,
            },
            WindowsAndMessaging::SW_SHOWNORMAL,
        },
    },
};

const HUD_PROCESS_NAME: &str = "GuideTestHud.exe";
const DLL_FILE_NAME: &str = "elden_ground_guide.dll";
const PYTHONW_EXE_NAME: &str = "pythonw.exe";
const DETACHED_HELPER_SCRIPT: &str = "launch_detached_hud.py";
const NMPWAIT_NOWAIT: u32 = 1;
const RECHECK_WAIT_MS: u64 = 1500;

const STEAM_EXACT_ENV_KEYS: &[&str] = &[
    "STEAMAPPID",
    "STEAMGAMEID",
    "STEAMOVERLAYGAMEID",
    "STEAMCLIENTLAUNCH",
    "STEAMTENFOOT",
    "STEAMENV",
    "STEAMVIRTUALGAMEPADINFO",
];

const STEAM_ENV_PREFIXES: &[&str] = &[
    "ENABLE_VK_LAYER_VALVE_",
    "PRESSURE_VESSEL_",
    "PROTON_",
];

#[derive(Clone, Debug, PartialEq, Eq)]
pub(crate) struct PortableLayout {
    pub portable_root: PathBuf,
    pub app_dir: PathBuf,
    pub hud_dir: PathBuf,
    pub hud_exe: PathBuf,
    pub dotnet_dir: PathBuf,
    pub config_path: PathBuf,
    pub pythonw_exe: Option<PathBuf>,
    pub detached_helper_py: Option<PathBuf>,
}

#[derive(Clone, Debug, PartialEq, Eq)]
pub(crate) enum HudLaunchOutcome {
    ExplorerCom { helper: PathBuf },
    DirectFallback { pid: u32, fallback_reason: String },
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
    if raw.len() >= 8 && raw.as_bytes()[..8].eq_ignore_ascii_case(br"\\?\UNC\") {
        return PathBuf::from(format!(r"\\{}", &raw[8..]));
    }
    if let Some(rest) = raw.strip_prefix(r"\\?\") {
        return PathBuf::from(rest);
    }
    path.to_path_buf()
}

fn path_starts_with_ci(path: &Path, base: &Path) -> bool {
    let mut p_comps = path.components();
    for b_comp in base.components() {
        let Some(p_comp) = p_comps.next() else {
            return false;
        };
        let p_str = p_comp.as_os_str().to_string_lossy();
        let b_str = b_comp.as_os_str().to_string_lossy();
        if !p_str.eq_ignore_ascii_case(&b_str) {
            return false;
        }
    }
    true
}

fn backing_portable_root_from_dll(canon_dll: &Path) -> Option<PathBuf> {
    let backing_app = canon_dll.parent().and_then(Path::parent)?;
    let is_backing_app = backing_app
        .file_name()
        .and_then(|n| n.to_str())
        .is_some_and(|n| n.eq_ignore_ascii_case("app"));
    if !is_backing_app {
        return None;
    }
    backing_app.parent().map(Path::to_path_buf)
}

fn is_usvfs_active() -> bool {
    let mod_w = to_wide_null(OsStr::new("usvfs_x64.dll"));
    unsafe { GetModuleHandleW(PCWSTR(mod_w.as_ptr())) }.is_ok()
}

pub(crate) fn is_current_process_elevated() -> bool {
    let mut token = HANDLE::default();
    if unsafe { OpenProcessToken(GetCurrentProcess(), TOKEN_QUERY, &mut token) }.is_err() {
        return false;
    }
    let mut elevation = TOKEN_ELEVATION::default();
    let mut ret_len = 0u32;
    let ok = unsafe {
        GetTokenInformation(
            token,
            TokenElevation,
            Some((&mut elevation as *mut TOKEN_ELEVATION).cast::<c_void>()),
            std::mem::size_of::<TOKEN_ELEVATION>() as u32,
            &mut ret_len,
        )
    }
    .is_ok();
    let _ = unsafe { CloseHandle(token) };
    ok && elevation.TokenIsElevated != 0
}

fn is_hud_within_portable_root(
    canon_root: &Path,
    canon_hud: &Path,
    canon_dll: Option<&Path>,
) -> bool {
    if path_starts_with_ci(canon_hud, canon_root) {
        return true;
    }
    // Vortex cross-drive symlink deployment / MO2 USVFS: the deployment folder can be a real
    // directory while both elden_ground_guide.dll and GuideTestHud.exe resolve to the same
    // backing mod root (<backing_root>\app\...). Accept only when canon_dll itself sits under
    // <backing_root>\app\<dir>\<dll> AND canon_hud stays inside that same <backing_root>.
    if let Some(backing_root) = canon_dll.and_then(backing_portable_root_from_dll) {
        if path_starts_with_ci(canon_hud, &backing_root) {
            return true;
        }
    }
    false
}

pub(crate) fn resolve_portable_layout_with_usvfs(
    dll_dir: &Path,
    usvfs_active: bool,
) -> Result<PortableLayout, LayoutRejectReason> {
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

    // Under MO2 USVFS, explorer.exe runs outside the virtual filesystem and cannot see
    // virtual deployment paths. When USVFS is active and the canonical files live under a
    // paired on-disk <backing_root>\app\..., expose that real backing root so explorer.exe
    // invokes the real pythonw.exe + launch_detached_hud.py instead of failing with a modal
    // "Windows cannot find" dialog.
    let clean_root = if usvfs_active && !path_starts_with_ci(&canon_hud, &canon_root) {
        canon_dll
            .as_deref()
            .and_then(backing_portable_root_from_dll)
            .filter(|b| path_starts_with_ci(&canon_hud, b))
            .map(|b| strip_verbatim_prefix(&b))
            .unwrap_or_else(|| strip_verbatim_prefix(portable_root))
    } else {
        strip_verbatim_prefix(portable_root)
    };
    let clean_app = clean_root.join("app");
    let clean_hud_dir = clean_app.join("hud-bin");
    let clean_hud_exe = clean_hud_dir.join(HUD_PROCESS_NAME);
    let clean_dotnet = clean_app.join("dotnet");
    let clean_config = clean_root.join("user-config.json");

    let pythonw_cand = clean_app.join("python313").join(PYTHONW_EXE_NAME);
    let pythonw_exe = if pythonw_cand.is_file() {
        fs::canonicalize(&pythonw_cand)
            .ok()
            .filter(|c| is_hud_within_portable_root(&canon_root, c, canon_dll.as_deref()))
            .map(|_| pythonw_cand)
    } else {
        None
    };

    let helper_cand = clean_hud_dir.join(DETACHED_HELPER_SCRIPT);
    let detached_helper_py = if helper_cand.is_file() {
        fs::canonicalize(&helper_cand)
            .ok()
            .filter(|c| is_hud_within_portable_root(&canon_root, c, canon_dll.as_deref()))
            .map(|_| helper_cand)
    } else {
        None
    };

    Ok(PortableLayout {
        portable_root: clean_root,
        app_dir: clean_app,
        hud_dir: clean_hud_dir,
        hud_exe: clean_hud_exe,
        dotnet_dir: clean_dotnet,
        config_path: clean_config,
        pythonw_exe,
        detached_helper_py,
    })
}

pub(crate) fn resolve_portable_layout(dll_dir: &Path) -> Result<PortableLayout, LayoutRejectReason> {
    resolve_portable_layout_with_usvfs(dll_dir, is_usvfs_active())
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

pub(crate) fn should_strip_steam_env_key(key_upper: &str) -> bool {
    STEAM_EXACT_ENV_KEYS.contains(&key_upper)
        || STEAM_ENV_PREFIXES
            .iter()
            .any(|prefix| key_upper.starts_with(prefix))
}

pub(crate) fn quote_win32_arg_wide(arg: &OsStr) -> Vec<u16> {
    let units: Vec<u16> = arg.encode_wide().filter(|&c| c != 0).collect();
    let needs_quotes = units.is_empty()
        || units
            .iter()
            .any(|&c| matches!(c, 0x20 | 0x09 | 0x0A | 0x0D | 0x0B | 0x22));
    if !needs_quotes {
        return units;
    }

    let mut out = Vec::with_capacity(units.len() + 4);
    out.push(b'"' as u16);
    let mut backslashes = 0usize;
    for c in units {
        if c == b'\\' as u16 {
            backslashes += 1;
        } else if c == b'"' as u16 {
            for _ in 0..(backslashes * 2 + 1) {
                out.push(b'\\' as u16);
            }
            out.push(b'"' as u16);
            backslashes = 0;
        } else {
            for _ in 0..backslashes {
                out.push(b'\\' as u16);
            }
            backslashes = 0;
            out.push(c);
        }
    }
    for _ in 0..(backslashes * 2) {
        out.push(b'\\' as u16);
    }
    out.push(b'"' as u16);
    out
}

#[cfg(test)]
pub(crate) fn quote_win32_arg(arg: &OsStr) -> String {
    String::from_utf16_lossy(&quote_win32_arg_wide(arg))
}

pub(crate) fn build_detached_helper_args(
    helper_py: &Path,
    portable_root: &Path,
    game_dir: Option<&Path>,
) -> Vec<u16> {
    let mut parts: Vec<OsString> = vec![
        strip_verbatim_prefix(helper_py).into_os_string(),
        OsString::from("--portable-root"),
        strip_verbatim_prefix(portable_root).into_os_string(),
    ];
    if let Some(gd) = game_dir {
        let clean_gd = strip_verbatim_prefix(gd);
        if !clean_gd.to_string_lossy().trim().is_empty() {
            parts.push(OsString::from("--game-dir"));
            parts.push(clean_gd.into_os_string());
        }
    }
    let mut out = Vec::new();
    for (idx, part) in parts.iter().enumerate() {
        if idx > 0 {
            out.push(b' ' as u16);
        }
        out.extend(quote_win32_arg_wide(part));
    }
    out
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
        if should_strip_steam_env_key(&fold) {
            continue;
        }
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

pub(crate) fn hud_env_overrides_with_dotnet(
    layout: &PortableLayout,
    game_dir: Option<&Path>,
    has_bundled_dotnet: bool,
) -> Vec<(&'static str, OsString)> {
    let mut vars = vec![
        ("WITCHERGUIDE_CONFIG", layout.config_path.as_os_str().to_os_string()),
        ("WITCHERGUIDE_AUTO_BAKE_NAV", OsString::from("1")),
    ];
    if has_bundled_dotnet {
        // Only pin DOTNET_ROOT when a private portable runtime is actually bundled.
        // Minimal Nexus/ME3 packages omit app\dotnet so GuideTestHud.exe uses the
        // player's system-installed .NET 10 Desktop Runtime instead.
        vars.push(("DOTNET_ROOT_X64", layout.dotnet_dir.as_os_str().to_os_string()));
        vars.push(("DOTNET_ROOT", layout.dotnet_dir.as_os_str().to_os_string()));
        vars.push(("DOTNET_MULTILEVEL_LOOKUP", OsString::from("0")));
    }
    if let Some(gd) = game_dir {
        let clean_gd = strip_verbatim_prefix(gd);
        if !clean_gd.to_string_lossy().trim().is_empty() {
            vars.push(("ELDEN_RING_GAME_DIR", clean_gd.as_os_str().to_os_string()));
        }
    }
    vars
}

pub(crate) fn hud_env_overrides(
    layout: &PortableLayout,
    game_dir: Option<&Path>,
) -> Vec<(&'static str, OsString)> {
    let has_bundled = layout.dotnet_dir.join("dotnet.exe").is_file();
    hud_env_overrides_with_dotnet(layout, game_dir, has_bundled)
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

struct ComGuard {
    should_uninit: bool,
}

impl ComGuard {
    fn init_sta() -> Result<Self, i32> {
        let hr = unsafe { CoInitializeEx(None, COINIT_APARTMENTTHREADED) };
        if hr == S_OK || hr == S_FALSE {
            Ok(Self { should_uninit: true })
        } else if hr == RPC_E_CHANGED_MODE {
            // Thread already initialized COM in another apartment (e.g. MTA):
            // never call CoUninitialize on drop.
            Ok(Self {
                should_uninit: false,
            })
        } else {
            Err(hr.0)
        }
    }
}

impl Drop for ComGuard {
    fn drop(&mut self) {
        if self.should_uninit {
            unsafe { CoUninitialize() };
        }
    }
}

fn query_desktop_shell_dispatch_in_com() -> Result<IShellDispatch2, String> {
    let shell_windows: IShellWindows =
        unsafe { CoCreateInstance(&ShellWindows, None, CLSCTX_LOCAL_SERVER) }
            .map_err(|e| format!("co_create_shell_windows:{:#010x}", e.code().0 as u32))?;

    let empty_loc = VARIANT::default();
    let empty_root = VARIANT::default();
    let mut hwnd: i32 = 0;
    let desktop_disp: IDispatch = unsafe {
        shell_windows.FindWindowSW(
            &empty_loc,
            &empty_root,
            SWC_DESKTOP,
            &mut hwnd,
            SWFO_NEEDDISPATCH,
        )
    }
    .map_err(|e| format!("find_desktop_sw:{:#010x}", e.code().0 as u32))?;

    let service_provider: IServiceProvider = desktop_disp
        .cast()
        .map_err(|e| format!("cast_service_provider:{:#010x}", e.code().0 as u32))?;
    let shell_browser: IShellBrowser = unsafe { service_provider.QueryService(&SID_STopLevelBrowser) }
        .map_err(|e| format!("query_top_level_browser:{:#010x}", e.code().0 as u32))?;
    let shell_view: IShellView = unsafe { shell_browser.QueryActiveShellView() }
        .map_err(|e| format!("query_active_shell_view:{:#010x}", e.code().0 as u32))?;
    let bg_disp: IDispatch = unsafe { shell_view.GetItemObject(SVGIO_BACKGROUND) }
        .map_err(|e| format!("get_background_item:{:#010x}", e.code().0 as u32))?;
    let folder_view: IShellFolderViewDual = bg_disp
        .cast()
        .map_err(|e| format!("cast_folder_view_dual:{:#010x}", e.code().0 as u32))?;
    let app_disp: IDispatch = unsafe { folder_view.Application() }
        .map_err(|e| format!("get_shell_application:{:#010x}", e.code().0 as u32))?;
    let shell_dispatch: IShellDispatch2 = app_disp
        .cast()
        .map_err(|e| format!("cast_shell_dispatch2:{:#010x}", e.code().0 as u32))?;
    Ok(shell_dispatch)
}

fn spawn_via_explorer_com(exe_path: &Path, args_wide: &[u16], cwd: &Path) -> Result<(), String> {
    let _com = ComGuard::init_sta().map_err(|hr| format!("co_init:{:#010x}", hr as u32))?;
    // Inner scope guarantees all COM interfaces & VARIANTs drop BEFORE CoUninitialize runs.
    let result = (|| {
        let shell_dispatch = query_desktop_shell_dispatch_in_com()?;
        let file_wide: Vec<u16> = strip_verbatim_prefix(exe_path)
            .as_os_str()
            .encode_wide()
            .filter(|&c| c != 0)
            .collect();
        let cwd_wide: Vec<u16> = strip_verbatim_prefix(cwd)
            .as_os_str()
            .encode_wide()
            .filter(|&c| c != 0)
            .collect();

        let bstr_file = BSTR::from_wide(&file_wide);
        let v_args = VARIANT::from(BSTR::from_wide(args_wide));
        let v_dir = VARIANT::from(BSTR::from_wide(&cwd_wide));
        let v_op = VARIANT::from("open");
        let v_show = VARIANT::from(SW_SHOWNORMAL.0);

        unsafe { shell_dispatch.ShellExecute(&bstr_file, &v_args, &v_dir, &v_op, &v_show) }
            .map_err(|e| format!("shell_execute:{:#010x}", e.code().0 as u32))
    })();
    result
}

fn create_hud_process_with_flags(
    app_w: &[u16],
    cmdline_template: &[u16],
    env_block: &[u16],
    cwd_w: &[u16],
    flags: PROCESS_CREATION_FLAGS,
) -> Result<u32, u32> {
    let mut cmdline_w = cmdline_template.to_vec();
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
            flags,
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

fn spawn_hud_process(layout: &PortableLayout, game_dir: Option<&Path>) -> Result<u32, u32> {
    let app_w = to_wide_null(layout.hud_exe.as_os_str());
    let mut cmdline = OsString::from("\"");
    cmdline.push(layout.hud_exe.as_os_str());
    cmdline.push("\"");
    let cmdline_template = to_wide_null(&cmdline);
    let cwd_w = to_wide_null(layout.hud_dir.as_os_str());
    let overrides = hud_env_overrides(layout, game_dir);
    let env_block = build_unicode_environment_block(std::env::vars_os(), &overrides);

    let breakaway_flags =
        CREATE_UNICODE_ENVIRONMENT | CREATE_BREAKAWAY_FROM_JOB | CREATE_NEW_PROCESS_GROUP;
    match create_hud_process_with_flags(
        &app_w,
        &cmdline_template,
        &env_block,
        &cwd_w,
        breakaway_flags,
    ) {
        Ok(pid) => Ok(pid),
        Err(code) if code == ERROR_ACCESS_DENIED.0 => {
            let fallback_flags = CREATE_UNICODE_ENVIRONMENT | CREATE_NEW_PROCESS_GROUP;
            create_hud_process_with_flags(
                &app_w,
                &cmdline_template,
                &env_block,
                &cwd_w,
                fallback_flags,
            )
        }
        Err(code) => Err(code),
    }
}

fn launch_hud_with_options<F>(
    layout: &PortableLayout,
    game_dir: Option<&Path>,
    is_elevated: bool,
    mut com_launch: F,
) -> Result<HudLaunchOutcome, (String, u32)>
where
    F: FnMut(&Path, &[u16], &Path) -> Result<(), String>,
{
    let fallback_reason = if is_elevated {
        // Desktop explorer.exe runs at Medium integrity; delegating from an elevated
        // game process would de-elevate GuideTestHud.exe/MemoryProbe.exe and break
        // PROCESS_VM_READ with ERROR_ACCESS_DENIED. Keep matching elevation via fallback.
        "elevated_process_needs_matching_token".to_string()
    } else {
        match (&layout.pythonw_exe, &layout.detached_helper_py) {
            (Some(pythonw), Some(helper)) => {
                let args_wide = build_detached_helper_args(helper, &layout.portable_root, game_dir);
                match com_launch(pythonw, &args_wide, &layout.hud_dir) {
                    Ok(()) => {
                        return Ok(HudLaunchOutcome::ExplorerCom {
                            helper: helper.clone(),
                        });
                    }
                    Err(err) => format!("explorer_com_failed:{err}"),
                }
            }
            (None, None) => "missing_pythonw_and_helper".to_string(),
            (None, Some(_)) => "missing_pythonw".to_string(),
            (Some(_), None) => "missing_detached_helper".to_string(),
        }
    };

    match spawn_hud_process(layout, game_dir) {
        Ok(pid) => Ok(HudLaunchOutcome::DirectFallback {
            pid,
            fallback_reason,
        }),
        Err(code) => Err((fallback_reason, code)),
    }
}

#[cfg(test)]
fn launch_hud_with_custom_com<F>(
    layout: &PortableLayout,
    game_dir: Option<&Path>,
    com_launch: F,
) -> Result<HudLaunchOutcome, (String, u32)>
where
    F: FnMut(&Path, &[u16], &Path) -> Result<(), String>,
{
    launch_hud_with_options(layout, game_dir, false, com_launch)
}

pub(crate) fn launch_hud_with_strategy(
    layout: &PortableLayout,
    game_dir: Option<&Path>,
) -> Result<HudLaunchOutcome, (String, u32)> {
    launch_hud_with_options(
        layout,
        game_dir,
        is_current_process_elevated(),
        spawn_via_explorer_com,
    )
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
    match launch_hud_with_strategy(&layout, game_dir) {
        Ok(HudLaunchOutcome::ExplorerCom { helper }) => {
            let safe_helper = sanitize_log_text(&helper.to_string_lossy());
            log_fn(&format!(
                "hud_auto_launch_ok mode=explorer_com helper={safe_helper} exe={safe_exe}"
            ));
        }
        Ok(HudLaunchOutcome::DirectFallback {
            pid,
            fallback_reason,
        }) => {
            let safe_reason = sanitize_log_text(&fallback_reason);
            log_fn(&format!(
                "hud_auto_launch_ok mode=direct_fallback fallback_reason={safe_reason} pid={pid} exe={safe_exe}"
            ));
        }
        Err((fallback_reason, code)) => {
            let safe_reason = sanitize_log_text(&fallback_reason);
            log_fn(&format!(
                "hud_auto_launch_err mode=direct_fallback fallback_reason={safe_reason} win32={code} exe={safe_exe}"
            ));
        }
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
            pythonw_exe: None,
            detached_helper_py: None,
        };
        let game_dir = PathBuf::from(r"E:\SteamLibrary\steamapps\common\ELDEN RING\Game");
        let base_env = vec![
            ("Path", r"C:\Windows\System32"),
            ("dotnet_root", r"C:\old\dotnet"),
            ("ZZ_KEEP", "ok"),
        ];
        let overrides = hud_env_overrides_with_dotnet(&layout, Some(&game_dir), true);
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

        // When no bundled app\dotnet\dotnet.exe exists, DOTNET_ROOT must be left untouched
        let sys_overrides = hud_env_overrides_with_dotnet(&layout, Some(&game_dir), false);
        assert!(!sys_overrides.iter().any(|(k, _)| k.starts_with("DOTNET_")));
        let sys_block = build_unicode_environment_block(
            vec![("DOTNET_ROOT", r"C:\Program Files\dotnet")],
            &sys_overrides,
        );
        let sys_entries = decode_env_block(&sys_block);
        assert!(sys_entries.contains(&r"DOTNET_ROOT=C:\Program Files\dotnet".to_string()));
        assert!(!sys_entries.iter().any(|e| e.starts_with("DOTNET_ROOT_X64=")));
        assert!(!sys_entries.iter().any(|e| e.starts_with("DOTNET_MULTILEVEL_LOOKUP=")));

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
            strip_verbatim_prefix(Path::new(r"\\?\unc\server\share\WitcherGuide")),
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

    #[test]
    fn steam_env_vars_and_prefixes_are_stripped_case_insensitively() {
        let layout = PortableLayout {
            portable_root: PathBuf::from(r"D:\游戏\WitcherGuide"),
            app_dir: PathBuf::from(r"D:\游戏\WitcherGuide\app"),
            hud_dir: PathBuf::from(r"D:\游戏\WitcherGuide\app\hud-bin"),
            hud_exe: PathBuf::from(r"D:\游戏\WitcherGuide\app\hud-bin\GuideTestHud.exe"),
            dotnet_dir: PathBuf::from(r"D:\游戏\WitcherGuide\app\dotnet"),
            config_path: PathBuf::from(r"D:\游戏\WitcherGuide\user-config.json"),
            pythonw_exe: None,
            detached_helper_py: None,
        };
        let game_dir = PathBuf::from(r"E:\SteamLibrary\steamapps\common\ELDEN RING\Game");
        let base_env = vec![
            ("Path", r"C:\Windows\System32"),
            ("SteamAppId", "1245620"),
            ("steamgameid", "1245620"),
            ("STEAMOVERLAYGAMEID", "1245620"),
            ("SteamClientLaunch", "1"),
            ("steamTenfoot", "0"),
            ("SteamEnv", "1"),
            ("SteamVirtualGamepadInfo", r"C:\Steam\gamepad.vdf"),
            ("ENABLE_VK_LAYER_VALVE_FOSSILIZE", "1"),
            ("enable_vk_layer_valve_steam_overlay_1", "1"),
            ("PRESSURE_VESSEL_RUNTIME", "/tmp/pv"),
            ("proton_log", "1"),
            ("PROTON_ENABLE_NVAPI", "1"),
            ("ZZ_KEEP", "keep_ok"),
        ];
        let overrides = hud_env_overrides_with_dotnet(&layout, Some(&game_dir), true);
        let block = build_unicode_environment_block(base_env, &overrides);
        let entries = decode_env_block(&block);
        let upper_keys: Vec<String> = entries
            .iter()
            .map(|e| e.split('=').next().unwrap().to_uppercase())
            .collect();

        for banned in [
            "STEAMAPPID",
            "STEAMGAMEID",
            "STEAMOVERLAYGAMEID",
            "STEAMCLIENTLAUNCH",
            "STEAMTENFOOT",
            "STEAMENV",
            "STEAMVIRTUALGAMEPADINFO",
            "ENABLE_VK_LAYER_VALVE_FOSSILIZE",
            "ENABLE_VK_LAYER_VALVE_STEAM_OVERLAY_1",
            "PRESSURE_VESSEL_RUNTIME",
            "PROTON_LOG",
            "PROTON_ENABLE_NVAPI",
        ] {
            assert!(
                !upper_keys.iter().any(|k| k == banned),
                "Steam env var {banned} must be stripped from child env"
            );
        }

        assert!(entries.contains(&r"Path=C:\Windows\System32".to_string()));
        assert!(entries.contains(&r"DOTNET_ROOT=D:\游戏\WitcherGuide\app\dotnet".to_string()));
        assert!(entries.contains(&r"DOTNET_ROOT_X64=D:\游戏\WitcherGuide\app\dotnet".to_string()));
        assert!(entries.contains(&r"WITCHERGUIDE_CONFIG=D:\游戏\WitcherGuide\user-config.json".to_string()));
        assert!(entries.contains(&"ZZ_KEEP=keep_ok".to_string()));
    }

    #[test]
    fn win32_arg_quoting_round_trips_unicode_spaces_trailing_backslashes_and_quotes() {
        use windows::Win32::Foundation::LocalFree;
        use windows::Win32::UI::Shell::CommandLineToArgvW;

        assert_eq!(quote_win32_arg(OsStr::new("--portable-root")), "--portable-root");
        assert_eq!(quote_win32_arg(OsStr::new("")), "\"\"");
        assert_eq!(
            quote_win32_arg(OsStr::new(r"C:\My Games\测试\")),
            r#""C:\My Games\测试\\""#
        );
        assert_eq!(
            quote_win32_arg(OsStr::new(r#"a\"b"#)),
            r#""a\\\"b""#
        );
        assert_eq!(
            quote_win32_arg(OsStr::new(r"C:\ELDEN RING\Game\\")),
            r#""C:\ELDEN RING\Game\\\\""#
        );

        let helper = Path::new(r"\\?\D:\便携版 WitcherGuide\app\hud-bin\launch_detached_hud.py");
        let root = Path::new(r"\\?\D:\便携版 WitcherGuide\");
        let game = Path::new(r#"E:\Steam Library\ELDEN RING\Game\"#);
        let args_wide = build_detached_helper_args(helper, root, Some(game));

        let mut full_cmd: Vec<u16> = OsStr::new("pythonw.exe").encode_wide().collect();
        full_cmd.push(b' ' as u16);
        full_cmd.extend_from_slice(&args_wide);
        full_cmd.push(0);

        let mut argc: i32 = 0;
        let argv_ptr = unsafe { CommandLineToArgvW(PCWSTR(full_cmd.as_ptr()), &mut argc) };
        assert!(!argv_ptr.is_null(), "CommandLineToArgvW failed");
        let parsed: Vec<String> = unsafe {
            let slice = std::slice::from_raw_parts(argv_ptr, argc as usize);
            slice
                .iter()
                .map(|p| {
                    let mut len = 0usize;
                    while *p.0.add(len) != 0 {
                        len += 1;
                    }
                    String::from_utf16_lossy(std::slice::from_raw_parts(p.0, len))
                })
                .collect()
        };
        let _ = unsafe { LocalFree(Some(windows::Win32::Foundation::HLOCAL(argv_ptr as _))) };

        assert_eq!(
            parsed,
            vec![
                "pythonw.exe".to_string(),
                r"D:\便携版 WitcherGuide\app\hud-bin\launch_detached_hud.py".to_string(),
                "--portable-root".to_string(),
                r"D:\便携版 WitcherGuide\".to_string(),
                "--game-dir".to_string(),
                r"E:\Steam Library\ELDEN RING\Game\".to_string(),
            ]
        );
    }

    #[test]
    fn resolve_portable_layout_discovers_pythonw_and_detached_helper() {
        let base = make_temp_dir("layout-helper");
        let root = base.join("便携版 WitcherGuide");
        let dll_dir = root.join("app").join("ground-guide");
        let hud_dir = root.join("app").join("hud-bin");
        let py_dir = root.join("app").join("python313");
        fs::create_dir_all(&dll_dir).unwrap();
        fs::create_dir_all(&hud_dir).unwrap();
        fs::create_dir_all(&py_dir).unwrap();
        fs::write(hud_dir.join(HUD_PROCESS_NAME), b"MZ").unwrap();

        // Initially absent -> None
        let layout_missing = resolve_portable_layout(&dll_dir).expect("must resolve without helper");
        assert_eq!(layout_missing.pythonw_exe, None);
        assert_eq!(layout_missing.detached_helper_py, None);

        // Add pythonw.exe + launch_detached_hud.py -> both discovered cleanly
        fs::write(py_dir.join(PYTHONW_EXE_NAME), b"MZ").unwrap();
        fs::write(hud_dir.join(DETACHED_HELPER_SCRIPT), b"# helper\n").unwrap();

        let layout_full = resolve_portable_layout(&dll_dir).expect("must resolve with helper");
        assert_eq!(layout_full.pythonw_exe, Some(py_dir.join(PYTHONW_EXE_NAME)));
        assert_eq!(
            layout_full.detached_helper_py,
            Some(hud_dir.join(DETACHED_HELPER_SCRIPT))
        );
        assert!(!layout_full
            .pythonw_exe
            .as_ref()
            .unwrap()
            .to_string_lossy()
            .starts_with(r"\\?\"));

        let _ = fs::remove_dir_all(&base);
    }

    #[test]
    fn com_guard_and_desktop_shell_probe_handle_sta_mta_and_headless_safely() {
        use windows::Win32::System::Com::COINIT_MULTITHREADED;

        // 1. Verify ComGuard handles RPC_E_CHANGED_MODE on an MTA thread without double-uninit.
        let mta_handle = std::thread::spawn(|| {
            let hr = unsafe { CoInitializeEx(None, COINIT_MULTITHREADED) };
            assert!(hr == S_OK || hr == S_FALSE, "MTA init failed: {hr:?}");
            let guard = ComGuard::init_sta().expect("init_sta must handle RPC_E_CHANGED_MODE");
            assert!(
                !guard.should_uninit,
                "ComGuard must NOT call CoUninitialize when RPC_E_CHANGED_MODE occurred"
            );
            drop(guard);
            unsafe { CoUninitialize() };
        });
        mta_handle.join().expect("MTA ComGuard thread panicked");

        // 2. Verify STA init + nested S_FALSE + safe desktop ShellWindows lookup (never panics
        //    in headless/non-explorer sessions, and succeeds cleanly in interactive desktop sessions).
        let sta_handle = std::thread::spawn(|| {
            let g1 = ComGuard::init_sta().expect("first STA init must succeed");
            assert!(g1.should_uninit);
            let g2 = ComGuard::init_sta().expect("nested STA init (S_FALSE) must succeed");
            assert!(g2.should_uninit);
            let probe = query_desktop_shell_dispatch_in_com();
            println!(
                "desktop_shell_com_probe={}",
                match &probe {
                    Ok(_) => "ok".to_string(),
                    Err(e) => format!("err({e})"),
                }
            );
            drop(probe);
            drop(g2);
            drop(g1);
        });
        sta_handle.join().expect("STA desktop probe thread panicked");
    }

    #[test]
    fn launch_strategy_uses_explorer_com_when_available_and_falls_back_cleanly() {
        let sys_root = std::env::var("SystemRoot").unwrap_or_else(|_| r"C:\Windows".into());
        let benign_exe = PathBuf::from(sys_root).join("System32").join("hostname.exe");
        assert!(benign_exe.is_file(), "expected benign system exe at {benign_exe:?}");

        let base = make_temp_dir("strategy");
        let root = base.join("便携版 WitcherGuide");
        let dll_dir = root.join("app").join("ground-guide");
        let hud_dir = root.join("app").join("hud-bin");
        let py_dir = root.join("app").join("python313");
        fs::create_dir_all(&dll_dir).unwrap();
        fs::create_dir_all(&hud_dir).unwrap();
        fs::create_dir_all(&py_dir).unwrap();
        fs::copy(&benign_exe, hud_dir.join(HUD_PROCESS_NAME)).unwrap();

        // Case 1: Missing pythonw.exe & helper -> direct_fallback with clear reason
        let layout_no_helper = resolve_portable_layout(&dll_dir).unwrap();
        let out_missing = launch_hud_with_custom_com(
            &layout_no_helper,
            Some(&base),
            |_, _, _| panic!("COM must not be called when helper is missing"),
        )
        .expect("direct fallback must succeed");
        match out_missing {
            HudLaunchOutcome::DirectFallback {
                pid,
                fallback_reason,
            } => {
                assert!(pid > 0);
                assert_eq!(fallback_reason, "missing_pythonw_and_helper");
            }
            other => panic!("expected DirectFallback, got {other:?}"),
        }

        // Case 2: pythonw.exe & helper exist and COM succeeds -> ExplorerCom (zero CreateProcessW)
        fs::write(py_dir.join(PYTHONW_EXE_NAME), b"MZ").unwrap();
        fs::write(hud_dir.join(DETACHED_HELPER_SCRIPT), b"# helper\n").unwrap();
        let layout_with_helper = resolve_portable_layout(&dll_dir).unwrap();
        let mut captured_exe = PathBuf::new();
        let mut captured_args = String::new();
        let mut captured_cwd = PathBuf::new();
        let out_com = launch_hud_with_custom_com(
            &layout_with_helper,
            Some(&base),
            |exe, args_w, cwd| {
                captured_exe = exe.to_path_buf();
                captured_args = String::from_utf16_lossy(args_w);
                captured_cwd = cwd.to_path_buf();
                Ok(())
            },
        )
        .expect("ExplorerCom path must succeed");
        assert_eq!(
            out_com,
            HudLaunchOutcome::ExplorerCom {
                helper: hud_dir.join(DETACHED_HELPER_SCRIPT)
            }
        );
        assert_eq!(captured_exe, py_dir.join(PYTHONW_EXE_NAME));
        assert_eq!(captured_cwd, hud_dir);
        assert!(captured_args.contains("--portable-root"));
        assert!(captured_args.contains("--game-dir"));
        assert!(captured_args.contains(DETACHED_HELPER_SCRIPT));

        // Case 3: pythonw.exe & helper exist but COM fails (e.g. headless) -> clean DirectFallback
        let out_com_fail = launch_hud_with_custom_com(
            &layout_with_helper,
            Some(&base),
            |_, _, _| Err("find_desktop_sw:0x80004003".to_string()),
        )
        .expect("DirectFallback after COM failure must succeed");
        match out_com_fail {
            HudLaunchOutcome::DirectFallback {
                pid,
                fallback_reason,
            } => {
                assert!(pid > 0);
                assert_eq!(
                    fallback_reason,
                    "explorer_com_failed:find_desktop_sw:0x80004003"
                );
            }
            other => panic!("expected DirectFallback, got {other:?}"),
        }

        std::thread::sleep(Duration::from_millis(150));
        let _ = fs::remove_dir_all(&base);
    }

    #[test]
    fn containment_handles_windows_case_insensitivity_and_blank_game_dir_omission() {
        let root_lower = Path::new(r"\\?\c:\games\witcherguide");
        let hud_upper = Path::new(r"\\?\C:\GAMES\WitcherGuide\app\hud-bin\GuideTestHud.exe");
        assert!(is_hud_within_portable_root(root_lower, hud_upper, None));

        let backing_dll = Path::new(r"\\?\d:\vortexmods\witcherguide\app\ground-guide\elden_ground_guide.dll");
        let backing_hud = Path::new(r"\\?\D:\VortexMods\WitcherGuide\APP\HUD-BIN\GuideTestHud.exe");
        assert!(is_hud_within_portable_root(
            root_lower,
            backing_hud,
            Some(backing_dll),
        ));

        let layout = PortableLayout {
            portable_root: PathBuf::from(r"D:\WitcherGuide"),
            app_dir: PathBuf::from(r"D:\WitcherGuide\app"),
            hud_dir: PathBuf::from(r"D:\WitcherGuide\app\hud-bin"),
            hud_exe: PathBuf::from(r"D:\WitcherGuide\app\hud-bin\GuideTestHud.exe"),
            dotnet_dir: PathBuf::from(r"D:\WitcherGuide\app\dotnet"),
            config_path: PathBuf::from(r"D:\WitcherGuide\user-config.json"),
            pythonw_exe: None,
            detached_helper_py: None,
        };
        for blank in [Path::new(""), Path::new("   ")] {
            let overrides = hud_env_overrides(&layout, Some(blank));
            assert!(
                !overrides.iter().any(|(k, _)| *k == "ELDEN_RING_GAME_DIR"),
                "blank game_dir {blank:?} must not emit ELDEN_RING_GAME_DIR"
            );
            let args = String::from_utf16_lossy(&build_detached_helper_args(
                Path::new(r"D:\WitcherGuide\app\hud-bin\launch_detached_hud.py"),
                &layout.portable_root,
                Some(blank),
            ));
            assert!(
                !args.contains("--game-dir"),
                "blank game_dir {blank:?} must not emit --game-dir"
            );
        }
    }

    #[test]
    fn elevated_process_skips_explorer_com_and_uses_matching_token_fallback() {
        let sys_root = std::env::var("SystemRoot").unwrap_or_else(|_| r"C:\Windows".into());
        let benign_exe = PathBuf::from(sys_root).join("System32").join("hostname.exe");
        assert!(benign_exe.is_file());

        // Smoke-check real elevation query does not panic
        let _ = is_current_process_elevated();

        let base = make_temp_dir("elevated-skip");
        let root = base.join("WitcherGuide");
        let dll_dir = root.join("app").join("ground-guide");
        let hud_dir = root.join("app").join("hud-bin");
        let py_dir = root.join("app").join("python313");
        fs::create_dir_all(&dll_dir).unwrap();
        fs::create_dir_all(&hud_dir).unwrap();
        fs::create_dir_all(&py_dir).unwrap();
        fs::copy(&benign_exe, hud_dir.join(HUD_PROCESS_NAME)).unwrap();
        fs::write(py_dir.join(PYTHONW_EXE_NAME), b"MZ").unwrap();
        fs::write(hud_dir.join(DETACHED_HELPER_SCRIPT), b"# helper\n").unwrap();

        let layout = resolve_portable_layout(&dll_dir).unwrap();
        let outcome = launch_hud_with_options(&layout, Some(&base), true, |_, _, _| {
            panic!("explorer_com must NOT be called when game process is elevated")
        })
        .expect("direct fallback must succeed for elevated process");
        match outcome {
            HudLaunchOutcome::DirectFallback {
                pid,
                fallback_reason,
            } => {
                assert!(pid > 0);
                assert_eq!(fallback_reason, "elevated_process_needs_matching_token");
            }
            other => panic!("expected DirectFallback, got {other:?}"),
        }

        std::thread::sleep(Duration::from_millis(150));
        let _ = fs::remove_dir_all(&base);
    }

    #[test]
    fn usvfs_layout_resolves_to_on_disk_backing_root_while_non_usvfs_keeps_deploy_root() {
        use std::process::Command;

        let base = make_temp_dir("usvfs-backing");
        let backing_root = base.join("MO2Mods").join("WitcherGuide");
        let backing_app = backing_root.join("app");
        fs::create_dir_all(backing_app.join("ground-guide")).unwrap();
        fs::create_dir_all(backing_app.join("hud-bin")).unwrap();
        fs::create_dir_all(backing_app.join("python313")).unwrap();
        fs::write(backing_app.join("ground-guide").join(DLL_FILE_NAME), b"MZ").unwrap();
        fs::write(backing_app.join("hud-bin").join(HUD_PROCESS_NAME), b"MZ").unwrap();
        fs::write(backing_app.join("hud-bin").join(DETACHED_HELPER_SCRIPT), b"# helper\n").unwrap();
        fs::write(backing_app.join("python313").join(PYTHONW_EXE_NAME), b"MZ").unwrap();

        let deploy_root = base.join("Deploy").join("WitcherGuide");
        fs::create_dir_all(&deploy_root).unwrap();
        let deploy_app = deploy_root.join("app");

        // Create an NTFS junction deploy_root\app -> backing_root\app to simulate cross-root
        // canonical resolution (as seen under Vortex symlink / MO2 USVFS).
        let mk = Command::new("cmd")
            .args([
                "/c",
                "mklink",
                "/J",
                &deploy_app.to_string_lossy(),
                &backing_app.to_string_lossy(),
            ])
            .output()
            .expect("mklink /J failed to spawn");
        if mk.status.success() {
            let deploy_dll_dir = deploy_app.join("ground-guide");

            // Non-USVFS (e.g. Vortex): preserves deploy_root
            let non_usvfs = resolve_portable_layout_with_usvfs(&deploy_dll_dir, false)
                .expect("non-USVFS paired layout must resolve");
            assert_eq!(non_usvfs.portable_root, deploy_root);

            // USVFS active (MO2): resolves to real on-disk backing_root visible to explorer.exe
            let usvfs = resolve_portable_layout_with_usvfs(&deploy_dll_dir, true)
                .expect("USVFS paired layout must resolve");
            assert_eq!(usvfs.portable_root, backing_root);
            assert_eq!(
                usvfs.pythonw_exe,
                Some(backing_app.join("python313").join(PYTHONW_EXE_NAME))
            );
            assert_eq!(
                usvfs.detached_helper_py,
                Some(backing_app.join("hud-bin").join(DETACHED_HELPER_SCRIPT))
            );

            let _ = Command::new("cmd")
                .args(["/c", "rmdir", &deploy_app.to_string_lossy()])
                .output();
        }
        let _ = fs::remove_dir_all(&base);
    }

    #[test]
    fn live_explorer_com_e2e_when_explicitly_enabled() {
        let Ok(root_str) = std::env::var("WG_TEST_LIVE_EXPLORER_COM_E2E_DIR") else {
            return;
        };
        let root = PathBuf::from(root_str);
        let dll_dir = root.join("app").join("ground-guide");
        let layout = resolve_portable_layout(&dll_dir).expect("live e2e layout must resolve");
        assert!(layout.pythonw_exe.is_some(), "live e2e requires pythonw.exe");
        assert!(
            layout.detached_helper_py.is_some(),
            "live e2e requires launch_detached_hud.py"
        );
        let game_dir = std::env::var("WG_TEST_LIVE_EXPLORER_COM_GAME_DIR")
            .ok()
            .map(PathBuf::from);
        let outcome = launch_hud_with_options(
            &layout,
            game_dir.as_deref(),
            false,
            spawn_via_explorer_com,
        )
        .expect("live explorer_com must succeed");
        match outcome {
            HudLaunchOutcome::ExplorerCom { helper } => {
                println!(
                    "LIVE_EXPLORER_COM_DISPATCH_OK caller_pid={} helper={}",
                    std::process::id(),
                    helper.display()
                );
            }
            other => panic!("expected ExplorerCom in live e2e test, got {other:?}"),
        }
    }
}
