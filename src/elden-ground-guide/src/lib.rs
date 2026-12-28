//! Small native world-marker backend. No save, inventory, quest or player-pose writes.
//! Engine calls occur only in ChrIns_PostPhysics, following the pinned debug-line example.
//! The DLL stays loaded until process exit; disabling the producer stops all submissions.
use std::{
    collections::HashMap, fs::{self, File}, io::{Read, Write}, path::PathBuf,
    sync::{Arc, Mutex, RwLock, atomic::{AtomicBool, Ordering}},
    time::{Duration, Instant, SystemTime, UNIX_EPOCH},
};
use eldenring::{
    cs::{CSCamera, CSWorldGeomMan, CSHavokMan, CSMenuManImp, CSTaskGroupIndex, CSTaskImp, CSEzDraw, EzDrawFillMode, PlayerIns, RendMan, WorldChrMan},
    fd4::FD4TaskData, position::{HavokPosition, PositionDelta},
};
use fromsoftware_shared::{F32Vector4, FromStatic, SharedTaskImpExt, Triangle};
use serde::{Deserialize, Serialize};
use sha2::{Digest, Sha256};
mod navigation;
mod display_surface;
mod route_visuals;
mod dx12_renderer;
mod hud_launcher;
#[cfg(feature = "ngp-randomizer")]
mod ngp_randomizer;
mod memory_telemetry;

const BUILD: &str = "1A3547101327F65D0C76DA2F9190AC0AA66871EA42BAE2AECC61E11A8B597891";
// 2.7.2.0 (Steam 2026-10-20): bug-fix patch, data unchanged; RVAs via the vendored fromsoftware-rs bundle RVAS_2720.
const BUILD_2720: &str = "F9118FEA2CFD8FA3901E8060BFADB1552CB2471771DED8A5B662C4E298FFB328";
const PIPE: &str = r"\\.\pipe\EldenGuideWorldMarkers-v45";
const MAX_PAYLOAD: usize = 262144;
static STOP: AtomicBool = AtomicBool::new(false);

