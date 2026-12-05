//! Bounded, incremental walking search. Every edge must be approved by the
//! caller's ground/support and corridor collision queries; no straight-line
//! fallback, jump, ladder, elevator, or teleport edges are invented.
use std::{cmp::Ordering,collections::{BinaryHeap,HashMap}};
pub type Point=[f32;3];
pub const CELL:f32=0.75;
pub const DEFAULT_ARROW_COUNT:usize=64; // 2026-10-15 perf: 251 arrows = 74 fps, 64 = 216 fps (PresentMon)
pub const MAX_ARROW_COUNT:usize=1024;
pub const ROUTE_PREVIEW:f32=200.;
pub const GROUND_ARROW_SPACING:f32=0.95;
pub const AIR_ARROW_SPACING:f32=0.8;
pub fn jump_hold_allowed(origin:Point,player:Point,age_seconds:f32)->bool{
 age_seconds<=3.0&&age_seconds>=0.&&origin.into_iter().chain(player).all(f32::is_finite)
 &&(origin[0]-player[0]).hypot(origin[2]-player[2])<=10.
 &&(-6.0..=5.0).contains(&(player[1]-origin[1]))
}
/// Display geometry for already registered/checked traversal links. This does
/// not create a spring, elevator or ladder edge in the navigation graph.
pub fn traversal_cue_path(kind:&str,a:Point,b:Point,spring_peak:Option<f32>)->Option<Vec<Point>>{
 if !a.into_iter().chain(b).all(f32::is_finite){return None;}
 match kind{
  "lift_a"|"lift_b"|"ladder"=>Some(vec![a,b]),
  "spring"=>{let peak=spring_peak.filter(|p|p.is_finite()&&*p>=a[1].max(b[1]))?;
   Some((0..=8).map(|i|{let t=i as f32/8.;let y=if t<=0.5{a[1]+(peak-a[1])*t*2.}else{peak+(b[1]-peak)*(t-0.5)*2.};[a[0]+(b[0]-a[0])*t,y,a[2]+(b[2]-a[2])*t]}).collect())},
  _=>air_points(kind,a,b)
 }
}
// Center plus an opposed support pair permits a narrow plank while rejecting
// empty space, isolated point contacts and one-sided corner contacts.
pub fn supported_footprint(h:[bool;5])->bool{h[0]&&((h[1]&&h[2])||(h[3]&&h[4]))}
pub fn distance(a:Point,b:Point)->f32{((a[0]-b[0]).powi(2)+(a[1]-b[1]).powi(2)+(a[2]-b[2]).powi(2)).sqrt()}
pub fn local_projection(path:&[Point],player:Point,previous:Option<usize>)->Option<(usize,Point,f32)>{
 let project=|lo:usize,hi:usize|path.windows(2).enumerate().filter(|(i,_)|*i>=lo&&*i<=hi).filter_map(|(i,p)|{
  let d=[p[1][0]-p[0][0],p[1][1]-p[0][1],p[1][2]-p[0][2]];let n=d.iter().map(|v|v*v).sum::<f32>();if n<0.0001{return None;}
  let t=((player[0]-p[0][0])*d[0]+(player[1]-p[0][1])*d[1]+(player[2]-p[0][2])*d[2])/n;let t=t.clamp(0.,1.);let q=[p[0][0]+t*d[0],p[0][1]+t*d[1],p[0][2]+t*d[2]];Some((i,q,distance(q,player)))
 }).min_by(|a,b|a.2.total_cmp(&b.2));
 if let Some(i)=previous{if let Some(p)=project(i.saturating_sub(4),i+40){if p.2<5.{return Some(p);}}}
 project(0,usize::MAX)
}
pub fn project_path(path:&[Point],player:Point)->Option<(usize,Point,f32)>{
 project_path_actions(path,player,|_,_|false)
}
pub fn project_path_actions(path:&[Point],player:Point,action:impl Fn(Point,Point)->bool)->Option<(usize,Point,f32)>{
 path.windows(2).enumerate().filter_map(|(i,p)|{
  let d=[p[1][0]-p[0][0],p[1][1]-p[0][1],p[1][2]-p[0][2]];
  let len2=d.iter().map(|v|v*v).sum::<f32>();if len2<0.001{return None;}
  // Traversal actions have no walkable interpolated floor in midair.
  if d[1].abs()>0.7||action(p[0],p[1]){let q=if distance(p[0],player)<distance(p[1],player){p[0]}else{p[1]};return if (q[1]-player[1]).abs()<0.9{Some((i,q,distance(q,player)))}else{None};}
  let t=((player[0]-p[0][0])*d[0]+(player[1]-p[0][1])*d[1]+(player[2]-p[0][2])*d[2])/len2;
  let t=t.clamp(0.,1.);let q=[p[0][0]+d[0]*t,p[0][1]+d[1]*t,p[0][2]+d[2]*t];
  if (q[1]-player[1]).abs()>0.9{return None;}Some((i,q,distance(q,player)))
 }).min_by(|a,b|a.2.total_cmp(&b.2))
}
/// Conservative unmounted movement candidates, not an assertion of open space.
pub fn air_points(kind:&str,a:Point,b:Point)->Option<Vec<Point>>{
 let h=(b[0]-a[0]).hypot(b[2]-a[2]);let dy=b[1]-a[1];
 if !a.into_iter().chain(b).all(f32::is_finite){return None;}
 if kind=="step_jump"&&h>0.25&&h<=1.5&&(0.65..=1.2).contains(&dy){
  let peak=a[1]+1.5;return Some(vec![a,[a[0],peak,a[2]],[b[0],peak,b[2]],b]);
 }
 if kind=="drop_move"&&h>1.2&&h<=3.5&&(-15.5..=-2.).contains(&dy){
  // Step clear of the lip, then descend with horizontal motion. This is a
  // collision envelope candidate, not a promise of a precise game trajectory.
  let lip=(0.6/h).min(0.5);
  return Some((0..=16).map(|i|{let t=i as f32/16.;let fall=((t-lip)/(1.-lip)).max(0.);[a[0]+(b[0]-a[0])*t,a[1]+dy*fall*fall,a[2]+(b[2]-a[2])*t]}).collect());
 }
 if kind=="mount_jump"&&h>0.25&&h<=4.5&&(-2.0..=2.8).contains(&dy){
  let peak=a[1]+3.1;return Some((0..=12).map(|i|{let t=i as f32/12.;let y=if t<=0.45{a[1]+(peak-a[1])*(t/0.45)}else{peak+(b[1]-peak)*((t-0.45)/0.55)};[a[0]+(b[0]-a[0])*t,y,a[2]+(b[2]-a[2])*t]}).collect());
 }
 if kind=="jump"&&h>0.25&&h<=3.5&&(-2.0..=1.2).contains(&dy){
  Some((0..=10).map(|i|{let t=i as f32/10.;[a[0]+(b[0]-a[0])*t,a[1]+dy*t+4.*1.15*t*(1.-t),a[2]+(b[2]-a[2])*t]}).collect())
 }else if kind=="drop"&&h>0.25&&h<=1.2&&(-15.5..=-0.65).contains(&dy){Some(vec![a,[b[0],a[1],b[2]],b])}else{None}
}
pub fn reconnect_via_trail(path:&[Point],trail:&[Point],player:Point,mut edge:impl FnMut(Point,Point)->Option<Point>)->Option<Vec<Point>>{
 let mut result=vec![player];let mut prior=player;
 for p in trail.iter().rev().take(96){
  let d=distance(prior,*p);if d>2.5||(prior[1]-p[1]).abs()>0.65{return None;}
  if d>0.05{prior=edge(prior,*p)?;result.push(prior);}
  if let Some((i,q,d))=project_path(path,prior){if d<1.25{let q=edge(prior,q)?;result.push(q);result.extend_from_slice(&path[i+1..]);return Some(result);}}
 }
 None
}
pub fn arrow_samples(path:&[Point],count:usize)->Vec<(Point,Point)>{
 let mut result=vec![];let mut walked=0.;let mut mark=0.65;
 for p in path.windows(2){let d=[p[1][0]-p[0][0],p[1][1]-p[0][1],p[1][2]-p[0][2]];let len=distance(p[0],p[1]);let h=(d[0]*d[0]+d[2]*d[2]).sqrt();if len<0.01||h<0.01{continue;}
  while mark<=walked+len&&result.len()<count{let t=(mark-walked)/len;result.push(([p[0][0]+d[0]*t,p[0][1]+d[1]*t,p[0][2]+d[2]*t],[d[0]/h,0.,d[2]/h]));mark+=1.1;}
  walked+=len;if result.len()>=count{break;}
 }result
}
/// Continuous 3-D cues, including vertical falls. Display only after the
/// caller has approved the action; sampling never grants traversability.
pub fn air_arrow_samples(path:&[Point],count:usize)->Vec<(Point,Point)>{
 let mut result=vec![];
 for pair in path.windows(2){
  let len=distance(pair[0],pair[1]);if len<0.001{continue;}
  let d=[pair[1][0]-pair[0][0],pair[1][1]-pair[0][1],pair[1][2]-pair[0][2]];
  let n=(len/AIR_ARROW_SPACING).ceil().max(1.) as usize;
  for i in 0..=n {if result.len()>=count{return result;}if i==0&&!result.is_empty(){continue;}
   let t=i as f32/n as f32;result.push(([pair[0][0]+d[0]*t,pair[0][1]+d[1]*t,pair[0][2]+d[2]*t],d.map(|v|v/len)));
  }
 }result
}
pub fn near_air_arrow_samples(path:&[Point],player:Point,count:usize)->Vec<(Point,Point)>{
 let mut cues=vec![];
 for pair in path.windows(2){
  let len=distance(pair[0],pair[1]);if len<0.001{continue;}
  let d=[pair[1][0]-pair[0][0],pair[1][1]-pair[0][1],pair[1][2]-pair[0][2]].map(|v|v/len);
  let to=[player[0]-pair[0][0],player[1]-pair[0][1],player[2]-pair[0][2]];
  let along=to.iter().zip(d).map(|(a,b)|a*b).sum::<f32>();
  let perpendicular=to.iter().map(|v|v*v).sum::<f32>()-along*along;
  let radius2=ROUTE_PREVIEW*ROUTE_PREVIEW;if perpendicular>radius2{continue;}
  let reach=(radius2-perpendicular.max(0.)).sqrt();let lo=(along-reach).max(0.);let hi=(along+reach).min(len);if lo>=hi{continue;}
  let point=|t:f32|[pair[0][0]+d[0]*t,pair[0][1]+d[1]*t,pair[0][2]+d[2]*t];
  cues.extend(air_arrow_samples(&[point(lo),point(hi)],((2.*ROUTE_PREVIEW/AIR_ARROW_SPACING).ceil() as usize)+2));
 }
 cues.sort_by(|a,b|distance(a.0,player).total_cmp(&distance(b.0,player)));cues.truncate(count);cues
}
fn key(p:Point,cell:f32)->(i32,i32,i32){((p[0]/cell).round() as i32,(p[1]*4.).round() as i32,(p[2]/cell).round() as i32)}
#[derive(Clone,Debug,serde::Serialize)]pub struct Transition{pub from:Point,pub to:Point,pub kind:&'static str}
#[derive(Clone)]struct Node{p:Point,g:f32,parent:Option<usize>,via:Option<Point>}
#[derive(Clone,Copy)]struct Queue{f:f32,g:f32,id:usize}
impl PartialEq for Queue{fn eq(&self,b:&Self)->bool{self.id==b.id&&self.f==b.f}}
impl Eq for Queue{}
impl PartialOrd for Queue{fn partial_cmp(&self,b:&Self)->Option<Ordering>{Some(self.cmp(b))}}
impl Ord for Queue{fn cmp(&self,b:&Self)->Ordering{b.f.total_cmp(&self.f).then_with(||b.id.cmp(&self.id))}}
pub struct Search{
 pub start:Point,pub targets:Vec<Point>,pub path:Vec<Point>,pub reached:Option<usize>,pub exhausted:bool,
 pub expanded:usize,nodes:Vec<Node>,known:HashMap<(i32,i32,i32),usize>,open:BinaryHeap<Queue>,
 pub links:Vec<Transition>,pub max_drop:f32,pub max_rise:f32,pub cell:f32,
}
impl Search{
 pub fn new(start:Point,targets:Vec<Point>)->Self{Self::new_with_cell(start,targets,CELL)}
 pub fn new_with_cell(start:Point,targets:Vec<Point>,cell:f32)->Self{
  let cell=cell.clamp(0.25,CELL);
  let mut s=Self{start,targets,path:vec![],reached:None,exhausted:false,expanded:0,nodes:vec![Node{p:start,g:0.,parent:None,via:None}],known:HashMap::new(),open:BinaryHeap::new(),links:vec![],max_drop:0.65,max_rise:0.65,cell};
  s.known.insert(key(start,cell),0);s.open.push(Queue{f:s.heuristic(start),g:0.,id:0});s
 }
 fn heuristic(&self,p:Point)->f32{self.targets.iter().map(|t|distance(p,*t)).fold(f32::INFINITY,f32::min)}
 pub fn tick(&mut self,budget:usize,mut edge:impl FnMut(Point,Point)->Option<Point>){
  if self.exhausted||!self.path.is_empty(){return;}
  for _ in 0..budget{
   let Some(entry)=self.open.pop()else{self.exhausted=true;return;};
   let node=self.nodes[entry.id].clone();if entry.g>node.g+0.001{continue;}
    self.expanded+=1;if self.expanded>160000{self.exhausted=true;return;}
   for (i,t) in self.targets.iter().enumerate(){
    if distance(node.p,*t)<1.25&&(node.p[1]-t[1]).abs()<0.65{
     let Some(end)=edge(node.p,*t)else{continue;};
     // Reaching an adjacent support cell is enough for a pickup. Never connect
     // an unchecked final segment into the target asset itself. Check the
     // remaining corridor so a thin wall cannot count as arrival.
     self.reached=Some(i);let mut at=Some(entry.id);while let Some(id)=at{self.path.push(self.nodes[id].p);if let Some(via)=self.nodes[id].via{self.path.push(via);}at=self.nodes[id].parent;}self.path.reverse();if distance(*self.path.last().unwrap(),end)>0.02{self.path.push(end);}return;
    }
   }
   let k=key(node.p,self.cell);
   let jump=(3./self.cell).round() as i32;
   for (dx,dz) in [(jump,0),(-jump,0),(0,jump),(0,-jump),(jump,jump),(jump,-jump),(-jump,jump),(-jump,-jump),(1,0),(-1,0),(0,1),(0,-1),(1,1),(1,-1),(-1,1),(-1,-1)]{
    let candidate=[(k.0+dx) as f32*self.cell,node.p[1],(k.2+dz) as f32*self.cell];
    if distance(candidate,self.start)>1200.{continue;}
    let Some(p)=edge(node.p,candidate)else{continue;};
    if !p.iter().all(|n|n.is_finite())||p[1]-node.p[1]>self.max_rise||node.p[1]-p[1]>self.max_drop{continue;}
    let g=node.g+distance(node.p,p);let pk=key(p,self.cell);
    let id=if let Some(&id)=self.known.get(&pk){if self.nodes[id].g<=g+0.001{continue;}self.nodes[id]=Node{p,g,parent:Some(entry.id),via:None};id}
     else{let id=self.nodes.len();self.nodes.push(Node{p,g,parent:Some(entry.id),via:None});self.known.insert(pk,id);id};
    self.open.push(Queue{f:g+1.15*self.heuristic(p),g,id});
   }
   for link in self.links.clone(){
    if distance(node.p,link.from)>1.3||edge(node.p,link.from).is_none(){continue;}
    let p=link.to;let g=node.g+distance(node.p,link.from)+distance(link.from,p)+12.;let k=key(p,self.cell);
    let id=if let Some(&id)=self.known.get(&k){if self.nodes[id].g<=g+0.001{continue;}self.nodes[id]=Node{p,g,parent:Some(entry.id),via:Some(link.from)};id}else{let id=self.nodes.len();self.nodes.push(Node{p,g,parent:Some(entry.id),via:Some(link.from)});self.known.insert(k,id);id};
    self.open.push(Queue{f:g+1.15*self.heuristic(p),g,id});
   }
  }
 }
}

