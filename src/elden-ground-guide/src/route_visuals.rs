//! Pure draw-list builder for the v45 trail styles. Inputs are already projected,
//! lifted display spans. No planner, game state, camera, or clock is consulted.
//! Degrees of freedom for animation live in route_art_*.hlsli.
use super::{
    GraceSpan, Status, add, dot3,
    dx12_renderer::{FramePacket, GraceVertex, MAX_GRACE_VERTS},
    emit_grace_mote, finite, length, lerp3, normalize3, sub,
};

#[derive(Clone, Copy, Debug, Eq, PartialEq)]
pub(super) enum Style {
    Wind,
    Moonwing,
    Emberbloom,
    ErdtreeLeaf,
    SpiritHoof,
    StormHawk,
    GlintSpindle,
    SpiritJelly,
    MagmaSerpent,
    GleamScarab,
    GhostSkiff,
    EclipseHalo,
    CloudRay,
    MirrorRift,
    StarRiver,
}

impl Style {
    pub(super) fn parse(id: &str) -> Option<Self> {
        match id {
            "grace_wind" => Some(Self::Wind),
            "moonwing" => Some(Self::Moonwing),
            "emberbloom" => Some(Self::Emberbloom),
            "erdtree_leaf" => Some(Self::ErdtreeLeaf),
            "spirit_hoof" => Some(Self::SpiritHoof),
            "storm_hawk" => Some(Self::StormHawk),
            "glint_spindle" => Some(Self::GlintSpindle),
            "spirit_jelly" => Some(Self::SpiritJelly),
            "magma_serpent" => Some(Self::MagmaSerpent),
            "gleam_scarab" => Some(Self::GleamScarab),
            "ghost_skiff" => Some(Self::GhostSkiff),
            "eclipse_halo" => Some(Self::EclipseHalo),
            "cloud_ray" => Some(Self::CloudRay),
            "mirror_rift" => Some(Self::MirrorRift),
            "astral_river" => Some(Self::StarRiver),
            _ => None,
        }
    }
    pub(super) fn id(self) -> &'static str {
        match self {
            Self::Wind => "grace_wind",
            Self::Moonwing => "moonwing",
            Self::Emberbloom => "emberbloom",
            Self::ErdtreeLeaf => "erdtree_leaf",
            Self::SpiritHoof => "spirit_hoof",
            Self::StormHawk => "storm_hawk",
            Self::GlintSpindle => "glint_spindle",
            Self::SpiritJelly => "spirit_jelly",
            Self::MagmaSerpent => "magma_serpent",
            Self::GleamScarab => "gleam_scarab",
            Self::GhostSkiff => "ghost_skiff",
            Self::EclipseHalo => "eclipse_halo",
            Self::CloudRay => "cloud_ray",
            Self::MirrorRift => "mirror_rift",
            Self::StarRiver => "astral_river",
        }
    }
}

// Kinds 0..8 remain reserved for the original styles and summon indicators.
// Vertex format is unchanged. The sign of color.a is never used for dispatch.
const WIND: f32 = 9.;
const MOON: f32 = 10.;
const EMBER: f32 = 11.;
const WING: f32 = 12.;
const BLOOM: f32 = 13.;
const PETAL: f32 = 14.;
const DUST: f32 = 15.;
const LEAF: f32 = 16.;
// Kinds 17..19 are ribbons, 20..22 are signed, forward-facing motifs.
const BOUGH: f32 = 17.;
const MIST: f32 = 18.;
const GALE: f32 = 19.;
const GOLD_LEAF: f32 = 20.;
const HOOF: f32 = 21.;
const HAWK: f32 = 22.;
// Kinds 23..28 pair each ribbon with its forward-facing motif at kind + 6.
const CRYSTAL: f32 = 23.;
const TIDE: f32 = 24.;
const MAGMA: f32 = 25.;
const GLEAM: f32 = 26.;
const GHOSTFLAME: f32 = 27.;
const ECLIPSE: f32 = 28.;
// 35..37 are ribbons. 38..40 encode a curved flight, not a straight billboard.
const CLOUD: f32 = 35.;
const MIRROR: f32 = 36.;
const ASTRAL: f32 = 37.;
const RAY: f32 = CLOUD + 3.;
const BUDGET: usize = MAX_GRACE_VERTS - 192 * 6; // leave headroom for later annotations
const AMBER: [f32; 3] = [1., 0.53, 0.10];

struct Palette {
    ribbon: f32,
    radius: f32,
    color: [f32; 3],
    accent: f32,
    pitch: f32,
    flight: Option<Flight>,
}

#[derive(Clone, Copy)]
struct Flight {
    radius: f32,
    travel: f32,
    lift: f32,
}