#[derive(Clone, Debug, Deserialize, Serialize)]
#[serde(rename_all="camelCase")]
pub struct RouteBounds{pub min:[f32;3],pub max:[f32;3]}
impl RouteBounds{fn contains(&self,p:[f32;3])->bool{(0..3).all(|i|p[i]>=self.min[i]&&p[i]<=self.max[i])}}
#[derive(Clone, Debug, Deserialize, Serialize)]
pub struct Target { #[serde(default)]pub bounds:Option<RouteBounds>, pub id:String, pub map:String, pub position:[f32;3], #[serde(default)] pub kind:String }
#[derive(Clone, Debug, Deserialize, Serialize)]
#[serde(rename_all="camelCase")]
pub struct Annotation {pub id:String,pub map:String,pub position:[f32;3],pub source:String,pub schedule:String,pub state_known:bool,#[serde(default)]pub goal_id:Option<String>}
impl Annotation{fn valid(&self)->bool{self.id.len()<=512&&valid_map(&self.map)&&finite(self.position)&&self.position.iter().all(|v|v.abs()<50000.)&&["fixed","enemy_drop","asset_drop","unknown_drop"].contains(&self.source.as_str())&&["current","later","unlisted"].contains(&self.schedule.as_str())}}
#[derive(Clone,Debug,Deserialize,Serialize)]
#[serde(rename_all="camelCase")]
pub struct Spring {pub id:String,pub map:String,pub position:[f32;3],pub jump_parameter:f32,pub radius:f32}
#[derive(Clone,Debug,Deserialize,Serialize)]pub struct Ladder{pub id:String,pub map:String,pub from:[f32;3],pub to:[f32;3]}

#[derive(Clone,Debug,Deserialize,Serialize)]pub struct Lift{pub id:String,pub map:String,pub from:[f32;3],pub to:[f32;3],pub state:String}

#[derive(Clone, Debug, Deserialize, Serialize)]
#[serde(rename_all="camelCase")]
pub struct OfflineRoute {pub goal_id:String,pub map:String,pub target:[f32;3],pub points:Vec<[f32;3]>,#[serde(default)]pub revision:u64,#[serde(default)]pub search_ms:f64,#[serde(default)]pub actions:Vec<RouteAction>}
#[derive(Clone,Debug,Deserialize,Serialize)]pub struct RouteAction{pub from:[f32;3],pub to:[f32;3],pub kind:String,#[serde(default,rename="nonRule")]pub non_rule:bool}

#[derive(Clone, Debug, Deserialize, Serialize)]
#[serde(rename_all="camelCase")]
pub struct Control {
    #[serde(default)]pub local_navigation:bool,
    #[serde(default)]pub water_surface_cues:bool,
    #[serde(default)]pub trial_route:Option<OfflineRoute>,
    #[serde(default)]pub combat_hidden:bool,
    pub schema:u32, pub session:String, pub sequence:u64, pub enabled:bool, pub mode:String,
    pub anchor_revision:u64, pub depth_mode:Option<u32>, pub ray_filter:u32,
    pub width:f32, pub offset:f32, pub yaw_offset:f32,
    pub ray_above:f32, pub ray_below:f32, pub max_surface_delta:f32, pub probe_base_y:f32,
    pub targets:Vec<Target>,
    #[serde(default)]pub annotations:Vec<Annotation>,
    #[serde(default="arrow_scale")]pub arrow_scale:f32,
    #[serde(default)]pub route_maps:Vec<String>,
    #[serde(default="arrow_count")]pub arrow_count:usize,
    #[serde(default)]pub path_dots:bool,
    #[serde(default="default_route_style")]pub route_style:String,
    #[serde(default,skip_serializing_if="Option::is_none")]pub route_visual_style:Option<String>,
    #[serde(default)]pub springs:Vec<Spring>,
    #[serde(default)]pub ladders:Vec<Ladder>,
    #[serde(default)]pub lifts:Vec<Lift>,
    #[serde(default)]pub offline_route:Option<OfflineRoute>,
    #[serde(default="default_dx12")]pub dx12_instanced:bool,
}
fn default_dx12()->bool{true}
fn default_route_style()->String{"cyan_arrows".into()}
fn arrow_scale()->f32{0.55}
fn arrow_count()->usize{navigation::DEFAULT_ARROW_COUNT}
impl Control {
    pub fn valid(&self)->bool {
        self.trial_route.as_ref().is_none_or(|r|r.points.len()<=2048&&r.points.iter().all(|p|finite(*p))&&valid_map(&r.map))&&self.offline_route.as_ref().is_none_or(|r|r.actions.len()<=128&&r.actions.iter().all(|a|finite(a.from)&&finite(a.to)&&["drop","drop_move","jump","step_jump","mount_jump","walk_gap","entrance","lift_a","lift_b","ladder","spring"].contains(&a.kind.as_str()))&&r.points.len()<=2048&&r.points.iter().all(|p|finite(*p))&&finite(r.target)&&valid_map(&r.map)) && self.schema==45 && !self.session.is_empty() && self.session.len()<=64
        && matches!(self.mode.as_str(),"probe_line"|"probe_ground"|"probe_targets"|"targets"|"off")
        && matches!(self.route_style.as_str(),"cyan_arrows"|"grace_guidance"|"grace_particles"|"starry_grace")
        && self.depth_mode.is_none_or(|n|n<=3)
        && self.width.is_finite() && (0.15..=1.5).contains(&self.width)
        && self.offset.is_finite() && (0.005..=0.15).contains(&self.offset)
        && self.yaw_offset.is_finite() && self.yaw_offset.abs()<=7.0
        && [self.ray_above,self.ray_below,self.max_surface_delta,self.probe_base_y].into_iter().all(f32::is_finite)
        && (0.1..=3.0).contains(&self.ray_above) && (0.2..=8.0).contains(&self.ray_below)
        && (0.1..=6.0).contains(&self.max_surface_delta) && self.probe_base_y.abs()<=3.0
        && self.targets.len()<=24 && self.targets.iter().all(|p| p.bounds.as_ref().is_none_or(|b|finite(b.min)&&finite(b.max)&&(0..3).all(|i|b.min[i]<=b.max[i])) && p.id.len()<=160 && valid_map(&p.map) && finite(p.position) && p.position.iter().all(|v|v.abs()<50000.0))
        && self.annotations.len()<=64&&self.annotations.iter().all(Annotation::valid)
        && self.arrow_scale.is_finite()&&(0.3..=0.8).contains(&self.arrow_scale)
        && self.route_maps.len()<=8&&self.route_maps.iter().all(|m|valid_map(m))
        && (1..=navigation::MAX_ARROW_COUNT).contains(&self.arrow_count)
        && self.springs.len()<=64&&self.springs.iter().all(|p|valid_map(&p.map)&&finite(p.position)&&p.jump_parameter.is_finite()&&(1.0..=150.0).contains(&p.jump_parameter)&&p.radius.is_finite()&&(0.1..=20.).contains(&p.radius))
        && self.lifts.len()<=64&&self.lifts.iter().all(|l|valid_map(&l.map)&&finite(l.from)&&finite(l.to)&&["unknown","moving","a","b"].contains(&l.state.as_str()))
        && self.ladders.len()<=64&&self.ladders.iter().all(|l|valid_map(&l.map)&&finite(l.from)&&finite(l.to)&&length(sub(l.from,l.to))<100.)
    }
}
fn valid_map(s:&str)->bool {let b=s.as_bytes();b.len()==12&&b[0]==b'm'&&[3,6,9].into_iter().all(|i|b[i]==b'_')&&[1,2,4,5,7,8,10,11].into_iter().all(|i|b[i].is_ascii_digit())}
fn finite(v:[f32;3])->bool {v.into_iter().all(f32::is_finite)}
fn add(a:[f32;3],b:[f32;3])->[f32;3]{[a[0]+b[0],a[1]+b[1],a[2]+b[2]]}
fn sub(a:[f32;3],b:[f32;3])->[f32;3]{[a[0]-b[0],a[1]-b[1],a[2]-b[2]]}
fn length(v:[f32;3])->f32 {(v[0]*v[0]+v[1]*v[1]+v[2]*v[2]).sqrt()}
fn hp(v:[f32;3])->HavokPosition {HavokPosition::from_xyz(v[0],v[1],v[2])}
fn arr(v:HavokPosition)->[f32;3]{[v.0,v.1,v.2]}
fn fv(v:[f32;3])->F32Vector4{F32Vector4(v[0],v[1],v[2],0.0)}
fn world_from_block(target:[f32;3],block:[f32;3],havok:[f32;3])->[f32;3]{add(havok,sub(target,block))}
fn rebase(p:[f32;3],source:&str,target:&str)->Option<[f32;3]>{
 if source==target{return Some(p);}if !valid_map(source)||!valid_map(target){return None;}
 let s:Vec<i32>=source[1..].split('_').map(str::parse).collect::<Result<_,_>>().ok()?;let t:Vec<i32>=target[1..].split('_').map(str::parse).collect::<Result<_,_>>().ok()?;
 let lod=|n:i32|if n>=16{n&15}else{n};
 if s[0]!=t[0]||!matches!(s[0],60|61)||lod(s[3])>2||lod(t[3])>2{return None;}
 let origin=|m:&[i32]|[(m[1] as f32+0.5)*(1<<lod(m[3])) as f32*256.,0.,(m[2] as f32+0.5)*(1<<lod(m[3])) as f32*256.];Some(add(p,sub(origin(&s),origin(&t))))
}

#[derive(Clone)]
struct Received { control:Control, at:Instant }
#[derive(Clone, Default, Serialize)]
#[serde(rename_all="camelCase")]
struct Status {
    annotation_count:usize,annotation_ids:Vec<String>,active_annotation_ids:Vec<String>,active_marker_style:String,water_display_arrow_count:usize,water_display_max_lift:f32,
    route_arrow_scale:f32,route_style:String,
    navigation_source:String,blocked_action:Option<RouteAction>,air_failure:String, at_ms:u128, state:String, backend:String, frames:u64, sequence:u64, mode:String,
    map:String, block:[f32;3], havok:[f32;3], forward:[f32;3],
    reference_havok:[f32;3], mounted:bool,
    hp:i32, menu_cd:u8, menu_104:u8, loading_timer:f32,
    original_depth:u32, applied_depth:u32,
    lines:usize, triangles:usize, ray_calls:usize, ray_hits:usize, rejected:usize,
    ray_none:usize, ray_out_of_band:usize, last_ray_origin:[f32;3], last_ray_hit:Option<[f32;3]>,
    anchors:Vec<[f32;3]>,goal_support:Vec<[f32;3]>,search_targets:Vec<[f32;3]>,
    route_state:String,route_coordinate_map:String,route_expanded:usize,route_points:Vec<[f32;3]>,route_target:Option<[f32;3]>,nav_ray_calls:usize,route_arrow_count:usize,non_rule_arrow_count:usize,path_dot_count:usize,action_hint:String,spring_links:usize,ladder_links:usize,lift_links:usize,
    callback_us:f64, max_callback_us:f64, frame_hz:f64, loaded_maps:Vec<String>, cached_edges:usize, traversal_links:Vec<navigation::Transition>,offline_search_ms:f64,blocked_point:Option<[f32;3]>,
    dx12_installed:bool, dx12_active:bool, dx12_hook_mode:String, dx12_format:u32, dx12_color_mode:u32, dx12_grace_tris:usize, dx12_grace_tex_native:bool, dx12_present_us:f64, dx12_presents:u64, dx12_error:String,
    dx12_depth_mode:String, dx12_depth_active:bool, dx12_depth_active_res:String,
    dx12_depth_probe_tracked:usize, dx12_depth_probe_untracked_clears:u64, dx12_depth_probe_untracked_om_binds:u64, dx12_depth_probe_last_clear_depth:f32, dx12_depth_probe:Vec<dx12_renderer::DepthProbeEntry>,
    randomizer_owner:String, randomizer_enabled:bool, randomizer_active:bool, randomizer_tier:String,
    randomizer_patched_lots:usize, randomizer_enemy_slots:usize, randomizer_samples:Vec<String>,
    randomizer_error:String, randomizer_ng_cycle:Option<u32>, randomizer_rules_path:String,
}
#[derive(Clone)]
struct Anchor {map:String,block:[f32;3],direction:[f32;3],revision:u64,session:String}
#[derive(Default)]
struct Runtime {local_index:usize,local_revision:u64,local_identity:String,using_offline:bool,fine_search:bool,fine_goal:String,held_cues:Vec<([f32;3],[f32;3])>,held_at:Option<Instant>,held_origin:[f32;3],held_goal:String,was_airborne:bool,landing_until:Option<Instant>,last_mount_offset:Option<[f32;3]>,walk_cache:HashMap<[i32;6],(bool,u64)>,air_failure:String,live_actions:HashMap<[i32;6],RouteAction>,offline_actions:Vec<RouteAction>,air_cache:HashMap<[i32;6],(bool,u64)>,anchor:Option<Anchor>, frames:u64, last:Option<Instant>, max_us:f64,route:Option<navigation::Search>,route_key:String,route_built:Option<Instant>,route_path:Vec<[f32;3]>,route_target:Option<[f32;3]>,route_expanded:usize,spring_work:Vec<(Spring,[f32;3])>,spring_links:Vec<navigation::Transition>,springs_prepared:bool,rejoin_suffixes:Vec<Vec<[f32;3]>>,player_trail:Vec<[f32;3]>,offline_revision:u64,blocked_frames:usize,loaded_signature:String,edge_cache:HashMap<[i32;6],(Option<[f32;3]>,u64)>,#[cfg(feature = "ngp-randomizer")] ngp_rand:Option<ngp_randomizer::NgpRandomizerRuntime>}

fn log(path:&PathBuf,event:&str){let _=fs::OpenOptions::new().create(true).append(true).open(path.join("native-events.log")).and_then(|mut f|writeln!(f,"{} {}",SystemTime::now().duration_since(UNIX_EPOCH).unwrap_or_default().as_millis(),event));}
fn publish(status:&Arc<Mutex<Status>>,value:Status){if let Ok(mut s)=status.try_lock(){*s=value;}}

fn pipe_reader(input:Arc<RwLock<Option<Received>>>,root:PathBuf){
    loop {
        match File::open(PIPE) {
            Ok(mut pipe)=>{
                log(&root,"producer connected");
                let mut session=String::new();let mut sequence=0;
                loop {
                    let mut len=[0u8;4];if pipe.read_exact(&mut len).is_err(){break;}
                    let len=u32::from_le_bytes(len) as usize;if len==0||len>MAX_PAYLOAD{log(&root,"invalid packet length");break;}
                    let mut bytes=vec![0u8;len];if pipe.read_exact(&mut bytes).is_err(){break;}
                    let Ok(control)=serde_json::from_slice::<Control>(&bytes)else{log(&root,"invalid JSON");break;};
                    if !control.valid(){log(&root,"rejected control contract");break;}
                    if session==control.session&&control.sequence<=sequence{continue;}
                    session=control.session.clone();sequence=control.sequence;
                    if let Ok(mut slot)=input.write(){*slot=Some(Received{control,at:Instant::now()});}
                }
                if let Ok(mut slot)=input.write(){*slot=None;}
                log(&root,"producer disconnected; marker input cleared");
            },Err(_)=>{}
        }
        std::thread::sleep(Duration::from_millis(300));
    }
}

fn ray(player:&PlayerIns,p:[f32;3],control:&Control,status:&mut Status)->Option<[f32;3]>{
    status.ray_calls+=1;
    let phys=unsafe{CSHavokMan::instance()}.ok()?;
    let origin=hp(add(p,[0.0,control.ray_above,0.0]));status.last_ray_origin=arr(origin);
    let Some(hit)=phys.phys_world.cast_ray(control.ray_filter,&origin,PositionDelta(0.0,-control.ray_below,0.0),player)else{status.ray_none+=1;return None;};
    let hit=arr(hit);
    status.last_ray_hit=Some(hit);
    if !finite(hit)||(hit[1]-p[1]).abs()>control.max_surface_delta||(hit[0]-p[0]).abs()>0.08||(hit[2]-p[2]).abs()>0.08{status.ray_out_of_band+=1;return None;}
    status.ray_hits+=1;Some(hit)
}
fn line(draw:&mut CSEzDraw,a:[f32;3],b:[f32;3],s:&mut Status){draw.draw_line(&hp(a),&hp(b));s.lines+=1;}
fn triangle(draw:&mut CSEzDraw,a:[f32;3],b:[f32;3],c:[f32;3],s:&mut Status){
    // The API takes origin + edge vectors, not three absolute vertices.
    draw.draw_triangle(&Triangle{origin:fv(a),edge1:fv(sub(b,a)),edge2:fv(sub(c,a))});
    draw.draw_triangle(&Triangle{origin:fv(a),edge1:fv(sub(c,a)),edge2:fv(sub(b,a))});s.triangles+=2;
}
fn ground_arrow(draw:&mut CSEzDraw,player:&PlayerIns,center:[f32;3],direction:[f32;3],control:&Control,s:&mut Status){
    let d=[direction[0],0.0,direction[2]];let side=[-d[2],0.0,d[0]];let w=control.width;
    let layout=[(-0.7,-0.25),(-0.7,0.25),(0.05,-0.25),(0.05,0.25),(0.05,-0.65),(0.05,0.65),(0.85,0.0)];
    let mut points=Vec::new();
    for (forward,right) in layout{
        let scale=control.arrow_scale;
        let point=add(center,[(d[0]*forward+side[0]*right*w)*scale,d[1]*forward*scale,(d[2]*forward+side[2]*right*w)*scale]);
        let Some(hit)=ray(player,point,control,s)else{s.rejected+=1;return;};
        points.push(add(hit,[0.0,control.offset,0.0]));
    }
    let low=points.iter().map(|p|p[1]).fold(f32::INFINITY,f32::min);let high=points.iter().map(|p|p[1]).fold(f32::NEG_INFINITY,f32::max);
    if high-low>0.55{s.rejected+=1;return;}
    triangle(draw,points[0],points[1],points[3],s);triangle(draw,points[0],points[3],points[2],s);triangle(draw,points[4],points[5],points[6],s);
    s.anchors.push(points[6]);
}
fn ground_ring(draw:&mut CSEzDraw,player:&PlayerIns,center:[f32;3],control:&Control,s:&mut Status){
    let Some(base)=ray(player,center,control,s)else{s.rejected+=1;return;};
    let mut points=Vec::new();
    for n in 0..16 {let a=n as f32*std::f32::consts::TAU/16.0;let p=add(base,[a.cos()*0.45,0.0,a.sin()*0.45]);
        let Some(p)=ray(player,p,control,s)else{s.rejected+=1;return;};
        if (p[1]-base[1]).abs()>0.35{s.rejected+=1;return;}points.push(add(p,[0.0,control.offset,0.0]));
    }
    for n in 0..16 {line(draw,points[n],points[(n+1)%16],s);}
    // Small crossed world diamonds identify the grounded target even in short grass.
    // They are world icons, distinct from the ground ring, and use the same depth state.
    let mid=add(base,[0.0,1.0,0.0]);let top=add(mid,[0.0,0.3,0.0]);let bottom=add(mid,[0.0,-0.3,0.0]);
    for side in [[0.2,0.0,0.0],[0.0,0.0,0.2]]{let left=sub(mid,side);let right=add(mid,side);triangle(draw,top,left,right,s);triangle(draw,bottom,right,left,s);}
    s.anchors.push(base);
}
fn sphere_vertex(center:[f32;3],radius:f32,latitude:f32,longitude:f32)->[f32;3]{add(center,[radius*latitude.cos()*longitude.cos(),radius*latitude.sin(),radius*latitude.cos()*longitude.sin()])}
fn sphere_face(draw:&mut CSEzDraw,a:[f32;3],b:[f32;3],c:[f32;3],s:&mut Status){draw.draw_triangle(&Triangle{origin:fv(a),edge1:fv(sub(b,a)),edge2:fv(sub(c,a))});s.triangles+=1;}
fn active_annotation(a:&Annotation,goal:Option<&str>)->bool{a.state_known&&a.goal_id.as_deref().is_some_and(|id|Some(id)==goal)}
// Claude 2026-10-28 (user 14:5x: "当前拾取目标修改为红色……非常不明显，好像是颜色叠加上去，红色被覆盖了").
// EzDraw colours reach the screen strongly amplified (game HDR exposure/tone stage plus the user's HDR boost), so a
// small channel can be driven to clipping. In the feedback captures teal route arrows (.50,.78,.76) arrive white,
// orange non-rule arrows (1,.55,.12) yellow, blue current diamonds (.12,.48,1) 00ffff, and the old active red (1,.08,.06) arrived as solid
// ffff00 yellow with only its partly covered rim pixels still red (20261027-222431, Crystal Tunnel). It was also the
// same 0.18 m diamond as every other marker, centred 1.03 m over the item: inside the 0.95 m walk-arrow band where the
// route ends, right over the item's own glow. The active marker is therefore pure red with exactly zero green/blue (no
// per-channel gain can push it towards yellow/white), opaque, inside a black frame (0 stays 0 at any exposure) that
// never overlaps the red fill (no depth-write/draw-order assumption), and it is submitted after every other annotation.
// Shape (user 2026-10-28 "Small diamond, pure red"): the red fill is the same small diamond as before (same radius and
// centre over the item); only the colour, the black band around it and the submission order change.
// Current-section markers (user 2026-10-28 "改成纯蓝加黑框"; ticket 175343: the old blue (.12,.48,1) reached the screen near white, so a listed
// item looked unlisted): pure blue (0,0,1) with zero red/green, opaque; the diamond (fixed) and triangle (enemy drop) get the same black band,
// the ring (other drops, drawn as lines) is pure blue only. Same sizes, heights and shapes as before; later/unlisted/unknown colours unchanged.
// 2026-10-29 (user 23:5x via the loadout session: "重启游戏，这个功能忽然正常了……这次的重启，这个功能又失效了", HDR settings unchanged):
// a game capture at 23:5x (Altus, bright daylight) shows the framed diamond with a white fill (pixels 255,252,251 and 255,241,240) while
// its black frame stays black and the teal route arrows are white too: the display chain also mixes channels at high exposure, so
// a full-intensity red is blown to white in bright scenes. The fill drops to a quarter of the intensity, still zero green/blue.
const ACTIVE_RED:F32Vector4=F32Vector4(0.25,0.,0.,1.);
const ACTIVE_FRAME:F32Vector4=F32Vector4(0.,0.,0.,1.);
const CURRENT_BLUE:F32Vector4=F32Vector4(0.,0.,1.,1.);
const ACTIVE_MARKER_STYLE:&str="dark_red_framed_diamond_v2";
const APPROACH_INDICATOR:&str="approach-target:";
const SUMMON_INDICATOR:&str="approach-target:summon:";
const SUMMON_GRACE_RGB:[f32;3]=[0.18,0.88,0.98];
const SUMMON_MOTE_RGB:[f32;3]=[0.32,0.95,1.00];
const ACTIVE_FRAME_SCALE:f32=1.25; // black frame = the diamond scaled about its centre
const DIAMOND:[(f32,f32);4]=[(0.,1.),(0.8,0.),(0.,-1.),(-0.8,0.)];
const TRIANGLE:[(f32,f32);3]=[(0.,1.),(1.,-0.7),(-1.,-0.7)];
fn marker_radius(distance:f32)->f32{(distance*0.006).clamp(0.18,0.48)}
fn annotation_color(a:&Annotation,goal:Option<&str>)->F32Vector4{
 if !a.state_known{return F32Vector4(0.55,0.6,0.68,0.9);}
 if active_annotation(a,goal){return ACTIVE_RED;}
 match a.schedule.as_str(){"current"=>CURRENT_BLUE,"later"=>F32Vector4(1.,0.62,0.06,0.95),_=>F32Vector4(0.9,0.94,1.,0.9)}
}
#[derive(Clone,Copy,Debug,PartialEq)]
enum MarkPrim{Face([f32;3],[f32;3],[f32;3]),Line([f32;3],[f32;3])}
struct MarkBatch{color:F32Vector4,prims:Vec<MarkPrim>}
#[derive(Default)]
struct MarkPlan{batches:Vec<MarkBatch>,ids:Vec<String>,active_ids:Vec<String>,active_pin:Option<[f32;3]>,summon_beacons:Vec<[f32;3]>}
fn marker_right(reference:[f32;3],center:[f32;3])->[f32;3]{let toward=sub(reference,center);let norm=(toward[0]*toward[0]+toward[2]*toward[2]).sqrt().max(0.001);[toward[2]/norm,0.,-toward[0]/norm]}
// Inactive shapes: same vertices and submission order as before this change.
fn annotation_shape(source:&str,center:[f32;3],right:[f32;3],radius:f32)->Vec<MarkPrim>{
 let point=|x:f32,y:f32|add(center,[right[0]*x*radius,y*radius,right[2]*x*radius]);
 if source=="fixed"{
  let top=point(0.,1.);let left=point(-0.8,0.);let bottom=point(0.,-1.);let right=point(0.8,0.);
  vec![MarkPrim::Face(top,left,bottom),MarkPrim::Face(top,bottom,right),MarkPrim::Face(top,bottom,left),MarkPrim::Face(top,right,bottom)]
 }else if source=="enemy_drop"{
  let top=point(0.,1.);let left=point(-1.,-0.7);let right=point(1.,-0.7);vec![MarkPrim::Face(top,left,right),MarkPrim::Face(top,right,left)]
 }else{
  (0..12).map(|i|{let a=i as f32*std::f32::consts::TAU/12.;let b=(i+1) as f32*std::f32::consts::TAU/12.;MarkPrim::Line(point(a.cos(),a.sin()),point(b.cos(),b.sin()))}).collect()
 }
}
// Opaque convex polygon (fan fill, given colour) plus a black band around it: the polygon scaled about the marker centre, which lies
// inside it. The band quads lie outside every fill edge, so the two never overlap whatever the engine's depth-write and blend order are.
// Both windings are submitted, as for the old diamond.
fn push_framed_poly(plan:&mut MarkPlan,center:[f32;3],right:[f32;3],radius:f32,poly:&[(f32,f32)],fill_color:F32Vector4){
 let point=|(x,y):(f32,f32),scale:f32|add(center,[right[0]*x*radius*scale,y*radius*scale,right[2]*x*radius*scale]);
 let inner:Vec<[f32;3]>=poly.iter().map(|v|point(*v,1.)).collect();let outer:Vec<[f32;3]>=poly.iter().map(|v|point(*v,ACTIVE_FRAME_SCALE)).collect();
 let n=poly.len();let mut frame=Vec::with_capacity(4*n);
 for i in 0..n{let j=(i+1)%n;for f in [[inner[i],outer[i],outer[j]],[inner[i],outer[j],inner[j]]]{frame.push(MarkPrim::Face(f[0],f[1],f[2]));frame.push(MarkPrim::Face(f[0],f[2],f[1]));}}
 let mut fill=Vec::with_capacity(2*n);
 // quads keep the earlier diamond triangulation (0,1,3)+(1,2,3); other convex polygons are fanned from vertex 0
 let tris:Vec<(usize,usize,usize)>=if n==4{vec![(0,1,3),(1,2,3)]}else{(1..n-1).map(|k|(0,k,k+1)).collect()};
 for (a,b,c) in tris{fill.push(MarkPrim::Face(inner[a],inner[b],inner[c]));fill.push(MarkPrim::Face(inner[a],inner[c],inner[b]));}
 plan.batches.push(MarkBatch{color:ACTIVE_FRAME,prims:frame});plan.batches.push(MarkBatch{color:fill_color,prims:fill});
}
fn annotation_plan(block:[f32;3],reference:[f32;3],plan_map:&str,c:&Control)->MarkPlan{
 let goal=c.targets.first().map(|t|t.id.as_str());let mut plan=MarkPlan::default();let mut active=vec![];
 for a in &c.annotations{
  let Some(p)=rebase(a.position,&a.map,plan_map)else{continue;};let distance=length(sub(p,block));if distance>80.{continue;}
  plan.ids.push(a.id.clone());
  if active_annotation(a,goal){plan.active_ids.push(a.id.clone());active.push((a,p,distance));continue;}
  let radius=marker_radius(distance);let center=add(world_from_block(p,block,reference),[0.,0.85+radius,0.]);let right=marker_right(reference,center);
  let color=annotation_color(a,goal);let current=a.state_known&&a.schedule=="current";
  match a.source.as_str(){
   "fixed" if current=>push_framed_poly(&mut plan,center,right,radius,&DIAMOND,color),
   "enemy_drop" if current=>push_framed_poly(&mut plan,center,right,radius,&TRIANGLE,color),
   _=>plan.batches.push(MarkBatch{color,prims:annotation_shape(&a.source,center,right,radius)}),
  }
 }
 // Active ones last, same small diamond as before at the same size/height; the real target's diamond is the very last.
 // Boss pre-fight NPC summon signs (ticket 20261128-152705-c4bf8595) render as shifted-color native Grace beacons
 // (s26041_a + s10020_a + s10091_a) instead of flat red diamonds.
 active.sort_by_key(|(a,_,_)|!a.id.starts_with(APPROACH_INDICATOR));
 for (a,p,distance) in active{
  if a.id.starts_with(SUMMON_INDICATOR){
   let base=world_from_block(p,block,reference);
   if !plan.summon_beacons.iter().any(|b|(b[0]-base[0]).hypot(b[2]-base[2])<0.35){
    plan.summon_beacons.push(base);
   }
   continue;
  }
  let radius=marker_radius(distance);let center=add(world_from_block(p,block,reference),[0.,0.85+radius,0.]);
  push_framed_poly(&mut plan,center,marker_right(reference,center),radius,&DIAMOND,ACTIVE_RED);
  if !a.id.starts_with(APPROACH_INDICATOR){plan.active_pin=Some(center);}
 }
 plan
}
pub(crate) fn emit_summon_grace_beacon(pkt:&mut dx12_renderer::FramePacket,base:[f32;3],s:&mut Status){
 if !finite(base){return;}
 // Reverse-engineered native Site of Grace summon beacon (f000006101.fxr, ticket 20261130-154432-b92ea6b4):
 // 1) Soft azure ground pool & outer halo cast onto the summon sign floor (kind=8.0, 2 quads)
 emit_grace_mote(pkt,add(base,[0.0,0.025,0.0]),1.13,0.62,SUMMON_GRACE_RGB,8.0,[0.0,0.0,0.0,0.0],s);
 emit_grace_mote(pkt,add(base,[0.0,0.032,0.0]),0.37,0.42,SUMMON_MOTE_RGB,8.0,[0.0,0.0,0.0,0.0],s);
 // 2) Subtle horizontal 4-point Site-of-Grace star glints (s10091_a, kind=2.0, 2 quads drawn behind the humanity core)
 emit_grace_mote(pkt,add(base,[0.0,0.43,0.0]),1.9,0.25,SUMMON_GRACE_RGB,2.0,[0.0,0.02,0.0,0.02],s);
 emit_grace_mote(pkt,add(base,[0.0,0.52,0.0]),4.3,0.17,SUMMON_MOTE_RGB,2.0,[0.0,0.03,0.0,0.03],s);
 // 3) Multi-layer floating Site-of-Grace humanity sprite + s31261_a curling spirit-cyan flame crown (kind=7.0, 3 quads; SRC_ALPHA/INV_SRC_ALPHA carves dark core)
 emit_grace_mote(pkt,add(base,[0.0,0.47,0.0]),0.71,0.42,SUMMON_GRACE_RGB,7.0,[0.0,0.0,0.0,0.0],s);
 emit_grace_mote(pkt,add(base,[0.0,0.48,0.0]),2.19,0.38,SUMMON_GRACE_RGB,7.0,[0.0,0.0,0.0,0.0],s);
 emit_grace_mote(pkt,add(base,[0.0,0.49,0.0]),3.67,0.35,SUMMON_MOTE_RGB,7.0,[0.0,0.0,0.0,0.0],s);
 // 4) Delicate rising native Grace star-dust embers (s10020_a, kind=1.0, 12 quads)
 for i in 0..12{
  let fi=i as f32;
  let ang=fi*2.3999632;
  let rad=0.055+(fi%4.0)*0.030;
  let y0=0.16+(fi/12.0)*0.66;
  let mpos=add(base,[ang.cos()*rad,y0,ang.sin()*rad]);
  let mr=0.026+(fi%3.0)*0.007;
  emit_grace_mote(pkt,mpos,fi*1.73+0.5,mr,SUMMON_MOTE_RGB,1.0,[0.0,0.30,0.0,0.18],s);
 }
}
enum DrawSink<'a> {
    Ez(&'a mut CSEzDraw),
    Dx(&'a mut dx12_renderer::FramePacket),
}

fn dx12_annotation_color(c: F32Vector4) -> ([f32; 4], bool) {
    // Translate CSEzDraw HDR-attenuated colors into clean post-tonemap sRGB colors for DX12 overlay
    if c == ACTIVE_RED {
        ([0.95, 0.08, 0.08, 1.0], true)
    } else if c == ACTIVE_FRAME {
        ([0.0, 0.0, 0.0, 1.0], false)
    } else if c == CURRENT_BLUE {
        ([0.15, 0.48, 1.0, 1.0], false)
    } else {
        ([c.0, c.1, c.2, c.3], false)
    }
}

fn collectible_annotations(draw:&mut DrawSink,block:[f32;3],reference:[f32;3],plan_map:&str,c:&Control,s:&mut Status){
 let plan=annotation_plan(block,reference,plan_map,c);
 match draw {
  DrawSink::Ez(ez)=>{
   for batch in &plan.batches{ez.set_color(&batch.color);for prim in &batch.prims{match *prim{MarkPrim::Face(p,q,r)=>sphere_face(ez,p,q,r,s),MarkPrim::Line(p,q)=>line(ez,p,q,s)}}}
  }
  DrawSink::Dx(pkt)=>{
   // Draw active target's black frame + red fill in flat_top_tris (DepthFunc=ALWAYS) so it always pops above route arrows
   let active_batch_start = if plan.active_ids.is_empty() { plan.batches.len() } else { plan.batches.len().saturating_sub(plan.active_ids.len() * 2) };
   for (bi, batch) in plan.batches.iter().enumerate() {
    let (col, is_active_red) = dx12_annotation_color(batch.color);
    let top = bi >= active_batch_start || is_active_red;
    let dst_tris = if top { &mut pkt.flat_top_tris } else { &mut pkt.flat_tris };
    // plan.batches submits both windings for CSEzDraw; CULL_MODE_NONE only needs every even triangle
    let mut face_idx = 0usize;
    for prim in &batch.prims {
     match *prim {
      MarkPrim::Face(p,q,r)=>{
       if face_idx % 2 == 0 {
        dst_tris.push(dx12_renderer::FlatVertex{pos:p,color:col});
        dst_tris.push(dx12_renderer::FlatVertex{pos:q,color:col});
        dst_tris.push(dx12_renderer::FlatVertex{pos:r,color:col});
        s.triangles+=1;
       }
       face_idx+=1;
      }
      MarkPrim::Line(p,q)=>{
       pkt.lines.push(dx12_renderer::FlatVertex{pos:p,color:col});
       pkt.lines.push(dx12_renderer::FlatVertex{pos:q,color:col});
       s.lines+=1;
      }
     }
    }
   }
   for &base in &plan.summon_beacons {
    emit_summon_grace_beacon(pkt, base, s);
   }
  }
 }
 s.annotation_count+=plan.ids.len();s.annotation_ids.extend(plan.ids);s.active_annotation_ids.extend(plan.active_ids);
 if plan.active_pin.is_some(){s.active_marker_style=ACTIVE_MARKER_STYLE.into();}
}
fn world_ball(draw:&mut CSEzDraw,center:[f32;3],radius:f32,s:&mut Status){
 for band in 0..4{
  let low=-std::f32::consts::FRAC_PI_2+band as f32*std::f32::consts::PI/4.;let high=low+std::f32::consts::PI/4.;
  let light=0.65+band as f32*0.1;draw.set_color(&F32Vector4(0.38*light,0.58*light,0.60*light,0.42));
  for segment in 0..8{let a=segment as f32*std::f32::consts::TAU/8.;let b=(segment+1) as f32*std::f32::consts::TAU/8.;
   let p=sphere_vertex(center,radius,low,a);let q=sphere_vertex(center,radius,low,b);let r=sphere_vertex(center,radius,high,b);let t=sphere_vertex(center,radius,high,a);
   if band>0{sphere_face(draw,p,r,q,s);}if band<3{sphere_face(draw,p,t,r,s);}
  }
 }s.path_dot_count+=1;draw.set_color(&F32Vector4(0.38,0.58,0.60,0.38));
}
fn route_arrow_mesh(center:[f32;3],direction:[f32;3])->Vec<[[f32;3];3]>{
 let len=length(direction);if len<0.01{return vec![];}let d=direction.map(|x|x/len);
 let h=d[0].hypot(d[2]);let side=if h>0.01{[-d[2]/h,0.,d[0]/h]}else{[1.,0.,0.]};
 let up=[d[1]*side[2]-d[2]*side[1],d[2]*side[0]-d[0]*side[2],d[0]*side[1]-d[1]*side[0]];
 let tip=add(center,d.map(|x|x*0.38));let tail=add(center,d.map(|x|-x*0.25));let notch=add(center,d.map(|x|-x*0.06));let mut faces=vec![];
 for axis in [side,up]{let left=add(tail,axis.map(|x|x*0.13));let right=sub(tail,axis.map(|x|x*0.13));for f in [[tip,left,notch],[tip,notch,right]]{faces.push(f);faces.push([f[0],f[2],f[1]]);}}
 faces
}
fn scaled_route_arrow_mesh(center:[f32;3],direction:[f32;3],scale:f32)->Vec<[[f32;3];3]>{
 route_arrow_mesh(center,direction).into_iter().map(|f|f.map(|p|add(center,sub(p,center).map(|v|v*scale)))).collect()
}
fn world_route_arrow(draw:&mut DrawSink,center:[f32;3],direction:[f32;3],scale:f32,s:&mut Status){world_route_arrow_colored(draw,center,direction,scale,false,s)}
// Claude 2026-10-20 (user 11:49): segments whose source is not a generic rule are drawn orange (same orange as the trial preview).
const NON_RULE_ARROW:F32Vector4=F32Vector4(1.,0.55,0.12,0.8);
#[derive(Clone, Copy, Debug, PartialEq, Eq)]
enum GraceVariant {
 Ribbon,
 Particles,
 Starry,
 Visual(route_visuals::Style),
}
fn is_grace_style(c:&Control)->bool{matches!(c.route_style.as_str(),"grace_guidance"|"grace_particles"|"starry_grace")}
// A v45 HUD sends a legacy ribbon plus an optional, presentation-only style.
fn visual_style(c: &Control) -> Option<route_visuals::Style> {
 if c.route_style != "grace_guidance" { return None; }
 route_visuals::Style::parse(c.route_visual_style.as_deref()?)
}
fn grace_variant_of(c:&Control)->GraceVariant{
 if let Some(style) = visual_style(c) { return GraceVariant::Visual(style); }
 match c.route_style.as_str(){
  "grace_particles"=>GraceVariant::Particles,
  "starry_grace"=>GraceVariant::Starry,
  _=>GraceVariant::Ribbon,
 }
}
fn world_route_arrow_colored(draw:&mut DrawSink,center:[f32;3],direction:[f32;3],scale:f32,non_rule:bool,s:&mut Status){
 s.route_arrow_scale=scale;
 if non_rule{s.non_rule_arrow_count+=1;}
 match draw {
  DrawSink::Ez(ez)=>{
   if non_rule{ez.set_color(&NON_RULE_ARROW);}else{ez.set_color(&F32Vector4(0.50,0.78,0.76,0.76));}
   // route_arrow_mesh already includes both windings; submit each once.
   for f in scaled_route_arrow_mesh(center,direction,scale){sphere_face(ez,f[0],f[1],f[2],s);}
  }
  DrawSink::Dx(pkt)=>{
   if length(direction)>=0.01 && pkt.arrows.len()<dx12_renderer::MAX_ARROWS {
    let color=if non_rule{[1.0,0.55,0.12,0.92]}else{[0.22,0.90,0.92,0.86]};
    pkt.arrows.push(dx12_renderer::ArrowInstance{
     pos_scale:[center[0],center[1],center[2],scale],
     dir_pad:[direction[0],direction[1],direction[2],0.0],
     color,
    });
    s.triangles+=4;
   }
  }
 }
 s.route_arrow_count+=1;
}

// Guidance of Grace ("赐福模式") ribbon + drifting golden mote builder.
// World-locks arc-length U from route start so waves and motes never slide when walking.
struct GraceSpan {
 points: Vec<[f32; 3]>,
 // Original sample indices of walk-gap and entrance edges. Keep one
 // continuous light envelope, but never round across these anchors.
 pins: Vec<usize>,
 u_offset: f32,
 non_rule: bool,
 smooth: bool,
}
fn dot3(a: [f32; 3], b: [f32; 3]) -> f32 { a[0]*b[0] + a[1]*b[1] + a[2]*b[2] }
fn normalize3(v: [f32; 3]) -> Option<[f32; 3]> {
 let l = length(v);
 if l.is_finite() && l > 1e-5 { Some([v[0]/l, v[1]/l, v[2]/l]) } else { None }
}
fn lerp3(a: [f32; 3], b: [f32; 3], t: f32) -> [f32; 3] {
 [a[0] + (b[0]-a[0])*t, a[1] + (b[1]-a[1])*t, a[2] + (b[2]-a[2])*t]
}
fn smooth_grace_corners(pts: &[[f32; 3]]) -> Vec<[f32; 3]> {
 if pts.len() < 3 { return pts.to_vec(); }
 // Grace-mode navmesh despiker + C1 Chaikin B-spline smoother (tickets 20261124-215415/215442/215910):
 // 1) Greedy spatial decimation (~1.65 m macro-step) vaporizes 0.05..0.60 m navmesh triangle zig-zags
 //    and 180-degree backtrack spikes that caused sawtooths & billboard flips on uneven terrain.
 let mut despiked = Vec::with_capacity(pts.len());
 despiked.push(pts[0]);
 let last_idx = pts.len() - 1;
 for i in 1..last_idx {
  let prev = *despiked.last().unwrap();
  let c = pts[i];
  if length(sub(c, prev)) >= 1.65 {
   despiked.push(c);
  }
 }
 let tail = pts[last_idx];
 if despiked.len() >= 2 && length(sub(tail, *despiked.last().unwrap())) < 0.70 {
  *despiked.last_mut().unwrap() = tail;
 } else if length(sub(tail, *despiked.last().unwrap())) > 0.05 {
  despiked.push(tail);
 }

 // 2) Remove any remaining hairpin spike where prev -> c -> nxt doubles back sharply (dot < -0.25)
 let mut cleaned = Vec::with_capacity(despiked.len());
 for i in 0..despiked.len() {
  if i > 0 && i + 1 < despiked.len() {
   let prev = *cleaned.last().unwrap();
   let c = despiked[i];
   let nxt = despiked[i + 1];
   if let (Some(a), Some(b)) = (normalize3(sub(c, prev)), normalize3(sub(nxt, c))) {
    if dot3(a, b) < -0.25 && length(sub(nxt, prev)) < length(sub(c, prev)) + 0.8 {
     continue;
    }
   }
  }
  cleaned.push(despiked[i]);
 }

 // 3) 3-pass Chaikin corner-cutting -> C1-smooth sweeping B-spline curves with zero kinks
 let mut cur = cleaned;
 for _ in 0..3 {
  if cur.len() < 3 { break; }
  let mut next_pts = Vec::with_capacity(cur.len() * 2);
  next_pts.push(cur[0]);
  for i in 0..cur.len() - 1 {
   let a = cur[i];
   let b = cur[i + 1];
   if i > 0 { next_pts.push(lerp3(a, b, 0.25)); }
   if i + 1 < cur.len() - 1 { next_pts.push(lerp3(a, b, 0.75)); }
  }
  next_pts.push(*cur.last().unwrap());
  cur = next_pts;
 }
 cur
}
fn resample_grace_polyline(pts: &[[f32; 3]], spacing: f32) -> Vec<([f32; 3], f32)> {
 if pts.is_empty() { return Vec::new(); }
 let mut out = vec![(pts[0], 0.0_f32)];
 let mut acc = 0.0_f32;
 for edge in pts.windows(2) {
  let d = sub(edge[1], edge[0]);
  let len = length(d);
  if !len.is_finite() || len < 1e-4 { continue; }
  let steps = ((len / spacing).ceil() as usize).max(1);
  for k in 1..=steps {
   let t = k as f32 / steps as f32;
   let p = add(edge[0], d.map(|v| v * t));
   out.push((p, acc + len * t));
  }
  acc += len;
 }
 out
}
fn emit_grace_mote(pkt: &mut dx12_renderer::FramePacket, pos: [f32; 3], seed: f32, radius: f32, rgb: [f32; 3], kind: f32, vel: [f32; 4], s: &mut Status) {
 if !finite(pos) || pkt.grace_tris.len() + 6 > dx12_renderer::MAX_GRACE_VERTS { return; }
 let c = [rgb[0], rgb[1], rgb[2], radius];
 let v0 = dx12_renderer::GraceVertex { pos, uv: [-1.0, -1.0, seed, kind], color: c, vel };
 let v1 = dx12_renderer::GraceVertex { pos, uv: [ 1.0, -1.0, seed, kind], color: c, vel };
 let v2 = dx12_renderer::GraceVertex { pos, uv: [ 1.0,  1.0, seed, kind], color: c, vel };
 let v3 = dx12_renderer::GraceVertex { pos, uv: [-1.0,  1.0, seed, kind], color: c, vel };
 pkt.grace_tris.extend_from_slice(&[v0, v1, v2, v0, v2, v3]);
 s.triangles += 2;
}
fn sample_grace_frame(frames: &[([f32; 3], [f32; 3], [f32; 3], f32, f32, f32)], target_u: f32, hint: &mut usize) -> Option<([f32; 3], [f32; 3], [f32; 3], f32)> {
 if frames.len() < 2 { return None; }
 let clamped_u = target_u.clamp(frames[0].3, frames.last().unwrap().3);
 if *hint >= frames.len() - 1 || frames[*hint].3 > clamped_u { *hint = 0; }
 while *hint + 1 < frames.len() && frames[*hint + 1].3 < clamped_u { *hint += 1; }
 if *hint + 1 >= frames.len() {
  let last = *frames.last().unwrap();
  return Some((last.0, last.1, last.2, last.4));
 }
 let (p0, d0, s0, u0, f0, _) = frames[*hint];
 let (p1, d1, s1, u1, f1, _) = frames[*hint + 1];
 let span_du = (u1 - u0).max(1e-4);
 let t = ((clamped_u - u0) / span_du).clamp(0.0, 1.0);
 let pos = lerp3(p0, p1, t);
 let dir = normalize3(lerp3(d0, d1, t)).unwrap_or(d0);
 let side = lerp3(s0, s1, t);
 let fade = f0 + (f1 - f0) * t;
 Some((pos, dir, side, fade))
}
fn emit_grace_spans(draw: &mut DrawSink, spans: &[GraceSpan], scale: f32, variant: GraceVariant, s: &mut Status) {
 if let (DrawSink::Dx(pkt), GraceVariant::Visual(style)) = (&mut *draw, variant) {
  return route_visuals::emit(pkt, spans, scale, style, s);
 }
 let particles_only = variant != GraceVariant::Ribbon;
 s.route_arrow_scale = scale;
 let ws = (scale / 0.75).clamp(0.75, 1.45);
 // v7: Wide fanned straight silky Guidance of Grace (~0.56 m half-width so 4 separated golden rays
 // have airy dark space between them like native Elden Ring Grace) + curvature-adaptive bend taper
 let half_w = 0.56 * ws;
 match draw {
  DrawSink::Ez(ez) => {
   for span in spans {
    let col = if span.non_rule { NON_RULE_ARROW } else { F32Vector4(1.0, 0.74, 0.20, 0.86) };
    ez.set_color(&col);
    for pair in span.points.windows(2) {
     let d = sub(pair[1], pair[0]);
     if length(d) < 0.05 { continue; }
     let mid = lerp3(pair[0], pair[1], 0.5);
     for f in scaled_route_arrow_mesh(mid, d, scale) { sphere_face(ez, f[0], f[1], f[2], s); }
     if span.non_rule { s.non_rule_arrow_count += 1; }
     s.route_arrow_count += 1;
    }
   }
  }
  DrawSink::Dx(pkt) => {
   for span in spans {
    if span.points.len() < 2 { continue; }
    let base_pts = if span.smooth { smooth_grace_corners(&span.points) } else { span.points.clone() };
    let samples = resample_grace_polyline(&base_pts, 0.70);
    if samples.len() < 2 { continue; }
    let total_len = samples.last().unwrap().1;
    if total_len < 0.05 { continue; }
    // Exact native FXR3 base gold (f000030000: 0.95, 0.71, 0.24 -> rich gold -> radiant champagne core)
    let rgb = if span.non_rule { [0.96, 0.52, 0.16] } else { [0.95, 0.71, 0.23] };
    let rib_col = [rgb[0], rgb[1], rgb[2], if span.non_rule { 0.88 } else { 0.94 }];
    let mote_rgb = if span.non_rule { [1.0, 0.64, 0.22] } else { [1.0, 0.86, 0.44] };

    // Continuous parallel-transport frame + curvature-adaptive bend scale (prevents inner-edge overlap on tight bends)
    let mut frames: Vec<([f32; 3], [f32; 3], [f32; 3], f32, f32, f32)> = Vec::with_capacity(samples.len());
    let mut prev_side: Option<[f32; 3]> = None;
    let start_clear = if total_len > 3.5 { if particles_only { 0.45_f32 } else { 0.60_f32 } } else { 0.0_f32 };
    let start_ramp = (total_len * 0.35).min(if particles_only { 1.15_f32 } else { 2.10_f32 }).max(0.10);
    let end_ramp = (total_len * 0.35).min(1.60).max(0.10);
    for i in 0..samples.len() {
     let (p, u_local) = samples[i];
     if !finite(p) { continue; }
     let (raw_dir, bend_scale) = if i == 0 {
      (sub(samples[1].0, p), 1.0_f32)
     } else if i + 1 == samples.len() {
      (sub(p, samples[i - 1].0), 1.0_f32)
     } else {
      let a = normalize3(sub(p, samples[i - 1].0)).unwrap_or([0.0, 0.0, 1.0]);
      let b = normalize3(sub(samples[i + 1].0, p)).unwrap_or(a);
      let cos_t = dot3(a, b).clamp(-1.0, 1.0);
      // Narrow ribbon gracefully on sharp hairpins so inner edges never fold over or double-blend
      let bs = if cos_t < 0.88 { 0.55 + 0.45 * ((cos_t + 0.2) / 1.08).clamp(0.0, 1.0) } else { 1.0 };
      (add(a, b), bs)
     };
     let d = normalize3(raw_dir).unwrap_or([0.0, 0.0, 1.0]);
     let horiz = d[0].hypot(d[2]);
     let mut side = if horiz > 0.15 {
      [-d[2] / horiz, 0.0, d[0] / horiz]
     } else {
      let seed_axis = prev_side.unwrap_or([1.0, 0.0, 0.0]);
      let proj = sub(seed_axis, d.map(|v| v * dot3(seed_axis, d)));
      normalize3(proj).unwrap_or_else(|| {
       let alt = [0.0, 0.0, 1.0];
       normalize3(sub(alt, d.map(|v| v * dot3(alt, d)))).unwrap_or([1.0, 0.0, 0.0])
      })
     };
     if let Some(ps) = prev_side {
      if dot3(side, ps) < 0.0 { side = side.map(|v| -v); }
     }
     prev_side = Some(side);
     let fade = ((u_local - start_clear) / start_ramp).clamp(0.0, 1.0) * ((total_len - u_local) / end_ramp).clamp(0.0, 1.0);
     // Lift gently (+0.22 m over standard walk lift) so the silky veil floats cleanly at waist/chest level
     frames.push((add(p, [0.0, 0.22, 0.0]), d, side, span.u_offset + u_local, fade, bend_scale));
    }

    // Single camera-billboarded silky ribbon quad per segment (omitted in grace_particles pure-particle mode!)
    if !particles_only {
     for seg in frames.windows(2) {
      if pkt.grace_tris.len() + 6 > dx12_renderer::MAX_GRACE_VERTS { break; }
      let (p0, d0, _, u0, f0, b0) = seg[0];
      let (p1, d1, _, u1, f1, b1) = seg[1];
      if f0 <= 0.001 && f1 <= 0.001 { continue; }
      let w0 = half_w * b0 * (0.48 + 0.52 * f0);
      let w1 = half_w * b1 * (0.48 + 0.52 * f1);
      let vel0 = [d0[0], d0[1], d0[2], w0];
      let vel1 = [d1[0], d1[1], d1[2], w1];

      let l0 = dx12_renderer::GraceVertex { pos: p0, uv: [u0, -1.0, f0, 0.0], color: rib_col, vel: vel0 };
      let r0 = dx12_renderer::GraceVertex { pos: p0, uv: [u0,  1.0, f0, 0.0], color: rib_col, vel: vel0 };
      let l1 = dx12_renderer::GraceVertex { pos: p1, uv: [u1, -1.0, f1, 0.0], color: rib_col, vel: vel1 };
      let r1 = dx12_renderer::GraceVertex { pos: p1, uv: [u1,  1.0, f1, 0.0], color: rib_col, vel: vel1 };

      pkt.grace_tris.extend_from_slice(&[l0, r0, r1, l0, r1, l1]);
      s.triangles += 2;
      if span.non_rule { s.non_rule_arrow_count += 1; }
      s.route_arrow_count += 1;
     }
    }

    if variant == GraceVariant::Starry {
     // Experimental "星辰导虫（实验）" (starry_grace, ticket 20261125-144512-a8e76490):
     //   1) kind=6.0: Vanilla Elden Ring Guidance of Grace gossamer silk core spine (s26041_a)
     //   2) kind=4.0: Monster Hunter Wilds Scoutfly directional V-chevron comets + 9.4 m/s surge wave
     //   3) kind=5.0: Golden Starry Nebula pinpoint starfield (rise > 0) & 4-point cross-stars (rise < 0)
     let star_rgb = if span.non_rule { [1.0, 0.58, 0.20] } else { [1.0, 0.88, 0.52] };
     // (step, kind, travel_base, signed_rise, rad_base, rad_var, lat_spread, vert_spread, layer_id)
     let starry_layers: &[(f32, f32, f32, f32, f32, f32, f32, f32, f32)] = &[
      (0.20_f32, 6.0_f32, 1.55_f32,  0.032_f32, 0.044_f32, 0.020_f32, 0.022_f32, 0.016_f32, 0.0_f32),
      (0.28_f32, 4.0_f32, 1.95_f32,  0.045_f32, 0.048_f32, 0.024_f32, 0.058_f32, 0.040_f32, 1.0_f32),
      (0.42_f32, 4.0_f32, 2.45_f32,  0.065_f32, 0.038_f32, 0.020_f32, 0.115_f32, 0.075_f32, 2.0_f32),
      (0.15_f32, 5.0_f32, 1.15_f32,  0.075_f32, 0.034_f32, 0.026_f32, 0.165_f32, 0.110_f32, 3.0_f32),
      (0.62_f32, 5.0_f32, 0.85_f32, -0.065_f32, 0.082_f32, 0.044_f32, 0.135_f32, 0.090_f32, 4.0_f32),
     ];
     let u_start = span.u_offset;
     let u_end = span.u_offset + total_len;
     for &(step, kind, travel_base, signed_rise, rad_base, rad_var, lat_spread, vert_spread, layer_id) in starry_layers {
      let mut k = (u_start / step).ceil() as i64;
      let mut fi_start = 0usize;
      let mut fi_ahead = 0usize;
      while (k as f32) * step <= u_end && pkt.grace_tris.len() + 6 <= dx12_renderer::MAX_GRACE_VERTS {
       let target_u = (k as f32) * step;
       if let Some((base, dir, side, fade)) = sample_grace_frame(&frames, target_u, &mut fi_start) {
        if fade > 0.14 {
         let h = ((k.rem_euclid(2027)) as f32) * (0.67 + layer_id * 0.29) + layer_id * 5.13;
         let u_arc = target_u + layer_id * 0.013 + (h * 4.1).sin() * 0.022;
         // Gaussian-like central concentration (sin * cos^2) so the Milky-Way core stays crisp while outer stars float airily
         let bell = 0.42 + 0.58 * (h * 1.9).cos().powi(2);
         let lateral = (h * 3.7).sin() * bell * lat_spread * ws;
         let vert = (h * 2.3).cos() * bell * vert_spread * ws;
         let mpos = add(add(base, side.map(|v| v * lateral)), [0.0, vert, 0.0]);
         let travel_len = travel_base * (0.78 + 0.40 * (h * 2.9).cos().abs());
         let ahead_u = (target_u + travel_len).min(u_end);
         let chord = if ahead_u > target_u + 0.08 {
          if let Some((ahead_pos, _, _, _)) = sample_grace_frame(&frames, ahead_u, &mut fi_ahead) {
           sub(ahead_pos, base)
          } else {
           dir.map(|v| v * travel_len)
          }
         } else {
          dir.map(|v| v * travel_len)
         };
         let rise_mag = signed_rise.abs() * (0.70 + 0.50 * (h * 4.7).sin().abs());
         let rise = if signed_rise < 0.0 { -rise_mag } else { rise_mag };
         let vel = [chord[0], chord[1], chord[2], rise];
         let radius = (rad_base + rad_var * (h * 5.3).sin().abs()) * ws * (0.65 + 0.35 * fade);
         let col = if (kind - 5.0).abs() < 0.3 { star_rgb } else { rgb };
         emit_grace_mote(pkt, mpos, u_arc, radius, col, kind, vel, s);
         if span.non_rule { s.non_rule_arrow_count += 1; }
         s.route_arrow_count += 1;
        }
       }
       k += 1;
      }
     }
     continue;
    }

    // World-locked native Grace particles (ticket 20261124-233318-c930322c: 75% tighter focused beam):
    // - grace_guidance: ribbon + s10020_a star-dust (kind=1) + s10091_a 4-point glints (kind=2)
    // - grace_particles ("赐福（全粒子）"): 0 ribbons, 4 tightly-focused golden streams (lat/vert spread & rise cut by 75%):
    //     kind=3 (primary):   focused core comet-wisps (0.16 m pitch, ±0.040 m lat / ±0.028 m vert)
    //     kind=3 (secondary): sleek tight outer wind-needles (0.22 m pitch, ±0.068 m lat / ±0.045 m vert)
    //     kind=1:             concentrated golden star-dust ribbon (0.13 m pitch, ±0.088 m lat / ±0.060 m vert)
    //     kind=2:             twinkling 4-point anamorphic glints along the core (0.72 m pitch, ±0.070 m lat)
    let particle_layers: &[(f32, f32, f32, f32, f32, f32, f32, f32, f32)] = if particles_only {
     &[
      (0.16_f32, 3.0_f32, 1.65_f32, 0.045_f32, 0.052_f32, 0.028_f32, 0.040_f32, 0.028_f32, 0.0_f32),
      (0.22_f32, 3.0_f32, 2.05_f32, 0.070_f32, 0.038_f32, 0.022_f32, 0.068_f32, 0.045_f32, 13.7_f32),
      (0.13_f32, 1.0_f32, 1.35_f32, 0.100_f32, 0.044_f32, 0.030_f32, 0.088_f32, 0.060_f32, 0.0_f32),
      (0.72_f32, 2.0_f32, 0.95_f32, 0.085_f32, 0.095_f32, 0.048_f32, 0.070_f32, 0.045_f32, 0.0_f32),
     ]
    } else {
     &[
      (0.58_f32, 1.0_f32, 1.65_f32, 0.18_f32, 0.052_f32, 0.036_f32, 0.24_f32, 0.15_f32, 0.0_f32),
      (2.20_f32, 2.0_f32, 1.05_f32, 0.22_f32, 0.105_f32, 0.055_f32, 0.18_f32, 0.12_f32, 0.0_f32),
     ]
    };
    for &(step, kind, travel_base, rise_base, rad_base, rad_var, lat_spread, vert_spread, seed_bias) in particle_layers {
     let u_start = span.u_offset;
     let u_end = span.u_offset + total_len;
     let mut k = (u_start / step).ceil() as i64;
     let mut fi = 0usize;
     while (k as f32) * step <= u_end && pkt.grace_tris.len() + 6 <= dx12_renderer::MAX_GRACE_VERTS {
      let target_u = (k as f32) * step;
      while fi + 1 < frames.len() && frames[fi + 1].3 < target_u { fi += 1; }
      if fi + 1 >= frames.len() { break; }
      let (p0, d0, s0, u0, f0, _) = frames[fi];
      let (p1, d1, s1, u1, f1, _) = frames[fi + 1];
      let span_du = (u1 - u0).max(1e-4);
      let t = ((target_u - u0) / span_du).clamp(0.0, 1.0);
      let fade = f0 + (f1 - f0) * t;
      if fade > 0.15 {
       let seed = ((k.rem_euclid(1009)) as f32) * (0.73 + kind * 0.19) + kind * 3.7 + seed_bias;
       let lateral = (seed * 3.7).sin() * lat_spread * ws;
       let vert = (seed * 2.3).cos() * vert_spread * ws;
       let side = lerp3(s0, s1, t);
       let dir = normalize3(lerp3(d0, d1, t)).unwrap_or(d0);
       let base = lerp3(p0, p1, t);
       let mpos = add(add(base, side.map(|v| v * lateral)), [0.0, vert, 0.0]);
       let radius = (rad_base + rad_var * (seed * 5.1).sin().abs()) * ws;
       let travel = travel_base * (0.70 + 0.50 * (seed * 2.9).cos().abs());
       let rise = rise_base * (0.65 + 0.55 * (seed * 4.3).sin().abs());
       let vel = [dir[0] * travel, dir[1] * travel, dir[2] * travel, rise];
       let col = if kind >= 2.5 { rgb } else { mote_rgb };
       emit_grace_mote(pkt, mpos, seed, radius, col, kind, vel, s);
       if particles_only {
        if span.non_rule { s.non_rule_arrow_count += 1; }
        s.route_arrow_count += 1;
       }
      }
      k += 1;
     }
    }
   }
  }
 }
}
#[cfg(test)]mod directional_arrow_tests{
 use super::*;
 #[test]fn route_arrow_scale_changes_size_not_position(){
  let center=[10.,30.,20.];let full=route_arrow_mesh(center,[1.,0.,0.]);let small=scaled_route_arrow_mesh(center,[1.,0.,0.],0.75);
  assert_eq!(full.len(),small.len());
  for (a,b) in full.iter().flatten().zip(small.iter().flatten()){for i in 0..3{assert!(((b[i]-center[i])-(a[i]-center[i])*0.75).abs()<0.00001);}}
 }
 #[test]fn airborne_arrows_preserve_height_and_point_up_or_down(){
  for direction in [[0.,1.,0.],[0.,-1.,0.],[1.,2.,3.]]{
   let center=[10.,30.,20.];let mesh=route_arrow_mesh(center,direction);assert_eq!(mesh.len(),8);
   assert!(mesh.iter().flatten().flatten().all(|x|x.is_finite()));let tip=mesh[0][0];let delta=sub(tip,center);
   assert!(delta.iter().zip(direction).map(|(a,b)|a*b).sum::<f32>()>0.);assert!(mesh.iter().flatten().all(|p|p[1]>29.5));
  }
 }
}

// Queries use the same known game build and physics task as the renderer.
// The search stores map-local positions; Havok origins may change between frames.
fn nav_ground(player:&PlayerIns,p:[f32;3],block:[f32;3],reference:[f32;3],s:&mut Status)->Option<[f32;3]>{
    nav_ground_depth(player,p,block,reference,0.65,s)
}
fn nav_ground_depth(player:&PlayerIns,p:[f32;3],block:[f32;3],reference:[f32;3],below:f32,s:&mut Status)->Option<[f32;3]>{
    let phys=unsafe{CSHavokMan::instance()}.ok()?;
    let origin=add(world_from_block(p,block,reference),[0.,0.7,0.]);s.nav_ray_calls+=1;
    let hit=arr(phys.phys_world.cast_ray(94,&hp(origin),PositionDelta(0.,-below-0.8,0.),player)?);
    let local=add(block,sub(hit,reference));
    if !finite(local)||local[1]-p[1]>0.65||p[1]-local[1]>below{return None;}Some(local)
}
fn nav_clear(player:&PlayerIns,a:[f32;3],b:[f32;3],block:[f32;3],reference:[f32;3],s:&mut Status)->bool{
    let Ok(phys)=(unsafe{CSHavokMan::instance()})else{return false;};
    let a=world_from_block(a,block,reference);let b=world_from_block(b,block,reference);let d=sub(b,a);
    if length(d)<0.015{return true;}s.nav_ray_calls+=1;
    // A hit anywhere in this corridor means blocked, including the endpoint.
    phys.phys_world.cast_ray(94,&hp(a),PositionDelta(d[0],d[1],d[2]),player).is_none()
}
fn nav_edge(player:&PlayerIns,a:[f32;3],candidate:[f32;3],block:[f32;3],reference:[f32;3],drops:bool,s:&mut Status)->Option<[f32;3]>{
    let b=nav_ground_depth(player,candidate,block,reference,if drops{4.0}else{0.65},s)?;let d=sub(b,a);let horizontal=(d[0]*d[0]+d[2]*d[2]).sqrt();
    if horizontal<0.015{return if d[1].abs()<0.25{Some(b)}else{None};}
    if a[1]-b[1]>0.65{
        if !drops||a[1]-b[1]>4.0||horizontal>1.1{return None;}
        // One-way, short controlled drops onto a supported landing footprint.
        // No reverse climb and no chain of airborne "stepping stones".
        for offset in [[0.35,0.,0.],[-0.35,0.,0.],[0.,0.,0.35],[0.,0.,-0.35]]{let p=nav_ground(player,add(b,offset),block,reference,s)?;if (p[1]-b[1]).abs()>0.22{return None;}}
        for offset in [[0.,0.,0.],[0.2,0.,0.],[-0.2,0.,0.]]{let from=add(a,add(offset,[0.,1.,0.]));let high=add(b,add(offset,[0.,a[1]-b[1]+1.,0.]));if !nav_clear(player,from,high,block,reference,s)||!nav_clear(player,high,add(b,add(offset,[0.,0.25,0.])),block,reference,s){return None;}}
        return Some(b);
    }
    if b[1]-a[1]>0.65{return None;}
    let side=[-d[2]/horizontal*0.24,0.,d[0]/horizontal*0.24];
    // Continuous support, not just two endpoints on opposite sides of a gap.
    for n in 1..=(horizontal/0.35).ceil() as usize{let t=n as f32/((horizontal/0.35).ceil()+1.);let p=add(a,[d[0]*t,d[1]*t,d[2]*t]);let ground=nav_ground(player,p,block,reference,s)?;if (ground[1]-p[1]).abs()>0.35{return None;}}
    for offset in [[0.,0.,0.],side,[-side[0],0.,-side[2]]]{
        for height in [0.35,1.05]{
            let mut from=add(a,offset);let mut to=add(b,offset);
            // Keep the low ray above both stair treads; support is tested above.
            from[1]=a[1].max(b[1])+height;to[1]=from[1];
            if !nav_clear(player,from,to,block,reference,s){return None;}
        }
    }
    if !nav_clear(player,add(b,[0.,0.15,0.]),add(b,[0.,1.65,0.]),block,reference,s){return None;}
    Some(b)
}
fn nav_connector(player:&PlayerIns,a:[f32;3],b:[f32;3],block:[f32;3],reference:[f32;3],s:&mut Status)->bool{
    let Some(mut prior)=nav_ground(player,a,block,reference,s)else{return false;};
    let distance=navigation::distance(prior,b);if distance>4.5{return false;}
    let count=(distance/0.5).ceil().max(1.) as usize;let start=prior;
    for i in 1..=count{let t=i as f32/count as f32;let p=[start[0]+(b[0]-start[0])*t,start[1]+(b[1]-start[1])*t,start[2]+(b[2]-start[2])*t];let Some(next)=nav_edge(player,prior,p,block,reference,false,s)else{return false;};prior=next;}
    true
}
fn nav_goal_stances(player:&PlayerIns,target:[f32;3],strict_floor:bool,block:[f32;3],reference:[f32;3],s:&mut Status)->Vec<[f32;3]>{
 let mut result=vec![];
 // Pickup assets may sit on a corpse or wall ledge. Route to a nearby supported
 // standing position with line of sight, never require walking inside the asset.
 for offset in [[0.,0.,0.],[0.8,0.,0.],[-0.8,0.,0.],[0.,0.,0.8],[0.,0.,-0.8],[0.8,0.,0.8],[0.8,0.,-0.8],[-0.8,0.,0.8],[-0.8,0.,-0.8]]{
  if let Some(p)=nav_ground_depth(player,add(target,add(offset,[0.,2.,0.])),block,reference,4.0,s){
   s.goal_support.push(p);
   if (p[1]-target[1]).abs()<=if strict_floor{0.25}else{1.8}&&nav_clear(player,add(p,[0.,0.15,0.]),add(p,[0.,1.65,0.]),block,reference,s)&&nav_clear(player,add(p,[0.,1.3,0.]),add(target,[0.,0.4,0.]),block,reference,s){result.push(p);}
  }
 }
 if result.is_empty(){result.push(target);}result
}
fn action_kind(r:&Runtime,a:[f32;3],b:[f32;3])->Option<&str>{
 r.offline_actions.iter().find(|l|length(sub(l.from,a))<0.1&&length(sub(l.to,b))<0.1).map(|l|l.kind.as_str()).or_else(||r.spring_links.iter().find(|l|length(sub(l.from,a))<0.1&&length(sub(l.to,b))<0.1).map(|l|l.kind))
}
fn nav_air(player:&PlayerIns,kind:&str,a:[f32;3],b:[f32;3],block:[f32;3],reference:[f32;3],s:&mut Status)->bool{
 let Some(path)=navigation::air_points(kind,a,b)else{return false;};
 // Both footholds must support a body, not just an infinitesimal ray. Check
 // the entire swept arc/corridor against floors, walls and low ceilings.
 for p in [a,b]{
  let offsets=[[0.,0.,0.],[0.20,0.,0.],[-0.20,0.,0.],[0.,0.,0.20],[0.,0.,-0.20]];
  let hits=offsets.map(|offset|nav_ground(player,add(p,offset),block,reference,s).is_some_and(|floor|(floor[1]-p[1]).abs()<=0.3));
  if !navigation::supported_footprint(hits){s.air_failure=format!("insufficient footprint {:?}: {:?}",p,hits);return false;}
 }

 let d=sub(b,a);let h=d[0].hypot(d[2]);let side=[-d[2]/h*0.22,0.,d[0]/h*0.22];
 for edge in path.windows(2){for offset in [[0.,0.,0.],side,[-side[0],0.,-side[2]]]{for y in if kind=="mount_jump"{[0.20,1.2,2.4]}else{[0.20,0.9,1.65]}{
  if !nav_clear(player,add(edge[0],add(offset,[0.,y,0.])),add(edge[1],add(offset,[0.,y,0.])),block,reference,s){s.air_failure=format!("corridor {:?} -> {:?} offset {:?} height {}",edge[0],edge[1],offset,y);return false;}
 }}}
 true
}
fn spring_link(player:&PlayerIns,spring:&Spring,candidate:[f32;3],block:[f32;3],reference:[f32;3],s:&mut Status)->Option<navigation::Transition>{
 let start=nav_ground(player,spring.position,block,reference,s)?;
 // Deliberately conservative envelope: never assume a double-jump extends the
 // raw region parameter. Unsupported higher landings remain unresolved.
 let height=spring.jump_parameter*0.8;let top=[candidate[0],start[1]+height,candidate[2]];
 let end=nav_ground_depth(player,top,block,reference,height,s)?;
 if end[1]-start[1]<1.5||end[1]-start[1]>height-1.0{return None;}
 for offset in [[0.45,0.,0.],[-0.45,0.,0.],[0.,0.,0.45],[0.,0.,-0.45]]{let p=nav_ground(player,add(end,offset),block,reference,s)?;if (p[1]-end[1]).abs()>0.25{return None;}}
 let path=navigation::traversal_cue_path("spring",start,end,Some(start[1]+height))?;
 for edge in path.windows(2){if !nav_clear(player,add(edge[0],[0.,1.2,0.]),add(edge[1],[0.,1.2,0.]),block,reference,s){return None;}}
 Some(navigation::Transition{from:start,to:end,kind:"spring"})
}
fn traversal_display_path(c:&Control,kind:Option<&str>,a:[f32;3],b:[f32;3])->Option<Vec<[f32;3]>>{
 let peak=if kind==Some("spring"){c.springs.iter().find(|spring|(spring.position[0]-a[0]).hypot(spring.position[2]-a[2])<1.&& (spring.position[1]-a[1]).abs()<3.).map(|spring|a[1]+spring.jump_parameter*0.8)}else{None};
 navigation::traversal_cue_path(kind.unwrap_or("drop"),a,b,peak)
}
fn push_grace_walk_point(spans: &mut Vec<GraceSpan>, pt: [f32; 3], u_world: f32, non_rule: bool, pin: bool) {
 if !finite(pt) { return; }
 if let Some(last) = spans.last_mut() {
  if last.non_rule == non_rule && last.smooth {
   if let Some(&prev) = last.points.last() {
    let gap = length(sub(pt, prev));
    if gap < 3.6 {
     if gap >= 0.03 { last.points.push(pt); }
     let idx=last.points.len()-1;
     if pin && last.pins.last()!=Some(&idx) { last.pins.push(idx); }
     return;
    }
   }
  }
 }
 spans.push(GraceSpan { points: vec![pt], pins: if pin {vec![0]} else {vec![]}, u_offset: u_world, non_rule, smooth:true });
}
// Rendering only: no PlayerIns, Havok calls, support probes or competing search.
fn draw_local_route(draw:&mut DrawSink,block:[f32;3],reference:[f32;3],c:&Control,r:&mut Runtime,s:&mut Status){
 s.navigation_source="project_local".into();
 let Some(goal)=c.targets.first()else{s.route_state="no_pending_local_target".into();return;};
 let Some(route)=c.offline_route.as_ref().filter(|o|o.goal_id==goal.id&&o.map==s.route_coordinate_map&&length(sub(o.target,goal.position))<0.1&&!o.points.is_empty())else{s.route_state="local_route_pending".into();return;};
 s.route_points=route.points.clone();s.route_target=Some(route.target);s.offline_search_ms=route.search_ms;
 let identity=format!("{}|{}|{}",c.session,route.goal_id,route.map);
 let previous=if r.local_identity==identity&&r.local_revision==route.revision{Some(r.local_index)}else{None};
 r.local_identity=identity;r.local_revision=route.revision;
 let Some((index,projected,_))=navigation::local_projection(&route.points,block,previous)else{s.route_state="pickup_within_reach".into();return;};r.local_index=index;
 let grace = is_grace_style(c);
 let visual = visual_style(c).is_some();
 let mut count=0;let mut mark=0.45;let mut in_transport=false;
 let mut grace_spans:Vec<GraceSpan>=Vec::new();
 let mut u_world:f32 = if grace {
  let mut acc = 0.0_f32;
  for pair in route.points.windows(2).take(index) { acc += length(sub(pair[1], pair[0])); }
  acc + length(sub(projected, route.points[index]))
 } else { 0.0 };
 let mut grace_len = 0.0_f32;
 for (i,pair) in route.points.windows(2).enumerate().skip(index){
  let action=route.actions.iter().find(|a|length(sub(a.from,pair[0]))<0.06&&length(sub(a.to,pair[1]))<0.06);
  let non_rule=action.is_some_and(|a|a.non_rule);
  if let Some(action)=action.filter(|a|!matches!(a.kind.as_str(),"walk_gap"|"entrance")){
   let cue=traversal_display_path(c,Some(&action.kind),pair[0],pair[1]).unwrap_or_else(||vec![pair[0],pair[1]]);
   if navigation::local_projection(&cue,block,None).is_some_and(|p|p.2<3.5){in_transport=true;}
   if length(sub(pair[0],block))<8.||in_transport{s.action_hint=match action.kind.as_str(){"lift_a"|"lift_b"=>"电梯通路：呼叫并乘坐平台，悬空箭头不是跳跃指令。","ladder"=>"沿梯子上下，到出口后接续路线。","spring"=>"灵魂气流：骑马借气流上升，朝已登记落点调整。","jump"|"step_jump"|"mount_jump"=>"跳跃连接：确认实际落脚点后越过间隙。",_=>"沿本地登记的下落通路逐段落稳。"}.into();}
   if grace {
    let mut seg_pts = Vec::with_capacity(cue.len());
    let mut seg_u = u_world;
    for (ci, &cp) in cue.iter().enumerate() {
     if ci > 0 { seg_u += length(sub(cp, cue[ci - 1])); }
     if length(sub(cp, block)) < navigation::ROUTE_PREVIEW {
      seg_pts.push(add(world_from_block(cp, block, reference), [0., 0.78, 0.]));
     }
    }
    if seg_pts.len() >= 2 {
     grace_spans.push(GraceSpan { points: seg_pts, pins:vec![], u_offset: u_world, non_rule, smooth: false });
    }
    u_world = seg_u;
   } else {
    for (p,d) in navigation::near_air_arrow_samples(&cue,block,c.arrow_count.saturating_sub(count)){world_route_arrow_colored(draw,add(world_from_block(p,block,reference),[0.,0.7,0.]),d,c.arrow_scale/arrow_scale(),non_rule,s);count+=1;}
    mark=0.45;
   }
  }else{
   let a=if i==index{projected}else{pair[0]};let d=sub(pair[1],a);let len=length(d);if len<0.001{continue;}
   if grace {
    let steps = ((len / 1.5).ceil() as usize).max(1);
    let mut prev_p = a;
    for k in 0..=steps {
     let t = k as f32 / steps as f32;
     let p = add(a, d.map(|v| v * t));
     if k > 0 { u_world += length(sub(p, prev_p)); grace_len += length(sub(p, prev_p)); prev_p = p; }
     if length(sub(p, block)) < navigation::ROUTE_PREVIEW {
      let lift = display_surface::walk_offset(c.water_surface_cues, &s.route_coordinate_map, p);
      if lift > 0.951 { s.water_display_arrow_count += 1; s.water_display_max_lift = s.water_display_max_lift.max(lift - 0.95); }
      // Action boundaries (including walk gaps and entrances) stay pinned.
      push_grace_walk_point(&mut grace_spans, add(world_from_block(p, block, reference), [0., lift, 0.]), u_world, non_rule, visual && action.is_some());
     }
     if grace_len > navigation::ROUTE_PREVIEW * 1.4 { break; }
    }
    if grace_len > navigation::ROUTE_PREVIEW * 1.4 { break; }
   } else {
    while mark<=len&&count<c.arrow_count{let p=add(a,d.map(|v|v*mark/len));if length(sub(p,block))<navigation::ROUTE_PREVIEW{let lift=display_surface::walk_offset(c.water_surface_cues,&s.route_coordinate_map,p);if lift>0.951{s.water_display_arrow_count+=1;s.water_display_max_lift=s.water_display_max_lift.max(lift-0.95);}world_route_arrow_colored(draw,add(world_from_block(p,block,reference),[0.,lift,0.]),d,c.arrow_scale/arrow_scale(),non_rule,s);count+=1;}mark+=navigation::GROUND_ARROW_SPACING;}mark-=len;
   }
  }
  if !grace && count>=c.arrow_count{break;}
 }
 if grace { emit_grace_spans(draw, &grace_spans, c.arrow_scale / arrow_scale(), grace_variant_of(c), s); }
 s.route_state=if length(sub(block,*route.points.last().unwrap()))<1.2{"pickup_within_reach"}else if in_transport{"following_local_transport"}else{"following_local_route"}.into();
}
fn route_arrows(draw:&mut DrawSink,player:&PlayerIns,block:[f32;3],reference:[f32;3],c:&Control,r:&mut Runtime,s:&mut Status){
    if r.fine_goal!=c.targets.first().map_or("",|t|t.id.as_str()){r.fine_goal=c.targets.first().map_or(String::new(),|t|t.id.clone());r.fine_search=false;}
    if let Some(trial)=c.trial_route.as_ref().filter(|t|c.targets.first().is_some_and(|goal|goal.id==t.goal_id)&&t.map==s.route_coordinate_map){
        s.route_state="trial_route".into();s.route_points=trial.points.clone();s.route_target=Some(trial.target);
        // A user-requested survey preview, deliberately distinct from a verified
        // route. Unknown tall climbs show endpoints only, not a fictitious arc.
        if is_grace_style(c) {
            let mut spans: Vec<GraceSpan> = Vec::new();
            let mut u_acc = 0.0_f32;
            for edge in trial.points.windows(2) {
                let d = sub(edge[1], edge[0]); let len = length(d); if len < 0.01 { continue; }
                let unknown = trial.actions.iter().any(|a| length(sub(a.from, edge[0])) < 0.05 && length(sub(a.to, edge[1])) < 0.05 && (a.to[1] - a.from[1] > 1.2));
                if unknown {
                    if let DrawSink::Dx(pkt) = draw {
                        for (ei, &ep) in edge.iter().enumerate() {
                            if length(sub(ep, block)) <= navigation::ROUTE_PREVIEW {
                                emit_grace_mote(pkt, add(world_from_block(ep, block, reference), [0., 0.95, 0.]), u_acc + ei as f32, 0.11, [1.0, 0.56, 0.14], 1.0, [0.0, 0.0, 0.0, 0.6], s);
                                s.route_arrow_count += 1; s.non_rule_arrow_count += 1;
                            }
                        }
                    } else {
                        for &ep in edge { if length(sub(ep, block)) <= navigation::ROUTE_PREVIEW { world_route_arrow_colored(draw, add(world_from_block(ep, block, reference), [0., 0.95, 0.]), d, 1.0, true, s); } }
                    }
                } else {
                    let steps = ((len / 1.5).ceil() as usize).max(1);
                    for k in 0..=steps {
                        let t = k as f32 / steps as f32;
                        let p = add(edge[0], d.map(|v| v * t));
                        if length(sub(p, block)) <= navigation::ROUTE_PREVIEW {
                            push_grace_walk_point(&mut spans, add(world_from_block(p, block, reference), [0., 0.95, 0.]), u_acc + len * t, true, false);
                        }
                    }
                }
                u_acc += len;
            }
            emit_grace_spans(draw, &spans, 0.75, grace_variant_of(c), s);
            s.action_hint="试走候选路线：橙色标记尚未验证；高差处需寻找实际落脚点，不表示可以一次跳上。".into();return;
        }
        let mut count=0;let mut mark=0.5;
        for edge in trial.points.windows(2){let d=sub(edge[1],edge[0]);let len=length(d);if len<0.01{continue;}
            let unknown=trial.actions.iter().any(|a|length(sub(a.from,edge[0]))<0.05&&length(sub(a.to,edge[1]))<0.05&&(a.to[1]-a.from[1]>1.2));
            let points=if unknown{vec![edge[0],edge[1]]}else{let mut ps=vec![];while mark<=len{ps.push(add(edge[0],d.map(|v|v*mark/len)));mark+=1.1;}mark-=len;ps};
            for p in points{if length(sub(p,block))>navigation::ROUTE_PREVIEW||count>=c.arrow_count{continue;}world_route_arrow_colored(draw,add(world_from_block(p,block,reference),[0.,0.95,0.]),d,1.0,true,s);count+=1;}
        }
        s.action_hint="试走候选路线：橙色标记尚未验证；高差处需寻找实际落脚点，不表示可以一次跳上。".into();return;
    }
    if c.local_navigation{draw_local_route(draw,block,reference,c,r,s);return;}
    let mounted_access=s.mounted||(s.map=="m12_02_00_00"&&block[1]< -730.);
    let targets:Vec<_>=c.targets.iter().take(1).filter(|t|t.map==s.map).map(|t|t.position).collect();
    if targets.is_empty(){r.route=None;r.route_path.clear();r.route_target=None;r.route_key.clear();s.route_state="no_pending_local_target".into();return;}
    let scope=format!("{}|{}|{}|{:?}|",c.session,s.route_coordinate_map,c.path_dots,c.ladders.iter().map(|l|&l.id).collect::<Vec<_>>());let key=format!("{}{:?}|{:?}",scope,targets,c.lifts.iter().map(|l|(&l.id,&l.state)).collect::<Vec<_>>());
    let bounds=c.targets[0].bounds.as_ref();
    let changed=key!=r.route_key;
    if changed{
        r.rejoin_suffixes.clear();
        let retained=r.route_key.starts_with(&scope)&&r.route_target.is_some_and(|t|targets.contains(&t));
        if !retained{r.held_cues.clear();r.held_at=None;r.was_airborne=false;r.landing_until=None;r.walk_cache.clear();r.live_actions.clear();r.offline_actions.clear();r.air_cache.clear();r.route_path.clear();r.route_target=None;}r.route=None;r.route_key=key;r.spring_work.clear();r.spring_links.clear();
        if c.path_dots{for lift in c.lifts.iter().filter(|l|l.state!="unknown"){
            let Some(from)=nav_ground_depth(player,lift.from,block,reference,2.0,s)else{continue;};let Some(to)=nav_ground_depth(player,lift.to,block,reference,2.0,s)else{continue;};
            r.spring_links.push(navigation::Transition{from,to,kind:"lift_a"});r.spring_links.push(navigation::Transition{from:to,to:from,kind:"lift_b"});
        }}
        if c.path_dots{for ladder in c.ladders.iter().filter(|l|length(sub(l.from,block))<300.||length(sub(l.to,block))<300.){
            let Some(from)=nav_ground(player,ladder.from,block,reference,s)else{continue;};let Some(to)=nav_ground(player,ladder.to,block,reference,s)else{continue;};
            if !nav_clear(player,add(from,[0.,0.2,0.]),add(from,[0.,1.7,0.]),block,reference,s)||!nav_clear(player,add(to,[0.,0.2,0.]),add(to,[0.,1.7,0.]),block,reference,s){continue;}
            r.spring_links.push(navigation::Transition{from,to,kind:"ladder"});r.spring_links.push(navigation::Transition{from:to,to:from,kind:"ladder"});
        }}
        if c.path_dots{for spring in c.springs.iter().filter(|p|length(sub(p.position,block))<110.){for radius in [6.,12.]{for n in 0..12{let angle=n as f32*std::f32::consts::TAU/12.;r.spring_work.push((spring.clone(),add(spring.position,[radius*angle.cos(),0.,radius*angle.sin()])));}}}}r.springs_prepared=r.spring_work.is_empty();
    }
    for _ in 0..2{let Some((spring,candidate))=r.spring_work.pop()else{break;};if let Some(link)=spring_link(player,&spring,candidate,block,reference,s){r.spring_links.push(link);}}r.springs_prepared=r.spring_work.is_empty();s.spring_links=r.spring_links.iter().filter(|l|l.kind=="spring").count();s.ladder_links=r.spring_links.iter().filter(|l|l.kind=="ladder").count();s.lift_links=r.spring_links.iter().filter(|l|l.kind.starts_with("lift_")).count();
    s.traversal_links=r.spring_links.clone();
    let offline=c.offline_route.as_ref().filter(|o|o.goal_id==c.targets[0].id&&o.map==s.route_coordinate_map&&length(sub(o.target,targets[0]))<0.1&&!o.points.is_empty()&&bounds.is_none_or(|b|o.points.iter().all(|p|b.contains(*p))));
    if let Some(o)=offline{s.offline_search_ms=o.search_ms;if (r.offline_revision!=o.revision||r.route_path.is_empty())&&(r.using_offline||r.route_path.is_empty()||r.blocked_frames>=120){r.using_offline=true;r.route_path=o.points.clone();r.offline_actions=o.actions.clone();r.route_target=Some(targets[0]);r.route=None;r.rejoin_suffixes.clear();r.offline_revision=o.revision;}}
    if !r.springs_prepared&&r.route_path.is_empty(){s.route_state="checking_spring_landings".into();return;}
    let retry=r.route.as_ref().is_some_and(|p|p.exhausted)&&r.route_built.is_some_and(|t|t.elapsed()>Duration::from_secs(4));
    let moved_without_path=r.route_path.is_empty()&&r.route.as_ref().is_some_and(|p|navigation::distance(p.start,block)>120.);
    if retry||moved_without_path{if retry{r.fine_search=true;}r.route=None;r.route_built=None;if r.route_path.is_empty(){s.route_state="rejoining_checked_route".into();return;}}
    if offline.is_none()&&((r.route.is_none()&&r.route_path.is_empty())||retry){
        let Some(start)=nav_ground(player,block,block,reference,s)else{s.route_state="unknown_player_support".into();return;};
        let stances=nav_goal_stances(player,targets[0],c.targets[0].kind=="wooden_descent",block,reference,s);let mut search=navigation::Search::new_with_cell(start,stances,if r.fine_search{0.25}else{navigation::CELL});search.links=r.spring_links.clone();search.max_rise=if c.path_dots{if mounted_access{2.8}else{1.2}}else{0.65};search.max_drop=if c.path_dots{4.0}else{0.65};r.route=Some(search);r.route_built=Some(Instant::now());
    }
    if let Some(search)=r.route.as_mut(){s.search_targets=search.targets.clone();
        let frame=r.frames;let cache=&mut r.edge_cache;let deadline=Instant::now();
        for _ in 0..96{search.tick(1,|a,b|{if bounds.is_some_and(|limit|!limit.contains(b)){return None;}let key=[a[0],a[1],a[2],b[0],b[1],b[2]].map(|x|(x*100.).round() as i32);
         if let Some((hit,at))=cache.get(&key){if frame.saturating_sub(*at)<600{return *hit;}}
         let mut hit=nav_edge(player,a,b,block,reference,c.path_dots,s);
         if hit.is_none()&&c.path_dots{if let Some(end)=nav_ground_depth(player,add(b,[0.,1.2,0.]),block,reference,2.0,s){
          if navigation::air_points("jump",a,end).is_some()&&nav_air(player,"jump",a,end,block,reference,s){hit=Some(end);let k=[a[0],a[1],a[2],end[0],end[1],end[2]].map(|v|(v*20.).round() as i32);r.live_actions.insert(k,RouteAction{from:a,to:end,kind:"jump".into(),non_rule:false});}
          if hit.is_none()&&r.fine_search&&navigation::air_points("step_jump",a,end).is_some()&&nav_air(player,"step_jump",a,end,block,reference,s){hit=Some(end);let k=[a[0],a[1],a[2],end[0],end[1],end[2]].map(|v|(v*20.).round() as i32);r.live_actions.insert(k,RouteAction{from:a,to:end,kind:"step_jump".into(),non_rule:false});}
         }if hit.is_none()&&mounted_access{if let Some(end)=nav_ground_depth(player,add(b,[0.,2.8,0.]),block,reference,4.0,s){
          if navigation::air_points("mount_jump",a,end).is_some()&&nav_air(player,"mount_jump",a,end,block,reference,s){hit=Some(end);let k=[a[0],a[1],a[2],end[0],end[1],end[2]].map(|v|(v*20.).round() as i32);r.live_actions.insert(k,RouteAction{from:a,to:end,kind:"mount_jump".into(),non_rule:false});}
         }
         }}
         if hit.is_some_and(|p|bounds.is_some_and(|limit|!limit.contains(p))){hit=None;}
         if cache.len()>150000{cache.clear();}cache.insert(key,(hit,frame));hit
        });if deadline.elapsed()>Duration::from_micros(1400){break;}}
        s.cached_edges=cache.len();r.route_expanded=search.expanded;
        if !search.path.is_empty()&&(r.using_offline||navigation::accept_replacement(&r.route_path,&search.path,r.blocked_frames>=120)){r.using_offline=false;r.route_path=search.path.clone();r.offline_actions=r.route_path.windows(2).filter_map(|p|{let key=[p[0][0],p[0][1],p[0][2],p[1][0],p[1][1],p[1][2]].map(|v|(v*20.).round() as i32);r.live_actions.get(&key).cloned()}).collect();if let Some(i)=search.reached{if let Some(tail)=r.rejoin_suffixes.get(i){r.route_path.extend_from_slice(&tail[1..]);}}r.route_target=Some(targets[0]);r.rejoin_suffixes.clear();r.route=None;}else if !search.path.is_empty(){r.route=None;}
    }
    s.route_expanded=r.route_expanded;s.route_target=r.route_target;s.route_points=r.route_path.clone();
    let partial=r.route_path.is_empty();
    if let Some(ground)=nav_ground(player,block,block,reference,s){
      if r.player_trail.last().is_some_and(|p|length(sub(*p,ground))>4.){r.player_trail.clear();}
      if r.player_trail.last().is_none_or(|p|length(sub(*p,ground))>0.45){r.player_trail.push(ground);if r.player_trail.len()>512{r.player_trail.remove(0);}}
      if !r.route_path.is_empty()&&navigation::project_path(&r.route_path,ground).is_none_or(|j|j.2>3.){
       let began=Instant::now();if let Some(joined)=navigation::reconnect_via_trail(&r.route_path,&r.player_trail,ground,|a,b|if began.elapsed()<Duration::from_micros(1600){nav_edge(player,a,b,block,reference,false,s)}else{None}){r.route_path=joined;r.route=None;r.rejoin_suffixes.clear();}
      }
    }
    let path=r.route_path.clone(); // Never render an unconnected search branch.
    s.route_points=path.clone();
    if path.is_empty(){s.route_state=if r.route.as_ref().is_some_and(|p|p.exhausted){"no_verified_walking_path"}else{"searching_support_and_corridors"}.into();return;}
    if path.len()==1&&navigation::distance(block,path[0])<1.2{s.route_state="pickup_within_reach".into();return;}
    // Brief loss of support is normal during a jump. Keep exactly the cues
    // drawn from the last supported position; never invent an airborne join.
    let now=Instant::now();let unsupported=nav_ground(player,block,block,reference,s).is_none();
    if !unsupported&&r.was_airborne{r.landing_until=Some(now+Duration::from_millis(350));r.was_airborne=false;}
    let settling=r.landing_until.is_some_and(|until|now<until);
    let hold_ok=c.path_dots&&r.held_goal==c.targets[0].id&&!r.held_cues.is_empty()&&r.held_at.is_some_and(|at|navigation::jump_hold_allowed(r.held_origin,block,now.duration_since(at).as_secs_f32()));
    if hold_ok&&(unsupported||settling){
        if unsupported{r.was_airborne=true;}
        if is_grace_style(c) && r.held_cues.len() >= 2 {
            let pts: Vec<[f32; 3]> = r.held_cues.iter().take(c.arrow_count).map(|(p, _)| world_from_block(*p, block, reference)).collect();
            emit_grace_spans(draw, &[GraceSpan { points: pts, pins:vec![], u_offset: 0.0, non_rule: false, smooth: false }], c.arrow_scale / arrow_scale(), grace_variant_of(c), s);
        } else {
            for (p,d) in r.held_cues.iter().take(c.arrow_count){world_route_arrow(draw,world_from_block(*p,block,reference),*d,c.arrow_scale/arrow_scale(),s);}
        }
        s.route_state=if unsupported{"holding_jump_route"}else{"settling_after_jump"}.into();return;
    }
    let join=navigation::project_path_actions(&path,block,|a,b|matches!(action_kind(r,a,b),Some("jump"|"step_jump"|"mount_jump"|"drop"|"drop_move"|"spring"|"ladder"|"lift_a"|"lift_b")));
    if let Some((index,point,distance))=join{
        if distance<=4.0&&nav_connector(player,block,point,block,reference,s){
            let mut preview=vec![point];preview.extend_from_slice(&path[index+1..]);
            let mut obstructed=false;let mut cut=None;let mut pending_checks=false;let check_began=Instant::now();let mut protected_descent:Option<(usize,RouteAction)>=None;
            for (i,edge) in preview.windows(2).enumerate(){
             let kind=action_kind(r,edge[0],edge[1]).map(str::to_owned);
             if matches!(kind.as_deref(),Some("jump"|"step_jump"|"mount_jump"|"drop"|"drop_move")){
              // Distant candidates are kept in the full plan but no airborne
              // arrows are drawn before their local collision check succeeds.
              if length(sub(edge[0],block))>40.{cut=Some(protected_descent.as_ref().map_or(i+1,|(n,_)|n+1));pending_checks=true;break;}
              let key=[edge[0][0],edge[0][1],edge[0][2],edge[1][0],edge[1][1],edge[1][2]].map(|v|(v*20.).round() as i32);
              let cached=r.air_cache.get(&key).filter(|(_,frame)|r.frames.saturating_sub(*frame)<120).map(|(ok,_)|*ok);
              let ok=cached.unwrap_or_else(||{let ok=nav_air(player,kind.as_deref().unwrap(),edge[0],edge[1],block,reference,s);r.air_cache.insert(key,(ok,r.frames));ok});
              if !ok{if !s.air_failure.is_empty(){r.air_failure=s.air_failure.clone();}else{s.air_failure=r.air_failure.clone();}cut=Some(protected_descent.as_ref().map_or(i+1,|(n,_)|n+1));s.blocked_point=Some(edge[1]);s.blocked_action=Some(RouteAction{from:edge[0],to:edge[1],kind:kind.clone().unwrap(),non_rule:false});obstructed=true;break;}if protected_descent.is_none()&&matches!(kind.as_deref(),Some("drop"|"drop_move")){protected_descent=Some((i,RouteAction{from:edge[0],to:edge[1],kind:kind.clone().unwrap(),non_rule:false}));}continue;
             }
             if matches!(kind.as_deref(),Some("lift_a"|"lift_b"))&&c.lifts.iter().any(|l|l.state!="unknown"&&((length(sub(l.from,edge[0]))<0.1&&length(sub(l.to,edge[1]))<0.1)||(length(sub(l.to,edge[0]))<0.1&&length(sub(l.from,edge[1]))<0.1))){continue;}
             if r.spring_links.iter().any(|l|length(sub(l.from,edge[0]))<0.1&&length(sub(l.to,edge[1]))<0.1){continue;}
             let landing_exit=protected_descent.as_ref().is_some_and(|(_,a)|length(sub(edge[0],a.to))<15.);
             if i>=12&&length(sub(edge[0],block))>40.&&!landing_exit{continue;}
             let walk_key=[edge[0][0],edge[0][1],edge[0][2],edge[1][0],edge[1][1],edge[1][2]].map(|v|(v*100.).round() as i32);
             let cached=r.walk_cache.get(&walk_key).filter(|(_,frame)|r.frames.saturating_sub(*frame)<120).map(|(ok,_)|*ok);
             if cached.is_none()&&check_began.elapsed()>Duration::from_micros(1800){cut=Some(protected_descent.as_ref().map_or(i+1,|(n,_)|n+1));pending_checks=true;break;}
             let walk_ok=cached.unwrap_or_else(||{let ok=nav_edge(player,edge[0],edge[1],block,reference,c.path_dots,s).is_some();if r.walk_cache.len()>20000{r.walk_cache.clear();}r.walk_cache.insert(walk_key,(ok,r.frames));ok});
             if !walk_ok{
              cut=Some(i+1);s.blocked_point=Some(edge[1]);
              // A candidate launch point can itself be inaccessible. Exclude
              // that directed transition, not the whole shared landing floor.
              for upcoming in preview[i+1..].windows(2){if length(sub(upcoming[0],edge[1]))>5.{break;}if let Some(k)=action_kind(r,upcoming[0],upcoming[1]){if matches!(k,"drop"|"drop_move"|"jump"|"step_jump"|"mount_jump"){s.blocked_action=Some(RouteAction{from:upcoming[0],to:upcoming[1],kind:k.into(),non_rule:false});break;}}}
              if let Some((n,descent))=&protected_descent{cut=Some(n+1);s.blocked_action=Some(descent.clone());}
              obstructed=true;break;
             }
            }
            if let Some(n)=cut{preview.truncate(n);r.blocked_frames+=1;}else{r.blocked_frames=0;}
            if obstructed&&r.blocked_frames>=120&&r.route.is_none(){
             if let Some(start)=nav_ground(player,block,block,reference,s){r.edge_cache.clear();r.rejoin_suffixes.clear();let stances=nav_goal_stances(player,targets[0],c.targets[0].kind=="wooden_descent",block,reference,s);let mut search=navigation::Search::new_with_cell(start,stances,if r.fine_search{0.25}else{navigation::CELL});search.links=r.spring_links.clone();search.max_rise=if c.path_dots{if mounted_access{2.8}else{1.2}}else{0.65};search.max_drop=if c.path_dots{4.}else{0.65};r.route=Some(search);r.route_built=Some(Instant::now());}
            }
            // Keep the original bend: the arrows start on the projected route,
            // never aim straight from the player through the corner to a waypoint.
            if c.path_dots{
                let grace = is_grace_style(c);
                let visual = visual_style(c).is_some();
                let mut count=0;let mut shown=vec![];let mut ground_mark=0.45_f32;
                let mut grace_spans:Vec<GraceSpan>=Vec::new();let mut u_world=0.0_f32;
                for pair in preview.windows(2){
                    let delta=sub(pair[1],pair[0]);let distance=length(delta);
                    let kind=action_kind(r,pair[0],pair[1]);
                    if delta[1].abs()>0.7||matches!(kind,Some("jump"|"step_jump"|"mount_jump"|"spring"|"ladder"|"lift_a"|"lift_b"|"drop"|"drop_move")){
                        if length(sub(pair[0],block))<8.{s.action_hint=if kind.is_some_and(|k|k.starts_with("lift_")){"电梯连接：在机关处呼叫平台，待到站停稳后乘坐；不要沿悬空箭头跳入井道。".into()}else if kind==Some("ladder"){"梯子连接：在箭头处爬梯，到另一端站稳后继续跟随通路。".into()}else if kind==Some("mount_jump"){"骑马跳跃：先骑上灵马，对准落点用二段跳登上石台，落稳后继续。".into()}else if kind==Some("step_jump"){"矮台阶跳跃：先向上起跳，再向前落到台面，落稳后继续。".into()}else if kind==Some("jump"){format!("普通跳跃：对准落脚箭头跳过约{:.1}米间隙；落稳后继续。",delta[0].hypot(delta[2]))}else if kind==Some("spring"){"灵魂气流：骑上灵马，在起点跳跃并朝落点调整；落地后继续跟随箭头。".into()}else{format!("沿边下落：下一落脚点低约{:.1}米。不要起跳增加高度；先落稳，不要跳过中间平台。",-delta[1])};}
                        // All registered traversal types use continuous 3-D cues.
                        // Their own activation and collision requirements remain unchanged.
                        ground_mark=0.45;let air=traversal_display_path(c,kind,pair[0],pair[1]);
                        if let Some(air)=air{
                            if grace {
                                let pts:Vec<[f32;3]>=air.iter().filter(|p|length(sub(**p,block))<navigation::ROUTE_PREVIEW).map(|p|add(world_from_block(*p,block,reference),[0.,0.75,0.])).collect();
                                if pts.len()>=2{grace_spans.push(GraceSpan{pins:vec![],points:pts,u_offset:u_world,non_rule:false,smooth:false});}
                            }
                            for (p,d) in navigation::air_arrow_samples(&air,c.arrow_count.saturating_sub(count)){if length(sub(p,block))<navigation::ROUTE_PREVIEW{if !grace{world_route_arrow(draw,add(world_from_block(p,block,reference),[0.,0.7,0.]),d,c.arrow_scale/arrow_scale(),s);}shown.push((add(p,[0.,0.7,0.]),d));count+=1;}}
                        } else {
                            if grace {
                                let pts:Vec<[f32;3]>=pair.iter().filter(|p|length(sub(**p,block))<navigation::ROUTE_PREVIEW).map(|p|add(world_from_block(*p,block,reference),[0.,0.75,0.])).collect();
                                if pts.len()>=2{grace_spans.push(GraceSpan{pins:vec![],points:pts,u_offset:u_world,non_rule:false,smooth:false});}
                            }
                            for p in pair{if length(sub(*p,block))<navigation::ROUTE_PREVIEW&&count<c.arrow_count{if !grace{world_route_arrow(draw,add(world_from_block(*p,block,reference),[0.,0.7,0.]),delta,c.arrow_scale/arrow_scale(),s);}shown.push((add(*p,[0.,0.7,0.]),delta));count+=1;}}
                        }
                        u_world += distance;
                    }else if distance>0.02{
                        // Carry spacing across mesh polygon boundaries so a dense
                        // baked polyline does not create a dense arrow at every node.
                        if grace {
                            let steps=((distance/1.5).ceil() as usize).max(1);
                            for k in 0..=steps{let t=k as f32/steps as f32;let p=add(pair[0],delta.map(|x|x*t));if length(sub(p,block))<navigation::ROUTE_PREVIEW{push_grace_walk_point(&mut grace_spans,add(world_from_block(p,block,reference),[0.,0.95,0.]),u_world+distance*t,false,visual && kind.is_some());}}
                        }
                        while ground_mark<=distance&&count<c.arrow_count{let t=ground_mark/distance;let p=add(pair[0],delta.map(|x|x*t));if length(sub(p,block))<navigation::ROUTE_PREVIEW{if !grace{world_route_arrow(draw,add(world_from_block(p,block,reference),[0.,0.95,0.]),delta,c.arrow_scale/arrow_scale(),s);}shown.push((add(p,[0.,0.95,0.]),delta));count+=1;}ground_mark+=navigation::GROUND_ARROW_SPACING;}
                        ground_mark-=distance;
                        u_world += distance;
                    }
                    if count>=c.arrow_count{break;}
                }
                if grace { emit_grace_spans(draw, &grace_spans, c.arrow_scale / arrow_scale(), grace_variant_of(c), s); }
            r.held_cues=shown;r.held_at=Some(Instant::now());r.held_origin=block;r.held_goal=c.targets[0].id.clone();
            }else if let DrawSink::Ez(ez)=draw{for (p,d) in navigation::arrow_samples(&preview,c.arrow_count){let before=s.triangles;ground_arrow(ez,player,world_from_block(p,block,reference),d,c,s);if s.triangles>before{s.route_arrow_count+=1;}}}
            s.route_state=if obstructed&&r.route.is_some(){"repairing_blocked_route"}else if obstructed{"offline_path_obstructed"}else if pending_checks{"checking_landing_exit"}else if navigation::distance(block,*path.last().unwrap())<1.2{"pickup_within_reach"}else if offline.is_some()&&r.using_offline{"following_offline_navmesh"}else if partial{"following_checked_prefix"}else{"following_collision_checked_path"}.into();return;
        }
    }
    // A failed join no longer deletes the old route every frame. Search a new
    // supported connection, and retain the old path until a replacement is ready.
    if c.path_dots{
        for pair in path.windows(2){let delta=sub(pair[1],pair[0]);let kind=action_kind(r,pair[0],pair[1]);if delta[1].abs()<0.7&&!matches!(kind,Some("jump"|"step_jump"|"mount_jump")){continue;}
            if matches!(kind,Some("jump"|"step_jump"|"mount_jump"|"drop"|"drop_move")){let key=[pair[0][0],pair[0][1],pair[0][2],pair[1][0],pair[1][1],pair[1][2]].map(|v|(v*20.).round() as i32);if !r.air_cache.get(&key).is_some_and(|(ok,_)|*ok){continue;}}
            let horizontal=(block[0]-pair[0][0]).hypot(block[2]-pair[0][2]);
            let display=traversal_display_path(c,kind,pair[0],pair[1]);
            let top=display.as_ref().map(|ps|ps.iter().map(|p|p[1]).fold(f32::NEG_INFINITY,f32::max)).unwrap_or(pair[0][1].max(pair[1][1]));
            if horizontal<20.&&block[1]>pair[0][1].min(pair[1][1])-1.&&block[1]<top+5.{
                if let Some(air)=traversal_display_path(c,kind,pair[0],pair[1]){
                    for (p,d) in navigation::near_air_arrow_samples(&air,block,c.arrow_count){world_route_arrow(draw,add(world_from_block(p,block,reference),[0.,0.7,0.]),d,c.arrow_scale/arrow_scale(),s);}
                }else{world_route_arrow(draw,add(world_from_block(pair[1],block,reference),[0.,0.7,0.]),delta,c.arrow_scale/arrow_scale(),s);}
                s.action_hint=if r.spring_links.iter().any(|l|l.kind.starts_with("lift_")&&length(sub(l.to,pair[1]))<0.1){"电梯换层中：留在平台上，到站后继续导航；悬空箭头是出口提示。".into()}else if kind==Some("spring"){"灵魂气流换层中：跟随空中箭头调整方向，落稳后接续地面路线。".into()}else if kind==Some("ladder"){"爬梯换层中：沿梯子到出口；空中箭头表示梯子通路。".into()}else{"落脚／出口箭头已保留；先落稳，再接续地面通路。".into()};break;
            }
        }
    }
    if offline.is_none()&&r.route.is_none(){if let Some(start)=nav_ground(player,block,block,reference,s){
        let mut candidates:Vec<_>=path.iter().enumerate().filter(|(i,p)|i%3==0&&length(sub(**p,start))<35.).collect();candidates.sort_by(|a,b|length(sub(*a.1,start)).total_cmp(&length(sub(*b.1,start))));candidates.truncate(16);
        r.rejoin_suffixes=candidates.iter().map(|(i,_)|path[*i..].to_vec()).collect();
        let join_targets=if candidates.is_empty(){targets}else{candidates.iter().map(|(_,p)|**p).collect()};
        let mut search=navigation::Search::new_with_cell(start,join_targets,if r.fine_search{0.25}else{navigation::CELL});search.links=r.spring_links.clone();search.max_rise=if c.path_dots{if mounted_access{2.8}else{1.2}}else{0.65};search.max_drop=if c.path_dots{4.0}else{0.65};r.route=Some(search);r.route_built=Some(Instant::now());}}

    s.route_state="rejoining_checked_route".into();
}
fn camera_view_proj() -> Option<([[f32; 4]; 4], [f32; 3], f32, f32)> {
    let cam = unsafe { CSCamera::instance() }.ok()?;
    let p = &cam.pers_cam_1;
    let m = &p.matrix;
    let vp = dx12_renderer::build_view_proj(
        [m.0.0, m.0.1, m.0.2],
        [m.1.0, m.1.1, m.1.2],
        [m.2.0, m.2.1, m.2.2],
        [m.3.0, m.3.1, m.3.2],
        p.fov,
        p.aspect_ratio,
        p.near_plane,
        p.far_plane,
    )?;
    let n = if p.near_plane.is_finite() && p.near_plane > 0.001 { p.near_plane } else { 0.05 };
    let f = if p.far_plane.is_finite() && p.far_plane > n + 1.0 { p.far_plane } else { 10000.0 };
    Some((vp, [m.3.0, m.3.1, m.3.2], n, f))
}

// Ticket ext-20261214-165217-346dcdfe: prevent 1-frame mount/jump pose or camera glitches from clearing DX12 overlay.
const DEFAULT_MOUNT_OFFSET: [f32; 3] = [0.0, -1.42, 0.0];

fn resolve_reference_pose(mounted: bool, pos: [f32; 3], mount_pos: [f32; 3], last_mount_offset: &mut Option<[f32; 3]>) -> Option<[f32; 3]> {
    if !finite(pos) { return None; }
    if !mounted { return Some(pos); }
    if finite(mount_pos) && length(sub(mount_pos, pos)) <= 5.0 {
        *last_mount_offset = Some(sub(mount_pos, pos));
        return Some(mount_pos);
    }
    let offset = last_mount_offset.unwrap_or(DEFAULT_MOUNT_OFFSET);
    let fallback = add(pos, offset);
    if finite(fallback) && length(sub(fallback, pos)) <= 5.0 { Some(fallback) } else { None }
}

fn should_clear_dx12_on_non_dx_frame(state: &str) -> bool {
    !matches!(state, "invalid_reference_pose" | "no_renderer" | "invalid_draw_buffer")
}

fn frame(input:&Arc<RwLock<Option<Received>>>,runtime:&mut Runtime)->Status {
    let mut s = frame_inner(input, runtime);
    if s.backend != "dx12_instanced" && should_clear_dx12_on_non_dx_frame(&s.state) {
        dx12_renderer::publish_frame(dx12_renderer::FramePacket::default());
    }
    let dt = dx12_renderer::telemetry();
    s.dx12_installed = dt.installed;
    s.dx12_active = dt.active;
    s.dx12_hook_mode = dt.hook_mode;
    s.dx12_format = dt.format;
    s.dx12_color_mode = dt.color_mode;
    s.dx12_grace_tris = dt.grace_tris;
    s.dx12_grace_tex_native = dt.grace_tex_native;
    s.dx12_present_us = dt.present_us;
    s.dx12_presents = dt.presents;
    s.dx12_error = dt.error;
    s.dx12_depth_mode = dt.depth_mode;
    s.dx12_depth_active = dt.depth_active;
    s.dx12_depth_active_res = dt.depth_active_res;
    s.dx12_depth_probe_tracked = dt.depth_probe_tracked;
    s.dx12_depth_probe_untracked_clears = dt.depth_probe_untracked_clears;
    s.dx12_depth_probe_untracked_om_binds = dt.depth_probe_untracked_om_binds;
    s.dx12_depth_probe_last_clear_depth = dt.depth_probe_last_clear_depth;
    s.dx12_depth_probe = dt.depth_probe;
    #[cfg(feature = "ngp-randomizer")]
    if !STOP.load(Ordering::Relaxed) {
        if let Some(rand_rt) = runtime.ngp_rand.as_mut() {
            if std::panic::catch_unwind(std::panic::AssertUnwindSafe(|| rand_rt.tick())).is_err() {
                rand_rt.set_panic_error("ngp_randomizer tick panicked; navigation unaffected".into());
            }
            let rt = rand_rt.telemetry();
            s.randomizer_owner = rt.owner;
            s.randomizer_enabled = rt.enabled;
            s.randomizer_active = rt.active;
            s.randomizer_tier = rt.tier;
            s.randomizer_patched_lots = rt.patched_lots;
            s.randomizer_enemy_slots = rt.enemy_slots;
            s.randomizer_samples = rt.samples;
            s.randomizer_error = rt.error;
            s.randomizer_ng_cycle = rt.ng_cycle;
            s.randomizer_rules_path = rt.rules_path;
        }
    }
    s
}

fn frame_inner(input:&Arc<RwLock<Option<Received>>>,runtime:&mut Runtime)->Status {
    runtime.frames+=1;
    let mut s=Status{frames:runtime.frames,backend:"native_debug_geometry".into(),at_ms:SystemTime::now().duration_since(UNIX_EPOCH).unwrap_or_default().as_millis(),..Default::default()};
    let now=Instant::now();if let Some(last)=runtime.last{s.frame_hz=1.0/now.duration_since(last).as_secs_f64().max(0.00001);}runtime.last=Some(now);
    let received=input.try_read().ok().and_then(|v|v.clone());
    let Some(received)=received else{s.state="no_producer".into();return s;};
    let c=&received.control;s.sequence=c.sequence;s.mode=c.mode.clone();s.route_style=visual_style(c).map_or_else(|| c.route_style.clone(), |style| style.id().to_owned());
    if received.at.elapsed()>Duration::from_millis(1500){s.state="producer_stale".into();return s;}
    if !c.enabled||c.mode=="off"||STOP.load(Ordering::Relaxed){s.state="disabled".into();return s;}
    let Ok(world)=(unsafe{WorldChrMan::instance()}) else{s.state="no_world".into();return s;};
    let Some(player)=world.main_player.as_ref()else{runtime.anchor=None;s.state="no_player".into();return s;};
    let modules=&player.chr_ins.modules;let pos=arr(modules.physics.position);
    let block=[player.block_position.x,player.block_position.y,player.block_position.z];
    s.map=player.current_block_id.to_string();s.block=block;s.havok=pos;s.hp=modules.data.hp;
    s.mounted=modules.ride.is_mounted;
    // PlayerIns.block_position tracks the mount while riding. The rider physics pose
    // sits at the animated saddle, so use the matching mount pose as the reference.
    // During mount/jump transitions mount_position can briefly lag >5 m or become invalid;
    // fall back to the cached saddle-to-mount offset instead of blinking out the trail.
    let raw_mount=arr(modules.ride.mount_data.mount_position);
    let Some(reference)=resolve_reference_pose(s.mounted,pos,raw_mount,&mut runtime.last_mount_offset)else{s.reference_havok=if s.mounted{raw_mount}else{pos};s.state="invalid_reference_pose".into();return s;};
    s.reference_havok=reference;
    if !valid_map(&s.map)||!finite(pos)||!finite(block)||s.hp<=0||pos.into_iter().any(|v|v.abs()>100000.0){runtime.anchor=None;s.state="invalid_player".into();return s;}
    if let Ok(menu)=unsafe{CSMenuManImp::instance()}{
        let ptr=menu as *const CSMenuManImp as *const u8;
        s.menu_cd=unsafe{*ptr.add(0xcd)};s.menu_104=unsafe{*ptr.add(0x104)};s.loading_timer=menu.loading_screen_data.timer;
        if s.menu_cd!=0||s.menu_104!=0 {s.state="menu_or_loading".into();return s;}
    }
    // Normalize open-world planning to a common block origin so crossing a tile
    // during a spring jump does not discard the landing marker or cached route.
    let plan_map=if s.map.starts_with("m60_"){"m60_00_00_00".to_string()}else if s.map.starts_with("m61_"){"m61_00_00_00".to_string()}else{s.map.clone()};
    s.route_coordinate_map=plan_map.clone();let block=rebase(block,&s.map,&plan_map).unwrap_or(block);
    if !c.local_navigation{if let Ok(geometry)=unsafe{CSWorldGeomMan::instance()}{if geometry.blocks.len()<=1024{s.loaded_maps=geometry.blocks.iter().take(1024).map(|entry|entry.first.to_string()).filter(|m|valid_map(m)).collect();}}}
    if c.combat_hidden{s.state="combat_hidden".into();s.route_state="paused_for_combat".into();return s;}
    let signature=s.loaded_maps.join("|");if signature!=runtime.loaded_signature{runtime.loaded_signature=signature;runtime.held_cues.clear();runtime.held_at=None;runtime.edge_cache.clear();runtime.walk_cache.clear();runtime.air_cache.clear();runtime.live_actions.clear();}
    let mut localized=c.clone();localized.targets=c.targets.iter().filter_map(|t|rebase(t.position,&t.map,&plan_map).map(|position|Target{position,map:s.map.clone(),..t.clone()})).collect();localized.springs=c.springs.iter().filter_map(|t|rebase(t.position,&t.map,&plan_map).map(|position|Spring{position,map:s.map.clone(),..t.clone()})).collect();localized.ladders=c.ladders.iter().filter_map(|l|Some(Ladder{id:l.id.clone(),map:s.map.clone(),from:rebase(l.from,&l.map,&plan_map)?,to:rebase(l.to,&l.map,&plan_map)?})).collect();localized.lifts=c.lifts.iter().filter_map(|l|Some(Lift{id:l.id.clone(),map:s.map.clone(),from:rebase(l.from,&l.map,&plan_map)?,to:rebase(l.to,&l.map,&plan_map)?,state:l.state.clone()})).collect();let c=&localized;
    let q=glam::Quat::from(modules.physics.orientation);let forward=q.mul_vec3(glam::vec3(0.0,0.0,-1.0));
    s.forward=[forward.x,forward.y,forward.z];

    let is_probe = matches!(c.mode.as_str(),"probe_line"|"probe_ground");
    let cam_vp = if !is_probe && c.dx12_instanced && !dx12_renderer::kill_switch_active() && dx12_renderer::is_active() {
        camera_view_proj()
    } else {
        None
    };

    if let Some((view_proj, cam_pos, cam_near, cam_far)) = cam_vp {
        let mut pkt = dx12_renderer::FramePacket {
            enabled: true,
            at: Instant::now(),
            view_proj,
            cam_pos,
            cam_near,
            cam_far,
            arrows: Vec::with_capacity(if is_grace_style(c) { 0 } else { c.arrow_count.min(dx12_renderer::MAX_ARROWS) }),
            grace_tris: Vec::with_capacity(if is_grace_style(c) { 2048 } else { 0 }),
            flat_tris: Vec::with_capacity(512),
            flat_top_tris: Vec::with_capacity(64),
            lines: Vec::with_capacity(64),
        };
        {
            let mut sink = DrawSink::Dx(&mut pkt);
            if c.path_dots||c.route_maps.contains(&s.map){route_arrows(&mut sink,player,block,reference,c,runtime,&mut s);}
            else{runtime.route=None;runtime.route_key.clear();runtime.route_path.clear();runtime.route_target=None;}
            collectible_annotations(&mut sink,block,reference,&plan_map,c,&mut s);
        }
        s.backend = "dx12_instanced".into();
        s.state=if c.path_dots&&s.route_arrow_count>0{"drawing_path_arrows"}else if s.route_arrow_count>0{"drawing_route_arrows"}else if s.annotation_count>0{"drawing_collectible_markers"}else if s.lines>0{if c.mode=="probe_targets"{"drawing_probe_targets"}else{"drawing_targets"}}else{"no_local_surface_target"}.into();
        dx12_renderer::publish_frame(pkt);
        return s;
    }

    let Ok(rend)=(unsafe{RendMan::instance_mut()})else{s.state="no_renderer".into();return s;};
    let draw=rend.debug_ez_draw.as_mut();
    if draw.current_buffer_index>1{s.state="invalid_draw_buffer".into();return s;}
    let old= &draw.current_buffer().ez_draw_state.base;
    let (old_depth,old_fill,old_line,old_color)=(old.depth_mode,old.fill_mode,old.line_color,old.fill_color);
    s.original_depth=old_depth;s.applied_depth=c.depth_mode.unwrap_or(old_depth);
    draw.set_depth_mode(s.applied_depth);draw.set_fill_mode(EzDrawFillMode::Fill);draw.set_color(&F32Vector4(0.05,0.95,1.0,0.9));
    if is_probe{
        let renew=runtime.anchor.as_ref().is_none_or(|a|a.revision!=c.anchor_revision||a.session!=c.session);
        if renew {let yaw=forward.x.atan2(forward.z)+c.yaw_offset;runtime.anchor=Some(Anchor{map:s.map.clone(),block,direction:[yaw.sin(),0.0,yaw.cos()],revision:c.anchor_revision,session:c.session.clone()});}
        let a=runtime.anchor.as_ref().unwrap();
        if a.map!=s.map||length(sub(a.block,block))>35.0{s.state="anchor_outside_area".into();}
        else {
            let anchor=add(world_from_block(a.block,block,reference),[0.0,c.probe_base_y,0.0]);
            if c.mode=="probe_line"{
                let p=add(anchor,[a.direction[0]*2.0,0.4,a.direction[2]*2.0]);
                line(draw,add(p,[-0.6,0.0,0.0]),add(p,[0.6,0.0,0.0]),&mut s);line(draw,add(p,[0.0,0.0,-0.6]),add(p,[0.0,0.0,0.6]),&mut s);
                triangle(draw,add(p,[-0.35,0.0,0.0]),add(p,[0.35,0.0,0.0]),add(p,[0.0,0.0,-0.9]),&mut s);s.anchors.push(p);
            }else{for distance in [1.8,3.8,5.8]{let p=add(anchor,[a.direction[0]*distance,0.0,a.direction[2]*distance]);ground_arrow(draw,player,p,a.direction,c,&mut s);}}
            s.state="drawing_probe".into();
        }
    }else {
        let mut sink = DrawSink::Ez(draw);
        if c.path_dots||c.route_maps.contains(&s.map){route_arrows(&mut sink,player,block,reference,c,runtime,&mut s);}
        else{runtime.route=None;runtime.route_key.clear();runtime.route_path.clear();runtime.route_target=None;}
        let current_map=s.map.clone();
        let mut local:Vec<_>=c.targets.iter().filter(|t|t.map==current_map&&(c.path_dots||length(sub(t.position,block))<65.0)).collect();
        // A grouped collection goal may have >3 points. Always show the exact
        // point selected by navigation, even when it is the fourth/fifth entry.
        local.sort_by_key(|t|if Some(t.position)==s.route_target{0}else{1});
        if let DrawSink::Ez(ez)=&mut sink {
            for target in local.into_iter().take(if c.path_dots{0}else{1}){
                let p=world_from_block(target.position,block,reference);if c.path_dots{let distance=length(sub(target.position,block));let radius=(distance*0.002).clamp(0.16,1.5);let base=if distance<65.{ray(player,p,c,&mut s).unwrap_or(p)}else{p};world_ball(ez,add(base,[0.,radius+0.12,0.]),radius,&mut s);}else{ground_ring(ez,player,p,c,&mut s);}
            }
        }
        collectible_annotations(&mut sink,block,reference,&plan_map,c,&mut s);
        s.state=if c.path_dots&&s.route_arrow_count>0{"drawing_path_arrows"}else if s.route_arrow_count>0{"drawing_route_arrows"}else if s.annotation_count>0{"drawing_collectible_markers"}else if s.lines>0{if c.mode=="probe_targets"{"drawing_probe_targets"}else{"drawing_targets"}}else{"no_local_surface_target"}.into();
    }
    // Restore every modified state through the API so the dirty flags remain valid.
    draw.set_depth_mode(old_depth);draw.set_fill_mode(old_fill);draw.set_line_color(&old_line);draw.set_fill_color(&old_color);
    s
}

fn bootstrap_engine_hooks<T, E1, E2, FWait, FBooted, FInstallDx12, FTask, FLog>(
    wait_system_init: FWait,
    check_world_booted: FBooted,
    install_dx12: FInstallDx12,
    wait_task_runner: FTask,
    mut log_msg: FLog,
) -> Option<T>
where
    E1: std::fmt::Debug,
    E2: std::fmt::Debug,
    FWait: FnOnce() -> Result<(), E1>,
    FBooted: FnOnce() -> bool,
    FInstallDx12: FnOnce(bool),
    FTask: FnOnce() -> Result<T, E2>,
    FLog: FnMut(&str),
{
    // CRITICAL: Never invoke any `from-singleton` (`*::instance()`) before
    // `wait_for_system_init` finishes. Early injectors (`winmm.dll` / Seamless Co-op)
    // load before CRT/DLRF reflection initializes; calling `WorldChrMan::instance()`
    // early permanently caches an empty DLRF singleton map and breaks `CSTaskImp`.
    if let Err(e) = wait_system_init() {
        log_msg(&format!("system init unavailable: {e:?}"));
        return None;
    }
    let already_booted = check_world_booted();
    install_dx12(already_booted);
    match wait_task_runner() {
        Ok(task) => Some(task),
        Err(e) => {
            log_msg(&format!("task runner unavailable: {e:?}"));
            None
        }
    }
}

fn start(root:PathBuf) {
    log(&root,"starting build-gated native backend");
    let Ok(exe)=std::env::current_exe()else{return;};
    let game_dir=exe.parent().map(|p|p.to_path_buf());
    let Ok(bytes)=fs::read(&exe)else{return;};
    let hash=format!("{:X}",Sha256::digest(&bytes));
    if hash!=BUILD&&hash!=BUILD_2720{log(&root,"unsupported executable fingerprint; no engine calls");return;}
    drop(bytes);
    {
        let root_for_hud=root.clone();
        let game_dir_for_hud=game_dir.clone();
        std::thread::spawn(move||{
            let _=std::panic::catch_unwind(std::panic::AssertUnwindSafe(||{
                hud_launcher::maybe_auto_launch_hud(&root_for_hud,game_dir_for_hud.as_deref(),PIPE,|msg|log(&root_for_hud,msg));
            }));
        });
    }
    let input=Arc::new(RwLock::new(None));let status=Arc::new(Mutex::new(Status::default()));
    {let input=input.clone();let root=root.clone();std::thread::spawn(move||pipe_reader(input,root));}
    {let status=status.clone();let root=root.clone();std::thread::spawn(move||loop{if let Ok(s)=status.lock(){if let Ok(bytes)=serde_json::to_vec_pretty(&*s){let temp=root.join("native-status.tmp");if fs::write(&temp,bytes).is_ok(){let _=fs::rename(temp,root.join("native-status.json"));}}}std::thread::sleep(Duration::from_millis(500));});}
    let Some(task)=bootstrap_engine_hooks(
        ||eldenring::util::system::wait_for_system_init(&fromsoftware_shared::Program::current(),Duration::from_secs(90)),
        ||unsafe{WorldChrMan::instance().is_ok()},
        |already_booted|dx12_renderer::install_async(root.clone(),already_booted,||unsafe{WorldChrMan::instance().is_ok()}),
        ||CSTaskImp::wait_for_instance(Duration::from_secs(90)),
        |msg|log(&root,msg),
    )else{return;};
    let mut runtime=Runtime::default();
    #[cfg(feature = "ngp-randomizer")]
    { runtime.ngp_rand = Some(ngp_randomizer::NgpRandomizerRuntime::new(root.clone())); }
    memory_telemetry::start(root.clone(), hash);
    let handle=task.run_recurring(move|_:&FD4TaskData|{
        let start=Instant::now();
        match std::panic::catch_unwind(std::panic::AssertUnwindSafe(||frame(&input,&mut runtime))){
            Ok(mut s)=>{s.callback_us=start.elapsed().as_secs_f64()*1e6;runtime.max_us=runtime.max_us.max(s.callback_us);s.max_callback_us=runtime.max_us;publish(&status,s);},
            Err(_)=>{STOP.store(true,Ordering::Relaxed);publish(&status,Status{state:"rust_panic_disabled".into(),..Default::default()});}
        }
    },CSTaskGroupIndex::ChrIns_PostPhysics);
    std::mem::forget(handle);log(&root,"registered ChrIns_PostPhysics callback");
}

#[unsafe(no_mangle)]
pub unsafe extern "system" fn DllMain(module:usize,reason:u32,_reserved:usize)->i32 {
    if reason==1 {
        use windows::{core::PCWSTR,Win32::{Foundation::HMODULE,System::LibraryLoader::{GetModuleFileNameW,GetModuleHandleExW,GET_MODULE_HANDLE_EX_FLAG_FROM_ADDRESS,GET_MODULE_HANDLE_EX_FLAG_PIN}}};
        let mut path=[0u16;2048];let len=unsafe{GetModuleFileNameW(Some(HMODULE(module as *mut _)),&mut path)} as usize;
        if len>0&&len<path.len() {
            if let Some(root)=PathBuf::from(String::from_utf16_lossy(&path[..len])).parent().map(|p|p.to_path_buf()) {
                // Route B: synchronously patch 3 PE IAT slots (<30 us, no loader-lock violations, no dummy DX12 device)
                // BEFORE eldenring.exe starts creating its DX12 device & scene depth buffers.
                dx12_renderer::install_iat_early(&root);
                std::thread::spawn(move||{
                    let mut pinned=HMODULE::default();let _=unsafe{GetModuleHandleExW(GET_MODULE_HANDLE_EX_FLAG_FROM_ADDRESS|GET_MODULE_HANDLE_EX_FLAG_PIN,PCWSTR(DllMain as *const () as *const u16),&mut pinned)};
                    start(root);
                });
            }
        }
    }
    1
}

#[cfg(test)]mod tests {
 use super::*;

