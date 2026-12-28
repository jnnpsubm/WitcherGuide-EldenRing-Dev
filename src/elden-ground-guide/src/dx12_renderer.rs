//! Standalone DX12 DrawInstanced renderer for route arrows and collectible annotations.
//! Hooks IDXGISwapChain::{Present, Present1, ResizeBuffers, ResizeBuffers1} and
//! ID3D12CommandQueue::ExecuteCommandLists via atomic COM vtable patching (zero external hook crates).
//! Automatically falls back to CSEzDraw if initialization fails, if disable-dx12.txt exists,
//! or if Present has not rendered within 500 ms.

use std::{
    collections::HashMap,
    ffi::c_void,
    mem::size_of,
    path::PathBuf,
    ptr::{self, null_mut},
    sync::{
        Mutex, OnceLock,
        atomic::{AtomicBool, AtomicU64, AtomicUsize, Ordering},
    },
    time::{Duration, Instant},
};

use serde::Serialize;

use windows::{
    Win32::{
        Foundation::{HANDLE, HINSTANCE, HMODULE, HWND, LPARAM, LRESULT, RECT, WPARAM},
        Graphics::{
            Direct3D::{D3D_FEATURE_LEVEL, D3D_FEATURE_LEVEL_11_0, D3D_PRIMITIVE_TOPOLOGY_LINELIST, D3D_PRIMITIVE_TOPOLOGY_TRIANGLELIST, ID3DBlob},
            Direct3D12::*,
            Dxgi::{Common::*, *},
        },
        System::{
            LibraryLoader::{GetModuleHandleW, GetProcAddress},
            Memory::{
                MEM_COMMIT, MEMORY_BASIC_INFORMATION, PAGE_EXECUTE_READ,
                PAGE_EXECUTE_READWRITE, PAGE_EXECUTE_WRITECOPY, PAGE_GUARD, PAGE_NOACCESS,
                PAGE_PROTECTION_FLAGS, PAGE_READONLY, PAGE_READWRITE, PAGE_WRITECOPY,
                VirtualProtect, VirtualQuery,
            },
            Threading::{CreateEventW, WaitForSingleObject},
        },
        UI::WindowsAndMessaging::{
            CreateWindowExW, DefWindowProcW, DestroyWindow, RegisterClassW, UnregisterClassW,
            WNDCLASSW, WS_OVERLAPPEDWINDOW,
        },
    },
    core::{BOOL, GUID, HRESULT, IUnknown, Interface, PCSTR, PCWSTR},
};

const ARROW_VS_DXBC: &[u8] = include_bytes!("shaders/arrow_vs.dxbc");
const FLAT_VS_DXBC: &[u8] = include_bytes!("shaders/flat_vs.dxbc");
const OVERLAY_PS_DXBC: &[u8] = include_bytes!("shaders/overlay_ps.dxbc");
const GRACE_VS_DXBC: &[u8] = include_bytes!("shaders/grace_vs.dxbc");
const GRACE_PS_DXBC: &[u8] = include_bytes!("shaders/grace_ps.dxbc");

pub const MAX_ARROWS: usize = 1024;
pub const MAX_FLAT_VERTS: usize = 8192;
pub const MAX_LINE_VERTS: usize = 2048;
pub const MAX_GRACE_VERTS: usize = 24576;

#[repr(C)]
#[derive(Clone, Copy, Debug)]
pub struct ArrowInstance {
    pub pos_scale: [f32; 4], // xyz = world Havok pos, w = scale
    pub dir_pad: [f32; 4],   // xyz = direction, w = 0
    pub color: [f32; 4],     // rgba (sRGB)
}

#[repr(C)]
#[derive(Clone, Copy, Debug)]
pub struct FlatVertex {
    pub pos: [f32; 3],
    pub color: [f32; 4],
}

#[repr(C)]
#[derive(Clone, Copy, Debug)]
pub struct GraceVertex {
    pub pos: [f32; 3],
    pub uv: [f32; 4],    // ribbon: (uArcM, vCross[-1..1], endFade[0..1], 0) | particle: (cornerX, cornerY, seed, 1=spark / 2=dust)
    pub color: [f32; 4], // ribbon: (r, g, b, baseAlpha) | particle: (r, g, b, radiusM)
    pub vel: [f32; 4],   // ribbon: (0,0,0,0) | particle: (tangentDir.xyz * forwardTravelM, riseMeters)
}

#[repr(C)]
#[derive(Clone, Copy)]
struct FrameCB {
    view_proj: [[f32; 4]; 4],
    cam_pos_mode: [f32; 4], // xyz = cam pos, w = colorMode (0=SDR, 1=HDR10_PQ, 2=scRGB)
    fade_params: [f32; 4],  // x = fadeStart, y = fadeEnd, z = minAlpha, w = paperWhiteNits
    depth_params: [f32; 4], // x = near, y = far, z = occludedAlpha, w = depthEnabled (0 or 1)
    depth_dim: [f32; 4],    // x = depthW, y = depthH, z = bbW, w = bbH
    anim_params: [f32; 4],  // x = monotonic seconds, y = intensity scale, z/w = reserved
}

#[derive(Clone)]
pub struct FramePacket {
    pub enabled: bool,
    pub at: Instant,
    pub view_proj: [[f32; 4]; 4],
    pub cam_pos: [f32; 3],
    pub cam_near: f32,
    pub cam_far: f32,
    pub arrows: Vec<ArrowInstance>,
    pub grace_tris: Vec<GraceVertex>,
    pub flat_tris: Vec<FlatVertex>,
    pub flat_top_tris: Vec<FlatVertex>, // drawn with DepthFunc=ALWAYS (active target red diamond)
    pub lines: Vec<FlatVertex>,
}

impl Default for FramePacket {
    fn default() -> Self {
        Self {
            enabled: false,
            at: Instant::now(),
            view_proj: [[0.0; 4]; 4],
            cam_pos: [0.0; 3],
            cam_near: 0.05,
            cam_far: 10000.0,
            arrows: Vec::new(),
            grace_tris: Vec::new(),
            flat_tris: Vec::new(),
            flat_top_tris: Vec::new(),
            lines: Vec::new(),
        }
    }
}

#[derive(Clone, Default, Debug, Serialize)]
#[serde(rename_all = "camelCase")]
pub struct DepthProbeEntry {
    pub width: u32,
    pub height: u32,
    pub tex_format: u32,
    pub dsv_format: u32,
    pub flags: i32,
    pub deny_srv: bool,
    pub matches_backbuffer: bool,
    pub om_binds: u64,
    pub clears: u64,
    pub last_clear_depth: f32,
    pub barrier_hits: u64,
    pub depth_write_hits: u64,
    pub last_barrier_before: i32,
    pub last_barrier_after: i32,
    #[serde(skip)]
    pub last_epoch: u64,
    #[serde(skip)]
    pub last_seq: u64,
    #[serde(skip)]
    pub epoch_activity: u32,
}

#[derive(Clone, Default)]
pub struct Dx12Telemetry {
    pub installed: bool,
    pub active: bool,
    pub format: u32,
    pub color_mode: u32,
    pub width: u32,
    pub height: u32,
    pub arrows: usize,
    pub grace_tris: usize,
    pub grace_tex_native: bool,
    pub flat_tris: usize,
    pub lines: usize,
    pub present_us: f64,
    pub presents: u64,
    pub error: String,
    pub hook_mode: String,
    pub depth_mode: String,
    pub depth_active: bool,
    pub depth_active_res: String,
    pub depth_probe_tracked: usize,
    pub depth_probe_untracked_clears: u64,
    pub depth_probe_untracked_om_binds: u64,
    pub depth_probe_last_clear_depth: f32,
    pub depth_probe: Vec<DepthProbeEntry>,
}

// Unit 3D crossed-chevron arrow (4 triangles = 12 vertices; CULL_MODE_NONE renders both sides cleanly).
// Local axes: +X = side, +Y = up, +Z = forward (exact match to lib.rs::route_arrow_mesh).
const UNIT_ARROW_VERTS: [[f32; 3]; 12] = [
    // Horizontal fin (+X / -X)
    [0.0, 0.0, 0.38], [0.13, 0.0, -0.25], [0.0, 0.0, -0.06],
    [0.0, 0.0, 0.38], [0.0, 0.0, -0.06], [-0.13, 0.0, -0.25],
    // Vertical fin (+Y / -Y)
    [0.0, 0.0, 0.38], [0.0, 0.13, -0.25], [0.0, 0.0, -0.06],
    [0.0, 0.0, 0.38], [0.0, 0.0, -0.06], [0.0, -0.13, -0.25],
];

/// Build Elden Ring left-handed row-major View * Projection matrix for HLSL `mul(float4(p, 1), viewProj)`.
/// Verified directly against live Elden Ring 2.7.2.0 CSCamera::pers_cam_1:
///   row0 = right, row1 = up, row2 = forward (+Z into scene), row3 = camera Havok pos;
///   r0 x r1 = +r2 (left-handed), vertical FOV in radians.
pub fn build_view_proj(
    right: [f32; 3],
    up: [f32; 3],
    forward: [f32; 3],
    cam_pos: [f32; 3],
    fov_rad: f32,
    aspect: f32,
    near: f32,
    far: f32,
) -> Option<[[f32; 4]; 4]> {
    if !fov_rad.is_finite() || fov_rad <= 0.05 || fov_rad >= 3.0
        || !aspect.is_finite() || aspect <= 0.2 || aspect >= 8.0
    {
        return None;
    }
    let n = if near.is_finite() && near > 0.001 { near } else { 0.05 };
    let f_plane = if far.is_finite() && far > n + 1.0 { far } else { 10000.0 };
    let fy = 1.0 / (fov_rad * 0.5).tan();
    let fx = fy / aspect;
    let a = f_plane / (f_plane - n);
    let b = -(f_plane * n) / (f_plane - n);

    let dot = |u: [f32; 3], v: [f32; 3]| u[0] * v[0] + u[1] * v[1] + u[2] * v[2];
    let tx = -dot(cam_pos, right);
    let ty = -dot(cam_pos, up);
    let tz = -dot(cam_pos, forward);

    // Row-vector multiplication: [px, py, pz, 1] * M
    // col0 = fx * [rx, ry, rz, tx]
    // col1 = fy * [ux, uy, uz, ty]
    // col2 = [a*fx_z, a*fy_z, a*fz_z, a*tz + b]
    // col3 = [forward.x, forward.y, forward.z, tz]
    Some([
        [right[0] * fx, up[0] * fy, forward[0] * a, forward[0]],
        [right[1] * fx, up[1] * fy, forward[1] * a, forward[1]],
        [right[2] * fx, up[2] * fy, forward[2] * a, forward[2]],
        [tx * fx,       ty * fy,    tz * a + b,     tz],
    ])
}

// ---------- Global hook state ----------

type FnPresent = unsafe extern "system" fn(*mut c_void, u32, DXGI_PRESENT) -> HRESULT;
type FnPresent1 = unsafe extern "system" fn(*mut c_void, u32, DXGI_PRESENT, *const DXGI_PRESENT_PARAMETERS) -> HRESULT;
type FnResizeBuffers = unsafe extern "system" fn(*mut c_void, u32, u32, u32, DXGI_FORMAT, u32) -> HRESULT;
type FnResizeBuffers1 = unsafe extern "system" fn(*mut c_void, u32, u32, u32, DXGI_FORMAT, u32, *const u32, *const *mut c_void) -> HRESULT;
type FnExecuteCommandLists = unsafe extern "system" fn(*mut c_void, u32, *const *mut c_void);
type FnCreateDepthStencilView = unsafe extern "system" fn(*mut c_void, *mut c_void, *const D3D12_DEPTH_STENCIL_VIEW_DESC, D3D12_CPU_DESCRIPTOR_HANDLE);
type FnResourceBarrier = unsafe extern "system" fn(*mut c_void, u32, *const D3D12_RESOURCE_BARRIER);
type FnOMSetRenderTargets = unsafe extern "system" fn(*mut c_void, u32, *const D3D12_CPU_DESCRIPTOR_HANDLE, BOOL, *const D3D12_CPU_DESCRIPTOR_HANDLE);
type FnClearDepthStencilView = unsafe extern "system" fn(*mut c_void, D3D12_CPU_DESCRIPTOR_HANDLE, D3D12_CLEAR_FLAGS, f32, u8, u32, *const RECT);
type FnGetProcAddress = unsafe extern "system" fn(HMODULE, *const u8) -> *mut c_void;
type FnD3D12CreateDevice = unsafe extern "system" fn(*mut c_void, D3D_FEATURE_LEVEL, *const GUID, *mut *mut c_void) -> HRESULT;
type FnD3D12SerializeRootSignature = unsafe extern "system" fn(*const D3D12_ROOT_SIGNATURE_DESC, D3D_ROOT_SIGNATURE_VERSION, *mut *mut c_void, *mut *mut c_void) -> HRESULT;
type FnCreateDXGIFactory1 = unsafe extern "system" fn(*const GUID, *mut *mut c_void) -> HRESULT;
type FnCreateDXGIFactory2 = unsafe extern "system" fn(u32, *const GUID, *mut *mut c_void) -> HRESULT;

/// Return COM canonical `IUnknown` identity pointer without retaining any extra COM reference count.
/// Guarantees identity matches across DXGI/D3D12Core/Streamline/GPU-PV wrapper interfaces.
#[inline]
fn canonical_unk_id<T: Interface>(obj: &T) -> usize {
    obj.cast::<IUnknown>()
        .map(|u| u.as_raw() as usize)
        .unwrap_or_else(|_| obj.as_raw() as usize)
}

#[inline]
fn canonical_device_id(dev: &ID3D12Device) -> usize {
    canonical_unk_id(dev)
}

/// Returns true iff `queue_raw`'s current vtable `ExecuteCommandLists` slot points to our hook.
/// Prevents cross-vtable type-confusion crashes on Streamline/ReShade multi-wrapper stacks.
#[inline]
unsafe fn queue_vtable_is_hooked(queue_raw: *mut c_void) -> bool {
    if queue_raw.is_null() {
        return false;
    }
    let q_vtbl = unsafe { *(queue_raw as *const *const ID3D12CommandQueue_Vtbl) };
    if q_vtbl.is_null() {
        return false;
    }
    let slot_fn = unsafe { (*q_vtbl).ExecuteCommandLists as usize };
    slot_fn == hook_execute_command_lists as *const () as usize
}

/// Resolve a symbol from an already-loaded system/proxy DLL via GetModuleHandleW + GetProcAddress.
/// Keeping ZERO static imports of `d3d12.dll` and `dxgi.dll` in `elden_ground_guide.dll` is critical
/// for ME3 early loading: otherwise Windows PE Loader pulls `Game\D3D12.dll` (ERSS-FG / Streamline)
/// into the process seconds before `eldenring.exe` creates its window, conflicting with ReShade/RenoDX.
unsafe fn resolve_loaded_proc(module_utf16_nul: &[u16], proc_ascii_nul: &[u8]) -> Result<*const c_void, String> {
    let hmod = unsafe { GetModuleHandleW(PCWSTR(module_utf16_nul.as_ptr())) }
        .map_err(|e| format!("GetModuleHandleW failed: {e}"))?;
    let Some(fp) = (unsafe { GetProcAddress(hmod, PCSTR(proc_ascii_nul.as_ptr())) }) else {
        return Err("GetProcAddress returned null".into());
    };
    Ok(fp as *const c_void)
}

unsafe fn dyn_d3d12_serialize_root_signature(
    rs_desc: &D3D12_ROOT_SIGNATURE_DESC,
    version: D3D_ROOT_SIGNATURE_VERSION,
) -> Result<ID3DBlob, String> {
    const D3D12_W: &[u16] = &[b'd' as u16, b'3' as u16, b'd' as u16, b'1' as u16, b'2' as u16, b'.' as u16, b'd' as u16, b'l' as u16, b'l' as u16, 0];
    let fp = unsafe { resolve_loaded_proc(D3D12_W, b"D3D12SerializeRootSignature\0") }?;
    let f: FnD3D12SerializeRootSignature = unsafe { std::mem::transmute(fp) };
    let mut blob_raw: *mut c_void = null_mut();
    let mut err_raw: *mut c_void = null_mut();
    let hr = unsafe { f(rs_desc, version, &mut blob_raw, &mut err_raw) };
    if !err_raw.is_null() {
        let _err: ID3DBlob = unsafe { ID3DBlob::from_raw(err_raw) };
    }
    if hr.is_err() {
        return Err(format!("SerializeRootSignature: 0x{:08X}", hr.0 as u32));
    }
    if blob_raw.is_null() {
        return Err("null root sig blob".into());
    }
    Ok(unsafe { ID3DBlob::from_raw(blob_raw) })
}

unsafe fn dyn_create_dxgi_factory4() -> Result<IDXGIFactory4, String> {
    const DXGI_W: &[u16] = &[b'd' as u16, b'x' as u16, b'g' as u16, b'i' as u16, b'.' as u16, b'd' as u16, b'l' as u16, b'l' as u16, 0];
    let fp = unsafe { resolve_loaded_proc(DXGI_W, b"CreateDXGIFactory1\0") }?;
    let f: FnCreateDXGIFactory1 = unsafe { std::mem::transmute(fp) };
    let mut raw: *mut c_void = null_mut();
    let hr = unsafe { f(&IDXGIFactory4::IID, &mut raw) };
    if hr.is_err() || raw.is_null() {
        return Err(format!("CreateDXGIFactory1: 0x{:08X}", hr.0 as u32));
    }
    Ok(unsafe { IDXGIFactory4::from_raw(raw) })
}

unsafe fn dyn_d3d12_create_device(adapter: &IDXGIAdapter1) -> Result<ID3D12Device, String> {
    const D3D12_W: &[u16] = &[b'd' as u16, b'3' as u16, b'd' as u16, b'1' as u16, b'2' as u16, b'.' as u16, b'd' as u16, b'l' as u16, b'l' as u16, 0];
    let fp = unsafe { resolve_loaded_proc(D3D12_W, b"D3D12CreateDevice\0") }?;
    let f: FnD3D12CreateDevice = unsafe { std::mem::transmute(fp) };
    let mut raw: *mut c_void = null_mut();
    let hr = unsafe { f(adapter.as_raw(), D3D_FEATURE_LEVEL_11_0, &ID3D12Device::IID, &mut raw) };
    if hr.is_err() || raw.is_null() {
        return Err(format!("D3D12CreateDevice: 0x{:08X}", hr.0 as u32));
    }
    Ok(unsafe { ID3D12Device::from_raw(raw) })
}
type FnCreateCommandQueue = unsafe extern "system" fn(*mut c_void, *const D3D12_COMMAND_QUEUE_DESC, *const GUID, *mut *mut c_void) -> HRESULT;
type FnCreateCommandList = unsafe extern "system" fn(*mut c_void, u32, D3D12_COMMAND_LIST_TYPE, *mut c_void, *mut c_void, *const GUID, *mut *mut c_void) -> HRESULT;
type FnCreateSwapChainForHwnd = unsafe extern "system" fn(*mut c_void, *mut c_void, HWND, *const DXGI_SWAP_CHAIN_DESC1, *const DXGI_SWAP_CHAIN_FULLSCREEN_DESC, *mut c_void, *mut *mut c_void) -> HRESULT;
type FnCreateSwapChain = unsafe extern "system" fn(*mut c_void, *mut c_void, *const DXGI_SWAP_CHAIN_DESC, *mut *mut c_void) -> HRESULT;

static ORIG_PRESENT: AtomicUsize = AtomicUsize::new(0);
static ORIG_PRESENT1: AtomicUsize = AtomicUsize::new(0);
static ORIG_RESIZE: AtomicUsize = AtomicUsize::new(0);
static ORIG_RESIZE1: AtomicUsize = AtomicUsize::new(0);
static ORIG_EXEC_CMD_LISTS: AtomicUsize = AtomicUsize::new(0);
static ORIG_CREATE_DSV: AtomicUsize = AtomicUsize::new(0);
static ORIG_RESOURCE_BARRIER: AtomicUsize = AtomicUsize::new(0);
static ORIG_OM_SET_RT: AtomicUsize = AtomicUsize::new(0);
static ORIG_CLEAR_DSV: AtomicUsize = AtomicUsize::new(0);
static ORIG_GET_PROC_ADDRESS: AtomicUsize = AtomicUsize::new(0);
static ORIG_D3D12_CREATE_DEVICE: AtomicUsize = AtomicUsize::new(0);
static ORIG_CREATE_DXGI_FACTORY1: AtomicUsize = AtomicUsize::new(0);
static ORIG_CREATE_DXGI_FACTORY2: AtomicUsize = AtomicUsize::new(0);
static ORIG_CREATE_DXGI_FACTORY: AtomicUsize = AtomicUsize::new(0);
static ORIG_CREATE_CMD_QUEUE: AtomicUsize = AtomicUsize::new(0);
static ORIG_CREATE_CMD_LIST: AtomicUsize = AtomicUsize::new(0);
static ORIG_CREATE_SC_HWND: AtomicUsize = AtomicUsize::new(0);
static ORIG_CREATE_SC: AtomicUsize = AtomicUsize::new(0);

static IAT_PATCHED: AtomicBool = AtomicBool::new(false);
static IAT_SKIPPED_INTERPOSER: AtomicBool = AtomicBool::new(false);
static IAT_SKIPPED_DEFAULT: AtomicBool = AtomicBool::new(false);
static EARLY_BOOT_SEEN: AtomicBool = AtomicBool::new(false);
static HOOK_MODE_CODE: AtomicUsize = AtomicUsize::new(0); // 0=none, 1=iat_early, 2=post_boot_fallback

// Step 1/2 read-only depth probe & zero-barrier scene depth occlusion (ticket 20261123-210654-7a70cdcb).
const MAX_TRACKED_DEPTH: usize = 64;
const MAX_IGNORED_BARRIER: usize = 128;
static OWN_DSV_TEX: AtomicUsize = AtomicUsize::new(0);
static TRACKED_DEPTH_COUNT: AtomicUsize = AtomicUsize::new(0);
static TRACKED_DEPTH_RES: [AtomicUsize; MAX_TRACKED_DEPTH] = [const { AtomicUsize::new(0) }; MAX_TRACKED_DEPTH];
static IGNORED_BARRIER_COUNT: AtomicUsize = AtomicUsize::new(0);
static IGNORED_BARRIER_RES: [AtomicUsize; MAX_IGNORED_BARRIER] = [const { AtomicUsize::new(0) }; MAX_IGNORED_BARRIER];
static TRACKED_DSV_COUNT: AtomicUsize = AtomicUsize::new(0);
static TRACKED_DSV_HANDLE: [AtomicUsize; MAX_TRACKED_DEPTH] = [const { AtomicUsize::new(0) }; MAX_TRACKED_DEPTH];
static UNTRACKED_DSV_CLEARS: AtomicU64 = AtomicU64::new(0);
static UNTRACKED_DSV_OM_BINDS: AtomicU64 = AtomicU64::new(0);
static LAST_ANY_CLEAR_DEPTH_BITS: AtomicU64 = AtomicU64::new(0x7FC0_0000); // NaN sentinel until first clear
static FRAME_EPOCH: AtomicU64 = AtomicU64::new(1);
static TOUCH_SEQ: AtomicU64 = AtomicU64::new(1);
static LAST_DEPTH_MODE_POLL_MS: AtomicU64 = AtomicU64::new(0);
static CACHED_DEPTH_MODE: AtomicUsize = AtomicUsize::new(1); // 0=off, 1=soft (default), 2=hard

#[derive(Clone, Copy, Debug, PartialEq, Eq)]
enum DepthMode {
    Off,
    Soft,
    Hard,
}

impl DepthMode {
    fn as_str(self) -> &'static str {
        match self {
            DepthMode::Off => "off",
            DepthMode::Soft => "soft",
            DepthMode::Hard => "hard",
        }
    }
    fn occ_alphas(self) -> (f32, f32) {
        match self {
            DepthMode::Off => (1.0, 1.0),
            DepthMode::Soft => (0.22, 0.55), // soft translucent ghost behind walls; active target stays clearer
            DepthMode::Hard => (0.0, 0.0),   // strict physical occlusion
        }
    }
    fn route_occ_alpha(self) -> f32 {
        match self {
            DepthMode::Off => 1.0,
            DepthMode::Soft => 0.30, // ticket 20261130-120315-430ef96d: clearly distinct cool ghost behind floors/walls while retaining body width
            DepthMode::Hard => 0.0,
        }
    }
}

fn parse_depth_mode(text: &str) -> DepthMode {
    match text.trim().to_ascii_lowercase().as_str() {
        "off" | "0" | "false" | "disabled" | "none" => DepthMode::Off,
        "hard" | "strict" | "opaque" | "full" => DepthMode::Hard,
        _ => DepthMode::Soft,
    }
}

fn current_depth_mode() -> DepthMode {
    let now = now_ms();
    let prev = LAST_DEPTH_MODE_POLL_MS.load(Ordering::Relaxed);
    if now == 0 || now.saturating_sub(prev) >= 500 {
        LAST_DEPTH_MODE_POLL_MS.store(now, Ordering::Relaxed);
        let code = if let Some(root) = ROOT_DIR.get() {
            if root.join("disable-dx12-depth.txt").exists() {
                0
            } else if let Ok(txt) = std::fs::read_to_string(root.join("dx12-depth-mode.txt")) {
                match parse_depth_mode(&txt) {
                    DepthMode::Off => 0,
                    DepthMode::Soft => 1,
                    DepthMode::Hard => 2,
                }
            } else {
                1
            }
        } else {
            1
        };
        CACHED_DEPTH_MODE.store(code, Ordering::Relaxed);
    }
    match CACHED_DEPTH_MODE.load(Ordering::Relaxed) {
        0 => DepthMode::Off,
        2 => DepthMode::Hard,
        _ => DepthMode::Soft,
    }
}

fn depth_srv_format(tex_format: u32) -> Option<DXGI_FORMAT> {
    match DXGI_FORMAT(tex_format as i32) {
        DXGI_FORMAT_R32G8X24_TYPELESS => Some(DXGI_FORMAT_R32_FLOAT_X8X24_TYPELESS), // 19 -> 21 (Elden Ring main D32S8)
        DXGI_FORMAT_R32_TYPELESS | DXGI_FORMAT_D32_FLOAT => Some(DXGI_FORMAT_R32_FLOAT), // 53/40 -> 41
        DXGI_FORMAT_R24G8_TYPELESS => Some(DXGI_FORMAT_R24_UNORM_X8_TYPELESS), // 44 -> 46
        DXGI_FORMAT_R16_TYPELESS | DXGI_FORMAT_D16_UNORM => Some(DXGI_FORMAT_R16_UNORM), // 54/55 -> 56
        _ => None,
    }
}

#[derive(Clone, Copy, Debug)]
struct ActiveDepthPick {
    res_ptr: usize,
    width: u32,
    height: u32,
    tex_format: u32,
    srv_format: DXGI_FORMAT,
    barrier_after: i32,
}

#[derive(Default)]
struct DepthProbeState {
    dsv_to_res: HashMap<usize, usize>,
    resources: HashMap<usize, DepthProbeEntry>,
}

static DEPTH_PROBE: OnceLock<Mutex<DepthProbeState>> = OnceLock::new();
fn depth_probe_lock() -> &'static Mutex<DepthProbeState> {
    DEPTH_PROBE.get_or_init(|| Mutex::new(DepthProbeState::default()))
}

fn fast_contains(table: &[AtomicUsize; MAX_TRACKED_DEPTH], count: &AtomicUsize, needle: usize) -> bool {
    let n = count.load(Ordering::Acquire).min(MAX_TRACKED_DEPTH);
    for i in 0..n {
        if table[i].load(Ordering::Relaxed) == needle {
            return true;
        }
    }
    false
}

fn fast_insert(table: &[AtomicUsize; MAX_TRACKED_DEPTH], count: &AtomicUsize, val: usize) {
    if val == 0 || fast_contains(table, count, val) {
        return;
    }
    let idx = count.load(Ordering::Acquire);
    if idx < MAX_TRACKED_DEPTH {
        table[idx].store(val, Ordering::Release);
        count.store(idx + 1, Ordering::Release);
    }
}

fn probe_record_dsv(p_res: *mut c_void, p_desc: *const D3D12_DEPTH_STENCIL_VIEW_DESC, dest: D3D12_CPU_DESCRIPTOR_HANDLE) {
    if p_res.is_null() || dest.ptr == 0 {
        return;
    }
    let res_ptr = p_res as usize;
    if res_ptr == OWN_DSV_TEX.load(Ordering::Acquire) {
        return;
    }
    let Some(res) = (unsafe { ID3D12Resource::from_raw_borrowed(&p_res) }) else { return; };
    let desc = unsafe { res.GetDesc() };
    if desc.Dimension != D3D12_RESOURCE_DIMENSION_TEXTURE2D || desc.Width < 640 || desc.Height < 360 || desc.SampleDesc.Count != 1 {
        return;
    }
    let dsv_fmt = if p_desc.is_null() {
        desc.Format.0 as u32
    } else {
        let f = unsafe { (*p_desc).Format.0 as u32 };
        if f == 0 { desc.Format.0 as u32 } else { f }
    };
    let flags = desc.Flags.0;
    let deny_srv = (flags & D3D12_RESOURCE_FLAG_DENY_SHADER_RESOURCE.0) != 0;
    if let Ok(mut st) = depth_probe_lock().lock() {
        st.dsv_to_res.insert(dest.ptr, res_ptr);
        let entry = st.resources.entry(res_ptr).or_default();
        entry.width = desc.Width as u32;
        entry.height = desc.Height;
        entry.tex_format = desc.Format.0 as u32;
        entry.dsv_format = dsv_fmt;
        entry.flags = flags;
        entry.deny_srv = deny_srv;
    }
    fast_insert(&TRACKED_DEPTH_RES, &TRACKED_DEPTH_COUNT, res_ptr);
    fast_insert(&TRACKED_DSV_HANDLE, &TRACKED_DSV_COUNT, dest.ptr);
}

fn probe_record_om_dsv(dsv_ptr: usize) {
    if dsv_ptr == 0 || !fast_contains(&TRACKED_DSV_HANDLE, &TRACKED_DSV_COUNT, dsv_ptr) {
        return;
    }
    let epoch = FRAME_EPOCH.load(Ordering::Relaxed);
    let seq = TOUCH_SEQ.fetch_add(1, Ordering::Relaxed);
    if let Ok(mut st) = depth_probe_lock().try_lock() {
        if let Some(&res_ptr) = st.dsv_to_res.get(&dsv_ptr) {
            if let Some(e) = st.resources.get_mut(&res_ptr) {
                if e.last_epoch != epoch {
                    e.epoch_activity = 0;
                }
                e.om_binds += 1;
                e.epoch_activity = e.epoch_activity.saturating_add(1);
                e.last_epoch = epoch;
                e.last_seq = seq;
            }
        }
    }
}

fn probe_record_clear_dsv(dsv_ptr: usize, depth: f32) {
    if dsv_ptr == 0 || !fast_contains(&TRACKED_DSV_HANDLE, &TRACKED_DSV_COUNT, dsv_ptr) {
        return;
    }
    let epoch = FRAME_EPOCH.load(Ordering::Relaxed);
    let seq = TOUCH_SEQ.fetch_add(1, Ordering::Relaxed);
    if let Ok(mut st) = depth_probe_lock().try_lock() {
        if let Some(&res_ptr) = st.dsv_to_res.get(&dsv_ptr) {
            if let Some(e) = st.resources.get_mut(&res_ptr) {
                if e.last_epoch != epoch {
                    e.epoch_activity = 0;
                }
                e.clears += 1;
                e.last_clear_depth = depth;
                e.last_epoch = epoch;
                e.last_seq = seq;
            }
        }
    }
}

fn fast_contains_slice(table: &[AtomicUsize], count: &AtomicUsize, needle: usize) -> bool {
    let n = count.load(Ordering::Acquire).min(table.len());
    for i in 0..n {
        if table[i].load(Ordering::Relaxed) == needle {
            return true;
        }
    }
    false
}

fn fast_insert_slice(table: &[AtomicUsize], count: &AtomicUsize, val: usize) {
    if val == 0 || fast_contains_slice(table, count, val) {
        return;
    }
    let idx = count.load(Ordering::Acquire);
    if idx < table.len() {
        table[idx].store(val, Ordering::Release);
        count.store(idx + 1, Ordering::Release);
    }
}

/// Zero-toggle auto-discovery: when Elden Ring transitions a depth texture out of `DEPTH_WRITE`,
/// inspect its `D3D12_RESOURCE_DESC` ONCE and register it without needing `CreateDepthStencilView`
/// (so post-boot injection locks onto the main depth buffer on frame 1 without toggling resolution!).
fn probe_discover_depth_from_barrier(res_ptr: usize, state_before: i32, state_after: i32, epoch: u64, seq: u64) {
    if res_ptr == 0 || res_ptr == OWN_DSV_TEX.load(Ordering::Acquire) {
        return;
    }
    let raw = res_ptr as *mut c_void;
    let Some(res) = (unsafe { ID3D12Resource::from_raw_borrowed(&raw) }) else {
        fast_insert_slice(&IGNORED_BARRIER_RES, &IGNORED_BARRIER_COUNT, res_ptr);
        return;
    };
    let desc = unsafe { res.GetDesc() };
    let flags = desc.Flags.0;
    let is_depth_tex = desc.Dimension == D3D12_RESOURCE_DIMENSION_TEXTURE2D
        && desc.Width >= 640
        && desc.Height >= 360
        && desc.SampleDesc.Count == 1
        && (flags & D3D12_RESOURCE_FLAG_ALLOW_DEPTH_STENCIL.0) != 0;
    if !is_depth_tex {
        fast_insert_slice(&IGNORED_BARRIER_RES, &IGNORED_BARRIER_COUNT, res_ptr);
        return;
    }
    let deny_srv = (flags & D3D12_RESOURCE_FLAG_DENY_SHADER_RESOURCE.0) != 0;
    let tex_fmt = desc.Format.0 as u32;
    if let Ok(mut st) = depth_probe_lock().try_lock() {
        let entry = st.resources.entry(res_ptr).or_default();
        entry.width = desc.Width as u32;
        entry.height = desc.Height;
        entry.tex_format = tex_fmt;
        entry.flags = flags;
        entry.deny_srv = deny_srv;
        if entry.last_epoch != epoch {
            entry.epoch_activity = 0;
        }
        entry.barrier_hits += 1;
        entry.depth_write_hits += 1;
        entry.epoch_activity = entry.epoch_activity.saturating_add(1);
        entry.last_barrier_before = state_before;
        entry.last_barrier_after = state_after;
        entry.last_epoch = epoch;
        entry.last_seq = seq;
        fast_insert(&TRACKED_DEPTH_RES, &TRACKED_DEPTH_COUNT, res_ptr);
    }
}

fn probe_record_barriers(num: u32, barriers: *const D3D12_RESOURCE_BARRIER) {
    if num == 0 || num > 256 || barriers.is_null() {
        return;
    }
    let slice = unsafe { std::slice::from_raw_parts(barriers, num as usize) };
    let epoch = FRAME_EPOCH.load(Ordering::Relaxed);
    let dw_bit = D3D12_RESOURCE_STATE_DEPTH_WRITE.0;
    for b in slice {
        if b.Type != D3D12_RESOURCE_BARRIER_TYPE_TRANSITION {
            continue;
        }
        let tr = unsafe { &*b.Anonymous.Transition };
        let res_ptr = unsafe { *(&tr.pResource as *const _ as *const usize) };
        if res_ptr == 0 {
            continue;
        }
        let from_depth_write = (tr.StateBefore.0 & dw_bit) != 0;
        if fast_contains(&TRACKED_DEPTH_RES, &TRACKED_DEPTH_COUNT, res_ptr) {
            let seq = TOUCH_SEQ.fetch_add(1, Ordering::Relaxed);
            if let Ok(mut st) = depth_probe_lock().try_lock() {
                if let Some(e) = st.resources.get_mut(&res_ptr) {
                    if e.last_epoch != epoch {
                        e.epoch_activity = 0;
                    }
                    e.barrier_hits += 1;
                    if from_depth_write {
                        e.depth_write_hits += 1;
                        e.epoch_activity = e.epoch_activity.saturating_add(1);
                    }
                    e.last_barrier_before = tr.StateBefore.0;
                    e.last_barrier_after = tr.StateAfter.0;
                    e.last_epoch = epoch;
                    e.last_seq = seq;
                }
            }
        } else if from_depth_write
            && TRACKED_DEPTH_COUNT.load(Ordering::Relaxed) < MAX_TRACKED_DEPTH
            && !fast_contains_slice(&IGNORED_BARRIER_RES, &IGNORED_BARRIER_COUNT, res_ptr)
        {
            let seq = TOUCH_SEQ.fetch_add(1, Ordering::Relaxed);
            probe_discover_depth_from_barrier(res_ptr, tr.StateBefore.0, tr.StateAfter.0, epoch, seq);
        }
    }
}

fn is_scaled_main_depth_format(tex_format: u32) -> Option<u8> {
    // Format priority rank for Tier-2 scaled depth fallback (higher = better).
    // Excludes 16-bit formats (R16_TYPELESS / D16_UNORM) which Elden Ring uses for shadow maps.
    match DXGI_FORMAT(tex_format as i32) {
        DXGI_FORMAT_R32G8X24_TYPELESS => Some(3),                  // Elden Ring main scene D32S8 (19)
        DXGI_FORMAT_R32_TYPELESS | DXGI_FORMAT_D32_FLOAT => Some(2), // 32-bit float depth (39/40)
        DXGI_FORMAT_R24G8_TYPELESS => Some(1),                     // 24-bit depth+stencil (44)
        _ => None,
    }
}

fn is_scaled_depth_dim_compatible(w: u32, h: u32, bb_w: u32, bb_h: u32) -> bool {
    if w == 0 || h == 0 || bb_w == 0 || bb_h == 0 {
        return false;
    }
    let min_w = 640u32.max(((bb_w as u64) * 45 / 100) as u32);
    let max_w = bb_w.saturating_mul(2);
    let min_h = 360u32.max(((bb_h as u64) * 45 / 100) as u32);
    let max_h = bb_h.saturating_mul(2);
    if w < min_w || w > max_w || h < min_h || h > max_h {
        return false;
    }
    let bb_aspect = (bb_w as f64) / (bb_h as f64);
    let e_aspect = (w as f64) / (h as f64);
    ((e_aspect - bb_aspect).abs() / bb_aspect) <= 0.03
}