impl Style {
    fn palette(self, marked: bool) -> Palette {
        // Keep the existing orange convention on preview and non-rule spans.
        if marked {
            return Palette {
                ribbon: WIND,
                radius: 0.29,
                color: AMBER,
                accent: LEAF,
                pitch: 0.57,
                flight: None,
            };
        }
        let pair = |ribbon, radius, color, pitch, flight| Palette {
            ribbon,
            radius,
            color,
            accent: ribbon + if ribbon >= CLOUD { 3. } else { 6. },
            pitch,
            flight: Some(flight),
        };
        match self {
            Self::Wind => Palette {
                ribbon: WIND,
                radius: 0.35,
                color: [1., 0.78, 0.32],
                accent: LEAF,
                pitch: 0.53,
                flight: None,
            },
            Self::Moonwing => Palette {
                ribbon: MOON,
                radius: 0.25,
                color: [0.39, 0.83, 1.],
                accent: WING,
                pitch: 2.45,
                flight: None,
            },
            Self::Emberbloom => Palette {
                ribbon: EMBER,
                radius: 0.27,
                color: [1., 0.20, 0.13],
                accent: BLOOM,
                pitch: 3.35,
                flight: None,
            },
            Self::ErdtreeLeaf => Palette {
                ribbon: BOUGH,
                radius: 0.24,
                color: [1., 0.76, 0.18],
                accent: GOLD_LEAF,
                pitch: 1.65,
                flight: None,
            },
            Self::SpiritHoof => Palette {
                ribbon: MIST,
                radius: 0.29,
                color: [0.26, 1., 0.81],
                accent: HOOF,
                pitch: 1.12,
                flight: None,
            },
            Self::StormHawk => Palette {
                ribbon: GALE,
                radius: 0.29,
                color: [0.66, 0.70, 1.],
                accent: HAWK,
                pitch: 3.65,
                flight: None,
            },
            Self::CloudRay => pair(
                CLOUD,
                0.31,
                [0.48, 0.98, 0.91],
                3.36,
                Flight {
                    radius: 0.355,
                    travel: 1.14,
                    lift: 0.105,
                },
            ),
            Self::MirrorRift => pair(
                MIRROR,
                0.28,
                [0.82, 0.47, 1.],
                2.30,
                Flight {
                    radius: 0.295,
                    travel: 0.93,
                    lift: 0.025,
                },
            ),
            Self::StarRiver => pair(
                ASTRAL,
                0.37,
                [0.44, 0.61, 1.],
                3.65,
                Flight {
                    radius: 0.38,
                    travel: 1.46,
                    lift: 0.055,
                },
            ),
            Self::GlintSpindle => pair(
                CRYSTAL, 0.23, [0.20, 0.85, 1.], 2.20,
                Flight { radius: 0.275, travel: 0.88, lift: 0.045 },
            ),
            Self::SpiritJelly => pair(
                TIDE, 0.29, [0.84, 0.56, 1.], 2.85,
                Flight { radius: 0.33, travel: 0.72, lift: 0.125 },
            ),
            Self::MagmaSerpent => pair(
                MAGMA, 0.25, [1., 0.32, 0.065], 2.55,
                Flight { radius: 0.32, travel: 0.82, lift: 0.04 },
            ),
            Self::GleamScarab => pair(
                GLEAM, 0.255, [0.36, 0.98, 0.47], 2.65,
                Flight { radius: 0.29, travel: 0.80, lift: 0.095 },
            ),
            Self::GhostSkiff => pair(
                GHOSTFLAME, 0.30, [0.57, 0.81, 1.], 3.15,
                Flight { radius: 0.35, travel: 0.64, lift: 0.055 },
            ),
            Self::EclipseHalo => pair(
                ECLIPSE, 0.26, [1., 0.64, 0.19], 2.45,
                Flight { radius: 0.29, travel: 0.56, lift: 0.065 },
            ),
        }
    }
}

type V3 = [f32; 3];
#[derive(Clone, Copy)]
struct Knot {
    pos: V3,
    tangent: V3,
    u: f32,
    fade: f32,
    half_width: f32,
    pinned: bool,
}

// Work in the input's arc coordinates. In particular, rounding a corner must
// not move the phase of a flower ten metres further along the walk.
const WALK_REACH: f32 = 1.05;
const MAX_SETBACK: f32 = 0.16;
const CURVE_STEP: f32 = 0.105;
// Shape the rate of change of heading at a corner. k=0 is the old cubic.
// A positive k spreads peak curvature over the shoulders of a sharp turn.
// The normalizer fixes the derivative at the knot (-1/2) for every k.
const BEND_SHAPE: f32 = 0.66;

struct Bend {
    u: f32,
    turn: V3,
    radius: f32,
    shape: f32,
}

