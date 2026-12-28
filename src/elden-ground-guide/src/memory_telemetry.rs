//! In-process strictly read-only telemetry publisher for `elden_ground_guide.dll`.
//!
//! Shadow-mode companion to `MemoryProbe.exe`:
//! - Zero writes to game memory, zero `OpenProcess`, zero `ReadProcessMemory`.
//! - Runs only after `bootstrap_engine_hooks` completes (`wait_for_system_init` invariant preserved).
//! - All reads go through a `VirtualQuery`-cached bounded reader and TOCTOU identity rechecks.
//! - Zero serialization/sampling work when no client is connected to `\\.\pipe\EldenGuideTelemetry-v1`.
//! - Wrapped in `catch_unwind` in `frame()` so any telemetry issue never sets `STOP = true`.

use std::collections::{HashMap, HashSet};
use std::fs::{self, File};
use std::io::Write;
use std::os::windows::io::FromRawHandle;
use std::path::{Path, PathBuf};
use std::sync::atomic::{AtomicBool, AtomicU8, AtomicUsize, Ordering};
use std::sync::mpsc::{self, SyncSender, TrySendError};
use std::sync::{Mutex, OnceLock};
use std::thread;
use std::time::{Duration, Instant, SystemTime, UNIX_EPOCH};

use serde::Deserialize;
use serde_json::{Value, json};
use windows::Win32::Foundation::{CloseHandle, ERROR_PIPE_CONNECTED, GetLastError, INVALID_HANDLE_VALUE};
use windows::Win32::System::Diagnostics::Debug::ReadProcessMemory;
use windows::Win32::System::LibraryLoader::GetModuleHandleW;
use windows::Win32::System::Memory::{MEM_COMMIT, MEMORY_BASIC_INFORMATION, PAGE_GUARD, PAGE_NOACCESS, VirtualQuery};
use windows::Win32::System::Pipes::{
    ConnectNamedPipe, CreateNamedPipeW, PIPE_READMODE_BYTE, PIPE_TYPE_BYTE, PIPE_WAIT,
};
use windows::Win32::System::Threading::{GetCurrentProcess, GetCurrentProcessId, GetCurrentThread, GetProcessTimes, GetThreadTimes};
use windows::Win32::Foundation::FILETIME;
use windows::core::PCWSTR;

const MODE_BG_THREAD: u8 = 1;
const MODE_OFF: u8 = 2;
static TELEMETRY_MODE: AtomicU8 = AtomicU8::new(MODE_BG_THREAD);

fn thread_cpu_100ns() -> (u64, u64) {
    let mut create = FILETIME::default();
    let mut exit = FILETIME::default();
    let mut kernel = FILETIME::default();
    let mut user = FILETIME::default();
    let ok = unsafe { GetThreadTimes(GetCurrentThread(), &mut create, &mut exit, &mut kernel, &mut user) };
    if ok.is_ok() {
        let k = ((kernel.dwHighDateTime as u64) << 32) | (kernel.dwLowDateTime as u64);
        let u = ((user.dwHighDateTime as u64) << 32) | (user.dwLowDateTime as u64);
        (u, k)
    } else {
        (0, 0)
    }
}

fn load_telemetry_mode(dll_root: &Path) -> u8 {
    let path = dll_root.join("telemetry-config.json");
    let Ok(txt) = fs::read_to_string(&path) else {
        return MODE_BG_THREAD;
    };
    let Ok(v) = serde_json::from_str::<Value>(&txt) else {
        return MODE_BG_THREAD;
    };
    match v.get("mode").and_then(|x| x.as_str()).unwrap_or("bg_thread") {
        "off" | "disabled" => MODE_OFF,
        _ => MODE_BG_THREAD,
    }
}

pub const TELEMETRY_PIPE: &str = r"\\.\pipe\EldenGuideTelemetry-v1";
pub const MAX_FLAG_BATCH: usize = 8192;
const SAMPLE_INTERVAL: Duration = Duration::from_millis(200);
const BASE_FLAGS: &[u32] = &[
    50, 6001, 60100, 60110, 60120, 60130, 73011, 73103, 30110800, 31030800, 520030, 520330,
];
const BUILD_2710: &str = "1A3547101327F65D0C76DA2F9190AC0AA66871EA42BAE2AECC61E11A8B597891";
const BUILD_2720: &str = "F9118FEA2CFD8FA3901E8060BFADB1552CB2471771DED8A5B662C4E298FFB328";
const PIPE_ACCESS_OUTBOUND: u32 = 0x0000_0002;
const MAX_CLIENTS: usize = 4;

// Offsets matching MemoryProbe / pinned fromsoftware-rs 3c8c1d7.
const OPEN_FIELD_CHR_SET_OFF: usize = 0x11040;
const CHR_SET_HOLDER_COUNT_OFF: usize = 0x1cc58;
const CHR_SETS_OFF: usize = 0x1ded8;
const MAX_CHR_SETS: usize = 196;
const CHR_SET_ENTITY_MAP_OFF: usize = 0x28;
const CHR_INS_NPC_ID_OFF: usize = 0x64;
const CHR_INS_MODULES_OFF: usize = 0x190;
const CHR_INS_EVENT_ENTITY_ID_OFF: usize = 0x1e8;
const MODULES_DATA_OFF: usize = 0x00;
const DATA_OWNER_OFF: usize = 0x08;
const DATA_HP_OFF: usize = 0x138;
const DATA_MAX_HP_OFF: usize = 0x13c;
const MODULES_PHYSICS_OFF: usize = 0x68;
const PHYSICS_OWNER_OFF: usize = 0x08;
const PHYSICS_POSITION_OFF: usize = 0x70;

fn is_valid_ptr(p: usize) -> bool {
    p >= 0x10000 && p <= 0x0000_7FFF_FFFF_FFFF
}

fn known_rva(hash: &str, v2710: usize, v2720: usize) -> usize {
    if hash.eq_ignore_ascii_case(BUILD_2720) {
        v2720
    } else {
        v2710
    }
}

fn format_map(map_id: i32) -> String {
    let u = map_id as u32;
    format!(
        "m{:02}_{:02}_{:02}_{:02}",
        (u >> 24) & 255,
        (u >> 16) & 255,
        (u >> 8) & 255,
        u & 255
    )
}

fn valid_map_str(s: &str) -> bool {
    let b = s.as_bytes();
    if b.len() != 12 || b[0] != b'm' || b[3] != b'_' || b[6] != b'_' || b[9] != b'_' {
        return false;
    }
    if ![1, 2, 4, 5, 7, 8, 10, 11].into_iter().all(|i| b[i].is_ascii_digit()) {
        return false;
    }
    let area: i32 = s[1..3].parse().unwrap_or(-1);
    (10..=61).contains(&area)
}

// ---------------------------------------------------------------------------
// Bounded safe in-process memory reader (VirtualQuery-cached, read-only)
// ---------------------------------------------------------------------------

trait MemRead {
    fn read_into(&mut self, addr: usize, dst: &mut [u8]) -> Result<(), &'static str>;

    fn vq_count(&self) -> u32 {
        0
    }

    fn read_vec(&mut self, addr: usize, count: usize) -> Result<Vec<u8>, &'static str> {
        if count > 16 * 1024 * 1024 {
            return Err("read_too_large");
        }
        let mut buf = vec![0u8; count];
        self.read_into(addr, &mut buf)?;
        Ok(buf)
    }

    fn read_u8(&mut self, addr: usize) -> Result<u8, &'static str> {
        let mut b = [0u8; 1];
        self.read_into(addr, &mut b)?;
        Ok(b[0])
    }

    fn read_u16(&mut self, addr: usize) -> Result<u16, &'static str> {
        let mut b = [0u8; 2];
        self.read_into(addr, &mut b)?;
        Ok(u16::from_le_bytes(b))
    }

    fn read_u32(&mut self, addr: usize) -> Result<u32, &'static str> {
        let mut b = [0u8; 4];
        self.read_into(addr, &mut b)?;
        Ok(u32::from_le_bytes(b))
    }

    fn read_i32(&mut self, addr: usize) -> Result<i32, &'static str> {
        let mut b = [0u8; 4];
        self.read_into(addr, &mut b)?;
        Ok(i32::from_le_bytes(b))
    }

    fn read_u64(&mut self, addr: usize) -> Result<u64, &'static str> {
        let mut b = [0u8; 8];
        self.read_into(addr, &mut b)?;
        Ok(u64::from_le_bytes(b))
    }

    fn read_ptr_raw(&mut self, addr: usize) -> Result<usize, &'static str> {
        Ok(self.read_u64(addr)? as usize)
    }

    fn read_ptr(&mut self, addr: usize) -> Result<usize, &'static str> {
        let p = self.read_ptr_raw(addr)?;
        if !is_valid_ptr(p) {
            return Err("invalid_pointer");
        }
        Ok(p)
    }

    fn read_vec3(&mut self, addr: usize) -> Result<[f32; 3], &'static str> {
        let mut b = [0u8; 12];
        self.read_into(addr, &mut b)?;
        let v = [
            f32::from_le_bytes([b[0], b[1], b[2], b[3]]),
            f32::from_le_bytes([b[4], b[5], b[6], b[7]]),
            f32::from_le_bytes([b[8], b[9], b[10], b[11]]),
        ];
        if v.iter().any(|x| !x.is_finite() || x.abs() > 100_000.0) {
            return Err("invalid_vec3");
        }
        Ok(v)
    }

    fn read_utf16_nul(&mut self, addr: usize, max_bytes: usize) -> Result<String, &'static str> {
        let b = self.read_vec(addr, max_bytes)?;
        let mut units = Vec::with_capacity(b.len() / 2);
        for chunk in b.chunks_exact(2) {
            let u = u16::from_le_bytes([chunk[0], chunk[1]]);
            if u == 0 {
                break;
            }
            units.push(u);
        }
        Ok(String::from_utf16_lossy(&units))
    }
}

const MAX_REGION_CACHE_SLOTS: usize = 512;

struct InProcessReader {
    last: (usize, usize),
    regions: Vec<(usize, usize)>,
    vq_calls: u32,
}

impl InProcessReader {
    fn new() -> Self {
        Self {
            last: (0, 0),
            regions: Vec::with_capacity(64),
            vq_calls: 0,
        }
    }

    fn insert_region(&mut self, start: usize, end: usize) {
        self.last = (start, end);
        if self.regions.len() >= MAX_REGION_CACHE_SLOTS {
            self.regions.clear();
        }
        match self.regions.binary_search_by_key(&start, |&(s, _)| s) {
            Ok(i) => {
                if end > self.regions[i].1 {
                    self.regions[i].1 = end;
                }
            }
            Err(i) => self.regions.insert(i, (start, end)),
        }
    }

    fn is_cached(&mut self, addr: usize, end: usize) -> bool {
        if self.last.0 != 0 && addr >= self.last.0 && end <= self.last.1 {
            return true;
        }
        let idx = self.regions.partition_point(|&(s, _)| s <= addr);
        if idx > 0 {
            let r = self.regions[idx - 1];
            if end <= r.1 {
                self.last = r;
                return true;
            }
        }
        false
    }

    fn read_section_bytes(&mut self, addr: usize, count: usize) -> Result<Vec<u8>, String> {
        const MAX_SECTION_BYTES: usize = 128 * 1024 * 1024;
        const CHUNK: usize = 1024 * 1024;
        if count > MAX_SECTION_BYTES {
            return Err(format!("section_too_large:{count}"));
        }
        let mut buf = vec![0u8; count];
        let mut off = 0usize;
        while off < count {
            let take = (count - off).min(CHUNK);
            self.read_into(addr + off, &mut buf[off..off + take])
                .map_err(|e| format!("{e}@+0x{off:x}"))?;
            off += take;
        }
        Ok(buf)
    }

    fn ensure_readable(&mut self, addr: usize, len: usize) -> Result<(), &'static str> {
        if len == 0 {
            return Ok(());
        }
        let end = addr.checked_add(len).ok_or("addr_overflow")?;
        if !is_valid_ptr(addr) || !is_valid_ptr(end - 1) {
            return Err("addr_out_of_range");
        }
        if self.is_cached(addr, end) {
            return Ok(());
        }
        let mut cur = addr;
        while cur < end {
            self.vq_calls = self.vq_calls.saturating_add(1);
            let mut mbi = MEMORY_BASIC_INFORMATION::default();
            let ret = unsafe {
                VirtualQuery(
                    Some(cur as *const _),
                    &mut mbi,
                    std::mem::size_of::<MEMORY_BASIC_INFORMATION>(),
                )
            };
            if ret == 0 {
                return Err("virtual_query_failed");
            }
            let protect = mbi.Protect.0;
            if mbi.State != MEM_COMMIT
                || (protect & PAGE_GUARD.0) != 0
                || (protect & PAGE_NOACCESS.0) != 0
            {
                return Err("page_not_readable");
            }
            let reg_start = mbi.BaseAddress as usize;
            let reg_end = reg_start.checked_add(mbi.RegionSize).ok_or("region_overflow")?;
            if reg_end <= cur {
                return Err("region_stalled");
            }
            self.insert_region(reg_start, reg_end);
            if reg_start <= addr && reg_end >= end {
                return Ok(());
            }
            cur = reg_end;
        }
        Ok(())
    }
}

impl MemRead for InProcessReader {
    fn vq_count(&self) -> u32 {
        self.vq_calls
    }

    fn read_into(&mut self, addr: usize, dst: &mut [u8]) -> Result<(), &'static str> {
        self.ensure_readable(addr, dst.len())?;
        unsafe {
            std::ptr::copy_nonoverlapping(addr as *const u8, dst.as_mut_ptr(), dst.len());
        }
        Ok(())
    }
}

/// Kernel-safe self-process reader strictly for background-thread mode (zero `OpenProcess`, zero writes).
/// Never crashes with `0xC0000005` if the game frees/unmaps a heap page mid-read during a load transition.
struct SafeSelfReader;

impl MemRead for SafeSelfReader {
    fn read_into(&mut self, addr: usize, dst: &mut [u8]) -> Result<(), &'static str> {
        if dst.is_empty() {
            return Ok(());
        }
        let end = addr.checked_add(dst.len()).ok_or("addr_overflow")?;
        if !is_valid_ptr(addr) || !is_valid_ptr(end - 1) {
            return Err("addr_out_of_range");
        }
        let mut read = 0usize;
        let ok = unsafe {
            ReadProcessMemory(
                GetCurrentProcess(),
                addr as *const _,
                dst.as_mut_ptr() as *mut _,
                dst.len(),
                Some(&mut read),
            )
        };
        if ok.is_ok() && read == dst.len() {
            Ok(())
        } else {
            Err("self_rpm_failed")
        }
    }
}

// ---------------------------------------------------------------------------
// AOB pattern scanning inside the main module `.text` sections
// ---------------------------------------------------------------------------

fn parse_pattern(pattern: &str) -> Vec<Option<u8>> {
    pattern
        .split_whitespace()
        .map(|s| {
            if s == "?" {
                None
            } else {
                u8::from_str_radix(s, 16).ok()
            }
        })
        .collect()
}

fn scan_bytes(bytes: &[u8], pattern: &[Option<u8>]) -> Vec<usize> {
    let mut hits = Vec::new();
    if pattern.is_empty() || bytes.len() < pattern.len() {
        return hits;
    }
    let limit = bytes.len() - pattern.len();
    for i in 0..=limit {
        if let Some(first) = pattern[0] {
            if bytes[i] != first {
                continue;
            }
        }
        let mut ok = true;
        for (j, pat) in pattern.iter().enumerate().skip(1) {
            if let Some(b) = pat {
                if bytes[i + j] != *b {
                    ok = false;
                    break;
                }
            }
        }
        if ok {
            hits.push(i);
        }
    }
    hits
}

fn find_unique_rip_global(
    texts: &[(usize, Vec<u8>)],
    base: usize,
    pattern_str: &str,
) -> Result<usize, usize> {
    let pat = parse_pattern(pattern_str);
    let mut hits = Vec::new();
    for (rva, buf) in texts {
        for off in scan_bytes(buf, &pat) {
            if off + 7 <= buf.len() {
                let rel = i32::from_le_bytes([buf[off + 3], buf[off + 4], buf[off + 5], buf[off + 6]]) as isize;
                let addr = (base + rva + off + 7).wrapping_add_signed(rel);
                hits.push(addr);
            }
        }
    }
    hits.sort_unstable();
    hits.dedup();
    if hits.len() == 1 {
        Ok(hits[0])
    } else {
        Err(hits.len())
    }
}