/// Select the active main-scene depth buffer touched in `cur_epoch` whose tracked state ALREADY
/// contains `PIXEL_SHADER_RESOURCE` (zero barrier mutations, zero extra VRAM copies, UAF-safe).
/// Two-tier selection:
///   - Tier 1 (preferred): exact backbuffer match (`width == bb_w && height == bb_h`), keeping 100% native behavior.
///   - Tier 2 (scaled fallback): same aspect ratio (<=3% diff), resolution in [max(640,45%), 200%] of backbuffer,
///     non-16-bit main-scene depth format, ranked by (format_rank, coarse_activity_bucket, pixel_area, last_seq)
///     so dynamic-res / 80% render-scale / DLSS / FSR main depth (e.g. 2048x1152 for 2560x1440) is selected cleanly
///     over half-res depth (1024x576) and shadow maps (4096x2048 / 3072x2048).
fn pick_active_depth_buffer(bb_w: u32, bb_h: u32, cur_epoch: u64) -> Option<ActiveDepthPick> {
    let st = depth_probe_lock().try_lock().ok()?;
    let psr_bit = D3D12_RESOURCE_STATE_PIXEL_SHADER_RESOURCE.0;
    let global_clear = f32::from_bits(LAST_ANY_CLEAR_DEPTH_BITS.load(Ordering::Relaxed) as u32);
    let mut best_exact: Option<(u64, ActiveDepthPick)> = None;
    let mut best_scaled: Option<((u8, u32, std::cmp::Reverse<u32>, u64, u64), ActiveDepthPick)> = None;
    for (&res_ptr, e) in &st.resources {
        if res_ptr == 0 || e.deny_srv {
            continue;
        }
        // Reject unused/COPY_DEST-only scratch buffers: require real DSV binds OR real DEPTH_WRITE transitions
        if (e.om_binds == 0 && e.depth_write_hits == 0) || e.last_epoch != cur_epoch {
            continue;
        }
        if (e.last_barrier_after & psr_bit) == 0 {
            continue;
        }
        // Only activate when Reverse-Z (clearDepth == 0.0) is confirmed
        if e.clears > 0 {
            if e.last_clear_depth > 0.01 {
                continue;
            }
        } else if global_clear.is_finite() && global_clear > 0.01 {
            continue;
        }
        let Some(srv_format) = depth_srv_format(e.tex_format) else {
            continue;
        };
        let pick = ActiveDepthPick {
            res_ptr,
            width: e.width,
            height: e.height,
            tex_format: e.tex_format,
            srv_format,
            barrier_after: e.last_barrier_after,
        };
        if e.width == bb_w && e.height == bb_h {
            if best_exact.is_none_or(|(seq, _)| e.last_seq > seq) {
                best_exact = Some((e.last_seq, pick));
            }
        } else if best_exact.is_none()
            && is_scaled_depth_dim_compatible(e.width, e.height, bb_w, bb_h)
        {
            let Some(fmt_rank) = is_scaled_main_depth_format(e.tex_format) else {
                continue;
            };
            // Prefer current-epoch activity so dynamic-res switches immediately pick the newly active
            // main depth buffer over a long-lived auxiliary half-res buffer; fall back to cumulative hits
            // if only lifetime counters are populated.
            let eff_activity = if e.epoch_activity > 0 {
                e.epoch_activity as u64
            } else {
                e.om_binds.saturating_add(e.depth_write_hits)
            };
            let activity_bucket = (64 - eff_activity.leading_zeros()) / 2;
            // Prefer resolution closest to backbuffer width (e.g. 0.8x beats both 0.5x half-res and 2.0x oversized)
            let scale_dist_permille = (((e.width as f64) / (bb_w as f64)).ln().abs() * 1000.0).round() as u32;
            let pixels = (e.width as u64) * (e.height as u64);
            let key = (fmt_rank, activity_bucket, std::cmp::Reverse(scale_dist_permille), pixels, e.last_seq);
            if best_scaled.is_none_or(|(k, _)| key > k) {
                best_scaled = Some((key, pick));
            }
        }
    }
    best_exact.map(|(_, p)| p).or_else(|| best_scaled.map(|(_, p)| p))
}

fn clear_depth_probe() {
    FRAME_EPOCH.fetch_add(1, Ordering::AcqRel);
    TRACKED_DEPTH_COUNT.store(0, Ordering::Release);
    TRACKED_DSV_COUNT.store(0, Ordering::Release);
    IGNORED_BARRIER_COUNT.store(0, Ordering::Release);
    for slot in &TRACKED_DEPTH_RES {
        slot.store(0, Ordering::Release);
    }
    for slot in &TRACKED_DSV_HANDLE {
        slot.store(0, Ordering::Release);
    }
    for slot in &IGNORED_BARRIER_RES {
        slot.store(0, Ordering::Release);
    }
    if let Ok(mut st) = depth_probe_lock().lock() {
        st.dsv_to_res.clear();
        st.resources.clear();
    }
}

fn snapshot_depth_probe(bb_w: u32, bb_h: u32) -> (usize, Vec<DepthProbeEntry>) {
    let Ok(st) = depth_probe_lock().try_lock() else { return (0, Vec::new()); };
    let total = st.resources.len();
    let mut list: Vec<DepthProbeEntry> = st.resources.values().cloned().map(|mut e| {
        e.matches_backbuffer = bb_w > 0 && bb_h > 0 && e.width == bb_w && e.height == bb_h;
        e
    }).collect();
    list.sort_by(|a, b| {
        b.matches_backbuffer.cmp(&a.matches_backbuffer)
            .then_with(|| b.depth_write_hits.cmp(&a.depth_write_hits))
            .then_with(|| b.om_binds.cmp(&a.om_binds))
            .then_with(|| b.clears.cmp(&a.clears))
    });
    list.truncate(6);
    (total, list)
}

static HOOKS_INSTALLED: AtomicBool = AtomicBool::new(false);
static DX12_DISABLED: AtomicBool = AtomicBool::new(false);
static IN_PRESENT: AtomicBool = AtomicBool::new(false);
static IN_DUMMY_INIT: AtomicBool = AtomicBool::new(false);
static CAPTURED_QUEUE: AtomicUsize = AtomicUsize::new(0);
static CAPTURED_QUEUE_DEV: AtomicUsize = AtomicUsize::new(0);
static CAPTURED_QUEUE_LIVE: AtomicBool = AtomicBool::new(false);
static SC_FALLBACK_SC: AtomicUsize = AtomicUsize::new(0);
static SC_FALLBACK_QUEUE: AtomicUsize = AtomicUsize::new(0);
static SC_FALLBACK_DEV: AtomicUsize = AtomicUsize::new(0);
static TARGET_DEVICE: AtomicUsize = AtomicUsize::new(0);
static LAST_PRESENT_MS: AtomicU64 = AtomicU64::new(0);
static PRESENT_HITS: AtomicU64 = AtomicU64::new(0);
static START_INSTANT: OnceLock<Instant> = OnceLock::new();

static PACKET: OnceLock<Mutex<FramePacket>> = OnceLock::new();
static RENDERER: OnceLock<Mutex<Option<Dx12State>>> = OnceLock::new();
static TELEMETRY: OnceLock<Mutex<Dx12Telemetry>> = OnceLock::new();
static ROOT_DIR: OnceLock<PathBuf> = OnceLock::new();

fn packet_lock() -> &'static Mutex<FramePacket> {
    PACKET.get_or_init(|| Mutex::new(FramePacket::default()))
}
fn renderer_lock() -> &'static Mutex<Option<Dx12State>> {
    RENDERER.get_or_init(|| Mutex::new(None))
}
fn telemetry_lock() -> &'static Mutex<Dx12Telemetry> {
    TELEMETRY.get_or_init(|| Mutex::new(Dx12Telemetry::default()))
}
fn now_ms() -> u64 {
    START_INSTANT.get_or_init(Instant::now).elapsed().as_millis() as u64 + 1
}

pub fn publish_frame(packet: FramePacket) {
    if let Ok(mut slot) = packet_lock().try_lock() {
        *slot = packet;
    }
}

pub fn is_active() -> bool {
    if DX12_DISABLED.load(Ordering::Relaxed) || !HOOKS_INSTALLED.load(Ordering::Relaxed) {
        return false;
    }
    let last = LAST_PRESENT_MS.load(Ordering::Relaxed);
    last > 0 && now_ms().saturating_sub(last) < 500
}

pub fn telemetry() -> Dx12Telemetry {
    let mut t = telemetry_lock().try_lock().map(|g| g.clone()).unwrap_or_default();
    t.installed = HOOKS_INSTALLED.load(Ordering::Relaxed);
    t.active = is_active();
    t.hook_mode = match HOOK_MODE_CODE.load(Ordering::Relaxed) {
        1 => "iat_early".into(),
        2 => "post_boot_fallback".into(),
        3 => "live_singleton".into(),
        _ => {
            if IAT_PATCHED.load(Ordering::Relaxed) {
                "iat_armed".into()
            } else if IAT_SKIPPED_INTERPOSER.load(Ordering::Relaxed) {
                "iat_skipped_interposer".into()
            } else if IAT_SKIPPED_DEFAULT.load(Ordering::Relaxed) {
                "iat_skipped_default".into()
            } else {
                "none".into()
            }
        }
    };
    t.depth_mode = current_depth_mode().as_str().into();
    t
}

pub fn kill_switch_active() -> bool {
    ROOT_DIR.get().is_some_and(|d| d.join("disable-dx12.txt").exists())
}

// ---------- DX12 device/frame resources ----------

struct FrameSlot {
    backbuffer: ID3D12Resource,
    rtv: D3D12_CPU_DESCRIPTOR_HANDLE,
    cmd_alloc: ID3D12CommandAllocator,
    cb_buf: ID3D12Resource,
    cb_ptr: *mut u8,
    inst_buf: ID3D12Resource,
    inst_ptr: *mut u8,
    grace_buf: ID3D12Resource,
    grace_ptr: *mut u8,
    flat_buf: ID3D12Resource,
    flat_ptr: *mut u8,
    line_buf: ID3D12Resource,
    line_ptr: *mut u8,
    fence_value: u64,
}
unsafe impl Send for FrameSlot {}

const DEPTH_SRV_CACHE_SLOTS: usize = 16;

struct Dx12State {
    swap_chain_ptr: usize,
    device_ptr: usize,
    width: u32,
    height: u32,
    format: DXGI_FORMAT,
    color_mode: u32,
    _rtv_heap: ID3D12DescriptorHeap,
    _dsv_heap: ID3D12DescriptorHeap,
    _dsv_tex: ID3D12Resource,
    dsv_handle: D3D12_CPU_DESCRIPTOR_HANDLE,
    srv_heap: ID3D12DescriptorHeap,
    srv_inc: usize,
    srv_cpu_start: D3D12_CPU_DESCRIPTOR_HANDLE,
    srv_gpu_start: D3D12_GPU_DESCRIPTOR_HANDLE,
    depth_srv_cache: [(usize, DXGI_FORMAT); DEPTH_SRV_CACHE_SLOTS],
    depth_srv_fence: [u64; DEPTH_SRV_CACHE_SLOTS],
    depth_srv_next: usize,
    grace_tex_native: bool,
    grace_tex_uploaded: bool,
    grace_tex_upload: ID3D12Resource,
    grace_tex_silk: ID3D12Resource,
    grace_tex_spark: ID3D12Resource,
    grace_tex_glint: ID3D12Resource,
    grace_tex_flame: ID3D12Resource,
    grace_srv_gpu: D3D12_GPU_DESCRIPTOR_HANDLE,
    root_sig: ID3D12RootSignature,
    arrow_pso: ID3D12PipelineState,
    grace_pso: ID3D12PipelineState,
    flat_pso: ID3D12PipelineState,
    flat_top_pso: ID3D12PipelineState,
    line_pso: ID3D12PipelineState,
    _arrow_vb: ID3D12Resource,
    arrow_vb_view: D3D12_VERTEX_BUFFER_VIEW,
    cmd_list: ID3D12GraphicsCommandList,
    fence: ID3D12Fence,
    fence_event: HANDLE,
    fence_counter: u64,
    slots: Vec<FrameSlot>,
}
unsafe impl Send for Dx12State {}

impl Drop for Dx12State {
    fn drop(&mut self) {
        self.wait_idle();
        if !self.fence_event.is_invalid() {
            unsafe { let _ = windows::Win32::Foundation::CloseHandle(self.fence_event); }
        }
    }
}

impl Dx12State {
    fn wait_fence(&self, target: u64) {
        if target == 0 {
            return;
        }
        unsafe {
            if self.fence.GetCompletedValue() < target {
                if self.fence.SetEventOnCompletion(target, self.fence_event).is_ok() {
                    WaitForSingleObject(self.fence_event, 2000);
                }
            }
        }
    }
    fn wait_idle(&self) {
        self.wait_fence(self.fence_counter);
    }
    fn null_depth_srv_gpu(&self) -> D3D12_GPU_DESCRIPTOR_HANDLE {
        self.srv_gpu_start
    }
    fn upload_grace_textures_if_needed(&mut self) {
        if self.grace_tex_uploaded {
            return;
        }
        const SPECS: [(u32, u32, u32, u64); 4] = [
            (GRACE_SILK_W, GRACE_SILK_H, GRACE_SILK_PITCH, GRACE_SILK_OFF),
            (GRACE_SPARK_W, GRACE_SPARK_H, GRACE_SPARK_PITCH, GRACE_SPARK_OFF),
            (GRACE_GLINT_W, GRACE_GLINT_H, GRACE_GLINT_PITCH, GRACE_GLINT_OFF),
            (GRACE_FLAME_W, GRACE_FLAME_H, GRACE_FLAME_PITCH, GRACE_FLAME_OFF),
        ];
        let targets = [&self.grace_tex_silk, &self.grace_tex_spark, &self.grace_tex_glint, &self.grace_tex_flame];
        unsafe {
            for (i, &(w, h, pitch, off)) in SPECS.iter().enumerate() {
                let mut src = D3D12_TEXTURE_COPY_LOCATION {
                    pResource: std::mem::ManuallyDrop::new(Some(self.grace_tex_upload.clone())),
                    Type: D3D12_TEXTURE_COPY_TYPE_PLACED_FOOTPRINT,
                    Anonymous: D3D12_TEXTURE_COPY_LOCATION_0 {
                        PlacedFootprint: D3D12_PLACED_SUBRESOURCE_FOOTPRINT {
                            Offset: off,
                            Footprint: D3D12_SUBRESOURCE_FOOTPRINT {
                                Format: DXGI_FORMAT_R8_UNORM,
                                Width: w,
                                Height: h,
                                Depth: 1,
                                RowPitch: pitch,
                            },
                        },
                    },
                };
                let mut dst = D3D12_TEXTURE_COPY_LOCATION {
                    pResource: std::mem::ManuallyDrop::new(Some(targets[i].clone())),
                    Type: D3D12_TEXTURE_COPY_TYPE_SUBRESOURCE_INDEX,
                    Anonymous: D3D12_TEXTURE_COPY_LOCATION_0 { SubresourceIndex: 0 },
                };
                self.cmd_list.CopyTextureRegion(&dst, 0, 0, 0, &src, None);
                std::mem::ManuallyDrop::drop(&mut src.pResource);
                std::mem::ManuallyDrop::drop(&mut dst.pResource);
            }
            let barriers: [D3D12_RESOURCE_BARRIER; 4] = std::array::from_fn(|i| D3D12_RESOURCE_BARRIER {
                Type: D3D12_RESOURCE_BARRIER_TYPE_TRANSITION,
                Flags: D3D12_RESOURCE_BARRIER_FLAG_NONE,
                Anonymous: D3D12_RESOURCE_BARRIER_0 {
                    Transition: std::mem::ManuallyDrop::new(D3D12_RESOURCE_TRANSITION_BARRIER {
                        pResource: std::mem::transmute_copy(targets[i]),
                        Subresource: D3D12_RESOURCE_BARRIER_ALL_SUBRESOURCES,
                        StateBefore: D3D12_RESOURCE_STATE_COPY_DEST,
                        StateAfter: D3D12_RESOURCE_STATE_PIXEL_SHADER_RESOURCE,
                    }),
                },
            });
            self.cmd_list.ResourceBarrier(&barriers);
        }
        self.grace_tex_uploaded = true;
    }
    fn resolve_depth_srv_slot(&mut self, device: &ID3D12Device, pick: ActiveDepthPick) -> Option<(D3D12_GPU_DESCRIPTOR_HANDLE, usize)> {
        // Cache hit: ping-ponging between Elden Ring's active depth buffers requires 0 CreateShaderResourceView calls
        for (i, &(ptr, fmt)) in self.depth_srv_cache.iter().enumerate() {
            if ptr == pick.res_ptr && fmt == pick.srv_format {
                let slot_idx = i + 1; // slot 0 is permanent null SRV
                return Some((
                    D3D12_GPU_DESCRIPTOR_HANDLE {
                        ptr: self.srv_gpu_start.ptr + (slot_idx * self.srv_inc) as u64,
                    },
                    i,
                ));
            }
        }
        let raw_ptr = pick.res_ptr as *mut c_void;
        let res = unsafe { ID3D12Resource::from_raw_borrowed(&raw_ptr) }?;
        let cache_idx = self.depth_srv_next % DEPTH_SRV_CACHE_SLOTS;
        self.depth_srv_next = self.depth_srv_next.wrapping_add(1);
        // Synchronize against any in-flight GPU frame still referencing this shader-visible descriptor slot
        self.wait_fence(self.depth_srv_fence[cache_idx]);
        let slot_idx = cache_idx + 1;
        let cpu = D3D12_CPU_DESCRIPTOR_HANDLE {
            ptr: self.srv_cpu_start.ptr + slot_idx * self.srv_inc,
        };
        let srv_desc = D3D12_SHADER_RESOURCE_VIEW_DESC {
            Format: pick.srv_format,
            ViewDimension: D3D12_SRV_DIMENSION_TEXTURE2D,
            Shader4ComponentMapping: D3D12_DEFAULT_SHADER_4_COMPONENT_MAPPING,
            Anonymous: D3D12_SHADER_RESOURCE_VIEW_DESC_0 {
                Texture2D: D3D12_TEX2D_SRV {
                    MostDetailedMip: 0,
                    MipLevels: 1,
                    PlaneSlice: 0,
                    ResourceMinLODClamp: 0.0,
                },
            },
        };
        unsafe { device.CreateShaderResourceView(res, Some(&srv_desc), cpu); }
        self.depth_srv_cache[cache_idx] = (pick.res_ptr, pick.srv_format);
        Some((
            D3D12_GPU_DESCRIPTOR_HANDLE {
                ptr: self.srv_gpu_start.ptr + (slot_idx * self.srv_inc) as u64,
            },
            cache_idx,
        ))
    }
    #[cfg(test)]
    fn resolve_depth_srv(&mut self, device: &ID3D12Device, pick: ActiveDepthPick) -> Option<D3D12_GPU_DESCRIPTOR_HANDLE> {
        self.resolve_depth_srv_slot(device, pick).map(|(h, _)| h)
    }
}

const GRACE_SILK_W: u32 = 512;
const GRACE_SILK_H: u32 = 128;
const GRACE_SILK_PITCH: u32 = 512;
const GRACE_SILK_OFF: u64 = 0;

const GRACE_SPARK_W: u32 = 256;
const GRACE_SPARK_H: u32 = 256;
const GRACE_SPARK_PITCH: u32 = 256;
const GRACE_SPARK_OFF: u64 = 65536;

const GRACE_GLINT_W: u32 = 128;
const GRACE_GLINT_H: u32 = 128;
const GRACE_GLINT_PITCH: u32 = 256; // 256-byte D3D12_TEXTURE_DATA_PITCH_ALIGNMENT
const GRACE_GLINT_OFF: u64 = 131072;

const GRACE_FLAME_W: u32 = 256;
const GRACE_FLAME_H: u32 = 256;
const GRACE_FLAME_PITCH: u32 = 256;
const GRACE_FLAME_OFF: u64 = GRACE_GLINT_OFF + (GRACE_GLINT_PITCH * GRACE_GLINT_H) as u64;
const GRACE_UPLOAD_BYTES: u64 = GRACE_FLAME_OFF + (GRACE_FLAME_PITCH * GRACE_FLAME_H) as u64;

fn load_grace_r8(file_name: &str, expected_len: usize) -> Option<Vec<u8>> {
    let root = ROOT_DIR.get()?;
    let path = root.join("grace-textures").join(file_name);
    let bytes = std::fs::read(path).ok()?;
    if bytes.len() == expected_len { Some(bytes) } else { None }
}

fn synth_grace_silk() -> Vec<u8> {
    let mut out = vec![0u8; (GRACE_SILK_W * GRACE_SILK_H) as usize];
    for y in 0..GRACE_SILK_H {
        let v = (y as f32 + 0.5) / (GRACE_SILK_H as f32) * 2.0 - 1.0;
        let edge = (1.0 - v.abs()).clamp(0.0, 1.0);
        for x in 0..GRACE_SILK_W {
            let u = (x as f32) / (GRACE_SILK_W as f32) * std::f32::consts::TAU;
            let w0 = v - 0.20 * (u * 2.0).sin() - 0.12 * (u * 5.0 + 1.1).cos();
            let w1 = v + 0.25 * (u * 3.0 + 0.7).cos() - 0.10 * (u * 7.0).sin();
            let val = ((-w0 * w0 * 18.0).exp() * 0.75 + (-w1 * w1 * 28.0).exp() * 0.60) * edge;
            out[(y * GRACE_SILK_W + x) as usize] = (val.clamp(0.0, 1.0) * 255.0).round() as u8;
        }
    }
    out
}

fn synth_grace_spark() -> Vec<u8> {
    let mut out = vec![0u8; (GRACE_SPARK_W * GRACE_SPARK_H) as usize];
    for y in 0..GRACE_SPARK_H {
        let dy = (y as f32 + 0.5) / (GRACE_SPARK_H as f32) * 2.0 - 1.0;
        for x in 0..GRACE_SPARK_W {
            let dx = (x as f32 + 0.5) / (GRACE_SPARK_W as f32) * 2.0 - 1.0;
            let r2 = dx * dx + dy * dy;
            let core = (-r2 * 26.0).exp();
            let halo = (-r2 * 5.5).exp() * 0.35;
            let cross = (-(dx * dx * 80.0 + dy * dy * 10.0)).exp() * 0.30
                + (-(dy * dy * 80.0 + dx * dx * 10.0)).exp() * 0.30;
            let val = (core + halo + cross) * (1.0 - r2).clamp(0.0, 1.0);
            out[(y * GRACE_SPARK_W + x) as usize] = (val.clamp(0.0, 1.0) * 255.0).round() as u8;
        }
    }
    out
}

fn synth_grace_glint() -> Vec<u8> {
    let mut out = vec![0u8; (GRACE_GLINT_W * GRACE_GLINT_H) as usize];
    for y in 0..GRACE_GLINT_H {
        let dy = (y as f32 + 0.5) / (GRACE_GLINT_H as f32) * 2.0 - 1.0;
        for x in 0..GRACE_GLINT_W {
            let dx = (x as f32 + 0.5) / (GRACE_GLINT_W as f32) * 2.0 - 1.0;
            let r2 = dx * dx + dy * dy;
            let h_ray = (-(dy * dy * 900.0 + dx * dx * 8.0)).exp();
            let v_ray = (-(dx * dx * 900.0 + dy * dy * 28.0)).exp() * 0.70;
            let core = (-r2 * 65.0).exp();
            let val = (core + h_ray * 0.85 + v_ray) * (1.0 - r2).clamp(0.0, 1.0);
            out[(y * GRACE_GLINT_W + x) as usize] = (val.clamp(0.0, 1.0) * 255.0).round() as u8;
        }
    }
    out
}

fn synth_grace_flame() -> Vec<u8> {
    let mut out = vec![0u8; (GRACE_FLAME_W * GRACE_FLAME_H) as usize];
    for cell in 0..4u32 {
        let ox = (cell & 1) * 128;
        let oy = (cell >> 1) * 128;
        let phase = cell as f32 * 1.5707963;
        for ly in 0..128u32 {
            let v = 1.0 - (ly as f32 + 0.5) / 64.0; // +1 at top, -1 at bottom
            for lx in 0..128u32 {
                let u = (lx as f32 + 0.5) / 64.0 - 1.0;
                let curl = 0.14 * (v * 3.1 + phase).sin() * (v * 0.5 + 0.5).clamp(0.0, 1.0);
                let w = 0.52 * (1.0 - 0.65 * ((v + 0.3) / 1.3).clamp(0.0, 1.0));
                let dx = (u - curl) / w.max(0.08);
                let r2 = dx * dx + (v * 0.85) * (v * 0.85);
                let ring = (-((r2.sqrt() - 0.55) * 3.4).powi(2)).exp();
                let body = (-r2 * 1.8).exp() * 0.65 + ring * 0.55;
                let fade = (1.0 - r2).clamp(0.0, 1.0);
                let val = (body * fade).clamp(0.0, 1.0);
                out[((oy + ly) * GRACE_FLAME_W + (ox + lx)) as usize] = (val * 255.0).round() as u8;
            }
        }
    }
    out
}

fn create_r8_texture(device: &ID3D12Device, width: u32, height: u32) -> Result<ID3D12Resource, String> {
    let heap = D3D12_HEAP_PROPERTIES { Type: D3D12_HEAP_TYPE_DEFAULT, ..Default::default() };
    let desc = D3D12_RESOURCE_DESC {
        Dimension: D3D12_RESOURCE_DIMENSION_TEXTURE2D,
        Width: width as u64,
        Height: height,
        DepthOrArraySize: 1,
        MipLevels: 1,
        Format: DXGI_FORMAT_R8_UNORM,
        SampleDesc: DXGI_SAMPLE_DESC { Count: 1, Quality: 0 },
        Flags: D3D12_RESOURCE_FLAG_NONE,
        ..Default::default()
    };
    let mut res: Option<ID3D12Resource> = None;
    unsafe {
        device.CreateCommittedResource(
            &heap, D3D12_HEAP_FLAG_NONE, &desc, D3D12_RESOURCE_STATE_COPY_DEST, None, &mut res,
        ).map_err(|e| format!("CreateCommittedResource(R8 {width}x{height}): {e}"))?;
    }
    res.ok_or_else(|| format!("null R8 tex {width}x{height}"))
}

fn write_r8_rows(dst: *mut u8, offset: u64, src: &[u8], w: u32, h: u32, pitch: u32) {
    let w = w as usize;
    let h = h as usize;
    let pitch = pitch as usize;
    unsafe {
        let base = dst.add(offset as usize);
        for row in 0..h {
            ptr::copy_nonoverlapping(src.as_ptr().add(row * w), base.add(row * pitch), w);
        }
    }
}

fn upload_buffer(device: &ID3D12Device, size: u64) -> Result<(ID3D12Resource, *mut u8), String> {
    let heap = D3D12_HEAP_PROPERTIES {
        Type: D3D12_HEAP_TYPE_UPLOAD,
        ..Default::default()
    };
    let desc = D3D12_RESOURCE_DESC {
        Dimension: D3D12_RESOURCE_DIMENSION_BUFFER,
        Width: size,
        Height: 1,
        DepthOrArraySize: 1,
        MipLevels: 1,
        Format: DXGI_FORMAT_UNKNOWN,
        SampleDesc: DXGI_SAMPLE_DESC { Count: 1, Quality: 0 },
        Layout: D3D12_TEXTURE_LAYOUT_ROW_MAJOR,
        ..Default::default()
    };
    let mut res: Option<ID3D12Resource> = None;
    unsafe {
        device.CreateCommittedResource(
            &heap,
            D3D12_HEAP_FLAG_NONE,
            &desc,
            D3D12_RESOURCE_STATE_GENERIC_READ,
            None,
            &mut res,
        ).map_err(|e| format!("CreateCommittedResource(upload {size}): {e}"))?;
        let res = res.ok_or("null upload resource")?;
        let mut ptr: *mut c_void = null_mut();
        res.Map(0, None, Some(&mut ptr)).map_err(|e| format!("Map upload: {e}"))?;
        Ok((res, ptr as *mut u8))
    }
}

fn detect_color_mode(fmt: DXGI_FORMAT) -> u32 {
    match fmt {
        DXGI_FORMAT_R16G16B16A16_FLOAT => 2, // scRGB
        DXGI_FORMAT_R10G10B10A2_UNORM => 1,  // HDR10 ST.2084 PQ
        _ => 0,                              // SDR (R8G8B8A8 / B8G8R8A8)
    }
}

fn create_pso(
    device: &ID3D12Device,
    root_sig: &ID3D12RootSignature,
    vs: &[u8],
    ps: &[u8],
    input: &[D3D12_INPUT_ELEMENT_DESC],
    topology: D3D12_PRIMITIVE_TOPOLOGY_TYPE,
    rtv_format: DXGI_FORMAT,
    depth_always: bool,
    depth_write: bool,
    additive: bool,
) -> Result<ID3D12PipelineState, String> {
    let mut blend = D3D12_BLEND_DESC::default();
    blend.RenderTarget[0] = D3D12_RENDER_TARGET_BLEND_DESC {
        BlendEnable: true.into(),
        SrcBlend: D3D12_BLEND_SRC_ALPHA,
        DestBlend: if additive { D3D12_BLEND_ONE } else { D3D12_BLEND_INV_SRC_ALPHA },
        BlendOp: D3D12_BLEND_OP_ADD,
        SrcBlendAlpha: D3D12_BLEND_ONE,
        DestBlendAlpha: if additive { D3D12_BLEND_ONE } else { D3D12_BLEND_INV_SRC_ALPHA },
        BlendOpAlpha: D3D12_BLEND_OP_ADD,
        RenderTargetWriteMask: D3D12_COLOR_WRITE_ENABLE_ALL.0 as u8,
        ..Default::default()
    };
    let raster = D3D12_RASTERIZER_DESC {
        FillMode: D3D12_FILL_MODE_SOLID,
        CullMode: D3D12_CULL_MODE_NONE,
        DepthClipEnable: true.into(),
        ..Default::default()
    };
    let ds = D3D12_DEPTH_STENCIL_DESC {
        DepthEnable: (!depth_always).into(),
        DepthWriteMask: if depth_always || !depth_write { D3D12_DEPTH_WRITE_MASK_ZERO } else { D3D12_DEPTH_WRITE_MASK_ALL },
        DepthFunc: if depth_always { D3D12_COMPARISON_FUNC_ALWAYS } else { D3D12_COMPARISON_FUNC_LESS_EQUAL },
        ..Default::default()
    };
    let mut rtv_formats = [DXGI_FORMAT_UNKNOWN; 8];
    rtv_formats[0] = rtv_format;
    let desc = D3D12_GRAPHICS_PIPELINE_STATE_DESC {
        pRootSignature: unsafe { std::mem::transmute_copy(root_sig) },
        VS: D3D12_SHADER_BYTECODE { pShaderBytecode: vs.as_ptr() as *const c_void, BytecodeLength: vs.len() },
        PS: D3D12_SHADER_BYTECODE { pShaderBytecode: ps.as_ptr() as *const c_void, BytecodeLength: ps.len() },
        BlendState: blend,
        SampleMask: u32::MAX,
        RasterizerState: raster,
        DepthStencilState: ds,
        InputLayout: D3D12_INPUT_LAYOUT_DESC { pInputElementDescs: input.as_ptr(), NumElements: input.len() as u32 },
        PrimitiveTopologyType: topology,
        NumRenderTargets: 1,
        RTVFormats: rtv_formats,
        DSVFormat: DXGI_FORMAT_D32_FLOAT,
        SampleDesc: DXGI_SAMPLE_DESC { Count: 1, Quality: 0 },
        ..Default::default()
    };
    let pso: ID3D12PipelineState = unsafe { device.CreateGraphicsPipelineState(&desc) }
        .map_err(|e| format!("CreateGraphicsPipelineState: {e}"))?;
    // Prevent transmute_copy'd pRootSignature from releasing root_sig on drop of desc
    std::mem::forget(desc.pRootSignature);
    Ok(pso)
}