fn soften_walk(knots: &mut Vec<Knot>, spare: &mut usize) {
    if knots.len() < 3 || *spare == 0 {
        return;
    }
    let mut bends = Vec::<Bend>::new();
    let mut start = 0.;
    let mut first = 0;
    for (i, w) in knots.windows(3).enumerate() {
        let Some(a) = normalize3(sub(w[1].pos, w[0].pos)) else {
            continue;
        };
        let Some(b) = normalize3(sub(w[2].pos, w[1].pos)) else {
            continue;
        };
        let u = w[1].u;
        let cos = dot3(a, b);
        // Bracket near-vertical sections and deliberate switchbacks. A tiny
        // backtracking mesh seam, unlike a true return, is safe to soften.
        let short_leg = (w[2].u - u).min(u - w[0].u);
        let tight_return = cos < 0.2
            && short_leg < 0.25
            && ((i > 0
                && u - w[0].u < 0.25
                && normalize3(sub(w[0].pos, knots[i - 1].pos)).is_some_and(|d| dot3(d, b) < -0.8))
                || (i + 3 < knots.len()
                    && w[2].u - u < 0.25
                    && normalize3(sub(knots[i + 3].pos, w[2].pos))
                        .is_some_and(|d| dot3(d, a) < -0.8)));
        if w[1].pinned
            || a[1].abs() > 0.78
            || b[1].abs() > 0.78
            || (cos < -0.75 && short_leg > 0.14)
            || tight_return
        {
            for corner in &mut bends[first..] {
                corner.radius = corner.radius.min(u - corner.u);
            }
            first = bends.len();
            start = u;
        } else if cos < 0.9998 {
            let turn = sub(b, a);
            // A short seam has two opposing turns. Use the same support for
            // both so a 5 cm backstep doesn't leave an S-shaped kink.
            let severity = length(turn);
            let shape = if short_leg < 0.14 {
                0.
            } else {
                BEND_SHAPE * ((severity - 0.35) / 0.65).clamp(0., 1.)
            };
            let reach = if short_leg < 0.14 {
                0.54
            } else {
                WALK_REACH.min(0.155 * (6. - 2. * shape) / severity)
            };
            let radius = reach.min(u - start).min(knots.last().unwrap().u - u);
            bends.push(Bend {
                u,
                turn,
                radius,
                shape,
            });
        }
    }
    if bends.is_empty() {
        return;
    }

    // Sample only the neighbourhood of each turn more densely. Keep the
    // original arc stations, even if an individual edge is only a few cm.
    let mut out = Vec::with_capacity(knots.len() + (*spare).min(knots.len() * 2));
    out.push(knots[0]);
    let mut next = 0;
    let mut through = knots.last().unwrap().u;
    for pair in knots.windows(2) {
        let (a, b) = (pair[0], pair[1]);
        while next < bends.len() && bends[next].u + WALK_REACH < a.u {
            next += 1;
        }
        if a.u < through && next < bends.len() && bends[next].u - WALK_REACH < b.u {
            let tight = bends[next..]
                .iter()
                .take_while(|c| c.u <= b.u + 0.52)
                .any(|c| c.u >= a.u - 0.52 && dot3(c.turn, c.turn) > 0.60);
            let step = if tight { 0.035 } else { CURVE_STEP };
            let n = (((b.u - a.u) / step).ceil() as usize).max(1);
            if n - 1 > *spare {
                // Finish at an original station; leave the coarse tail intact.
                through = a.u;
                out.push(b);
                continue;
            }
            for j in 1..n {
                let f = j as f32 / n as f32;
                out.push(Knot {
                    pos: lerp3(a.pos, b.pos, f),
                    u: a.u + (b.u - a.u) * f,
                    pinned: false,
                    ..a
                });
            }
            *spare -= n - 1;
        }
        out.push(b);
    }
    // The offset cancels the tangent jump at the corner. Both the slope
    // and curvature vanish at the shoulders, including at a clipped reach.
    let mut lo = 1;
    for mut bend in bends {
        if bend.u >= through {
            break;
        }
        bend.radius = bend.radius.min(through - bend.u);
        if bend.radius < 0.001 {
            continue;
        }
        while lo < out.len() - 1 && out[lo].u < bend.u - WALK_REACH {
            lo += 1;
        }
        for k in &mut out[lo..] {
            let d = k.u - bend.u;
            if d >= bend.radius {
                break;
            }
            let q = (d.abs() / bend.radius).min(1.);
            let w = 1. - q;
            let offset = bend.radius * w * w * w * (1. + bend.shape * q) / (6. - 2. * bend.shape);
            // Before finish() computes the actual tangents, use this zeroed
            // slot for offset accumulation instead of another per-frame buffer.
            k.tangent = add(k.tangent, bend.turn.map(|x| x * offset));
        }
    }
    let last = out.len() - 1;
    for k in &mut out[1..last] {
        // Overlapping turns share one displacement budget. Both the original
        // and the emitted path are linear between these same arc stations.
        if k.pinned {
            continue;
        }
        let delta = k.tangent;
        let gain = (MAX_SETBACK / length(delta).max(MAX_SETBACK)).min(1.0);
        k.pos = add(k.pos, delta.map(|x| x * gain));
    }
    *knots = out;
}

struct Stroke {
    knots: Vec<Knot>,
    palette: Palette,
    marked: bool,
}
impl Stroke {
    fn new(span: &GraceSpan, style: Style, limit: usize) -> Option<Self> {
        if limit < 1 || !span.u_offset.is_finite() || span.points.len() < 2 {
            return None;
        }
        let palette = style.palette(span.non_rule);
        let mut knots = Vec::with_capacity((span.points.len() * 2).min(limit + 1));
        let mut at = span.points[0];
        let mut arc = 0.0;
        for (idx, &end) in span.points.iter().enumerate().skip(1) {
            let d = sub(end, at);
            let len = length(d);
            if !len.is_finite() || !finite(end) {
                return None;
            }
            if len < 0.001 {
                continue;
            }
            if knots.is_empty() {
                knots.push(Knot {
                    pos: at,
                    tangent: [0.; 3],
                    u: 0.,
                    fade: 0.,
                    half_width: palette.radius,
                    pinned: false,
                });
            }
            // Reserve the entire centerline before spending vertices on curves.
            let count = (len / 0.60).ceil() as usize;
            let pinned = span.pins.binary_search(&idx).is_ok();
            for k in 1..=count.min(limit + 1 - knots.len()) {
                let t = k as f32 / count as f32;
                knots.push(Knot {
                    pos: lerp3(at, end, t),
                    tangent: [0.; 3],
                    u: arc + len * t,
                    fade: 0.,
                    half_width: palette.radius,
                    pinned: k == count && pinned,
                });
            }
            if knots.len() == limit + 1 {
                break;
            }
            arc += len;
            at = end;
        }
        if knots.len() < 2 {
            return None;
        }
        Some(Self {
            knots,
            palette,
            marked: span.non_rule,
        })
    }

    fn finish(&mut self, span: &GraceSpan, spare: &mut usize) {
        let knots = &mut self.knots;
        let round = span.smooth && !span.non_rule;
        if round {
            soften_walk(knots, spare);
        }
        let total = knots.last().unwrap().u;
        let last = knots.len() - 1;
        for i in 0..=last {
            let here = knots[i];
            let prev = knots[i.saturating_sub(1)].pos;
            let next = knots[(i + 1).min(last)].pos;
            let a = normalize3(sub(here.pos, prev));
            let b = normalize3(sub(next, here.pos));
            let tangent = match (a, b) {
                (Some(a), Some(b)) => {
                    if round {
                        // Limit the inner edge to the local bend radius. The
                        // width ramp below keeps a small bend from pinching.
                        let bend = length(sub(a, b));
                        if bend > 0.015 {
                            let chord = length(sub(next, prev));
                            let radius = 0.5 * chord / bend;
                            knots[i].half_width = here.half_width.min((0.56 * radius).max(0.050));
                        }
                    }
                    normalize3(add(a, b)).unwrap_or(b)
                }
                _ => a.or(b).unwrap_or([0., 0., 1.]),
            };
            let tail = if total > 3.5 { 0.40 } else { 0. };
            let fade = ((here.u - tail) / (total * 0.30).clamp(0.01, 1.35)).clamp(0., 1.)
                * ((total - here.u) / (total * 0.30).clamp(0.01, 1.2)).clamp(0., 1.);
            knots[i].tangent = tangent;
            knots[i].fade = if last == 1 { 0.68 } else { fade };
            knots[i].u += span.u_offset;
        }
        if round {
            for i in 1..=last {
                knots[i].half_width = knots[i]
                    .half_width
                    .min(knots[i - 1].half_width + 0.55 * (knots[i].u - knots[i - 1].u));
            }
            for i in (0..last).rev() {
                knots[i].half_width = knots[i]
                    .half_width
                    .min(knots[i + 1].half_width + 0.55 * (knots[i + 1].u - knots[i].u));
            }
        }
    }