fn read_module_text_sections(base: usize) -> Result<(usize, Vec<(usize, Vec<u8>)>), String> {
    let mut r = InProcessReader::new();
    let mz = r.read_u16(base).map_err(|e| format!("mz:{e}"))?;
    if mz != 0x5A4D {
        return Err(format!("bad_mz:0x{mz:x}"));
    }
    let pe_off = r.read_u32(base + 0x3C).map_err(|e| format!("pe_off:{e}"))? as usize;
    let sig = r.read_u32(base + pe_off).map_err(|e| format!("pe_sig:{e}"))?;
    if sig != 0x0000_4550 {
        return Err(format!("bad_pe_sig:0x{sig:x}"));
    }
    let num_sec = r.read_u16(base + pe_off + 6).map_err(|e| format!("num_sec:{e}"))? as usize;
    let opt_size = r.read_u16(base + pe_off + 20).map_err(|e| format!("opt_size:{e}"))? as usize;
    let image_size = r.read_u32(base + pe_off + 24 + 56).map_err(|e| format!("image_size:{e}"))? as usize;
    let sec_table = base + pe_off + 24 + opt_size;
    let mut texts = Vec::new();
    let mut total = 0usize;
    let mut errors = Vec::new();
    for i in 0..num_sec {
        let s = sec_table + i * 40;
        let mut name = [0u8; 8];
        r.read_into(s, &mut name).map_err(|e| format!("sec_hdr[{i}]:{e}"))?;
        let name_str = std::str::from_utf8(&name).unwrap_or("").trim_end_matches('\0');
        if name_str == ".text" {
            let vsize = r.read_u32(s + 8).map_err(|e| format!("sec_vsize[{i}]:{e}"))? as usize;
            let rva = r.read_u32(s + 12).map_err(|e| format!("sec_rva[{i}]:{e}"))? as usize;
            total = total.saturating_add(vsize);
            if total > 128 * 1024 * 1024 {
                return Err(format!("text_total_too_large:{total}"));
            }
            match r.read_section_bytes(base + rva, vsize) {
                Ok(bytes) => texts.push((rva, bytes)),
                Err(e) => errors.push(format!("sec[{i}](rva=0x{rva:x},sz=0x{vsize:x}):{e}")),
            }
        }
    }
    if texts.is_empty() {
        Err(format!("no_text_sections errors=[{}]", errors.join(", ")))
    } else if !errors.is_empty() {
        Err(format!("partial_text_read errors=[{}]", errors.join(", ")))
    } else {
        Ok((image_size, texts))
    }
}

#[derive(Clone, Debug)]
struct ResolvedGlobals {
    base: usize,
    image_size: usize,
    exe_hash: String,
    world: usize,
    data: usize,
    flag: usize,
    menu: usize,
    remo: usize,
    fe: usize,
    geometry: usize,
    live_geometry: usize,
}

fn resolve_globals(exe_hash: &str) -> Result<ResolvedGlobals, String> {
    if !exe_hash.eq_ignore_ascii_case(BUILD_2710) && !exe_hash.eq_ignore_ascii_case(BUILD_2720) {
        return Err(format!("unsupported_exe_hash:{exe_hash}"));
    }
    let base = unsafe { GetModuleHandleW(None) }
        .map_err(|e| format!("get_module:{e}"))?
        .0 as usize;
    let (image_size, texts) = read_module_text_sections(base)?;
    let world = find_unique_rip_global(
        &texts,
        base,
        "48 8B 35 ? ? ? ? 48 85 F6 ? ? BB 01 00 00 00 89 5C 24 20 48 8B B6",
    )
    .map_err(|n| format!("world_hits={n}"))?;
    let data = find_unique_rip_global(
        &texts,
        base,
        "48 8B 05 ? ? ? ? 48 8D 4D C0 41 B8 10 00 00 00 48 8B 10 48 83 C2 1C",
    )
    .or_else(|n1| {
        find_unique_rip_global(
            &texts,
            base,
            "48 8B 05 ? ? ? ? 48 85 C0 74 05 48 8B 40 58 C3 C3",
        )
        .map_err(|n2| (n1, n2))
    })
    .map_err(|(n1, n2)| format!("data_hits=({n1},{n2})"))?;
    let flag = find_unique_rip_global(
        &texts,
        base,
        "48 8B 3D ? ? ? ? 48 85 FF ? ? 32 C0 E9",
    )
    .map_err(|n| format!("flag_hits={n}"))?;
    let menu = find_unique_rip_global(&texts, base, "48 8B 05 ? ? ? ? 33 DB 48 89 74 24")
        .unwrap_or(0);
    let remo = find_unique_rip_global(
        &texts,
        base,
        "48 8B 0D ? ? ? ? 48 85 C9 74 18 BE 01 00 00 00 89 74 24 20 E8",
    )
    .unwrap_or(0);
    let fe = find_unique_rip_global(
        &texts,
        base,
        "48 8B 05 ? ? ? ? 48 85 C0 74 11 8B 80 3C 65 00 00",
    )
    .unwrap_or(0);
    let geometry = find_unique_rip_global(
        &texts,
        base,
        "48 8B 3D ? ? ? ? 33 F6 48 85 FF 74 ? 48 8B CF E8 ? ? ? ? 4C 8B 07",
    )
    .unwrap_or(0);
    let live_geometry = find_unique_rip_global(
        &texts,
        base,
        "48 8B 0D ? ? ? ? 48 8D 53 10 E8 ? ? ? ? 4C 8B E8",
    )
    .unwrap_or(0);

    Ok(ResolvedGlobals {
        base,
        image_size,
        exe_hash: exe_hash.to_string(),
        world,
        data,
        flag,
        menu,
        remo,
        fe,
        geometry,
        live_geometry,
    })
}

// ---------------------------------------------------------------------------
// Decoders matching MemoryProbe C# modules 1:1
// ---------------------------------------------------------------------------

fn parse_clear_count(block: &[u8]) -> Option<i32> {
    if block.len() < 0x1a {
        return None;
    }
    let ov = block[0x19];
    if ov > 1 {
        return None;
    }
    let raw = i32::from_le_bytes([block[0], block[1], block[2], block[3]]);
    let own = i32::from_le_bytes([block[0x10], block[0x11], block[0x12], block[0x13]]);
    let clear = if ov != 0 { own } else { raw };
    if (0..=9999).contains(&clear) {
        Some(clear)
    } else {
        None
    }
}

fn parse_session_state(gm_block: &[u8]) -> (bool, bool, bool) {
    if gm_block.len() < 0x10b {
        return (false, false, false);
    }
    let online = gm_block[0xbc8 - 0xac0];
    let remote = gm_block[0xbca - 0xac0];
    if online > 1 || remote > 1 {
        return (false, false, false);
    }
    (true, online != 0, remote != 0)
}

fn read_menu_state(r: &mut impl MemRead, menu_slot: usize) -> Value {
    if menu_slot == 0 {
        return json!({"known": false, "menuOpen": false, "menuKind": -1, "modal": -1});
    }
    let res = (|| -> Result<Value, &'static str> {
        let p = r.read_ptr(menu_slot)?;
        let b = r.read_vec(p, 0x105)?;
        if r.read_ptr(menu_slot)? != p {
            return Err("menu_root_changed");
        }
        Ok(json!({
            "known": true,
            "menuOpen": b[0xac] != 0 || b[0xcd] != 0 || b[0x104] != 0,
            "topMenu": b[0xac] as i32,
            "menuKind": b[0xcd] as i32,
            "modal": b[0x104] as i32
        }))
    })();
    res.unwrap_or_else(|_| json!({"known": false, "menuOpen": false, "menuKind": -1, "modal": -1}))
}

fn read_combat_state(r: &mut impl MemRead, image: usize, hash: &str) -> Value {
    let rva = known_rva(hash, 0x3d87d48, 0x3d8ad68);
    let res = (|| -> Result<Value, &'static str> {
        let manager = r.read_ptr(image + rva)?;
        let state = r.read_ptr_raw(manager + 0x328)?;
        let value = if state == 0 { 0u8 } else { r.read_u8(state + 4)? };
        if value > 1 {
            return Err("invalid_battle_gate");
        }
        if r.read_ptr(image + rva)? != manager || r.read_ptr_raw(manager + 0x328)? != state {
            return Err("battle_root_changed");
        }
        Ok(json!({"known": true, "active": value != 0, "source": "native_map_battle_gate"}))
    })();
    res.unwrap_or_else(|_| json!({"known": false, "active": false, "source": "unavailable"}))
}

fn read_presentation_state(r: &mut impl MemRead, fe_slot: usize, menu_slot: usize, remo_slot: usize) -> Value {
    let (remo_known, remo_playing) = if remo_slot == 0 {
        (false, false)
    } else {
        let rr = (|| -> Result<bool, &'static str> {
            let remo = r.read_ptr_raw(remo_slot)?;
            if remo == 0 {
                return Ok(false);
            }
            if !is_valid_ptr(remo) {
                return Err("bad_remo");
            }
            let imp = r.read_ptr_raw(remo + 0x08)?;
            if imp == 0 {
                return Ok(false);
            }
            if !is_valid_ptr(imp) {
                return Err("bad_remo_imp");
            }
            let flags = r.read_i32(imp + 0x14c)?;
            if r.read_ptr_raw(remo_slot)? != remo {
                return Err("remo_changed");
            }
            Ok((flags & 1) != 0)
        })();
        match rr {
            Ok(p) => (true, p),
            Err(_) => (false, false),
        }
    };

    let fe_res = (|| -> Result<Value, &'static str> {
        if fe_slot == 0 || menu_slot == 0 {
            return Err("ui_sig_missing");
        }
        let fe = r.read_ptr(fe_slot)?;
        if r.read_ptr(fe + 0x18)? != r.read_ptr(menu_slot)? {
            return Err("ui_root_mismatch");
        }
        let hud_mode = r.read_u8(fe + 0x78)?;
        let hud_override = r.read_u8(fe + 0x82c1)? as i8;
        if hud_mode > 3 || !(-1..=3).contains(&hud_override) {
            return Err("invalid_hud_state");
        }
        let eff_hud = if hud_override >= 0 {
            hud_override as i32
        } else {
            hud_mode as i32
        };
        let mut visible = 0i32;
        for i in 0..3 {
            let tag = r.read_vec(fe + 0x1b90 + i * 0x128, 0x128)?;
            if tag[0] > 1 {
                return Err("invalid_boss_tag");
            }
            if tag[0] != 0 {
                let hp = u32::from_le_bytes([tag[0x18], tag[0x19], tag[0x1a], tag[0x1b]]);
                let max = u32::from_le_bytes([tag[0x24], tag[0x25], tag[0x26], tag[0x27]]);
                if max == 0 || max > 100_000_000 || hp > max {
                    return Err("invalid_boss_hp");
                }
                visible += 1;
            }
        }
        if r.read_ptr(fe_slot)? != fe {
            return Err("ui_root_changed");
        }
        Ok(json!({
            "known": true,
            "bossBarVisible": visible > 0,
            "bossBarCount": visible,
            "hudHidden": eff_hud == 0 || remo_playing,
            "hudState": eff_hud,
            "hudMode": hud_mode as i32,
            "hudOverride": hud_override as i32,
            "cutscenePlaying": remo_playing,
            "remoPlaying": remo_playing,
            "source": "native_frontend_boss_tags_hud_remo",
            "cutsceneSpecific": remo_known
        }))
    })();

    fe_res.unwrap_or_else(|_| {
        json!({
            "known": remo_known,
            "bossBarVisible": false,
            "bossBarCount": 0,
            "hudHidden": remo_playing,
            "hudState": -1,
            "hudMode": -1,
            "hudOverride": -1,
            "cutscenePlaying": remo_playing,
            "remoPlaying": remo_playing,
            "source": if remo_known { "native_remo_only" } else { "unavailable" },
            "cutsceneSpecific": remo_known
        })
    })
}

fn read_motion(r: &mut impl MemRead, player: usize) -> Result<(Value, [f32; 3], i32, [f32; 3]), &'static str> {
    let modules = r.read_ptr(player + 0x190)?;
    let physics = r.read_ptr(modules + 0x68)?;
    let ride = r.read_ptr(modules + 0xe8)?;
    if r.read_ptr(physics + 8)? != player || r.read_ptr(ride + 8)? != player {
        return Err("motion_owner_changed");
    }
    let block = r.read_vec(player + 0x6c0, 0x14)?;
    let current = [
        f32::from_le_bytes([block[0], block[1], block[2], block[3]]),
        f32::from_le_bytes([block[4], block[5], block[6], block[7]]),
        f32::from_le_bytes([block[8], block[9], block[10], block[11]]),
    ];
    if current.iter().any(|x| !x.is_finite() || x.abs() > 100_000.0) {
        return Err("motion_pos_invalid");
    }
    let current_map = i32::from_le_bytes([block[0x10], block[0x11], block[0x12], block[0x13]]);
    let saved = r.read_vec3(player + 0x6d4)?;
    let physical = r.read_vec3(physics + 0x70)?;
    let ground = r.read_vec(physics + 0x92, 2)?;
    let riding = r.read_vec(ride + 0x162, 2)?;
    if ground[0] > 1 || ground[1] > 1 || riding[0] > 1 || riding[1] > 1 {
        return Err("motion_bool_invalid");
    }
    let mounted = riding[1] != 0;
    let (mount_pos, mount_touch, mount_fall) = if mounted {
        let mp = r.read_vec3(ride + 0xd0)?;
        let ms = r.read_vec(ride + 0x134, 4)?;
        if ms[0] > 1 || ms[2] > 1 {
            return Err("mount_bool_invalid");
        }
        (Some(mp), Some(ms[0] != 0), Some(ms[2] != 0))
    } else {
        (None, None, None)
    };
    let ref_havok = mount_pos.unwrap_or(physical);
    if r.read_ptr(player + 0x190)? != modules
        || r.read_ptr(modules + 0x68)? != physics
        || r.read_ptr(modules + 0xe8)? != ride
    {
        return Err("motion_identity_changed");
    }
    let obj = json!({
        "currentBlockPosition": current,
        "safeBlockPosition": saved,
        "physicsPosition": physical,
        "standingOnSolidGround": ground[0] != 0,
        "touchingSolidGround": ground[1] != 0,
        "mounting": riding[0] != 0,
        "mounted": mounted,
        "mountPhysicsPosition": mount_pos,
        "mountTouchingSolidGround": mount_touch,
        "mountFalling": mount_fall,
        "units": "meters",
        "coordinateFrames": "block-local current/safe; physics uses a translated Havok frame",
        "source": "in_process / current-build owner-checked read",
        "inputButtonsObserved": false
    });
    Ok((obj, current, current_map, ref_havok))
}

#[allow(dead_code)]
fn read_event_flag_one(r: &mut impl MemRead, manager: usize, id: u32, header_init: usize, root_init: usize, divisor: u32) -> Option<bool> {
    if divisor == 0 || divisor > 100_000 {
        return None;
    }
    let category = id / divisor;
    let bit = id % divisor;
    let mut node = root_init;
    let mut visited = HashSet::with_capacity(16);
    for _ in 0..64 {
        if !visited.insert(node) {
            return None;
        }
        let is_nil = r.read_u8(node + 0x19).ok()?;
        if is_nil != 0 {
            return None;
        }
        let key = r.read_u32(node + 0x20).ok()?;
        if key != category {
            let next_off = if category < key { 0 } else { 0x10 };
            node = r.read_ptr(node + next_off).ok()?;
            continue;
        }
        let mode = r.read_u32(node + 0x28).ok()?;
        let block = match mode {
            1 => {
                let stride = r.read_u32(manager + 0x20).ok()?;
                let index = r.read_u32(node + 0x30).ok()?;
                if stride == 0 || stride > 100_000 || index > 1_000_000 {
                    return None;
                }
                let base = r.read_ptr(manager + 0x28).ok()?;
                base.checked_add((stride as usize).checked_mul(index as usize)?)?
            }
            2 => r.read_ptr(node + 0x30).ok()?,
            _ => return None,
        };
        let byte = r.read_u8(block + (bit >> 3) as usize).ok()?;
        if r.read_ptr(manager + 0x38).ok()? != header_init {
            return None;
        }
        return Some((byte & (1 << (7 - (bit & 7)))) != 0);
    }
    None
}

#[derive(Clone, Debug)]
struct RawKeyGoods {
    known: bool,
    reason: &'static str,
    cap: i32,
    count: i32,
    items: Vec<(u32, u32)>,
}

impl RawKeyGoods {
    fn err(reason: &'static str) -> Self {
        Self {
            known: false,
            reason,
            cap: 0,
            count: 0,
            items: Vec::new(),
        }
    }

    fn to_json(&self) -> Value {
        if !self.known {
            return json!({"known": false, "reason": self.reason});
        }
        let items: Vec<Value> = self
            .items
            .iter()
            .map(|&(id, qty)| json!({"id": id, "quantity": qty}))
            .collect();
        json!({"known": true, "items": items, "cap": self.cap, "count": self.count})
    }
}

#[derive(Clone, Debug)]
struct RawPreparation {
    known: bool,
    reason: &'static str,
    runes: u32,
    equipment_ids: [u32; 22],
    inventory: Vec<(u32, u32)>,
    key_inventory: RawKeyGoods,
    storage_key_inventory: RawKeyGoods,
    effect_ids: Vec<u32>,
    weight_type: i32,
    effective_endurance: i32,
    right_slot: i32,
    arm_style: i32,
    effective_stats: [i32; 5],
}

impl RawPreparation {
    fn err(reason: &'static str) -> Self {
        Self {
            known: false,
            reason,
            runes: 0,
            equipment_ids: [0; 22],
            inventory: Vec::new(),
            key_inventory: RawKeyGoods::err(reason),
            storage_key_inventory: RawKeyGoods::err(reason),
            effect_ids: Vec::new(),
            weight_type: 0,
            effective_endurance: 0,
            right_slot: 0,
            arm_style: 0,
            effective_stats: [0; 5],
        }
    }