fn init_dx12_state(swap_chain: &IDXGISwapChain3, swap_chain_ptr: usize) -> Result<Dx12State, String> {
    let device: ID3D12Device = unsafe { swap_chain.GetDevice() }
        .map_err(|e| format!("SwapChain::GetDevice: {e}"))?;
    let device_ptr = canonical_device_id(&device);
    let desc = unsafe { swap_chain.GetDesc1() }
        .map_err(|e| format!("SwapChain::GetDesc1: {e}"))?;
    let count = desc.BufferCount as usize;
    if count == 0 || count > 8 || desc.Width == 0 || desc.Height == 0 {
        return Err(format!("unexpected swapchain {}x{} x{}", desc.Width, desc.Height, count));
    }

    // Descriptor heaps
    let rtv_heap: ID3D12DescriptorHeap = unsafe {
        device.CreateDescriptorHeap(&D3D12_DESCRIPTOR_HEAP_DESC {
            Type: D3D12_DESCRIPTOR_HEAP_TYPE_RTV,
            NumDescriptors: count as u32,
            Flags: D3D12_DESCRIPTOR_HEAP_FLAG_NONE,
            NodeMask: 0,
        })
    }.map_err(|e| format!("CreateDescriptorHeap RTV: {e}"))?;
    let dsv_heap: ID3D12DescriptorHeap = unsafe {
        device.CreateDescriptorHeap(&D3D12_DESCRIPTOR_HEAP_DESC {
            Type: D3D12_DESCRIPTOR_HEAP_TYPE_DSV,
            NumDescriptors: 1,
            Flags: D3D12_DESCRIPTOR_HEAP_FLAG_NONE,
            NodeMask: 0,
        })
    }.map_err(|e| format!("CreateDescriptorHeap DSV: {e}"))?;

    // Private D32_FLOAT depth buffer for clean self-occlusion of our overlay geometry
    let ds_heap = D3D12_HEAP_PROPERTIES { Type: D3D12_HEAP_TYPE_DEFAULT, ..Default::default() };
    let ds_desc = D3D12_RESOURCE_DESC {
        Dimension: D3D12_RESOURCE_DIMENSION_TEXTURE2D,
        Width: desc.Width as u64,
        Height: desc.Height,
        DepthOrArraySize: 1,
        MipLevels: 1,
        Format: DXGI_FORMAT_D32_FLOAT,
        SampleDesc: DXGI_SAMPLE_DESC { Count: 1, Quality: 0 },
        Flags: D3D12_RESOURCE_FLAG_ALLOW_DEPTH_STENCIL,
        ..Default::default()
    };
    let clear_val = D3D12_CLEAR_VALUE {
        Format: DXGI_FORMAT_D32_FLOAT,
        Anonymous: D3D12_CLEAR_VALUE_0 { DepthStencil: D3D12_DEPTH_STENCIL_VALUE { Depth: 1.0, Stencil: 0 } },
    };
    let mut dsv_tex: Option<ID3D12Resource> = None;
    unsafe {
        device.CreateCommittedResource(
            &ds_heap, D3D12_HEAP_FLAG_NONE, &ds_desc, D3D12_RESOURCE_STATE_DEPTH_WRITE, Some(&clear_val), &mut dsv_tex,
        ).map_err(|e| format!("CreateCommittedResource DSV: {e}"))?;
    }
    let dsv_tex = dsv_tex.ok_or("null DSV tex")?;
    OWN_DSV_TEX.store(dsv_tex.as_raw() as usize, Ordering::Release);
    let dsv_handle = unsafe { dsv_heap.GetCPUDescriptorHandleForHeapStart() };
    unsafe { device.CreateDepthStencilView(&dsv_tex, None, dsv_handle); }

    // Shader-visible CBV_SRV_UAV descriptor heap:
    //   slot 0 = permanent null depth SRV
    //   slots 1..=DEPTH_SRV_CACHE_SLOTS = active scene depth SRV cache
    //   slots (1+DEPTH_SRV_CACHE_SLOTS)..(+4) = Grace native R8 textures (t1=silk, t2=spark, t3=glint, t4=flame)
    let grace_srv_base = 1 + DEPTH_SRV_CACHE_SLOTS;
    let srv_heap: ID3D12DescriptorHeap = unsafe {
        device.CreateDescriptorHeap(&D3D12_DESCRIPTOR_HEAP_DESC {
            Type: D3D12_DESCRIPTOR_HEAP_TYPE_CBV_SRV_UAV,
            NumDescriptors: (grace_srv_base + 4) as u32,
            Flags: D3D12_DESCRIPTOR_HEAP_FLAG_SHADER_VISIBLE,
            NodeMask: 0,
        })
    }.map_err(|e| format!("CreateDescriptorHeap(SRV): {e}"))?;
    let srv_inc = unsafe { device.GetDescriptorHandleIncrementSize(D3D12_DESCRIPTOR_HEAP_TYPE_CBV_SRV_UAV) } as usize;
    let srv_cpu_start = unsafe { srv_heap.GetCPUDescriptorHandleForHeapStart() };
    let srv_gpu_start = unsafe { srv_heap.GetGPUDescriptorHandleForHeapStart() };
    let null_srv_desc = D3D12_SHADER_RESOURCE_VIEW_DESC {
        Format: DXGI_FORMAT_R32_FLOAT,
        ViewDimension: D3D12_SRV_DIMENSION_TEXTURE2D,
        Shader4ComponentMapping: D3D12_DEFAULT_SHADER_4_COMPONENT_MAPPING,
        Anonymous: D3D12_SHADER_RESOURCE_VIEW_DESC_0 {
            Texture2D: D3D12_TEX2D_SRV {
                MostDetailedMip: 0,
                MipLevels: 1,
                PlaneSlice: 0,
                ResourceMinLODClamp: 0.0,
            },
        },
    };
    unsafe { device.CreateShaderResourceView(None, Some(&null_srv_desc), srv_cpu_start); }

    // Load locally-extracted native Elden Ring Grace textures (s26041_a, s10020_a, s10091_a, s31261_a)
    // from <dll_dir>/grace-textures/*.r8, with clean procedural fallback if absent.
    let silk_opt = load_grace_r8("s26041_a.r8", (GRACE_SILK_W * GRACE_SILK_H) as usize);
    let spark_opt = load_grace_r8("s10020_a.r8", (GRACE_SPARK_W * GRACE_SPARK_H) as usize);
    let glint_opt = load_grace_r8("s10091_a.r8", (GRACE_GLINT_W * GRACE_GLINT_H) as usize);
    let flame_opt = load_grace_r8("s31261_a.r8", (GRACE_FLAME_W * GRACE_FLAME_H) as usize);
    let grace_tex_native = silk_opt.is_some() && spark_opt.is_some() && glint_opt.is_some() && flame_opt.is_some();
    let silk_bytes = silk_opt.unwrap_or_else(synth_grace_silk);
    let spark_bytes = spark_opt.unwrap_or_else(synth_grace_spark);
    let glint_bytes = glint_opt.unwrap_or_else(synth_grace_glint);
    let flame_bytes = flame_opt.unwrap_or_else(synth_grace_flame);

    let (grace_tex_upload, grace_up_ptr) = upload_buffer(&device, GRACE_UPLOAD_BYTES)?;
    write_r8_rows(grace_up_ptr, GRACE_SILK_OFF, &silk_bytes, GRACE_SILK_W, GRACE_SILK_H, GRACE_SILK_PITCH);
    write_r8_rows(grace_up_ptr, GRACE_SPARK_OFF, &spark_bytes, GRACE_SPARK_W, GRACE_SPARK_H, GRACE_SPARK_PITCH);
    write_r8_rows(grace_up_ptr, GRACE_GLINT_OFF, &glint_bytes, GRACE_GLINT_W, GRACE_GLINT_H, GRACE_GLINT_PITCH);
    write_r8_rows(grace_up_ptr, GRACE_FLAME_OFF, &flame_bytes, GRACE_FLAME_W, GRACE_FLAME_H, GRACE_FLAME_PITCH);

    let grace_tex_silk = create_r8_texture(&device, GRACE_SILK_W, GRACE_SILK_H)?;
    let grace_tex_spark = create_r8_texture(&device, GRACE_SPARK_W, GRACE_SPARK_H)?;
    let grace_tex_glint = create_r8_texture(&device, GRACE_GLINT_W, GRACE_GLINT_H)?;
    let grace_tex_flame = create_r8_texture(&device, GRACE_FLAME_W, GRACE_FLAME_H)?;
    let r8_srv_desc = D3D12_SHADER_RESOURCE_VIEW_DESC {
        Format: DXGI_FORMAT_R8_UNORM,
        ViewDimension: D3D12_SRV_DIMENSION_TEXTURE2D,
        Shader4ComponentMapping: D3D12_DEFAULT_SHADER_4_COMPONENT_MAPPING,
        Anonymous: D3D12_SHADER_RESOURCE_VIEW_DESC_0 {
            Texture2D: D3D12_TEX2D_SRV {
                MostDetailedMip: 0,
                MipLevels: 1,
                PlaneSlice: 0,
                ResourceMinLODClamp: 0.0,
            },
        },
    };
    for (idx, tex) in [&grace_tex_silk, &grace_tex_spark, &grace_tex_glint, &grace_tex_flame].iter().enumerate() {
        let cpu = D3D12_CPU_DESCRIPTOR_HANDLE {
            ptr: srv_cpu_start.ptr + (grace_srv_base + idx) * srv_inc,
        };
        unsafe { device.CreateShaderResourceView(*tex, Some(&r8_srv_desc), cpu); }
    }
    let grace_srv_gpu = D3D12_GPU_DESCRIPTOR_HANDLE {
        ptr: srv_gpu_start.ptr + (grace_srv_base * srv_inc) as u64,
    };

    // Root signature:
    //   param 0 = Root CBV at b0 (VS+PS)
    //   param 1 = Descriptor Table 1 SRV at t0 (PS scene depth)
    //   param 2 = Descriptor Table 4 SRVs at t1..t4 (PS Grace silk/spark/glint/flame textures)
    //   static samplers s0 (linear wrap U, clamp V) and s1 (linear clamp U/V)
    let depth_srv_range = D3D12_DESCRIPTOR_RANGE {
        RangeType: D3D12_DESCRIPTOR_RANGE_TYPE_SRV,
        NumDescriptors: 1,
        BaseShaderRegister: 0,
        RegisterSpace: 0,
        OffsetInDescriptorsFromTableStart: 0,
    };
    let grace_srv_range = D3D12_DESCRIPTOR_RANGE {
        RangeType: D3D12_DESCRIPTOR_RANGE_TYPE_SRV,
        NumDescriptors: 4,
        BaseShaderRegister: 1,
        RegisterSpace: 0,
        OffsetInDescriptorsFromTableStart: 0,
    };
    let params = [
        D3D12_ROOT_PARAMETER {
            ParameterType: D3D12_ROOT_PARAMETER_TYPE_CBV,
            Anonymous: D3D12_ROOT_PARAMETER_0 {
                Descriptor: D3D12_ROOT_DESCRIPTOR { ShaderRegister: 0, RegisterSpace: 0 },
            },
            ShaderVisibility: D3D12_SHADER_VISIBILITY_ALL,
        },
        D3D12_ROOT_PARAMETER {
            ParameterType: D3D12_ROOT_PARAMETER_TYPE_DESCRIPTOR_TABLE,
            Anonymous: D3D12_ROOT_PARAMETER_0 {
                DescriptorTable: D3D12_ROOT_DESCRIPTOR_TABLE {
                    NumDescriptorRanges: 1,
                    pDescriptorRanges: &depth_srv_range,
                },
            },
            ShaderVisibility: D3D12_SHADER_VISIBILITY_PIXEL,
        },
        D3D12_ROOT_PARAMETER {
            ParameterType: D3D12_ROOT_PARAMETER_TYPE_DESCRIPTOR_TABLE,
            Anonymous: D3D12_ROOT_PARAMETER_0 {
                DescriptorTable: D3D12_ROOT_DESCRIPTOR_TABLE {
                    NumDescriptorRanges: 1,
                    pDescriptorRanges: &grace_srv_range,
                },
            },
            ShaderVisibility: D3D12_SHADER_VISIBILITY_PIXEL,
        },
    ];
    let static_samplers = [
        D3D12_STATIC_SAMPLER_DESC {
            Filter: D3D12_FILTER_MIN_MAG_MIP_LINEAR,
            AddressU: D3D12_TEXTURE_ADDRESS_MODE_WRAP,
            AddressV: D3D12_TEXTURE_ADDRESS_MODE_CLAMP,
            AddressW: D3D12_TEXTURE_ADDRESS_MODE_CLAMP,
            MipLODBias: 0.0,
            MaxAnisotropy: 1,
            ComparisonFunc: D3D12_COMPARISON_FUNC_NEVER,
            BorderColor: D3D12_STATIC_BORDER_COLOR_TRANSPARENT_BLACK,
            MinLOD: 0.0,
            MaxLOD: f32::MAX,
            ShaderRegister: 0,
            RegisterSpace: 0,
            ShaderVisibility: D3D12_SHADER_VISIBILITY_PIXEL,
        },
        D3D12_STATIC_SAMPLER_DESC {
            Filter: D3D12_FILTER_MIN_MAG_MIP_LINEAR,
            AddressU: D3D12_TEXTURE_ADDRESS_MODE_CLAMP,
            AddressV: D3D12_TEXTURE_ADDRESS_MODE_CLAMP,
            AddressW: D3D12_TEXTURE_ADDRESS_MODE_CLAMP,
            MipLODBias: 0.0,
            MaxAnisotropy: 1,
            ComparisonFunc: D3D12_COMPARISON_FUNC_NEVER,
            BorderColor: D3D12_STATIC_BORDER_COLOR_TRANSPARENT_BLACK,
            MinLOD: 0.0,
            MaxLOD: f32::MAX,
            ShaderRegister: 1,
            RegisterSpace: 0,
            ShaderVisibility: D3D12_SHADER_VISIBILITY_PIXEL,
        },
    ];
    let rs_desc = D3D12_ROOT_SIGNATURE_DESC {
        NumParameters: params.len() as u32,
        pParameters: params.as_ptr(),
        NumStaticSamplers: static_samplers.len() as u32,
        pStaticSamplers: static_samplers.as_ptr(),
        Flags: D3D12_ROOT_SIGNATURE_FLAG_ALLOW_INPUT_ASSEMBLER_INPUT_LAYOUT,
    };
    let blob = unsafe { dyn_d3d12_serialize_root_signature(&rs_desc, D3D_ROOT_SIGNATURE_VERSION_1) }?;
    let rs_bytes = unsafe { std::slice::from_raw_parts(blob.GetBufferPointer() as *const u8, blob.GetBufferSize()) };
    let root_sig: ID3D12RootSignature = unsafe { device.CreateRootSignature(0, rs_bytes) }
        .map_err(|e| format!("CreateRootSignature: {e}"))?;

    // Input layouts
    let pos_sem = b"POSITION\0";
    let tc_sem = b"TEXCOORD\0";
    let col_sem = b"COLOR\0";
    let arrow_layout = [
        D3D12_INPUT_ELEMENT_DESC {
            SemanticName: PCSTR(pos_sem.as_ptr()), SemanticIndex: 0, Format: DXGI_FORMAT_R32G32B32_FLOAT,
            InputSlot: 0, AlignedByteOffset: 0, InputSlotClass: D3D12_INPUT_CLASSIFICATION_PER_VERTEX_DATA, InstanceDataStepRate: 0,
        },
        D3D12_INPUT_ELEMENT_DESC {
            SemanticName: PCSTR(tc_sem.as_ptr()), SemanticIndex: 0, Format: DXGI_FORMAT_R32G32B32A32_FLOAT,
            InputSlot: 1, AlignedByteOffset: 0, InputSlotClass: D3D12_INPUT_CLASSIFICATION_PER_INSTANCE_DATA, InstanceDataStepRate: 1,
        },
        D3D12_INPUT_ELEMENT_DESC {
            SemanticName: PCSTR(tc_sem.as_ptr()), SemanticIndex: 1, Format: DXGI_FORMAT_R32G32B32A32_FLOAT,
            InputSlot: 1, AlignedByteOffset: 16, InputSlotClass: D3D12_INPUT_CLASSIFICATION_PER_INSTANCE_DATA, InstanceDataStepRate: 1,
        },
        D3D12_INPUT_ELEMENT_DESC {
            SemanticName: PCSTR(tc_sem.as_ptr()), SemanticIndex: 2, Format: DXGI_FORMAT_R32G32B32A32_FLOAT,
            InputSlot: 1, AlignedByteOffset: 32, InputSlotClass: D3D12_INPUT_CLASSIFICATION_PER_INSTANCE_DATA, InstanceDataStepRate: 1,
        },
    ];
    let flat_layout = [
        D3D12_INPUT_ELEMENT_DESC {
            SemanticName: PCSTR(pos_sem.as_ptr()), SemanticIndex: 0, Format: DXGI_FORMAT_R32G32B32_FLOAT,
            InputSlot: 0, AlignedByteOffset: 0, InputSlotClass: D3D12_INPUT_CLASSIFICATION_PER_VERTEX_DATA, InstanceDataStepRate: 0,
        },
        D3D12_INPUT_ELEMENT_DESC {
            SemanticName: PCSTR(col_sem.as_ptr()), SemanticIndex: 0, Format: DXGI_FORMAT_R32G32B32A32_FLOAT,
            InputSlot: 0, AlignedByteOffset: 12, InputSlotClass: D3D12_INPUT_CLASSIFICATION_PER_VERTEX_DATA, InstanceDataStepRate: 0,
        },
    ];

    let grace_layout = [
        D3D12_INPUT_ELEMENT_DESC {
            SemanticName: PCSTR(pos_sem.as_ptr()), SemanticIndex: 0, Format: DXGI_FORMAT_R32G32B32_FLOAT,
            InputSlot: 0, AlignedByteOffset: 0, InputSlotClass: D3D12_INPUT_CLASSIFICATION_PER_VERTEX_DATA, InstanceDataStepRate: 0,
        },
        D3D12_INPUT_ELEMENT_DESC {
            SemanticName: PCSTR(tc_sem.as_ptr()), SemanticIndex: 0, Format: DXGI_FORMAT_R32G32B32A32_FLOAT,
            InputSlot: 0, AlignedByteOffset: 12, InputSlotClass: D3D12_INPUT_CLASSIFICATION_PER_VERTEX_DATA, InstanceDataStepRate: 0,
        },
        D3D12_INPUT_ELEMENT_DESC {
            SemanticName: PCSTR(col_sem.as_ptr()), SemanticIndex: 0, Format: DXGI_FORMAT_R32G32B32A32_FLOAT,
            InputSlot: 0, AlignedByteOffset: 28, InputSlotClass: D3D12_INPUT_CLASSIFICATION_PER_VERTEX_DATA, InstanceDataStepRate: 0,
        },
        D3D12_INPUT_ELEMENT_DESC {
            SemanticName: PCSTR(tc_sem.as_ptr()), SemanticIndex: 1, Format: DXGI_FORMAT_R32G32B32A32_FLOAT,
            InputSlot: 0, AlignedByteOffset: 44, InputSlotClass: D3D12_INPUT_CLASSIFICATION_PER_VERTEX_DATA, InstanceDataStepRate: 0,
        },
    ];

    let arrow_pso = create_pso(&device, &root_sig, ARROW_VS_DXBC, OVERLAY_PS_DXBC, &arrow_layout, D3D12_PRIMITIVE_TOPOLOGY_TYPE_TRIANGLE, desc.Format, false, true, false)?;
    // Use SRC_ALPHA / INV_SRC_ALPHA (NOT additive!) because HDR10 PQ (R10G10B10A2_UNORM) is non-linear;
    // additive blending in PQ space blows out gold hues into clipped white cotton blobs.
    let grace_pso = create_pso(&device, &root_sig, GRACE_VS_DXBC, GRACE_PS_DXBC, &grace_layout, D3D12_PRIMITIVE_TOPOLOGY_TYPE_TRIANGLE, desc.Format, false, false, false)?;
    let flat_pso = create_pso(&device, &root_sig, FLAT_VS_DXBC, OVERLAY_PS_DXBC, &flat_layout, D3D12_PRIMITIVE_TOPOLOGY_TYPE_TRIANGLE, desc.Format, false, true, false)?;
    let flat_top_pso = create_pso(&device, &root_sig, FLAT_VS_DXBC, OVERLAY_PS_DXBC, &flat_layout, D3D12_PRIMITIVE_TOPOLOGY_TYPE_TRIANGLE, desc.Format, true, false, false)?;
    let line_pso = create_pso(&device, &root_sig, FLAT_VS_DXBC, OVERLAY_PS_DXBC, &flat_layout, D3D12_PRIMITIVE_TOPOLOGY_TYPE_LINE, desc.Format, false, true, false)?;

    // Static unit arrow vertex buffer
    let vb_size = (size_of::<[[f32; 3]; 12]>()) as u64;
    let (arrow_vb, arrow_vb_ptr) = upload_buffer(&device, vb_size)?;
    unsafe { ptr::copy_nonoverlapping(UNIT_ARROW_VERTS.as_ptr() as *const u8, arrow_vb_ptr, vb_size as usize); }
    let arrow_vb_view = D3D12_VERTEX_BUFFER_VIEW {
        BufferLocation: unsafe { arrow_vb.GetGPUVirtualAddress() },
        SizeInBytes: vb_size as u32,
        StrideInBytes: size_of::<[f32; 3]>() as u32,
    };

    // Per-backbuffer slots
    let rtv_inc = unsafe { device.GetDescriptorHandleIncrementSize(D3D12_DESCRIPTOR_HEAP_TYPE_RTV) } as usize;
    let rtv_base = unsafe { rtv_heap.GetCPUDescriptorHandleForHeapStart() };
    let mut slots = Vec::with_capacity(count);
    for i in 0..count {
        let backbuffer: ID3D12Resource = unsafe { swap_chain.GetBuffer(i as u32) }
            .map_err(|e| format!("SwapChain::GetBuffer({i}): {e}"))?;
        let rtv = D3D12_CPU_DESCRIPTOR_HANDLE { ptr: rtv_base.ptr + i * rtv_inc };
        unsafe { device.CreateRenderTargetView(&backbuffer, None, rtv); }
        let cmd_alloc: ID3D12CommandAllocator = unsafe { device.CreateCommandAllocator(D3D12_COMMAND_LIST_TYPE_DIRECT) }
            .map_err(|e| format!("CreateCommandAllocator: {e}"))?;
        let (cb_buf, cb_ptr) = upload_buffer(&device, 768)?;
        let (inst_buf, inst_ptr) = upload_buffer(&device, (MAX_ARROWS * size_of::<ArrowInstance>()) as u64)?;
        let (grace_buf, grace_ptr) = upload_buffer(&device, (MAX_GRACE_VERTS * size_of::<GraceVertex>()) as u64)?;
        let (flat_buf, flat_ptr) = upload_buffer(&device, (MAX_FLAT_VERTS * size_of::<FlatVertex>()) as u64)?;
        let (line_buf, line_ptr) = upload_buffer(&device, (MAX_LINE_VERTS * size_of::<FlatVertex>()) as u64)?;
        slots.push(FrameSlot { backbuffer, rtv, cmd_alloc, cb_buf, cb_ptr, inst_buf, inst_ptr, grace_buf, grace_ptr, flat_buf, flat_ptr, line_buf, line_ptr, fence_value: 0 });
    }

    let cmd_list: ID3D12GraphicsCommandList = unsafe {
        device.CreateCommandList(0, D3D12_COMMAND_LIST_TYPE_DIRECT, &slots[0].cmd_alloc, None)
    }.map_err(|e| format!("CreateCommandList: {e}"))?;
    unsafe { cmd_list.Close().map_err(|e| format!("Close initial cmd_list: {e}"))?; }
    // Ensure command-list vtable hooks (ResourceBarrier/OMSetRenderTargets/ClearDepthStencilView)
    // are active even if Elden Ring created its command lists before CreateSwapChain!
    if ORIG_RESOURCE_BARRIER.load(Ordering::Acquire) == 0 {
        hook_cmd_list_vtable(&cmd_list);
    }

    let fence: ID3D12Fence = unsafe { device.CreateFence(0, D3D12_FENCE_FLAG_NONE) }
        .map_err(|e| format!("CreateFence: {e}"))?;
    let fence_event = unsafe { CreateEventW(None, false, false, PCWSTR::null()) }
        .map_err(|e| format!("CreateEventW: {e}"))?;

    Ok(Dx12State {
        swap_chain_ptr,
        device_ptr,
        width: desc.Width,
        height: desc.Height,
        format: desc.Format,
        color_mode: detect_color_mode(desc.Format),
        _rtv_heap: rtv_heap,
        _dsv_heap: dsv_heap,
        _dsv_tex: dsv_tex,
        dsv_handle,
        srv_heap,
        srv_inc,
        srv_cpu_start,
        srv_gpu_start,
        depth_srv_cache: [(0, DXGI_FORMAT_UNKNOWN); DEPTH_SRV_CACHE_SLOTS],
        depth_srv_fence: [0; DEPTH_SRV_CACHE_SLOTS],
        depth_srv_next: 0,
        grace_tex_native,
        grace_tex_uploaded: false,
        grace_tex_upload,
        grace_tex_silk,
        grace_tex_spark,
        grace_tex_glint,
        grace_tex_flame,
        grace_srv_gpu,
        root_sig,
        arrow_pso,
        grace_pso,
        flat_pso,
        flat_top_pso,
        line_pso,
        _arrow_vb: arrow_vb,
        arrow_vb_view,
        cmd_list,
        fence,
        fence_event,
        fence_counter: 0,
        slots,
    })
}

fn render_on_present(swap_chain_raw: *mut c_void, flags: DXGI_PRESENT) {
    if DX12_DISABLED.load(Ordering::Relaxed) || (flags.0 & DXGI_PRESENT_TEST.0) != 0 {
        return;
    }
    if kill_switch_active() {
        LAST_PRESENT_MS.store(0, Ordering::Relaxed);
        return;
    }
    // Borrow swapchain without altering refcount, then QI to IDXGISwapChain3 (owned ref dropped at end)
    let sc_unk = unsafe { IDXGISwapChain::from_raw_borrowed(&swap_chain_raw) };
    let Some(sc_base) = sc_unk else { return; };
    let Ok(sc3) = sc_base.cast::<IDXGISwapChain3>() else { return; };
    let sc_id = canonical_unk_id(&sc3);

    let Ok(desc) = (unsafe { sc3.GetDesc1() }) else { return; };
    if desc.Width < 640 || desc.Height < 360 {
        return;
    }

    // Record the real game SwapChain's canonical ID3D12Device so hook_execute_command_lists only captures its DIRECT queue
    let Ok(sc_dev) = (unsafe { sc3.GetDevice::<ID3D12Device>() }) else { return; };
    let sc_dev_id = canonical_device_id(&sc_dev);
    TARGET_DEVICE.store(sc_dev_id, Ordering::Release);
    let hits = PRESENT_HITS.fetch_add(1, Ordering::Relaxed) + 1;

    let mut queue_raw = CAPTURED_QUEUE.load(Ordering::Acquire) as *mut c_void;
    let mut queue_dev = CAPTURED_QUEUE_DEV.load(Ordering::Acquire);
    if queue_raw.is_null() || sc_dev_id != queue_dev {
        let fb_sc = SC_FALLBACK_SC.load(Ordering::Acquire);
        let fb_q = SC_FALLBACK_QUEUE.load(Ordering::Acquire) as *mut c_void;
        let fb_dev = SC_FALLBACK_DEV.load(Ordering::Acquire);
        if !fb_q.is_null() && fb_sc == sc_id && fb_dev == sc_dev_id {
            if ORIG_EXEC_CMD_LISTS.load(Ordering::Acquire) == 0 {
                if let Some(q) = unsafe { ID3D12CommandQueue::from_raw_borrowed(&fb_q) } {
                    hook_queue_vtable(q);
                }
            }
            queue_raw = fb_q;
            queue_dev = fb_dev;
        }
    }
    if queue_raw.is_null() || sc_dev_id != queue_dev {
        if hits == 1 || hits % 60 == 0 {
            let reason = if queue_raw.is_null() {
                format!(
                    "waiting_queue (present_hits={hits}, sc_dev=0x{sc_dev_id:x}, orig_exec=0x{:x})",
                    ORIG_EXEC_CMD_LISTS.load(Ordering::Relaxed)
                )
            } else {
                format!(
                    "queue_dev_mismatch (present_hits={hits}, sc_dev=0x{sc_dev_id:x}, q_dev=0x{queue_dev:x})"
                )
            };
            if let Ok(mut t) = telemetry_lock().try_lock() {
                t.error = reason;
            }
        }
        return;
    }

    let t0 = Instant::now();
    // Mark DX12 pipeline alive even on empty/menu frames so ChrIns_PostPhysics knows Present hook works!
    let packet = match packet_lock().try_lock() {
        Ok(g) => g.clone(),
        Err(_) => return,
    };

    let Ok(mut state_guard) = renderer_lock().try_lock() else { return; };
    let need_reinit = match state_guard.as_ref() {
        None => true,
        Some(s) => s.swap_chain_ptr != sc_id
            || s.device_ptr != sc_dev_id
            || s.width != desc.Width
            || s.height != desc.Height
            || s.format != desc.Format,
    };
    if need_reinit {
        *state_guard = None;
        match init_dx12_state(&sc3, sc_id) {
            Ok(s) => *state_guard = Some(s),
            Err(e) => {
                if let Ok(mut t) = telemetry_lock().try_lock() { t.error = e; }
                return;
            }
        }
    }
    let Some(state) = state_guard.as_mut() else { return; };
    LAST_PRESENT_MS.store(now_ms(), Ordering::Relaxed);
    let cur_epoch = FRAME_EPOCH.fetch_add(1, Ordering::AcqRel);
    let depth_mode = current_depth_mode();

    let has_geom = packet.enabled
        && packet.at.elapsed() < Duration::from_millis(500)
        && (!packet.arrows.is_empty()
            || !packet.grace_tris.is_empty()
            || !packet.flat_tris.is_empty()
            || !packet.flat_top_tris.is_empty()
            || !packet.lines.is_empty());

    if !has_geom {
        if let Ok(mut t) = telemetry_lock().try_lock() {
            t.format = state.format.0 as u32;
            t.color_mode = state.color_mode;
            t.width = state.width;
            t.height = state.height;
            t.arrows = 0;
            t.grace_tris = 0;
            t.flat_tris = 0;
            t.lines = 0;
            t.presents += 1;
            t.error.clear();
            t.depth_mode = depth_mode.as_str().into();
            if t.presents % 30 == 1 {
                let (tracked, probe) = snapshot_depth_probe(state.width, state.height);
                t.depth_probe_tracked = tracked;
                t.depth_probe_untracked_clears = UNTRACKED_DSV_CLEARS.load(Ordering::Relaxed);
                t.depth_probe_untracked_om_binds = UNTRACKED_DSV_OM_BINDS.load(Ordering::Relaxed);
                let bits = LAST_ANY_CLEAR_DEPTH_BITS.load(Ordering::Relaxed) as u32;
                let v = f32::from_bits(bits);
                t.depth_probe_last_clear_depth = if v.is_finite() { v } else { -1.0 };
                t.depth_probe = probe;
            }
        }
        return;
    }

    let bb_idx = unsafe { sc3.GetCurrentBackBufferIndex() } as usize;
    if bb_idx >= state.slots.len() {
        return;
    }

    // Wait only if this specific backbuffer slot is still in flight on GPU (0 stall on double/triple buffering)
    let wait_val = state.slots[bb_idx].fence_value;
    state.wait_fence(wait_val);

    // Resolve active scene depth SRV AFTER frame wait (pure read-only, 0 barrier mutation,
    // UAF-safe current-epoch check, per-cache-slot fence wait before overwriting descriptors).
    let (depth_srv_gpu, depth_cache_idx, depth_active, depth_dim, depth_active_res) = if depth_mode != DepthMode::Off {
        if let Some(pick) = pick_active_depth_buffer(state.width, state.height, cur_epoch) {
            if let Some((gpu_h, cache_idx)) = state.resolve_depth_srv_slot(&sc_dev, pick) {
                let scaled_tag = if pick.width != state.width || pick.height != state.height {
                    format!(" scaled->{}x{}", state.width, state.height)
                } else {
                    String::new()
                };
                (
                    gpu_h,
                    Some(cache_idx),
                    true,
                    [pick.width as f32, pick.height as f32, state.width as f32, state.height as f32],
                    format!("{}x{}{} fmt={}->{} state={}", pick.width, pick.height, scaled_tag, pick.tex_format, pick.srv_format.0, pick.barrier_after),
                )
            } else {
                (state.null_depth_srv_gpu(), None, false, [state.width as f32, state.height as f32, state.width as f32, state.height as f32], String::new())
            }
        } else {
            (state.null_depth_srv_gpu(), None, false, [state.width as f32, state.height as f32, state.width as f32, state.height as f32], String::new())
        }
    } else {
        (state.null_depth_srv_gpu(), None, false, [state.width as f32, state.height as f32, state.width as f32, state.height as f32], String::new())
    };

    let slot = &mut state.slots[bb_idx];
    if unsafe { slot.cmd_alloc.Reset() }.is_err() {
        return;
    }
    if unsafe { state.cmd_list.Reset(&slot.cmd_alloc, None) }.is_err() {
        return;
    }
    state.upload_grace_textures_if_needed();
    let slot = &mut state.slots[bb_idx];

    // Write 3 CB slices (256B aligned):
    //   [0]   = background markers/lines (occ_normal = 0.22)
    //   [256] = active target red diamond (occ_top = 0.55)
    //   [512] = active navigation route arrows/Grace stream (occ_route = 0.58, ticket ca8892b4)
    let cam_near = if packet.cam_near.is_finite() && packet.cam_near > 0.001 { packet.cam_near } else { 0.05 };
    let cam_far = if packet.cam_far.is_finite() && packet.cam_far > cam_near + 1.0 { packet.cam_far } else { 10000.0 };
    let (occ_normal, occ_top) = depth_mode.occ_alphas();
    let occ_route = depth_mode.route_occ_alpha();
    let depth_flag = if depth_active { 1.0 } else { 0.0 };
    let time_sec = ((now_ms() as f64) * 0.001 % 3600.0) as f32;
    let cb_normal = FrameCB {
        view_proj: packet.view_proj,
        cam_pos_mode: [packet.cam_pos[0], packet.cam_pos[1], packet.cam_pos[2], state.color_mode as f32],
        fade_params: [40.0, 200.0, 0.30, 220.0],
        depth_params: [cam_near, cam_far, occ_normal, depth_flag],
        depth_dim,
        anim_params: [time_sec, 1.0, 0.0, 0.0],
    };
    let cb_top = FrameCB {
        depth_params: [cam_near, cam_far, occ_top, depth_flag],
        ..cb_normal
    };
    let cb_route = FrameCB {
        depth_params: [cam_near, cam_far, occ_route, depth_flag],
        ..cb_normal
    };
    unsafe {
        ptr::copy_nonoverlapping(&cb_normal as *const FrameCB as *const u8, slot.cb_ptr, size_of::<FrameCB>());
        ptr::copy_nonoverlapping(&cb_top as *const FrameCB as *const u8, slot.cb_ptr.add(256), size_of::<FrameCB>());
        ptr::copy_nonoverlapping(&cb_route as *const FrameCB as *const u8, slot.cb_ptr.add(512), size_of::<FrameCB>());
    }

    // Upload instances, grace ribbon/motes & flat verts
    let arrow_n = packet.arrows.len().min(MAX_ARROWS);
    if arrow_n > 0 {
        unsafe { ptr::copy_nonoverlapping(packet.arrows.as_ptr() as *const u8, slot.inst_ptr, arrow_n * size_of::<ArrowInstance>()); }
    }
    let grace_n = (packet.grace_tris.len().min(MAX_GRACE_VERTS) / 3) * 3;
    if grace_n > 0 {
        unsafe { ptr::copy_nonoverlapping(packet.grace_tris.as_ptr() as *const u8, slot.grace_ptr, grace_n * size_of::<GraceVertex>()); }
    }
    let flat_n = packet.flat_tris.len().min(MAX_FLAT_VERTS);
    let top_n = packet.flat_top_tris.len().min(MAX_FLAT_VERTS.saturating_sub(flat_n));
    if flat_n > 0 {
        unsafe { ptr::copy_nonoverlapping(packet.flat_tris.as_ptr() as *const u8, slot.flat_ptr, flat_n * size_of::<FlatVertex>()); }
    }
    if top_n > 0 {
        unsafe {
            ptr::copy_nonoverlapping(
                packet.flat_top_tris.as_ptr() as *const u8,
                slot.flat_ptr.add(flat_n * size_of::<FlatVertex>()),
                top_n * size_of::<FlatVertex>(),
            );
        }
    }
    let line_n = packet.lines.len().min(MAX_LINE_VERTS);
    if line_n > 0 {
        unsafe { ptr::copy_nonoverlapping(packet.lines.as_ptr() as *const u8, slot.line_ptr, line_n * size_of::<FlatVertex>()); }
    }

    unsafe {
        // Barrier: PRESENT -> RENDER_TARGET
        let to_rt = D3D12_RESOURCE_BARRIER {
            Type: D3D12_RESOURCE_BARRIER_TYPE_TRANSITION,
            Flags: D3D12_RESOURCE_BARRIER_FLAG_NONE,
            Anonymous: D3D12_RESOURCE_BARRIER_0 {
                Transition: std::mem::ManuallyDrop::new(D3D12_RESOURCE_TRANSITION_BARRIER {
                    pResource: std::mem::transmute_copy(&slot.backbuffer),
                    Subresource: D3D12_RESOURCE_BARRIER_ALL_SUBRESOURCES,
                    StateBefore: D3D12_RESOURCE_STATE_PRESENT,
                    StateAfter: D3D12_RESOURCE_STATE_RENDER_TARGET,
                }),
            },
        };
        state.cmd_list.ResourceBarrier(&[to_rt]);

        let vp = D3D12_VIEWPORT {
            TopLeftX: 0.0, TopLeftY: 0.0,
            Width: state.width as f32, Height: state.height as f32,
            MinDepth: 0.0, MaxDepth: 1.0,
        };
        let sc = RECT { left: 0, top: 0, right: state.width as i32, bottom: state.height as i32 };
        state.cmd_list.RSSetViewports(&[vp]);
        state.cmd_list.RSSetScissorRects(&[sc]);
        state.cmd_list.ClearDepthStencilView(state.dsv_handle, D3D12_CLEAR_FLAG_DEPTH, 1.0, 0, None);
        state.cmd_list.OMSetRenderTargets(1, Some(&slot.rtv), false, Some(&state.dsv_handle));
        state.cmd_list.SetGraphicsRootSignature(&state.root_sig);
        let cb_gpu_va = slot.cb_buf.GetGPUVirtualAddress();
        state.cmd_list.SetDescriptorHeaps(&[Some(state.srv_heap.clone())]);
        state.cmd_list.SetGraphicsRootConstantBufferView(0, cb_gpu_va);
        state.cmd_list.SetGraphicsRootDescriptorTable(1, depth_srv_gpu);
        state.cmd_list.SetGraphicsRootDescriptorTable(2, state.grace_srv_gpu);

        // 1) Active navigation route draws use CB slice [512] (`occ_route` = 0.58 in Soft mode)
        if arrow_n > 0 || grace_n > 0 {
            state.cmd_list.SetGraphicsRootConstantBufferView(0, cb_gpu_va + 512);
        }
        // 1a) SINGLE DrawInstanced call for ALL route arrows!
        if arrow_n > 0 {
            let inst_view = D3D12_VERTEX_BUFFER_VIEW {
                BufferLocation: slot.inst_buf.GetGPUVirtualAddress(),
                SizeInBytes: (arrow_n * size_of::<ArrowInstance>()) as u32,
                StrideInBytes: size_of::<ArrowInstance>() as u32,
            };
            state.cmd_list.SetPipelineState(&state.arrow_pso);
            state.cmd_list.IASetPrimitiveTopology(D3D_PRIMITIVE_TOPOLOGY_TRIANGLELIST);
            state.cmd_list.IASetVertexBuffers(0, Some(&[state.arrow_vb_view, inst_view]));
            state.cmd_list.DrawInstanced(UNIT_ARROW_VERTS.len() as u32, arrow_n as u32, 0, 0);
        }

        // 1b) SINGLE DrawInstanced call for Guidance of Grace flowing ribbon & floating motes!
        if grace_n > 0 {
            let grace_view = D3D12_VERTEX_BUFFER_VIEW {
                BufferLocation: slot.grace_buf.GetGPUVirtualAddress(),
                SizeInBytes: (grace_n * size_of::<GraceVertex>()) as u32,
                StrideInBytes: size_of::<GraceVertex>() as u32,
            };
            state.cmd_list.SetPipelineState(&state.grace_pso);
            state.cmd_list.IASetPrimitiveTopology(D3D_PRIMITIVE_TOPOLOGY_TRIANGLELIST);
            state.cmd_list.IASetVertexBuffers(0, Some(&[grace_view]));
            state.cmd_list.DrawInstanced(grace_n as u32, 1, 0, 0);
        }
        if arrow_n > 0 || grace_n > 0 {
            state.cmd_list.SetGraphicsRootConstantBufferView(0, cb_gpu_va);
        }

        // 2) SINGLE DrawInstanced call for normal annotations (diamonds/frames/triangles)
        if flat_n > 0 || top_n > 0 {
            let flat_view = D3D12_VERTEX_BUFFER_VIEW {
                BufferLocation: slot.flat_buf.GetGPUVirtualAddress(),
                SizeInBytes: ((flat_n + top_n) * size_of::<FlatVertex>()) as u32,
                StrideInBytes: size_of::<FlatVertex>() as u32,
            };
            state.cmd_list.IASetPrimitiveTopology(D3D_PRIMITIVE_TOPOLOGY_TRIANGLELIST);
            state.cmd_list.IASetVertexBuffers(0, Some(&[flat_view]));
            if flat_n > 0 {
                state.cmd_list.SetPipelineState(&state.flat_pso);
                state.cmd_list.DrawInstanced(flat_n as u32, 1, 0, 0);
            }
            if top_n > 0 {
                state.cmd_list.SetGraphicsRootConstantBufferView(0, cb_gpu_va + 256);
                state.cmd_list.SetPipelineState(&state.flat_top_pso);
                state.cmd_list.DrawInstanced(top_n as u32, 1, flat_n as u32, 0);
                state.cmd_list.SetGraphicsRootConstantBufferView(0, cb_gpu_va);
            }
        }

        // 3) SINGLE DrawInstanced call for lines (rings / probes)
        if line_n > 0 {
            let line_view = D3D12_VERTEX_BUFFER_VIEW {
                BufferLocation: slot.line_buf.GetGPUVirtualAddress(),
                SizeInBytes: (line_n * size_of::<FlatVertex>()) as u32,
                StrideInBytes: size_of::<FlatVertex>() as u32,
            };
            state.cmd_list.SetPipelineState(&state.line_pso);
            state.cmd_list.IASetPrimitiveTopology(D3D_PRIMITIVE_TOPOLOGY_LINELIST);
            state.cmd_list.IASetVertexBuffers(0, Some(&[line_view]));
            state.cmd_list.DrawInstanced(line_n as u32, 1, 0, 0);
        }

        // Barrier: RENDER_TARGET -> PRESENT
        let to_present = D3D12_RESOURCE_BARRIER {
            Type: D3D12_RESOURCE_BARRIER_TYPE_TRANSITION,
            Flags: D3D12_RESOURCE_BARRIER_FLAG_NONE,
            Anonymous: D3D12_RESOURCE_BARRIER_0 {
                Transition: std::mem::ManuallyDrop::new(D3D12_RESOURCE_TRANSITION_BARRIER {
                    pResource: std::mem::transmute_copy(&slot.backbuffer),
                    Subresource: D3D12_RESOURCE_BARRIER_ALL_SUBRESOURCES,
                    StateBefore: D3D12_RESOURCE_STATE_RENDER_TARGET,
                    StateAfter: D3D12_RESOURCE_STATE_PRESENT,
                }),
            },
        };
        state.cmd_list.ResourceBarrier(&[to_present]);
        if state.cmd_list.Close().is_err() {
            return;
        }

        // Submit through ORIGINAL ExecuteCommandLists ONLY when queue_raw's vtable is the one we patched;
        // otherwise invoke through queue_raw's own unhooked vtable (avoids Streamline/ReShade cross-vtable UB).
        let orig_exec_addr = ORIG_EXEC_CMD_LISTS.load(Ordering::Acquire);
        if orig_exec_addr != 0 && queue_vtable_is_hooked(queue_raw) {
            let orig_exec: FnExecuteCommandLists = std::mem::transmute(orig_exec_addr);
            let raw_list: *mut c_void = state.cmd_list.as_raw();
            orig_exec(queue_raw, 1, &raw_list);
        } else if let Some(q) = ID3D12CommandQueue::from_raw_borrowed(&queue_raw) {
            if let Ok(cmd_base) = state.cmd_list.cast::<ID3D12CommandList>() {
                q.ExecuteCommandLists(&[Some(cmd_base)]);
            }
        }

        // Signal fence on captured queue
        if let Some(q) = ID3D12CommandQueue::from_raw_borrowed(&queue_raw) {
            state.fence_counter += 1;
            let _ = q.Signal(&state.fence, state.fence_counter);
            slot.fence_value = state.fence_counter;
            if let Some(ci) = depth_cache_idx {
                state.depth_srv_fence[ci] = state.fence_counter;
            }
        }
    }

    let us = t0.elapsed().as_secs_f64() * 1e6;
    if let Ok(mut t) = telemetry_lock().try_lock() {
        t.format = state.format.0 as u32;
        t.color_mode = state.color_mode;
        t.width = state.width;
        t.height = state.height;
        t.arrows = arrow_n;
        t.grace_tris = grace_n / 3;
        t.grace_tex_native = state.grace_tex_native;
        t.flat_tris = (flat_n + top_n) / 3;
        t.lines = line_n / 2;
        t.present_us = us;
        t.presents += 1;
        t.error.clear();
        t.depth_mode = depth_mode.as_str().into();
        t.depth_active = depth_active;
        t.depth_active_res = depth_active_res;
        if t.presents % 30 == 1 {
            let (tracked, probe) = snapshot_depth_probe(state.width, state.height);
            t.depth_probe_tracked = tracked;
            t.depth_probe_untracked_clears = UNTRACKED_DSV_CLEARS.load(Ordering::Relaxed);
            t.depth_probe_untracked_om_binds = UNTRACKED_DSV_OM_BINDS.load(Ordering::Relaxed);
            let bits = LAST_ANY_CLEAR_DEPTH_BITS.load(Ordering::Relaxed) as u32;
            let v = f32::from_bits(bits);
            t.depth_probe_last_clear_depth = if v.is_finite() { v } else { -1.0 };
            t.depth_probe = probe;
        }
    }
}

fn release_swapchain_resources() {
    CAPTURED_QUEUE_LIVE.store(false, Ordering::Release);
    CAPTURED_QUEUE.store(0, Ordering::Release);
    CAPTURED_QUEUE_DEV.store(0, Ordering::Release);
    if let Ok(mut g) = renderer_lock().lock() {
        *g = None; // Drop waits for fence completion before swapchain resize frees resources
    }
    clear_depth_probe();
}

// ---------- Vtable hook trampolines ----------