    fn trace(&self, pkt: &mut FramePacket, scale: f32, s: &mut Status) {
        let p = &self.palette;
        let vertex = |k: Knot, across: f32| GraceVertex {
            pos: k.pos,
            uv: [k.u, across, k.fade, p.ribbon],
            color: [p.color[0], p.color[1], p.color[2], 0.97],
            vel: [
                k.tangent[0],
                k.tangent[1],
                k.tangent[2],
                k.half_width * scale,
            ],
        };
        for edge in self.knots.windows(2) {
            if pkt.grace_tris.len() + 6 > BUDGET {
                break;
            }
            let a = vertex(edge[0], -1.);
            let b = vertex(edge[0], 1.);
            let c = vertex(edge[1], 1.);
            let d = vertex(edge[1], -1.);
            pkt.grace_tris.extend_from_slice(&[a, b, c, a, c, d]);
            s.triangles += 2;
            s.route_arrow_count += 1;
            if self.marked {
                s.non_rule_arrow_count += 1;
            }
        }
    }

    fn point(&self, u: f32, i: &mut usize) -> (V3, f32) {
        while *i + 2 < self.knots.len() && self.knots[*i + 1].u < u {
            *i += 1;
        }
        let (a, b) = (self.knots[*i], self.knots[*i + 1]);
        let t = ((u - a.u) / (b.u - a.u).max(0.0001)).clamp(0., 1.);
        (lerp3(a.pos, b.pos, t), a.fade + (b.fade - a.fade) * t)
    }

    // At a switchback even a short flight can point into the returning leg.
    // Follow the outgoing edge at an exact corner and stop at the last knot
    // inside both a 30-degree cone and a 5.5 cm tube around that edge.
    // Pitch exceeds travel, so these knot ranges never overlap within a layer.
    fn guided_chord(&self, u: f32, at: V3, i: usize, ahead: V3, j: usize) -> V3 {
        let i = if i < j && u >= self.knots[i + 1].u { i + 1 } else { i };
        let edge = sub(self.knots[i + 1].pos, self.knots[i].pos);
        let tangent = normalize3(edge).unwrap_or(self.knots[i].tangent);
        let mut chord = tangent.map(|v| v * 0.001);
        let mut last = 0.;
        for k in i + 1..=j + 1 {
            let end = if k > j { ahead } else { self.knots[k].pos };
            let d = sub(end, at);
            let forward = dot3(d, tangent);
            let lateral = sub(d, tangent.map(|v| v * forward));
            if forward <= last
                || forward * forward < 0.75 * dot3(d, d)
                || dot3(lateral, lateral) > 0.055 * 0.055
            {
                break;
            }
            last = forward;
            if forward >= 0.001 {
                chord = d;
            }
            if self.palette.ribbon >= CLOUD && k <= j && self.knots[k].pinned {
                break;
            }
        }
        chord
    }

    // Store a quadratic in local metres for the vertex shader:
    // p(t) = p0 + t * chord + 4t(1-t) * sag. Test the arc against the
    // displayed polyline, reducing its reach at pins, corners or reversals.
    fn curved_flight(&self, u: f32, origin: V3, i: usize, end: f32) -> (V3, V3) {
        const TOLERANCE: f32 = 0.026;
        let mut last = end;
        let mut j = i;
        let mut prev = origin;
        let mut dir = None;
        for k in i + 1..self.knots.len() {
            let at = self.knots[k];
            if at.u <= u {
                j = k;
                continue;
            }
            let leg = sub(at.pos, prev);
            if let Some(b) = normalize3(leg) {
                if dir.is_some_and(|a| dot3(a, b) < 0.20) {
                    last = last.min(self.knots[k - 1].u);
                    break;
                }
                dir = Some(b);
            }
            if at.pinned || at.u >= end {
                last = last.min(at.u);
                break;
            }
            prev = at.pos;
        }
        let first = j;
        for _ in 0..5 {
            let extent = last - u;
            if extent < 0.012 {
                break;
            }
            let mut cursor = first;
            let mid = self.point(u + 0.5 * extent, &mut cursor).0;
            let dest = self.point(last, &mut cursor).0;
            let travel = sub(dest, origin);
            let sag = sub(mid, lerp3(origin, dest, 0.5));
            let height = length(sag);
            let mut valid = length(travel) >= extent * 0.68;
            let (mut t0, mut p0, mut err0) = (0., origin, 0.);
            for k in first + 1..=cursor + 1 {
                let t = ((self.knots[k].u - u) / extent).clamp(0., 1.);
                let p = if k > cursor { dest } else { self.knots[k].pos };
                if t <= t0 {
                    continue;
                }
                let prediction = add(lerp3(origin, dest, t), sag.map(|v| v * (4. * t * (1. - t))));
                let err = length(sub(p, prediction));
                // Between samples the quadratic's additional bow is bounded
                // by |sag| * dt^2. Its tangent is linear on the same interval.
                let fwd = |a| dot3(sub(p, p0), add(travel, sag.map(|v| v * (4. - 8. * a))));
                if err.max(err0) + height * (t - t0) * (t - t0) > TOLERANCE
                    || fwd(t0) <= 0.
                    || fwd(t) <= 0.
                {
                    valid = false;
                    break;
                }
                (t0, p0, err0) = (t, p, err);
            }
            if valid {
                return (travel, sag);
            }
            last = u + extent * 0.70;
        }
        // Never drift onto the opposing leg of a tight switchback.
        let mut next = first;
        let stop = end.min(self.knots[(first + 1).min(self.knots.len() - 1)].u);
        let edge = sub(self.point(stop, &mut next).0, origin);
        let travel = if length(edge) >= 0.001 {
            edge
        } else {
            self.knots[first].tangent.map(|v| v * 0.001)
        };
        (travel, [0.; 3])
    }