    fn to_json(&self) -> Value {
        if !self.known {
            return json!({"known": false, "reason": self.reason});
        }
        let inv: Vec<Value> = self
            .inventory
            .iter()
            .map(|&(id, qty)| json!({"id": id, "quantity": qty}))
            .collect();
        json!({
            "known": true,
            "runes": self.runes,
            "equipmentIds": self.equipment_ids,
            "inventory": inv,
            "keyInventory": self.key_inventory.to_json(),
            "storageKeyInventory": self.storage_key_inventory.to_json(),
            "effectIds": self.effect_ids,
            "weightType": self.weight_type,
            "effectiveEndurance": self.effective_endurance,
            "rightSlot": self.right_slot,
            "armStyle": self.arm_style,
            "effectiveStats": {
                "strength": self.effective_stats[0],
                "dexterity": self.effective_stats[1],
                "intelligence": self.effective_stats[2],
                "faith": self.effective_stats[3],
                "arcane": self.effective_stats[4]
            }
        })
    }
}

struct PendingSampleMsg {
    base: Value,
    flags: Vec<(u32, Option<bool>)>,
    prep: RawPreparation,
}

fn collect_needed_flag_blocks(
    r: &mut impl MemRead,
    manager: usize,
    divisor: u32,
    root: usize,
    needed_cats: &[u32],
    out: &mut HashMap<u32, usize>,
) {
    if divisor == 0 || divisor > 100_000 || needed_cats.is_empty() || !is_valid_ptr(root) {
        return;
    }
    let bytes_per_group = ((divisor + 7) / 8) as usize;
    let stride = r.read_u32(manager + 0x20).unwrap_or(0);
    let mode1_base = r.read_ptr(manager + 0x28).unwrap_or(0);
    let mut stack: Vec<(usize, usize, usize)> = Vec::with_capacity(64);
    stack.push((root, 0, needed_cats.len()));
    let mut visited = 0usize;
    while let Some((node, lo, hi)) = stack.pop() {
        if lo >= hi || !is_valid_ptr(node) || visited >= 16_384 {
            continue;
        }
        visited += 1;
        let Ok(is_nil) = r.read_u8(node + 0x19) else {
            continue;
        };
        if is_nil != 0 {
            continue;
        }
        let Ok(key) = r.read_u32(node + 0x20) else {
            continue;
        };
        let (left_hi, right_lo) = match needed_cats[lo..hi].binary_search(&key) {
            Ok(rel) => {
                let idx = lo + rel;
                let mode = r.read_u32(node + 0x28).unwrap_or(0);
                let block = match mode {
                    1 => {
                        let index = r.read_u32(node + 0x30).unwrap_or(u32::MAX);
                        if stride >= bytes_per_group as u32 && stride <= 100_000 && index <= 1_000_000 && is_valid_ptr(mode1_base) {
                            mode1_base.checked_add((stride as usize).saturating_mul(index as usize))
                        } else {
                            None
                        }
                    }
                    2 => r.read_ptr(node + 0x30).ok(),
                    _ => None,
                };
                if let Some(b) = block {
                    out.insert(key, b);
                }
                (idx, idx + 1)
            }
            Err(rel) => {
                let idx = lo + rel;
                (idx, idx)
            }
        };
        if right_lo < hi {
            if let Ok(right) = r.read_ptr(node + 0x10) {
                stack.push((right, right_lo, hi));
            }
        }
        if lo < left_hi {
            if let Ok(left) = r.read_ptr(node) {
                stack.push((left, lo, left_hi));
            }
        }
    }
}

#[derive(Default)]
struct FlagBlockCache {
    key: Option<(usize, usize, usize, u32, usize)>,
    refreshed_at: Option<Instant>,
    blocks: HashMap<u32, usize>,
}

fn read_event_flags_raw(
    r: &mut impl MemRead,
    flag_slot: usize,
    ids: &[u32],
    cache: Option<&mut FlagBlockCache>,
) -> (Vec<(u32, Option<bool>)>, Option<String>) {
    let mut out = Vec::with_capacity(ids.len());
    if ids.len() > MAX_FLAG_BATCH {
        return (out, Some(format!("Flag batch exceeds bound: {}", ids.len())));
    }
    let res = (|| -> Result<(), &'static str> {
        let manager = r.read_ptr(flag_slot)?;
        let header = r.read_ptr(manager + 0x38)?;
        let root = r.read_ptr(header + 8)?;
        let divisor = r.read_u32(manager + 0x1c)?;
        if divisor == 0 || divisor > 100_000 {
            for &id in ids {
                out.push((id, None));
            }
            return Ok(());
        }
        let cache_key = (manager, header, root, divisor, ids.len());
        let mut local_blocks: HashMap<u32, usize>;
        let blocks: &HashMap<u32, usize> = if let Some(c) = cache {
            let expired = c.refreshed_at.is_none_or(|t| t.elapsed() >= Duration::from_secs(5));
            if c.key != Some(cache_key) || expired {
                let mut cats: Vec<u32> = ids.iter().map(|&id| id / divisor).collect();
                cats.sort_unstable();
                cats.dedup();
                c.blocks.clear();
                c.blocks.reserve(cats.len());
                collect_needed_flag_blocks(r, manager, divisor, root, &cats, &mut c.blocks);
                c.key = Some(cache_key);
                c.refreshed_at = Some(Instant::now());
            }
            &c.blocks
        } else {
            let mut cats: Vec<u32> = ids.iter().map(|&id| id / divisor).collect();
            cats.sort_unstable();
            cats.dedup();
            local_blocks = HashMap::with_capacity(cats.len());
            collect_needed_flag_blocks(r, manager, divisor, root, &cats, &mut local_blocks);
            &local_blocks
        };
        let mut byte_cache: HashMap<(usize, usize), u8> = HashMap::with_capacity(ids.len() / 2 + 16);
        for &id in ids {
            let cat = id / divisor;
            let bit = id % divisor;
            let val = if let Some(&block) = blocks.get(&cat) {
                let off = (bit >> 3) as usize;
                let byte = if let Some(&b) = byte_cache.get(&(block, off)) {
                    Some(b)
                } else if let Ok(b) = r.read_u8(block + off) {
                    byte_cache.insert((block, off), b);
                    Some(b)
                } else {
                    None
                };
                byte.map(|b| (b & (1 << (7 - (bit & 7)))) != 0)
            } else {
                None
            };
            out.push((id, val));
        }
        if r.read_ptr(flag_slot)? != manager
            || r.read_ptr(manager + 0x38)? != header
            || r.read_ptr(header + 8)? != root
        {
            for pair in &mut out {
                pair.1 = None;
            }
        }
        Ok(())
    })();
    match res {
        Ok(()) => (out, None),
        Err(e) => {
            out.clear();
            for &id in ids {
                out.push((id, None));
            }
            (out, Some(e.to_string()))
        }
    }
}

#[cfg(test)]
fn read_event_flags(
    r: &mut impl MemRead,
    flag_slot: usize,
    ids: &[u32],
) -> (serde_json::Map<String, Value>, Option<String>) {
    let (raw, err) = read_event_flags_raw(r, flag_slot, ids, None);
    let mut out = serde_json::Map::with_capacity(raw.len());
    for (id, v) in raw {
        out.insert(id.to_string(), v.map(Value::Bool).unwrap_or(Value::Null));
    }
    (out, err)
}

fn read_key_goods_raw(r: &mut impl MemRead, equip: usize, hard_cap: i32) -> (RawKeyGoods, Option<(i32, i32)>) {
    let res = (|| -> Result<(RawKeyGoods, (i32, i32)), &'static str> {
        let cap = r.read_i32(equip + 0x1c)?;
        let count = r.read_i32(equip + 0x28)?;
        if cap < 0 || cap > hard_cap || count < 0 || count > cap {
            return Err("key_inventory_bounds_failed");
        }
        let mut items = Vec::with_capacity(count as usize);
        if count > 0 {
            let head = r.read_ptr(equip + 0x20)?;
            let rows = r.read_vec(head, (count as usize) * 24)?;
            for i in 0..(count as usize) {
                let id = u32::from_le_bytes([rows[i * 24 + 4], rows[i * 24 + 5], rows[i * 24 + 6], rows[i * 24 + 7]]);
                let qty = u32::from_le_bytes([rows[i * 24 + 8], rows[i * 24 + 9], rows[i * 24 + 10], rows[i * 24 + 11]]);
                if id != u32::MAX && id != 0 && qty > 0 && qty <= 9999 {
                    items.push((id, qty));
                }
            }
        }
        Ok((RawKeyGoods { known: true, reason: "", cap, count, items }, (cap, count)))
    })();
    match res {
        Ok((v, meta)) => (v, Some(meta)),
        Err(e) => (RawKeyGoods::err(e), None),
    }
}

fn read_preparation_state_raw(r: &mut impl MemRead, player_data: usize, player: usize) -> RawPreparation {
    let res = (|| -> Result<RawPreparation, &'static str> {
        let raw_eq = r.read_vec(player_data + 0x5f8, 88)?;
        let mut ids = [0u32; 22];
        for i in 0..22 {
            ids[i] = u32::from_le_bytes([raw_eq[i * 4], raw_eq[i * 4 + 1], raw_eq[i * 4 + 2], raw_eq[i * 4 + 3]]);
        }
        let runes = r.read_u32(player_data + 0x6c)?;
        if runes > 999_999_999 {
            return Err("rune_bounds_failed");
        }
        let equip = player_data + 0x2b0 + 0x158;
        let inventory = equip + 8;
        let head = r.read_ptr(inventory + 8)?;
        let count = r.read_i32(inventory + 0x10)?;
        if !(0..=4096).contains(&count) {
            return Err("inventory_bounds_failed");
        }
        let mut items = Vec::with_capacity(count as usize);
        if count > 0 {
            let rows = r.read_vec(head, (count as usize) * 24)?;
            for i in 0..(count as usize) {
                let id = u32::from_le_bytes([rows[i * 24 + 4], rows[i * 24 + 5], rows[i * 24 + 6], rows[i * 24 + 7]]);
                let qty = u32::from_le_bytes([rows[i * 24 + 8], rows[i * 24 + 9], rows[i * 24 + 10], rows[i * 24 + 11]]);
                if id != u32::MAX && id != 0 && qty > 0 && qty <= 9999 {
                    items.push((id, qty));
                }
            }
        }
        let (key_inv, key_meta) = read_key_goods_raw(r, equip, 384);
        let storage_key_inv = match r.read_ptr(player_data + 0x8d0) {
            Ok(sp) => read_key_goods_raw(r, sp, 128).0,
            Err(e) => RawKeyGoods::err(e),
        };
        if r.read_vec(player_data + 0x5f8, 88)? != raw_eq
            || r.read_ptr(inventory + 8)? != head
            || r.read_i32(inventory + 0x10)? != count
        {
            return Err("equipment_changed");
        }
        if let Some((cap, cnt)) = key_meta {
            if r.read_i32(equip + 0x1c)? != cap
                || r.read_i32(equip + 0x28)? != cnt
                || (cnt > 0 && r.read_ptr(equip + 0x20).is_err())
            {
                return Err("key_inventory_changed");
            }
        }
        let effects = r.read_vec(player_data + 0x1b8, 13 * 16)?;
        let effect_ids: Vec<u32> = (0..13)
            .map(|i| u32::from_le_bytes([effects[i * 16], effects[i * 16 + 1], effects[i * 16 + 2], effects[i * 16 + 3]]))
            .filter(|&x| x != 0 && x != u32::MAX)
            .collect();
        let ctrl = r.read_ptr(player + 0x58)?;
        let weight_type = r.read_i32(ctrl + 0x18c)?;
        let eff_end = r.read_i32(player_data + 0x290)?;
        let right_slot = r.read_i32(player_data + 0x2b0 + 0x6c + 8 + 8)?;
        let attrs = r.read_vec(player_data + 0x298, 20)?;
        let ai = |o: usize| i32::from_le_bytes([attrs[o], attrs[o + 1], attrs[o + 2], attrs[o + 3]]);
        let arm_style = r.read_i32(player_data + 0x2b0 + 0x6c + 8)?;
        Ok(RawPreparation {
            known: true,
            reason: "",
            runes,
            equipment_ids: ids,
            inventory: items,
            key_inventory: key_inv,
            storage_key_inventory: storage_key_inv,
            effect_ids,
            weight_type,
            effective_endurance: eff_end,
            right_slot,
            arm_style,
            effective_stats: [ai(0), ai(4), ai(8), ai(12), ai(16)],
        })
    })();
    res.unwrap_or_else(RawPreparation::err)
}

fn rebase_loot(src: &str, p: [f32; 3], cur: &str) -> Option<[f32; 3]> {
    if !valid_map_str(src) || !valid_map_str(cur) || p.iter().any(|v| !v.is_finite() || v.abs() > 50_000.0) {
        return None;
    }
    if src == cur {
        return Some(p);
    }
    if &src[..3] != &cur[..3] || !matches!(&src[..3], "m60" | "m61") {
        return None;
    }
    let a: Vec<i32> = src[1..].split('_').filter_map(|s| s.parse().ok()).collect();
    let b: Vec<i32> = cur[1..].split('_').filter_map(|s| s.parse().ok()).collect();
    if a.len() != 4 || b.len() != 4 || a[3] > 2 || b[3] > 2 {
        return None;
    }
    Some([
        p[0] + (a[1] as f32 + 0.5) * (1 << a[3]) as f32 * 256.0 - (b[1] as f32 + 0.5) * (1 << b[3]) as f32 * 256.0,
        p[1],
        p[2] + (a[2] as f32 + 0.5) * (1 << a[3]) as f32 * 256.0 - (b[2] as f32 + 0.5) * (1 << b[3]) as f32 * 256.0,
    ])
}

fn read_ground_loot(r: &mut impl MemRead, image: usize, hash: &str, map: &str, pos: [f32; 3]) -> Value {
    let t0 = Instant::now();
    let slot = image + known_rva(hash, 0x3d6bac0, 0x3d6eae0);
    let res = (|| -> Result<(Vec<(f32, Value)>, usize), &'static str> {
        let root = r.read_ptr_raw(slot)?;
        if root == 0 {
            return Err("ground_loot_not_loaded");
        }
        if !is_valid_ptr(root) {
            return Err("ground_loot_invalid_pointer");
        }
        let header = r.read_vec(root, 0x70)?;
        let mut rows: Vec<(f32, Value)> = Vec::new();
        let mut checks: Vec<(usize, u32, i32)> = Vec::new();
        let mut visited: HashSet<usize> = HashSet::new();
        for &(off, typ) in &[(0x20usize, 1u32), (0x30, 3), (0x40, 2), (0x50, 4)] {
            let head = u64::from_le_bytes(header[off..off + 8].try_into().unwrap()) as usize;
            let tail = u64::from_le_bytes(header[off + 8..off + 16].try_into().unwrap()) as usize;
            let mut node = head;
            let mut prior = 0usize;
            while node != 0 {
                if !is_valid_ptr(node) || !visited.insert(node) {
                    return Err("ground_loot_list_changed");
                }
                if visited.len() > 4096 {
                    return Err("ground_loot_capacity_exceeded");
                }
                if t0.elapsed() > Duration::from_millis(150) {
                    return Err("ground_loot_read_timeout");
                }
                let b = r.read_vec(node, 0x108)?;
                let prev = u64::from_le_bytes(b[8..16].try_into().unwrap()) as usize;
                let id = u32::from_le_bytes(b[0x20..0x24].try_into().unwrap());
                let count = i32::from_le_bytes(b[0x60..0x64].try_into().unwrap());
                if prev != prior || (id & 15) != typ || !(0..=10).contains(&count) {
                    return Err("ground_loot_identity_changed");
                }
                let tile = u32::from_le_bytes(b[0x38..0x3c].try_into().unwrap()) as i32;
                let src_map = format_map(tile);
                let p = [
                    f32::from_le_bytes(b[0x3c..0x40].try_into().unwrap()),
                    f32::from_le_bytes(b[0x40..0x44].try_into().unwrap()),
                    f32::from_le_bytes(b[0x44..0x48].try_into().unwrap()),
                ];
                let max_dsq = if typ == 2 { 220.0 * 220.0 } else { 80.0 * 80.0 };
                if count > 0 {
                    if let Some(local) = rebase_loot(&src_map, p, map) {
                        let dsq = (local[0] - pos[0]).powi(2) + (local[1] - pos[1]).powi(2) + (local[2] - pos[2]).powi(2);
                        if dsq <= max_dsq {
                            let mut items = Vec::with_capacity(count as usize);
                            for i in 0..(count as usize) {
                                let iid = u32::from_le_bytes(b[0x64 + i * 16..0x68 + i * 16].try_into().unwrap());
                                let qty = u32::from_le_bytes(b[0x68 + i * 16..0x6c + i * 16].try_into().unwrap());
                                if iid == u32::MAX || qty == 0 || qty > 9999 {
                                    return Err("ground_loot_item_record_invalid");
                                }
                                items.push(json!({"id": iid, "quantity": qty}));
                            }
                            let src = match typ {
                                2 => "enemy_drop",
                                3 => "fixed",
                                4 => "asset_drop",
                                _ => "unknown_drop",
                            };
                            let flag = u32::from_le_bytes(b[0x28..0x2c].try_into().unwrap());
                            rows.push((
                                dsq,
                                json!({
                                    "id": format!("ground:{typ}:{id}"),
                                    "source": src,
                                    "map": src_map,
                                    "position": p,
                                    "flag": flag.to_string(),
                                    "items": items
                                }),
                            ));
                            checks.push((node, id, count));
                        }
                    }
                }
                prior = node;
                node = u64::from_le_bytes(b[0..8].try_into().unwrap()) as usize;
            }
            if prior != tail || r.read_ptr_raw(root + off)? != head || r.read_ptr_raw(root + off + 8)? != prior {
                return Err("ground_loot_list_changed");
            }
        }
        if r.read_ptr_raw(slot)? != root {
            return Err("ground_loot_root_changed");
        }
        for (at, id, cnt) in checks {
            if r.read_u32(at + 0x20)? != id || r.read_i32(at + 0x60)? != cnt {
                return Err("ground_loot_identity_changed");
            }
        }
        Ok((rows, visited.len()))
    })();
    let ms = t0.elapsed().as_secs_f64() * 1000.0;
    match res {
        Ok((mut rows, visited)) => {
            rows.sort_by(|a, b| a.0.total_cmp(&b.0));
            let cands = rows.len();
            let entries: Vec<Value> = rows.into_iter().take(64).map(|(_, v)| v).collect();
            json!({
                "known": true,
                "state": if cands > 64 { "nearest_64" } else { "ready" },
                "entries": entries,
                "candidates": cands,
                "visited": visited,
                "readMs": ms
            })
        }
        Err(e) => json!({
            "known": false,
            "state": e,
            "entries": [],
            "candidates": 0,
            "visited": 0,
            "readMs": ms
        }),
    }
}