unsafe extern "system" fn hook_execute_command_lists(queue: *mut c_void, num: u32, lists: *const *mut c_void) {
    // Under zero-dummy live_singleton hooking, attach depth-probe hooks to the game's
    // live ID3D12GraphicsCommandList vtable on the first ExecuteCommandLists call (zero CreateCommandList).
    if ORIG_RESOURCE_BARRIER.load(Ordering::Acquire) == 0
        && !IN_PRESENT.load(Ordering::Relaxed)
        && num > 0
        && !lists.is_null()
    {
        let cl_raw = unsafe { *lists };
        if !cl_raw.is_null() {
            let _ = std::panic::catch_unwind(std::panic::AssertUnwindSafe(|| {
                if let Some(unk) = unsafe { IUnknown::from_raw_borrowed(&cl_raw) } {
                    if let Ok(cl) = unk.cast::<ID3D12GraphicsCommandList>() {
                        hook_cmd_list_vtable(&cl);
                    }
                }
            }));
        }
    }
    let target_dev = TARGET_DEVICE.load(Ordering::Acquire);
    if target_dev != 0 && num > 0 && !queue.is_null()
        && (!CAPTURED_QUEUE_LIVE.load(Ordering::Relaxed)
            || CAPTURED_QUEUE.load(Ordering::Relaxed) == 0
            || CAPTURED_QUEUE_DEV.load(Ordering::Relaxed) != target_dev)
    {
        if let Some(q) = unsafe { ID3D12CommandQueue::from_raw_borrowed(&queue) } {
            let desc = unsafe { q.GetDesc() };
            if desc.Type == D3D12_COMMAND_LIST_TYPE_DIRECT {
                let mut dev_opt: Option<ID3D12Device> = None;
                if unsafe { q.GetDevice::<ID3D12Device>(&mut dev_opt) }.is_ok() {
                    if let Some(dev) = dev_opt {
                        let dev_id = canonical_device_id(&dev);
                        if dev_id == target_dev {
                            CAPTURED_QUEUE_DEV.store(dev_id, Ordering::Release);
                            CAPTURED_QUEUE.store(queue as usize, Ordering::Release);
                            CAPTURED_QUEUE_LIVE.store(true, Ordering::Release);
                        }
                    }
                }
            }
        }
    }
    let orig: FnExecuteCommandLists = unsafe { std::mem::transmute(ORIG_EXEC_CMD_LISTS.load(Ordering::Acquire)) };
    unsafe { orig(queue, num, lists) }
}

unsafe extern "system" fn hook_present(sc: *mut c_void, sync: u32, flags: DXGI_PRESENT) -> HRESULT {
    if !IN_PRESENT.swap(true, Ordering::AcqRel) {
        let _ = std::panic::catch_unwind(std::panic::AssertUnwindSafe(|| render_on_present(sc, flags)));
        IN_PRESENT.store(false, Ordering::Release);
    }
    let orig: FnPresent = unsafe { std::mem::transmute(ORIG_PRESENT.load(Ordering::Acquire)) };
    unsafe { orig(sc, sync, flags) }
}

unsafe extern "system" fn hook_present1(sc: *mut c_void, sync: u32, flags: DXGI_PRESENT, params: *const DXGI_PRESENT_PARAMETERS) -> HRESULT {
    if !IN_PRESENT.swap(true, Ordering::AcqRel) {
        let _ = std::panic::catch_unwind(std::panic::AssertUnwindSafe(|| render_on_present(sc, flags)));
        IN_PRESENT.store(false, Ordering::Release);
    }
    let orig: FnPresent1 = unsafe { std::mem::transmute(ORIG_PRESENT1.load(Ordering::Acquire)) };
    unsafe { orig(sc, sync, flags, params) }
}

unsafe extern "system" fn hook_resize_buffers(sc: *mut c_void, count: u32, w: u32, h: u32, fmt: DXGI_FORMAT, flags: u32) -> HRESULT {
    let _ = std::panic::catch_unwind(std::panic::AssertUnwindSafe(release_swapchain_resources));
    let orig: FnResizeBuffers = unsafe { std::mem::transmute(ORIG_RESIZE.load(Ordering::Acquire)) };
    unsafe { orig(sc, count, w, h, fmt, flags) }
}

unsafe extern "system" fn hook_resize_buffers1(
    sc: *mut c_void, count: u32, w: u32, h: u32, fmt: DXGI_FORMAT, flags: u32,
    node_mask: *const u32, queues: *const *mut c_void,
) -> HRESULT {
    let _ = std::panic::catch_unwind(std::panic::AssertUnwindSafe(release_swapchain_resources));
    let orig: FnResizeBuffers1 = unsafe { std::mem::transmute(ORIG_RESIZE1.load(Ordering::Acquire)) };
    let hr = unsafe { orig(sc, count, w, h, fmt, flags, node_mask, queues) };
    if hr.is_ok() && count > 0 && !queues.is_null() && !sc.is_null() {
        let q0 = unsafe { *queues };
        if !q0.is_null() {
            let _ = std::panic::catch_unwind(std::panic::AssertUnwindSafe(|| {
                let sc_id = unsafe { IUnknown::from_raw_borrowed(&sc) }
                    .map(|u| canonical_unk_id(u))
                    .unwrap_or(sc as usize);
                capture_swapchain_queue_and_device(q0, sc_id, w >= 640 && h >= 360);
            }));
        }
    }
    hr
}

unsafe extern "system" fn hook_create_dsv(
    dev: *mut c_void,
    p_res: *mut c_void,
    p_desc: *const D3D12_DEPTH_STENCIL_VIEW_DESC,
    dest: D3D12_CPU_DESCRIPTOR_HANDLE,
) {
    let orig: FnCreateDepthStencilView = unsafe { std::mem::transmute(ORIG_CREATE_DSV.load(Ordering::Acquire)) };
    unsafe { orig(dev, p_res, p_desc, dest) };
    let _ = std::panic::catch_unwind(std::panic::AssertUnwindSafe(|| probe_record_dsv(p_res, p_desc, dest)));
}

unsafe extern "system" fn hook_resource_barrier(
    cmd_list: *mut c_void,
    num: u32,
    barriers: *const D3D12_RESOURCE_BARRIER,
) {
    if !IN_PRESENT.load(Ordering::Relaxed) && num > 0 && num <= 256 && !barriers.is_null() {
        let _ = std::panic::catch_unwind(std::panic::AssertUnwindSafe(|| probe_record_barriers(num, barriers)));
    }
    let orig: FnResourceBarrier = unsafe { std::mem::transmute(ORIG_RESOURCE_BARRIER.load(Ordering::Acquire)) };
    unsafe { orig(cmd_list, num, barriers) }
}

unsafe extern "system" fn hook_om_set_rt(
    cmd_list: *mut c_void,
    num_rtv: u32,
    rtvs: *const D3D12_CPU_DESCRIPTOR_HANDLE,
    single_handle: BOOL,
    p_dsv: *const D3D12_CPU_DESCRIPTOR_HANDLE,
) {
    if !p_dsv.is_null() {
        let dsv_ptr = unsafe { (*p_dsv).ptr };
        if TRACKED_DSV_COUNT.load(Ordering::Relaxed) > 0 {
            let _ = std::panic::catch_unwind(std::panic::AssertUnwindSafe(|| probe_record_om_dsv(dsv_ptr)));
        } else if dsv_ptr != 0 {
            UNTRACKED_DSV_OM_BINDS.fetch_add(1, Ordering::Relaxed);
        }
    }
    let orig: FnOMSetRenderTargets = unsafe { std::mem::transmute(ORIG_OM_SET_RT.load(Ordering::Acquire)) };
    unsafe { orig(cmd_list, num_rtv, rtvs, single_handle, p_dsv) }
}

unsafe extern "system" fn hook_clear_dsv(
    cmd_list: *mut c_void,
    dsv: D3D12_CPU_DESCRIPTOR_HANDLE,
    flags: D3D12_CLEAR_FLAGS,
    depth: f32,
    stencil: u8,
    num_rects: u32,
    rects: *const RECT,
) {
    if (flags.0 & D3D12_CLEAR_FLAG_DEPTH.0) != 0 {
        if TRACKED_DSV_COUNT.load(Ordering::Relaxed) > 0 {
            let _ = std::panic::catch_unwind(std::panic::AssertUnwindSafe(|| probe_record_clear_dsv(dsv.ptr, depth)));
        } else if !IN_PRESENT.load(Ordering::Relaxed) {
            UNTRACKED_DSV_CLEARS.fetch_add(1, Ordering::Relaxed);
            LAST_ANY_CLEAR_DEPTH_BITS.store(depth.to_bits() as u64, Ordering::Relaxed);
        }
    }
    let orig: FnClearDepthStencilView = unsafe { std::mem::transmute(ORIG_CLEAR_DSV.load(Ordering::Acquire)) };
    unsafe { orig(cmd_list, dsv, flags, depth, stencil, num_rects, rects) }
}

unsafe fn patch_vtable_slot(slot: *mut usize, new_fn: usize, orig_store: &AtomicUsize) -> Result<(), String> {
    let prev = unsafe { ptr::read_volatile(slot) };
    if prev == new_fn {
        return Ok(());
    }
    match orig_store.compare_exchange(0, prev, Ordering::AcqRel, Ordering::Acquire) {
        Ok(_) => {}
        Err(existing) if existing == prev => {}
        Err(_) => return Ok(()), // Different COM wrapper vtable already hooked; skip to prevent orig mismatch.
    }
    let mut old_prot = PAGE_PROTECTION_FLAGS(0);
    unsafe { VirtualProtect(slot as *const c_void, size_of::<usize>(), PAGE_READWRITE, &mut old_prot) }
        .map_err(|e| format!("VirtualProtect(RW): {e}"))?;
    unsafe { ptr::write_volatile(slot, new_fn); }
    let mut dummy = PAGE_PROTECTION_FLAGS(0);
    let _ = unsafe { VirtualProtect(slot as *const c_void, size_of::<usize>(), old_prot, &mut dummy) };
    Ok(())
}

// ---------- Route B: Zero-Dummy-Device Early PE IAT Hooks ----------

fn hook_device_vtable(dev: &ID3D12Device) {
    let dev_vtbl = unsafe { *(dev.as_raw() as *const *mut ID3D12Device_Vtbl) };
    if dev_vtbl.is_null() { return; }
    unsafe {
        let _ = patch_vtable_slot(ptr::addr_of_mut!((*dev_vtbl).CreateDepthStencilView) as *mut usize, hook_create_dsv as *const () as usize, &ORIG_CREATE_DSV);
        let _ = patch_vtable_slot(ptr::addr_of_mut!((*dev_vtbl).CreateCommandQueue) as *mut usize, hook_create_cmd_queue as *const () as usize, &ORIG_CREATE_CMD_QUEUE);
        let _ = patch_vtable_slot(ptr::addr_of_mut!((*dev_vtbl).CreateCommandList) as *mut usize, hook_create_cmd_list as *const () as usize, &ORIG_CREATE_CMD_LIST);
    }
}

fn hook_queue_vtable(queue: &ID3D12CommandQueue) {
    let q_vtbl = unsafe { *(queue.as_raw() as *const *mut ID3D12CommandQueue_Vtbl) };
    if q_vtbl.is_null() { return; }
    unsafe {
        let _ = patch_vtable_slot(ptr::addr_of_mut!((*q_vtbl).ExecuteCommandLists) as *mut usize, hook_execute_command_lists as *const () as usize, &ORIG_EXEC_CMD_LISTS);
    }
}

fn hook_cmd_list_vtable(cl: &ID3D12GraphicsCommandList) {
    let cl_vtbl = unsafe { *(cl.as_raw() as *const *mut ID3D12GraphicsCommandList_Vtbl) };
    if cl_vtbl.is_null() { return; }
    unsafe {
        let _ = patch_vtable_slot(ptr::addr_of_mut!((*cl_vtbl).ResourceBarrier) as *mut usize, hook_resource_barrier as *const () as usize, &ORIG_RESOURCE_BARRIER);
        let _ = patch_vtable_slot(ptr::addr_of_mut!((*cl_vtbl).OMSetRenderTargets) as *mut usize, hook_om_set_rt as *const () as usize, &ORIG_OM_SET_RT);
        let _ = patch_vtable_slot(ptr::addr_of_mut!((*cl_vtbl).ClearDepthStencilView) as *mut usize, hook_clear_dsv as *const () as usize, &ORIG_CLEAR_DSV);
    }
}

fn hook_swapchain_vtable(sc3: &IDXGISwapChain3) {
    let sc_vtbl = unsafe { *(sc3.as_raw() as *const *mut IDXGISwapChain3_Vtbl) };
    if sc_vtbl.is_null() { return; }
    unsafe {
        let _ = patch_vtable_slot(ptr::addr_of_mut!((*sc_vtbl).base__.base__.base__.ResizeBuffers) as *mut usize, hook_resize_buffers as *const () as usize, &ORIG_RESIZE);
        let _ = patch_vtable_slot(ptr::addr_of_mut!((*sc_vtbl).ResizeBuffers1) as *mut usize, hook_resize_buffers1 as *const () as usize, &ORIG_RESIZE1);
        let _ = patch_vtable_slot(ptr::addr_of_mut!((*sc_vtbl).base__.base__.base__.Present) as *mut usize, hook_present as *const () as usize, &ORIG_PRESENT);
        let _ = patch_vtable_slot(ptr::addr_of_mut!((*sc_vtbl).base__.base__.Present1) as *mut usize, hook_present1 as *const () as usize, &ORIG_PRESENT1);
    }
    HOOK_MODE_CODE.store(1, Ordering::Release);
    HOOKS_INSTALLED.store(true, Ordering::Release);
}

fn hook_factory_vtable(unk_raw: *mut c_void) {
    let Some(unk) = (unsafe { IUnknown::from_raw_borrowed(&unk_raw) }) else { return; };
    if let Ok(f2) = unk.cast::<IDXGIFactory2>() {
        let v = unsafe { *(f2.as_raw() as *const *mut IDXGIFactory2_Vtbl) };
        if !v.is_null() {
            unsafe {
                let _ = patch_vtable_slot(ptr::addr_of_mut!((*v).CreateSwapChainForHwnd) as *mut usize, hook_create_sc_hwnd as *const () as usize, &ORIG_CREATE_SC_HWND);
                let _ = patch_vtable_slot(ptr::addr_of_mut!((*v).base__.base__.CreateSwapChain) as *mut usize, hook_create_sc as *const () as usize, &ORIG_CREATE_SC);
            }
        }
    } else if let Ok(f0) = unk.cast::<IDXGIFactory>() {
        let v = unsafe { *(f0.as_raw() as *const *mut IDXGIFactory_Vtbl) };
        if !v.is_null() {
            unsafe {
                let _ = patch_vtable_slot(ptr::addr_of_mut!((*v).CreateSwapChain) as *mut usize, hook_create_sc as *const () as usize, &ORIG_CREATE_SC);
            }
        }
    }
}

unsafe extern "system" fn hook_create_cmd_queue(
    dev: *mut c_void,
    desc: *const D3D12_COMMAND_QUEUE_DESC,
    riid: *const GUID,
    pp_queue: *mut *mut c_void,
) -> HRESULT {
    let orig: FnCreateCommandQueue = unsafe { std::mem::transmute(ORIG_CREATE_CMD_QUEUE.load(Ordering::Acquire)) };
    let hr = unsafe { orig(dev, desc, riid, pp_queue) };
    if hr.is_ok() && !pp_queue.is_null() {
        let raw = unsafe { *pp_queue };
        if !raw.is_null() {
            let _ = std::panic::catch_unwind(std::panic::AssertUnwindSafe(|| {
                if let Some(unk) = unsafe { IUnknown::from_raw_borrowed(&raw) } {
                    if let Ok(q) = unk.cast::<ID3D12CommandQueue>() {
                        hook_queue_vtable(&q);
                    }
                }
            }));
        }
    }
    hr
}

unsafe extern "system" fn hook_create_cmd_list(
    dev: *mut c_void,
    node_mask: u32,
    list_type: D3D12_COMMAND_LIST_TYPE,
    alloc: *mut c_void,
    pso: *mut c_void,
    riid: *const GUID,
    pp_list: *mut *mut c_void,
) -> HRESULT {
    let orig: FnCreateCommandList = unsafe { std::mem::transmute(ORIG_CREATE_CMD_LIST.load(Ordering::Acquire)) };
    let hr = unsafe { orig(dev, node_mask, list_type, alloc, pso, riid, pp_list) };
    if hr.is_ok() && !pp_list.is_null() {
        let raw = unsafe { *pp_list };
        if !raw.is_null() {
            let _ = std::panic::catch_unwind(std::panic::AssertUnwindSafe(|| {
                if let Some(unk) = unsafe { IUnknown::from_raw_borrowed(&raw) } {
                    if let Ok(cl) = unk.cast::<ID3D12GraphicsCommandList>() {
                        hook_cmd_list_vtable(&cl);
                    }
                }
            }));
        }
    }
    hr
}

/// Shared helper for both `IDXGIFactory::CreateSwapChain` (pure vanilla Elden Ring) and
/// `IDXGIFactory2::CreateSwapChainForHwnd` (ReShade / ERSS2 / Streamline stacks).
/// Borrows COM pointers only (zero extra refcount retained) so ResizeBuffers & device teardown stay 100% clean.
/// Only records `SC_FALLBACK_*` / seeds `CAPTURED_QUEUE` for real full-size swapchains (`record_fallback == true`),
/// preventing 128x128 dummy swapchains (overlays / post-boot probe) from poisoning queue pointers with UAFs.
fn capture_swapchain_queue_and_device(device_or_queue: *mut c_void, sc_id: usize, record_fallback: bool) {
    if !device_or_queue.is_null() {
        if let Some(unk) = unsafe { IUnknown::from_raw_borrowed(&device_or_queue) } {
            if let Ok(q) = unk.cast::<ID3D12CommandQueue>() {
                hook_queue_vtable(&q);
                let mut dev_opt: Option<ID3D12Device> = None;
                if unsafe { q.GetDevice::<ID3D12Device>(&mut dev_opt) }.is_ok() {
                    if let Some(dev) = dev_opt {
                        hook_device_vtable(&dev);
                        if record_fallback && sc_id != 0 {
                            let desc = unsafe { q.GetDesc() };
                            if desc.Type == D3D12_COMMAND_LIST_TYPE_DIRECT {
                                let dev_id = canonical_device_id(&dev);
                                let q_ptr = q.as_raw() as usize;
                                let prev_sc = SC_FALLBACK_SC.swap(sc_id, Ordering::AcqRel);
                                SC_FALLBACK_DEV.store(dev_id, Ordering::Release);
                                SC_FALLBACK_QUEUE.store(q_ptr, Ordering::Release);
                                // Seed when empty OR refresh when a new real swapchain replaces an older one
                                // (prevents stale/freed queue UAF); hook_execute_command_lists retains live priority.
                                if prev_sc != sc_id || CAPTURED_QUEUE.load(Ordering::Acquire) == 0 {
                                    CAPTURED_QUEUE_LIVE.store(false, Ordering::Release);
                                    CAPTURED_QUEUE_DEV.store(dev_id, Ordering::Release);
                                    CAPTURED_QUEUE.store(q_ptr, Ordering::Release);
                                }
                            }
                        }
                    }
                }
            } else if let Ok(dev) = unk.cast::<ID3D12Device>() {
                hook_device_vtable(&dev);
            }
        }
    }
}

fn on_swapchain_created(device_or_queue: *mut c_void, sc_raw: *mut c_void) {
    if IN_DUMMY_INIT.load(Ordering::Acquire) {
        return;
    }
    let mut sc_id = 0usize;
    let mut is_real_sc = false;
    if !sc_raw.is_null() {
        if let Some(unk) = unsafe { IUnknown::from_raw_borrowed(&sc_raw) } {
            if let Ok(sc3) = unk.cast::<IDXGISwapChain3>() {
                sc_id = canonical_unk_id(&sc3);
                if let Ok(desc) = unsafe { sc3.GetDesc1() } {
                    is_real_sc = desc.Width >= 640 && desc.Height >= 360;
                }
                if let Ok(dev) = unsafe { sc3.GetDevice::<ID3D12Device>() } {
                    hook_device_vtable(&dev);
                }
                hook_swapchain_vtable(&sc3);
            }
        }
    }
    capture_swapchain_queue_and_device(device_or_queue, sc_id, is_real_sc);
}

unsafe extern "system" fn hook_create_sc_hwnd(
    factory: *mut c_void,
    device_or_queue: *mut c_void,
    hwnd: HWND,
    desc: *const DXGI_SWAP_CHAIN_DESC1,
    fs_desc: *const DXGI_SWAP_CHAIN_FULLSCREEN_DESC,
    restrict: *mut c_void,
    pp_sc: *mut *mut c_void,
) -> HRESULT {
    let orig: FnCreateSwapChainForHwnd = unsafe { std::mem::transmute(ORIG_CREATE_SC_HWND.load(Ordering::Acquire)) };
    let hr = unsafe { orig(factory, device_or_queue, hwnd, desc, fs_desc, restrict, pp_sc) };
    if hr.is_ok() && !pp_sc.is_null() {
        let raw = unsafe { *pp_sc };
        if !raw.is_null() {
            let _ = std::panic::catch_unwind(std::panic::AssertUnwindSafe(|| {
                on_swapchain_created(device_or_queue, raw);
            }));
        }
    }
    hr
}

unsafe extern "system" fn hook_create_sc(
    factory: *mut c_void,
    device_or_queue: *mut c_void,
    desc: *const DXGI_SWAP_CHAIN_DESC,
    pp_sc: *mut *mut c_void,
) -> HRESULT {
    let orig: FnCreateSwapChain = unsafe { std::mem::transmute(ORIG_CREATE_SC.load(Ordering::Acquire)) };
    let hr = unsafe { orig(factory, device_or_queue, desc, pp_sc) };
    if hr.is_ok() && !pp_sc.is_null() {
        let raw = unsafe { *pp_sc };
        if !raw.is_null() {
            let _ = std::panic::catch_unwind(std::panic::AssertUnwindSafe(|| {
                on_swapchain_created(device_or_queue, raw);
            }));
        }
    }
    hr
}

unsafe extern "system" fn hook_create_dxgi_factory2(flags: u32, riid: *const GUID, pp_factory: *mut *mut c_void) -> HRESULT {
    EARLY_BOOT_SEEN.store(true, Ordering::Release);
    let orig: FnCreateDXGIFactory2 = unsafe { std::mem::transmute(ORIG_CREATE_DXGI_FACTORY2.load(Ordering::Acquire)) };
    let hr = unsafe { orig(flags, riid, pp_factory) };
    if hr.is_ok() && !pp_factory.is_null() {
        let raw = unsafe { *pp_factory };
        if !raw.is_null() {
            let _ = std::panic::catch_unwind(std::panic::AssertUnwindSafe(|| hook_factory_vtable(raw)));
        }
    }
    hr
}

unsafe extern "system" fn hook_create_dxgi_factory1(riid: *const GUID, pp_factory: *mut *mut c_void) -> HRESULT {
    EARLY_BOOT_SEEN.store(true, Ordering::Release);
    let orig: FnCreateDXGIFactory1 = unsafe { std::mem::transmute(ORIG_CREATE_DXGI_FACTORY1.load(Ordering::Acquire)) };
    let hr = unsafe { orig(riid, pp_factory) };
    if hr.is_ok() && !pp_factory.is_null() {
        let raw = unsafe { *pp_factory };
        if !raw.is_null() {
            let _ = std::panic::catch_unwind(std::panic::AssertUnwindSafe(|| hook_factory_vtable(raw)));
        }
    }
    hr
}

unsafe extern "system" fn hook_create_dxgi_factory(riid: *const GUID, pp_factory: *mut *mut c_void) -> HRESULT {
    EARLY_BOOT_SEEN.store(true, Ordering::Release);
    let orig: FnCreateDXGIFactory1 = unsafe { std::mem::transmute(ORIG_CREATE_DXGI_FACTORY.load(Ordering::Acquire)) };
    let hr = unsafe { orig(riid, pp_factory) };
    if hr.is_ok() && !pp_factory.is_null() {
        let raw = unsafe { *pp_factory };
        if !raw.is_null() {
            let _ = std::panic::catch_unwind(std::panic::AssertUnwindSafe(|| hook_factory_vtable(raw)));
        }
    }
    hr
}

unsafe extern "system" fn hook_d3d12_create_device(
    adapter: *mut c_void,
    min_level: D3D_FEATURE_LEVEL,
    riid: *const GUID,
    pp_device: *mut *mut c_void,
) -> HRESULT {
    EARLY_BOOT_SEEN.store(true, Ordering::Release);
    let orig: FnD3D12CreateDevice = unsafe { std::mem::transmute(ORIG_D3D12_CREATE_DEVICE.load(Ordering::Acquire)) };
    let hr = unsafe { orig(adapter, min_level, riid, pp_device) };
    if hr.is_ok() && !pp_device.is_null() {
        let raw = unsafe { *pp_device };
        if !raw.is_null() {
            let _ = std::panic::catch_unwind(std::panic::AssertUnwindSafe(|| {
                if let Some(unk) = unsafe { IUnknown::from_raw_borrowed(&raw) } {
                    if let Ok(dev) = unk.cast::<ID3D12Device>() {
                        hook_device_vtable(&dev);
                    }
                }
            }));
        }
    }
    hr
}

unsafe fn bind_proc_hook(orig_store: &AtomicUsize, addr: *mut c_void, hook_fn: usize) -> *mut c_void {
    match orig_store.compare_exchange(0, addr as usize, Ordering::AcqRel, Ordering::Acquire) {
        Ok(_) => hook_fn as *mut c_void,
        Err(existing) if existing == addr as usize => hook_fn as *mut c_void,
        Err(_) => addr, // Already bound to a different DLL export; leave untouched to avoid trampoline mismatch.
    }
}

unsafe extern "system" fn hook_get_proc_address(h_mod: HMODULE, lp_proc_name: *const u8) -> *mut c_void {
    let orig: FnGetProcAddress = unsafe { std::mem::transmute(ORIG_GET_PROC_ADDRESS.load(Ordering::Acquire)) };
    let addr = unsafe { orig(h_mod, lp_proc_name) };
    if !addr.is_null() && (lp_proc_name as usize) > 0xFFFF {
        let first = unsafe { *lp_proc_name };
        if first == b'D' && unsafe { ascii_eq_ignore_case(lp_proc_name, b"D3D12CreateDevice") } {
            return unsafe { bind_proc_hook(&ORIG_D3D12_CREATE_DEVICE, addr, hook_d3d12_create_device as *const () as usize) };
        }
        if first == b'C' {
            if unsafe { ascii_eq_ignore_case(lp_proc_name, b"CreateDXGIFactory1") } {
                return unsafe { bind_proc_hook(&ORIG_CREATE_DXGI_FACTORY1, addr, hook_create_dxgi_factory1 as *const () as usize) };
            }
            if unsafe { ascii_eq_ignore_case(lp_proc_name, b"CreateDXGIFactory2") } {
                return unsafe { bind_proc_hook(&ORIG_CREATE_DXGI_FACTORY2, addr, hook_create_dxgi_factory2 as *const () as usize) };
            }
            if unsafe { ascii_eq_ignore_case(lp_proc_name, b"CreateDXGIFactory") } {
                return unsafe { bind_proc_hook(&ORIG_CREATE_DXGI_FACTORY, addr, hook_create_dxgi_factory as *const () as usize) };
            }
        }
    }
    addr
}

unsafe fn ascii_eq_ignore_case(ptr: *const u8, target: &[u8]) -> bool {
    for (i, &b) in target.iter().enumerate() {
        let c = unsafe { *ptr.add(i) };
        if c == 0 || !c.eq_ignore_ascii_case(&b) {
            return false;
        }
    }
    unsafe { *ptr.add(target.len()) == 0 }
}

unsafe fn patch_module_iat(base: *const u8) -> usize {
    if base.is_null() { return 0; }
    if unsafe { *(base as *const u16) } != 0x5A4D { return 0; } // MZ
    let e_lfanew = unsafe { *(base.add(0x3C) as *const u32) } as usize;
    if e_lfanew == 0 || e_lfanew > 0x10000 { return 0; }
    if unsafe { *(base.add(e_lfanew) as *const u32) } != 0x0000_4550 { return 0; } // PE\0\0
    let opt = unsafe { base.add(e_lfanew + 24) };
    if unsafe { *(opt as *const u16) } != 0x020B { return 0; } // PE32+
    let imp_rva = unsafe { *(opt.add(120) as *const u32) } as usize;
    let imp_sz = unsafe { *(opt.add(124) as *const u32) } as usize;
    if imp_rva == 0 || imp_sz == 0 { return 0; }

    let mut patched = 0usize;
    let mut desc = unsafe { base.add(imp_rva) };
    for _ in 0..512 {
        let ilt_rva = unsafe { *(desc as *const u32) } as usize;
        let name_rva = unsafe { *(desc.add(12) as *const u32) } as usize;
        let iat_rva = unsafe { *(desc.add(16) as *const u32) } as usize;
        if name_rva == 0 && iat_rva == 0 { break; }
        let dll_name = unsafe { base.add(name_rva) };
        let is_dxgi = unsafe { ascii_eq_ignore_case(dll_name, b"dxgi.dll") };
        let is_d3d12 = unsafe { ascii_eq_ignore_case(dll_name, b"d3d12.dll") };
        let is_k32 = unsafe {
            ascii_eq_ignore_case(dll_name, b"kernel32.dll")
                || ascii_eq_ignore_case(dll_name, b"kernelbase.dll")
                || ascii_eq_ignore_case(dll_name, b"api-ms-win-core-libraryloader-l1-2-0.dll")
                || ascii_eq_ignore_case(dll_name, b"api-ms-win-core-libraryloader-l1-1-0.dll")
        };
        if (is_dxgi || is_d3d12 || is_k32) && ilt_rva != 0 && iat_rva != 0 {
            let mut idx = 0usize;
            while idx < 4096 {
                let ilt_val = unsafe { *(base.add(ilt_rva + idx * 8) as *const u64) };
                if ilt_val == 0 { break; }
                if (ilt_val & (1u64 << 63)) == 0 {
                    let fn_name = unsafe { base.add((ilt_val & 0x7FFF_FFFF) as usize + 2) };
                    let iat_slot = unsafe { base.add(iat_rva + idx * 8) as *mut usize };
                    if is_dxgi && unsafe { ascii_eq_ignore_case(fn_name, b"CreateDXGIFactory1") } {
                        if unsafe { patch_vtable_slot(iat_slot, hook_create_dxgi_factory1 as *const () as usize, &ORIG_CREATE_DXGI_FACTORY1) }.is_ok() {
                            patched += 1;
                        }
                    } else if is_dxgi && unsafe { ascii_eq_ignore_case(fn_name, b"CreateDXGIFactory2") } {
                        if unsafe { patch_vtable_slot(iat_slot, hook_create_dxgi_factory2 as *const () as usize, &ORIG_CREATE_DXGI_FACTORY2) }.is_ok() {
                            patched += 1;
                        }
                    } else if is_dxgi && unsafe { ascii_eq_ignore_case(fn_name, b"CreateDXGIFactory") } {
                        if unsafe { patch_vtable_slot(iat_slot, hook_create_dxgi_factory as *const () as usize, &ORIG_CREATE_DXGI_FACTORY) }.is_ok() {
                            patched += 1;
                        }
                    } else if is_d3d12 && unsafe { ascii_eq_ignore_case(fn_name, b"D3D12CreateDevice") } {
                        if unsafe { patch_vtable_slot(iat_slot, hook_d3d12_create_device as *const () as usize, &ORIG_D3D12_CREATE_DEVICE) }.is_ok() {
                            patched += 1;
                        }
                    } else if is_k32 && unsafe { ascii_eq_ignore_case(fn_name, b"GetProcAddress") } {
                        if unsafe { patch_vtable_slot(iat_slot, hook_get_proc_address as *const () as usize, &ORIG_GET_PROC_ADDRESS) }.is_ok() {
                            patched += 1;
                        }
                    }
                }
                idx += 1;
            }
        }
        desc = unsafe { desc.add(20) };
    }
    patched
}

/// Detects DX12 boot interposers (NVIDIA Streamline / ERSS2 DLSS-G / ReShade / RenoDX)
/// already mapped in the process at DllMain time. Patching eldenring.exe's IAT for
/// D3D12CreateDevice / GetProcAddress while sl.interposer.dll or ReShade is wrapping
/// boot device creation causes a stack overflow inside sl.interposer.dll <-> D3D12Core.dll.
/// Skipping early IAT lets install_async safely attach via post_boot_fallback once
/// WorldChrMan is live (zero boot collision, proven stable with ERSS-FG + RenoDX + JourneyHUD).
fn has_early_dx12_interposer() -> bool {
    const SL_INTERPOSER_W: &[u16] = &[
        b's' as u16, b'l' as u16, b'.' as u16, b'i' as u16, b'n' as u16, b't' as u16,
        b'e' as u16, b'r' as u16, b'p' as u16, b'o' as u16, b's' as u16, b'e' as u16,
        b'r' as u16, b'.' as u16, b'd' as u16, b'l' as u16, b'l' as u16, 0,
    ];
    const ERSS_FG_W: &[u16] = &[
        b'E' as u16, b'R' as u16, b'S' as u16, b'S' as u16, b'-' as u16, b'F' as u16,
        b'G' as u16, b'.' as u16, b'd' as u16, b'l' as u16, b'l' as u16, 0,
    ];
    const ERSS_W: &[u16] = &[
        b'E' as u16, b'R' as u16, b'S' as u16, b'S' as u16, b'.' as u16, b'd' as u16,
        b'l' as u16, b'l' as u16, 0,
    ];
    const RESHADE64_W: &[u16] = &[
        b'R' as u16, b'e' as u16, b'S' as u16, b'h' as u16, b'a' as u16, b'd' as u16,
        b'e' as u16, b'6' as u16, b'4' as u16, b'.' as u16, b'd' as u16, b'l' as u16,
        b'l' as u16, 0,
    ];
    for name in [SL_INTERPOSER_W, ERSS_FG_W, ERSS_W, RESHADE64_W] {
        if unsafe { GetModuleHandleW(PCWSTR(name.as_ptr())) }.is_ok() {
            return true;
        }
    }
    // ReShade / RenoDX is commonly deployed as a dxgi.dll or d3d12.dll proxy exporting ReShadeRegisterAddon.
    const DXGI_DLL_W: &[u16] = &[
        b'd' as u16, b'x' as u16, b'g' as u16, b'i' as u16, b'.' as u16,
        b'd' as u16, b'l' as u16, b'l' as u16, 0,
    ];
    const D3D12_DLL_W: &[u16] = &[
        b'd' as u16, b'3' as u16, b'd' as u16, b'1' as u16, b'2' as u16,
        b'.' as u16, b'd' as u16, b'l' as u16, b'l' as u16, 0,
    ];
    for proxy in [DXGI_DLL_W, D3D12_DLL_W] {
        if let Ok(hmod) = unsafe { GetModuleHandleW(PCWSTR(proxy.as_ptr())) } {
            if unsafe { GetProcAddress(hmod, PCSTR(b"ReShadeRegisterAddon\0".as_ptr())) }.is_some() {
                return true;
            }
        }
    }
    false
}

/// Safe synchronous Route-B early hook entry called from DllMain (no loader-lock calls, no dummy DX12 device/window).
/// Defaults to skipping early IAT patching so `install_async` attaches via `post_boot_fallback` once the game is ready,
/// preventing startup black-screen crashes with NVIDIA App / SteelSeries GG / ReShade / ERSS-FG / Streamline overlays.
/// Opt-in early IAT patching only runs if `enable-iat-early.txt` exists AND neither `no-iat-early.txt` nor an early
/// DX12 interposer is present in the process.
pub fn install_iat_early(root: &PathBuf) {
    let _ = ROOT_DIR.set(root.clone());
    let _ = START_INSTANT.set(Instant::now());
    if root.join("disable-dx12.txt").exists() {
        return;
    }
    if root.join("no-iat-early.txt").exists() || has_early_dx12_interposer() {
        IAT_SKIPPED_INTERPOSER.store(true, Ordering::Release);
        return;
    }
    if !root.join("enable-iat-early.txt").exists() {
        IAT_SKIPPED_DEFAULT.store(true, Ordering::Release);
        return;
    }
    let _ = std::panic::catch_unwind(std::panic::AssertUnwindSafe(|| {
        if let Ok(hmod) = unsafe { GetModuleHandleW(PCWSTR::null()) } {
            let n = unsafe { patch_module_iat(hmod.0 as *const u8) };
            if n > 0 {
                IAT_PATCHED.store(true, Ordering::Release);
            }
        }
    }));
}

unsafe extern "system" fn dummy_wnd_proc(hwnd: HWND, msg: u32, w: WPARAM, l: LPARAM) -> LRESULT {
    unsafe { DefWindowProcW(hwnd, msg, w, l) }
}

/// Background fallback for post-boot hot-injection (GroundMarkerLoader.exe):
/// - If loaded while the game is already running (`already_booted == true`), waits 2s then runs post-boot fallback.
/// - If loaded early by ME3 during game startup (`already_booted == false`), NEVER runs dummy-device init during boot!
///   Instead waits until `game_ready()` is true (WorldChrMan live) + 3s, and only falls back if Route B IAT hooks never fired.
pub fn install_async(root: PathBuf, already_booted: bool, game_ready: fn() -> bool) {
    let _ = ROOT_DIR.set(root.clone());
    let _ = START_INSTANT.set(Instant::now());
    std::thread::spawn(move || {
        if already_booted {
            std::thread::sleep(Duration::from_secs(2));
        } else {
            // Early ME3 boot: NEVER call D3D12CreateDevice/CreateSwapChainForHwnd while Elden Ring is booting!
            for _ in 0..300 {
                if kill_switch_active()
                    || (HOOKS_INSTALLED.load(Ordering::Acquire) && LAST_PRESENT_MS.load(Ordering::Acquire) > 0)
                {
                    return;
                }
                if game_ready() {
                    break;
                }
                std::thread::sleep(Duration::from_millis(200));
            }
            // Wait up to 5s after game_ready() if opt-in early IAT was armed,
            // or 2s under the default post_boot_fallback path before attaching vtable hooks.
            let wait_ticks = if IAT_PATCHED.load(Ordering::Acquire) { 25 } else { 10 };
            for _ in 0..wait_ticks {
                if kill_switch_active()
                    || (HOOKS_INSTALLED.load(Ordering::Acquire) && LAST_PRESENT_MS.load(Ordering::Acquire) > 0)
                {
                    return;
                }
                std::thread::sleep(Duration::from_millis(200));
            }
        }
        // Only skip post-boot fallback if hooks are installed AND Present has actually been observed!
        // (Do NOT let EARLY_BOOT_SEEN alone block fallback if SwapChain/Present/Queue never activated.)
        if kill_switch_active()
            || (HOOKS_INSTALLED.load(Ordering::Acquire) && LAST_PRESENT_MS.load(Ordering::Acquire) > 0)
        {
            return;
        }
        let res = std::panic::catch_unwind(std::panic::AssertUnwindSafe(|| install_hooks_inner()));
        match res {
            Ok(Ok(mode)) => {
                HOOK_MODE_CODE.store(mode, Ordering::Release);
                HOOKS_INSTALLED.store(true, Ordering::Release);
            }
            Ok(Err(e)) => {
                DX12_DISABLED.store(true, Ordering::Release);
                if let Ok(mut t) = telemetry_lock().try_lock() { t.error = e; }
            }
            Err(_) => {
                DX12_DISABLED.store(true, Ordering::Release);
                if let Ok(mut t) = telemetry_lock().try_lock() { t.error = "panic in install_hooks".into(); }
            }
        }
    });
}