 #[test]fn current_marker_requires_exact_goal_and_known_source_state(){
  let mut a:Annotation=serde_json::from_str(r#"{"id":"native-source","map":"m12_01_00_00","position":[0,0,0],"source":"fixed","schedule":"current","stateKnown":true}"#).unwrap();
  assert!(a.valid());assert!(!active_annotation(&a,Some("goal-a")));
  a.goal_id=Some("goal-a".into());assert!(active_annotation(&a,Some("goal-a")));{let c=annotation_color(&a,Some("goal-a"));assert_eq!([c.0,c.1,c.2,c.3],[ACTIVE_RED.0,ACTIVE_RED.1,ACTIVE_RED.2,ACTIVE_RED.3]);}
  assert!(!active_annotation(&a,Some("goal-b")));assert!(!active_annotation(&a,None));
  a.state_known=false;assert!(!active_annotation(&a,Some("goal-a")));{let c=annotation_color(&a,Some("goal-a"));assert_ne!([c.0,c.1,c.2,c.3],[ACTIVE_RED.0,ACTIVE_RED.1,ACTIVE_RED.2,ACTIVE_RED.3]);}
 }
 #[test]fn phase_tile_rebases_annotations_without_changing_navigation_origin(){assert_eq!(rebase([1.,2.,3.],"m60_45_36_16","m60_00_00_00"),Some([11521.,2.,9219.]));assert_eq!(rebase([1.,2.,3.],"m60_22_18_17","m60_45_36_00"),rebase([1.,2.,3.],"m60_22_18_01","m60_45_36_00"));}
 #[test]fn collectible_annotations_reject_unknown_sources_and_nonfinite_positions(){let mut a=Annotation{id:"source".into(),map:"m14_00_00_00".into(),position:[1.,2.,3.],source:"enemy_drop".into(),schedule:"later".into(),state_known:true,goal_id:None};assert!(a.valid());a.source="potential_enemy_reward".into();assert!(!a.valid());a.source="fixed".into();a.position[1]=f32::NAN;assert!(!a.valid());}
 #[test]fn authored_route_wire_preserves_checked_polyline(){
  let Ok(file)=std::env::var("ELDEN_AUTHORED_ROUTE_TEST_FILE")else{return;};
  let rows:Vec<serde_json::Value>=serde_json::from_slice(&std::fs::read(file).unwrap()).unwrap();let mut segments=0;
  for row in &rows{let route:OfflineRoute=serde_json::from_value(row["route"].clone()).unwrap();assert!(!route.points.is_empty()&&route.points.len()<=2048&&route.actions.len()<=128);assert!(route.points.iter().all(|p|finite(*p)));
   for raw in row["denseActions"].as_array().unwrap(){let action:RouteAction=serde_json::from_value(raw.clone()).unwrap();assert!(route.actions.iter().any(|a|a.kind==action.kind&&length(sub(a.from,action.from))<0.005&&length(sub(a.to,action.to))<0.005));assert!(route.points.windows(2).any(|p|length(sub(p[0],action.from))<0.005&&length(sub(p[1],action.to))<0.005));let h=(action.to[0]-action.from[0]).hypot(action.to[2]-action.from[2]);assert!(h<=0.21);assert!(navigation::traversal_cue_path(&action.kind,action.from,action.to,None).is_none(),"explicit trace was curved again");segments+=1;}
  }
  assert!(segments>0);println!("{} actual planner/C# wire frames, {} explicit air segments preserve the authored polyline",rows.len(),segments);
 }
 #[test]fn transform_stays_fixed_when_player_moves(){assert_eq!(world_from_block([3.,4.,5.],[1.,2.,3.],[101.,202.,303.]),[103.,204.,305.]);assert_eq!(world_from_block([3.,4.,5.],[2.,3.,4.],[102.,203.,304.]),[103.,204.,305.]);}
 #[test]fn map_contract_rejects_unknown_and_malformed(){assert!(valid_map("m31_15_00_00"));assert!(!valid_map("m31_15_00"));assert!(!valid_map("mXX_15_00_00"));}
 #[test]fn block_lod_rebase_preserves_world_position_and_rejects_other_worlds(){let p=rebase([273.323,88.801,240.108],"m60_10_08_02","m60_43_34_00").unwrap();assert!((p[0]+110.677).abs()<0.001&&(p[2]-112.108).abs()<0.001);assert!(rebase([0.,0.,0.],"m60_43_34_00","m61_43_34_00").is_none());assert!(rebase([0.,0.,0.],"m31_00_00_00","m31_01_00_00").is_none());}
 #[test]fn overworld_tile_crossing_keeps_one_planning_point(){assert_eq!(rebase([127.,30.,0.],"m60_42_33_00","m60_00_00_00"),rebase([-129.,30.,0.],"m60_43_33_00","m60_00_00_00"));}
 #[test]fn marker_mesh_has_vertical_volume_not_a_flat_ring(){let c=[1.,2.,3.];let bottom=sphere_vertex(c,0.2,-std::f32::consts::FRAC_PI_2,0.);let top=sphere_vertex(c,0.2,std::f32::consts::FRAC_PI_2,0.);let side=sphere_vertex(c,0.2,0.,0.);assert!((top[1]-bottom[1]-0.4).abs()<0.001);assert!((side[0]-1.2).abs()<0.001);}
 #[test]fn controls_are_bounded(){let mut c=Control{local_navigation:false,water_surface_cues:false,trial_route:None,combat_hidden:false,dx12_instanced:true,schema:45,session:"test".into(),sequence:1,enabled:true,mode:"probe_ground".into(),anchor_revision:1,depth_mode:None,ray_filter:0,width:0.7,offset:0.03,yaw_offset:0.,ray_above:1.2,ray_below:3.,max_surface_delta:1.3,probe_base_y:0.,targets:vec![],annotations:vec![],arrow_scale:0.55,route_maps:vec![],arrow_count:10,path_dots:false,route_style:default_route_style(),route_visual_style:None,springs:vec![],ladders:vec![],lifts:vec![],offline_route:None};assert!(c.valid());c.width=f32::NAN;assert!(!c.valid());c.width=0.7;c.targets=vec![Target{bounds:None,id:"x".into(),map:"m31_15_00_00".into(),position:[f32::INFINITY,0.,0.],kind:String::new()}];assert!(!c.valid());}
}
#[cfg(test)]mod non_rule_colour_tests{use super::*;
 #[test]fn route_action_reads_non_rule_flag_and_defaults_false(){
  let a:RouteAction=serde_json::from_str(r#"{"from":[0,0,0],"to":[1,0,0],"kind":"drop","interaction":null,"instruction":null,"nonRule":true}"#).unwrap();assert!(a.non_rule);
  let b:RouteAction=serde_json::from_str(r#"{"from":[0,0,0],"to":[1,0,0],"kind":"walk_gap"}"#).unwrap();assert!(!b.non_rule);}
}
// Claude 2026-10-28: active (current pickup) marker. Pure functions only; no engine calls.
#[cfg(test)]mod active_marker_tests{use super::*;
 const MAP:&str="m32_02_00_00";
 fn rgba(v:F32Vector4)->[f32;4]{[v.0,v.1,v.2,v.3]}
 fn control(annotations:Vec<Annotation>,goal:Option<&str>)->Control{
  let mut c=Control{local_navigation:true,water_surface_cues:true,trial_route:None,combat_hidden:false,dx12_instanced:true,schema:45,session:"test".into(),sequence:1,enabled:true,mode:"targets".into(),anchor_revision:1,depth_mode:None,ray_filter:94,width:0.7,offset:0.06,yaw_offset:0.,ray_above:1.2,ray_below:3.,max_surface_delta:1.3,probe_base_y:0.,targets:vec![],annotations,arrow_scale:0.4125,route_maps:vec![],arrow_count:256,path_dots:true,route_style:default_route_style(),route_visual_style:None,springs:vec![],ladders:vec![],lifts:vec![],offline_route:None};
  if let Some(goal)=goal{c.targets=vec![Target{bounds:None,id:goal.into(),map:MAP.into(),position:[0.,0.,0.],kind:"item".into()}];}
  assert!(c.valid());c
 }
 fn ann(id:&str,source:&str,schedule:&str,known:bool,goal:Option<&str>,position:[f32;3])->Annotation{Annotation{id:id.into(),map:MAP.into(),position,source:source.into(),schedule:schedule.into(),state_known:known,goal_id:goal.map(Into::into)}}
 fn faces(b:&MarkBatch)->Vec<[[f32;3];3]>{b.prims.iter().filter_map(|p|if let MarkPrim::Face(a,b,c)=p{Some([*a,*b,*c])}else{None}).collect()}
 fn area(f:&[[f32;3];3])->f32{let u=sub(f[1],f[0]);let v=sub(f[2],f[0]);length([u[1]*v[2]-u[2]*v[1],u[2]*v[0]-u[0]*v[2],u[0]*v[1]-u[1]*v[0]])*0.5}
 fn centroid(f:&[[f32;3];3])->[f32;3]{[(f[0][0]+f[1][0]+f[2][0])/3.,(f[0][1]+f[1][1]+f[2][1])/3.,(f[0][2]+f[1][2]+f[2][2])/3.]}
 // 2D billboard coordinates (along `right`, vertical) relative to a centre, in head radii.
 fn local(p:[f32;3],center:[f32;3],right:[f32;3],radius:f32)->(f32,f32){let d=sub(p,center);((d[0]*right[0]+d[2]*right[2])/radius,d[1]/radius)}
 fn inside_convex(p:(f32,f32),poly:&[(f32,f32)])->bool{let mut sign=0.;for i in 0..poly.len(){let a=poly[i];let b=poly[(i+1)%poly.len()];let c=(b.0-a.0)*(p.1-a.1)-(b.1-a.1)*(p.0-a.0);if c.abs()<1e-6{continue;}if sign==0.{sign=c.signum();}else if c.signum()!=sign{return false;}}true}

 #[test]fn active_red_is_pure_opaque_red_and_frame_is_black(){
  assert_eq!(rgba(ACTIVE_RED),[0.25,0.,0.,1.]);assert_eq!(rgba(ACTIVE_FRAME),[0.,0.,0.,1.]);
  assert_eq!(rgba(annotation_color(&ann("src","fixed","current",true,Some("g"),[0.;3]),Some("g"))),[0.25,0.,0.,1.]);
  assert_eq!(rgba(annotation_color(&ann("src","enemy_drop","later",true,Some("g"),[0.;3]),Some("g"))),[0.25,0.,0.,1.]);
 }
 #[test]fn other_colours_are_unchanged_and_current_is_pure_blue(){
  assert_eq!(rgba(annotation_color(&ann("a","fixed","current",true,Some("other"),[0.;3]),Some("g"))),[0.,0.,1.,1.]);
  assert_eq!(rgba(annotation_color(&ann("a","fixed","later",true,None,[0.;3]),Some("g"))),[1.,0.62,0.06,0.95]);
  assert_eq!(rgba(annotation_color(&ann("a","fixed","unlisted",true,None,[0.;3]),Some("g"))),[0.9,0.94,1.,0.9]);
  assert_eq!(rgba(annotation_color(&ann("a","fixed","current",false,Some("g"),[0.;3]),Some("g"))),[0.55,0.6,0.68,0.9]);
  assert_eq!(rgba(annotation_color(&ann("a","fixed","current",true,Some("g"),[0.;3]),None)),[0.,0.,1.,1.]);
 }
 // Model of the observed display chain (feedback captures): each channel scaled by the scene exposure k, then a steep
 // clip. Not a claim about the exact curve; it shows why a non-zero green channel lets a red marker turn yellow.
 #[test]fn per_channel_gain_turns_old_red_yellow_but_never_the_new_red(){
  let shown=|c:F32Vector4,k:f32|[c.0,c.1,c.2].map(|v|((v*k-1.)*4.).clamp(0.,1.));
  let old=F32Vector4(1.,0.08,0.06,0.98);
  assert!((1..400).map(|k|shown(old,k as f32*0.1)).any(|p|p==[1.,1.,0.]),"old red never reached the yellow of 20261027-222431");
  for k in (1..100000).map(|k|k as f32*0.01){let p=shown(ACTIVE_RED,k);assert_eq!([p[1],p[2]],[0.,0.]);let b=shown(CURRENT_BLUE,k);assert_eq!([b[0],b[1]],[0.,0.]);}
  let old_blue=F32Vector4(0.12,0.48,1.,0.95);
  assert!((1..400).map(|k|shown(old_blue,k as f32*0.1)).any(|p|p[1]==1.&&p[2]==1.),"old blue never reached cyan/white like ticket 175343");
 }
 #[test]fn active_diamond_keeps_the_old_size_and_height_inside_a_black_band(){
  for d in [0.5f32,2.,10.,25.,40.,79.]{
   let item=[3.,10.,-4.];let block=[item[0]+d,item[1],item[2]];let reference=[100.,50.,200.];
   let plan=annotation_plan(block,reference,MAP,&control(vec![ann("src","fixed","current",true,Some("g"),item)],Some("g")));
   assert_eq!(plan.batches.len(),2);assert_eq!(rgba(plan.batches[0].color),[0.,0.,0.,1.]);assert_eq!(rgba(plan.batches[1].color),[0.25,0.,0.,1.]);
   // The pre-change diamond, verbatim: radius, centre and the four vertices of the red fill.
   let r=(d*0.006).clamp(0.18,0.48);let center=add(world_from_block(item,block,reference),[0.,0.85+r,0.]);
   let toward=sub(reference,center);let norm=(toward[0]*toward[0]+toward[2]*toward[2]).sqrt().max(0.001);let right=[toward[2]/norm,0.,-toward[0]/norm];
   let point=|x:f32,y:f32|add(center,[right[0]*x*r,y*r,right[2]*x*r]);let old=[point(0.,1.),point(0.8,0.),point(0.,-1.),point(-0.8,0.)];
   let fill=faces(&plan.batches[1]);
   for v in fill.iter().flatten(){assert!(old.iter().any(|o|(0..3).all(|k|(o[k]-v[k]).abs()<1e-4)),"d={d}: fill vertex {v:?} is not an old diamond vertex");}
   for o in &old{assert!(fill.iter().flatten().any(|v|(0..3).all(|k|(o[k]-v[k]).abs()<1e-4)),"d={d}: old vertex {o:?} missing");}
   let red:f32=fill.iter().map(area).sum::<f32>()/2.;assert!((red-1.6*r*r).abs()<1e-3,"d={d}: red area {red} vs old {}",1.6*r*r);
   assert_eq!(plan.active_pin,Some(center));
  }
 }
 #[test]fn frame_band_never_overlaps_the_red_fill(){
  let item=[0.,0.,0.];let block=[7.,1.,-3.];let reference=[0.,0.,0.];
  for (id,lower) in [("src",1.),("approach-target:g:0",1.)]{
   let plan=annotation_plan(block,reference,MAP,&control(vec![ann(id,"fixed","current",true,Some("g"),item)],Some("g")));
   let frame=faces(&plan.batches[0]);let fill=faces(&plan.batches[1]);
   let ys:Vec<f32>=fill.iter().flatten().map(|p|p[1]).collect();
   let top=ys.iter().cloned().fold(f32::NEG_INFINITY,f32::max);let bottom=ys.iter().cloned().fold(f32::INFINITY,f32::min);
   let radius=(top-bottom)/(1.+lower);
   // fill[0] = (top, right, left): its right/left vertices sit on the widest line through the centre.
   let center=[(fill[0][1][0]+fill[0][2][0])*0.5,top-radius,(fill[0][1][2]+fill[0][2][2])*0.5];
   let right=marker_right(reference,center);let kite=[(0.,1.),(0.8,0.),(0.,-lower),(-0.8,0.)];
   let outer=kite.map(|(x,y)|(x*ACTIVE_FRAME_SCALE,y*ACTIVE_FRAME_SCALE));
   for f in &fill{assert!(inside_convex(local(centroid(f),center,right,radius),&kite),"{id}: fill outside its kite");}
   for f in &frame{let q=local(centroid(f),center,right,radius);assert!(!inside_convex(q,&kite),"{id}: frame face inside the red fill");assert!(inside_convex(q,&outer),"{id}: frame face outside the frame");}
  }
 }
 #[test]fn active_is_submitted_last_and_inactive_geometry_is_unchanged(){
  let block=[20.,0.,0.];let reference=[20.,0.,0.];
  let anns=vec![ann("src","fixed","current",true,Some("g"),[0.,0.,0.]),ann("blue","fixed","current",true,Some("other"),[5.,0.,1.]),ann("orange","enemy_drop","later",true,None,[8.,0.,-2.]),ann("ring","unknown_drop","unlisted",true,None,[9.,0.,3.]),ann("far","fixed","later",true,None,[101.,0.,0.])];
  let plan=annotation_plan(block,reference,MAP,&control(anns.clone(),Some("g")));
  assert_eq!(plan.ids,["src","blue","orange","ring"]);assert_eq!(plan.active_ids,["src"]);
  assert_eq!(plan.batches.len(),6);assert_eq!(rgba(plan.batches[4].color),[0.,0.,0.,1.]);assert_eq!(rgba(plan.batches[5].color),[0.25,0.,0.,1.]);
  // The pre-change code path, verbatim, for the inactive fixed marker.
  let a=&anns[1];let p=a.position;let distance=length(sub(p,block));let radius=(distance*0.006).clamp(0.18,0.48);let center=add(world_from_block(p,block,reference),[0.,0.85+radius,0.]);
  let toward=sub(reference,center);let norm=(toward[0]*toward[0]+toward[2]*toward[2]).sqrt().max(0.001);let right=[toward[2]/norm,0.,-toward[0]/norm];
  let point=|x:f32,y:f32|add(center,[right[0]*x*radius,y*radius,right[2]*x*radius]);
  let (top,left,bottom,rt)=(point(0.,1.),point(-0.8,0.),point(0.,-1.),point(0.8,0.));
  // The blue current diamond: black band, then pure blue fill over exactly the old diamond's vertices and area.
  assert_eq!(rgba(plan.batches[0].color),[0.,0.,0.,1.]);assert_eq!(rgba(plan.batches[1].color),[0.,0.,1.,1.]);
  let fill=faces(&plan.batches[1]);let old=[top,left,bottom,rt];
  for v in fill.iter().flatten(){assert!(old.iter().any(|o|(0..3).all(|k|(o[k]-v[k]).abs()<1e-4)));}
  assert!((fill.iter().map(area).sum::<f32>()/2.-1.6*radius*radius).abs()<1e-3);
  assert_eq!(rgba(plan.batches[2].color),[1.,0.62,0.06,0.95]);assert_eq!(rgba(plan.batches[3].color),[0.9,0.94,1.,0.9]);
  assert_eq!(faces(&plan.batches[2]).len(),2);assert!(plan.batches[3].prims.iter().all(|p|matches!(p,MarkPrim::Line(..)))&&plan.batches[3].prims.len()==12);
 }
 #[test]fn approach_column_keeps_its_size_and_height_and_precedes_the_pin(){
  let block=[10.,0.,0.];let reference=[10.,0.,0.];
  let plan=annotation_plan(block,reference,MAP,&control(vec![ann("src","fixed","current",true,Some("g"),[0.,6.,0.]),ann("approach-target:g:0","fixed","current",true,Some("g"),[0.,0.,0.])],Some("g")));
  assert_eq!(plan.active_ids,["src","approach-target:g:0"]);assert_eq!(plan.batches.len(),4);
  let column=faces(&plan.batches[1]);let ys:Vec<f32>=column.iter().flatten().map(|p|p[1]).collect();
  let old_r=(10f32*0.006).clamp(0.18,0.48);
  assert!((ys.iter().cloned().fold(f32::NEG_INFINITY,f32::max)-(0.85+2.*old_r)).abs()<1e-4&&(ys.iter().cloned().fold(f32::INFINITY,f32::min)-0.85).abs()<1e-4);
  let r=marker_radius(length(sub([0.,6.,0.],block)));let pin=faces(&plan.batches[3]);let ys:Vec<f32>=pin.iter().flatten().map(|p|p[1]).collect();
  assert!((ys.iter().cloned().fold(f32::NEG_INFINITY,f32::max)-(6.85+2.*r)).abs()<1e-4&&(ys.iter().cloned().fold(f32::INFINITY,f32::min)-6.85).abs()<1e-4);
 }
 #[test]fn no_pin_without_an_exact_known_goal(){
  let c=control(vec![ann("u","fixed","current",false,Some("g"),[0.;3]),ann("o","fixed","current",true,Some("other"),[1.,0.,0.]),ann("n","fixed","later",true,None,[2.,0.,0.])],Some("g"));
  let plan=annotation_plan([5.,0.,0.],[5.,0.,0.],MAP,&c);assert!(plan.active_pin.is_none()&&plan.active_ids.is_empty());
  assert!(plan.batches.iter().all(|b|rgba(b.color)!=[0.25,0.,0.,1.]));
  // the only black batch is the band of the blue current marker "o", directly before its fill
  for (k,b) in plan.batches.iter().enumerate(){if rgba(b.color)==[0.,0.,0.,1.]{assert_eq!(rgba(plan.batches[k+1].color),[0.,0.,1.,1.]);}}
  let plan=annotation_plan([5.,0.,0.],[5.,0.,0.],MAP,&control(c.annotations.clone(),None));assert!(plan.active_pin.is_none());
 }
 #[test]fn current_triangle_is_framed_pure_blue_and_ring_is_pure_blue_lines(){
  let c=control(vec![ann("t","enemy_drop","current",true,None,[1.,0.,0.]),ann("r","unknown_drop","current",true,None,[2.,0.,1.]),ann("l","enemy_drop","later",true,None,[3.,0.,2.])],Some("g"));
  let plan=annotation_plan([5.,0.,0.],[5.,0.,0.],MAP,&c);
  let cs:Vec<[f32;4]>=plan.batches.iter().map(|b|rgba(b.color)).collect();
  assert_eq!(cs,vec![[0.,0.,0.,1.],[0.,0.,1.,1.],[0.,0.,1.,1.],[1.,0.62,0.06,0.95]]);
  assert_eq!(faces(&plan.batches[1]).len(),2);                                                       // one triangle, both windings
  assert!(plan.batches[2].prims.iter().all(|p|matches!(p,MarkPrim::Line(..)))&&plan.batches[2].prims.len()==12);
  assert_eq!(faces(&plan.batches[3]).len(),2);                                                       // later triangle unchanged
  let frame=faces(&plan.batches[0]);assert_eq!(frame.len(),12);                                      // 3 edges x 2 quads-halves x 2 windings
 }
 #[test]fn route_style_validation_and_default_backward_compat(){
  let mut c=control(vec![],Some("g"));
  assert_eq!(c.route_style,"cyan_arrows");assert!(c.valid());
  c.route_style="grace_guidance".into();assert!(c.valid());
  c.route_style="grace_particles".into();assert!(c.valid());
  c.route_style="starry_grace".into();assert!(c.valid());
  c.route_style="invalid_mode".into();assert!(!c.valid());
  let mut val=serde_json::to_value(&control(vec![],None)).unwrap();
  val.as_object_mut().unwrap().remove("routeStyle");
  let decoded:Control=serde_json::from_value(val).unwrap();
  assert_eq!(decoded.route_style,"cyan_arrows");assert!(decoded.valid());
 }
 #[test]fn grace_guidance_emits_crossed_ribbon_and_motes_including_vertical_ladders(){
  let mut pkt=dx12_renderer::FramePacket::default();
  let mut st=Status::default();
  let spans=vec![
   GraceSpan{pins:vec![],points:vec![[0.,1.,0.],[4.,1.,0.],[8.,1.,4.]],u_offset:10.0,non_rule:false,smooth:true},
   GraceSpan{pins:vec![],points:vec![[8.,1.,4.],[8.,12.,4.]],u_offset:20.0,non_rule:true,smooth:false},
  ];
  {let mut sink=DrawSink::Dx(&mut pkt);emit_grace_spans(&mut sink,&spans,0.75,GraceVariant::Ribbon,&mut st);}
  assert!(pkt.arrows.is_empty(),"grace mode must not emit cyan arrow instances");
  assert!(pkt.grace_tris.len()>=24&&pkt.grace_tris.len()%3==0);
  let ribbon_n=pkt.grace_tris.iter().filter(|v|v.uv[3]<0.5).count();
  let mote_n=pkt.grace_tris.iter().filter(|v|v.uv[3]>0.5).count();
  assert!(ribbon_n>=24&&mote_n>=6,"expected both ribbon ({ribbon_n}) and mote ({mote_n}) vertices");
  assert!(pkt.grace_tris.iter().all(|v|finite(v.pos)&&v.uv.iter().all(|x|x.is_finite())&&v.color.iter().all(|x|x.is_finite())));
  // Verify non_rule vertical ladder used amber tint (g < 0.65) while verified walk used gold (g > 0.70)
  assert!(pkt.grace_tris.iter().any(|v|v.uv[3]<0.5&&v.color[1]>0.70));
  assert!(pkt.grace_tris.iter().any(|v|v.uv[3]<0.5&&v.color[1]<0.65));
  assert!(st.route_arrow_count>0&&st.non_rule_arrow_count>0);
 }
 #[test]fn grace_particles_mode_emits_zero_ribbons_and_three_particle_layers(){
  let mut pkt=dx12_renderer::FramePacket::default();
  let mut st=Status::default();
  let spans=vec![GraceSpan{pins:vec![],points:vec![[0.,1.,0.],[4.,1.,0.],[8.,1.,4.],[12.,1.,4.]],u_offset:0.0,non_rule:false,smooth:true}];
  {let mut sink=DrawSink::Dx(&mut pkt);emit_grace_spans(&mut sink,&spans,0.75,GraceVariant::Particles,&mut st);}
  assert!(pkt.arrows.is_empty());
  assert_eq!(pkt.grace_tris.iter().filter(|v|v.uv[3]<0.5).count(),0,"grace_particles must emit 0 ribbon verts");
  assert!(pkt.grace_tris.iter().any(|v|(v.uv[3]-1.0).abs()<0.1),"expected spark layer (kind=1)");
  assert!(pkt.grace_tris.iter().any(|v|(v.uv[3]-2.0).abs()<0.1),"expected glint layer (kind=2)");
  assert!(pkt.grace_tris.iter().any(|v|(v.uv[3]-3.0).abs()<0.1),"expected flowing wisp layer (kind=3)");
  assert!(st.route_arrow_count>10);
 }
 #[test]fn summon_indicator_emits_tinted_grace_beacon_instead_of_red_diamond(){
  let mut c=control(vec![ann("approach-target:summon:dung-eater-mohg:0","fixed","current",true,Some("boss.35000800"),[2.,0.,4.])],Some("boss.35000800"));
  let plan=annotation_plan([0.;3],[0.;3],MAP,&c);
  assert_eq!(plan.active_ids,["approach-target:summon:dung-eater-mohg:0"]);
  assert!(plan.batches.is_empty(),"summon sign must not emit flat red diamond batches");
  assert_eq!(plan.summon_beacons.len(),1);
  let mut pkt=dx12_renderer::FramePacket::default();let mut st=Status::default();
  {let mut sink=DrawSink::Dx(&mut pkt);collectible_annotations(&mut sink,[0.;3],[0.;3],MAP,&c,&mut st);}
  assert!(pkt.flat_top_tris.is_empty(),"summon sign must not emit flat red triangles");
  assert!(pkt.grace_tris.len()>=6*(4+2+12),"summon sign must emit native Grace silk + cross-star + spark verts");
  assert!(pkt.grace_tris.iter().all(|v|v.color[2]>v.color[0]+0.25),"summon beacon must use cool-shifted Grace tint");
  c.annotations.push(ann("approach-target:summon:dung-eater-mohg:1","fixed","current",true,Some("boss.35000800"),[2.,0.55,4.]));
  let dedup=annotation_plan([0.;3],[0.;3],MAP,&c);
  assert_eq!(dedup.summon_beacons.len(),1,"duplicate vertical summon markers at same XZ must dedup to one Grace beacon");
 }
 #[test]fn starry_grace_mode_emits_zero_ribbons_and_scoutfly_nebula_spine_layers(){
  let mut pkt=dx12_renderer::FramePacket::default();
  let mut st=Status::default();
  let spans=vec![
   GraceSpan{pins:vec![],points:vec![[0.,1.,0.],[5.,1.,0.],[10.,1.,5.],[15.,1.,5.]],u_offset:0.0,non_rule:false,smooth:true},
   GraceSpan{pins:vec![],points:vec![[15.,1.,5.],[15.,9.,5.]],u_offset:20.0,non_rule:true,smooth:false},
  ];
  {let mut sink=DrawSink::Dx(&mut pkt);emit_grace_spans(&mut sink,&spans,0.75,GraceVariant::Starry,&mut st);}
  assert!(pkt.arrows.is_empty(),"starry_grace must not emit cyan arrow instances");
  assert_eq!(pkt.grace_tris.iter().filter(|v|v.uv[3]<3.5).count(),0,"starry_grace must emit 0 legacy ribbon/mote verts");
  assert!(pkt.grace_tris.iter().any(|v|(v.uv[3]-4.0).abs()<0.1),"expected Scoutfly comet-chevron layer (kind=4)");
  assert!(pkt.grace_tris.iter().any(|v|(v.uv[3]-5.0).abs()<0.1&&v.vel[3]>0.0),"expected Golden Nebula pinpoint stars (kind=5, rise>0)");
  assert!(pkt.grace_tris.iter().any(|v|(v.uv[3]-5.0).abs()<0.1&&v.vel[3]<0.0),"expected 4-point celestial cross-stars (kind=5, rise<0)");
  assert!(pkt.grace_tris.iter().any(|v|(v.uv[3]-6.0).abs()<0.1),"expected Vanilla Grace gossamer core spine (kind=6)");
  assert!(pkt.grace_tris.iter().all(|v|finite(v.pos)&&v.uv.iter().all(|x|x.is_finite())&&v.color.iter().all(|x|x.is_finite())&&v.vel.iter().all(|x|x.is_finite())));
  // Verify non_rule span uses amber tint (g < 0.66) while verified walk uses gold (g >= 0.66)
  assert!(pkt.grace_tris.iter().any(|v|v.color[1]>=0.70));
  assert!(pkt.grace_tris.iter().any(|v|v.color[1]<0.62));
  assert!(st.route_arrow_count>20&&st.non_rule_arrow_count>0);
 }
 #[test]fn grace_despiker_removes_navmesh_180_backtrack_spikes(){
  // Exact spike sequence captured in ticket 20261124-215442-b8979801 ([110]..[116])
  let spiky=vec![
   [12.37,52.99,-109.32],[12.73,52.79,-109.04],[12.95,52.79,-108.63],
   [13.19,52.70,-108.98],[12.99,52.60,-108.61],[13.28,52.41,-108.14],
   [13.56,52.23,-107.67],[14.14,51.87,-106.73],[15.27,51.62,-106.95],
  ];
  let smooth=smooth_grace_corners(&spiky);
  assert!(smooth.len()>=4);
  for w in smooth.windows(3){
   let a=normalize3(sub(w[1],w[0])).unwrap();
   let b=normalize3(sub(w[2],w[1])).unwrap();
   assert!(dot3(a,b)>0.70,"expected despiked smooth turn, got dot={}",dot3(a,b));
  }
 }
 #[test]
 fn new_styles_only_change_draw_packets() {
  let pts=vec![[0.,0.,0.],[2.,0.,0.],[2.,0.,3.],[2.,4.,3.],[6.,4.,3.]];
  let ladder=RouteAction{from:pts[2],to:pts[3],kind:"ladder".into(),non_rule:false};
  let mut c=control(vec![],Some("g"));
  c.targets[0].position=pts[4];
  c.route_style="grace_guidance".into();
  c.offline_route=Some(OfflineRoute{goal_id:"g".into(),map:MAP.into(),target:pts[4],points:pts.clone(),
    revision:42,search_ms:1.75,actions:vec![ladder]});
  let original=serde_json::to_value(&c.offline_route).unwrap();
  let mut reference=None;
  for (id,kind) in [("",0.),("grace_wind",9.),("moonwing",10.),("emberbloom",11.),
                    ("erdtree_leaf",17.),("spirit_hoof",18.),("storm_hawk",19.),
                    ("glint_spindle",23.),("spirit_jelly",24.),("magma_serpent",25.),
                    ("gleam_scarab",26.),("ghost_skiff",27.),("eclipse_halo",28.),
                    ("cloud_ray",35.),("mirror_rift",36.),("astral_river",37.),
                    ("future_unknown",0.)] {
   let mut wire=serde_json::to_value(&c).unwrap();
   wire["routeVisualStyle"]=serde_json::json!(if id.is_empty(){None}else{Some(id)});
   let decoded:Control=serde_json::from_value(wire).unwrap();
   assert!(decoded.valid()&&is_grace_style(&decoded));
   let mut pkt=dx12_renderer::FramePacket::default();
   let mut rt=Runtime::default();
   let mut st=Status{route_coordinate_map:MAP.into(),..Default::default()};
   draw_local_route(&mut DrawSink::Dx(&mut pkt),[1.9,0.,0.5],[1.9,0.,0.5],&decoded,&mut rt,&mut st);
   assert!(pkt.grace_tris.iter().any(|v|v.uv[3]==kind),"{id}");
   assert_eq!(st.route_points,pts);
   assert_eq!(serde_json::to_value(&decoded.offline_route).unwrap(),original);
   assert!(st.action_hint.contains("梯子"));
   let telemetry=(rt.local_index,rt.local_revision,st.route_state,st.route_target,st.action_hint);
   if let Some(prior)=&reference {assert_eq!(prior,&telemetry);}else{reference=Some(telemetry);}
  }
 }
 #[test]fn draw_local_route_switches_cleanly_between_cyan_and_grace(){
  let route=OfflineRoute{goal_id:"g".into(),map:MAP.into(),target:[12.,0.,0.],points:vec![[0.,0.,0.],[6.,0.,0.],[12.,0.,0.]],revision:1,search_ms:1.0,actions:vec![]};
  let mut c_cyan=control(vec![],Some("g"));c_cyan.targets[0].position=[12.,0.,0.];c_cyan.offline_route=Some(route.clone());
  let mut c_grace=c_cyan.clone();c_grace.route_style="grace_guidance".into();
  let mut pkt_cyan=dx12_renderer::FramePacket::default();let mut r1=Runtime::default();let mut s1=Status{route_coordinate_map:MAP.into(),..Default::default()};
  {let mut sink=DrawSink::Dx(&mut pkt_cyan);draw_local_route(&mut sink,[0.,0.,0.],[0.,0.,0.],&c_cyan,&mut r1,&mut s1);}
  assert!(!pkt_cyan.arrows.is_empty()&&pkt_cyan.grace_tris.is_empty());
  let mut pkt_grace=dx12_renderer::FramePacket::default();let mut r2=Runtime::default();let mut s2=Status{route_coordinate_map:MAP.into(),..Default::default()};
  {let mut sink=DrawSink::Dx(&mut pkt_grace);draw_local_route(&mut sink,[0.,0.,0.],[0.,0.,0.],&c_grace,&mut r2,&mut s2);}
  assert!(pkt_grace.arrows.is_empty()&&!pkt_grace.grace_tris.is_empty());
  assert_eq!(s2.route_state,"following_local_route");
 }
 // ELDEN_MARKER_PLAN_IN=<scenes.json> ELDEN_MARKER_PLAN_OUT=<plan.json>: export what this build would submit (offline render input).
 #[test]fn export_marker_plan_for_offline_render(){
  let (Ok(input),Ok(output))=(std::env::var("ELDEN_MARKER_PLAN_IN"),std::env::var("ELDEN_MARKER_PLAN_OUT"))else{return;};
  #[derive(Deserialize)]#[serde(rename_all="camelCase")]struct Scene{name:String,block:[f32;3],reference:[f32;3],plan_map:String,goal:Option<String>,annotations:Vec<Annotation>}
  let scenes:Vec<Scene>=serde_json::from_slice(&std::fs::read(input).unwrap()).unwrap();let mut out=vec![];
  for s in scenes{
   let plan=annotation_plan(s.block,s.reference,&s.plan_map,&control(s.annotations,s.goal.as_deref()));
   let batches:Vec<_>=plan.batches.iter().map(|b|serde_json::json!({"color":rgba(b.color),"faces":faces(b),"lines":b.prims.iter().filter_map(|p|if let MarkPrim::Line(a,c)=p{Some([*a,*c])}else{None}).collect::<Vec<_>>()})).collect();
   out.push(serde_json::json!({"name":s.name,"ids":plan.ids,"activeIds":plan.active_ids,"activePin":plan.active_pin,"batches":batches}));
  }
  std::fs::write(output,serde_json::to_vec_pretty(&out).unwrap()).unwrap();
 }
}

