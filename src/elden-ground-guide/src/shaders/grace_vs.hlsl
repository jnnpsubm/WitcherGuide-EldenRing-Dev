cbuffer FrameCB : register(b0) {
    row_major float4x4 viewProj;
    float4 camPosAndMode;
    float4 fadeParams;
    float4 depthParams;
    float4 depthDim;
    float4 animParams; // x = timeSec, y = intensity, z = 0, w = 0
};

struct VSIn {
    float3 pos   : POSITION;
    float4 uv    : TEXCOORD0; // ribbon: (uArcM, vCross[-1..1], endFade[0..1], 0) | particle: (cornerX, cornerY, seed, 1=spark / 2=glint / 3=flowing wisp)
    float4 color : COLOR0;    // ribbon: (r, g, b, baseAlpha) | particle: (r, g, b, radiusM)
    float4 vel   : TEXCOORD1; // ribbon: (tangentDir.xyz, halfWidthM) | particle: (tangentDir.xyz * travelM, riseM)
};

struct PSIn {
    float4 pos   : SV_POSITION;
    float4 color : COLOR0;
    float4 uv    : TEXCOORD0;
    float  viewZ : TEXCOORD1;
};

#include "route_art_vs.hlsli"

PSIn main(VSIn inp) {
    if (inp.uv.w > 8.5) return trailVertex(inp, animParams.x);
    PSIn o;
    float time = animParams.x;
    float3 wp = inp.pos;

    if (inp.uv.w < 0.5) {
        // Camera-facing multi-strand silky Guidance of Grace veil
        float endFade = saturate(inp.uv.z);
        float waveY = sin(inp.uv.x * 0.28 - time * 0.95) * 0.014
                    + sin(inp.uv.x * 0.62 - time * 1.45 + 0.9) * 0.006;
        wp.y += waveY * endFade;

        float3 d = inp.vel.xyz;
        float dLen = length(d);
        d = dLen > 1e-4 ? (d / dLen) : float3(0.0, 0.0, 1.0);

        float3 toCam = camPosAndMode.xyz - wp;
        float dist = max(length(toCam), 0.001);
        float3 look = toCam / dist;

        // Singularity-free ribbon framing: stabilize cross(d, look) when looking straight down the path
        // and gracefully narrow/fade near-collinear segments so bowties/flips never occur.
        float align = abs(dot(d, look));
        float3 stabLook = normalize(look + float3(0.0, 0.035, 0.0));
        float3 side = cross(d, stabLook);
        float sLen = length(side);
        if (sLen < 1e-3) {
            float3 refUp = abs(d.y) > 0.96 ? float3(1.0, 0.0, 0.0) : float3(0.0, 1.0, 0.0);
            side = normalize(cross(d, refUp));
        } else {
            side /= sLen;
        }
        // Keep billboard normal pointing consistently in upper hemisphere when path is mostly horizontal
        // to prevent sudden 180-degree flips across camera-aligned bends.
        float horizRun = length(d.xz);
        if (horizRun > 0.35 && side.y < -0.05) {
            // Only flip if side is nearly vertical-down on a horizontal segment
            float3 alt = cross(float3(0.0, 1.0, 0.0), look);
            if (length(alt) > 1e-3) {
                side = normalize(lerp(side, normalize(alt), saturate((align - 0.72) / 0.25)));
            }
        }
        float grazeAtten = smoothstep(0.992, 0.80, align);
        float distBoost = 1.0 + saturate((dist - 14.0) / 55.0) * 0.32;
        wp += side * (inp.uv.y * inp.vel.w * distBoost * (0.45 + 0.55 * grazeAtten));

        float4 clipPos = mul(float4(wp, 1.0), viewProj);
        float distFade = lerp(1.0, fadeParams.z, saturate((dist - fadeParams.x) / max(fadeParams.y - fadeParams.x, 1.0)));

        o.pos = clipPos;
        o.color = float4(inp.color.rgb, inp.color.a * distFade * (0.25 + 0.75 * grazeAtten));
        o.uv = inp.uv;
        o.viewZ = clipPos.w;
        return o;
    } else if (inp.uv.w >= 6.5) {
        // Reverse-engineered native Site of Grace summon beacon (f000006101.fxr, ticket 20261130-154432-b92ea6b4):
        //   kind=7.0: Upright Site-of-Grace humanity sprite + s31261_a curling flame crown
        //   kind=8.0: Ground pool ring cast onto the summon sign floor
        float seed = inp.uv.z;
        float3 toCam = camPosAndMode.xyz - wp;
        float dist = max(length(toCam), 0.001);
        float3 look = toCam / dist;
        float distScale = 1.0 + saturate((dist - 10.0) / 42.0) * 0.45;
        float distFade = lerp(1.0, fadeParams.z, saturate((dist - fadeParams.x) / max(fadeParams.y - fadeParams.x, 1.0)));

        if (inp.uv.w >= 7.5) {
            // kind=8.0: Horizontal ground glow pool around summon sign
            float pulse = 0.88 + 0.12 * sin(time * 2.2 + seed);
            float r = inp.color.a * pulse * distScale;
            wp.x += inp.uv.x * r;
            wp.z += inp.uv.y * r;
            float4 clipPos = mul(float4(wp, 1.0), viewProj);
            o.pos = clipPos;
            o.color = float4(inp.color.rgb, distFade * 0.85);
            o.uv = inp.uv;
            o.viewZ = clipPos.w;
            return o;
        } else {
            // kind=7.0: Floating Site-of-Grace teardrop flame + dark humanity core
            float bob = sin(time * 2.1 + seed) * 0.014;
            wp.y += bob;
            float3 refUp = abs(look.y) > 0.96 ? float3(1.0, 0.0, 0.0) : float3(0.0, 1.0, 0.0);
            float3 right = normalize(cross(refUp, look));
            float3 camUp = cross(look, right);
            // Keep 82% world-vertical posture so close downward views preserve upright Grace silhouette
            float3 graceUp = normalize(lerp(float3(0.0, 1.0, 0.0), camUp, 0.18));

            float hNorm = saturate(inp.uv.y * 0.5 + 0.5);
            float sway = sin(time * 3.1 + hNorm * 2.6 + seed * 1.7) * 0.022 * hNorm * hNorm;
            float halfW = inp.color.a * 0.64 * distScale;
            float halfH = inp.color.a * 1.15 * distScale;
            wp += right * (inp.uv.x * halfW + sway) + graceUp * (inp.uv.y * halfH);

            float4 clipPos = mul(float4(wp, 1.0), viewProj);
            o.pos = clipPos;
            o.color = float4(inp.color.rgb, distFade);
            o.uv = inp.uv;
            o.viewZ = clipPos.w;
            return o;
        }
    } else if (inp.uv.w >= 3.5) {
        // Experimental "星辰导虫（实验）" (starry_grace, ticket 20261125-144512-a8e76490):
        //   kind=4: Directional Scoutfly comet-chevrons (curve-following + 9.4 m/s forward surge wave)
        //   kind=5: Golden Nebula pinpoint starfield (vel.w >= 0) & 4-point celestial cross-stars (vel.w < 0)
        //   kind=6: Native Grace gossamer silk core spine (tightly hugging centerline)
        float uArc = inp.uv.z;
        float kindBucket = floor(inp.uv.w + 0.3);
        float h1 = frac(sin(uArc * 12.9898 + kindBucket * 78.233) * 43758.5453);
        float h2 = frac(sin(uArc * 39.3467 + kindBucket * 11.135) * 24634.6345);

        // Global forward-traveling Scoutfly luminance surge (~9.4 m/s along world arc-length uArc)
        float surge = pow(0.5 + 0.5 * sin(uArc * 0.62 - time * 5.85), 2.4);
        float gust  = 0.5 + 0.5 * sin(uArc * 0.25 - time * 2.80 + 1.3);

        if (inp.uv.w >= 4.5 && inp.uv.w < 5.5) {
            // kind=5: Golden Nebula starfield & 4-point celestial cross-flares
            bool isCrossFlare = (inp.vel.w < 0.0);
            float speed = isCrossFlare ? (0.28 + 0.16 * h1) : (0.36 + 0.24 * h1);
            float phase = frac(time * speed + h2);
            float life = smoothstep(0.0, 0.16, phase) * smoothstep(1.0, 0.38, phase);

            float twinkle = isCrossFlare
                ? (0.50 + 0.50 * pow(0.5 + 0.5 * sin(time * 6.8 + h1 * 31.4), 2.0))
                : (0.38 + 0.62 * pow(0.5 + 0.5 * sin(time * 11.2 + h1 * 47.7 + h2 * 13.1), 2.2));
            float waveGlow = 0.66 + 0.56 * surge + 0.20 * gust;

            float orbitAng = time * 1.45 + h1 * 19.7 + phase * 2.6;
            float orbitAmp = isCrossFlare ? 0.020 : 0.030;
            wp += inp.vel.xyz * phase;
            wp.y += abs(inp.vel.w) * (phase * 0.62) + sin(orbitAng * 0.8) * 0.010;
            wp.x += sin(orbitAng) * orbitAmp * phase;
            wp.z += cos(orbitAng * 0.93 + 1.4) * orbitAmp * phase;

            float3 toCam = camPosAndMode.xyz - wp;
            float dist = max(length(toCam), 0.001);
            float3 look = toCam / dist;
            float3 refUp = abs(look.y) > 0.96 ? float3(1.0, 0.0, 0.0) : float3(0.0, 1.0, 0.0);
            float3 right = normalize(cross(refUp, look));
            float3 up = cross(look, right);

            float distScale = 1.0 + saturate((dist - 10.0) / 40.0) * 0.68;
            float pulseScale = (0.74 + 0.34 * sin(phase * 3.14159265)) * (0.88 + 0.26 * surge);
            float radius = inp.color.a * pulseScale * distScale;
            wp += (right * inp.uv.x + up * inp.uv.y) * radius;

            float4 clipPos = mul(float4(wp, 1.0), viewProj);
            float distFade = lerp(1.0, fadeParams.z, saturate((dist - fadeParams.x) / max(fadeParams.y - fadeParams.x, 1.0)));

            o.pos = clipPos;
            o.color = float4(inp.color.rgb, saturate(life * twinkle * waveGlow * distFade * (isCrossFlare ? 0.90 : 0.96)));
            o.uv = float4(inp.uv.xy, uArc, isCrossFlare ? 5.2 : 4.8);
            o.viewZ = clipPos.w;
            return o;
        } else {
            // kind=4 (Scoutfly directional comet-chevrons) & kind=6 (Vanilla Grace gossamer core filament)
            bool isCore = (inp.uv.w >= 5.5);
            float speed = isCore ? (0.56 + 0.22 * h1) : (0.78 + 0.34 * h1);
            float phase = frac(time * speed + h2);
            float life = smoothstep(0.0, 0.14, phase) * smoothstep(1.0, 0.30, phase);
            float shimmer = 0.78 + 0.22 * sin(time * 7.8 + h1 * 21.3);
            float waveBoost = isCore ? (0.70 + 0.38 * gust + 0.42 * surge) : (0.52 + 0.92 * surge + 0.22 * gust);

            float3 travel = inp.vel.xyz;
            float tLen = length(travel);
            float3 dir = tLen > 1e-4 ? (travel / tLen) : float3(0.0, 0.0, 1.0);
            float3 upRef = abs(dir.y) > 0.95 ? float3(1.0, 0.0, 0.0) : float3(0.0, 1.0, 0.0);
            float3 side3 = normalize(cross(dir, upRef));
            float3 binorm3 = cross(side3, dir);

            // Scoutfly helical weave that converges cleanly toward the forward trajectory
            float helixAng = uArc * 1.35 - time * 3.20 + h1 * 6.2831853 + phase * 2.4;
            float helixAmp = (isCore ? 0.012 : 0.042) * (1.0 - 0.45 * phase);
            wp += travel * phase;
            wp += side3 * (cos(helixAng) * helixAmp) + binorm3 * (sin(helixAng) * helixAmp * 0.65);
            wp.y += abs(inp.vel.w) * (phase * 0.46);

            float3 toCam = camPosAndMode.xyz - wp;
            float dist = max(length(toCam), 0.001);
            float3 look = toCam / dist;

            float3 projDir = dir - look * dot(dir, look);
            float sinAngle = length(projDir);
            float3 camRefUp = abs(look.y) > 0.96 ? float3(1.0, 0.0, 0.0) : float3(0.0, 1.0, 0.0);
            float3 axisLong = sinAngle > 0.04 ? (projDir / sinAngle) : normalize(cross(camRefUp, look));
            float3 axisWide = normalize(cross(look, axisLong));

            float distScale = 1.0 + saturate((dist - 11.0) / 44.0) * 0.58;
            float r = inp.color.a * distScale * (0.82 + 0.28 * surge);
            float stretch = smoothstep(0.04, 0.68, sinAngle);
            float halfLen = isCore
                ? (r * (2.55 + 8.60 * stretch))
                : (r * (2.15 + 7.10 * stretch * (0.85 + 0.32 * surge)));
            float halfWid = isCore ? (r * 0.60) : (r * 0.86);

            wp += axisLong * (inp.uv.x * halfLen) + axisWide * (inp.uv.y * halfWid);

            float4 clipPos = mul(float4(wp, 1.0), viewProj);
            float distFade = lerp(1.0, fadeParams.z, saturate((dist - fadeParams.x) / max(fadeParams.y - fadeParams.x, 1.0)));

            o.pos = clipPos;
            o.color = float4(inp.color.rgb, saturate(life * shimmer * waveBoost * distFade * (isCore ? 0.88 : 0.94)));
            o.uv = float4(inp.uv.xy, uArc, inp.uv.w);
            o.viewZ = clipPos.w;
            return o;
        }
    } else if (inp.uv.w >= 2.5) {
        // Pure-particle mode (kind=3): independent velocity-aligned tapered golden wind-wisp sprite.
        // Zero connected ribbon edges -> 100% immune to corner kinks, folds, and bowties!
        float seed = inp.uv.z;
        float speed = 0.44 + 0.22 * frac(seed * 1.618);
        float phase = frac(time * speed + seed * 0.381966);

        float life = smoothstep(0.0, 0.18, phase) * smoothstep(1.0, 0.40, phase);
        float shimmer = 0.72 + 0.28 * sin(time * 6.5 + seed * 17.3);

        float3 travel = inp.vel.xyz;
        float tLen = length(travel);
        float3 dir = tLen > 1e-4 ? (travel / tLen) : float3(0.0, 0.0, 1.0);

        float swayAngle = time * 1.6 + seed * 9.7 + phase * 3.1;
        wp += travel * phase;
        wp.y += inp.vel.w * (phase * 0.55) + sin(swayAngle) * 0.012;

        float3 toCam = camPosAndMode.xyz - wp;
        float dist = max(length(toCam), 0.001);
        float3 look = toCam / dist;

        // Project tangent onto screen plane for clean directional stretch; smoothly collapses
        // into a glowing orb when viewed head-on (sinAngle -> 0), never flipping!
        float3 projDir = dir - look * dot(dir, look);
        float sinAngle = length(projDir);
        float3 refUp = abs(look.y) > 0.96 ? float3(1.0, 0.0, 0.0) : float3(0.0, 1.0, 0.0);
        float3 axisLong = sinAngle > 0.05 ? (projDir / sinAngle) : normalize(cross(refUp, look));
        float3 axisWide = normalize(cross(look, axisLong));

        float distScale = 1.0 + saturate((dist - 12.0) / 45.0) * 0.55;
        float r = inp.color.a * distScale * (0.80 + 0.30 * sin(phase * 3.14159265));
        float halfLen = r * (1.85 + 6.40 * smoothstep(0.06, 0.72, sinAngle));
        float halfWid = r * 0.72;

        wp += axisLong * (inp.uv.x * halfLen) + axisWide * (inp.uv.y * halfWid);

        float4 clipPos = mul(float4(wp, 1.0), viewProj);
        float distFade = lerp(1.0, fadeParams.z, saturate((dist - fadeParams.x) / max(fadeParams.y - fadeParams.x, 1.0)));

        o.pos = clipPos;
        o.color = float4(inp.color.rgb, life * shimmer * distFade * 0.88);
        o.uv = float4(inp.uv.xy, phase, inp.uv.w);
        o.viewZ = clipPos.w;
        return o;
    } else {
        // Crisp golden Grace star-dust specks (kind=1) & 4-point horizontal anamorphic glints (kind=2)
        float seed = inp.uv.z;
        bool isSpark = (inp.uv.w < 1.5);
        float speed = isSpark ? (0.38 + 0.18 * frac(seed * 1.73)) : (0.24 + 0.12 * frac(seed * 2.17));
        float phase = frac(time * speed + seed * 0.6180339);

        float life = smoothstep(0.0, 0.14, phase) * smoothstep(1.0, 0.48, phase);
        float twinkle = isSpark
            ? (0.55 + 0.45 * sin(time * 9.5 + seed * 23.1))
            : (0.62 + 0.38 * sin(time * 5.2 + seed * 15.7));

        float swirlAmp = isSpark ? 0.035 : 0.045;
        float swirlAngle = time * (isSpark ? 2.0 : 1.3) + seed * 11.3 + phase * 3.4;
        wp += inp.vel.xyz * phase;
        wp.y += inp.vel.w * (phase * (0.60 + 0.40 * phase)) + sin(swirlAngle * 0.7) * 0.012;
        wp.x += sin(swirlAngle) * swirlAmp * phase;
        wp.z += cos(swirlAngle * 0.91 + 1.1) * swirlAmp * phase;

        float3 toCam = camPosAndMode.xyz - wp;
        float dist = max(length(toCam), 0.001);
        float3 look = toCam / dist;
        float3 refUp = abs(look.y) > 0.96 ? float3(1.0, 0.0, 0.0) : float3(0.0, 1.0, 0.0);
        float3 right = normalize(cross(refUp, look));
        float3 up = cross(look, right);

        float distScale = 1.0 + saturate((dist - 10.0) / 40.0) * 0.65;
        float pulseScale = 0.72 + 0.38 * sin(phase * 3.14159265);
        float radius = inp.color.a * pulseScale * distScale;
        wp += (right * inp.uv.x + up * inp.uv.y) * radius;

        float4 clipPos = mul(float4(wp, 1.0), viewProj);
        float distFade = lerp(1.0, fadeParams.z, saturate((dist - fadeParams.x) / max(fadeParams.y - fadeParams.x, 1.0)));

        o.pos = clipPos;
        o.color = float4(inp.color.rgb, life * twinkle * distFade * (isSpark ? 0.95 : 0.80));
        o.uv = float4(inp.uv.xy, phase, inp.uv.w);
        o.viewZ = clipPos.w;
        return o;
    }
}