fn read_usize_checked(addr: usize) -> Result<usize, String> {
    if addr < 0x10000 || (addr & (size_of::<usize>() - 1)) != 0 {
        return Err(format!("invalid pointer 0x{addr:x}"));
    }
    let mut mbi = MEMORY_BASIC_INFORMATION::default();
    let got = unsafe { VirtualQuery(Some(addr as *const c_void), &mut mbi, size_of::<MEMORY_BASIC_INFORMATION>()) };
    if got < size_of::<MEMORY_BASIC_INFORMATION>() || mbi.State != MEM_COMMIT {
        return Err(format!("uncommitted pointer 0x{addr:x}"));
    }
    let prot = mbi.Protect.0;
    if (prot & (PAGE_NOACCESS.0 | PAGE_GUARD.0)) != 0 {
        return Err(format!("unreadable pointer 0x{addr:x} (prot=0x{prot:x})"));
    }
    let readable = PAGE_READONLY.0
        | PAGE_READWRITE.0
        | PAGE_WRITECOPY.0
        | PAGE_EXECUTE_READ.0
        | PAGE_EXECUTE_READWRITE.0
        | PAGE_EXECUTE_WRITECOPY.0;
    if (prot & readable) == 0 {
        return Err(format!("non-readable page 0x{addr:x} (prot=0x{prot:x})"));
    }
    let base = mbi.BaseAddress as usize;
    let end = base.saturating_add(mbi.RegionSize);
    if addr.saturating_add(size_of::<usize>()) > end {
        return Err(format!("pointer crosses region boundary 0x{addr:x}"));
    }
    Ok(unsafe { ptr::read_volatile(addr as *const usize) })
}

fn find_unique_subslice(haystack: &[u8], needle: &[u8]) -> Result<usize, String> {
    let mut found: Option<usize> = None;
    let mut start = 0usize;
    while start + needle.len() <= haystack.len() {
        if let Some(rel) = haystack[start..].windows(needle.len()).position(|w| w == needle) {
            let idx = start + rel;
            if found.is_some() {
                return Err("ambiguous AOB match".into());
            }
            found = Some(idx);
            start = idx + 1;
        } else {
            break;
        }
    }
    found.ok_or_else(|| "AOB pattern not found".into())
}

fn read_i32_le(bytes: &[u8], off: usize) -> Result<i32, String> {
    let arr: [u8; 4] = bytes
        .get(off..off + 4)
        .ok_or_else(|| "out of bounds i32".to_string())?
        .try_into()
        .map_err(|_| "invalid i32 slice".to_string())?;
    Ok(i32::from_le_bytes(arr))
}

fn resolve_lea_rax_ret_rva(text: &[u8], text_va: usize, fn_rva: usize) -> Result<usize, String> {
    if fn_rva < text_va {
        return Err(format!("fn_rva 0x{fn_rva:x} before .text"));
    }
    let off = fn_rva - text_va;
    let bytes = text.get(off..off + 8).ok_or_else(|| format!("getter 0x{fn_rva:x} out of .text"))?;
    if bytes[0..3] != [0x48, 0x8d, 0x05] || bytes[7] != 0xc3 {
        return Err(format!("unexpected getter prologue at 0x{fn_rva:x}"));
    }
    let disp = read_i32_le(bytes, 3)?;
    usize::try_from((fn_rva as i64) + 7 + (disp as i64)).map_err(|_| "negative global RVA".into())
}

/// Resolves `(gx_device_rva, gx_direct_queue_rva, render_root_rva)` from Elden Ring's first `.text` section
/// using unique AOB patterns so we can attach directly to the game's already-created live DX12 objects
/// without ever calling `D3D12CreateDevice` or `CreateSwapChainForHwnd` (BUG-ERSS6-sl-reflex-crash-20261215).
fn resolve_live_game_dx12_rvas(text: &[u8], text_va: usize) -> Result<(usize, usize, usize), String> {
    // 1) Unique Present call sequence: mov rcx, [rbx]; xor r8d, r8d; mov edx, r12d; mov rax, [rcx]; call [rax+0x40]
    const PAT_PRESENT: &[u8] = &[
        0x48, 0x8b, 0x0b, 0x45, 0x33, 0xc0, 0x41, 0x8b, 0xd4, 0x48, 0x8b, 0x01, 0xff, 0x50, 0x40,
    ];
    let p_off = find_unique_subslice(text, PAT_PRESENT).map_err(|e| format!("present AOB: {e}"))?;
    let win_start = p_off.saturating_sub(0x160);
    let win = &text[win_start..p_off];
    // Inside the Present wrapper prologue: call get_gx_device; mov r15, rax; call get_gx_direct_queue
    let mut call_pair: Option<usize> = None;
    for j in 0..win.len().saturating_sub(13) {
        if win[j] == 0xe8 && win[j + 5..j + 9] == [0x4c, 0x8b, 0xf8, 0xe8] {
            if call_pair.is_some() {
                return Err("ambiguous GXDevice getter pair".into());
            }
            call_pair = Some(win_start + j);
        }
    }
    let pair_off = call_pair.ok_or_else(|| "GXDevice getter pair not found".to_string())?;
    let c1_rva = text_va + pair_off;
    let c2_rva = c1_rva + 8;
    let fn1_rva = usize::try_from((c1_rva as i64) + 5 + (read_i32_le(text, pair_off + 1)? as i64))
        .map_err(|_| "invalid fn1_rva".to_string())?;
    let fn2_rva = usize::try_from((c2_rva as i64) + 5 + (read_i32_le(text, pair_off + 9)? as i64))
        .map_err(|_| "invalid fn2_rva".to_string())?;
    let gx_dev_rva = resolve_lea_rax_ret_rva(text, text_va, fn1_rva)?;
    let gx_dq_rva = resolve_lea_rax_ret_rva(text, text_va, fn2_rva)?;

    // 2) Unique render-root load before swapchain flip dispatch:
    //    mov rbx, [rip+disp]; mov edx, [rdi+0xdc]; mov rcx, rbx
    const PAT_RENDER_ROOT_TAIL: &[u8] = &[0x8b, 0x97, 0xdc, 0x00, 0x00, 0x00, 0x48, 0x8b, 0xcb];
    let f_off = find_unique_subslice(text, PAT_RENDER_ROOT_TAIL).map_err(|e| format!("render_root AOB: {e}"))?;
    if f_off < 7 || text[f_off - 7..f_off - 4] != [0x48, 0x8b, 0x1d] {
        return Err("unexpected render_root mov rbx opcode".into());
    }
    let mov_rva = text_va + f_off - 7;
    let g_root_rva = usize::try_from((mov_rva as i64) + 7 + (read_i32_le(text, f_off - 4)? as i64))
        .map_err(|_| "invalid g_root_rva".to_string())?;
    Ok((gx_dev_rva, gx_dq_rva, g_root_rva))
}

unsafe fn main_module_first_text_section() -> Result<(usize, &'static [u8], usize), String> {
    let hmod = unsafe { GetModuleHandleW(PCWSTR::null()) }.map_err(|e| format!("GetModuleHandleW: {e}"))?;
    let base = hmod.0 as usize;
    let base_ptr = base as *const u8;
    if unsafe { *(base_ptr as *const u16) } != 0x5A4D {
        return Err("invalid MZ header".into());
    }
    let e_lfanew = unsafe { *(base_ptr.add(0x3C) as *const i32) };
    if e_lfanew <= 0 || e_lfanew > 0x10000 {
        return Err("invalid e_lfanew".into());
    }
    let nt = unsafe { base_ptr.add(e_lfanew as usize) };
    if unsafe { *(nt as *const u32) } != 0x0000_4550 {
        return Err("invalid PE signature".into());
    }
    let num_sections = unsafe { *(nt.add(6) as *const u16) } as usize;
    let opt_size = unsafe { *(nt.add(20) as *const u16) } as usize;
    let sec_base = unsafe { nt.add(24 + opt_size) };
    for i in 0..num_sections {
        let sh = unsafe { sec_base.add(i * 40) };
        let name = unsafe { std::slice::from_raw_parts(sh, 8) };
        if name.starts_with(b".text\0") {
            let vsize = unsafe { *(sh.add(8) as *const u32) } as usize;
            let va = unsafe { *(sh.add(12) as *const u32) } as usize;
            if vsize < 1024 * 1024 {
                return Err("main module .text too small (not eldenring.exe)".into());
            }
            let slice = unsafe { std::slice::from_raw_parts(base_ptr.add(va), vsize) };
            return Ok((base, slice, va));
        }
    }
    Err(".text section not found".into())
}

/// Zero-dummy-device DX12 attach: reads Elden Ring's already-created live `ID3D12Device`,
/// direct `ID3D12CommandQueue`, and `IDXGISwapChain3` directly from game singletons and patches
/// their COM vtables in place. Command-list hooks attach lazily on the first `ExecuteCommandLists`.
/// Completely avoids calling `D3D12CreateDevice` / `CreateSwapChainForHwnd` while ERSS v6.2 / Streamline is live.
fn try_hook_live_game_dx12() -> Result<(), String> {
    let (base, text, text_va) = unsafe { main_module_first_text_section() }?;
    let (gx_dev_rva, gx_dq_rva, g_root_rva) = resolve_live_game_dx12_rvas(text, text_va)?;

    let dev_raw = read_usize_checked(base + gx_dev_rva)?;
    let queue_raw = read_usize_checked(base + gx_dq_rva + 0x08)?;
    let root = read_usize_checked(base + g_root_rva)?;
    let list_obj = read_usize_checked(root + 0x140)?;
    let vec_hdr = read_usize_checked(list_obj + 0x08)?;
    let elem_begin = read_usize_checked(vec_hdr + 0x08)?;
    let elem_end = read_usize_checked(vec_hdr + 0x10)?;
    if elem_begin == 0 || elem_end <= elem_begin {
        return Err("live swapchain vector empty".into());
    }
    let entry_obj = read_usize_checked(elem_begin + 0x08)?;
    let sc_wrap = read_usize_checked(entry_obj)?;
    let sc_raw = read_usize_checked(sc_wrap)?;

    // Validate vtable pointers are readable before QueryInterface
    let _ = read_usize_checked(dev_raw)?;
    let _ = read_usize_checked(queue_raw)?;
    let _ = read_usize_checked(sc_raw)?;

    let dev_ptr = dev_raw as *mut c_void;
    let queue_ptr = queue_raw as *mut c_void;
    let sc_ptr = sc_raw as *mut c_void;

    let dev: ID3D12Device = unsafe { IUnknown::from_raw_borrowed(&dev_ptr) }
        .ok_or_else(|| "null live device".to_string())?
        .cast()
        .map_err(|e| format!("live QI ID3D12Device: {e}"))?;
    let queue: ID3D12CommandQueue = unsafe { IUnknown::from_raw_borrowed(&queue_ptr) }
        .ok_or_else(|| "null live queue".to_string())?
        .cast()
        .map_err(|e| format!("live QI ID3D12CommandQueue: {e}"))?;
    let q_desc = unsafe { queue.GetDesc() };
    if q_desc.Type != D3D12_COMMAND_LIST_TYPE_DIRECT {
        return Err(format!("live queue not DIRECT (type={})", q_desc.Type.0));
    }
    let sc3: IDXGISwapChain3 = unsafe { IUnknown::from_raw_borrowed(&sc_ptr) }
        .ok_or_else(|| "null live swapchain".to_string())?
        .cast()
        .map_err(|e| format!("live QI IDXGISwapChain3: {e}"))?;
    let sc_desc = unsafe { sc3.GetDesc1() }.map_err(|e| format!("live SwapChain GetDesc1: {e}"))?;
    if sc_desc.Width < 64 || sc_desc.Height < 64 {
        return Err(format!("unexpected live swapchain size {}x{}", sc_desc.Width, sc_desc.Height));
    }

    let dev_vtbl = unsafe { *(dev.as_raw() as *const *mut ID3D12Device_Vtbl) };
    let q_vtbl = unsafe { *(queue.as_raw() as *const *mut ID3D12CommandQueue_Vtbl) };
    let sc_vtbl = unsafe { *(sc3.as_raw() as *const *mut IDXGISwapChain3_Vtbl) };
    if dev_vtbl.is_null() || q_vtbl.is_null() || sc_vtbl.is_null() {
        return Err("null live COM vtable".into());
    }

    // Seed direct queue fallback so frame 1 of Present has the exact live queue immediately.
    let sc_id = canonical_unk_id(&sc3);
    let dev_id = canonical_device_id(&dev);
    let q_addr = queue.as_raw() as usize;
    SC_FALLBACK_SC.store(sc_id, Ordering::Release);
    SC_FALLBACK_DEV.store(dev_id, Ordering::Release);
    SC_FALLBACK_QUEUE.store(q_addr, Ordering::Release);
    CAPTURED_QUEUE_DEV.store(dev_id, Ordering::Release);
    CAPTURED_QUEUE.store(q_addr, Ordering::Release);
    CAPTURED_QUEUE_LIVE.store(false, Ordering::Release);

    unsafe {
        patch_vtable_slot(ptr::addr_of_mut!((*dev_vtbl).CreateDepthStencilView) as *mut usize, hook_create_dsv as *const () as usize, &ORIG_CREATE_DSV)?;
        patch_vtable_slot(ptr::addr_of_mut!((*q_vtbl).ExecuteCommandLists) as *mut usize, hook_execute_command_lists as *const () as usize, &ORIG_EXEC_CMD_LISTS)?;
        patch_vtable_slot(ptr::addr_of_mut!((*sc_vtbl).base__.base__.base__.ResizeBuffers) as *mut usize, hook_resize_buffers as *const () as usize, &ORIG_RESIZE)?;
        patch_vtable_slot(ptr::addr_of_mut!((*sc_vtbl).ResizeBuffers1) as *mut usize, hook_resize_buffers1 as *const () as usize, &ORIG_RESIZE1)?;
        patch_vtable_slot(ptr::addr_of_mut!((*sc_vtbl).base__.base__.base__.Present) as *mut usize, hook_present as *const () as usize, &ORIG_PRESENT)?;
        patch_vtable_slot(ptr::addr_of_mut!((*sc_vtbl).base__.base__.Present1) as *mut usize, hook_present1 as *const () as usize, &ORIG_PRESENT1)?;
    }
    Ok(())
}

struct HookSlots {
    exec: *mut usize,
    pres: *mut usize,
    pres1: *mut usize,
    resize: *mut usize,
    resize1: *mut usize,
    create_dsv: *mut usize,
    barrier: *mut usize,
    om_set_rt: *mut usize,
    clear_dsv: *mut usize,
}

fn install_hooks_inner() -> Result<usize, String> {
    // Primary zero-dummy-device path: attach directly to Elden Ring's live DX12 singletons
    // without ever invoking D3D12CreateDevice or CreateSwapChainForHwnd (ERSS v6.2 / Streamline safe).
    match try_hook_live_game_dx12() {
        Ok(()) => return Ok(3),
        Err(live_err) => {
            if has_early_dx12_interposer() {
                return Err(format!(
                    "live DX12 singleton hook failed ({live_err}); refusing dummy D3D12CreateDevice under active ERSS/Streamline/ReShade interposer"
                ));
            }
        }
    }

    struct DummyInitGuard;
    impl Drop for DummyInitGuard {
        fn drop(&mut self) {
            IN_DUMMY_INIT.store(false, Ordering::Release);
        }
    }
    IN_DUMMY_INIT.store(true, Ordering::Release);
    let _dummy_guard = DummyInitGuard;
    let class_name: Vec<u16> = "EldenGuideDummyDX12Wnd\0".encode_utf16().collect();
    let wc = WNDCLASSW {
        lpfnWndProc: Some(dummy_wnd_proc),
        hInstance: HINSTANCE::default(),
        lpszClassName: PCWSTR(class_name.as_ptr()),
        ..Default::default()
    };
    unsafe { RegisterClassW(&wc); }
    let hwnd = unsafe {
        CreateWindowExW(
            Default::default(),
            PCWSTR(class_name.as_ptr()),
            PCWSTR::null(),
            WS_OVERLAPPEDWINDOW,
            0, 0, 128, 128,
            None, None, None, None,
        )
    }.map_err(|e| format!("CreateWindowExW: {e}"))?;

    let probe_slots = |factory: &IDXGIFactory4, adapter: &IDXGIAdapter1| -> Result<HookSlots, String> {
        let device: ID3D12Device = unsafe { dyn_d3d12_create_device(adapter) }?;
        let queue: ID3D12CommandQueue = unsafe {
            device.CreateCommandQueue(&D3D12_COMMAND_QUEUE_DESC {
                Type: D3D12_COMMAND_LIST_TYPE_DIRECT,
                ..Default::default()
            })
        }.map_err(|e| format!("CreateCommandQueue: {e}"))?;
        let alloc: ID3D12CommandAllocator = unsafe { device.CreateCommandAllocator(D3D12_COMMAND_LIST_TYPE_DIRECT) }
            .map_err(|e| format!("CreateCommandAllocator(dummy): {e}"))?;
        let cmd_list: ID3D12GraphicsCommandList = unsafe {
            device.CreateCommandList(0, D3D12_COMMAND_LIST_TYPE_DIRECT, &alloc, None)
        }.map_err(|e| format!("CreateCommandList(dummy): {e}"))?;
        unsafe { let _ = cmd_list.Close(); }

        let sc_desc = DXGI_SWAP_CHAIN_DESC1 {
            Width: 128,
            Height: 128,
            Format: DXGI_FORMAT_R8G8B8A8_UNORM,
            SampleDesc: DXGI_SAMPLE_DESC { Count: 1, Quality: 0 },
            BufferUsage: DXGI_USAGE_RENDER_TARGET_OUTPUT,
            BufferCount: 2,
            SwapEffect: DXGI_SWAP_EFFECT_FLIP_DISCARD,
            ..Default::default()
        };
        let sc1: IDXGISwapChain1 = unsafe { factory.CreateSwapChainForHwnd(&queue, hwnd, &sc_desc, None, None) }
            .map_err(|e| format!("CreateSwapChainForHwnd: {e}"))?;
        let sc3: IDXGISwapChain3 = sc1.cast().map_err(|e| format!("cast IDXGISwapChain3: {e}"))?;

        // Extract exact COM vtable slot pointers using windows-rs generated vtable structs (zero magic offsets!)
        let dev_vtbl = unsafe { *(device.as_raw() as *const *mut ID3D12Device_Vtbl) };
        let q_vtbl = unsafe { *(queue.as_raw() as *const *mut ID3D12CommandQueue_Vtbl) };
        let cl_vtbl = unsafe { *(cmd_list.as_raw() as *const *mut ID3D12GraphicsCommandList_Vtbl) };
        let sc_vtbl = unsafe { *(sc3.as_raw() as *const *mut IDXGISwapChain3_Vtbl) };
        Ok(HookSlots {
            exec: unsafe { ptr::addr_of_mut!((*q_vtbl).ExecuteCommandLists) as *mut usize },
            pres: unsafe { ptr::addr_of_mut!((*sc_vtbl).base__.base__.base__.Present) as *mut usize },
            pres1: unsafe { ptr::addr_of_mut!((*sc_vtbl).base__.base__.Present1) as *mut usize },
            resize: unsafe { ptr::addr_of_mut!((*sc_vtbl).base__.base__.base__.ResizeBuffers) as *mut usize },
            resize1: unsafe { ptr::addr_of_mut!((*sc_vtbl).ResizeBuffers1) as *mut usize },
            create_dsv: unsafe { ptr::addr_of_mut!((*dev_vtbl).CreateDepthStencilView) as *mut usize },
            barrier: unsafe { ptr::addr_of_mut!((*cl_vtbl).ResourceBarrier) as *mut usize },
            om_set_rt: unsafe { ptr::addr_of_mut!((*cl_vtbl).OMSetRenderTargets) as *mut usize },
            clear_dsv: unsafe { ptr::addr_of_mut!((*cl_vtbl).ClearDepthStencilView) as *mut usize },
        })
    };

    let result = (|| -> Result<HookSlots, String> {
        let factory: IDXGIFactory4 = unsafe { dyn_create_dxgi_factory4() }?;
        let warp_err = match unsafe { factory.EnumWarpAdapter::<IDXGIAdapter1>() } {
            Ok(warp_adapter) => match probe_slots(&factory, &warp_adapter) {
                Ok(slots) => return Ok(slots),
                Err(e) => format!("WARP probe failed: {e}"),
            },
            Err(e) => format!("EnumWarpAdapter: {e}"),
        };
        let hw_adapter: IDXGIAdapter1 = unsafe { factory.EnumAdapters1(0) }
            .map_err(|e| format!("{warp_err}; EnumAdapters1(0): {e}"))?;
        probe_slots(&factory, &hw_adapter)
            .map_err(|e| format!("{warp_err}; HW fallback failed: {e}"))
    })();

    // Drop dummy window BEFORE patching vtables
    unsafe {
        let _ = DestroyWindow(hwnd);
        let _ = UnregisterClassW(PCWSTR(class_name.as_ptr()), None);
    }

    let s = result?;
    unsafe {
        patch_vtable_slot(s.create_dsv, hook_create_dsv as *const () as usize, &ORIG_CREATE_DSV)?;
        patch_vtable_slot(s.barrier, hook_resource_barrier as *const () as usize, &ORIG_RESOURCE_BARRIER)?;
        patch_vtable_slot(s.om_set_rt, hook_om_set_rt as *const () as usize, &ORIG_OM_SET_RT)?;
        patch_vtable_slot(s.clear_dsv, hook_clear_dsv as *const () as usize, &ORIG_CLEAR_DSV)?;
        patch_vtable_slot(s.exec, hook_execute_command_lists as *const () as usize, &ORIG_EXEC_CMD_LISTS)?;
        patch_vtable_slot(s.resize, hook_resize_buffers as *const () as usize, &ORIG_RESIZE)?;
        patch_vtable_slot(s.resize1, hook_resize_buffers1 as *const () as usize, &ORIG_RESIZE1)?;
        patch_vtable_slot(s.pres, hook_present as *const () as usize, &ORIG_PRESENT)?;
        patch_vtable_slot(s.pres1, hook_present1 as *const () as usize, &ORIG_PRESENT1)?;
    }
    Ok(2)
}

#[cfg(test)]
mod tests {
    use super::*;

    fn project(vp: &[[f32; 4]; 4], p: [f32; 3]) -> [f32; 4] {
        let mut o = [0.0f32; 4];
        for c in 0..4 {
            o[c] = p[0] * vp[0][c] + p[1] * vp[1][c] + p[2] * vp[2][c] + vp[3][c];
        }
        o
    }

    #[test]
    fn view_proj_matches_live_elden_ring_camera_capture() {
        // Exact live capture from Elden Ring 2.7.2.0 CSCamera::pers_cam_1 (2026-11-23 19:41)
        let r0 = [0.3353, 0.0, 0.9421];
        let r1 = [0.0, 1.0, 0.0];
        let r2 = [-0.9421, 0.0, 0.3353];
        let r3 = [8.5574, 3.2599, 1.2031];
        let player = [5.26, 1.8099, 2.3766];
        let vp = build_view_proj(r0, r1, r2, r3, 0.83776, 1.7778, 0.0501, 10000.0).unwrap();

        let clip = project(&vp, player);
        assert!((clip[3] - 3.50).abs() < 0.05, "w={}", clip[3]);
        let ndc_x = clip[0] / clip[3];
        let ndc_y = clip[1] / clip[3];
        let ndc_z = clip[2] / clip[3];
        assert!(ndc_x.abs() < 0.01, "player should project to center X, got {}", ndc_x);
        assert!(ndc_y < -0.5 && ndc_y > -1.0, "player feet should project below center, got {}", ndc_y);
        assert!(ndc_z > 0.0 && ndc_z < 1.0, "ndc_z={}", ndc_z);

        // Moving along +right increases NDC X; moving along +up increases NDC Y
        let right_pt = [player[0] + r0[0], player[1] + r0[1], player[2] + r0[2]];
        let up_pt = [player[0] + r1[0], player[1] + r1[1], player[2] + r1[2]];
        let cr = project(&vp, right_pt);
        let cu = project(&vp, up_pt);
        assert!(cr[0] / cr[3] > ndc_x + 0.1, "right must map to +X");
        assert!(cu[1] / cu[3] > ndc_y + 0.1, "up must map to +Y");
    }

    #[test]
    fn shaders_are_valid_nonempty_dxbc() {
        for bytes in [ARROW_VS_DXBC, FLAT_VS_DXBC, OVERLAY_PS_DXBC] {
            assert!(bytes.len() > 256);
            assert_eq!(&bytes[..4], b"DXBC");
        }
    }

    #[test]
    fn early_iat_defaults_to_post_boot_fallback_and_honors_opt_in_and_override() {
        // In a clean test process without Streamline / ERSS-FG / ReShade, probing must be safe and return false.
        assert!(!has_early_dx12_interposer());

        let prev_skipped_interposer = IAT_SKIPPED_INTERPOSER.load(Ordering::Relaxed);
        let prev_skipped_default = IAT_SKIPPED_DEFAULT.load(Ordering::Relaxed);
        let prev_patched = IAT_PATCHED.load(Ordering::Relaxed);
        let prev_mode = HOOK_MODE_CODE.load(Ordering::Relaxed);

        let reset_state = || {
            IAT_SKIPPED_INTERPOSER.store(false, Ordering::SeqCst);
            IAT_SKIPPED_DEFAULT.store(false, Ordering::SeqCst);
            IAT_PATCHED.store(false, Ordering::SeqCst);
            HOOK_MODE_CODE.store(0, Ordering::SeqCst);
        };

        let unique = format!(
            "wg_iat_policy_test_{}_{}",
            std::process::id(),
            std::time::SystemTime::now()
                .duration_since(std::time::UNIX_EPOCH)
                .map(|d| d.as_nanos())
                .unwrap_or(0)
        );
        let tmp_dir = std::env::temp_dir().join(unique);
        std::fs::create_dir_all(&tmp_dir).expect("create temp dir");

        // 1) Default (empty dir, no marker files): MUST NOT patch IAT in DllMain; defers to post_boot_fallback.
        reset_state();
        install_iat_early(&tmp_dir);
        assert!(
            !IAT_PATCHED.load(Ordering::Acquire),
            "default install_iat_early must NOT patch IAT without enable-iat-early.txt"
        );
        assert!(
            IAT_SKIPPED_DEFAULT.load(Ordering::Acquire),
            "default install_iat_early must record IAT_SKIPPED_DEFAULT"
        );
        assert!(
            !IAT_SKIPPED_INTERPOSER.load(Ordering::Acquire),
            "default skip must not set IAT_SKIPPED_INTERPOSER"
        );
        assert_eq!(telemetry().hook_mode, "iat_skipped_default");

        // 2) Both enable-iat-early.txt AND no-iat-early.txt: no-iat-early.txt MUST win (does not patch).
        std::fs::write(tmp_dir.join("enable-iat-early.txt"), b"1").expect("write enable-iat-early.txt");
        std::fs::write(tmp_dir.join("no-iat-early.txt"), b"1").expect("write no-iat-early.txt");
        reset_state();
        install_iat_early(&tmp_dir);
        assert!(
            IAT_SKIPPED_INTERPOSER.load(Ordering::Acquire),
            "no-iat-early.txt must override enable-iat-early.txt and set IAT_SKIPPED_INTERPOSER"
        );
        assert!(
            !IAT_SKIPPED_DEFAULT.load(Ordering::Acquire),
            "no-iat-early.txt path must not set IAT_SKIPPED_DEFAULT"
        );
        assert!(
            !IAT_PATCHED.load(Ordering::Acquire),
            "no-iat-early.txt must prevent early IAT patching even when enable-iat-early.txt exists"
        );
        assert_eq!(telemetry().hook_mode, "iat_skipped_interposer");

        // 3) Opt-in enable-iat-early.txt alone (no no-iat-early.txt, no interposer): opt-in path runs cleanly.
        std::fs::remove_file(tmp_dir.join("no-iat-early.txt")).expect("remove no-iat-early.txt");
        reset_state();
        install_iat_early(&tmp_dir);
        assert!(
            !IAT_SKIPPED_DEFAULT.load(Ordering::Acquire),
            "enable-iat-early.txt must bypass default skip"
        );
        assert!(
            !IAT_SKIPPED_INTERPOSER.load(Ordering::Acquire),
            "clean process with enable-iat-early.txt must not set IAT_SKIPPED_INTERPOSER"
        );
        assert!(
            IAT_PATCHED.load(Ordering::Acquire),
            "enable-iat-early.txt opt-in must arm early IAT patching on test binary"
        );
        assert_eq!(telemetry().hook_mode, "iat_armed");

        // 4) Once post_boot_fallback installs hooks (HOOK_MODE_CODE = 2), telemetry reports post_boot_fallback.
        HOOK_MODE_CODE.store(2, Ordering::SeqCst);
        assert_eq!(telemetry().hook_mode, "post_boot_fallback");

        let _ = std::fs::remove_dir_all(&tmp_dir);
        IAT_SKIPPED_INTERPOSER.store(prev_skipped_interposer, Ordering::SeqCst);
        IAT_SKIPPED_DEFAULT.store(prev_skipped_default, Ordering::SeqCst);
        IAT_PATCHED.store(prev_patched, Ordering::SeqCst);
        HOOK_MODE_CODE.store(prev_mode, Ordering::SeqCst);
    }

    #[test]
    fn warp_and_hardware_d3d12_vtables_match_with_non_null_adapter() {
        // Verify BUG-ERSS6-sl-reflex-crash-20261215 fix:
        // 1) dyn_d3d12_create_device succeeds with explicit WARP (0x1414) and HW adapters (never NULL pAdapter);
        // 2) WARP and HW devices share the exact same D3D12Core COM vtable slot addresses.
        let factory: IDXGIFactory4 = unsafe { CreateDXGIFactory1() }.expect("CreateDXGIFactory1");
        let warp: IDXGIAdapter1 = unsafe { factory.EnumWarpAdapter() }.expect("EnumWarpAdapter");
        let hw: IDXGIAdapter1 = unsafe { factory.EnumAdapters1(0) }.expect("EnumAdapters1(0)");
        let warp_desc = unsafe { warp.GetDesc1() }.expect("warp GetDesc1");
        assert_eq!(warp_desc.VendorId, 0x1414, "WARP adapter must be Microsoft 0x1414");

        // Ensure d3d12.dll is mapped in the test process before resolving dynamically.
        let mut _seed: Option<ID3D12Device> = None;
        let _ = unsafe { D3D12CreateDevice(&warp, D3D_FEATURE_LEVEL_11_0, &mut _seed) };
        drop(_seed);

        let warp_dev = unsafe { dyn_d3d12_create_device(&warp) }.expect("WARP dyn_d3d12_create_device");
        let hw_dev = unsafe { dyn_d3d12_create_device(&hw) }.expect("HW dyn_d3d12_create_device");

        let mk_objs = |dev: &ID3D12Device| {
            let q: ID3D12CommandQueue = unsafe {
                dev.CreateCommandQueue(&D3D12_COMMAND_QUEUE_DESC {
                    Type: D3D12_COMMAND_LIST_TYPE_DIRECT,
                    ..Default::default()
                })
            }.expect("CreateCommandQueue");
            let a: ID3D12CommandAllocator = unsafe {
                dev.CreateCommandAllocator(D3D12_COMMAND_LIST_TYPE_DIRECT)
            }.expect("CreateCommandAllocator");
            let cl: ID3D12GraphicsCommandList = unsafe {
                dev.CreateCommandList(0, D3D12_COMMAND_LIST_TYPE_DIRECT, &a, None)
            }.expect("CreateCommandList");
            unsafe { let _ = cl.Close(); }
            let dev_vtbl = unsafe { *(dev.as_raw() as *const *const ID3D12Device_Vtbl) } as usize;
            let q_vtbl = unsafe { *(q.as_raw() as *const *const ID3D12CommandQueue_Vtbl) } as usize;
            let cl_vtbl = unsafe { *(cl.as_raw() as *const *const ID3D12GraphicsCommandList_Vtbl) } as usize;
            (dev_vtbl, q_vtbl, cl_vtbl)
        };

        let warp_vtbls = mk_objs(&warp_dev);
        let hw_vtbls = mk_objs(&hw_dev);
        assert_eq!(warp_vtbls.0, hw_vtbls.0, "WARP and HW ID3D12Device vtables must match");
        assert_eq!(warp_vtbls.1, hw_vtbls.1, "WARP and HW ID3D12CommandQueue vtables must match");
        assert_eq!(warp_vtbls.2, hw_vtbls.2, "WARP and HW ID3D12GraphicsCommandList vtables must match");
    }

    #[test]
    fn live_game_dx12_aob_resolves_singletons_and_checked_reads() {
        // Synthetic .text buffer testing resolve_live_game_dx12_rvas + read_usize_checked
        let text_va = 0x1000usize;
        let mut buf = vec![0x90u8; 0x2000];
        // Place fn1 (get_gx_device) at off 0x100 (RVA 0x1100): lea rax, [rip + 0x0480_6fd9]; ret -> 0x048080e0
        let fn1_off = 0x100usize;
        let fn1_rva = text_va + fn1_off;
        let target_dev = 0x0480_80e0usize;
        let disp1 = (target_dev as i64 - (fn1_rva as i64 + 7)) as i32;
        buf[fn1_off..fn1_off + 3].copy_from_slice(&[0x48, 0x8d, 0x05]);
        buf[fn1_off + 3..fn1_off + 7].copy_from_slice(&disp1.to_le_bytes());
        buf[fn1_off + 7] = 0xc3;

        // Place fn2 (get_gx_direct_queue) at off 0x120 (RVA 0x1120) -> 0x04808340
        let fn2_off = 0x120usize;
        let fn2_rva = text_va + fn2_off;
        let target_dq = 0x0480_8340usize;
        let disp2 = (target_dq as i64 - (fn2_rva as i64 + 7)) as i32;
        buf[fn2_off..fn2_off + 3].copy_from_slice(&[0x48, 0x8d, 0x05]);
        buf[fn2_off + 3..fn2_off + 7].copy_from_slice(&disp2.to_le_bytes());
        buf[fn2_off + 7] = 0xc3;

        // Place Present wrapper prologue call pair at off 0x500 (RVA 0x1500)
        let pair_off = 0x500usize;
        let c1_rva = text_va + pair_off;
        let c2_rva = c1_rva + 8;
        buf[pair_off] = 0xe8;
        buf[pair_off + 1..pair_off + 5].copy_from_slice(&((fn1_rva as i64 - (c1_rva as i64 + 5)) as i32).to_le_bytes());
        buf[pair_off + 5..pair_off + 9].copy_from_slice(&[0x4c, 0x8b, 0xf8, 0xe8]);
        buf[pair_off + 9..pair_off + 13].copy_from_slice(&((fn2_rva as i64 - (c2_rva as i64 + 5)) as i32).to_le_bytes());

        // Place Present call site at off 0x620
        const PAT_PRESENT: &[u8] = &[
            0x48, 0x8b, 0x0b, 0x45, 0x33, 0xc0, 0x41, 0x8b, 0xd4, 0x48, 0x8b, 0x01, 0xff, 0x50, 0x40,
        ];
        buf[0x620..0x620 + PAT_PRESENT.len()].copy_from_slice(PAT_PRESENT);

        // Place Frame14 render_root load at off 0x900 (RVA 0x1900) -> 0x047f6400
        let mov_off = 0x900usize;
        let mov_rva = text_va + mov_off;
        let target_root = 0x047f_6400usize;
        let disp_r = (target_root as i64 - (mov_rva as i64 + 7)) as i32;
        buf[mov_off..mov_off + 3].copy_from_slice(&[0x48, 0x8b, 0x1d]);
        buf[mov_off + 3..mov_off + 7].copy_from_slice(&disp_r.to_le_bytes());
        buf[mov_off + 7..mov_off + 16].copy_from_slice(&[0x8b, 0x97, 0xdc, 0x00, 0x00, 0x00, 0x48, 0x8b, 0xcb]);

        let (dev_rva, dq_rva, root_rva) = resolve_live_game_dx12_rvas(&buf, text_va).expect("resolve live RVAs");
        assert_eq!(dev_rva, target_dev);
        assert_eq!(dq_rva, target_dq);
        assert_eq!(root_rva, target_root);

        // Verify read_usize_checked works on valid stack memory and rejects bad addresses
        let val: usize = 0x1234_5678_9abc_def0;
        let ptr_val = (&val as *const usize) as usize;
        assert_eq!(read_usize_checked(ptr_val).expect("valid stack read"), val);
        assert!(read_usize_checked(0).is_err());
        assert!(read_usize_checked(0x1000).is_err());
        assert!(read_usize_checked(ptr_val + 1).is_err());
    }