#[cfg(test)]
mod startup_order_tests {
    use super::*;
    use std::cell::RefCell;
    use eldenring::util::system::SystemInitError;

    #[test]
    fn bootstrap_waits_for_system_init_before_any_singleton_or_dx12_install() {
        for expected_booted in [false, true] {
            let events: RefCell<Vec<&'static str>> = RefCell::new(Vec::new());
            let mut dx12_booted = None;
            let mut logs: Vec<String> = Vec::new();
            let res = bootstrap_engine_hooks(
                || {
                    events.borrow_mut().push("wait_system_init");
                    Ok::<(), SystemInitError>(())
                },
                || {
                    events.borrow_mut().push("check_world_booted");
                    expected_booted
                },
                |already_booted| {
                    events.borrow_mut().push("install_dx12");
                    dx12_booted = Some(already_booted);
                },
                || {
                    events.borrow_mut().push("wait_task_runner");
                    Ok::<u32, SystemInitError>(42)
                },
                |msg| logs.push(msg.to_string()),
            );
            assert_eq!(res, Some(42));
            assert_eq!(dx12_booted, Some(expected_booted));
            assert!(logs.is_empty(), "unexpected logs: {logs:?}");
            assert_eq!(
                *events.borrow(),
                vec!["wait_system_init", "check_world_booted", "install_dx12", "wait_task_runner"]
            );
        }
    }