    fn scatter(&self, pkt: &mut FramePacket, scale: f32, layer: u8, s: &mut Status) {
        let p = &self.palette;
        let flight = p.flight.filter(|_| layer == 0);
        let (kind, pitch, radius, travel, spread) = match layer {
            0 if p.accent == WING => (WING, p.pitch, 0.158, 1.12, 0.16),
            0 if p.accent == BLOOM => (BLOOM, p.pitch, 0.174, 0.0, 0.02),
            0 if p.accent == GOLD_LEAF => (GOLD_LEAF, p.pitch, 0.225, 0.78, 0.05),
            0 if p.accent == HOOF => (HOOF, p.pitch, 0.172, 0.24, 0.10),
            0 if p.accent == HAWK => (HAWK, p.pitch, 0.365, 1.30, 0.04),
            0 => match flight {
                Some(f) => (p.accent, p.pitch, f.radius, f.travel, 0.),
                None => (LEAF, p.pitch, 0.068, 1.32, 0.135),
            },
            1 if p.ribbon == EMBER => (PETAL, 0.41, 0.070, 0.85, 0.22),
            1 if p.ribbon == BOUGH => (DUST, 0.21, 0.044, 0.72, 0.16),
            1 if p.ribbon == MIST => (DUST, 0.38, 0.058, 0.44, 0.21),
            1 if p.ribbon == GALE => (LEAF, 0.55, 0.037, 1.48, 0.14),
            1 if p.ribbon == CRYSTAL => (LEAF, 0.63, 0.033, 1.02, 0.10),
            1 if p.ribbon == CLOUD => (DUST, 0.37, 0.041, 0.48, 0.20),
            1 if p.ribbon == MIRROR => (LEAF, 0.56, 0.029, 0.64, 0.12),
            1 if p.ribbon == ASTRAL => (DUST, 0.245, 0.047, 0.42, 0.20),
            1 if p.flight.is_some() => (DUST, 0.43, 0.043, 0.52, 0.16),
            1 => (DUST, 0.175, 0.052, 0.87, 0.22),
            _ if p.ribbon == BOUGH => (GOLD_LEAF, 2.71, 0.105, 0.95, 0.22),
            _ if p.ribbon == EMBER => (DUST, 0.19, 0.046, 0.62, 0.15),
            _ => return,
        };
        let start = self.knots[0].u;
        let end = self.knots.last().unwrap().u;
        let first = (start / pitch).ceil();
        let mut i = 0;
        let mut j = 0;
        // The lattice is anchored to route distance, not to the moving player.
        // Explicit iteration bound also covers malformed very large offsets.
        for n in 0..BUDGET / 6 {
            if pkt.grace_tris.len() + 6 > BUDGET {
                break;
            }
            let u = (first + n as f32) * pitch;
            if u > end {
                break;
            }
            let (at, fade) = self.point(u, &mut i);
            if fade < 0.10 {
                continue;
            }
            let seed = (first as i64).wrapping_add(n as i64) as u32;
            let h = hash01(seed ^ (layer as u32).wrapping_mul(0x9e3779b9));
            let h2 = hash01(seed ^ 0x7f4a7c15);
            let ahead_u = (u + travel).min(end);
            let ahead = self.point(ahead_u, &mut j).0;
            let chord = sub(ahead, at);
            // A billboard flies along its chord. Shorten it on a bend so
            // drifting motes stay with the curve instead of cutting across it.
            let mut payload = p.color;
            let chord = if kind >= RAY {
                let (travel, sag) = self.curved_flight(u, at, i, ahead_u);
                payload = sag;
                travel
            } else if flight.is_some() || p.ribbon >= CLOUD {
                self.guided_chord(u, at, i, ahead, j)
            } else if ahead_u - u > 0.5 && j > i {
                let mut mid_i = i;
                let middle = self.point((u + ahead_u) * 0.5, &mut mid_i).0;
                let sag = length(sub(middle, lerp3(at, ahead, 0.5)));
                if sag > 0.055 {
                    let mut near_i = i;
                    sub(
                        self.point(u + (ahead_u - u) * (0.055 / sag).sqrt(), &mut near_i)
                            .0,
                        at,
                    )
                } else {
                    chord
                }
            } else {
                chord
            };
            // A short chord may point across a tight return. Preserve the local
            // forward sign and shorten the flight before projecting the motif.
            let chord = if kind >= GOLD_LEAF && flight.is_none() {
                let tangent = self.knots[i].tangent;
                let forward = dot3(chord, tangent);
                if forward < 0.001 {
                    tangent.map(|v| v * 0.001)
                } else {
                    chord
                }
            } else {
                chord
            };
            let side = normalize3([-chord[2], 0., chord[0]]).unwrap_or([1., 0., 0.]);
            let mut pos = add(at, side.map(|v| v * (h * 2. - 1.) * spread * scale));
            if let Some(f) = flight {
                pos[1] += f.lift * scale;
            } else if kind == HOOF {
                // Stable left/right gait even as the leading knots scroll away.
                let foot = if seed & 1 == 0 { -spread } else { spread };
                pos = add(at, side.map(|v| v * foot * scale));
            } else if kind == HAWK {
                pos[1] += 0.14 + 0.045 * h2;
            } else if kind == WING {
                pos[1] += 0.12 + 0.12 * h2;
            } else if kind != BLOOM {
                pos[1] += (h2 - 0.44) * spread * 1.35 * scale;
            }
            let vel = [chord[0], chord[1], chord[2], fade];
            let size = if flight.is_some() || kind == HOOF || kind == HAWK {
                radius
            } else {
                radius * (0.74 + 0.52 * h2)
            };
            emit_grace_mote(
                pkt,
                pos,
                u,
                size * scale,
                payload,
                kind,
                vel,
                s,
            );
        }
    }
}