fn read_geometry_pickups(r: &mut impl MemRead, geo_global: usize) -> Result<HashSet<String>, &'static str> {
    if geo_global == 0 {
        return Err("geometry_global_missing");
    }
    let manager = r.read_ptr(geo_global)?;
    let count = r.read_u64(manager + 0x189d0)? as usize;
    if count > 6300 {
        return Err("geometry_tile_count_invalid");
    }
    let mut result = HashSet::new();
    if count == 0 {
        return Ok(result);
    }
    let vector = r.read_vec(manager + 8, count * 16)?;
    for i in 0..count {
        let tile = u32::from_le_bytes(vector[i * 16..i * 16 + 4].try_into().unwrap());
        let block = u64::from_le_bytes(vector[i * 16 + 8..i * 16 + 16].try_into().unwrap()) as usize;
        let area = tile >> 24;
        if !(10..=61).contains(&area) || !is_valid_ptr(block) {
            return Err("invalid_geometry_tile");
        }
        let n = r.read_u32(block + 8)? as usize;
        if n > 100_000 {
            return Err("geometry_record_count_invalid");
        }
        if n == 0 {
            continue;
        }
        let rows = r.read_vec(block + 16, n * 8)?;
        let map = format_map(tile as i32);
        for j in 0..n {
            let b = j * 8;
            let low = rows[b + 1];
            if low != 0 && low != 128 {
                continue;
            }
            let instance = (u16::from_le_bytes([rows[b + 2], rows[b + 3]]) as u32) * 2 + ((low >> 7) as u32);
            let model = u32::from_le_bytes(rows[b + 4..b + 8].try_into().unwrap());
            if !(9000..=99999).contains(&instance) || !(10_000_000..=11_000_000).contains(&model) {
                continue;
            }
            result.insert(format!("{map}:{model}:{instance}"));
        }
        if r.read_u32(block + 8)? as usize != n {
            return Err("geometry_records_changed");
        }
    }
    if r.read_ptr(geo_global)? != manager || r.read_u64(manager + 0x189d0)? as usize != count {
        return Err("geometry_root_changed");
    }
    Ok(result)
}

fn live_geom_collected(alive: u8, pickup: u8) -> Option<bool> {
    if (pickup & 0x10) != 0 {
        return Some(true);
    }
    if (alive & 0x7c) != 0x7c {
        return None;
    }
    Some((alive & 0x02) == 0)
}

fn valid_geom_vector(begin: usize, end: usize) -> bool {
    begin >= 0x10000 && end >= begin && (end - begin) % 8 == 0 && (end - begin) / 8 <= 50_000
}

fn find_geom_block(r: &mut impl MemRead, live_global: usize, map: &str) -> Result<(usize, usize, usize), &'static str> {
    let parts: Vec<u32> = map[1..].split('_').filter_map(|s| s.parse().ok()).collect();
    if parts.len() != 4 || parts.iter().any(|&x| x > 255) {
        return Err("invalid_geom_map");
    }
    let key = (parts[0] << 24) | (parts[1] << 16) | (parts[2] << 8) | parts[3];
    let manager = r.read_ptr(live_global)?;
    let head = r.read_ptr(manager + 0x20)?;
    if r.read_u64(manager + 0x28)? > 1000 {
        return Err("geom_map_count_invalid");
    }
    let mut cursor = r.read_ptr_raw(head + 8)?;
    let mut block = 0usize;
    let mut seen = HashSet::new();
    for _ in 0..64 {
        if !is_valid_ptr(cursor) || cursor == head || !seen.insert(cursor) {
            break;
        }
        let n = r.read_vec(cursor, 0x30)?;
        if n[0x19] != 0 {
            break;
        }
        let found = u32::from_le_bytes(n[0x20..0x24].try_into().unwrap());
        if found == key {
            block = u64::from_le_bytes(n[0x28..0x30].try_into().unwrap()) as usize;
            break;
        }
        let next_off = if key < found { 0 } else { 16 };
        cursor = u64::from_le_bytes(n[next_off..next_off + 8].try_into().unwrap()) as usize;
    }
    Ok((manager, block, key as usize))
}

#[derive(Deserialize)]
struct GeoNode {
    id: String,
    map: String,
    part: String,
    instance: i32,
}

#[derive(Deserialize)]
#[serde(rename_all = "camelCase")]
struct AnimCatalog {
    schema_version: u32,
    passages: Vec<AnimNode>,
}

#[derive(Deserialize)]
#[serde(rename_all = "camelCase")]
struct AnimNode {
    id: String,
    map: String,
    asset_part: String,
    instance: i32,
    model_node: usize,
    msb_position: [f32; 3],
    minimum_clear_rise: f32,
    maximum_rise: f32,
    matrix_count_maximum: i32,
    rest_tolerance: f32,
}

fn read_rtti_name(r: &mut impl MemRead, at: usize, base: usize, mod_size: usize) -> Result<String, &'static str> {
    let vf = r.read_ptr(at)?;
    if vf < base || vf >= base + mod_size {
        return Err("vtable_outside_exe");
    }
    let col = r.read_ptr(vf - 8)?;
    let desc = r.read_vec(col, 24)?;
    if i32::from_le_bytes(desc[0..4].try_into().unwrap()) != 1 {
        return Err("rtti_layout_unsupported");
    }
    let type_rva = u32::from_le_bytes(desc[12..16].try_into().unwrap()) as usize;
    if type_rva >= mod_size.saturating_sub(160) {
        return Err("rtti_outside_exe");
    }
    let raw = r.read_vec(base + type_rva + 16, 128)?;
    let end = raw.iter().position(|&b| b == 0).unwrap_or(raw.len());
    Ok(String::from_utf8_lossy(&raw[..end]).into_owned())
}

fn decode_anim_pose(n: &AnimNode, root: &[f32], pose: &[f32]) -> Value {
    if root.len() != 16 || pose.len() != 12 || root.iter().chain(pose.iter()).any(|v| !v.is_finite() || v.abs() > 1_000_000.0) {
        return json!({"id": n.id, "map": n.map, "state": "unknown", "reason": "invalid_pose_matrix"});
    }
    if (root[15] - 1.0).abs() > 0.001 || (root[3].abs() + root[7].abs() + root[11].abs()) > 0.001 {
        return json!({"id": n.id, "map": n.map, "state": "unknown", "reason": "invalid_root_matrix"});
    }
    for row in 0..3 {
        let mut norm = 0.0f32;
        for col in 0..3 {
            if (pose[row * 4 + col] - root[col * 4 + row]).abs() > 0.025 {
                return json!({"id": n.id, "map": n.map, "state": "unknown", "reason": "unexpected_asset_rotation_or_scale"});
            }
            norm += root[col * 4 + row] * root[col * 4 + row];
        }
        if (norm - 1.0).abs() > 0.025 {
            return json!({"id": n.id, "map": n.map, "state": "unknown", "reason": "non_rigid_asset_basis"});
        }
        for s in (row + 1)..3 {
            let mut dot = 0.0f32;
            for col in 0..3 {
                dot += root[col * 4 + row] * root[col * 4 + s];
            }
            if dot.abs() > 0.025 {
                return json!({"id": n.id, "map": n.map, "state": "unknown", "reason": "non_orthogonal_asset_basis"});
            }
        }
    }
    let dx = pose[3] - root[12];
    let rise = pose[7] - root[13];
    let dz = pose[11] - root[14];
    if dx.abs() > 0.1 || dz.abs() > 0.1 || rise < -0.2 || rise > n.maximum_rise {
        return json!({"id": n.id, "map": n.map, "state": "unknown", "reason": "pose_outside_source_bound_motion"});
    }
    let st = if rise >= n.minimum_clear_rise {
        "clear"
    } else if rise.abs() <= n.rest_tolerance {
        "blocked"
    } else {
        "moving"
    };
    json!({"id": n.id, "map": n.map, "state": st, "rise": rise})
}

#[derive(Deserialize)]
#[serde(rename_all = "camelCase")]
struct TrackedCatalog {
    schema_version: u32,
    targets: Vec<TrackedNode>,
}

#[derive(Clone, Deserialize)]
#[serde(rename_all = "camelCase")]
struct TrackedNode {
    step_id: String,
    world: String,
    #[allow(dead_code)]
    map: String,
    primary_entity_id: u32,
    primary_npc_id: i32,
    #[serde(default)]
    fallback_entity_id: Option<u32>,
    #[serde(default)]
    fallback_npc_id: Option<i32>,
    corridor_min: [f32; 3],
    corridor_max: [f32; 3],
    #[serde(default)]
    status: String,
}

fn same_world(world: &str, cur_map: &str) -> bool {
    cur_map.len() == 12
        && world.len() == 12
        && (world == cur_map
            || (world == "m60_00_00_00" && cur_map.starts_with("m60_"))
            || (world == "m61_00_00_00" && cur_map.starts_with("m61_")))
}

fn to_world_coords(cur_map: &str, block: [f32; 3]) -> Option<[f32; 3]> {
    if !(cur_map.starts_with("m60_") || cur_map.starts_with("m61_")) {
        return Some(block);
    }
    let parts: Vec<i32> = cur_map[1..].split('_').filter_map(|s| s.parse().ok()).collect();
    if parts.len() != 4 {
        return None;
    }
    let lod = if parts[3] >= 16 { parts[3] & 15 } else { parts[3] };
    if lod > 2 {
        return None;
    }
    let scale = (1 << lod) as f32;
    let ox = (parts[1] as f32 + 0.5) * scale * 256.0 - 128.0;
    let oz = (parts[2] as f32 + 0.5) * scale * 256.0 - 128.0;
    Some([block[0] + ox, block[1], block[2] + oz])
}

fn collect_non_empty_chr_sets(r: &mut impl MemRead, world: usize) -> Vec<(usize, usize)> {
    let mut out = Vec::with_capacity(16);
    let open = world + OPEN_FIELD_CHR_SET_OFF;
    if let (Ok(head), Ok(size)) = (r.read_ptr(open + CHR_SET_ENTITY_MAP_OFF + 0x08), r.read_u64(open + CHR_SET_ENTITY_MAP_OFF + 0x10)) {
        if size > 0 && size <= 50_000 {
            out.push((open, head));
        }
    }
    let count = r.read_u32(world + CHR_SET_HOLDER_COUNT_OFF).unwrap_or(0).min(MAX_CHR_SETS as u32) as usize;
    if count > 0 {
        if let Ok(ptrs) = r.read_vec(world + CHR_SETS_OFF, count * 8) {
            for i in 0..count {
                let cs = u64::from_le_bytes(ptrs[i * 8..i * 8 + 8].try_into().unwrap()) as usize;
                if !is_valid_ptr(cs) || cs == open || out.iter().any(|&(s, _)| s == cs) {
                    continue;
                }
                if let (Ok(head), Ok(size)) = (r.read_ptr(cs + CHR_SET_ENTITY_MAP_OFF + 0x08), r.read_u64(cs + CHR_SET_ENTITY_MAP_OFF + 0x10)) {
                    if size > 0 && size <= 50_000 {
                        out.push((cs, head));
                    }
                }
            }
        }
    }
    out
}

fn find_entry_in_chr_set_cached(r: &mut impl MemRead, head: usize, entity_id: u32) -> Result<usize, &'static str> {
    let mut cursor = r.read_ptr_raw(head + 0x08)?;
    let mut seen = [0usize; 64];
    let mut depth = 0usize;
    while depth < 64 {
        if !is_valid_ptr(cursor) || cursor == head || seen[..depth].contains(&cursor) {
            break;
        }
        seen[depth] = cursor;
        depth += 1;
        let node = r.read_vec(cursor, 0x30)?;
        if node[0x19] != 0 {
            break;
        }
        let key = u32::from_le_bytes(node[0x20..0x24].try_into().unwrap());
        if key == entity_id {
            return Ok(u64::from_le_bytes(node[0x28..0x30].try_into().unwrap()) as usize);
        }
        let next_off = if entity_id < key { 0 } else { 16 };
        cursor = u64::from_le_bytes(node[next_off..next_off + 8].try_into().unwrap()) as usize;
    }
    Ok(0)
}

fn try_read_entity_state_cached(
    r: &mut impl MemRead,
    chr_sets: &[(usize, usize)],
    entity_id: u32,
    npc_id: i32,
) -> (Option<[f32; 3]>, bool, &'static str) {
    let mut entry = 0usize;
    for &(_, head) in chr_sets {
        if let Ok(e) = find_entry_in_chr_set_cached(r, head, entity_id) {
            if is_valid_ptr(e) {
                entry = e;
                break;
            }
        }
    }
    if !is_valid_ptr(entry) {
        return (None, false, "entity_not_loaded");
    }
    let Ok(eb) = r.read_vec(entry, 0x10) else { return (None, false, "entry_unreadable"); };
    let chr = u64::from_le_bytes(eb[0..8].try_into().unwrap()) as usize;
    let load_status = eb[8];
    if !is_valid_ptr(chr) {
        return (None, false, "chr_ins_null");
    }
    if load_status == 0 || load_status > 4 {
        return (None, false, "chr_not_active");
    }
    if r.read_u32(chr + CHR_INS_EVENT_ENTITY_ID_OFF).ok() != Some(entity_id) {
        return (None, false, "entity_id_mismatch");
    }
    if r.read_i32(chr + CHR_INS_NPC_ID_OFF).ok() != Some(npc_id) {
        return (None, false, "npc_id_mismatch");
    }
    let Ok(modules) = r.read_ptr(chr + CHR_INS_MODULES_OFF) else { return (None, false, "chr_modules_unavailable"); };
    let data_mod = r.read_ptr_raw(modules + MODULES_DATA_OFF).unwrap_or(0);
    let mut is_dead = false;
    if is_valid_ptr(data_mod) {
        if r.read_ptr_raw(data_mod + DATA_OWNER_OFF).ok() != Some(chr) {
            return (None, false, "chr_data_owner_mismatch");
        }
        let Ok(hp) = r.read_i32(data_mod + DATA_HP_OFF) else { return (None, false, "chr_hp_unreadable"); };
        let Ok(max_hp) = r.read_i32(data_mod + DATA_MAX_HP_OFF) else { return (None, false, "chr_hp_unreadable"); };
        if !(0..=5_000_000).contains(&max_hp) || hp < -1_000_000 || hp > max_hp + 100_000 {
            return (None, false, "chr_hp_invalid");
        }
        is_dead = max_hp > 0 && hp <= 0;
    }
    let physics = r.read_ptr_raw(modules + MODULES_PHYSICS_OFF).unwrap_or(0);
    if !is_valid_ptr(physics) {
        if is_dead {
            if let Ok(chk) = r.read_vec(entry, 0x10) {
                if u64::from_le_bytes(chk[0..8].try_into().unwrap()) as usize == chr
                    && chk[8] == load_status
                    && r.read_u32(chr + CHR_INS_EVENT_ENTITY_ID_OFF).ok() == Some(entity_id)
                    && r.read_ptr_raw(chr + CHR_INS_MODULES_OFF).ok() == Some(modules)
                    && r.read_ptr_raw(modules + MODULES_DATA_OFF).ok() == Some(data_mod)
                    && r.read_ptr_raw(data_mod + DATA_OWNER_OFF).ok() == Some(chr)
                {
                    return (None, true, "");
                }
            }
            return (None, false, "chr_snapshot_changed");
        }
        return (None, false, "chr_physics_unavailable");
    }
    if r.read_ptr_raw(physics + PHYSICS_OWNER_OFF).ok() != Some(chr) {
        return (None, false, "chr_physics_owner_mismatch");
    }
    let Ok(havok) = r.read_vec3(physics + PHYSICS_POSITION_OFF) else { return (None, false, "tracked_position_invalid"); };
    let Ok(chk) = r.read_vec(entry, 0x10) else { return (None, false, "chr_snapshot_changed"); };
    if u64::from_le_bytes(chk[0..8].try_into().unwrap()) as usize != chr
        || chk[8] != load_status
        || r.read_u32(chr + CHR_INS_EVENT_ENTITY_ID_OFF).ok() != Some(entity_id)
        || r.read_ptr_raw(chr + CHR_INS_MODULES_OFF).ok() != Some(modules)
        || (is_valid_ptr(data_mod) && (r.read_ptr_raw(modules + MODULES_DATA_OFF).ok() != Some(data_mod) || r.read_ptr_raw(data_mod + DATA_OWNER_OFF).ok() != Some(chr)))
        || r.read_ptr_raw(modules + MODULES_PHYSICS_OFF).ok() != Some(physics)
        || r.read_ptr_raw(physics + PHYSICS_OWNER_OFF).ok() != Some(chr)
    {
        return (None, false, "chr_snapshot_changed");
    }
    (Some(havok), is_dead, "")
}