    #[test]
    fn real_gpu_dx12_pipeline_draw_instanced_and_resize_smoke() {
        // Real hardware DX12 smoke test: creates an offscreen swapchain on the host GPU,
        // compiles all 4 PSOs with our DXBC shaders, submits 256 instanced arrows + flat + top + lines
        // in 4 DrawInstanced calls, waits on the GPU fence, drops state, and verifies ResizeBuffers succeeds.
        let class_name: Vec<u16> = "EldenGuideDx12SmokeTestWnd\0".encode_utf16().collect();
        let wc = WNDCLASSW {
            lpfnWndProc: Some(dummy_wnd_proc),
            hInstance: HINSTANCE::default(),
            lpszClassName: PCWSTR(class_name.as_ptr()),
            ..Default::default()
        };
        unsafe { RegisterClassW(&wc); }
        let hwnd = unsafe {
            CreateWindowExW(
                Default::default(), PCWSTR(class_name.as_ptr()), PCWSTR::null(),
                WS_OVERLAPPEDWINDOW, 0, 0, 640, 360, None, None, None, None,
            )
        }.expect("CreateWindowExW");

        let factory: IDXGIFactory4 = unsafe { CreateDXGIFactory1() }.expect("CreateDXGIFactory1");
        let mut dev_opt: Option<ID3D12Device> = None;
        unsafe { D3D12CreateDevice(None, D3D_FEATURE_LEVEL_11_0, &mut dev_opt) }.expect("D3D12CreateDevice");
        let device = dev_opt.unwrap();
        let queue: ID3D12CommandQueue = unsafe {
            device.CreateCommandQueue(&D3D12_COMMAND_QUEUE_DESC {
                Type: D3D12_COMMAND_LIST_TYPE_DIRECT,
                ..Default::default()
            })
        }.expect("CreateCommandQueue");

        for fmt in [DXGI_FORMAT_R8G8B8A8_UNORM, DXGI_FORMAT_R10G10B10A2_UNORM, DXGI_FORMAT_R16G16B16A16_FLOAT] {
            let sc_desc = DXGI_SWAP_CHAIN_DESC1 {
                Width: 640,
                Height: 360,
                Format: fmt,
                SampleDesc: DXGI_SAMPLE_DESC { Count: 1, Quality: 0 },
                BufferUsage: DXGI_USAGE_RENDER_TARGET_OUTPUT,
                BufferCount: 2,
                SwapEffect: DXGI_SWAP_EFFECT_FLIP_DISCARD,
                ..Default::default()
            };
            let sc1: IDXGISwapChain1 = unsafe { factory.CreateSwapChainForHwnd(&queue, hwnd, &sc_desc, None, None) }
                .expect("CreateSwapChainForHwnd");
            let sc3: IDXGISwapChain3 = sc1.cast().expect("cast IDXGISwapChain3");

            let mut state = init_dx12_state(&sc3, sc3.as_raw() as usize)
                .unwrap_or_else(|e| panic!("init_dx12_state({fmt:?}): {e}"));

            // Submit 256 instanced arrows + flat tris + top tris + lines on backbuffer 0
            let bb_idx = unsafe { sc3.GetCurrentBackBufferIndex() } as usize;
            let slot = &mut state.slots[bb_idx];
            unsafe {
                slot.cmd_alloc.Reset().expect("cmd_alloc.Reset");
                state.cmd_list.Reset(&slot.cmd_alloc, None).expect("cmd_list.Reset");
                let vp = build_view_proj([1., 0., 0.], [0., 1., 0.], [0., 0., 1.], [0., 2., -5.], 0.84, 16.0 / 9.0, 0.05, 10000.0).unwrap();
                let cb = FrameCB {
                    view_proj: vp,
                    cam_pos_mode: [0., 2., -5., state.color_mode as f32],
                    fade_params: [40., 200., 0.30, 220.],
                    depth_params: [0.05, 10000.0, 0.22, 0.0],
                    depth_dim: [640.0, 360.0, 640.0, 360.0],
                    anim_params: [1.25, 1.0, 0.0, 0.0],
                };
                ptr::copy_nonoverlapping(&cb as *const FrameCB as *const u8, slot.cb_ptr, size_of::<FrameCB>());

                let arrows: Vec<ArrowInstance> = (0..256).map(|i| ArrowInstance {
                    pos_scale: [0.0, 0.5, i as f32 * 0.5, 0.4125],
                    dir_pad: [0.0, 0.0, 1.0, 0.0],
                    color: [0.22, 0.90, 0.92, 0.86],
                }).collect();
                ptr::copy_nonoverlapping(arrows.as_ptr() as *const u8, slot.inst_ptr, arrows.len() * size_of::<ArrowInstance>());

                let to_rt = D3D12_RESOURCE_BARRIER {
                    Type: D3D12_RESOURCE_BARRIER_TYPE_TRANSITION,
                    Flags: D3D12_RESOURCE_BARRIER_FLAG_NONE,
                    Anonymous: D3D12_RESOURCE_BARRIER_0 {
                        Transition: std::mem::ManuallyDrop::new(D3D12_RESOURCE_TRANSITION_BARRIER {
                            pResource: std::mem::transmute_copy(&slot.backbuffer),
                            Subresource: D3D12_RESOURCE_BARRIER_ALL_SUBRESOURCES,
                            StateBefore: D3D12_RESOURCE_STATE_PRESENT,
                            StateAfter: D3D12_RESOURCE_STATE_RENDER_TARGET,
                        }),
                    },
                };
                state.cmd_list.ResourceBarrier(&[to_rt]);
                let vport = D3D12_VIEWPORT { TopLeftX: 0.0, TopLeftY: 0.0, Width: 640.0, Height: 360.0, MinDepth: 0.0, MaxDepth: 1.0 };
                let scissor = RECT { left: 0, top: 0, right: 640, bottom: 360 };
                state.cmd_list.RSSetViewports(&[vport]);
                state.cmd_list.RSSetScissorRects(&[scissor]);
                state.cmd_list.ClearDepthStencilView(state.dsv_handle, D3D12_CLEAR_FLAG_DEPTH, 1.0, 0, None);
                state.cmd_list.OMSetRenderTargets(1, Some(&slot.rtv), false, Some(&state.dsv_handle));
                state.cmd_list.SetGraphicsRootSignature(&state.root_sig);
                state.cmd_list.SetDescriptorHeaps(&[Some(state.srv_heap.clone())]);
                state.cmd_list.SetGraphicsRootConstantBufferView(0, slot.cb_buf.GetGPUVirtualAddress());
                state.cmd_list.SetGraphicsRootDescriptorTable(1, state.srv_gpu_start);
                let inst_view = D3D12_VERTEX_BUFFER_VIEW {
                    BufferLocation: slot.inst_buf.GetGPUVirtualAddress(),
                    SizeInBytes: (arrows.len() * size_of::<ArrowInstance>()) as u32,
                    StrideInBytes: size_of::<ArrowInstance>() as u32,
                };
                state.cmd_list.SetPipelineState(&state.arrow_pso);
                state.cmd_list.IASetPrimitiveTopology(D3D_PRIMITIVE_TOPOLOGY_TRIANGLELIST);
                state.cmd_list.IASetVertexBuffers(0, Some(&[state.arrow_vb_view, inst_view]));
                state.cmd_list.DrawInstanced(UNIT_ARROW_VERTS.len() as u32, arrows.len() as u32, 0, 0);
                let to_pres = D3D12_RESOURCE_BARRIER {
                    Type: D3D12_RESOURCE_BARRIER_TYPE_TRANSITION,
                    Flags: D3D12_RESOURCE_BARRIER_FLAG_NONE,
                    Anonymous: D3D12_RESOURCE_BARRIER_0 {
                        Transition: std::mem::ManuallyDrop::new(D3D12_RESOURCE_TRANSITION_BARRIER {
                            pResource: std::mem::transmute_copy(&slot.backbuffer),
                            Subresource: D3D12_RESOURCE_BARRIER_ALL_SUBRESOURCES,
                            StateBefore: D3D12_RESOURCE_STATE_RENDER_TARGET,
                            StateAfter: D3D12_RESOURCE_STATE_PRESENT,
                        }),
                    },
                };
                state.cmd_list.ResourceBarrier(&[to_pres]);
                state.cmd_list.Close().expect("cmd_list.Close");
                let cmd_base: ID3D12CommandList = state.cmd_list.cast().unwrap();
                queue.ExecuteCommandLists(&[Some(cmd_base)]);
                state.fence_counter += 1;
                queue.Signal(&state.fence, state.fence_counter).expect("queue.Signal");
                state.wait_idle();
                assert_eq!(device.GetDeviceRemovedReason(), Ok(()), "GPU device removed on format {fmt:?}");
            }

            // Dropping state must release 100% of backbuffer COM refs so ResizeBuffers succeeds!
            drop(state);
            unsafe {
                sc3.ResizeBuffers(2, 800, 450, fmt, DXGI_SWAP_CHAIN_FLAG(0))
                    .unwrap_or_else(|e| panic!("ResizeBuffers after drop failed on {fmt:?}: {e}"));
            }
        }

        unsafe {
            let _ = DestroyWindow(hwnd);
            let _ = UnregisterClassW(PCWSTR(class_name.as_ptr()), None);
        }
    }

    #[test]
    fn depth_probe_records_dsv_clear_om_and_barrier_on_real_d3d12_resource() {
        let mut dev_opt: Option<ID3D12Device> = None;
        unsafe { D3D12CreateDevice(None, D3D_FEATURE_LEVEL_11_0, &mut dev_opt) }.expect("D3D12CreateDevice");
        let device = dev_opt.unwrap();

        let heap = D3D12_HEAP_PROPERTIES { Type: D3D12_HEAP_TYPE_DEFAULT, ..Default::default() };
        let desc = D3D12_RESOURCE_DESC {
            Dimension: D3D12_RESOURCE_DIMENSION_TEXTURE2D,
            Width: 2560,
            Height: 1440,
            DepthOrArraySize: 1,
            MipLevels: 1,
            Format: DXGI_FORMAT_R32_TYPELESS,
            SampleDesc: DXGI_SAMPLE_DESC { Count: 1, Quality: 0 },
            Flags: D3D12_RESOURCE_FLAG_ALLOW_DEPTH_STENCIL,
            ..Default::default()
        };
        let clear = D3D12_CLEAR_VALUE {
            Format: DXGI_FORMAT_D32_FLOAT,
            Anonymous: D3D12_CLEAR_VALUE_0 { DepthStencil: D3D12_DEPTH_STENCIL_VALUE { Depth: 0.0, Stencil: 0 } },
        };
        let mut tex_opt: Option<ID3D12Resource> = None;
        unsafe {
            device.CreateCommittedResource(
                &heap, D3D12_HEAP_FLAG_NONE, &desc, D3D12_RESOURCE_STATE_DEPTH_WRITE, Some(&clear), &mut tex_opt,
            )
        }.expect("CreateCommittedResource(depth)");
        let tex = tex_opt.unwrap();

        let dsv_desc = D3D12_DEPTH_STENCIL_VIEW_DESC {
            Format: DXGI_FORMAT_D32_FLOAT,
            ViewDimension: D3D12_DSV_DIMENSION_TEXTURE2D,
            ..Default::default()
        };
        let fake_handle = D3D12_CPU_DESCRIPTOR_HANDLE { ptr: 0xDEAD_BEEF_0000_1234 };
        probe_record_dsv(tex.as_raw(), &dsv_desc, fake_handle);
        probe_record_clear_dsv(fake_handle.ptr, 0.0);
        probe_record_om_dsv(fake_handle.ptr);
        probe_record_om_dsv(fake_handle.ptr);
        let barrier = D3D12_RESOURCE_BARRIER {
            Type: D3D12_RESOURCE_BARRIER_TYPE_TRANSITION,
            Flags: D3D12_RESOURCE_BARRIER_FLAG_NONE,
            Anonymous: D3D12_RESOURCE_BARRIER_0 {
                Transition: std::mem::ManuallyDrop::new(D3D12_RESOURCE_TRANSITION_BARRIER {
                    pResource: unsafe { std::mem::transmute_copy(&tex) },
                    Subresource: D3D12_RESOURCE_BARRIER_ALL_SUBRESOURCES,
                    StateBefore: D3D12_RESOURCE_STATE_DEPTH_WRITE,
                    StateAfter: D3D12_RESOURCE_STATE_PIXEL_SHADER_RESOURCE,
                }),
            },
        };
        probe_record_barriers(1, &barrier);

        let (tracked, entries) = snapshot_depth_probe(2560, 1440);
        assert!(tracked >= 1);
        let hit = entries.iter().find(|e| e.width == 2560 && e.height == 1440 && e.tex_format == DXGI_FORMAT_R32_TYPELESS.0 as u32)
            .expect("depth probe entry missing");
        assert_eq!(hit.dsv_format, DXGI_FORMAT_D32_FLOAT.0 as u32);
        assert!(!hit.deny_srv);
        assert!(hit.matches_backbuffer);
        assert_eq!(hit.om_binds, 2);
        assert_eq!(hit.clears, 1);
        assert_eq!(hit.last_clear_depth, 0.0);
        assert_eq!(hit.barrier_hits, 1);
        assert_eq!(hit.last_barrier_before, D3D12_RESOURCE_STATE_DEPTH_WRITE.0);
        assert_eq!(hit.last_barrier_after, D3D12_RESOURCE_STATE_PIXEL_SHADER_RESOURCE.0);
    }

    #[test]
    fn route_b_vtable_chain_and_pe_iat_smoke_on_real_gpu() {
        // 1) Verify PE64 IAT walker handles our own test exe cleanly and idempotently.
        let hmod = unsafe { GetModuleHandleW(PCWSTR::null()) }.expect("GetModuleHandleW(null)");
        let n1 = unsafe { patch_module_iat(hmod.0 as *const u8) };
        let n2 = unsafe { patch_module_iat(hmod.0 as *const u8) };
        assert_eq!(n1, n2, "patch_module_iat must be idempotent");

        // 2) Verify full Route B vtable cascade:
        //    device -> CreateCommandQueue / CreateCommandList / CreateDepthStencilView
        //    factory -> CreateSwapChainForHwnd -> Present / ResizeBuffers
        //    cmd_list -> ClearDepthStencilView / OMSetRenderTargets / ResourceBarrier
        let class_name: Vec<u16> = "EldenGuideRouteBSmokeWnd\0".encode_utf16().collect();
        let wc = WNDCLASSW {
            lpfnWndProc: Some(dummy_wnd_proc),
            hInstance: HINSTANCE::default(),
            lpszClassName: PCWSTR(class_name.as_ptr()),
            ..Default::default()
        };
        unsafe { RegisterClassW(&wc); }
        let hwnd = unsafe {
            CreateWindowExW(
                Default::default(), PCWSTR(class_name.as_ptr()), PCWSTR::null(),
                WS_OVERLAPPEDWINDOW, 0, 0, 1280, 720, None, None, None, None,
            )
        }.expect("CreateWindowExW");

        let factory: IDXGIFactory4 = unsafe { CreateDXGIFactory1() }.expect("CreateDXGIFactory1");
        hook_factory_vtable(factory.as_raw());
        let mut dev_opt: Option<ID3D12Device> = None;
        unsafe { D3D12CreateDevice(None, D3D_FEATURE_LEVEL_11_0, &mut dev_opt) }.expect("D3D12CreateDevice");
        let device = dev_opt.unwrap();
        hook_device_vtable(&device);

        // Creating queue + cmd_list + swapchain through hooked vtables must cascade automatically without recursion!
        let queue: ID3D12CommandQueue = unsafe {
            device.CreateCommandQueue(&D3D12_COMMAND_QUEUE_DESC {
                Type: D3D12_COMMAND_LIST_TYPE_DIRECT,
                ..Default::default()
            })
        }.expect("hooked CreateCommandQueue");
        let alloc: ID3D12CommandAllocator = unsafe { device.CreateCommandAllocator(D3D12_COMMAND_LIST_TYPE_DIRECT) }.unwrap();
        let cmd_list: ID3D12GraphicsCommandList = unsafe {
            device.CreateCommandList(0, D3D12_COMMAND_LIST_TYPE_DIRECT, &alloc, None)
        }.expect("hooked CreateCommandList");
        let sc_desc = DXGI_SWAP_CHAIN_DESC1 {
            Width: 1280, Height: 720, Format: DXGI_FORMAT_R8G8B8A8_UNORM,
            SampleDesc: DXGI_SAMPLE_DESC { Count: 1, Quality: 0 },
            BufferUsage: DXGI_USAGE_RENDER_TARGET_OUTPUT, BufferCount: 2,
            SwapEffect: DXGI_SWAP_EFFECT_FLIP_DISCARD, ..Default::default()
        };
        let _sc: IDXGISwapChain1 = unsafe { factory.CreateSwapChainForHwnd(&queue, hwnd, &sc_desc, None, None) }
            .expect("hooked CreateSwapChainForHwnd");
        assert!(HOOKS_INSTALLED.load(Ordering::Acquire), "Route B CreateSwapChainForHwnd must mark HOOKS_INSTALLED");
        assert_eq!(HOOK_MODE_CODE.load(Ordering::Acquire), 1, "Route B must record iat_early mode");

        // Create a real 1280x720 depth texture & DSV through the LIVE hooked CreateDepthStencilView!
        let dsv_heap: ID3D12DescriptorHeap = unsafe {
            device.CreateDescriptorHeap(&D3D12_DESCRIPTOR_HEAP_DESC {
                Type: D3D12_DESCRIPTOR_HEAP_TYPE_DSV, NumDescriptors: 1,
                Flags: D3D12_DESCRIPTOR_HEAP_FLAG_NONE, NodeMask: 0,
            })
        }.unwrap();
        let dsv_handle = unsafe { dsv_heap.GetCPUDescriptorHandleForHeapStart() };
        let heap = D3D12_HEAP_PROPERTIES { Type: D3D12_HEAP_TYPE_DEFAULT, ..Default::default() };
        let desc = D3D12_RESOURCE_DESC {
            Dimension: D3D12_RESOURCE_DIMENSION_TEXTURE2D, Width: 1280, Height: 720,
            DepthOrArraySize: 1, MipLevels: 1, Format: DXGI_FORMAT_R32_TYPELESS,
            SampleDesc: DXGI_SAMPLE_DESC { Count: 1, Quality: 0 },
            Flags: D3D12_RESOURCE_FLAG_ALLOW_DEPTH_STENCIL, ..Default::default()
        };
        let clear = D3D12_CLEAR_VALUE {
            Format: DXGI_FORMAT_D32_FLOAT,
            Anonymous: D3D12_CLEAR_VALUE_0 { DepthStencil: D3D12_DEPTH_STENCIL_VALUE { Depth: 0.0, Stencil: 0 } },
        };
        let mut tex_opt: Option<ID3D12Resource> = None;
        unsafe { device.CreateCommittedResource(&heap, D3D12_HEAP_FLAG_NONE, &desc, D3D12_RESOURCE_STATE_DEPTH_WRITE, Some(&clear), &mut tex_opt) }.unwrap();
        let tex = tex_opt.unwrap();
        let dsv_desc = D3D12_DEPTH_STENCIL_VIEW_DESC { Format: DXGI_FORMAT_D32_FLOAT, ViewDimension: D3D12_DSV_DIMENSION_TEXTURE2D, ..Default::default() };
        unsafe {
            device.CreateDepthStencilView(&tex, Some(&dsv_desc), dsv_handle);
            cmd_list.ClearDepthStencilView(dsv_handle, D3D12_CLEAR_FLAG_DEPTH, 0.0, 0, None);
            cmd_list.OMSetRenderTargets(0, None, false, Some(&dsv_handle));
            let b = D3D12_RESOURCE_BARRIER {
                Type: D3D12_RESOURCE_BARRIER_TYPE_TRANSITION, Flags: D3D12_RESOURCE_BARRIER_FLAG_NONE,
                Anonymous: D3D12_RESOURCE_BARRIER_0 {
                    Transition: std::mem::ManuallyDrop::new(D3D12_RESOURCE_TRANSITION_BARRIER {
                        pResource: std::mem::transmute_copy(&tex),
                        Subresource: D3D12_RESOURCE_BARRIER_ALL_SUBRESOURCES,
                        StateBefore: D3D12_RESOURCE_STATE_DEPTH_WRITE,
                        StateAfter: D3D12_RESOURCE_STATE_PIXEL_SHADER_RESOURCE,
                    }),
                },
            };
            cmd_list.ResourceBarrier(&[b]);
            let _ = cmd_list.Close();
        }
        let (_, entries) = snapshot_depth_probe(1280, 720);
        let hit = entries.iter().find(|e| e.width == 1280 && e.height == 720)
            .expect("Route B live hooked CreateDepthStencilView did not capture 1280x720 depth texture");
        assert!(hit.matches_backbuffer);
        assert!(hit.clears >= 1 && hit.last_clear_depth == 0.0);
        assert!(hit.om_binds >= 1);
        assert!(hit.barrier_hits >= 1 && hit.last_barrier_after == D3D12_RESOURCE_STATE_PIXEL_SHADER_RESOURCE.0);

        unsafe {
            let _ = DestroyWindow(hwnd);
            let _ = UnregisterClassW(PCWSTR(class_name.as_ptr()), None);
        }
    }

    #[test]
    fn step2_depth_mode_parser_and_srv_format_mapping() {
        assert_eq!(parse_depth_mode("soft"), DepthMode::Soft);
        assert_eq!(parse_depth_mode("HARD\n"), DepthMode::Hard);
        assert_eq!(parse_depth_mode("off"), DepthMode::Off);
        assert_eq!(parse_depth_mode("0"), DepthMode::Off);
        assert_eq!(parse_depth_mode("unknown"), DepthMode::Soft);
        assert_eq!(DepthMode::Soft.occ_alphas(), (0.22, 0.55));
        assert_eq!(DepthMode::Hard.occ_alphas(), (0.0, 0.0));
        assert_eq!(depth_srv_format(DXGI_FORMAT_R32G8X24_TYPELESS.0 as u32), Some(DXGI_FORMAT_R32_FLOAT_X8X24_TYPELESS));
        assert_eq!(depth_srv_format(DXGI_FORMAT_R32_TYPELESS.0 as u32), Some(DXGI_FORMAT_R32_FLOAT));
        assert_eq!(depth_srv_format(DXGI_FORMAT_R24G8_TYPELESS.0 as u32), Some(DXGI_FORMAT_R24_UNORM_X8_TYPELESS));
        assert_eq!(depth_srv_format(DXGI_FORMAT_R8G8B8A8_UNORM.0 as u32), None);
    }

    #[test]
    fn step2_real_gpu_r32g8x24_depth_srv_and_pipeline_smoke() {
        clear_depth_probe();
        let class_name: Vec<u16> = "EldenGuideDepthSrvSmokeWnd\0".encode_utf16().collect();
        let wc = WNDCLASSW {
            lpfnWndProc: Some(dummy_wnd_proc),
            hInstance: HINSTANCE::default(),
            lpszClassName: PCWSTR(class_name.as_ptr()),
            ..Default::default()
        };
        unsafe { RegisterClassW(&wc); }
        let hwnd = unsafe {
            CreateWindowExW(
                Default::default(), PCWSTR(class_name.as_ptr()), PCWSTR::null(),
                WS_OVERLAPPEDWINDOW, 0, 0, 640, 360, None, None, None, None,
            )
        }.expect("CreateWindowExW");

        let factory: IDXGIFactory4 = unsafe { CreateDXGIFactory1() }.expect("CreateDXGIFactory1");
        let mut dev_opt: Option<ID3D12Device> = None;
        unsafe { D3D12CreateDevice(None, D3D_FEATURE_LEVEL_11_0, &mut dev_opt) }.expect("D3D12CreateDevice");
        let device = dev_opt.unwrap();
        let queue: ID3D12CommandQueue = unsafe {
            device.CreateCommandQueue(&D3D12_COMMAND_QUEUE_DESC {
                Type: D3D12_COMMAND_LIST_TYPE_DIRECT, ..Default::default()
            })
        }.unwrap();
        let sc_desc = DXGI_SWAP_CHAIN_DESC1 {
            Width: 640, Height: 360, Format: DXGI_FORMAT_R10G10B10A2_UNORM,
            SampleDesc: DXGI_SAMPLE_DESC { Count: 1, Quality: 0 },
            BufferUsage: DXGI_USAGE_RENDER_TARGET_OUTPUT, BufferCount: 2,
            SwapEffect: DXGI_SWAP_EFFECT_FLIP_DISCARD, ..Default::default()
        };
        let sc1: IDXGISwapChain1 = unsafe { factory.CreateSwapChainForHwnd(&queue, hwnd, &sc_desc, None, None) }.unwrap();
        let sc3: IDXGISwapChain3 = sc1.cast().unwrap();

        // Build real Dx12State with new 2-param Root Signature + SRV heap + 512B CB + compiled Step-2 DXBCs
        let mut state = init_dx12_state(&sc3, sc3.as_raw() as usize).expect("init_dx12_state(step2)");
        assert_eq!(state.color_mode, 1);

        // Create Elden Ring-identical R32G8X24_TYPELESS (19) depth texture + D32_FLOAT_S8X24_UINT (20) DSV
        let heap = D3D12_HEAP_PROPERTIES { Type: D3D12_HEAP_TYPE_DEFAULT, ..Default::default() };
        let desc = D3D12_RESOURCE_DESC {
            Dimension: D3D12_RESOURCE_DIMENSION_TEXTURE2D, Width: 640, Height: 360,
            DepthOrArraySize: 1, MipLevels: 1, Format: DXGI_FORMAT_R32G8X24_TYPELESS,
            SampleDesc: DXGI_SAMPLE_DESC { Count: 1, Quality: 0 },
            Flags: D3D12_RESOURCE_FLAG_ALLOW_DEPTH_STENCIL, ..Default::default()
        };
        let clear = D3D12_CLEAR_VALUE {
            Format: DXGI_FORMAT_D32_FLOAT_S8X24_UINT,
            Anonymous: D3D12_CLEAR_VALUE_0 { DepthStencil: D3D12_DEPTH_STENCIL_VALUE { Depth: 0.0, Stencil: 0 } },
        };
        let mut tex_opt: Option<ID3D12Resource> = None;
        unsafe {
            device.CreateCommittedResource(&heap, D3D12_HEAP_FLAG_NONE, &desc, D3D12_RESOURCE_STATE_NON_PIXEL_SHADER_RESOURCE | D3D12_RESOURCE_STATE_PIXEL_SHADER_RESOURCE, Some(&clear), &mut tex_opt)
        }.expect("CreateCommittedResource(R32G8X24_TYPELESS)");
        let tex = tex_opt.unwrap();

        let dsv_desc = D3D12_DEPTH_STENCIL_VIEW_DESC {
            Format: DXGI_FORMAT_D32_FLOAT_S8X24_UINT,
            ViewDimension: D3D12_DSV_DIMENSION_TEXTURE2D,
            ..Default::default()
        };
        let fake_dsv = D3D12_CPU_DESCRIPTOR_HANDLE { ptr: 0xABCD_0001 };
        let cur_epoch = FRAME_EPOCH.load(Ordering::Acquire);
        probe_record_dsv(tex.as_raw(), &dsv_desc, fake_dsv);
        probe_record_clear_dsv(fake_dsv.ptr, 0.0);
        probe_record_om_dsv(fake_dsv.ptr);
        let b = D3D12_RESOURCE_BARRIER {
            Type: D3D12_RESOURCE_BARRIER_TYPE_TRANSITION, Flags: D3D12_RESOURCE_BARRIER_FLAG_NONE,
            Anonymous: D3D12_RESOURCE_BARRIER_0 {
                Transition: std::mem::ManuallyDrop::new(D3D12_RESOURCE_TRANSITION_BARRIER {
                    pResource: unsafe { std::mem::transmute_copy(&tex) },
                    Subresource: D3D12_RESOURCE_BARRIER_ALL_SUBRESOURCES,
                    StateBefore: D3D12_RESOURCE_STATE_DEPTH_WRITE,
                    StateAfter: D3D12_RESOURCE_STATE_NON_PIXEL_SHADER_RESOURCE | D3D12_RESOURCE_STATE_PIXEL_SHADER_RESOURCE,
                }),
            },
        };
        probe_record_barriers(1, &b);

        let pick = pick_active_depth_buffer(640, 360, cur_epoch).expect("pick_active_depth_buffer must find active R32G8X24");
        assert_eq!(pick.res_ptr, tex.as_raw() as usize);
        assert_eq!(pick.srv_format, DXGI_FORMAT_R32_FLOAT_X8X24_TYPELESS);
        // Must NOT pick stale epoch
        assert!(pick_active_depth_buffer(640, 360, cur_epoch + 1).is_none());

        // Bind SRV (twice to test cache hit!) and execute a full GPU draw with arrows + flat_top_tris
        let h1 = state.resolve_depth_srv(&device, pick).expect("resolve_depth_srv first");
        let h2 = state.resolve_depth_srv(&device, pick).expect("resolve_depth_srv cached");
        assert_eq!(h1.ptr, h2.ptr, "SRV ring cache must return identical GPU descriptor handle on hit");

        let vp = build_view_proj([1., 0., 0.], [0., 1., 0.], [0., 0., 1.], [0., 0., 0.], 1.0, 640.0 / 360.0, 0.1, 10000.0).unwrap();
        let cb = FrameCB {
            view_proj: vp,
            cam_pos_mode: [0.0, 0.0, 0.0, 1.0],
            fade_params: [40.0, 200.0, 0.30, 220.0],
            depth_params: [0.1, 10000.0, 0.22, 1.0],
            depth_dim: [640.0, 360.0, 640.0, 360.0],
            anim_params: [2.5, 1.0, 0.0, 0.0],
        };
        let slot = &mut state.slots[0];
        unsafe {
            ptr::copy_nonoverlapping(&cb as *const FrameCB as *const u8, slot.cb_ptr, size_of::<FrameCB>());
            let inst = ArrowInstance { pos_scale: [0.0, 0.0, 5.0, 0.5], dir_pad: [0.0, 0.0, 1.0, 0.0], color: [0.2, 0.9, 1.0, 1.0] };
            ptr::copy_nonoverlapping(&inst as *const ArrowInstance as *const u8, slot.inst_ptr, size_of::<ArrowInstance>());
            let grace_sample = [
                // Camera-facing spline veil triangle + crisp spark + warm ember + starry_grace (kind=4,5,6) to exercise all VS/PS branches on real GPU
                GraceVertex { pos: [0.0, 0.8, 4.0], uv: [0.0, -1.0, 1.0, 0.0], color: [1.0, 0.87, 0.52, 0.95], vel: [0.0, 0.0, 1.0, 0.42] },
                GraceVertex { pos: [0.0, 0.8, 4.0], uv: [0.0,  1.0, 1.0, 0.0], color: [1.0, 0.87, 0.52, 0.95], vel: [0.0, 0.0, 1.0, 0.42] },
                GraceVertex { pos: [0.0, 0.8, 8.0], uv: [4.0,  1.0, 1.0, 0.0], color: [1.0, 0.87, 0.52, 0.95], vel: [0.0, 0.0, 1.0, 0.42] },
                GraceVertex { pos: [0.0, 1.0, 6.0], uv: [-1.0, -1.0, 3.0, 1.0], color: [1.0, 0.90, 0.58, 0.032], vel: [0.0, 0.0, 2.5, 0.45] },
                GraceVertex { pos: [0.0, 1.0, 6.0], uv: [ 1.0, -1.0, 3.0, 1.0], color: [1.0, 0.90, 0.58, 0.032], vel: [0.0, 0.0, 2.5, 0.45] },
                GraceVertex { pos: [0.0, 1.0, 6.0], uv: [ 1.0,  1.0, 3.0, 1.0], color: [1.0, 0.90, 0.58, 0.032], vel: [0.0, 0.0, 2.5, 0.45] },
                GraceVertex { pos: [0.0, 1.1, 7.0], uv: [-1.0, -1.0, 5.0, 2.0], color: [1.0, 0.86, 0.48, 0.045], vel: [0.0, 0.0, 1.4, 0.65] },
                GraceVertex { pos: [0.0, 1.1, 7.0], uv: [ 1.0, -1.0, 5.0, 2.0], color: [1.0, 0.86, 0.48, 0.045], vel: [0.0, 0.0, 1.4, 0.65] },
                GraceVertex { pos: [0.0, 1.1, 7.0], uv: [ 1.0,  1.0, 5.0, 2.0], color: [1.0, 0.86, 0.48, 0.045], vel: [0.0, 0.0, 1.4, 0.65] },
                GraceVertex { pos: [0.0, 0.9, 5.5], uv: [-1.0, -1.0, 6.5, 4.0], color: [0.95, 0.71, 0.23, 0.056], vel: [0.0, 0.0, 1.9, 0.045] },
                GraceVertex { pos: [0.0, 0.9, 5.5], uv: [ 1.0, -1.0, 6.5, 4.0], color: [0.95, 0.71, 0.23, 0.056], vel: [0.0, 0.0, 1.9, 0.045] },
                GraceVertex { pos: [0.0, 0.9, 5.5], uv: [ 1.0,  1.0, 6.5, 4.0], color: [0.95, 0.71, 0.23, 0.056], vel: [0.0, 0.0, 1.9, 0.045] },
                GraceVertex { pos: [0.1, 1.0, 6.2], uv: [-1.0, -1.0, 8.2, 5.0], color: [1.00, 0.88, 0.52, 0.095], vel: [0.0, 0.0, 0.9, -0.065] },
                GraceVertex { pos: [0.1, 1.0, 6.2], uv: [ 1.0, -1.0, 8.2, 5.0], color: [1.00, 0.88, 0.52, 0.095], vel: [0.0, 0.0, 0.9, -0.065] },
                GraceVertex { pos: [0.1, 1.0, 6.2], uv: [ 1.0,  1.0, 8.2, 5.0], color: [1.00, 0.88, 0.52, 0.095], vel: [0.0, 0.0, 0.9, -0.065] },
                GraceVertex { pos: [0.0, 0.9, 5.8], uv: [-1.0, -1.0, 7.1, 6.0], color: [0.95, 0.71, 0.23, 0.050], vel: [0.0, 0.0, 1.5, 0.032] },
                GraceVertex { pos: [0.0, 0.9, 5.8], uv: [ 1.0, -1.0, 7.1, 6.0], color: [0.95, 0.71, 0.23, 0.050], vel: [0.0, 0.0, 1.5, 0.032] },
                GraceVertex { pos: [0.0, 0.9, 5.8], uv: [ 1.0,  1.0, 7.1, 6.0], color: [0.95, 0.71, 0.23, 0.050], vel: [0.0, 0.0, 1.5, 0.032] },
            ];
            ptr::copy_nonoverlapping(grace_sample.as_ptr() as *const u8, slot.grace_ptr, grace_sample.len() * size_of::<GraceVertex>());
            slot.cmd_alloc.Reset().unwrap();
            state.cmd_list.Reset(&slot.cmd_alloc, None).unwrap();
            state.upload_grace_textures_if_needed();
            let slot = &mut state.slots[0];
            state.cmd_list.OMSetRenderTargets(1, Some(&slot.rtv), false, Some(&state.dsv_handle));
            state.cmd_list.SetGraphicsRootSignature(&state.root_sig);
            state.cmd_list.SetDescriptorHeaps(&[Some(state.srv_heap.clone())]);
            state.cmd_list.SetGraphicsRootConstantBufferView(0, slot.cb_buf.GetGPUVirtualAddress());
            state.cmd_list.SetGraphicsRootDescriptorTable(1, h1);
            state.cmd_list.SetGraphicsRootDescriptorTable(2, state.grace_srv_gpu);
            state.cmd_list.SetPipelineState(&state.arrow_pso);
            state.cmd_list.IASetPrimitiveTopology(D3D_PRIMITIVE_TOPOLOGY_TRIANGLELIST);
            let inst_view = D3D12_VERTEX_BUFFER_VIEW {
                BufferLocation: slot.inst_buf.GetGPUVirtualAddress(),
                SizeInBytes: size_of::<ArrowInstance>() as u32,
                StrideInBytes: size_of::<ArrowInstance>() as u32,
            };
            state.cmd_list.IASetVertexBuffers(0, Some(&[state.arrow_vb_view, inst_view]));
            state.cmd_list.DrawInstanced(UNIT_ARROW_VERTS.len() as u32, 1, 0, 0);
            let grace_view = D3D12_VERTEX_BUFFER_VIEW {
                BufferLocation: slot.grace_buf.GetGPUVirtualAddress(),
                SizeInBytes: (grace_sample.len() * size_of::<GraceVertex>()) as u32,
                StrideInBytes: size_of::<GraceVertex>() as u32,
            };
            state.cmd_list.SetPipelineState(&state.grace_pso);
            state.cmd_list.IASetVertexBuffers(0, Some(&[grace_view]));
            state.cmd_list.DrawInstanced(grace_sample.len() as u32, 1, 0, 0);
            state.cmd_list.Close().unwrap();
            queue.ExecuteCommandLists(&[Some(state.cmd_list.cast().unwrap())]);
            state.fence_counter += 1;
            queue.Signal(&state.fence, state.fence_counter).unwrap();
            state.wait_fence(state.fence_counter);
        }
        clear_depth_probe();
        assert!(pick_active_depth_buffer(640, 360, cur_epoch).is_none(), "clear_depth_probe must wipe entries");
        drop(state);
        unsafe {
            let _ = DestroyWindow(hwnd);
            let _ = UnregisterClassW(PCWSTR(class_name.as_ptr()), None);
        }
    }

    #[test]
    fn step2_barrier_auto_discovery_without_create_dsv_on_real_gpu() {
        clear_depth_probe();
        LAST_ANY_CLEAR_DEPTH_BITS.store(0.0f32.to_bits() as u64, Ordering::Relaxed);

        let mut dev_opt: Option<ID3D12Device> = None;
        unsafe { D3D12CreateDevice(None, D3D_FEATURE_LEVEL_11_0, &mut dev_opt) }.expect("D3D12CreateDevice");
        let device = dev_opt.unwrap();

        let heap = D3D12_HEAP_PROPERTIES { Type: D3D12_HEAP_TYPE_DEFAULT, ..Default::default() };
        let desc = D3D12_RESOURCE_DESC {
            Dimension: D3D12_RESOURCE_DIMENSION_TEXTURE2D, Width: 3840, Height: 2160,
            DepthOrArraySize: 1, MipLevels: 1, Format: DXGI_FORMAT_R32G8X24_TYPELESS,
            SampleDesc: DXGI_SAMPLE_DESC { Count: 1, Quality: 0 },
            Flags: D3D12_RESOURCE_FLAG_ALLOW_DEPTH_STENCIL, ..Default::default()
        };
        let clear = D3D12_CLEAR_VALUE {
            Format: DXGI_FORMAT_D32_FLOAT_S8X24_UINT,
            Anonymous: D3D12_CLEAR_VALUE_0 { DepthStencil: D3D12_DEPTH_STENCIL_VALUE { Depth: 0.0, Stencil: 0 } },
        };
        let mut main_tex_opt: Option<ID3D12Resource> = None;
        let mut copy_tex_opt: Option<ID3D12Resource> = None;
        unsafe {
            device.CreateCommittedResource(&heap, D3D12_HEAP_FLAG_NONE, &desc, D3D12_RESOURCE_STATE_DEPTH_WRITE, Some(&clear), &mut main_tex_opt).unwrap();
            device.CreateCommittedResource(&heap, D3D12_HEAP_FLAG_NONE, &desc, D3D12_RESOURCE_STATE_COPY_DEST, Some(&clear), &mut copy_tex_opt).unwrap();
        }
        let main_tex = main_tex_opt.unwrap();
        let copy_tex = copy_tex_opt.unwrap();

        let cur_epoch = FRAME_EPOCH.load(Ordering::Acquire);
        // Feed COPY_DEST -> SHADER_RESOURCE (scratch copy, must be IGNORED!) and DEPTH_WRITE -> SHADER_RESOURCE (main depth, must be AUTO-DISCOVERED!)
        let barriers = [
            D3D12_RESOURCE_BARRIER {
                Type: D3D12_RESOURCE_BARRIER_TYPE_TRANSITION, Flags: D3D12_RESOURCE_BARRIER_FLAG_NONE,
                Anonymous: D3D12_RESOURCE_BARRIER_0 {
                    Transition: std::mem::ManuallyDrop::new(D3D12_RESOURCE_TRANSITION_BARRIER {
                        pResource: unsafe { std::mem::transmute_copy(&copy_tex) },
                        Subresource: D3D12_RESOURCE_BARRIER_ALL_SUBRESOURCES,
                        StateBefore: D3D12_RESOURCE_STATE_COPY_DEST,
                        StateAfter: D3D12_RESOURCE_STATE_NON_PIXEL_SHADER_RESOURCE | D3D12_RESOURCE_STATE_PIXEL_SHADER_RESOURCE,
                    }),
                },
            },
            D3D12_RESOURCE_BARRIER {
                Type: D3D12_RESOURCE_BARRIER_TYPE_TRANSITION, Flags: D3D12_RESOURCE_BARRIER_FLAG_NONE,
                Anonymous: D3D12_RESOURCE_BARRIER_0 {
                    Transition: std::mem::ManuallyDrop::new(D3D12_RESOURCE_TRANSITION_BARRIER {
                        pResource: unsafe { std::mem::transmute_copy(&main_tex) },
                        Subresource: D3D12_RESOURCE_BARRIER_ALL_SUBRESOURCES,
                        StateBefore: D3D12_RESOURCE_STATE_DEPTH_WRITE,
                        StateAfter: D3D12_RESOURCE_STATE_NON_PIXEL_SHADER_RESOURCE | D3D12_RESOURCE_STATE_PIXEL_SHADER_RESOURCE,
                    }),
                },
            },
        ];
        // NEVER call probe_record_dsv! Also assert TRACKED_DEPTH_COUNT == 0 before invoking hook_resource_barrier path.
        assert_eq!(TRACKED_DEPTH_COUNT.load(Ordering::Acquire), 0);
        // Simulate hook_resource_barrier's exact entry condition (no TRACKED_DEPTH_COUNT > 0 gate!)
        if !IN_PRESENT.load(Ordering::Relaxed) && !barriers.is_empty() {
            probe_record_barriers(barriers.len() as u32, barriers.as_ptr());
        }

        let pick = pick_active_depth_buffer(3840, 2160, cur_epoch)
            .expect("Must auto-discover 3840x2160 main depth buffer from DEPTH_WRITE ResourceBarrier without CreateDepthStencilView!");
        assert_eq!(pick.res_ptr, main_tex.as_raw() as usize);
        assert_eq!(pick.srv_format, DXGI_FORMAT_R32_FLOAT_X8X24_TYPELESS);
        clear_depth_probe();
    }