fn hash01(mut x: u32) -> f32 {
    x ^= x >> 16;
    x = x.wrapping_mul(0x7feb352d);
    x ^= x >> 15;
    x = x.wrapping_mul(0x846ca68b);
    ((x ^ (x >> 16)) >> 8) as f32 / 16777216.0
}

pub(super) fn emit(
    pkt: &mut FramePacket,
    spans: &[GraceSpan],
    scale: f32,
    style: Style,
    s: &mut Status,
) {
    s.route_arrow_scale = scale;
    let size = (scale / 0.75).clamp(0.75, 1.45);
    let mut strokes = Vec::new();
    let mut remaining = BUDGET.saturating_sub(pkt.grace_tris.len()) / 6;
    for span in spans {
        if remaining == 0 {
            break;
        }
        if let Some(stroke) = Stroke::new(span, style, remaining) {
            remaining -= stroke.knots.len() - 1;
            strokes.push((stroke, span));
        }
    }
    // Leave room for the characteristic motifs even on a dense 200m walk.
    let mut spare = remaining.saturating_sub(remaining.min(600) / 2);
    for (stroke, span) in &mut strokes {
        stroke.finish(span, &mut spare);
        stroke.trace(pkt, size, s);
    }
    // A continuous guide has priority over motifs, and motifs over incidental dust.
    for layer in 0..3 {
        for (stroke, _) in &strokes {
            stroke.scatter(pkt, size, layer, s);
        }
    }
}

#[cfg(test)]
mod tests {
    use super::*;
    const ALL: [Style; 15] = [
        Style::Wind, Style::Moonwing, Style::Emberbloom,
        Style::ErdtreeLeaf, Style::SpiritHoof, Style::StormHawk,
        Style::GlintSpindle, Style::SpiritJelly, Style::MagmaSerpent,
        Style::GleamScarab, Style::GhostSkiff, Style::EclipseHalo,
        Style::CloudRay, Style::MirrorRift, Style::StarRiver,
    ];
    fn packet(style: Style, pts: Vec<V3>, marked: bool) -> FramePacket {
        let span = GraceSpan {
            pins: vec![],
            points: pts,
            u_offset: 0.,
            non_rule: marked,
            smooth: true,
        };
        let mut pkt = FramePacket::default();
        let mut status = Status::default();
        emit(&mut pkt, &[span], 0.75, style, &mut status);
        assert!(status.route_arrow_count > 0);
        assert_eq!(marked, status.non_rule_arrow_count > 0);
        assert!(pkt.arrows.is_empty());
        assert_eq!(pkt.grace_tris.len() % 6, 0);
        assert!(pkt.grace_tris.len() <= BUDGET);
        assert!(pkt.grace_tris.iter().all(|v| {
            finite(v.pos)
                && v.uv
                    .iter()
                    .chain(&v.vel)
                    .chain(&v.color)
                    .all(|x| x.is_finite())
        }));
        pkt
    }

    #[test]
    fn small_spans_ladders_marks_and_budget() {
        for art in ALL {
            let tiny = packet(art, vec![[1., 0., 0.], [1.08, 0., 0.]], false);
            assert!(tiny.grace_tris[0].uv[2] > 0.);
            let ladder = packet(art, vec![[0.; 3], [0., 9., 0.], [0., 9., 2.]], false);
            assert!(
                ladder
                    .grace_tris
                    .iter()
                    .any(|v| v.uv[3] == art.palette(false).accent)
            );
            let marked = packet(art, vec![[0.; 3], [0., 0., 5.]], true);
            assert!(marked.grace_tris.iter().all(|v| v.color[..3] == AMBER));
            let long = packet(art, vec![[0.; 3], [0., 0., 280.]], false);
            assert!(long.grace_tris.iter().any(|v| v.pos[2] == 280.));
            packet(art, vec![[0.; 3], [0., 0., 20000.]], false);
        }
    }

    #[test]
    fn walk_turns_are_soft_bounded_and_keep_original_arc() {
        let pts = vec![
            [0.; 3],
            [0., 0., 1.4],
            [1.35, 0., 1.4],
            [1.40, 0., 1.42],
            [2., 0.15, 2.4],
        ];
        for art in ALL {
            let span = GraceSpan {
                points: pts.clone(),
                pins: vec![],
                u_offset: 10.,
                non_rule: false,
                smooth: true,
            };
            let mut original = Stroke::new(&span, art, 200).unwrap();
            let mut rounded = Stroke::new(&span, art, 200).unwrap();
            original.finish(&span, &mut 0);
            rounded.finish(&span, &mut 300);
            let mut idx = 0;
            let mut largest = 0.0_f32;
            for k in &rounded.knots {
                let expected = original.point(k.u, &mut idx).0;
                largest = largest.max(length(sub(k.pos, expected)));
            }
            assert!(largest > 0.08 && largest <= MAX_SETBACK + 0.00001);
            assert_eq!(rounded.knots[0].pos, pts[0]);
            assert_eq!(rounded.knots.last().unwrap().pos, *pts.last().unwrap());
            assert_eq!(
                rounded.knots.last().unwrap().u,
                original.knots.last().unwrap().u
            );
            for w in rounded.knots.windows(3) {
                let a = normalize3(sub(w[1].pos, w[0].pos)).unwrap();
                let b = normalize3(sub(w[2].pos, w[1].pos)).unwrap();
                assert!(dot3(a, b) > 0.96);
                assert!(w[0].u < w[1].u);
            }
            assert_eq!(span.points, pts);
        }
    }