#[derive(Clone, Debug)]
struct NearbyRequest {
    id: String,
    radius: f32,
    max_count: usize,
}

fn world_for_map(map: &str) -> String {
    if map.starts_with("m60_") {
        "m60_00_00_00".to_string()
    } else if map.starts_with("m61_") {
        "m61_00_00_00".to_string()
    } else {
        map.to_string()
    }
}

fn load_auto_enemy_nodes_from_json(
    wmt_text: &str,
    atlas_text: &str,
    explicit_ids: &HashSet<String>,
) -> Vec<TrackedNode> {
    let Ok(wmt) = serde_json::from_str::<Value>(wmt_text) else {
        return Vec::new();
    };
    let Some(targets) = wmt.get("targets").and_then(|v| v.as_array()) else {
        return Vec::new();
    };
    let mut seen_steps: HashSet<String> = explicit_ids.clone();
    let mut candidates: Vec<(String, String, [f32; 3], String, String)> = Vec::new();
    let mut needed_records: HashSet<String> = HashSet::new();
    let mut needed_actors: HashSet<String> = HashSet::new();
    for t in targets {
        let sid = t.get("stepId").and_then(|v| v.as_str()).unwrap_or("");
        let mp = t.get("map").and_then(|v| v.as_str()).unwrap_or("");
        let src = t.get("sourceId").and_then(|v| v.as_str()).unwrap_or("");
        let kind = t.get("kind").and_then(|v| v.as_str()).unwrap_or("");
        if sid.is_empty() || mp.len() != 12 || seen_steps.contains(sid) {
            continue;
        }
        let is_enemy = src.contains(":enemy:")
            || (src.contains(":actor:") && (kind == "item" || kind == "enemy-guaranteed"));
        if !is_enemy {
            continue;
        }
        let Some(pos_arr) = t.get("position").and_then(|v| v.as_array()) else {
            continue;
        };
        if pos_arr.len() != 3 {
            continue;
        }
        let pos = [
            pos_arr[0].as_f64().unwrap_or(f64::NAN) as f32,
            pos_arr[1].as_f64().unwrap_or(f64::NAN) as f32,
            pos_arr[2].as_f64().unwrap_or(f64::NAN) as f32,
        ];
        if pos.iter().any(|v| !v.is_finite()) {
            continue;
        }
        let parts: Vec<&str> = src.split(':').collect();
        let actor_key = if parts.len() >= 3 {
            parts[..3].join(":")
        } else {
            src.to_string()
        };
        seen_steps.insert(sid.to_string());
        needed_records.insert(src.to_string());
        needed_actors.insert(actor_key.clone());
        candidates.push((sid.to_string(), mp.to_string(), pos, src.to_string(), actor_key));
    }
    if candidates.is_empty() {
        return Vec::new();
    }
    let Ok(atlas) = serde_json::from_str::<Value>(atlas_text) else {
        return Vec::new();
    };
    let mut entity_map: HashMap<String, (u32, i32)> = HashMap::new();
    if let Some(recs) = atlas.get("records").and_then(|v| v.as_array()) {
        for r in recs {
            let id = r.get("id").and_then(|v| v.as_str()).unwrap_or("");
            if !needed_records.contains(id) {
                continue;
            }
            let ent = r.get("entity").and_then(|v| v.as_u64()).unwrap_or(0) as u32;
            let npc = r.get("npc").and_then(|v| v.as_i64()).unwrap_or(0) as i32;
            if ent > 0 && npc > 0 {
                entity_map.insert(id.to_string(), (ent, npc));
            }
        }
    }
    if let Some(acts) = atlas.get("actors").and_then(|v| v.as_array()) {
        for a in acts {
            let id = a.get("id").and_then(|v| v.as_str()).unwrap_or("");
            if !needed_actors.contains(id) || entity_map.contains_key(id) {
                continue;
            }
            let ent = a.get("entity").and_then(|v| v.as_u64()).unwrap_or(0) as u32;
            let npc = a.get("npc").and_then(|v| v.as_i64()).unwrap_or(0) as i32;
            if ent > 0 && npc > 0 {
                entity_map.insert(id.to_string(), (ent, npc));
            }
        }
    }
    let mut built = Vec::with_capacity(candidates.len());
    for (sid, mp, pos, src, actor_key) in candidates {
        let Some(&(ent, npc)) = entity_map.get(&src).or_else(|| entity_map.get(&actor_key)) else {
            continue;
        };
        let Some(wp) = to_world_coords(&mp, pos) else {
            continue;
        };
        built.push(TrackedNode {
            step_id: sid,
            world: world_for_map(&mp),
            map: mp,
            primary_entity_id: ent,
            primary_npc_id: npc,
            fallback_entity_id: None,
            fallback_npc_id: None,
            corridor_min: [wp[0] - 220.0, wp[1] - 90.0, wp[2] - 220.0],
            corridor_max: [wp[0] + 220.0, wp[1] + 90.0, wp[2] + 220.0],
            status: "released".to_string(),
        });
    }
    built
}

fn collect_chr_set_entries(
    r: &mut impl MemRead,
    chr_set: usize,
    entries: &mut Vec<usize>,
    seen_entries: &mut HashSet<usize>,
) {
    if !is_valid_ptr(chr_set) {
        return;
    }
    let map_base = chr_set + CHR_SET_ENTITY_MAP_OFF;
    let Ok(head) = r.read_ptr(map_base + 0x08) else {
        return;
    };
    let Ok(size) = r.read_u64(map_base + 0x10) else {
        return;
    };
    if size == 0 || size > 50_000 {
        return;
    }
    let Ok(root) = r.read_ptr(head + 0x08) else {
        return;
    };
    if root == head {
        return;
    }
    let mut stack = vec![root];
    let mut seen_nodes = HashSet::new();
    while let Some(cur) = stack.pop() {
        if seen_nodes.len() >= 50_000 || entries.len() >= 100_000 {
            break;
        }
        if !is_valid_ptr(cur) || cur == head || !seen_nodes.insert(cur) {
            continue;
        }
        let Ok(node) = r.read_vec(cur, 0x30) else {
            continue;
        };
        if node[0x19] != 0 {
            continue;
        }
        let entry = u64::from_le_bytes(node[0x28..0x30].try_into().unwrap()) as usize;
        if is_valid_ptr(entry) && seen_entries.insert(entry) {
            entries.push(entry);
        }
        let left = u64::from_le_bytes(node[0x00..0x08].try_into().unwrap()) as usize;
        let right = u64::from_le_bytes(node[0x10..0x18].try_into().unwrap()) as usize;
        if is_valid_ptr(right) && right != head {
            stack.push(right);
        }
        if is_valid_ptr(left) && left != head {
            stack.push(left);
        }
    }
}

fn round2(v: f32) -> f64 {
    ((v as f64) * 100.0).round() / 100.0
}

fn dump_nearby_entities(
    r: &mut impl MemRead,
    world: usize,
    cur_map: &str,
    player_block: [f32; 3],
    ref_havok: [f32; 3],
    max_radius: f32,
    max_count: usize,
    request_id: &str,
) -> Value {
    let radius = if max_radius.is_finite() {
        max_radius.clamp(10.0, 500.0)
    } else {
        200.0
    };
    let cap = max_count.clamp(1, 256);
    let p_world = to_world_coords(cur_map, player_block).unwrap_or(player_block);
    let mut entry_ptrs = Vec::new();
    let mut seen_entries = HashSet::new();
    let mut visited_sets = HashSet::new();
    let open_set = world + OPEN_FIELD_CHR_SET_OFF;
    if visited_sets.insert(open_set) {
        collect_chr_set_entries(r, open_set, &mut entry_ptrs, &mut seen_entries);
    }
    let count = r.read_u32(world + CHR_SET_HOLDER_COUNT_OFF).unwrap_or(0).min(MAX_CHR_SETS as u32) as usize;
    if count > 0 {
        if let Ok(ptrs) = r.read_vec(world + CHR_SETS_OFF, count * 8) {
            for i in 0..count {
                let cs = u64::from_le_bytes(ptrs[i * 8..i * 8 + 8].try_into().unwrap()) as usize;
                if !is_valid_ptr(cs) || !visited_sets.insert(cs) {
                    continue;
                }
                collect_chr_set_entries(r, cs, &mut entry_ptrs, &mut seen_entries);
            }
        }
    }
    let mut seen_chr = HashSet::new();
    let mut found: Vec<(f32, Value)> = Vec::new();
    let mut scanned = 0usize;
    for entry in entry_ptrs {
        scanned += 1;
        let Ok(eb) = r.read_vec(entry, 0x10) else {
            continue;
        };
        let chr = u64::from_le_bytes(eb[0..8].try_into().unwrap()) as usize;
        let load_status = eb[8];
        if !is_valid_ptr(chr) || load_status == 0 || load_status > 4 || !seen_chr.insert(chr) {
            continue;
        }
        let Ok(eid) = r.read_u32(chr + CHR_INS_EVENT_ENTITY_ID_OFF) else {
            continue;
        };
        let Ok(npc_id) = r.read_i32(chr + CHR_INS_NPC_ID_OFF) else {
            continue;
        };
        if !(0..=99_999_999).contains(&npc_id) {
            continue;
        }
        let Ok(modules) = r.read_ptr(chr + CHR_INS_MODULES_OFF) else {
            continue;
        };
        let mut hp: Option<i32> = None;
        let mut max_hp: Option<i32> = None;
        let mut is_dead = false;
        if let Ok(data_mod) = r.read_ptr(modules + MODULES_DATA_OFF) {
            if r.read_ptr_raw(data_mod + DATA_OWNER_OFF).ok() == Some(chr) {
                if let (Ok(h), Ok(mh)) = (r.read_i32(data_mod + DATA_HP_OFF), r.read_i32(data_mod + DATA_MAX_HP_OFF)) {
                    if (0..=5_000_000).contains(&mh) && h >= -1_000_000 && h <= mh + 100_000 {
                        hp = Some(h);
                        max_hp = Some(mh);
                        is_dead = mh > 0 && h <= 0;
                    }
                }
            }
        }
        let Ok(physics) = r.read_ptr(modules + MODULES_PHYSICS_OFF) else {
            continue;
        };
        if r.read_ptr_raw(physics + PHYSICS_OWNER_OFF).ok() != Some(chr) {
            continue;
        }
        let Ok(havok) = r.read_vec3(physics + PHYSICS_POSITION_OFF) else {
            continue;
        };
        let Ok(ec) = r.read_vec(entry, 0x10) else {
            continue;
        };
        if u64::from_le_bytes(ec[0..8].try_into().unwrap()) as usize != chr
            || ec[8] != load_status
            || r.read_u32(chr + CHR_INS_EVENT_ENTITY_ID_OFF).ok() != Some(eid)
            || r.read_ptr_raw(chr + CHR_INS_MODULES_OFF).ok() != Some(modules)
            || r.read_ptr_raw(modules + MODULES_PHYSICS_OFF).ok() != Some(physics)
            || r.read_ptr_raw(physics + PHYSICS_OWNER_OFF).ok() != Some(chr)
        {
            continue;
        }
        let block = [
            player_block[0] + (havok[0] - ref_havok[0]),
            player_block[1] + (havok[1] - ref_havok[1]),
            player_block[2] + (havok[2] - ref_havok[2]),
        ];
        let Some(wp) = to_world_coords(cur_map, block) else {
            continue;
        };
        let dx = wp[0] - p_world[0];
        let dy = wp[1] - p_world[1];
        let dz = wp[2] - p_world[2];
        let dist = (dx * dx + dy * dy + dz * dz).sqrt();
        if !dist.is_finite() || dist > radius {
            continue;
        }
        found.push((
            dist,
            json!({
                "entityId": eid,
                "npcId": npc_id,
                "hp": hp,
                "maxHp": max_hp,
                "isDead": is_dead,
                "loadStatus": load_status,
                "map": cur_map,
                "worldPosition": [round2(wp[0]), round2(wp[1]), round2(wp[2])],
                "distanceM": round2(dist)
            }),
        ));
    }
    found.sort_by(|a, b| a.0.total_cmp(&b.0));
    let truncated = found.len() > cap;
    let entities: Vec<Value> = found.into_iter().take(cap).map(|(_, v)| v).collect();
    json!({
        "schema": "nearby-entities/v1",
        "id": request_id,
        "at": now_rfc3339_utc(),
        "map": cur_map,
        "playerWorld": [round2(p_world[0]), round2(p_world[1]), round2(p_world[2])],
        "radius": radius,
        "scanned": scanned,
        "truncated": truncated,
        "entities": entities
    })
}

// ---------------------------------------------------------------------------
// Background pipe server & watch config state
// ---------------------------------------------------------------------------

struct TelemetryConfig {
    flags: Vec<u32>,
    geo_ids: Vec<String>,
    geo_nodes_ordered: Vec<(String, String, String, i32)>,
    anim_nodes: Vec<AnimNode>,
    tracked_nodes: Vec<TrackedNode>,
    auto_enemy_nodes: Vec<TrackedNode>,
}

impl Default for TelemetryConfig {
    fn default() -> Self {
        Self {
            flags: BASE_FLAGS.to_vec(),
            geo_ids: Vec::new(),
            geo_nodes_ordered: Vec::new(),
            anim_nodes: Vec::new(),
            tracked_nodes: Vec::new(),
            auto_enemy_nodes: Vec::new(),
        }
    }
}

struct SharedState {
    globals: Option<ResolvedGlobals>,
    config: std::sync::Arc<TelemetryConfig>,
    clients: Vec<(u64, SyncSender<String>)>,
    next_client_id: u64,
    attachment_json: String,
    pending_nearby_req: Option<NearbyRequest>,
    nearby_tx: Option<SyncSender<String>>,
    sample_tx: Option<SyncSender<PendingSampleMsg>>,
    log_root: Option<PathBuf>,
}

fn shared() -> &'static Mutex<SharedState> {
    static S: OnceLock<Mutex<SharedState>> = OnceLock::new();
    S.get_or_init(|| {
        Mutex::new(SharedState {
            globals: None,
            config: std::sync::Arc::new(TelemetryConfig::default()),
            clients: Vec::new(),
            next_client_id: 1,
            attachment_json: String::new(),
            pending_nearby_req: None,
            nearby_tx: None,
            sample_tx: None,
            log_root: None,
        })
    })
}

fn format_rfc3339_utc(unix_secs: u64, millis: u32) -> String {
    // Howard Hinnant civil_from_days (zero external crate)
    let z = (unix_secs / 86_400) as i64 + 719_468;
    let era = if z >= 0 { z } else { z - 146_096 } / 146_097;
    let doe = (z - era * 146_097) as u64;
    let yoe = (doe - doe / 1460 + doe / 36_524 - doe / 146_096) / 365;
    let y = yoe as i64 + era * 400;
    let doy = doe - (365 * yoe + yoe / 4 - yoe / 100);
    let mp = (5 * doy + 2) / 153;
    let d = doy - (153 * mp + 2) / 5 + 1;
    let m = if mp < 10 { mp + 3 } else { mp - 9 };
    let year = if m <= 2 { y + 1 } else { y };
    let tod = unix_secs % 86_400;
    let hh = tod / 3600;
    let mm = (tod % 3600) / 60;
    let ss = tod % 60;
    format!("{year:04}-{m:02}-{d:02}T{hh:02}:{mm:02}:{ss:02}.{millis:03}Z")
}

fn now_rfc3339_utc() -> String {
    let dur = SystemTime::now().duration_since(UNIX_EPOCH).unwrap_or_default();
    format_rfc3339_utc(dur.as_secs(), dur.subsec_millis())
}

fn current_process_start_iso() -> String {
    let mut create = FILETIME::default();
    let mut exit = FILETIME::default();
    let mut kernel = FILETIME::default();
    let mut user = FILETIME::default();
    let ok = unsafe {
        GetProcessTimes(
            windows::Win32::System::Threading::GetCurrentProcess(),
            &mut create,
            &mut exit,
            &mut kernel,
            &mut user,
        )
    };
    if ok.is_ok() {
        let ticks = ((create.dwHighDateTime as u64) << 32) | (create.dwLowDateTime as u64);
        let unix_100ns = ticks.saturating_sub(116_444_736_000_000_000);
        let secs = unix_100ns / 10_000_000;
        let millis = ((unix_100ns % 10_000_000) / 10_000) as u32;
        return format_rfc3339_utc(secs, millis);
    }
    now_rfc3339_utc()
}