/// Hysteresis for live fallback routes: a freshly searched path replaces the
/// current one only when the current one is unusable (empty or obstructed), or
/// the new one ends at the same goal stance, or is clearly shorter (<80%).
/// Prevents waypoints from flipping between equivalent goal stances each search.
pub fn accept_replacement(old:&[Point],new:&[Point],obstructed:bool)->bool{
 if old.is_empty()||obstructed{return true;}
 if new.is_empty(){return false;}
 let len=|p:&[Point]|p.windows(2).map(|w|distance(w[0],w[1])).sum::<f32>();
 distance(*old.last().unwrap(),*new.last().unwrap())<1.0||len(new)<0.8*len(old)
}#[cfg(test)]mod tests{
 #[test]fn fallback_route_hysteresis_keeps_stable_goal(){
  let old=vec![[0.,0.,0.],[10.,0.,0.]];let other=vec![[0.,0.,0.],[0.,0.,9.5]];
  assert!(!accept_replacement(&old,&other,false));
  assert!(accept_replacement(&old,&other,true));
  assert!(accept_replacement(&[],&other,false));
  assert!(accept_replacement(&old,&vec![[0.,0.,0.],[5.,0.,0.],[10.2,0.,0.]],false));
  assert!(accept_replacement(&old,&vec![[0.,0.,0.],[0.,0.,5.]],false));
  assert!(!accept_replacement(&old,&[],false));
 }
 #[test]fn local_projection_survives_jump_and_respects_stacked_floors(){
  let path=vec![[0.,0.,0.],[10.,0.,0.],[10.,10.,0.],[0.,10.,0.]];
  let jump=local_projection(&path,[3.,1.8,0.],Some(0)).unwrap();assert_eq!(jump.0,0);
  let upper=local_projection(&path,[3.,10.,0.],None).unwrap();assert_eq!(upper.0,2);
  let lift=local_projection(&path,[10.,5.,0.],Some(1)).unwrap();assert_eq!(lift.0,1);assert!(lift.2<0.01);
 }
 #[test]fn close_step_jump_rises_before_crossing_without_raising_landing_limit(){
  let p=air_points("step_jump",[0.,0.,0.],[0.75,1.1,0.]).unwrap();assert_eq!(p[1],[0.,1.5,0.]);
  assert!(air_points("step_jump",[0.,0.,0.],[0.75,1.3,0.]).is_none());
  assert!(air_points("step_jump",[0.,0.,0.],[3.,1.1,0.]).is_none());
 }
 #[test]fn fine_search_can_resolve_narrow_offset_footholds(){
  let edge=|a:Point,b:Point|{let supported=(b[0].abs()<0.01&&b[2].abs()<0.01)||((b[0]-0.25).abs()<0.01&&(0.0..=2.0).contains(&b[2]));if supported&&distance(a,b)<=0.4{Some(b)}else{None}};
  let mut coarse=Search::new([0.,0.,0.],vec![[0.25,0.,2.]]);coarse.tick(1000,edge);assert!(coarse.path.is_empty());
  let mut fine=Search::new_with_cell([0.,0.,0.],vec![[0.25,0.,2.]],0.25);fine.tick(1000,edge);assert!(!fine.path.is_empty());
 }
 #[test]fn short_jump_keeps_route_but_teleport_and_stale_hold_do_not(){
  assert!(jump_hold_allowed([0.,0.,0.],[3.,1.8,0.],1.2));
  assert!(jump_hold_allowed([0.,0.,0.],[4.,-4.,0.],2.5));
  assert!(!jump_hold_allowed([0.,0.,0.],[3.,1.8,0.],3.1));
  assert!(!jump_hold_allowed([0.,0.,0.],[12.,0.,0.],1.));
  assert!(!jump_hold_allowed([0.,0.,0.],[0.,-15.,0.],1.));
 }
 #[test]fn registered_vertical_links_have_dense_cues_in_both_directions(){
  for kind in ["lift_a","lift_b","ladder"]{for (a,b) in [([0.,0.,0.],[0.,80.,0.]),([0.,80.,0.],[0.,0.,0.])]{
   let path=traversal_cue_path(kind,a,b,None).unwrap();let cues=air_arrow_samples(&path,512);
   assert!(cues.len()>90);assert_eq!(cues.first().unwrap().0,a);assert_eq!(cues.last().unwrap().0,b);
   assert!(cues.iter().all(|(_,d)|d[1]*(b[1]-a[1])>0.));
  }}
 }
 #[test]fn spring_cues_follow_checked_peak_not_a_straight_line(){
  let path=traversal_cue_path("spring",[0.,0.,0.],[12.,20.,0.],Some(40.)).unwrap();
  let cues=air_arrow_samples(&path,512);assert!(cues.iter().any(|(p,d)|p[1]>35.&&d[1]>0.));assert!(cues.iter().any(|(p,d)|p[1]>25.&&d[1]<0.));
  assert!(traversal_cue_path("spring",[0.,0.,0.],[12.,20.,0.],None).is_none());
 }
 #[test]fn long_elevator_rider_keeps_nearby_arrows_instead_of_bottom_prefix(){
  let cues=near_air_arrow_samples(&[[0.,0.,0.],[0.,1000.,0.]],[0.,700.,0.],512);
  assert!(cues.len()>400&&cues.len()<=512);assert!(cues.iter().any(|(p,_)|p[1]>700.));assert!(cues.iter().any(|(p,_)|p[1]<700.));assert!(cues.iter().all(|(p,_)|distance(*p,[0.,700.,0.])<=ROUTE_PREVIEW+0.01));
 }
 #[test]fn narrow_plank_needs_center_and_opposed_contacts(){
  assert!(supported_footprint([true,false,false,true,true]));
  assert!(supported_footprint([true,true,true,false,false]));
  assert!(!supported_footprint([false,true,true,true,true]));
  assert!(!supported_footprint([true,true,false,true,false]));
  assert!(!supported_footprint([true,false,false,false,false]));
 }
 #[test]fn continuous_air_cues_cover_vertical_drop_and_landing(){
  let path=air_points("drop",[0.,4.,0.],[0.8,0.,0.]).unwrap();
  let cues=air_arrow_samples(&path,120);assert!(cues.len()>5);
  assert_eq!(cues[0].0,path[0]);assert_eq!(cues.last().unwrap().0,*path.last().unwrap());
  assert!(cues.windows(2).all(|p|distance(p[0].0,p[1].0)<=AIR_ARROW_SPACING+0.001));
  assert!(cues.iter().any(|(p,d)|p[1]>1.&&p[1]<3.&&d[1]< -0.9));
  assert_eq!(air_arrow_samples(&path,3).len(),3);
 }
 #[test]fn lateral_descents_are_bounded_and_never_climb(){
  let a=[0.,0.,0.];let b=[2.8,-9.3,0.];let p=air_points("drop_move",a,b).unwrap();
  assert_eq!(p[0],a);assert_eq!(*p.last().unwrap(),b);
  assert!(p.windows(2).all(|w|w[1][1]<=w[0][1]));
  assert!(air_points("drop_move",b,a).is_none());
  assert!(air_points("drop_move",a,[2.8,-44.,0.]).is_none());
  assert!(air_points("drop_move",a,[4.,-9.,0.]).is_none());
  assert!(air_points("drop",a,b).is_none());
 }
 use super::*;
 #[test]fn ordinary_jumps_use_an_arc_and_reject_unbounded_leaps(){
  let p=air_points("jump",[0.,0.,0.],[2.5,0.5,0.]).unwrap();assert!(p.iter().any(|q|q[1]>1.2));assert_eq!(p.last(),Some(&[2.5,0.5,0.]));
  assert!(air_points("jump",[0.,0.,0.],[4.,0.,0.]).is_none());assert!(air_points("jump",[0.,0.,0.],[2.,3.,0.]).is_none());
 }
 #[test]fn mounted_jump_is_explicit_and_never_expands_the_on_foot_profile(){
  assert!(air_points("jump",[0.,0.,0.],[3.,2.7,0.]).is_none());
  let p=air_points("mount_jump",[0.,0.,0.],[3.,2.7,0.]).unwrap();assert_eq!(p.last(),Some(&[3.,2.7,0.]));assert!(p.iter().all(|p|p[1]<=3.11));
  assert!(air_points("mount_jump",[0.,0.,0.],[3.,4.,0.]).is_none());
 }
 #[test]fn drops_are_bounded_directed_and_do_not_add_jump_height(){
  let p=air_points("drop",[0.,0.,0.],[0.8,-15.3,0.]).unwrap();assert!(p.iter().all(|q|q[1]<=0.));
  assert!(air_points("drop",[0.,0.,0.],[0.8,-16.,0.]).is_none());assert!(air_points("drop",[0.8,-15.3,0.],[0.,0.,0.]).is_none());
 }
 #[test]fn flat_jump_gap_is_not_a_walkable_path_projection(){
  let p=[[0.,0.,0.],[3.,0.,0.]];let (_,q,d)=project_path_actions(&p,[1.5,0.,0.],|_,_|true).unwrap();assert!(q==p[0]||q==p[1]);assert!(d>1.4);
 }
 #[test]fn retraced_ground_can_rejoin_route_but_drop_cannot_be_reversed(){
  let path=vec![[0.,0.,0.],[3.,0.,0.],[6.,0.,0.]];
  let trail=vec![[0.,0.,0.],[0.,0.,1.],[0.,0.,2.],[0.,0.,3.]];
  let p=reconnect_via_trail(&path,&trail,[0.,0.,3.],|_,p|Some(p)).unwrap();assert_eq!(p.last(),path.last());
  assert!(reconnect_via_trail(&path,&[[0.,0.,0.],[0.,-3.,1.]],[0.,-3.,1.],|_,p|Some(p)).is_none());
  assert!(reconnect_via_trail(&path,&trail,[0.,0.,3.],|_,_|None).is_none());
 }
 #[test]fn long_corridor_routes_beyond_old_radius_and_draws_120_arrows(){
  let mut s=Search::new([0.,0.,0.],vec![[450.,0.,0.]]);
  for _ in 0..100{s.tick(20,|_,p|if p[0]>=0.&&p[0]<=451.&&p[2].abs()<0.1{Some(p)}else{None});if !s.path.is_empty(){break;}}
  assert!(!s.path.is_empty());assert_eq!(arrow_samples(&s.path,120).len(),120);
 }
 #[test]fn elevator_route_uses_registered_endpoints_instead_of_walking_up_shaft(){
  let a=[0.,0.,0.];let b=[0.,30.,0.];let mut s=Search::new(a,vec![b]);
  s.links.push(Transition{from:a,to:b,kind:"lift_a"});s.tick(10,|from,to|if distance(from,to)<0.1{Some(to)}else{None});
  assert_eq!(s.path.last(),Some(&b));assert!(project_path(&s.path,[0.,15.,0.]).is_none());
 }
 #[test]fn disconnected_distant_goal_never_yields_navigation_path(){
  let mut s=Search::new([0.,0.,0.],vec![[800.,0.,0.]]);
  s.tick(100,|a,p|if p[0]<=20.&&p[0]>=0.&&p[2].abs()<1.&&distance(a,p)<1.2{Some(p)}else{None});
  assert!(s.path.is_empty());assert_eq!(s.reached,None);
 }
 #[test]fn enclosed_start_does_not_invent_prefix(){
  let mut s=Search::new([0.,0.,0.],vec![[800.,0.,0.]]);s.tick(100,|_,_|None);assert!(s.path.is_empty());
 }
 #[test]fn detours_through_real_opening_in_wall(){
  let mut s=Search::new([0.,0.,0.],vec![[6.,0.,0.]]);
  for _ in 0..100{s.tick(20,|a,p|{if p[0]< -1.||p[0]>8.||p[2]< -5.||p[2]>5.{return None;}if (a[0]-3.)*(p[0]-3.)<=0.&&p[2].abs()<3.5{return None;}Some(p)});if !s.path.is_empty(){break;}}
  assert!(!s.path.is_empty());assert!(s.path.iter().any(|p|p[2].abs()>=3.5));
 }
 #[test]fn floors_do_not_connect_through_same_plan_position(){
  let mut s=Search::new([0.,10.,0.],vec![[3.,0.,0.]]);
  for _ in 0..30{s.tick(20,|_,p|if p[0].abs()<=4.&&p[2].abs()<=2.{Some(p)}else{None});}
  assert!(s.exhausted);assert!(s.path.is_empty());
 }
 #[test]fn supports_stairs_but_never_a_drop(){
  let mut s=Search::new([0.,0.,0.],vec![[6.,-3.,0.]]);
  for _ in 0..30{s.tick(20,|_,p|if p[0]>=0.&&p[0]<=7.&&p[2].abs()<1.{Some([p[0],-p[0]*0.5,p[2]])}else{None});if !s.path.is_empty(){break;}}
  assert!(!s.path.is_empty());assert!(s.path.windows(2).all(|p|(p[0][1]-p[1][1]).abs()<=0.65));
  let mut cliff=Search::new([0.,0.,0.],vec![[3.,-4.,0.]]);
  for _ in 0..20{cliff.tick(20,|_,p|if p[0].abs()<5.&&p[2].abs()<1.{Some([p[0],if p[0]>1.{-4.}else{0.},p[2]])}else{None});}
  assert!(cliff.exhausted);assert!(cliff.path.is_empty());
 }
 #[test]fn ten_arrows_follow_corner_and_stop_at_target(){
  let p=vec![[0.,0.,0.],[6.,0.,0.],[6.,0.,8.]];let arrows=arrow_samples(&p,10);assert_eq!(arrows.len(),10);
  assert!(arrows.iter().take(5).all(|a|a.1==[1.,0.,0.]));assert!(arrows.iter().skip(6).all(|a|a.1==[0.,0.,1.]));
  assert_eq!(arrow_samples(&[[0.,0.,0.],[2.,0.,0.]],10).len(),2);
 }
 #[test]fn path_join_uses_projection_and_rejects_other_floor(){
  let p=vec![[0.,0.,0.],[10.,0.,0.],[10.,0.,10.]];let (i,q,d)=project_path(&p,[6.5,0.,1.]).unwrap();assert_eq!(i,0);assert_eq!(q,[6.5,0.,0.]);assert_eq!(d,1.);
  assert!(project_path(&p,[6.5,5.,1.]).is_none());
 }
 #[test]fn verified_spring_link_crosses_height_barrier_but_never_creates_reverse_link(){
  let env=|_:Point,p:Point|if p[0].abs()<1.&&p[2].abs()<1.{Some([p[0],0.,p[2]])}else if (p[0]-6.).abs()<1.&&p[2].abs()<1.{Some([p[0],5.,p[2]])}else{None};
  let mut s=Search::new([0.,0.,0.],vec![[6.,5.,0.]]);s.links.push(Transition{from:[0.,0.,0.],to:[6.,5.,0.],kind:"spring"});for _ in 0..20{s.tick(20,env);if !s.path.is_empty(){break;}}assert!(!s.path.is_empty());
  let mut back=Search::new([6.,5.,0.],vec![[0.,0.,0.]]);back.links=s.links.clone();for _ in 0..20{back.tick(20,env);}assert!(back.path.is_empty());
 }
 #[test]fn short_drop_is_one_way_and_air_is_not_a_walking_projection(){
  let env=|_:Point,p:Point|if p[0].abs()<4.&&p[2].abs()<1.{Some([p[0],if p[0]>=1.5{-3.}else{0.},p[2]])}else{None};
  let mut s=Search::new([0.,0.,0.],vec![[3.,-3.,0.]]);s.max_drop=4.;for _ in 0..20{s.tick(20,env);if !s.path.is_empty(){break;}}assert!(!s.path.is_empty());
  let mut up=Search::new([3.,-3.,0.],vec![[0.,0.,0.]]);up.max_drop=4.;for _ in 0..20{up.tick(20,env);}assert!(up.path.is_empty());
  assert!(project_path(&[[0.,0.,0.],[6.,20.,0.]],[3.,10.,0.]).is_none());
 }
 #[test]fn registered_ladder_can_supply_both_directions_across_nonwalkable_height(){
  let a=[0.,0.,0.];let b=[0.75,12.,0.];
  let mut s=Search::new(b,vec![a]);s.links=vec![Transition{from:a,to:b,kind:"ladder"},Transition{from:b,to:a,kind:"ladder"}];
  for _ in 0..8{s.tick(10,|from,to|if distance(from,to)<0.1{Some(to)}else{None});if !s.path.is_empty(){break;}}
  assert_eq!(s.path.last(),Some(&a));
 }
}