    #[test]
    fn action_pins_dont_merge_with_ladders_or_fade_inside_a_walk() {
        let mut spans = vec![GraceSpan {
            points: vec![[0.; 3], [0., 3.78, 0.]],
            pins: vec![],
            u_offset: 0.,
            non_rule: false,
            smooth: false,
        }];
        let points = [
            [0., 3.95, 0.],
            [1., 3.95, 0.],
            [1., 3.95, 1.],
            [2., 3.95, 1.],
            [2., 3.95, 2.],
        ];
        for (i, p) in points.windows(2).enumerate() {
            for j in 0..2 {
                super::super::push_grace_walk_point(
                    &mut spans,
                    p[j],
                    (i + j) as f32,
                    false,
                    i == 1,
                );
            }
        }
        assert_eq!(spans.len(), 2);
        assert_eq!(spans[0].points.len(), 2);
        let walk = &spans[1];
        assert_eq!(walk.pins, [1, 2]);
        let mut s = Stroke::new(walk, Style::Emberbloom, 100).unwrap();
        s.finish(walk, &mut 100);
        for p in &points[1..3] {
            assert!(s.knots.iter().any(|k| k.pos == *p && k.fade > 0.35));
        }
        assert_eq!(s.knots.last().unwrap().u, 4.);
    }

    #[test]
    fn preserve_hard_spans_and_reserve_tail_before_refinement() {
        let shape = vec![[0.; 3], [0., 0., 1.], [1., 0., 1.], [1., 0., 2.]];
        for (smooth, marked, spare) in [(false, false, 200), (true, true, 200), (true, false, 0)] {
            let span = GraceSpan {
                points: shape.clone(),
                pins: vec![],
                u_offset: 0.,
                non_rule: marked,
                smooth,
            };
            let mut s = Stroke::new(&span, Style::Wind, 100).unwrap();
            let before: Vec<_> = s.knots.iter().map(|k| k.pos).collect();
            let mut left = spare;
            s.finish(&span, &mut left);
            assert_eq!(before, s.knots.iter().map(|k| k.pos).collect::<Vec<_>>());
        }
        let spans = [
            GraceSpan {
                points: (0..1500)
                    .map(|i| [(i % 2) as f32 * 0.25, 0., i as f32 * 0.16])
                    .collect(),
                pins: vec![],
                u_offset: 0.,
                non_rule: false,
                smooth: true,
            },
            GraceSpan {
                points: vec![[2., 2., 3.], [2., 4., 3.]],
                pins: vec![],
                u_offset: 241.,
                non_rule: false,
                smooth: false,
            },
        ];
        let mut pkt = FramePacket::default();
        emit(
            &mut pkt,
            &spans,
            0.75,
            Style::Moonwing,
            &mut Status::default(),
        );
        assert!(pkt.grace_tris.len() <= BUDGET);
        assert!(
            pkt.grace_tris
                .iter()
                .any(|v| v.pos == [2., 4., 3.] && v.uv[3] == MOON)
        );
    }

    #[test]
    fn centerline_preserves_every_turn_and_separates_spans() {
        let points = vec![[0.; 3], [0., 0., 1.], [0.2, 0., 1.], [0.2, 0., 0.]];
        let spans = [
            GraceSpan {
                pins: vec![],
                points: points.clone(),
                u_offset: 1.,
                non_rule: false,
                smooth: true,
            },
            GraceSpan {
                pins: vec![],
                points: vec![[3., 4., 5.], [4., 4., 5.]],
                u_offset: 22.,
                non_rule: false,
                smooth: false,
            },
        ];
        let mut p = FramePacket::default();
        emit(
            &mut p,
            &spans,
            0.75,
            Style::Moonwing,
            &mut Status::default(),
        );
        let is_line = |v: &GraceVertex| v.uv[3] == MOON;
        for pos in points {
            assert!(p.grace_tris.iter().any(|v| is_line(v) && v.pos == pos));
        }
        for q in p.grace_tris.chunks_exact(6).filter(|q| is_line(&q[0])) {
            assert!(length(sub(q[0].pos, q[2].pos)) < 0.61);
        }
    }

    #[test]
    fn emblems_face_travel_in_both_directions_and_up_ladders() {
        for art in ALL {
            assert_eq!(Style::parse(art.id()), Some(art));
            if art.palette(false).accent < GOLD_LEAF {
                continue;
            }
            for dest in [
                [0.,0.,12.], [0.,0.,-12.], [0.,12.,0.], [0.,-12.,0.],
                [12.,0.,0.], [-12.,0.,0.],
            ] {
                let p = packet(art, vec![[0.;3],dest], false);
                let signs: Vec<_> = p.grace_tris.chunks_exact(6)
                    .map(|quad| quad[0])
                    .filter(|v| v.uv[3] == art.palette(false).accent)
                    .collect();
                assert!(signs.len() >= 2);
                for v in &signs {
                    let d = [v.vel[0],v.vel[1],v.vel[2]];
                    assert!(dot3(d,dest) > 0.);
                }
                if art == Style::SpiritHoof {
                    let side = if dest[0] == 0. { 0 } else { 2 };
                    assert!(signs.windows(2).all(|p| p[0].pos[side]*p[1].pos[side] < 0.));
                }
            }
        }
    }