#[derive(Default)]
struct AutoEnemyCache {
    stamp: Option<(u64, u128, u64, u128, usize)>,
    nodes: Vec<TrackedNode>,
}

fn file_stamp(path: &Path) -> Option<(u64, u128)> {
    let meta = fs::metadata(path).ok()?;
    let mtime = meta
        .modified()
        .ok()
        .and_then(|t| t.duration_since(UNIX_EPOCH).ok())
        .map(|d| d.as_nanos())
        .unwrap_or(0);
    Some((meta.len(), mtime))
}

fn load_config_from_disk(app_root: &Path, auto_cache: &mut AutoEnemyCache) -> TelemetryConfig {
    let mut cfg = TelemetryConfig::default();
    let flags_path = app_root.join("data").join("live-flag-ids.json");
    if let Ok(txt) = fs::read_to_string(&flags_path) {
        if let Ok(list) = serde_json::from_str::<Vec<String>>(&txt) {
            if list.len() <= MAX_FLAG_BATCH {
                let mut fset: Vec<u32> = BASE_FLAGS.to_vec();
                let mut gset: Vec<String> = Vec::new();
                for s in list {
                    if let Some(gid) = s.strip_prefix("geo|") {
                        gset.push(gid.to_string());
                    } else if let Ok(id) = s.parse::<u32>() {
                        fset.push(id);
                    }
                }
                fset.sort_unstable();
                fset.dedup();
                gset.sort();
                gset.dedup();
                if fset.len() <= MAX_FLAG_BATCH {
                    cfg.flags = fset;
                    cfg.geo_ids = gset;
                }
            }
        }
    }
    let guides_dir = app_root.join("data").join("guides");
    let mut geo_map: HashMap<String, GeoNode> = HashMap::new();
    let geo_path = guides_dir.join("geometry-nodes.json");
    if let Ok(txt) = fs::read_to_string(&geo_path) {
        if let Ok(nodes) = serde_json::from_str::<Vec<GeoNode>>(&txt) {
            geo_map = nodes.into_iter().map(|n| (n.id.clone(), n)).collect();
        }
    }
    cfg.geo_nodes_ordered = cfg
        .geo_ids
        .iter()
        .filter_map(|id| geo_map.get(id).map(|n| (id.clone(), n.map.clone(), n.part.clone(), n.instance)))
        .collect();
    let anim_path = guides_dir.join("moving-passages.json");
    if let Ok(txt) = fs::read_to_string(&anim_path) {
        if let Ok(cat) = serde_json::from_str::<AnimCatalog>(&txt) {
            if cat.schema_version == 1 && cat.passages.len() <= 64 {
                cfg.anim_nodes = cat.passages;
            }
        }
    }
    let tracked_path = guides_dir.join("live-tracked-targets.json");
    if let Ok(txt) = fs::read_to_string(&tracked_path) {
        if let Ok(cat) = serde_json::from_str::<TrackedCatalog>(&txt) {
            if cat.schema_version == 1 && cat.targets.len() <= 64 {
                cfg.tracked_nodes = cat
                    .targets
                    .into_iter()
                    .filter(|n| n.status == "released")
                    .collect();
            }
        }
    }
    let wmt_path = guides_dir.join("world-marker-targets.json");
    let atlas_path = guides_dir.join("regional-atlas.json");
    if let (Some(ws), Some(as_)) = (file_stamp(&wmt_path), file_stamp(&atlas_path)) {
        let stamp = (ws.0, ws.1, as_.0, as_.1, cfg.tracked_nodes.len());
        if auto_cache.stamp != Some(stamp) {
            if let (Ok(wt), Ok(at)) = (fs::read_to_string(&wmt_path), fs::read_to_string(&atlas_path)) {
                let explicit_ids: HashSet<String> =
                    cfg.tracked_nodes.iter().map(|n| n.step_id.clone()).collect();
                auto_cache.nodes = load_auto_enemy_nodes_from_json(&wt, &at, &explicit_ids);
                auto_cache.stamp = Some(stamp);
            }
        }
        cfg.auto_enemy_nodes = auto_cache.nodes.clone();
    }
    cfg
}

static CLIENT_COUNT: AtomicUsize = AtomicUsize::new(0);
static STARTED: AtomicBool = AtomicBool::new(false);

fn spawn_pipe_instance(pipe_name_w: Vec<u16>) {
    thread::spawn(move || loop {
        let handle = unsafe {
            CreateNamedPipeW(
                PCWSTR(pipe_name_w.as_ptr()),
                windows::Win32::Storage::FileSystem::FILE_FLAGS_AND_ATTRIBUTES(PIPE_ACCESS_OUTBOUND),
                PIPE_TYPE_BYTE | PIPE_READMODE_BYTE | PIPE_WAIT,
                MAX_CLIENTS as u32,
                65536,
                0,
                0,
                None,
            )
        };
        if handle == INVALID_HANDLE_VALUE {
            thread::sleep(Duration::from_millis(500));
            continue;
        }
        let connected = unsafe { ConnectNamedPipe(handle, None) }.is_ok()
            || unsafe { GetLastError() } == ERROR_PIPE_CONNECTED;
        if !connected {
            unsafe { let _ = CloseHandle(handle); }
            thread::sleep(Duration::from_millis(100));
            continue;
        }

        let (tx, rx) = mpsc::sync_channel::<String>(4);
        let (my_id, attach) = {
            let Ok(mut st) = shared().lock() else {
                unsafe { let _ = CloseHandle(handle); }
                continue;
            };
            let cid = st.next_client_id;
            st.next_client_id = st.next_client_id.wrapping_add(1).max(1);
            st.clients.push((cid, tx));
            CLIENT_COUNT.store(st.clients.len(), Ordering::Release);
            (cid, st.attachment_json.clone())
        };

        let mut file = unsafe { File::from_raw_handle(handle.0) };
        let mut ok = true;
        if !attach.is_empty() {
            ok = writeln!(file, "{attach}").and_then(|_| file.flush()).is_ok();
        }
        while ok {
            match rx.recv_timeout(Duration::from_secs(2)) {
                Ok(line) => {
                    ok = writeln!(file, "{line}").and_then(|_| file.flush()).is_ok();
                }
                Err(mpsc::RecvTimeoutError::Timeout) => continue,
                Err(mpsc::RecvTimeoutError::Disconnected) => break,
            }
        }
        drop(file);
        if let Ok(mut st) = shared().lock() {
            st.clients.retain(|(cid, _)| *cid != my_id);
            CLIENT_COUNT.store(st.clients.len(), Ordering::Release);
        }
    });
}

fn broadcast_line(line: String) {
    let Ok(mut st) = shared().try_lock() else {
        return;
    };
    if st.clients.is_empty() {
        CLIENT_COUNT.store(0, Ordering::Release);
        return;
    }
    let mut alive = Vec::with_capacity(st.clients.len());
    for (cid, tx) in st.clients.drain(..) {
        match tx.try_send(line.clone()) {
            Ok(()) | Err(TrySendError::Full(_)) => alive.push((cid, tx)),
            Err(TrySendError::Disconnected(_)) => {}
        }
    }
    CLIENT_COUNT.store(alive.len(), Ordering::Release);
    st.clients = alive;
}

pub fn start(dll_root: PathBuf, exe_hash: String) {
    if STARTED.swap(true, Ordering::AcqRel) {
        return;
    }
    let app_root = dll_root.parent().map(Path::to_path_buf).unwrap_or_else(|| dll_root.clone());
    let log_root = dll_root;
    thread::spawn(move || {
        let _ = std::panic::catch_unwind(std::panic::AssertUnwindSafe(|| {
            let globals = match resolve_globals(&exe_hash) {
                Ok(g) => g,
                Err(reason) => {
                    super::log(
                        &log_root,
                        &format!("memory_telemetry: failed to resolve AOB globals ({reason}); disabled"),
                    );
                    return;
                }
            };
            let pid = unsafe { GetCurrentProcessId() };
            let world_rva = globals.world.saturating_sub(globals.base);
            let data_rva = globals.data.saturating_sub(globals.base);
            let flag_rva = globals.flag.saturating_sub(globals.base);
            let opt_rvas = (
                globals.menu.saturating_sub(globals.base),
                globals.remo.saturating_sub(globals.base),
                globals.fe.saturating_sub(globals.base),
                globals.geometry.saturating_sub(globals.base),
                globals.live_geometry.saturating_sub(globals.base),
            );
            let attach = json!({
                "type": "attachment",
                "processId": pid,
                "processStart": current_process_start_iso(),
                "access": "IN_PROCESS_READ_ONLY",
                "mask": "0x0000",
                "flagCapacity": MAX_FLAG_BATCH,
                "exeHash": exe_hash,
                "worldGlobalRva": world_rva,
                "dataGlobalRva": data_rva,
                "flagGlobalRva": flag_rva,
                "rvaCacheHit": true,
                "positionValidation": "current_build_owner_checked",
                "positionSource": "current_block_position",
                "persistentWrites": false,
                "source": "elden_ground_guide_in_process_shadow"
            })
            .to_string();
            let mut auto_cache = AutoEnemyCache::default();
            let initial_cfg = load_config_from_disk(&app_root, &mut auto_cache);
            let auto_enemy_count = initial_cfg.auto_enemy_nodes.len();
            let (nearby_tx, nearby_rx) = mpsc::sync_channel::<String>(2);
            let nearby_out = app_root.join("nearby-entities.json");
            let nearby_req_path = app_root.join("nearby-entities-request.json");
            thread::spawn(move || {
                while let Ok(payload) = nearby_rx.recv() {
                    let tmp = nearby_out.with_extension(format!("json.{}.tmp", pid));
                    if fs::write(&tmp, payload).is_ok() {
                        let _ = fs::rename(&tmp, &nearby_out);
                    }
                }
            });
            let (sample_tx, sample_rx) = mpsc::sync_channel::<PendingSampleMsg>(2);
            thread::spawn(move || {
                while let Ok(mut msg) = sample_rx.recv() {
                    let mut flags_map = serde_json::Map::with_capacity(msg.flags.len());
                    for (id, v) in msg.flags {
                        flags_map.insert(id.to_string(), v.map(Value::Bool).unwrap_or(Value::Null));
                    }
                    if let Some(obj) = msg.base.as_object_mut() {
                        obj.insert("flags".to_string(), Value::Object(flags_map));
                        obj.insert("preparation".to_string(), msg.prep.to_json());
                    }
                    broadcast_line(msg.base.to_string());
                }
            });
            if let Ok(mut st) = shared().lock() {
                st.globals = Some(globals);
                st.config = std::sync::Arc::new(initial_cfg);
                st.attachment_json = attach;
                st.nearby_tx = Some(nearby_tx);
                st.sample_tx = Some(sample_tx);
                st.log_root = Some(log_root.clone());
            }
            let pipe_w: Vec<u16> = TELEMETRY_PIPE.encode_utf16().chain(Some(0)).collect();
            for _ in 0..2 {
                spawn_pipe_instance(pipe_w.clone());
            }
            let initial_mode = load_telemetry_mode(&log_root);
            TELEMETRY_MODE.store(initial_mode, Ordering::Release);
            let mode_name = |m: u8| match m {
                MODE_OFF => "off",
                _ => "bg_thread",
            };
            super::log(
                &log_root,
                &format!(
                    "memory_telemetry pipe ready: {TELEMETRY_PIPE} (mode={} world=0x{world_rva:x} data=0x{data_rva:x} flag=0x{flag_rva:x} menu=0x{:x} remo=0x{:x} fe=0x{:x} geom=0x{:x} liveGeom=0x{:x} autoEnemies={auto_enemy_count})",
                    mode_name(initial_mode), opt_rvas.0, opt_rvas.1, opt_rvas.2, opt_rvas.3, opt_rvas.4
                ),
            );

            // Dedicated background sampler thread (active only when mode == "bg_thread", zero game-thread stall)
            let bg_log_root = log_root.clone();
            thread::spawn(move || {
                let mut rt = TelemetryRuntime::default();
                let mut r = SafeSelfReader;
                loop {
                    thread::sleep(SAMPLE_INTERVAL);
                    if TELEMETRY_MODE.load(Ordering::Acquire) != MODE_BG_THREAD {
                        continue;
                    }
                    if CLIENT_COUNT.load(Ordering::Acquire) == 0 {
                        continue;
                    }
                    let _ = std::panic::catch_unwind(std::panic::AssertUnwindSafe(|| {
                        rt.run_sample(&mut r, "bg");
                    }));
                    let _ = &bg_log_root;
                }
            });

            // Periodic watch-list, telemetry-config & nearby-entities request reload on background thread (zero game-thread disk I/O)
            let mut last_nearby_req_id = String::new();
            let mut last_mode = initial_mode;
            loop {
                thread::sleep(Duration::from_secs(1));
                let next_mode = load_telemetry_mode(&log_root);
                if next_mode != last_mode {
                    last_mode = next_mode;
                    TELEMETRY_MODE.store(next_mode, Ordering::Release);
                    super::log(&log_root, &format!("memory_telemetry mode switched -> {}", mode_name(next_mode)));
                }
                if nearby_req_path.is_file() {
                    if let Ok(txt) = fs::read_to_string(&nearby_req_path) {
                        if let Ok(v) = serde_json::from_str::<Value>(&txt) {
                            let req_id = v.get("id").and_then(|x| x.as_str()).unwrap_or("");
                            if !req_id.is_empty() && req_id != last_nearby_req_id {
                                let radius = v.get("radius").and_then(|x| x.as_f64()).unwrap_or(200.0) as f32;
                                let max_count = v.get("maxCount").and_then(|x| x.as_u64()).unwrap_or(64) as usize;
                                last_nearby_req_id = req_id.to_string();
                                if let Ok(mut st) = shared().lock() {
                                    st.pending_nearby_req = Some(NearbyRequest {
                                        id: req_id.to_string(),
                                        radius,
                                        max_count,
                                    });
                                }
                            }
                        }
                    }
                }
                if CLIENT_COUNT.load(Ordering::Acquire) == 0 {
                    continue;
                }
                let next_cfg = load_config_from_disk(&app_root, &mut auto_cache);
                if let Ok(mut st) = shared().lock() {
                    st.config = std::sync::Arc::new(next_cfg);
                }
            }
        }));
    });
}

// ---------------------------------------------------------------------------
// Game-thread sampler (invoked from `ChrIns_PostPhysics` via `frame()`)
// ---------------------------------------------------------------------------

#[derive(Default)]
struct PhaseTimings {
    pre_us: u64,
    motion_us: u64,
    flags_us: u64,
    trk_us: u64,
    loot_us: u64,
    prep_us: u64,
    chk_us: u64,
    gm_us: u64,
    cc_us: u64,
    menu_us: u64,
    combat_us: u64,
    pres_us: u64,
    vq_calls: u32,
}

pub struct TelemetryRuntime {
    last_sample: Instant,
    started_at: Instant,
    live_geom_cache: HashMap<String, (usize, usize, usize)>,
    anim_cache: HashMap<String, (usize, usize, usize)>,
    flag_cache: FlagBlockCache,
    max_tick_us: u64,
    last_perf_log: Option<Instant>,
    logged_first_perf: bool,
}

impl Default for TelemetryRuntime {
    fn default() -> Self {
        Self {
            last_sample: Instant::now() - SAMPLE_INTERVAL,
            started_at: Instant::now(),
            live_geom_cache: HashMap::new(),
            anim_cache: HashMap::new(),
            flag_cache: FlagBlockCache::default(),
            max_tick_us: 0,
            last_perf_log: None,
            logged_first_perf: false,
        }
    }
}