    #[test]
    fn step2_occluded_navigation_route_visibility_readback_ca8892b4() {
        assert_eq!(DepthMode::Off.route_occ_alpha(), 1.0);
        assert_eq!(DepthMode::Hard.route_occ_alpha(), 0.0);
        assert!((DepthMode::Soft.route_occ_alpha() - 0.30).abs() < 1e-6);
        assert!(DepthMode::Soft.route_occ_alpha() > DepthMode::Soft.occ_alphas().0);
        assert!(DepthMode::Soft.route_occ_alpha() < 0.45);

        clear_depth_probe();
        let class_name: Vec<u16> = "EldenGuideOccReadbackWnd\0".encode_utf16().collect();
        let wc = WNDCLASSW {
            lpfnWndProc: Some(dummy_wnd_proc),
            hInstance: HINSTANCE::default(),
            lpszClassName: PCWSTR(class_name.as_ptr()),
            ..Default::default()
        };
        unsafe { RegisterClassW(&wc); }
        let hwnd = unsafe {
            CreateWindowExW(
                Default::default(), PCWSTR(class_name.as_ptr()), PCWSTR::null(),
                WS_OVERLAPPEDWINDOW, 0, 0, 640, 360, None, None, None, None,
            )
        }.expect("CreateWindowExW");

        let factory: IDXGIFactory4 = unsafe { CreateDXGIFactory1() }.expect("CreateDXGIFactory1");
        let mut dev_opt: Option<ID3D12Device> = None;
        unsafe { D3D12CreateDevice(None, D3D_FEATURE_LEVEL_11_0, &mut dev_opt) }.expect("D3D12CreateDevice");
        let device = dev_opt.unwrap();
        let queue: ID3D12CommandQueue = unsafe {
            device.CreateCommandQueue(&D3D12_COMMAND_QUEUE_DESC {
                Type: D3D12_COMMAND_LIST_TYPE_DIRECT, ..Default::default()
            })
        }.unwrap();
        let sc_desc = DXGI_SWAP_CHAIN_DESC1 {
            Width: 640, Height: 360, Format: DXGI_FORMAT_R8G8B8A8_UNORM,
            SampleDesc: DXGI_SAMPLE_DESC { Count: 1, Quality: 0 },
            BufferUsage: DXGI_USAGE_RENDER_TARGET_OUTPUT, BufferCount: 2,
            SwapEffect: DXGI_SWAP_EFFECT_FLIP_DISCARD, ..Default::default()
        };
        let sc1: IDXGISwapChain1 = unsafe { factory.CreateSwapChainForHwnd(&queue, hwnd, &sc_desc, None, None) }.unwrap();
        let sc3: IDXGISwapChain3 = sc1.cast().unwrap();
        let mut state = init_dx12_state(&sc3, sc3.as_raw() as usize).expect("init_dx12_state");

        // Create Reverse-Z depth texture cleared to z_ndc = 0.05 -> sceneDist ~= 2.0 m (wall in front of route at z=6..8 m)
        let heap = D3D12_HEAP_PROPERTIES { Type: D3D12_HEAP_TYPE_DEFAULT, ..Default::default() };
        let desc = D3D12_RESOURCE_DESC {
            Dimension: D3D12_RESOURCE_DIMENSION_TEXTURE2D, Width: 640, Height: 360,
            DepthOrArraySize: 1, MipLevels: 1, Format: DXGI_FORMAT_R32G8X24_TYPELESS,
            SampleDesc: DXGI_SAMPLE_DESC { Count: 1, Quality: 0 },
            Flags: D3D12_RESOURCE_FLAG_ALLOW_DEPTH_STENCIL, ..Default::default()
        };
        let clear = D3D12_CLEAR_VALUE {
            Format: DXGI_FORMAT_D32_FLOAT_S8X24_UINT,
            Anonymous: D3D12_CLEAR_VALUE_0 { DepthStencil: D3D12_DEPTH_STENCIL_VALUE { Depth: 0.05, Stencil: 0 } },
        };
        let mut tex_opt: Option<ID3D12Resource> = None;
        unsafe {
            device.CreateCommittedResource(
                &heap, D3D12_HEAP_FLAG_NONE, &desc,
                D3D12_RESOURCE_STATE_DEPTH_WRITE,
                Some(&clear), &mut tex_opt,
            )
        }.unwrap();
        let tex = tex_opt.unwrap();
        // Actually clear `tex` to Reverse-Z depth 0.05 (~2.0 m wall) via a temporary DSV heap and transition to PIXEL_SHADER_RESOURCE
        let wall_dsv_heap: ID3D12DescriptorHeap = unsafe {
            device.CreateDescriptorHeap(&D3D12_DESCRIPTOR_HEAP_DESC {
                Type: D3D12_DESCRIPTOR_HEAP_TYPE_DSV, NumDescriptors: 1, Flags: D3D12_DESCRIPTOR_HEAP_FLAG_NONE, NodeMask: 0,
            })
        }.unwrap();
        let wall_dsv = unsafe { wall_dsv_heap.GetCPUDescriptorHandleForHeapStart() };
        let wall_dsv_desc = D3D12_DEPTH_STENCIL_VIEW_DESC {
            Format: DXGI_FORMAT_D32_FLOAT_S8X24_UINT,
            ViewDimension: D3D12_DSV_DIMENSION_TEXTURE2D,
            ..Default::default()
        };
        unsafe {
            device.CreateDepthStencilView(&tex, Some(&wall_dsv_desc), wall_dsv);
            state.slots[0].cmd_alloc.Reset().unwrap();
            state.cmd_list.Reset(&state.slots[0].cmd_alloc, None).unwrap();
            state.cmd_list.ClearDepthStencilView(wall_dsv, D3D12_CLEAR_FLAG_DEPTH, 0.05, 0, None);
            let wall_to_srv = D3D12_RESOURCE_BARRIER {
                Type: D3D12_RESOURCE_BARRIER_TYPE_TRANSITION, Flags: D3D12_RESOURCE_BARRIER_FLAG_NONE,
                Anonymous: D3D12_RESOURCE_BARRIER_0 {
                    Transition: std::mem::ManuallyDrop::new(D3D12_RESOURCE_TRANSITION_BARRIER {
                        pResource: std::mem::transmute_copy(&tex), Subresource: D3D12_RESOURCE_BARRIER_ALL_SUBRESOURCES,
                        StateBefore: D3D12_RESOURCE_STATE_DEPTH_WRITE,
                        StateAfter: D3D12_RESOURCE_STATE_NON_PIXEL_SHADER_RESOURCE | D3D12_RESOURCE_STATE_PIXEL_SHADER_RESOURCE,
                    }),
                },
            };
            state.cmd_list.ResourceBarrier(&[wall_to_srv]);
            state.cmd_list.Close().unwrap();
            queue.ExecuteCommandLists(&[Some(state.cmd_list.cast().unwrap())]);
            state.fence_counter += 1;
            queue.Signal(&state.fence, state.fence_counter).unwrap();
            state.wait_fence(state.fence_counter);
        }
        let pick = ActiveDepthPick {
            res_ptr: tex.as_raw() as usize,
            width: 640,
            height: 360,
            tex_format: DXGI_FORMAT_R32G8X24_TYPELESS.0 as u32,
            srv_format: DXGI_FORMAT_R32_FLOAT_X8X24_TYPELESS,
            barrier_after: D3D12_RESOURCE_STATE_PIXEL_SHADER_RESOURCE.0,
        };
        let depth_srv = state.resolve_depth_srv(&device, pick).expect("resolve_depth_srv");

        // Readback buffer (row pitch aligned to 256: 640 * 4 = 2560, already multiple of 256)
        let row_pitch = 2560u32;
        let rb_bytes = (row_pitch * 360) as u64;
        let rb_heap = D3D12_HEAP_PROPERTIES { Type: D3D12_HEAP_TYPE_READBACK, ..Default::default() };
        let rb_desc = D3D12_RESOURCE_DESC {
            Dimension: D3D12_RESOURCE_DIMENSION_BUFFER, Width: rb_bytes, Height: 1,
            DepthOrArraySize: 1, MipLevels: 1, Format: DXGI_FORMAT_UNKNOWN,
            SampleDesc: DXGI_SAMPLE_DESC { Count: 1, Quality: 0 },
            Layout: D3D12_TEXTURE_LAYOUT_ROW_MAJOR, ..Default::default()
        };
        let mut rb_opt: Option<ID3D12Resource> = None;
        unsafe {
            device.CreateCommittedResource(&rb_heap, D3D12_HEAP_FLAG_NONE, &rb_desc, D3D12_RESOURCE_STATE_COPY_DEST, None, &mut rb_opt)
        }.unwrap();
        let rb_buf = rb_opt.unwrap();

        let vp = build_view_proj([1., 0., 0.], [0., 1., 0.], [0., 0., 1.], [0., 0., 0.], 1.0, 640.0 / 360.0, 0.1, 10000.0).unwrap();
        // Horizontal starry_grace + Grace ribbon segment across the center of view at z = 6.0 m (occluded behind 2.0 m wall)
        let grace_verts = [
            GraceVertex { pos: [-1.5, 0.0, 6.0], uv: [0.0, -1.0, 1.0, 0.0], color: [0.95, 0.71, 0.23, 0.94], vel: [1.0, 0.0, 0.0, 0.56] },
            GraceVertex { pos: [-1.5, 0.0, 6.0], uv: [0.0,  1.0, 1.0, 0.0], color: [0.95, 0.71, 0.23, 0.94], vel: [1.0, 0.0, 0.0, 0.56] },
            GraceVertex { pos: [ 1.5, 0.0, 6.0], uv: [3.0,  1.0, 1.0, 0.0], color: [0.95, 0.71, 0.23, 0.94], vel: [1.0, 0.0, 0.0, 0.56] },
            GraceVertex { pos: [-1.5, 0.0, 6.0], uv: [0.0, -1.0, 1.0, 0.0], color: [0.95, 0.71, 0.23, 0.94], vel: [1.0, 0.0, 0.0, 0.56] },
            GraceVertex { pos: [ 1.5, 0.0, 6.0], uv: [3.0,  1.0, 1.0, 0.0], color: [0.95, 0.71, 0.23, 0.94], vel: [1.0, 0.0, 0.0, 0.56] },
            GraceVertex { pos: [ 1.5, 0.0, 6.0], uv: [3.0, -1.0, 1.0, 0.0], color: [0.95, 0.71, 0.23, 0.94], vel: [1.0, 0.0, 0.0, 0.56] },
            // Starry Scoutfly chevron (kind=4) centered at (0, 0, 6.0)
            GraceVertex { pos: [0.0, 0.0, 6.0], uv: [-1.0, -1.0, 2.5, 4.0], color: [0.95, 0.71, 0.23, 0.16], vel: [1.5, 0.0, 0.0, 0.0] },
            GraceVertex { pos: [0.0, 0.0, 6.0], uv: [ 1.0, -1.0, 2.5, 4.0], color: [0.95, 0.71, 0.23, 0.16], vel: [1.5, 0.0, 0.0, 0.0] },
            GraceVertex { pos: [0.0, 0.0, 6.0], uv: [ 1.0,  1.0, 2.5, 4.0], color: [0.95, 0.71, 0.23, 0.16], vel: [1.5, 0.0, 0.0, 0.0] },
            GraceVertex { pos: [0.0, 0.0, 6.0], uv: [-1.0, -1.0, 2.5, 4.0], color: [0.95, 0.71, 0.23, 0.16], vel: [1.5, 0.0, 0.0, 0.0] },
            GraceVertex { pos: [0.0, 0.0, 6.0], uv: [ 1.0,  1.0, 2.5, 4.0], color: [0.95, 0.71, 0.23, 0.16], vel: [1.5, 0.0, 0.0, 0.0] },
            GraceVertex { pos: [0.0, 0.0, 6.0], uv: [-1.0,  1.0, 2.5, 4.0], color: [0.95, 0.71, 0.23, 0.16], vel: [1.5, 0.0, 0.0, 0.0] },
        ];

        let mut measure_pass = |occ_alpha: f32, depth_on: f32| -> (u64, usize, u64, u64) {
            unsafe {
                let cb = FrameCB {
                    view_proj: vp,
                    cam_pos_mode: [0.0, 0.0, 0.0, 0.0],
                    fade_params: [40.0, 200.0, 0.30, 220.0],
                    depth_params: [0.1, 10000.0, occ_alpha, depth_on],
                    depth_dim: [640.0, 360.0, 640.0, 360.0],
                    anim_params: [0.35, 1.0, 0.0, 0.0],
                };
                ptr::copy_nonoverlapping(&cb as *const FrameCB as *const u8, state.slots[0].cb_ptr.add(512), size_of::<FrameCB>());
                ptr::copy_nonoverlapping(grace_verts.as_ptr() as *const u8, state.slots[0].grace_ptr, grace_verts.len() * size_of::<GraceVertex>());

                state.slots[0].cmd_alloc.Reset().unwrap();
                state.cmd_list.Reset(&state.slots[0].cmd_alloc, None).unwrap();
                state.upload_grace_textures_if_needed();
                let to_rt = D3D12_RESOURCE_BARRIER {
                    Type: D3D12_RESOURCE_BARRIER_TYPE_TRANSITION, Flags: D3D12_RESOURCE_BARRIER_FLAG_NONE,
                    Anonymous: D3D12_RESOURCE_BARRIER_0 {
                        Transition: std::mem::ManuallyDrop::new(D3D12_RESOURCE_TRANSITION_BARRIER {
                            pResource: std::mem::transmute_copy(&state.slots[0].backbuffer), Subresource: D3D12_RESOURCE_BARRIER_ALL_SUBRESOURCES,
                            StateBefore: D3D12_RESOURCE_STATE_PRESENT, StateAfter: D3D12_RESOURCE_STATE_RENDER_TARGET,
                        }),
                    },
                };
                state.cmd_list.ResourceBarrier(&[to_rt]);
                let clear_rgba = [0.0f32, 0.0, 0.0, 1.0];
                state.cmd_list.ClearRenderTargetView(state.slots[0].rtv, &clear_rgba, None);
                state.cmd_list.ClearDepthStencilView(state.dsv_handle, D3D12_CLEAR_FLAG_DEPTH, 1.0, 0, None);
                let vp_rect = D3D12_VIEWPORT { TopLeftX: 0.0, TopLeftY: 0.0, Width: 640.0, Height: 360.0, MinDepth: 0.0, MaxDepth: 1.0 };
                let sc_rect = RECT { left: 0, top: 0, right: 640, bottom: 360 };
                state.cmd_list.RSSetViewports(&[vp_rect]);
                state.cmd_list.RSSetScissorRects(&[sc_rect]);
                state.cmd_list.OMSetRenderTargets(1, Some(&state.slots[0].rtv), false, Some(&state.dsv_handle));
                state.cmd_list.SetGraphicsRootSignature(&state.root_sig);
                state.cmd_list.SetDescriptorHeaps(&[Some(state.srv_heap.clone())]);
                state.cmd_list.SetGraphicsRootConstantBufferView(0, state.slots[0].cb_buf.GetGPUVirtualAddress() + 512);
                state.cmd_list.SetGraphicsRootDescriptorTable(1, depth_srv);
                state.cmd_list.SetGraphicsRootDescriptorTable(2, state.grace_srv_gpu);
                let grace_view = D3D12_VERTEX_BUFFER_VIEW {
                    BufferLocation: state.slots[0].grace_buf.GetGPUVirtualAddress(),
                    SizeInBytes: (grace_verts.len() * size_of::<GraceVertex>()) as u32,
                    StrideInBytes: size_of::<GraceVertex>() as u32,
                };
                state.cmd_list.SetPipelineState(&state.grace_pso);
                state.cmd_list.IASetPrimitiveTopology(D3D_PRIMITIVE_TOPOLOGY_TRIANGLELIST);
                state.cmd_list.IASetVertexBuffers(0, Some(&[grace_view]));
                state.cmd_list.DrawInstanced(grace_verts.len() as u32, 1, 0, 0);

                let to_copy = D3D12_RESOURCE_BARRIER {
                    Type: D3D12_RESOURCE_BARRIER_TYPE_TRANSITION, Flags: D3D12_RESOURCE_BARRIER_FLAG_NONE,
                    Anonymous: D3D12_RESOURCE_BARRIER_0 {
                        Transition: std::mem::ManuallyDrop::new(D3D12_RESOURCE_TRANSITION_BARRIER {
                            pResource: std::mem::transmute_copy(&state.slots[0].backbuffer), Subresource: D3D12_RESOURCE_BARRIER_ALL_SUBRESOURCES,
                            StateBefore: D3D12_RESOURCE_STATE_RENDER_TARGET, StateAfter: D3D12_RESOURCE_STATE_COPY_SOURCE,
                        }),
                    },
                };
                state.cmd_list.ResourceBarrier(&[to_copy]);
                let dst_loc = D3D12_TEXTURE_COPY_LOCATION {
                    pResource: std::mem::transmute_copy(&rb_buf),
                    Type: D3D12_TEXTURE_COPY_TYPE_PLACED_FOOTPRINT,
                    Anonymous: D3D12_TEXTURE_COPY_LOCATION_0 {
                        PlacedFootprint: D3D12_PLACED_SUBRESOURCE_FOOTPRINT {
                            Offset: 0,
                            Footprint: D3D12_SUBRESOURCE_FOOTPRINT {
                                Format: DXGI_FORMAT_R8G8B8A8_UNORM, Width: 640, Height: 360, Depth: 1, RowPitch: row_pitch,
                            },
                        },
                    },
                };
                let src_loc = D3D12_TEXTURE_COPY_LOCATION {
                    pResource: std::mem::transmute_copy(&state.slots[0].backbuffer),
                    Type: D3D12_TEXTURE_COPY_TYPE_SUBRESOURCE_INDEX,
                    Anonymous: D3D12_TEXTURE_COPY_LOCATION_0 { SubresourceIndex: 0 },
                };
                state.cmd_list.CopyTextureRegion(&dst_loc, 0, 0, 0, &src_loc, None);
                let to_present = D3D12_RESOURCE_BARRIER {
                    Type: D3D12_RESOURCE_BARRIER_TYPE_TRANSITION, Flags: D3D12_RESOURCE_BARRIER_FLAG_NONE,
                    Anonymous: D3D12_RESOURCE_BARRIER_0 {
                        Transition: std::mem::ManuallyDrop::new(D3D12_RESOURCE_TRANSITION_BARRIER {
                            pResource: std::mem::transmute_copy(&state.slots[0].backbuffer), Subresource: D3D12_RESOURCE_BARRIER_ALL_SUBRESOURCES,
                            StateBefore: D3D12_RESOURCE_STATE_COPY_SOURCE, StateAfter: D3D12_RESOURCE_STATE_PRESENT,
                        }),
                    },
                };
                state.cmd_list.ResourceBarrier(&[to_present]);
                state.cmd_list.Close().unwrap();
                queue.ExecuteCommandLists(&[Some(state.cmd_list.cast().unwrap())]);
                state.fence_counter += 1;
                queue.Signal(&state.fence, state.fence_counter).unwrap();
                state.wait_fence(state.fence_counter);

                let mut mapped: *mut c_void = null_mut();
                rb_buf.Map(0, None, Some(&mut mapped)).unwrap();
                let bytes = std::slice::from_raw_parts(mapped as *const u8, rb_bytes as usize);
                let mut sum_rgb = 0u64;
                let mut sum_r = 0u64;
                let mut sum_b = 0u64;
                let mut lit_px = 0usize;
                for px in bytes.chunks_exact(4) {
                    let r = px[0] as u64;
                    let g = px[1] as u64;
                    let b = px[2] as u64;
                    let s = r + g + b;
                    sum_rgb += s;
                    sum_r += r;
                    sum_b += b;
                    if s >= 12 {
                        lit_px += 1;
                    }
                }
                rb_buf.Unmap(0, None);
                (sum_rgb, lit_px, sum_r, sum_b)
            }
        };

        let (sum_hard, lit_hard, _, _) = measure_pass(DepthMode::Hard.route_occ_alpha(), 1.0);
        let (sum_soft, lit_soft, r_soft, b_soft) = measure_pass(DepthMode::Soft.route_occ_alpha(), 1.0);
        let (sum_unocc, lit_unocc, r_unocc, b_unocc) = measure_pass(1.0, 0.0);

        assert_eq!(sum_hard, 0, "Hard mode must completely cull occluded navigation lines");
        assert_eq!(lit_hard, 0);
        assert!(lit_unocc > 200, "Unoccluded pass must render visible ribbon/Scoutfly pixels");
        assert!(
            lit_soft * 20 >= lit_unocc * 9,
            "Soft-occluded route must retain >=45% visible body width instead of shrinking to a 1px thread (lit_soft={lit_soft}, lit_unocc={lit_unocc})"
        );
        assert!(
            (sum_soft as f64) >= (sum_unocc as f64) * 0.12 && (sum_soft as f64) <= (sum_unocc as f64) * 0.45,
            "Soft-occluded route must be unmistakably dimmer (12%..45% energy) than unoccluded (sum_soft={sum_soft}, sum_unocc={sum_unocc})"
        );
        assert!(
            r_unocc > b_unocc * 2 && b_soft > r_soft,
            "Unoccluded route must stay warm gold (r={r_unocc}, b={b_unocc}) while occluded route shifts to cool ghost slate-blue (r={r_soft}, b={b_soft})"
        );

        // Ticket 20261130-154432-b92ea6b4: verify reverse-engineered Site of Grace summon beacon
        // renders with an unmistakable dark humanity core surrounded by a cool spirit-cyan s31261_a flame shell
        // (even over a warm lit stone floor background, without blowing out to white!).
        let mut beacon_pkt = FramePacket::default();
        let mut beacon_status = crate::Status::default();
        crate::emit_summon_grace_beacon(&mut beacon_pkt, [0.0, -0.42, 2.2], &mut beacon_status);
        assert!(beacon_pkt.grace_tris.len() >= 60, "Summon Grace beacon must emit multi-layer geometry");
        unsafe {
            state.slots[0].cmd_alloc.Reset().unwrap();
            state.cmd_list.Reset(&state.slots[0].cmd_alloc, None).unwrap();
            state.upload_grace_textures_if_needed();
            let to_rt = D3D12_RESOURCE_BARRIER {
                Type: D3D12_RESOURCE_BARRIER_TYPE_TRANSITION, Flags: D3D12_RESOURCE_BARRIER_FLAG_NONE,
                Anonymous: D3D12_RESOURCE_BARRIER_0 {
                    Transition: std::mem::ManuallyDrop::new(D3D12_RESOURCE_TRANSITION_BARRIER {
                        pResource: std::mem::transmute_copy(&state.slots[0].backbuffer), Subresource: D3D12_RESOURCE_BARRIER_ALL_SUBRESOURCES,
                        StateBefore: D3D12_RESOURCE_STATE_PRESENT, StateAfter: D3D12_RESOURCE_STATE_RENDER_TARGET,
                    }),
                },
            };
            state.cmd_list.ResourceBarrier(&[to_rt]);
            // Clear to warm torchlit stone floor ([0.45, 0.26, 0.10]) like Farum Azula Dragon Temple (b92ea6b4/game.png)!
            state.cmd_list.ClearRenderTargetView(state.slots[0].rtv, &[0.45, 0.26, 0.10, 1.0], None);
            state.cmd_list.ClearDepthStencilView(state.dsv_handle, D3D12_CLEAR_FLAG_DEPTH, 1.0, 0, None);
            state.cmd_list.OMSetRenderTargets(1, Some(&state.slots[0].rtv), false, Some(&state.dsv_handle));
            let vp_rect = D3D12_VIEWPORT { TopLeftX: 0.0, TopLeftY: 0.0, Width: 640.0, Height: 360.0, MinDepth: 0.0, MaxDepth: 1.0 };
            let sc = RECT { left: 0, top: 0, right: 640, bottom: 360 };
            state.cmd_list.RSSetViewports(&[vp_rect]);
            state.cmd_list.RSSetScissorRects(&[sc]);
            state.cmd_list.SetGraphicsRootSignature(&state.root_sig);
            state.cmd_list.SetDescriptorHeaps(&[Some(state.srv_heap.clone())]);

            let cb = FrameCB {
                view_proj: vp,
                cam_pos_mode: [0.0, 0.0, 0.0, 0.0],
                fade_params: [18.0, 60.0, 0.28, 200.0],
                depth_params: [0.1, 1000.0, 1.0, 0.0],
                depth_dim: [640.0, 360.0, 640.0, 360.0],
                anim_params: [0.35, 1.0, 0.0, 0.0],
            };
            ptr::copy_nonoverlapping(&cb as *const FrameCB as *const u8, state.slots[0].cb_ptr, size_of::<FrameCB>());
            let cb_base = state.slots[0].cb_buf.GetGPUVirtualAddress();
            state.cmd_list.SetGraphicsRootConstantBufferView(0, cb_base);
            state.cmd_list.SetGraphicsRootDescriptorTable(1, state.null_depth_srv_gpu());
            state.cmd_list.SetGraphicsRootDescriptorTable(2, state.grace_srv_gpu);

            ptr::copy_nonoverlapping(
                beacon_pkt.grace_tris.as_ptr() as *const u8,
                state.slots[0].grace_ptr,
                beacon_pkt.grace_tris.len() * size_of::<GraceVertex>(),
            );
            let grace_view = D3D12_VERTEX_BUFFER_VIEW {
                BufferLocation: state.slots[0].grace_buf.GetGPUVirtualAddress(),
                SizeInBytes: (beacon_pkt.grace_tris.len() * size_of::<GraceVertex>()) as u32,
                StrideInBytes: size_of::<GraceVertex>() as u32,
            };
            state.cmd_list.SetPipelineState(&state.grace_pso);
            state.cmd_list.IASetPrimitiveTopology(D3D_PRIMITIVE_TOPOLOGY_TRIANGLELIST);
            state.cmd_list.IASetVertexBuffers(0, Some(&[grace_view]));
            state.cmd_list.DrawInstanced(beacon_pkt.grace_tris.len() as u32, 1, 0, 0);

            let to_copy = D3D12_RESOURCE_BARRIER {
                Type: D3D12_RESOURCE_BARRIER_TYPE_TRANSITION, Flags: D3D12_RESOURCE_BARRIER_FLAG_NONE,
                Anonymous: D3D12_RESOURCE_BARRIER_0 {
                    Transition: std::mem::ManuallyDrop::new(D3D12_RESOURCE_TRANSITION_BARRIER {
                        pResource: std::mem::transmute_copy(&state.slots[0].backbuffer), Subresource: D3D12_RESOURCE_BARRIER_ALL_SUBRESOURCES,
                        StateBefore: D3D12_RESOURCE_STATE_RENDER_TARGET, StateAfter: D3D12_RESOURCE_STATE_COPY_SOURCE,
                    }),
                },
            };
            state.cmd_list.ResourceBarrier(&[to_copy]);
            let dst_loc = D3D12_TEXTURE_COPY_LOCATION {
                pResource: std::mem::transmute_copy(&rb_buf),
                Type: D3D12_TEXTURE_COPY_TYPE_PLACED_FOOTPRINT,
                Anonymous: D3D12_TEXTURE_COPY_LOCATION_0 {
                    PlacedFootprint: D3D12_PLACED_SUBRESOURCE_FOOTPRINT {
                        Offset: 0,
                        Footprint: D3D12_SUBRESOURCE_FOOTPRINT {
                            Format: DXGI_FORMAT_R8G8B8A8_UNORM, Width: 640, Height: 360, Depth: 1, RowPitch: row_pitch,
                        },
                    },
                },
            };
            let src_loc = D3D12_TEXTURE_COPY_LOCATION {
                pResource: std::mem::transmute_copy(&state.slots[0].backbuffer),
                Type: D3D12_TEXTURE_COPY_TYPE_SUBRESOURCE_INDEX,
                Anonymous: D3D12_TEXTURE_COPY_LOCATION_0 { SubresourceIndex: 0 },
            };
            state.cmd_list.CopyTextureRegion(&dst_loc, 0, 0, 0, &src_loc, None);
            let to_present = D3D12_RESOURCE_BARRIER {
                Type: D3D12_RESOURCE_BARRIER_TYPE_TRANSITION, Flags: D3D12_RESOURCE_BARRIER_FLAG_NONE,
                Anonymous: D3D12_RESOURCE_BARRIER_0 {
                    Transition: std::mem::ManuallyDrop::new(D3D12_RESOURCE_TRANSITION_BARRIER {
                        pResource: std::mem::transmute_copy(&state.slots[0].backbuffer), Subresource: D3D12_RESOURCE_BARRIER_ALL_SUBRESOURCES,
                        StateBefore: D3D12_RESOURCE_STATE_COPY_SOURCE, StateAfter: D3D12_RESOURCE_STATE_PRESENT,
                    }),
                },
            };
            state.cmd_list.ResourceBarrier(&[to_present]);
            state.cmd_list.Close().unwrap();
            queue.ExecuteCommandLists(&[Some(state.cmd_list.cast().unwrap())]);
            state.fence_counter += 1;
            queue.Signal(&state.fence, state.fence_counter).unwrap();
            state.wait_fence(state.fence_counter);

            let mut mapped: *mut c_void = null_mut();
            rb_buf.Map(0, None, Some(&mut mapped)).unwrap();
            let bytes = std::slice::from_raw_parts(mapped as *const u8, rb_bytes as usize);
            let mut min_core_sum = u64::MAX;
            let mut max_cyan_b = 0u64;
            let mut cyan_px = 0usize;
            for y in 80..280usize {
                for x in 240..400usize {
                    let off = y * (row_pitch as usize) + x * 4;
                    let r = bytes[off] as u64;
                    let g = bytes[off + 1] as u64;
                    let b = bytes[off + 2] as u64;
                    let s = r + g + b;
                    if (295..345).contains(&x) && (150..235).contains(&y) && s < min_core_sum {
                        min_core_sum = s;
                    }
                    if b > r + 60 && g > r + 30 {
                        cyan_px += 1;
                        if b > max_cyan_b {
                            max_cyan_b = b;
                        }
                    }
                }
            }
            rb_buf.Unmap(0, None);
            // Warm background sum is ~(115 + 66 + 26) = 207; dark humanity core must carve well below 80!
            assert!(
                min_core_sum < 80,
                "Site of Grace humanity core must carve a dark abyssal center over warm torchlight (min_core_sum={min_core_sum})"
            );
            assert!(
                cyan_px >= 250 && max_cyan_b >= 180,
                "Site of Grace s31261_a flame shell must render rich spirit-cyan pixels without white blowout (cyan_px={cyan_px}, max_cyan_b={max_cyan_b})"
            );
        }

        clear_depth_probe();
        drop(state);
        unsafe {
            let _ = DestroyWindow(hwnd);
            let _ = UnregisterClassW(PCWSTR(class_name.as_ptr()), None);
        }
    }

    #[test]
    fn vanilla_create_swap_chain_hooks_queue_device_and_renders_present_without_ref_leak() {
        // Reproduces pure vanilla Elden Ring (no ReShade, no ERSS2) calling legacy IDXGIFactory::CreateSwapChain
        // without D3D12CreateDevice IAT hook firing. Verifies:
        // 1) hook_create_sc captures device_or_queue + hooks queue/device/swapchain vtables symmetrically,
        // 2) canonical IUnknown device ID matches between SwapChain::GetDevice and CommandQueue::GetDevice,
        // 3) Present activates DX12 pipeline (dx12Active=true, presents>=1, error="") and hooks cmd_list barrier,
        // 4) ResizeBuffers succeeds (zero leaked COM refs) and next Present still recovers via SC_FALLBACK_*,
        // 5) Missing queue sets explicit "waiting_queue" telemetry error instead of silent empty string.
        CAPTURED_QUEUE_LIVE.store(false, Ordering::Release);
        CAPTURED_QUEUE.store(0, Ordering::Release);
        CAPTURED_QUEUE_DEV.store(0, Ordering::Release);
        SC_FALLBACK_SC.store(0, Ordering::Release);
        SC_FALLBACK_QUEUE.store(0, Ordering::Release);
        SC_FALLBACK_DEV.store(0, Ordering::Release);
        LAST_PRESENT_MS.store(0, Ordering::Release);
        PRESENT_HITS.store(0, Ordering::Release);
        if let Ok(mut g) = renderer_lock().lock() { *g = None; }
        if let Ok(mut t) = telemetry_lock().lock() { *t = Dx12Telemetry::default(); }

        let class_name: Vec<u16> = "EldenGuideVanillaCreateScWnd\0".encode_utf16().collect();
        let wc = WNDCLASSW {
            lpfnWndProc: Some(dummy_wnd_proc),
            hInstance: HINSTANCE::default(),
            lpszClassName: PCWSTR(class_name.as_ptr()),
            ..Default::default()
        };
        unsafe { RegisterClassW(&wc); }
        let hwnd = unsafe {
            CreateWindowExW(
                Default::default(), PCWSTR(class_name.as_ptr()), PCWSTR::null(),
                WS_OVERLAPPEDWINDOW, 0, 0, 640, 360, None, None, None, None,
            )
        }.expect("CreateWindowExW");

        let factory: IDXGIFactory4 = unsafe { CreateDXGIFactory1() }.expect("CreateDXGIFactory1");
        hook_factory_vtable(factory.as_raw());
        let mut dev_opt: Option<ID3D12Device> = None;
        unsafe { D3D12CreateDevice(None, D3D_FEATURE_LEVEL_11_0, &mut dev_opt) }.expect("D3D12CreateDevice");
        let device = dev_opt.unwrap();
        // Deliberately do NOT call hook_device_vtable(&device) beforehand — hook_create_sc must do it!
        let queue: ID3D12CommandQueue = unsafe {
            device.CreateCommandQueue(&D3D12_COMMAND_QUEUE_DESC {
                Type: D3D12_COMMAND_LIST_TYPE_DIRECT,
                ..Default::default()
            })
        }.expect("CreateCommandQueue");

        // 0) Dummy 128x128 swapchain BEFORE real swapchain (e.g. Steam/NVIDIA overlay probe)
        // must NOT poison SC_FALLBACK_* or CAPTURED_QUEUE with a short-lived dummy queue!
        {
            let dummy_q: ID3D12CommandQueue = unsafe {
                device.CreateCommandQueue(&D3D12_COMMAND_QUEUE_DESC {
                    Type: D3D12_COMMAND_LIST_TYPE_DIRECT,
                    ..Default::default()
                })
            }.expect("CreateCommandQueue(dummy_pre)");
            let dummy_desc = DXGI_SWAP_CHAIN_DESC1 {
                Width: 128, Height: 128, Format: DXGI_FORMAT_R8G8B8A8_UNORM,
                SampleDesc: DXGI_SAMPLE_DESC { Count: 1, Quality: 0 },
                BufferUsage: DXGI_USAGE_RENDER_TARGET_OUTPUT, BufferCount: 2,
                SwapEffect: DXGI_SWAP_EFFECT_FLIP_DISCARD, ..Default::default()
            };
            let _dummy_sc: IDXGISwapChain1 = unsafe { factory.CreateSwapChainForHwnd(&dummy_q, hwnd, &dummy_desc, None, None) }
                .expect("CreateSwapChainForHwnd(dummy_pre)");
            assert_eq!(SC_FALLBACK_QUEUE.load(Ordering::Acquire), 0, "128x128 dummy swapchain must not populate SC_FALLBACK_QUEUE");
            assert_eq!(CAPTURED_QUEUE.load(Ordering::Acquire), 0, "128x128 dummy swapchain must not poison CAPTURED_QUEUE");
        }

        let legacy_desc = DXGI_SWAP_CHAIN_DESC {
            BufferDesc: DXGI_MODE_DESC {
                Width: 640,
                Height: 360,
                Format: DXGI_FORMAT_R8G8B8A8_UNORM,
                ..Default::default()
            },
            SampleDesc: DXGI_SAMPLE_DESC { Count: 1, Quality: 0 },
            BufferUsage: DXGI_USAGE_RENDER_TARGET_OUTPUT,
            BufferCount: 2,
            OutputWindow: hwnd,
            Windowed: true.into(),
            SwapEffect: DXGI_SWAP_EFFECT_FLIP_DISCARD,
            Flags: 0,
        };
        let mut sc_opt: Option<IDXGISwapChain> = None;
        unsafe { factory.CreateSwapChain(&queue, &legacy_desc, &mut sc_opt) }
            .ok()
            .expect("hooked legacy IDXGIFactory::CreateSwapChain");
        let sc = sc_opt.unwrap();
        let sc3: IDXGISwapChain3 = sc.cast().expect("cast IDXGISwapChain3");

        let dev_from_sc: ID3D12Device = unsafe { sc3.GetDevice() }.expect("sc3.GetDevice");
        let mut dev_from_q_opt: Option<ID3D12Device> = None;
        unsafe { queue.GetDevice::<ID3D12Device>(&mut dev_from_q_opt) }.expect("queue.GetDevice");
        let dev_from_q = dev_from_q_opt.unwrap();
        assert_eq!(
            canonical_device_id(&dev_from_sc),
            canonical_device_id(&dev_from_q),
            "canonical IUnknown device ID must match across SwapChain and CommandQueue"
        );

        assert!(HOOKS_INSTALLED.load(Ordering::Acquire), "hook_create_sc must install swapchain hooks");
        assert_ne!(ORIG_EXEC_CMD_LISTS.load(Ordering::Acquire), 0, "hook_create_sc must hook CommandQueue::ExecuteCommandLists");
        assert_ne!(ORIG_CREATE_DSV.load(Ordering::Acquire), 0, "hook_create_sc must hook Device::CreateDepthStencilView");
        assert_eq!(CAPTURED_QUEUE.load(Ordering::Acquire), queue.as_raw() as usize, "hook_create_sc must seed CAPTURED_QUEUE");
        assert_eq!(SC_FALLBACK_SC.load(Ordering::Acquire), canonical_unk_id(&sc3), "SC_FALLBACK_SC must store canonical IUnknown ID");
        assert_eq!(CAPTURED_QUEUE_DEV.load(Ordering::Acquire), canonical_device_id(&dev_from_sc));
        assert!(unsafe { queue_vtable_is_hooked(queue.as_raw()) }, "hooked queue vtable must be recognized");

        // Dummy 128x128 swapchain AFTER real swapchain (on its own dummy HWND, as overlays/install_hooks_inner do)
        // must NOT overwrite SC_FALLBACK_* or CAPTURED_QUEUE!
        {
            let dummy_hwnd = unsafe {
                CreateWindowExW(
                    Default::default(), PCWSTR(class_name.as_ptr()), PCWSTR::null(),
                    WS_OVERLAPPEDWINDOW, 0, 0, 128, 128, None, None, None, None,
                )
            }.expect("CreateWindowExW(dummy_post)");
            let dummy_q2: ID3D12CommandQueue = unsafe {
                device.CreateCommandQueue(&D3D12_COMMAND_QUEUE_DESC {
                    Type: D3D12_COMMAND_LIST_TYPE_DIRECT,
                    ..Default::default()
                })
            }.expect("CreateCommandQueue(dummy_post)");
            let dummy_desc = DXGI_SWAP_CHAIN_DESC1 {
                Width: 128, Height: 128, Format: DXGI_FORMAT_R8G8B8A8_UNORM,
                SampleDesc: DXGI_SAMPLE_DESC { Count: 1, Quality: 0 },
                BufferUsage: DXGI_USAGE_RENDER_TARGET_OUTPUT, BufferCount: 2,
                SwapEffect: DXGI_SWAP_EFFECT_FLIP_DISCARD, ..Default::default()
            };
            let _dummy_sc2: IDXGISwapChain1 = unsafe { factory.CreateSwapChainForHwnd(&dummy_q2, dummy_hwnd, &dummy_desc, None, None) }
                .expect("CreateSwapChainForHwnd(dummy_post)");
            assert_eq!(SC_FALLBACK_QUEUE.load(Ordering::Acquire), queue.as_raw() as usize, "dummy post-swapchain must not overwrite SC_FALLBACK_QUEUE");
            assert_eq!(CAPTURED_QUEUE.load(Ordering::Acquire), queue.as_raw() as usize, "dummy post-swapchain must not overwrite CAPTURED_QUEUE");
            drop(_dummy_sc2);
            unsafe { let _ = DestroyWindow(dummy_hwnd); }
        }

        // Publish a real Grace particle packet so Present #1 executes the FULL GPU draw + ExecuteCommandLists + fence path!
        let vp = build_view_proj([1., 0., 0.], [0., 1., 0.], [0., 0., 1.], [0., 2., -5.], 0.84, 16.0 / 9.0, 0.05, 10000.0).unwrap();
        publish_frame(FramePacket {
            enabled: true,
            at: Instant::now(),
            view_proj: vp,
            cam_pos: [0.0, 2.0, -5.0],
            cam_near: 0.05,
            cam_far: 10000.0,
            arrows: Vec::new(),
            grace_tris: vec![
                GraceVertex { pos: [0.0, 1.0, 2.0], uv: [-1.0, -1.0, 0.25, 1.0], color: [1.0, 0.85, 0.35, 0.12], vel: [0.0, 0.0, 1.0, 0.2] },
                GraceVertex { pos: [0.0, 1.0, 2.0], uv: [1.0, -1.0, 0.25, 1.0], color: [1.0, 0.85, 0.35, 0.12], vel: [0.0, 0.0, 1.0, 0.2] },
                GraceVertex { pos: [0.0, 1.0, 2.0], uv: [0.0, 1.0, 0.25, 1.0], color: [1.0, 0.85, 0.35, 0.12], vel: [0.0, 0.0, 1.0, 0.2] },
            ],
            flat_tris: Vec::new(),
            flat_top_tris: Vec::new(),
            lines: Vec::new(),
        });

        // Present WITHOUT ever calling ExecuteCommandLists first -> must render Grace particles and activate DX12!
        unsafe { sc3.Present(0, DXGI_PRESENT(0)) }.ok().expect("Present #1");
        let t1 = telemetry();
        assert!(
            t1.active && t1.presents >= 1 && t1.grace_tris == 1,
            "DX12 must render Grace particles on Present #1 in pure vanilla CreateSwapChain path (active={} presents={} grace_tris={} hits={} err={:?})",
            t1.active, t1.presents, t1.grace_tris, PRESENT_HITS.load(Ordering::Relaxed), t1.error
        );
        assert!(t1.error.is_empty(), "error must be empty after successful Present, got: {}", t1.error);
        assert_ne!(ORIG_RESOURCE_BARRIER.load(Ordering::Acquire), 0, "init_dx12_state must hook cmd_list ResourceBarrier");
        assert_eq!(unsafe { device.GetDeviceRemovedReason() }, Ok(()), "GPU device must remain healthy after hooked Present draw");

        // Clear packet before ResizeBuffers test
        publish_frame(FramePacket::default());

        // ResizeBuffers must succeed cleanly (0 leaked COM refs on backbuffers or queue!)
        unsafe { sc3.ResizeBuffers(2, 800, 450, DXGI_FORMAT_R8G8B8A8_UNORM, DXGI_SWAP_CHAIN_FLAG(0)) }
            .expect("ResizeBuffers must succeed with zero leaked COM refs");
        // Present #2 right after ResizeBuffers (still without ExecuteCommandLists!) must recover via SC_FALLBACK_*
        unsafe { sc3.Present(0, DXGI_PRESENT(0)) }.ok().expect("Present #2 after ResizeBuffers");
        let t2 = telemetry();
        assert!(t2.active && t2.presents >= 2 && t2.width == 800 && t2.height == 450, "Present #2 must recover after ResizeBuffers");

        // Negative diagnostic test: if queue capture is forcibly wiped, Present must record waiting_queue (never silent empty error!)
        CAPTURED_QUEUE.store(0, Ordering::Release);
        SC_FALLBACK_QUEUE.store(0, Ordering::Release);
        PRESENT_HITS.store(0, Ordering::Release);
        if let Ok(mut t) = telemetry_lock().lock() { t.error.clear(); }
        unsafe { sc3.Present(0, DXGI_PRESENT(0)) }.ok().expect("Present #3 diag");
        let t3 = telemetry();
        assert!(t3.error.starts_with("waiting_queue"), "missing queue must report waiting_queue diagnostic, got: {:?}", t3.error);

        // Clean up global state before dropping swapchain/window
        release_swapchain_resources();
        drop(sc3);
        drop(sc);
        unsafe {
            let _ = DestroyWindow(hwnd);
            let _ = UnregisterClassW(PCWSTR(class_name.as_ptr()), None);
        }
    }