    #[test]
    fn bootstrap_aborts_on_system_init_error_without_querying_singletons_or_dx12() {
        for err in [SystemInitError::Timeout, SystemInitError::InvalidRva] {
            let mut logs: Vec<String> = Vec::new();
            let err_dbg = format!("{err:?}");
            let res: Option<u32> = bootstrap_engine_hooks(
                || Err(err),
                || panic!("WorldChrMan::instance() must not be called when system init fails"),
                |_| panic!("dx12_renderer::install_async must not be called when system init fails"),
                || -> Result<u32, SystemInitError> {
                    panic!("CSTaskImp::wait_for_instance must not be called when system init fails")
                },
                |msg| logs.push(msg.to_string()),
            );
            assert_eq!(res, None);
            assert_eq!(logs, vec![format!("system init unavailable: {err_dbg}")]);
        }
    }

    #[test]
    fn bootstrap_logs_detailed_error_when_task_runner_unavailable() {
        let events: RefCell<Vec<&'static str>> = RefCell::new(Vec::new());
        let mut logs: Vec<String> = Vec::new();
        let res: Option<u32> = bootstrap_engine_hooks(
            || {
                events.borrow_mut().push("wait_system_init");
                Ok::<(), SystemInitError>(())
            },
            || {
                events.borrow_mut().push("check_world_booted");
                false
            },
            |_| {
                events.borrow_mut().push("install_dx12");
            },
            || {
                events.borrow_mut().push("wait_task_runner");
                Err(SystemInitError::InvalidRva)
            },
            |msg| logs.push(msg.to_string()),
        );
        assert_eq!(res, None);
        assert_eq!(
            *events.borrow(),
            vec!["wait_system_init", "check_world_booted", "install_dx12", "wait_task_runner"]
        );
        assert_eq!(logs, vec!["task runner unavailable: InvalidRva".to_string()]);
    }