impl TelemetryRuntime {
    fn run_sample<R: MemRead>(&mut self, r: &mut R, tag: &str) {
        let t_tick = Instant::now();
        let (cpu_u0, cpu_k0) = thread_cpu_100ns();

        let (globals, cfg, pending_nearby, nearby_tx, sample_tx, log_root) = {
            let Ok(mut st) = shared().try_lock() else {
                return;
            };
            let Some(g) = st.globals.clone() else {
                return;
            };
            let req = st.pending_nearby_req.take();
            (
                g,
                std::sync::Arc::clone(&st.config),
                req,
                st.nearby_tx.clone(),
                st.sample_tx.clone(),
                st.log_root.clone(),
            )
        };

        let mut pt = PhaseTimings::default();
        match self.sample_once(
            r,
            &globals,
            &cfg.flags,
            &cfg.geo_ids,
            &cfg.geo_nodes_ordered,
            &cfg.anim_nodes,
            &cfg.tracked_nodes,
            &cfg.auto_enemy_nodes,
            pending_nearby.as_ref(),
            nearby_tx.as_ref(),
            &mut pt,
        ) {
            Ok(msg) => {
                if let Some(tx) = sample_tx {
                    let _ = tx.try_send(msg);
                }
            }
            Err(msg) => {
                let line = json!({
                    "type": "unavailable",
                    "message": msg,
                    "ui": read_menu_state(r, globals.menu),
                    "presentation": read_presentation_state(r, globals.fe, globals.menu, globals.remo),
                    "autoAdvanceAllowed": false
                })
                .to_string();
                broadcast_line(line);
            }
        }
        pt.vq_calls = r.vq_count();
        let total_us = t_tick.elapsed().as_micros() as u64;
        let (cpu_u1, cpu_k1) = thread_cpu_100ns();
        let usr_us = cpu_u1.saturating_sub(cpu_u0) / 10;
        let sys_us = cpu_k1.saturating_sub(cpu_k0) / 10;
        let should_log = (!self.logged_first_perf)
            || (total_us >= 15_000 && self.last_perf_log.is_none_or(|t| t.elapsed() >= Duration::from_secs(60)));
        if total_us > self.max_tick_us {
            self.max_tick_us = total_us;
        }
        if should_log {
            self.logged_first_perf = true;
            self.last_perf_log = Some(Instant::now());
            if let Some(root) = log_root {
                super::log(
                    &root,
                    &format!(
                        "memory_telemetry perf[{tag}]: wall={total_us}us usr={usr_us}us sys={sys_us}us pre={}us mot={}us flags={}us trk={}us loot={}us prep={}us chk={}us gm={}us cc={}us menu={}us cbt={}us pres={}us vq={} max={}us",
                        pt.pre_us, pt.motion_us, pt.flags_us, pt.trk_us, pt.loot_us, pt.prep_us,
                        pt.chk_us, pt.gm_us, pt.cc_us, pt.menu_us, pt.combat_us, pt.pres_us,
                        pt.vq_calls, self.max_tick_us
                    ),
                );
            }
        }
    }

    #[allow(clippy::too_many_arguments)]
    fn sample_once<R: MemRead>(
        &mut self,
        r: &mut R,
        g: &ResolvedGlobals,
        flag_ids: &[u32],
        geo_ids: &[String],
        geo_nodes: &[(String, String, String, i32)],
        anim_nodes: &[AnimNode],
        tracked_nodes: &[TrackedNode],
        auto_enemy_nodes: &[TrackedNode],
        pending_nearby: Option<&NearbyRequest>,
        nearby_tx: Option<&SyncSender<String>>,
        pt: &mut PhaseTimings,
    ) -> Result<PendingSampleMsg, &'static str> {
        let t_pre = Instant::now();
        let w = r.read_ptr(g.world)?;
        let player = r.read_ptr(w + 0x1e508)?;
        let data = r.read_ptr(g.data)?;
        let player_data = r.read_ptr(data + 8)?;
        let values = r.read_vec(player_data, 0x90)?;
        let ri = |o: usize| i32::from_le_bytes([values[o], values[o + 1], values[o + 2], values[o + 3]]);
        pt.pre_us = t_pre.elapsed().as_micros() as u64;

        let t_mot = Instant::now();
        let (motion, pos, map_id, ref_havok) = read_motion(r, player)?;
        pt.motion_us = t_mot.elapsed().as_micros() as u64;
        let level = ri(0x68);
        let hp = ri(0x10);
        let max_hp = ri(0x14);
        if map_id == -1 || ((map_id as u32) >> 24) == 255 {
            return Err("Map not loaded (title/loading screen)");
        }
        if !(1..=713).contains(&level) || !(1..=100_000).contains(&max_hp) || hp < 0 || hp > max_hp {
            return Err("Sanity validation failed");
        }
        let cur_map = format_map(map_id);

        let t_flags = Instant::now();
        let (flags_raw, flag_err) = read_event_flags_raw(r, g.flag, flag_ids, Some(&mut self.flag_cache));
        let flags_dur = t_flags.elapsed();
        pt.flags_us = flags_dur.as_micros() as u64;
        let flags_read_ms = flags_dur.as_secs_f64() * 1000.0;

        // Geometry pickups (persistent + immediate live state)
        let mut geom_out = serde_json::Map::new();
        let mut geom_live_known = 0usize;
        let mut geom_err: Option<String> = None;
        if !geo_ids.is_empty() {
            match read_geometry_pickups(r, g.geometry) {
                Ok(acquired) => {
                    for id in geo_ids {
                        geom_out.insert(id.clone(), if acquired.contains(id) { Value::Bool(true) } else { Value::Null });
                    }
                    if g.live_geometry != 0 {
                        let mut by_map: HashMap<&str, Vec<&(String, String, String, i32)>> = HashMap::new();
                        for n in geo_nodes {
                            if geom_out.get(&n.0) != Some(&Value::Bool(true)) {
                                by_map.entry(n.1.as_str()).or_default().push(n);
                            }
                        }
                        for (m, list) in by_map {
                            let Ok((mgr, block, _)) = find_geom_block(r, g.live_geometry, m) else { continue; };
                            if block < 0x10000 {
                                for n in list {
                                    self.live_geom_cache.remove(&n.0);
                                }
                                continue;
                            }
                            let Ok(begin) = r.read_ptr_raw(block + 0x290) else { continue; };
                            let Ok(end) = r.read_ptr_raw(block + 0x298) else { continue; };
                            if !valid_geom_vector(begin, end) {
                                continue;
                            }
                            let mut unknown = HashMap::new();
                            for n in &list {
                                if let Some(&(slot, inst, part)) = self.live_geom_cache.get(&n.0) {
                                    if slot >= begin && slot < end
                                        && r.read_ptr_raw(slot).ok() == Some(inst)
                                        && r.read_ptr_raw(inst + 0x48).ok() == Some(part)
                                        && r.read_i32(part + 8).ok() == Some(n.3)
                                    {
                                        if let Ok(fl) = r.read_vec(inst + 0x263, 9) {
                                            if let Some(val) = live_geom_collected(fl[0], fl[8]) {
                                                geom_out.insert(n.0.clone(), Value::Bool(val));
                                                geom_live_known += 1;
                                            }
                                            continue;
                                        }
                                    }
                                    self.live_geom_cache.remove(&n.0);
                                }
                                unknown.insert(n.2.as_str(), *n);
                            }
                            if !unknown.is_empty() && end > begin {
                                if let Ok(ptrs) = r.read_vec(begin, end - begin) {
                                    for i in 0..(ptrs.len() / 8) {
                                        if unknown.is_empty() {
                                            break;
                                        }
                                        let inst = u64::from_le_bytes(ptrs[i * 8..i * 8 + 8].try_into().unwrap()) as usize;
                                        if !is_valid_ptr(inst) {
                                            continue;
                                        }
                                        let Ok(part) = r.read_ptr(inst + 0x48) else { continue; };
                                        let Ok(np) = r.read_ptr(part) else { continue; };
                                        let Ok(name) = r.read_utf16_nul(np, 126) else { continue; };
                                        if let Some(n) = unknown.get(name.as_str()).copied() {
                                            if r.read_i32(part + 8).ok() == Some(n.3) {
                                                if let Ok(fl) = r.read_vec(inst + 0x263, 9) {
                                                    self.live_geom_cache.insert(n.0.clone(), (begin + i * 8, inst, part));
                                                    if let Some(val) = live_geom_collected(fl[0], fl[8]) {
                                                        geom_out.insert(n.0.clone(), Value::Bool(val));
                                                        geom_live_known += 1;
                                                    }
                                                }
                                                unknown.remove(name.as_str());
                                            }
                                        }
                                    }
                                }
                            }
                            if r.read_ptr_raw(block + 0x290).ok() != Some(begin)
                                || r.read_ptr_raw(block + 0x298).ok() != Some(end)
                                || r.read_ptr(g.live_geometry).ok() != Some(mgr)
                            {
                                for n in list {
                                    geom_out.insert(n.0.clone(), Value::Null);
                                    self.live_geom_cache.remove(&n.0);
                                }
                            }
                        }
                    }
                }
                Err(e) => {
                    geom_err = Some(e.to_string());
                    for id in geo_ids {
                        geom_out.insert(id.clone(), Value::Null);
                    }
                }
            }
        }

        // Animated rigid assets (moving passages)
        let mut moving_passages = Vec::new();
        let relevant_anim: Vec<&AnimNode> = anim_nodes.iter().filter(|n| n.map == cur_map).collect();
        if !relevant_anim.is_empty() && g.live_geometry != 0 {
            if let Ok((mgr, block, _)) = find_geom_block(r, g.live_geometry, &cur_map) {
                if block >= 0x10000 {
                    if let (Ok(begin), Ok(end)) = (r.read_ptr_raw(block + 0x290), r.read_ptr_raw(block + 0x298)) {
                        if valid_geom_vector(begin, end) {
                            let mut missing = HashMap::new();
                            for n in &relevant_anim {
                                let ok_cache = self.anim_cache.get(&n.id).is_some_and(|&(slot, inst, part)| {
                                    slot >= begin && slot < end
                                        && r.read_ptr_raw(slot).ok() == Some(inst)
                                        && r.read_ptr_raw(inst + 0x48).ok() == Some(part)
                                });
                                if !ok_cache {
                                    self.anim_cache.remove(&n.id);
                                    missing.insert(n.asset_part.as_str(), *n);
                                }
                            }
                            if !missing.is_empty() && end > begin {
                                if let Ok(ptrs) = r.read_vec(begin, end - begin) {
                                    for i in 0..(ptrs.len() / 8) {
                                        if missing.is_empty() {
                                            break;
                                        }
                                        let inst = u64::from_le_bytes(ptrs[i * 8..i * 8 + 8].try_into().unwrap()) as usize;
                                        if !is_valid_ptr(inst) {
                                            continue;
                                        }
                                        let Ok(part) = r.read_ptr(inst + 0x48) else { continue; };
                                        let Ok(np) = r.read_ptr(part) else { continue; };
                                        let Ok(name) = r.read_utf16_nul(np, 126) else { continue; };
                                        if let Some(n) = missing.get(name.as_str()).copied() {
                                            if r.read_i32(part + 8).ok() == Some(n.instance) {
                                                self.anim_cache.insert(n.id.clone(), (begin + i * 8, inst, part));
                                                missing.remove(name.as_str());
                                            }
                                        }
                                    }
                                }
                            }
                            for n in &relevant_anim {
                                let Some(&(slot, inst, part)) = self.anim_cache.get(&n.id) else {
                                    moving_passages.push(json!({"id": n.id, "map": n.map, "state": "unknown", "reason": "asset_instance_not_loaded"}));
                                    continue;
                                };
                                let pose_res = (|| -> Result<Value, &'static str> {
                                    if r.read_ptr_raw(slot)? != inst || r.read_ptr_raw(inst + 0x48)? != part || r.read_i32(part + 8)? != n.instance {
                                        return Err("asset_identity_changed");
                                    }
                                    if read_rtti_name(r, inst, g.base, g.image_size)? != ".?AVCSWorldGeomDynamicIns@CS@@" {
                                        return Err("unsupported_asset_instance_type");
                                    }
                                    let model = r.read_ptr(inst + 0x1d0)?;
                                    if read_rtti_name(r, model, g.base, g.image_size)? != ".?AVCSGeomModelIns@CS@@" {
                                        return Err("unsupported_asset_model_type");
                                    }
                                    let item = r.read_ptr(model + 0x10)?;
                                    if read_rtti_name(r, item, g.base, g.image_size)? != ".?AVCSFD4ModelItem@CS@@" {
                                        return Err("unsupported_model_item_type");
                                    }
                                    let entity = r.read_ptr(item + 0x640)?;
                                    if read_rtti_name(r, entity, g.base, g.image_size)? != ".?AVCSFD4LocationMtx43ArrayEntity@CS@@" {
                                        return Err("unsupported_pose_array_type");
                                    }
                                    let count = r.read_i32(entity + 0x68)?;
                                    if count <= n.model_node as i32 || count > n.matrix_count_maximum {
                                        return Err("asset_pose_count_invalid");
                                    }
                                    let arr_ptr = r.read_ptr(entity + 0x70)?;
                                    let root_b = r.read_vec(inst + 0x220, 64)?;
                                    let pose_b = r.read_vec(arr_ptr + n.model_node * 48, 48)?;
                                    if r.read_ptr_raw(entity + 0x70)? != arr_ptr || r.read_vec(inst + 0x220, 64)? != root_b {
                                        return Err("asset_pose_snapshot_changed");
                                    }
                                    let rf: Vec<f32> = root_b.chunks_exact(4).map(|c| f32::from_le_bytes(c.try_into().unwrap())).collect();
                                    let pf: Vec<f32> = pose_b.chunks_exact(4).map(|c| f32::from_le_bytes(c.try_into().unwrap())).collect();
                                    Ok(decode_anim_pose(n, &rf, &pf))
                                })();
                                moving_passages.push(pose_res.unwrap_or_else(|e| json!({"id": n.id, "map": n.map, "state": "unknown", "reason": e})));
                            }
                            if r.read_ptr(g.live_geometry).ok() != Some(mgr) {
                                self.anim_cache.clear();
                            }
                        }
                    }
                }
            }
        }

        // Live tracked targets (collect non-empty ChrSets ONCE per sample)
        let t_trk = Instant::now();
        let mut live_tracked = Vec::new();
        let any_tracked = tracked_nodes.iter().any(|n| same_world(&n.world, &cur_map))
            || auto_enemy_nodes.iter().any(|n| same_world(&n.world, &cur_map));
        let chr_sets = if any_tracked {
            collect_non_empty_chr_sets(r, w)
        } else {
            Vec::new()
        };
        for n in tracked_nodes.iter().filter(|n| same_world(&n.world, &cur_map)) {
            let mut attempts = [(n.primary_entity_id, n.primary_npc_id); 2];
            let mut n_att = 1usize;
            if let (Some(fe), Some(fn_id)) = (n.fallback_entity_id, n.fallback_npc_id) {
                attempts[1] = (fe, fn_id);
                n_att = 2;
            }
            let mut emitted = false;
            let mut last_reason = "entity_not_loaded";
            for &(eid, npc) in &attempts[..n_att] {
                let (havok_opt, is_dead, reason) = try_read_entity_state_cached(r, &chr_sets, eid, npc);
                if is_dead && havok_opt.is_none() {
                    live_tracked.push(json!({"stepId": n.step_id, "map": n.world, "position": null, "entityId": eid, "state": "dead"}));
                    emitted = true;
                    break;
                }
                let Some(havok) = havok_opt else {
                    last_reason = reason;
                    continue;
                };
                let block = [
                    pos[0] + (havok[0] - ref_havok[0]),
                    pos[1] + (havok[1] - ref_havok[1]),
                    pos[2] + (havok[2] - ref_havok[2]),
                ];
                let Some(wp) = to_world_coords(&cur_map, block) else {
                    last_reason = "unsupported_map_lod";
                    continue;
                };
                let inside = (0..3).all(|i| wp[i] >= n.corridor_min[i] && wp[i] <= n.corridor_max[i]);
                if is_dead {
                    live_tracked.push(json!({"stepId": n.step_id, "map": n.world, "position": if inside { Some(wp) } else { None }, "entityId": eid, "state": "dead"}));
                    emitted = true;
                    break;
                }
                if !inside {
                    last_reason = "out_of_corridor";
                    continue;
                }
                live_tracked.push(json!({"stepId": n.step_id, "map": n.world, "position": wp, "entityId": eid, "state": "live"}));
                emitted = true;
                break;
            }
            if !emitted {
                live_tracked.push(json!({"stepId": n.step_id, "map": n.world, "position": null, "entityId": null, "state": "not_loaded", "reason": last_reason}));
            }
        }
        if !auto_enemy_nodes.is_empty() && !chr_sets.is_empty() {
            let p_world = to_world_coords(&cur_map, pos);
            for n in auto_enemy_nodes.iter().filter(|n| same_world(&n.world, &cur_map)) {
                if let Some(pw) = p_world {
                    if n.world == "m60_00_00_00" || n.world == "m61_00_00_00" {
                        let cx = 0.5 * (n.corridor_min[0] + n.corridor_max[0]);
                        let cz = 0.5 * (n.corridor_min[2] + n.corridor_max[2]);
                        if (cx - pw[0]).abs() > 320.0 || (cz - pw[2]).abs() > 320.0 {
                            continue;
                        }
                    }
                }
                let (havok_opt, is_dead, _) = try_read_entity_state_cached(r, &chr_sets, n.primary_entity_id, n.primary_npc_id);
                if is_dead && havok_opt.is_none() {
                    live_tracked.push(json!({"stepId": n.step_id, "map": n.world, "position": null, "entityId": n.primary_entity_id, "state": "dead"}));
                    continue;
                }
                let Some(havok) = havok_opt else { continue; };
                let block = [
                    pos[0] + (havok[0] - ref_havok[0]),
                    pos[1] + (havok[1] - ref_havok[1]),
                    pos[2] + (havok[2] - ref_havok[2]),
                ];
                let Some(wp) = to_world_coords(&cur_map, block) else { continue; };
                let inside = (0..3).all(|i| wp[i] >= n.corridor_min[i] && wp[i] <= n.corridor_max[i]);
                if is_dead {
                    live_tracked.push(json!({"stepId": n.step_id, "map": n.world, "position": if inside { Some(wp) } else { None }, "entityId": n.primary_entity_id, "state": "dead"}));
                } else if inside {
                    live_tracked.push(json!({"stepId": n.step_id, "map": n.world, "position": wp, "entityId": n.primary_entity_id, "state": "live"}));
                }
            }
        }
        pt.trk_us = t_trk.elapsed().as_micros() as u64;

        if let (Some(req), Some(tx)) = (pending_nearby, nearby_tx) {
            let dump = dump_nearby_entities(r, w, &cur_map, pos, ref_havok, req.radius, req.max_count, &req.id);
            let _ = tx.try_send(dump.to_string());
        }

        let t_loot = Instant::now();
        let ground_loot = read_ground_loot(r, g.base, &g.exe_hash, &cur_map, pos);
        pt.loot_us = t_loot.elapsed().as_micros() as u64;
        let t_prep = Instant::now();
        let prep_raw = read_preparation_state_raw(r, player_data, player);
        pt.prep_us = t_prep.elapsed().as_micros() as u64;

        // Final TOCTOU identity recheck
        let t_chk = Instant::now();
        if r.read_i32(player + 0x6d0)? != map_id
            || r.read_ptr(g.world)? != w
            || r.read_ptr(w + 0x1e508)? != player
            || r.read_ptr(g.data)? != data
            || r.read_ptr(data + 8)? != player_data
        {
            return Err("Snapshot changed during sampling");
        }
        pt.chk_us = t_chk.elapsed().as_micros() as u64;

        let t_gm = Instant::now();
        let mut save_slot: Option<i32> = None;
        let mut session = (false, false, false);
        if let Ok(gm) = r.read_ptr(g.base + known_rva(&g.exe_hash, 0x3d6d988, 0x3d709a8)) {
            if let Ok(gm_b) = r.read_vec(gm + 0xac0, 0x10c) {
                let s = i32::from_le_bytes([gm_b[0], gm_b[1], gm_b[2], gm_b[3]]);
                if (0..=9).contains(&s) {
                    save_slot = Some(s);
                }
                session = parse_session_state(&gm_b);
            }
        }
        pt.gm_us = t_gm.elapsed().as_micros() as u64;

        let t_cc = Instant::now();
        let mut clear_count: Option<i32> = None;
        let mut playthrough: Option<i32> = None;
        if let Ok(cc_b) = r.read_vec(data + 0x120, 0x1a) {
            if let Some(c) = parse_clear_count(&cc_b) {
                clear_count = Some(c);
                playthrough = Some(c + 1);
            }
        }
        pt.cc_us = t_cc.elapsed().as_micros() as u64;

        let t_menu = Instant::now();
        let ui_val = read_menu_state(r, g.menu);
        pt.menu_us = t_menu.elapsed().as_micros() as u64;
        let t_cbt = Instant::now();
        let combat_val = read_combat_state(r, g.base, &g.exe_hash);
        pt.combat_us = t_cbt.elapsed().as_micros() as u64;
        let t_pres = Instant::now();
        let pres_val = read_presentation_state(r, g.fe, g.menu, g.remo);
        pt.pres_us = t_pres.elapsed().as_micros() as u64;
        let at_ms = SystemTime::now().duration_since(UNIX_EPOCH).unwrap_or_default().as_millis();
        let base = json!({
            "type": "sample",
            "at": now_rfc3339_utc(),
            "atMs": at_ms,
            "elapsedMs": self.started_at.elapsed().as_millis() as u64,
            "saveSlot": save_slot,
            "clearCount": clear_count,
            "playthrough": playthrough,
            "session": {"known": session.0, "online": session.1, "remote": session.2},
            "level": level,
            "hp": hp,
            "maxHp": max_hp,
            "stats": {
                "vigor": ri(0x3c),
                "mind": ri(0x40),
                "endurance": ri(0x44),
                "strength": ri(0x48),
                "dexterity": ri(0x4c),
                "intelligence": ri(0x50),
                "faith": ri(0x54),
                "arcane": ri(0x58)
            },
            "ui": ui_val,
            "combat": combat_val,
            "presentation": pres_val,
            "map": cur_map,
            "position": {"x": pos[0], "y": pos[1], "z": pos[2]},
            "positionSource": "current_block_position",
            "motion": motion,
            "flagsReadMs": flags_read_ms,
            "flagsRequested": flag_ids.len(),
            "flagReadError": flag_err,
            "geometry": geom_out,
            "geometryLiveKnown": geom_live_known,
            "geometryLiveError": geom_err,
            "geometryDetails": Value::Null,
            "groundLoot": ground_loot,
            "movingPassages": moving_passages,
            "movingPassageError": Value::Null,
            "liveTrackedTargets": live_tracked,
            "liveTrackedTargetError": Value::Null,
            "validation": "candidate",
            "autoAdvanceAllowed": false
        });
        Ok(PendingSampleMsg {
            base,
            flags: flags_raw,
            prep: prep_raw,
        })
    }
}

