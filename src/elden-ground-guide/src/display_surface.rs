//! Cosmetic clearance above a verified water mesh; never navigation coordinates.
#[path="rot_water_cells.rs"] mod rot;
pub fn walk_offset(enabled:bool,map:&str,p:[f32;3])->f32 {
    const BASE:f32=0.95;
    if !enabled||map!="m12_01_00_00"||p.iter().any(|v|!v.is_finite()){return BASE;}
    let lift=rot::SURFACE_Y-p[1];
    if lift<=0.||lift>1.5{return BASE;}
    let x=((p[0]-rot::ORIGIN[0])/rot::CELL).floor();
    let z=((p[2]-rot::ORIGIN[1])/rot::CELL).floor();
    if x<0.||z<0.||x>u16::MAX as f32||z>u16::MAX as f32{return BASE;}
    let (x,z)=(x as u16,z as u16);
    let first=rot::SPANS.partition_point(|s|s.0<z);
    if rot::SPANS[first..].iter().take_while(|s|s.0==z).any(|s|x>=s.1&&x<s.2){BASE+lift}else{BASE}
}
#[cfg(test)]mod tests{
 use super::*;
 #[test]fn water_clearance_is_bounded_and_does_not_shift_other_maps_or_layers(){
  let s=rot::SPANS[rot::SPANS.len()/2];let p=[rot::ORIGIN[0]+(s.1 as f32+0.5)*rot::CELL,rot::SURFACE_Y-0.6,rot::ORIGIN[1]+(s.0 as f32+0.5)*rot::CELL];
  assert!((walk_offset(true,"m12_01_00_00",p)-1.55).abs()<0.001);
  assert_eq!(walk_offset(false,"m12_01_00_00",p),0.95);
  assert_eq!(walk_offset(true,"m12_04_00_00",p),0.95);
  assert_eq!(walk_offset(true,"m12_01_00_00",[p[0],rot::SURFACE_Y+0.1,p[2]]),0.95);
  assert_eq!(walk_offset(true,"m12_01_00_00",[p[0],rot::SURFACE_Y-2.,p[2]]),0.95);
  assert_eq!(walk_offset(true,"m12_01_00_00",[10000.,p[1],p[2]]),0.95);
  assert_eq!(walk_offset(true,"m12_01_00_00",[f32::NAN,p[1],p[2]]),0.95);
 }
}