    #[test]
    fn start_and_early_iat_respect_system_init_before_singleton_invariant() {
        let lib_src = include_str!("lib.rs");
        let start_idx = lib_src.find("fn start(root:PathBuf)").expect("fn start missing");
        let dllmain_idx = lib_src[start_idx..].find("pub unsafe extern \"system\" fn DllMain").expect("DllMain missing") + start_idx;
        let start_body = &lib_src[start_idx..dllmain_idx];
        let wait_pos = start_body.find("wait_for_system_init").expect("wait_for_system_init missing in start()");
        let world_pos = start_body.find("WorldChrMan::instance()").expect("WorldChrMan::instance() missing in start()");
        let dx12_pos = start_body.find("dx12_renderer::install_async").expect("install_async missing in start()");
        let task_pos = start_body.find("CSTaskImp::wait_for_instance").expect("wait_for_instance missing in start()");
        let hud_pos = start_body.find("hud_launcher::maybe_auto_launch_hud").expect("hud_launcher missing in start()");
        let pipe_pos = start_body.find("pipe_reader").expect("pipe_reader missing in start()");
        assert!(hud_pos < wait_pos, "HUD auto-launch must still start before waiting for system init");
        assert!(pipe_pos < wait_pos, "pipe_reader must still start before waiting for system init");
        assert!(wait_pos < world_pos, "wait_for_system_init MUST precede WorldChrMan::instance()");
        assert!(wait_pos < dx12_pos, "wait_for_system_init MUST precede dx12_renderer::install_async");
        assert!(dx12_pos < task_pos, "install_async should precede CSTaskImp::wait_for_instance");

        let dx12_src = include_str!("dx12_renderer.rs");
        let iat_idx = dx12_src.find("pub fn install_iat_early(").expect("install_iat_early missing");
        let next_fn = dx12_src[iat_idx + 1..].find("\nunsafe extern").expect("end of install_iat_early") + iat_idx + 1;
        let iat_body = &dx12_src[iat_idx..next_fn];
        assert!(!iat_body.contains("::instance"), "install_iat_early must never call ::instance()");
        assert!(!iat_body.contains("from_singleton"), "install_iat_early must never touch from_singleton");
        assert!(!iat_body.contains("FromStatic"), "install_iat_early must never touch FromStatic");
    }