#[cfg(test)]
mod tests {
    use super::*;

    struct MockMem {
        data: HashMap<usize, u8>,
    }

    impl MockMem {
        fn new() -> Self {
            Self { data: HashMap::new() }
        }
        fn put(&mut self, addr: usize, bytes: &[u8]) {
            for (i, &b) in bytes.iter().enumerate() {
                self.data.insert(addr + i, b);
            }
        }
        fn put_u64(&mut self, addr: usize, v: u64) {
            self.put(addr, &v.to_le_bytes());
        }
        fn put_u32(&mut self, addr: usize, v: u32) {
            self.put(addr, &v.to_le_bytes());
        }
    }

    impl MemRead for MockMem {
        fn read_into(&mut self, addr: usize, dst: &mut [u8]) -> Result<(), &'static str> {
            for (i, slot) in dst.iter_mut().enumerate() {
                *slot = *self.data.get(&(addr + i)).ok_or("unmapped")?;
            }
            Ok(())
        }
    }

    #[test]
    fn clear_count_and_session_state_match_memory_probe() {
        let mut b = [0u8; 0x1a];
        assert_eq!(parse_clear_count(&b), Some(0));
        b[0..4].copy_from_slice(&2i32.to_le_bytes());
        assert_eq!(parse_clear_count(&b), Some(2));
        b[0x10..0x14].copy_from_slice(&5i32.to_le_bytes());
        b[0x19] = 1;
        assert_eq!(parse_clear_count(&b), Some(5));
        b[0x19] = 2;
        assert_eq!(parse_clear_count(&b), None);

        let mut gm = [0u8; 0x10c];
        assert_eq!(parse_session_state(&gm), (true, false, false));
        gm[0xbca - 0xac0] = 1;
        assert_eq!(parse_session_state(&gm), (true, false, true));
        gm[0xbc8 - 0xac0] = 1;
        assert_eq!(parse_session_state(&gm), (true, true, true));
        gm[0xbca - 0xac0] = 2;
        assert_eq!(parse_session_state(&gm), (false, false, false));
    }

    #[test]
    fn event_flag_msb_and_direct_modes_match_memory_probe() {
        let mut m = MockMem::new();
        let (slot, manager, header, node, block) = (0x10000, 0x20000, 0x30000, 0x40000, 0x50000);
        m.put_u64(slot, manager as u64);
        m.put_u32(manager + 0x1c, 1000);
        m.put_u32(manager + 0x20, 125);
        m.put_u64(manager + 0x28, block as u64);
        m.put_u64(manager + 0x38, header as u64);
        m.put_u64(header + 8, node as u64);
        m.put(node + 0x19, &[0]);
        m.put_u32(node + 0x20, 73);
        m.put_u32(node + 0x28, 1);
        m.put_u32(node + 0x30, 0);
        m.put(block, &[0u8; 125]);
        m.put(block + 1, &[0x10]);

        let (flags, err) = read_event_flags(&mut m, slot, &[73011, 73010]);
        assert!(err.is_none());
        assert_eq!(flags.get("73011"), Some(&Value::Bool(true)));
        assert_eq!(flags.get("73010"), Some(&Value::Bool(false)));

        m.put_u32(node + 0x28, 2);
        m.put_u64(node + 0x30, block as u64);
        let (flags2, _) = read_event_flags(&mut m, slot, &[73011]);
        assert_eq!(flags2.get("73011"), Some(&Value::Bool(true)));

        // Multi-node BST range-pruning check (root=73, left=50, right=100, unrequested=999 skipped)
        let (left_n, right_n, blk_l, blk_r) = (0x41000, 0x42000, 0x51000, 0x52000);
        m.put_u64(node, left_n as u64);
        m.put_u64(node + 0x10, right_n as u64);
        m.put(left_n + 0x19, &[0]);
        m.put_u32(left_n + 0x20, 50);
        m.put_u32(left_n + 0x28, 2);
        m.put_u64(left_n + 0x30, blk_l as u64);
        m.put(blk_l, &[0u8; 125]);
        m.put(blk_l + 0, &[0x80]); // flag 50000 = true
        m.put(right_n + 0x19, &[0]);
        m.put_u32(right_n + 0x20, 100);
        m.put_u32(right_n + 0x28, 2);
        m.put_u64(right_n + 0x30, blk_r as u64);
        m.put(blk_r, &[0u8; 125]);
        m.put(blk_r + 1, &[0x01]); // flag 100015 = true
        let (flags3, err3) = read_event_flags(&mut m, slot, &[50000, 50001, 73011, 100015, 999000]);
        assert!(err3.is_none());
        assert_eq!(flags3.get("50000"), Some(&Value::Bool(true)));
        assert_eq!(flags3.get("50001"), Some(&Value::Bool(false)));
        assert_eq!(flags3.get("73011"), Some(&Value::Bool(true)));
        assert_eq!(flags3.get("100015"), Some(&Value::Bool(true)));
        assert_eq!(flags3.get("999000"), Some(&Value::Null));
    }

    #[test]
    fn live_geom_and_anim_pose_thresholds_match_memory_probe() {
        assert_eq!(live_geom_collected(0x7c, 6), Some(true));
        assert_eq!(live_geom_collected(0x7e, 6), Some(false));
        assert_eq!(live_geom_collected(0x7f, 0x16), Some(true));
        assert_eq!(live_geom_collected(0, 0), None);

        let n = AnimNode {
            id: "floor".into(),
            map: "m30_01_00_00".into(),
            asset_part: "AEG027_004_1000".into(),
            instance: 1000,
            model_node: 0,
            msb_position: [0.0, 0.0, 0.0],
            minimum_clear_rise: 3.0,
            maximum_rise: 12.0,
            matrix_count_maximum: 5,
            rest_tolerance: 0.15,
        };
        let root = [1.0, 0.0, 0.0, 0.0, 0.0, 1.0, 0.0, 0.0, 0.0, 0.0, 1.0, 0.0, 10.0, 20.0, 30.0, 1.0];
        let pose = [1.0, 0.0, 0.0, 10.0, 0.0, 1.0, 0.0, 25.0, 0.0, 0.0, 1.0, 30.0];
        assert_eq!(decode_anim_pose(&n, &root, &pose)["state"], "clear");
        let pose_blocked = [1.0, 0.0, 0.0, 10.0, 0.0, 1.0, 0.0, 20.05, 0.0, 0.0, 1.0, 30.0];
        assert_eq!(decode_anim_pose(&n, &root, &pose_blocked)["state"], "blocked");
    }

    #[test]
    fn loot_rebase_and_world_coords_match_memory_probe() {
        assert_eq!(rebase_loot("m60_42_36_00", [1.0, 2.0, 3.0], "m60_43_36_00"), Some([-255.0, 2.0, 3.0]));
        assert_eq!(rebase_loot("m14_00_00_00", [0.0; 3], "m60_42_36_00"), None);
        assert_eq!(to_world_coords("m60_49_54_00", [64.0, 1332.0, 121.0]), Some([12608.0, 1332.0, 13945.0]));
        assert_eq!(format_rfc3339_utc(0, 123), "1970-01-01T00:00:00.123Z");
        assert_eq!(format_rfc3339_utc(1_766_818_800, 45), "2025-12-27T07:00:00.045Z");
    }

    #[test]
    fn find_unique_rip_global_reports_hit_counts() {
        let base = 0x14000_0000usize;
        let pat = "48 8B 05 ? ? ? ? C3";
        let buf = vec![
            0x48, 0x8B, 0x05, 0x10, 0x00, 0x00, 0x00, 0xC3,
        ];
        assert_eq!(find_unique_rip_global(&[(0x1000, buf.clone())], base, pat), Ok(base + 0x1017));
        assert_eq!(find_unique_rip_global(&[(0x1000, vec![0x90; 16])], base, pat), Err(0));
        let mut two = vec![0x48, 0x8B, 0x05, 0x20, 0x00, 0x00, 0x00, 0xC3];
        two.extend_from_slice(&[0x48, 0x8B, 0x05, 0x30, 0x00, 0x00, 0x00, 0xC3]);
        assert_eq!(find_unique_rip_global(&[(0x1000, two)], base, pat), Err(2));
    }

    #[test]
    fn read_section_bytes_handles_large_current_module_text() {
        let pe = std::env::current_exe().ok();
        assert!(pe.is_some());
        let base = unsafe { GetModuleHandleW(None) }.unwrap().0 as usize;
        let (image_size, texts) = read_module_text_sections(base).unwrap();
        assert!(image_size > 0);
        assert!(!texts.is_empty());
        assert!(texts.iter().all(|(_, b)| !b.is_empty()));
    }

    #[test]
    fn auto_enemy_nodes_and_nearby_dump_match_memory_probe() {
        let wmt = json!({
            "targets": [
                {"stepId": "skip.explicit", "map": "m60_49_54_00", "sourceId": "m60_49_54_00:enemy:1", "kind": "item", "position": [1.0, 2.0, 3.0]},
                {"stepId": "keep.enemy", "map": "m60_49_54_00", "sourceId": "m60_49_54_00:enemy:10:lot", "kind": "enemy-guaranteed", "position": [64.0, 100.0, 121.0]},
                {"stepId": "keep.actor", "map": "m30_01_00_00", "sourceId": "m30_01_00_00:actor:7:item", "kind": "item", "position": [10.0, 20.0, 30.0]},
                {"stepId": "skip.chest", "map": "m30_01_00_00", "sourceId": "m30_01_00_00:obj:9:item", "kind": "item", "position": [10.0, 20.0, 30.0]}
            ]
        }).to_string();
        let atlas = json!({
            "records": [{"id": "m60_49_54_00:enemy:10:lot", "entity": 1249540300, "npc": 110}],
            "actors": [{"id": "m30_01_00_00:actor:7", "entity": 30010300, "npc": 220}]
        }).to_string();
        let mut explicit = HashSet::new();
        explicit.insert("skip.explicit".to_string());
        let nodes = load_auto_enemy_nodes_from_json(&wmt, &atlas, &explicit);
        assert_eq!(nodes.len(), 2);
        assert_eq!(nodes[0].step_id, "keep.enemy");
        assert_eq!(nodes[0].world, "m60_00_00_00");
        assert_eq!(nodes[0].primary_entity_id, 1249540300);
        assert_eq!(nodes[1].step_id, "keep.actor");
        assert_eq!(nodes[1].world, "m30_01_00_00");
        assert_eq!(nodes[1].primary_npc_id, 220);

        let mut m = MockMem::new();
        let (world, head, node, entry, chr, mods, data, phys) = (
            0x100000, 0x200000, 0x201000, 0x202000, 0x203000, 0x204000, 0x205000, 0x206000,
        );
        m.put_u64(world + OPEN_FIELD_CHR_SET_OFF + CHR_SET_ENTITY_MAP_OFF + 8, head as u64);
        m.put_u64(world + OPEN_FIELD_CHR_SET_OFF + CHR_SET_ENTITY_MAP_OFF + 16, 1);
        m.put_u32(world + CHR_SET_HOLDER_COUNT_OFF, 0);
        m.put_u64(head + 8, node as u64);
        m.put(node, &[0u8; 0x30]);
        m.put_u32(node + 0x20, 30010300);
        m.put_u64(node + 0x28, entry as u64);
        m.put_u64(entry, chr as u64);
        m.put(entry + 8, &[1, 0, 0, 0, 0, 0, 0, 0]);
        m.put_u32(chr + CHR_INS_EVENT_ENTITY_ID_OFF, 30010300);
        m.put_u32(chr + CHR_INS_NPC_ID_OFF, 220);
        m.put_u64(chr + CHR_INS_MODULES_OFF, mods as u64);
        m.put_u64(mods + MODULES_DATA_OFF, data as u64);
        m.put_u64(data + DATA_OWNER_OFF, chr as u64);
        m.put_u32(data + DATA_HP_OFF, 150);
        m.put_u32(data + DATA_MAX_HP_OFF, 300);
        m.put_u64(mods + MODULES_PHYSICS_OFF, phys as u64);
        m.put_u64(phys + PHYSICS_OWNER_OFF, chr as u64);
        for (i, v) in [3.0f32, 0.0, 4.0].into_iter().enumerate() {
            m.put(phys + PHYSICS_POSITION_OFF + i * 4, &v.to_le_bytes());
        }
        let dump = dump_nearby_entities(&mut m, world, "m30_01_00_00", [0.0; 3], [0.0; 3], 50.0, 10, "req-1");
        assert_eq!(dump["schema"], "nearby-entities/v1");
        assert_eq!(dump["id"], "req-1");
        assert_eq!(dump["entities"].as_array().unwrap().len(), 1);
        assert_eq!(dump["entities"][0]["distanceM"], 5.0);
        assert_eq!(dump["entities"][0]["hp"], 150);
        assert_eq!(dump["entities"][0]["isDead"], false);
    }
}