    #[test]
    fn step2_scaled_depth_buffer_selection_and_pixel_mapping_on_real_gpu() {
        // Reproduces user VM report ext-20261204-202911-e772059f:
        //   2560x1440 backbuffer with 80% dynamic-res / render-scale 2048x1152 R32G8X24 main depth,
        //   plus 1024x576 half-res depth and 4096x2048 / 3072x2048 R16 shadow maps.
        // Verifies:
        //   1) Tier-2 scaled selection accurately picks 2048x1152 over 1024x576, 1280x720, 4096x2048, 3072x2048;
        //   2) Tier-1 exact match (2560x1440) always takes priority when present;
        //   3) Ping-pong scaled main depth buffers (same 2048x1152 res & high activity) pick latest `last_seq`;
        //   4) Both compiled HLSL pixel shaders (`grace_ps.dxbc` AND `overlay_ps.dxbc`) map `SV_POSITION.xy`
        //      into scaled `depth_dim` (512x288 for 640x360 = exact 80% ratio) with pixel-accurate alignment
        //      across the center seam and beyond `x >= depth_w` on real GPU hardware!
        assert!(is_scaled_depth_dim_compatible(2048, 1152, 2560, 1440));
        assert!(is_scaled_depth_dim_compatible(1707, 960, 2560, 1440));
        assert!(is_scaled_depth_dim_compatible(1280, 720, 2560, 1440));
        assert!(!is_scaled_depth_dim_compatible(1024, 576, 2560, 1440)); // 40% < 45% floor
        assert!(!is_scaled_depth_dim_compatible(4096, 2048, 2560, 1440)); // 2:1 shadow map aspect
        assert!(!is_scaled_depth_dim_compatible(3072, 2048, 2560, 1440)); // 3:2 shadow map aspect
        assert!(!is_scaled_depth_dim_compatible(2048, 2048, 2560, 1440)); // 1:1 shadow map aspect
        assert_eq!(is_scaled_main_depth_format(DXGI_FORMAT_R32G8X24_TYPELESS.0 as u32), Some(3));
        assert_eq!(is_scaled_main_depth_format(DXGI_FORMAT_R16_TYPELESS.0 as u32), None);
        assert_eq!(is_scaled_main_depth_format(DXGI_FORMAT_D16_UNORM.0 as u32), None);

        clear_depth_probe();
        LAST_ANY_CLEAR_DEPTH_BITS.store(0x7FC0_0000, Ordering::Relaxed); // NaN, matching VM native-status.json (-1.0)
        let cur_epoch = FRAME_EPOCH.load(Ordering::Acquire);
        let psr_state = (D3D12_RESOURCE_STATE_NON_PIXEL_SHADER_RESOURCE | D3D12_RESOURCE_STATE_PIXEL_SHADER_RESOURCE).0;

        {
            let mut st = depth_probe_lock().lock().unwrap();
            // 2048x1152 main scaled depth (om_binds=500k, dw=910k, seq=100)
            st.resources.insert(0x1001, DepthProbeEntry {
                width: 2048, height: 1152,
                tex_format: DXGI_FORMAT_R32G8X24_TYPELESS.0 as u32,
                dsv_format: DXGI_FORMAT_D32_FLOAT_S8X24_UINT.0 as u32,
                flags: D3D12_RESOURCE_FLAG_ALLOW_DEPTH_STENCIL.0,
                deny_srv: false, matches_backbuffer: false,
                om_binds: 501_172, clears: 0, last_clear_depth: 0.0,
                barrier_hits: 1_895_851, depth_write_hits: 910_212,
                last_barrier_before: D3D12_RESOURCE_STATE_DEPTH_WRITE.0,
                last_barrier_after: psr_state,
                last_epoch: cur_epoch, last_seq: 100, epoch_activity: 390,
            });
            // 1024x576 half-res depth (higher seq=120 -> must NOT be picked!)
            st.resources.insert(0x1002, DepthProbeEntry {
                width: 1024, height: 576,
                tex_format: DXGI_FORMAT_R32G8X24_TYPELESS.0 as u32,
                dsv_format: DXGI_FORMAT_D32_FLOAT_S8X24_UINT.0 as u32,
                flags: D3D12_RESOURCE_FLAG_ALLOW_DEPTH_STENCIL.0,
                deny_srv: false, matches_backbuffer: false,
                om_binds: 24_933, clears: 0, last_clear_depth: 0.0,
                barrier_hits: 109_384, depth_write_hits: 41_915,
                last_barrier_before: D3D12_RESOURCE_STATE_DEPTH_WRITE.0,
                last_barrier_after: psr_state,
                last_epoch: cur_epoch, last_seq: 120, epoch_activity: 18,
            });
            // 1280x720 50% auxiliary depth (passes 45% width bound & higher seq=125 -> beaten by 2048x1152!)
            st.resources.insert(0x1003, DepthProbeEntry {
                width: 1280, height: 720,
                tex_format: DXGI_FORMAT_R32G8X24_TYPELESS.0 as u32,
                dsv_format: DXGI_FORMAT_D32_FLOAT_S8X24_UINT.0 as u32,
                flags: D3D12_RESOURCE_FLAG_ALLOW_DEPTH_STENCIL.0,
                deny_srv: false, matches_backbuffer: false,
                om_binds: 20_000, clears: 0, last_clear_depth: 0.0,
                barrier_hits: 80_000, depth_write_hits: 35_000,
                last_barrier_before: D3D12_RESOURCE_STATE_DEPTH_WRITE.0,
                last_barrier_after: psr_state,
                last_epoch: cur_epoch, last_seq: 125, epoch_activity: 15,
            });
            // 5120x2880 oversized 2.0x 16:9 buffer at same activity bucket -> 2048x1152 (0.8x) is closer to 2560x1440 and must win!
            st.resources.insert(0x1007, DepthProbeEntry {
                width: 5120, height: 2880,
                tex_format: DXGI_FORMAT_R32G8X24_TYPELESS.0 as u32,
                dsv_format: DXGI_FORMAT_D32_FLOAT_S8X24_UINT.0 as u32,
                flags: D3D12_RESOURCE_FLAG_ALLOW_DEPTH_STENCIL.0,
                deny_srv: false, matches_backbuffer: false,
                om_binds: 501_172, clears: 0, last_clear_depth: 0.0,
                barrier_hits: 1_895_851, depth_write_hits: 910_212,
                last_barrier_before: D3D12_RESOURCE_STATE_DEPTH_WRITE.0,
                last_barrier_after: psr_state,
                last_epoch: cur_epoch, last_seq: 128, epoch_activity: 390,
            });
            // 4096x2048 shadow map (higher seq=130 -> rejected by aspect & 16-bit format!)
            st.resources.insert(0x1004, DepthProbeEntry {
                width: 4096, height: 2048,
                tex_format: DXGI_FORMAT_R16_TYPELESS.0 as u32,
                dsv_format: DXGI_FORMAT_D16_UNORM.0 as u32,
                flags: D3D12_RESOURCE_FLAG_ALLOW_DEPTH_STENCIL.0,
                deny_srv: false, matches_backbuffer: false,
                om_binds: 38_652, clears: 0, last_clear_depth: 0.0,
                barrier_hits: 77_632, depth_write_hits: 38_937,
                last_barrier_before: D3D12_RESOURCE_STATE_DEPTH_WRITE.0,
                last_barrier_after: psr_state,
                last_epoch: cur_epoch, last_seq: 130, epoch_activity: 20,
            });
            // 3072x2048 shadow map
            st.resources.insert(0x1005, DepthProbeEntry {
                width: 3072, height: 2048,
                tex_format: DXGI_FORMAT_R16_TYPELESS.0 as u32,
                dsv_format: DXGI_FORMAT_D16_UNORM.0 as u32,
                flags: D3D12_RESOURCE_FLAG_ALLOW_DEPTH_STENCIL.0,
                deny_srv: false, matches_backbuffer: false,
                om_binds: 10_971, clears: 0, last_clear_depth: 0.0,
                barrier_hits: 21_980, depth_write_hits: 11_004,
                last_barrier_before: D3D12_RESOURCE_STATE_DEPTH_WRITE.0,
                last_barrier_after: psr_state,
                last_epoch: cur_epoch, last_seq: 135, epoch_activity: 10,
            });
        }

        let pick = pick_active_depth_buffer(2560, 1440, cur_epoch)
            .expect("Tier-2 scaled depth must pick 2048x1152 for 2560x1440 backbuffer");
        assert_eq!(pick.res_ptr, 0x1001, "Must pick 2048x1152 main scaled depth over 1024x576/1280x720/5120x2880/shadows, got {:?}", pick);
        assert_eq!((pick.width, pick.height), (2048, 1152));
        assert_eq!(pick.srv_format, DXGI_FORMAT_R32_FLOAT_X8X24_TYPELESS);

        // Ping-pong partner at identical 2048x1152 with slightly fewer historical binds but newer `last_seq` must win!
        {
            let mut st = depth_probe_lock().lock().unwrap();
            st.resources.insert(0x1006, DepthProbeEntry {
                width: 2048, height: 1152,
                tex_format: DXGI_FORMAT_R32G8X24_TYPELESS.0 as u32,
                dsv_format: DXGI_FORMAT_D32_FLOAT_S8X24_UINT.0 as u32,
                flags: D3D12_RESOURCE_FLAG_ALLOW_DEPTH_STENCIL.0,
                deny_srv: false, matches_backbuffer: false,
                om_binds: 501_170, clears: 0, last_clear_depth: 0.0,
                barrier_hits: 1_895_840, depth_write_hits: 910_210,
                last_barrier_before: D3D12_RESOURCE_STATE_DEPTH_WRITE.0,
                last_barrier_after: psr_state,
                last_epoch: cur_epoch, last_seq: 150, epoch_activity: 388,
            });
        }
        let pick_pp = pick_active_depth_buffer(2560, 1440, cur_epoch).unwrap();
        assert_eq!(pick_pp.res_ptr, 0x1006, "Ping-pong buffer with higher last_seq must win");

        // Dynamic-resolution switch on next epoch: newly allocated 2304x1296 (low lifetime om_binds=120,
        // high per-epoch activity=250) MUST immediately beat long-lived 1280x720 (huge lifetime om_binds=200k, low epoch_activity=12)!
        let next_epoch = cur_epoch + 1;
        {
            let mut st = depth_probe_lock().lock().unwrap();
            if let Some(aux) = st.resources.get_mut(&0x1003) {
                aux.om_binds = 200_000;
                aux.depth_write_hits = 300_000;
                aux.last_epoch = next_epoch;
                aux.last_seq = 220;
                aux.epoch_activity = 12;
            }
            st.resources.insert(0x1008, DepthProbeEntry {
                width: 2304, height: 1296,
                tex_format: DXGI_FORMAT_R32G8X24_TYPELESS.0 as u32,
                dsv_format: DXGI_FORMAT_D32_FLOAT_S8X24_UINT.0 as u32,
                flags: D3D12_RESOURCE_FLAG_ALLOW_DEPTH_STENCIL.0,
                deny_srv: false, matches_backbuffer: false,
                om_binds: 120, clears: 0, last_clear_depth: 0.0,
                barrier_hits: 260, depth_write_hits: 130,
                last_barrier_before: D3D12_RESOURCE_STATE_DEPTH_WRITE.0,
                last_barrier_after: psr_state,
                last_epoch: next_epoch, last_seq: 210, epoch_activity: 250,
            });
        }
        let pick_dyn = pick_active_depth_buffer(2560, 1440, next_epoch).unwrap();
        assert_eq!(pick_dyn.res_ptr, 0x1008, "Newly active 2304x1296 dynamic-res depth must immediately beat long-lived 1280x720 aux buffer");

        // Tier-1 exact match (2560x1440) must always override Tier-2 scaled buffers even with fewer binds
        {
            let mut st = depth_probe_lock().lock().unwrap();
            st.resources.insert(0x2001, DepthProbeEntry {
                width: 2560, height: 1440,
                tex_format: DXGI_FORMAT_R32G8X24_TYPELESS.0 as u32,
                dsv_format: DXGI_FORMAT_D32_FLOAT_S8X24_UINT.0 as u32,
                flags: D3D12_RESOURCE_FLAG_ALLOW_DEPTH_STENCIL.0,
                deny_srv: false, matches_backbuffer: true,
                om_binds: 10, clears: 0, last_clear_depth: 0.0,
                barrier_hits: 20, depth_write_hits: 10,
                last_barrier_before: D3D12_RESOURCE_STATE_DEPTH_WRITE.0,
                last_barrier_after: psr_state,
                last_epoch: cur_epoch, last_seq: 50, epoch_activity: 10,
            });
        }
        let pick_t1 = pick_active_depth_buffer(2560, 1440, cur_epoch).unwrap();
        assert_eq!(pick_t1.res_ptr, 0x2001, "Tier-1 exact backbuffer match must always beat Tier-2");
        clear_depth_probe();

        // Part 2: Real GPU hardware verification of scaled depth coordinate sampling (640x360 BB + 512x288 depth = 80%)
        let class_name: Vec<u16> = "EldenGuideScaledDepthReadbackWnd\0".encode_utf16().collect();
        let wc = WNDCLASSW {
            lpfnWndProc: Some(dummy_wnd_proc),
            hInstance: HINSTANCE::default(),
            lpszClassName: PCWSTR(class_name.as_ptr()),
            ..Default::default()
        };
        unsafe { RegisterClassW(&wc); }
        let hwnd = unsafe {
            CreateWindowExW(
                Default::default(), PCWSTR(class_name.as_ptr()), PCWSTR::null(),
                WS_OVERLAPPEDWINDOW, 0, 0, 640, 360, None, None, None, None,
            )
        }.expect("CreateWindowExW");

        let factory: IDXGIFactory4 = unsafe { CreateDXGIFactory1() }.expect("CreateDXGIFactory1");
        let mut dev_opt: Option<ID3D12Device> = None;
        unsafe { D3D12CreateDevice(None, D3D_FEATURE_LEVEL_11_0, &mut dev_opt) }.expect("D3D12CreateDevice");
        let device = dev_opt.unwrap();
        let queue: ID3D12CommandQueue = unsafe {
            device.CreateCommandQueue(&D3D12_COMMAND_QUEUE_DESC {
                Type: D3D12_COMMAND_LIST_TYPE_DIRECT, ..Default::default()
            })
        }.unwrap();
        let sc_desc = DXGI_SWAP_CHAIN_DESC1 {
            Width: 640, Height: 360, Format: DXGI_FORMAT_R8G8B8A8_UNORM,
            SampleDesc: DXGI_SAMPLE_DESC { Count: 1, Quality: 0 },
            BufferUsage: DXGI_USAGE_RENDER_TARGET_OUTPUT, BufferCount: 2,
            SwapEffect: DXGI_SWAP_EFFECT_FLIP_DISCARD, ..Default::default()
        };
        let sc1: IDXGISwapChain1 = unsafe { factory.CreateSwapChainForHwnd(&queue, hwnd, &sc_desc, None, None) }.unwrap();
        let sc3: IDXGISwapChain3 = sc1.cast().unwrap();
        let mut state = init_dx12_state(&sc3, sc3.as_raw() as usize).expect("init_dx12_state");

        // Create 512x288 (80% of 640x360) R32G8X24_TYPELESS depth texture:
        //   Left half  [0..256)   = 0.0  (open sky -> unoccluded)
        //   Right half [256..512) = 0.05 (~2.0m wall -> occludes geometry at z=6.0m)
        // On the 640x360 backbuffer, the wall boundary MUST land at x = 320 (NOT x = 256!)
        // and MUST stay occluded all the way through x = 512..639 (no out-of-bounds leak!).
        let heap = D3D12_HEAP_PROPERTIES { Type: D3D12_HEAP_TYPE_DEFAULT, ..Default::default() };
        let depth_desc = D3D12_RESOURCE_DESC {
            Dimension: D3D12_RESOURCE_DIMENSION_TEXTURE2D, Width: 512, Height: 288,
            DepthOrArraySize: 1, MipLevels: 1, Format: DXGI_FORMAT_R32G8X24_TYPELESS,
            SampleDesc: DXGI_SAMPLE_DESC { Count: 1, Quality: 0 },
            Flags: D3D12_RESOURCE_FLAG_ALLOW_DEPTH_STENCIL, ..Default::default()
        };
        let clear = D3D12_CLEAR_VALUE {
            Format: DXGI_FORMAT_D32_FLOAT_S8X24_UINT,
            Anonymous: D3D12_CLEAR_VALUE_0 { DepthStencil: D3D12_DEPTH_STENCIL_VALUE { Depth: 0.0, Stencil: 0 } },
        };
        let mut tex_opt: Option<ID3D12Resource> = None;
        unsafe {
            device.CreateCommittedResource(
                &heap, D3D12_HEAP_FLAG_NONE, &depth_desc,
                D3D12_RESOURCE_STATE_DEPTH_WRITE, Some(&clear), &mut tex_opt,
            )
        }.unwrap();
        let scaled_depth = tex_opt.unwrap();
        let dsv_heap: ID3D12DescriptorHeap = unsafe {
            device.CreateDescriptorHeap(&D3D12_DESCRIPTOR_HEAP_DESC {
                Type: D3D12_DESCRIPTOR_HEAP_TYPE_DSV, NumDescriptors: 1, Flags: D3D12_DESCRIPTOR_HEAP_FLAG_NONE, NodeMask: 0,
            })
        }.unwrap();
        let dsv_h = unsafe { dsv_heap.GetCPUDescriptorHandleForHeapStart() };
        let dsv_desc = D3D12_DEPTH_STENCIL_VIEW_DESC {
            Format: DXGI_FORMAT_D32_FLOAT_S8X24_UINT,
            ViewDimension: D3D12_DSV_DIMENSION_TEXTURE2D,
            ..Default::default()
        };
        let right_wall_rect = [RECT { left: 256, top: 0, right: 512, bottom: 288 }];
        unsafe {
            device.CreateDepthStencilView(&scaled_depth, Some(&dsv_desc), dsv_h);
            state.slots[0].cmd_alloc.Reset().unwrap();
            state.cmd_list.Reset(&state.slots[0].cmd_alloc, None).unwrap();
            state.cmd_list.ClearDepthStencilView(dsv_h, D3D12_CLEAR_FLAG_DEPTH, 0.0, 0, None);
            state.cmd_list.ClearDepthStencilView(dsv_h, D3D12_CLEAR_FLAG_DEPTH, 0.05, 0, Some(&right_wall_rect));
            let to_srv = D3D12_RESOURCE_BARRIER {
                Type: D3D12_RESOURCE_BARRIER_TYPE_TRANSITION, Flags: D3D12_RESOURCE_BARRIER_FLAG_NONE,
                Anonymous: D3D12_RESOURCE_BARRIER_0 {
                    Transition: std::mem::ManuallyDrop::new(D3D12_RESOURCE_TRANSITION_BARRIER {
                        pResource: std::mem::transmute_copy(&scaled_depth), Subresource: D3D12_RESOURCE_BARRIER_ALL_SUBRESOURCES,
                        StateBefore: D3D12_RESOURCE_STATE_DEPTH_WRITE,
                        StateAfter: D3D12_RESOURCE_STATE_NON_PIXEL_SHADER_RESOURCE | D3D12_RESOURCE_STATE_PIXEL_SHADER_RESOURCE,
                    }),
                },
            };
            state.cmd_list.ResourceBarrier(&[to_srv]);
            state.cmd_list.Close().unwrap();
            queue.ExecuteCommandLists(&[Some(state.cmd_list.cast().unwrap())]);
            state.fence_counter += 1;
            queue.Signal(&state.fence, state.fence_counter).unwrap();
            state.wait_fence(state.fence_counter);
        }

        let pick_512 = ActiveDepthPick {
            res_ptr: scaled_depth.as_raw() as usize,
            width: 512,
            height: 288,
            tex_format: DXGI_FORMAT_R32G8X24_TYPELESS.0 as u32,
            srv_format: DXGI_FORMAT_R32_FLOAT_X8X24_TYPELESS,
            barrier_after: psr_state,
        };
        let depth_srv = state.resolve_depth_srv(&device, pick_512).expect("resolve scaled depth SRV");

        let row_pitch = 2560u32;
        let rb_bytes = (row_pitch * 360) as u64;
        let rb_heap = D3D12_HEAP_PROPERTIES { Type: D3D12_HEAP_TYPE_READBACK, ..Default::default() };
        let rb_desc = D3D12_RESOURCE_DESC {
            Dimension: D3D12_RESOURCE_DIMENSION_BUFFER, Width: rb_bytes, Height: 1,
            DepthOrArraySize: 1, MipLevels: 1, Format: DXGI_FORMAT_UNKNOWN,
            SampleDesc: DXGI_SAMPLE_DESC { Count: 1, Quality: 0 },
            Layout: D3D12_TEXTURE_LAYOUT_ROW_MAJOR, ..Default::default()
        };
        let mut rb_opt: Option<ID3D12Resource> = None;
        unsafe {
            device.CreateCommittedResource(&rb_heap, D3D12_HEAP_FLAG_NONE, &rb_desc, D3D12_RESOURCE_STATE_COPY_DEST, None, &mut rb_opt)
        }.unwrap();
        let rb_buf = rb_opt.unwrap();

        let vp = build_view_proj([1., 0., 0.], [0., 1., 0.], [0., 0., 1.], [0., 0., 0.], 1.0, 640.0 / 360.0, 0.1, 10000.0).unwrap();
        // Full-width horizontal quad at z=6.0m spanning x_world in [-7..+7] (covers entire 640px backbuffer width!)
        let flat_verts = [
            FlatVertex { pos: [-7.0, -0.8, 6.0], color: [0.95, 0.75, 0.25, 1.0] },
            FlatVertex { pos: [-7.0,  0.8, 6.0], color: [0.95, 0.75, 0.25, 1.0] },
            FlatVertex { pos: [ 7.0,  0.8, 6.0], color: [0.95, 0.75, 0.25, 1.0] },
            FlatVertex { pos: [-7.0, -0.8, 6.0], color: [0.95, 0.75, 0.25, 1.0] },
            FlatVertex { pos: [ 7.0,  0.8, 6.0], color: [0.95, 0.75, 0.25, 1.0] },
            FlatVertex { pos: [ 7.0, -0.8, 6.0], color: [0.95, 0.75, 0.25, 1.0] },
        ];
        let grace_verts = [
            GraceVertex { pos: [-7.0, 0.0, 6.0], uv: [0.0, -1.0, 1.0, 0.0], color: [0.95, 0.71, 0.23, 0.94], vel: [1.0, 0.0, 0.0, 0.90] },
            GraceVertex { pos: [-7.0, 0.0, 6.0], uv: [0.0,  1.0, 1.0, 0.0], color: [0.95, 0.71, 0.23, 0.94], vel: [1.0, 0.0, 0.0, 0.90] },
            GraceVertex { pos: [ 7.0, 0.0, 6.0], uv: [14.0, 1.0, 1.0, 0.0], color: [0.95, 0.71, 0.23, 0.94], vel: [1.0, 0.0, 0.0, 0.90] },
            GraceVertex { pos: [-7.0, 0.0, 6.0], uv: [0.0, -1.0, 1.0, 0.0], color: [0.95, 0.71, 0.23, 0.94], vel: [1.0, 0.0, 0.0, 0.90] },
            GraceVertex { pos: [ 7.0, 0.0, 6.0], uv: [14.0, 1.0, 1.0, 0.0], color: [0.95, 0.71, 0.23, 0.94], vel: [1.0, 0.0, 0.0, 0.90] },
            GraceVertex { pos: [ 7.0, 0.0, 6.0], uv: [14.0,-1.0, 1.0, 0.0], color: [0.95, 0.71, 0.23, 0.94], vel: [1.0, 0.0, 0.0, 0.90] },
        ];

        for use_grace in [false, true] {
            let shader_name = if use_grace { "grace_ps.dxbc" } else { "overlay_ps.dxbc" };
            unsafe {
                let cb = FrameCB {
                    view_proj: vp,
                    cam_pos_mode: [0.0, 0.0, 0.0, 0.0],
                    fade_params: [40.0, 200.0, 0.30, 220.0],
                    depth_params: [0.1, 10000.0, 0.0, 1.0], // Hard mode: occluded pixels must be fully culled
                    depth_dim: [512.0, 288.0, 640.0, 360.0], // 80% scaled depth on 640x360 backbuffer
                    anim_params: [0.35, 1.0, 0.0, 0.0],
                };
                ptr::copy_nonoverlapping(&cb as *const FrameCB as *const u8, state.slots[0].cb_ptr, size_of::<FrameCB>());
                ptr::copy_nonoverlapping(flat_verts.as_ptr() as *const u8, state.slots[0].flat_ptr, flat_verts.len() * size_of::<FlatVertex>());
                ptr::copy_nonoverlapping(grace_verts.as_ptr() as *const u8, state.slots[0].grace_ptr, grace_verts.len() * size_of::<GraceVertex>());

                state.slots[0].cmd_alloc.Reset().unwrap();
                state.cmd_list.Reset(&state.slots[0].cmd_alloc, None).unwrap();
                state.upload_grace_textures_if_needed();
                let to_rt = D3D12_RESOURCE_BARRIER {
                    Type: D3D12_RESOURCE_BARRIER_TYPE_TRANSITION, Flags: D3D12_RESOURCE_BARRIER_FLAG_NONE,
                    Anonymous: D3D12_RESOURCE_BARRIER_0 {
                        Transition: std::mem::ManuallyDrop::new(D3D12_RESOURCE_TRANSITION_BARRIER {
                            pResource: std::mem::transmute_copy(&state.slots[0].backbuffer), Subresource: D3D12_RESOURCE_BARRIER_ALL_SUBRESOURCES,
                            StateBefore: D3D12_RESOURCE_STATE_PRESENT, StateAfter: D3D12_RESOURCE_STATE_RENDER_TARGET,
                        }),
                    },
                };
                state.cmd_list.ResourceBarrier(&[to_rt]);
                state.cmd_list.ClearRenderTargetView(state.slots[0].rtv, &[0.0, 0.0, 0.0, 1.0], None);
                state.cmd_list.ClearDepthStencilView(state.dsv_handle, D3D12_CLEAR_FLAG_DEPTH, 1.0, 0, None);
                let vp_rect = D3D12_VIEWPORT { TopLeftX: 0.0, TopLeftY: 0.0, Width: 640.0, Height: 360.0, MinDepth: 0.0, MaxDepth: 1.0 };
                let sc_rect = RECT { left: 0, top: 0, right: 640, bottom: 360 };
                state.cmd_list.RSSetViewports(&[vp_rect]);
                state.cmd_list.RSSetScissorRects(&[sc_rect]);
                state.cmd_list.OMSetRenderTargets(1, Some(&state.slots[0].rtv), false, Some(&state.dsv_handle));
                state.cmd_list.SetGraphicsRootSignature(&state.root_sig);
                state.cmd_list.SetDescriptorHeaps(&[Some(state.srv_heap.clone())]);
                state.cmd_list.SetGraphicsRootConstantBufferView(0, state.slots[0].cb_buf.GetGPUVirtualAddress());
                state.cmd_list.SetGraphicsRootDescriptorTable(1, depth_srv);
                state.cmd_list.SetGraphicsRootDescriptorTable(2, state.grace_srv_gpu);
                state.cmd_list.IASetPrimitiveTopology(D3D_PRIMITIVE_TOPOLOGY_TRIANGLELIST);
                if use_grace {
                    let gv = D3D12_VERTEX_BUFFER_VIEW {
                        BufferLocation: state.slots[0].grace_buf.GetGPUVirtualAddress(),
                        SizeInBytes: (grace_verts.len() * size_of::<GraceVertex>()) as u32,
                        StrideInBytes: size_of::<GraceVertex>() as u32,
                    };
                    state.cmd_list.SetPipelineState(&state.grace_pso);
                    state.cmd_list.IASetVertexBuffers(0, Some(&[gv]));
                    state.cmd_list.DrawInstanced(grace_verts.len() as u32, 1, 0, 0);
                } else {
                    let fv = D3D12_VERTEX_BUFFER_VIEW {
                        BufferLocation: state.slots[0].flat_buf.GetGPUVirtualAddress(),
                        SizeInBytes: (flat_verts.len() * size_of::<FlatVertex>()) as u32,
                        StrideInBytes: size_of::<FlatVertex>() as u32,
                    };
                    state.cmd_list.SetPipelineState(&state.flat_pso);
                    state.cmd_list.IASetVertexBuffers(0, Some(&[fv]));
                    state.cmd_list.DrawInstanced(flat_verts.len() as u32, 1, 0, 0);
                }
                let to_copy = D3D12_RESOURCE_BARRIER {
                    Type: D3D12_RESOURCE_BARRIER_TYPE_TRANSITION, Flags: D3D12_RESOURCE_BARRIER_FLAG_NONE,
                    Anonymous: D3D12_RESOURCE_BARRIER_0 {
                        Transition: std::mem::ManuallyDrop::new(D3D12_RESOURCE_TRANSITION_BARRIER {
                            pResource: std::mem::transmute_copy(&state.slots[0].backbuffer), Subresource: D3D12_RESOURCE_BARRIER_ALL_SUBRESOURCES,
                            StateBefore: D3D12_RESOURCE_STATE_RENDER_TARGET, StateAfter: D3D12_RESOURCE_STATE_COPY_SOURCE,
                        }),
                    },
                };
                state.cmd_list.ResourceBarrier(&[to_copy]);
                let dst_loc = D3D12_TEXTURE_COPY_LOCATION {
                    pResource: std::mem::transmute_copy(&rb_buf),
                    Type: D3D12_TEXTURE_COPY_TYPE_PLACED_FOOTPRINT,
                    Anonymous: D3D12_TEXTURE_COPY_LOCATION_0 {
                        PlacedFootprint: D3D12_PLACED_SUBRESOURCE_FOOTPRINT {
                            Offset: 0,
                            Footprint: D3D12_SUBRESOURCE_FOOTPRINT {
                                Format: DXGI_FORMAT_R8G8B8A8_UNORM, Width: 640, Height: 360, Depth: 1, RowPitch: row_pitch,
                            },
                        },
                    },
                };
                let src_loc = D3D12_TEXTURE_COPY_LOCATION {
                    pResource: std::mem::transmute_copy(&state.slots[0].backbuffer),
                    Type: D3D12_TEXTURE_COPY_TYPE_SUBRESOURCE_INDEX,
                    Anonymous: D3D12_TEXTURE_COPY_LOCATION_0 { SubresourceIndex: 0 },
                };
                state.cmd_list.CopyTextureRegion(&dst_loc, 0, 0, 0, &src_loc, None);
                let to_present = D3D12_RESOURCE_BARRIER {
                    Type: D3D12_RESOURCE_BARRIER_TYPE_TRANSITION, Flags: D3D12_RESOURCE_BARRIER_FLAG_NONE,
                    Anonymous: D3D12_RESOURCE_BARRIER_0 {
                        Transition: std::mem::ManuallyDrop::new(D3D12_RESOURCE_TRANSITION_BARRIER {
                            pResource: std::mem::transmute_copy(&state.slots[0].backbuffer), Subresource: D3D12_RESOURCE_BARRIER_ALL_SUBRESOURCES,
                            StateBefore: D3D12_RESOURCE_STATE_COPY_SOURCE, StateAfter: D3D12_RESOURCE_STATE_PRESENT,
                        }),
                    },
                };
                state.cmd_list.ResourceBarrier(&[to_present]);
                state.cmd_list.Close().unwrap();
                queue.ExecuteCommandLists(&[Some(state.cmd_list.cast().unwrap())]);
                state.fence_counter += 1;
                queue.Signal(&state.fence, state.fence_counter).unwrap();
                state.wait_fence(state.fence_counter);

                let mut mapped: *mut c_void = null_mut();
                rb_buf.Map(0, None, Some(&mut mapped)).unwrap();
                let bytes = std::slice::from_raw_parts(mapped as *const u8, rb_bytes as usize);
                let mut lit_left_outer = 0usize; // x in [20..250): unoccluded in both scaled & unscaled
                let mut lit_seam_left = 0usize;  // x in [260..316): MUST be visible ONLY when scaled (unscaled reads wall at >=256!)
                let mut lit_right_mid = 0usize;  // x in [324..508): MUST be occluded (0 lit)
                let mut lit_right_oob = 0usize;  // x in [516..620): MUST be occluded (0 lit; unscaled reads OOB 0 = sky!)
                for y in 150..210usize {
                    for x in 20..620usize {
                        let off = y * (row_pitch as usize) + x * 4;
                        let s = bytes[off] as u64 + bytes[off + 1] as u64 + bytes[off + 2] as u64;
                        if s >= 12 {
                            if x < 250 { lit_left_outer += 1; }
                            else if (260..316).contains(&x) { lit_seam_left += 1; }
                            else if (324..508).contains(&x) { lit_right_mid += 1; }
                            else if x >= 516 { lit_right_oob += 1; }
                        }
                    }
                }
                rb_buf.Unmap(0, None);
                assert!(lit_left_outer > 200, "{shader_name}: left unoccluded zone must render (lit={lit_left_outer})");
                assert!(lit_seam_left > 100, "{shader_name}: x=[260..316) must map to depth x=[208..252) (sky) and stay visible (lit={lit_seam_left})");
                assert_eq!(lit_right_mid, 0, "{shader_name}: x=[324..508) must map to depth wall and be fully culled");
                assert_eq!(lit_right_oob, 0, "{shader_name}: x=[516..620) must map to depth [412..496) wall without OOB leak");
            }
        }

        // Part 3: Verify DEPTH_SRV_CACHE_SLOTS (16) ring wrap-around with per-slot GPU fence tracking
        let mut extra_depths: Vec<ID3D12Resource> = Vec::new();
        for i in 0..(DEPTH_SRV_CACHE_SLOTS + 4) {
            let mut d_opt: Option<ID3D12Resource> = None;
            unsafe {
                device.CreateCommittedResource(
                    &heap, D3D12_HEAP_FLAG_NONE, &depth_desc,
                    D3D12_RESOURCE_STATE_PIXEL_SHADER_RESOURCE, Some(&clear), &mut d_opt,
                )
            }.unwrap();
            let d = d_opt.unwrap();
            let p = ActiveDepthPick {
                res_ptr: d.as_raw() as usize,
                width: 512,
                height: 288,
                tex_format: DXGI_FORMAT_R32G8X24_TYPELESS.0 as u32,
                srv_format: DXGI_FORMAT_R32_FLOAT_X8X24_TYPELESS,
                barrier_after: psr_state,
            };
            let (_, slot_i) = state.resolve_depth_srv_slot(&device, p).expect("resolve ring slot");
            unsafe {
                state.fence_counter += 1;
                queue.Signal(&state.fence, state.fence_counter).unwrap();
                state.depth_srv_fence[slot_i] = state.fence_counter;
            }
            if i == DEPTH_SRV_CACHE_SLOTS {
                // Slot 0 was reused safely after waiting on its recorded fence
                assert_eq!(slot_i, 1, "Ring must wrap cleanly across DEPTH_SRV_CACHE_SLOTS=16");
            }
            extra_depths.push(d);
        }
        state.wait_idle();
        drop(extra_depths);

        drop(state);
        unsafe {
            let _ = DestroyWindow(hwnd);
            let _ = UnregisterClassW(PCWSTR(class_name.as_ptr()), None);
        }
    }
}