    #[test]
    fn mount_jump_pose_glitch_falls_back_instead_of_blinking_trail() {
        let mut cached = None;
        let pos = [10.0, 20.0, 30.0];
        let good_mount = [10.0, 18.55, 30.0];
        assert_eq!(resolve_reference_pose(true, pos, good_mount, &mut cached), Some(good_mount));
        assert!(cached.is_some());
        // Sudden 1-frame stale mount_position (>5 m away) or NaN during jump must reuse cached offset.
        let jumped_pos = [10.5, 22.0, 30.5];
        let stale_mount = [0.0, 0.0, 0.0];
        let fb = resolve_reference_pose(true, jumped_pos, stale_mount, &mut cached).expect("fallback pose");
        assert!((fb[0] - 10.5).abs() < 1e-4 && (fb[1] - 20.55).abs() < 1e-4 && (fb[2] - 30.5).abs() < 1e-4);
        let nan_fb = resolve_reference_pose(true, jumped_pos, [f32::NAN, 0.0, 0.0], &mut cached).expect("nan fallback");
        assert!((nan_fb[1] - 20.55).abs() < 1e-4);
        // Unmounted returns player pos directly.
        assert_eq!(resolve_reference_pose(false, jumped_pos, stale_mount, &mut cached), Some(jumped_pos));
        // Non-finite player pos still rejects.
        assert_eq!(resolve_reference_pose(true, [f32::NAN, 0.0, 0.0], good_mount, &mut cached), None);
    }

    #[test]
    fn transient_non_dx_glitches_keep_last_dx12_packet_while_real_hides_clear() {
        assert!(!should_clear_dx12_on_non_dx_frame("invalid_reference_pose"));
        assert!(!should_clear_dx12_on_non_dx_frame("no_renderer"));
        assert!(!should_clear_dx12_on_non_dx_frame("invalid_draw_buffer"));
        for real_hide in ["disabled", "no_producer", "producer_stale", "no_world", "no_player", "invalid_player", "menu_or_loading", "combat_hidden"] {
            assert!(should_clear_dx12_on_non_dx_frame(real_hide), "{real_hide} must clear DX12 overlay immediately");
        }
    }
}