    #[test]
    fn paired_motifs_stop_before_a_return_and_face_the_outgoing_leg() {
        for (index, art) in ALL.into_iter().skip(6).enumerate() {
            let p = art.palette(false);
            let flight = p.flight.unwrap();
            assert_eq!(p.ribbon, (if index < 6 { 23. } else { 29. }) + index as f32);
            assert_eq!(p.accent, (if index < 6 { 29. } else { 32. }) + index as f32);
            let motif = |points, u_offset| {
                let span = GraceSpan {
                    points,
                    pins: vec![],
                    u_offset,
                    non_rule: false,
                    smooth: false,
                };
                let mut pkt = FramePacket::default();
                emit(&mut pkt, &[span], 0.75, art, &mut Status::default());
                pkt.grace_tris.into_iter().find(|v| v.uv[3] == p.accent).unwrap()
            };
            // A full flight would put this motif on the reverse leg.
            let before = motif(vec![[0.; 3], [0., 0., 1.12], [0., 0., -0.5]], p.pitch - 1.);
            assert!((before.vel[2] - 0.12).abs() < 0.0001, "{art:?}");
            // Clipping the leading half metre should leave this marker on
            // exactly the same arc station, heading right at the corner.
            let corner = |z| motif(
                vec![[0., 0., z], [0., 0., 1.], [2., 0., 1.]],
                p.pitch - (1. - z),
            );
            let a = corner(0.);
            let b = corner(0.5);
            assert_eq!(a.uv[2], p.pitch);
            assert_eq!(a.uv, b.uv);
            assert_eq!(a.pos, b.pos);
            assert_eq!(a.color[3], flight.radius);
            for v in [a, b] {
                assert!((v.vel[0] - flight.travel).abs() < 0.0001, "{art:?}");
                assert_eq!(&v.vel[1..3], &[0., 0.]);
            }
        }
    }

    #[test]
    fn curved_marks_steer_with_the_line_and_both_layers_respect_pins() {
        for style in [Style::CloudRay, Style::MirrorRift, Style::StarRiver] {
            let span = GraceSpan {
                points: vec![[0.; 3], [0., 0., 1.2], [0., 0., 2.4], [2., 0., 2.4]],
                pins: vec![1],
                non_rule: false,
                smooth: true,
                u_offset: 0.,
            };
            let mut s = Stroke::new(&span, style, 100).unwrap();
            s.finish(&span, &mut 200);
            let mut i = 0;
            let at = s.point(1., &mut i).0;
            let mut j = i;
            let ahead = s.point(1.6, &mut j).0;
            let (travel, sag) = s.curved_flight(1., at, i, 1.6);
            let drift = s.guided_chord(1., at, i, ahead, j);
            assert!(length(sag) < 0.00001);
            for v in [travel, drift] {
                assert!(length(sub(add(at, v), span.points[1])) < 0.00001);
            }
            // Sample the VS position and derivative across a right angle.
            let u = 2.15;
            let origin = s.point(u, &mut i).0;
            let (v, bow) = s.curved_flight(u, origin, i, u + 0.5);
            assert!(length(bow) > 0.02);
            for step in 0..=80 {
                let t = step as f32 / 80.;
                let q = add(
                    add(origin, v.map(|x| x * t)),
                    bow.map(|x| x * 4. * t * (1. - t)),
                );
                let d = add(v, bow.map(|x| x * (4. - 8. * t)));
                let p = s.point(u + 0.5 * t, &mut i).0;
                let leg = sub(s.knots[i + 1].pos, s.knots[i].pos);
                assert!(length(sub(q, p)) <= 0.02601);
                assert!(dot3(d, leg) > 0.);
            }
            let start = add(v, bow.map(|x| x * 4.));
            let end = sub(v, bow.map(|x| x * 4.));
            assert!(start[2] > start[0] && end[0] > end[2]);
        }
    }

    #[test]
    fn sharp_turns_use_small_heading_steps_without_moving_the_route() {
        for degrees in [60_f32, 90., 112.] {
            let a = degrees.to_radians();
            let span = GraceSpan {
                points: vec![[0.; 3], [0., 0., 3.], [3. * a.sin(), 0., 3. + 3. * a.cos()]],
                pins: vec![],
                non_rule: false,
                smooth: true,
                u_offset: 0.,
            };
            let mut s = Stroke::new(&span, Style::Moonwing, 100).unwrap();
            s.finish(&span, &mut 500);
            let mut peak = 0_f32;
            for k in s.knots.windows(3) {
                let a = normalize3(sub(k[1].pos, k[0].pos)).unwrap();
                let b = normalize3(sub(k[2].pos, k[1].pos)).unwrap();
                peak = peak.max(dot3(a, b).clamp(-1., 1.).acos().to_degrees());
            }
            println!("turn={degrees} peak={peak:.3} knots={}", s.knots.len());
            assert!(peak < 9., "turn={degrees} peak={peak}");
            assert!(length(sub(s.knots.last().unwrap().pos, span.points[2])) < 0.00001);
        }
    }

    // Optional fixture for WARP previews. Never exports data during normal gameplay.
    #[test]
    fn export_study_if_requested() {
        let Some(dir) = std::env::var_os("ROUTE_ART_STUDY") else {
            return;
        };
        for art in ALL {
            let pts = (0..=96)
                .map(|i| {
                    let z = i as f32 * 0.32;
                    let x = 1.95 * (z * 0.47 - 0.8).sin() + 0.26 * (z * 0.91).cos();
                    [x, 0.45 + 0.12 * (z * 0.6).sin(), z]
                })
                .collect();
            let bends = vec![
                [-1.25, 0.5, 0.],
                [-1.25, 0.5, 3.8],
                [1.32, 0.5, 3.8],
                [1.32, 0.5, 6.3],
                [-1.03, 0.5, 7.65],
                [-1.03, 0.5, 9.],
                [1.21, 0.5, 9.],
                [1.21, 0.5, 14.],
            ];
            for (suffix, points) in [("", pts), ("-bend", bends)] {
                let p = packet(art, points, false);
                let mut out = Vec::new();
                for v in p.grace_tris {
                    for f in v.pos.into_iter().chain(v.uv).chain(v.color).chain(v.vel) {
                        out.extend_from_slice(&f.to_le_bytes());
                    }
                }
                std::fs::write(
                    std::path::Path::new(&dir).join(format!("{}{suffix}.bin", art.id())),
                    out,
                )
                .unwrap();
            }
        }
    }
}
