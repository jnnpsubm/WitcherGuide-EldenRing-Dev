cbuffer FrameCB : register(b0) {
    row_major float4x4 viewProj;
    float4 camPosAndMode;
    float4 fadeParams;
    float4 depthParams;
    float4 depthDim;
    float4 animParams; // x = timeSec, y = intensity, z = 0, w = 0
};

Texture2D<float> SceneDepth    : register(t0);
Texture2D<float> GraceSilkTex  : register(t1); // Native s26041_a (512x128) gossamer silk mask
Texture2D<float> GraceSparkTex : register(t2); // Native s10020_a (256x256) radial star spark
Texture2D<float> GraceGlintTex : register(t3); // Native s10091_a (128x128) 4-point horizontal lens glint
Texture2D<float> GraceFlameTex : register(t4); // Native f000006101 s31261_a (256x256 2x2) curling Site of Grace flame flipbook
SamplerState GraceWrapSamp     : register(s0); // Linear, Wrap U, Clamp V
SamplerState GraceClampSamp    : register(s1); // Linear, Clamp U, Clamp V

struct PSIn {
    float4 pos   : SV_POSITION;
    float4 color : COLOR0;
    float4 uv    : TEXCOORD0;
    float  viewZ : TEXCOORD1;
};

float3 srgbToLinear(float3 c) {
    return pow(saturate(c), 2.2);
}

float3 rec709ToRec2020(float3 c) {
    static const float3x3 m = {
        0.6274040, 0.3292820, 0.0433136,
        0.0690970, 0.9195400, 0.0113612,
        0.0163916, 0.0880132, 0.8955950
    };
    return mul(m, c);
}

float3 linearToPQ(float3 L) {
    // ST.2084 PQ OETF, L normalized so 1.0 == 10000 nits
    float3 y = max(L, 0.0);
    const float m1 = 0.1593017578125;
    const float m2 = 78.84375;
    const float c1 = 0.8359375;
    const float c2 = 18.8515625;
    const float c3 = 18.6875;
    float3 ym = pow(y, m1);
    return pow((c1 + c2 * ym) / (1.0 + c3 * ym), m2);
}

#include "route_art_ps.hlsli"

float4 main(PSIn inp) : SV_TARGET {
    float time = animParams.x;
    float3 rgb;
    float alpha;
    float hdrBoost;

    if (inp.uv.w > 8.5) {
        trailShade(inp, time, rgb, alpha, hdrBoost);
    } else if (inp.uv.w < 0.5) {
        // v7: 1:1 matched to native Elden Ring Guidance of Grace (ticket 20261124-214013-f2bdae8a):
        // - 4 fanned, separated straight silky wind-rays with airy transparent gaps between strands
        // - Ultra-elongated native s26041_a silk grain (30-55 m/tile) for brushed straight rays, zero lightning zig-zag
        // - Long glowing forward golden comet-crest + delicate feathery translucent amber wind veil
        float u = inp.uv.x;
        float v = inp.uv.y;
        float endFade = saturate(inp.uv.z);
        float edgeMask = smoothstep(1.0, 0.25, abs(v));

        // Ultra-elongated native s26041_a wind-silk veil (30-45 m per tile)
        float gWide = GraceSilkTex.Sample(GraceWrapSamp, float2(u * 0.022 - time * 0.070, 0.5 + v * 0.48));
        float gMid  = GraceSilkTex.Sample(GraceWrapSamp, float2(u * 0.032 - time * 0.100 + 0.41, 0.5 + (v - 0.04 * sin(u * 0.20 - time * 0.50)) * 0.72));

        // 4 fanned, cleanly separated silky parallel wind-rays across the wide veil
        float vMain  = v - 0.03 * sin(u * 0.18 - time * 0.55);
        float vUp1   = v - (0.24 + 0.05 * sin(u * 0.14 - time * 0.40 + 1.2));
        float vDn1   = v + (0.22 + 0.05 * cos(u * 0.16 - time * 0.48 + 2.5));
        float vOuter = v - (0.46 + 0.06 * sin(u * 0.12 - time * 0.35 + 3.9));

        // Modulate each ray organically with stretched native s26041_a silk grain
        float grain0 = 0.45 + 0.95 * GraceSilkTex.Sample(GraceWrapSamp, float2(u * 0.026 - time * 0.090 + 0.13, 0.5 + vMain  * 1.4));
        float grain1 = 0.25 + 1.05 * GraceSilkTex.Sample(GraceWrapSamp, float2(u * 0.024 - time * 0.080 + 0.52, 0.5 + vUp1   * 1.8));
        float grain2 = 0.25 + 1.05 * GraceSilkTex.Sample(GraceWrapSamp, float2(u * 0.028 - time * 0.100 + 0.79, 0.5 + vDn1   * 1.8));
        float grain3 = 0.18 + 0.95 * GraceSilkTex.Sample(GraceWrapSamp, float2(u * 0.020 - time * 0.060 + 0.27, 0.5 + vOuter * 1.6));

        float r0 = exp(-vMain  * vMain  * 220.0) * grain0;
        float r1 = exp(-vUp1   * vUp1   * 180.0) * grain1 * 0.62;
        float r2 = exp(-vDn1   * vDn1   * 160.0) * grain2 * 0.55;
        float r3 = exp(-vOuter * vOuter * 110.0) * grain3 * 0.34;

        // Long sleek forward-streaming comet crest (~14 m pitch, soft glowing gold-white needle + warm bloom)
        float p = frac(u * 0.072 - time * 0.20);
        float crestEnv = smoothstep(0.18, 0.80, p) * smoothstep(1.0, 0.80, p);
        float crest = pow(max(crestEnv, 0.0), 1.55);
        float crestCore = exp(-vMain * vMain * 115.0) * crest * 0.95;
        float crestHalo = exp(-vMain * vMain * 14.0) * crest * 0.34;

        // Ethereal feathery translucent golden wind haze (lets background breathe cleanly between rays)
        float windVeil = (gWide * 0.32 + gMid * 0.28) * exp(-v * v * 2.2) + exp(-v * v * 4.5) * 0.08;

        float rays = r0 * 0.72 + r1 + r2 + r3;
        float coverage = saturate(windVeil + rays * (0.52 + 0.55 * crest) + crestHalo + crestCore) * edgeMask;

        // Native FXR3 golden color ramp (or shifted spirit-cyan Grace ramp for Boss NPC summon beacons)
        bool isCoolTint = (inp.color.b > inp.color.r + 0.25);
        float3 deepGold = inp.color.rgb;
        float3 midGold  = isCoolTint
            ? lerp(inp.color.rgb, float3(0.55, 0.96, 1.00), 0.72)
            : lerp(inp.color.rgb, float3(1.00, 0.85, 0.44), 0.82);
        float3 coreGold = isCoolTint ? float3(0.88, 1.00, 1.00) : float3(1.00, 0.95, 0.78);

        float t1 = saturate(rays * 1.20 + windVeil * 1.40);
        float t2 = saturate(crestCore * 1.10 + r0 * (0.28 + 0.50 * crest) - 0.18);
        rgb = lerp(deepGold, midGold, t1);
        rgb = lerp(rgb, coreGold, t2);

        alpha = min(coverage, 0.94) * endFade * inp.color.a;
        hdrBoost = 0.92 + t2 * 1.15 + crestCore * 0.55;
    } else if (inp.uv.w >= 6.5) {
        // Reverse-engineered native Site of Grace summon beacon (f000006101.fxr, ticket 20261130-154432-b92ea6b4):
        //   kind=7.0: Dark humanity teardrop core + animated 2x2 s31261_a curling spirit-cyan flame crown
        //   kind=8.0: Soft breathing azure ground pool cast on summon sign floor
        float2 q = inp.uv.xy;
        float seed = inp.uv.z;
        if (inp.uv.w >= 7.5) {
            float r2 = dot(q, q);
            if (r2 > 1.0) {
                discard;
            }
            float spark = GraceSparkTex.Sample(GraceClampSamp, q * 0.5 + 0.5);
            float pool = (exp(-r2 * 4.2) * 0.62 + spark * 0.48) * smoothstep(1.0, 0.12, r2);
            if (pool < 0.012) {
                discard;
            }
            rgb = lerp(float3(0.03, 0.44, 0.90), float3(0.18, 0.84, 1.00), saturate(pool * 1.2));
            alpha = saturate(pool * 0.46) * inp.color.a;
            hdrBoost = 0.52 + pool * 0.24;
        } else {
            // Teardrop coordinate framing: widest around y=-0.20, tapering cleanly to curling tip at y=+0.92
            float yRel = clamp((q.y + 0.20) / 1.12, -0.35, 1.0);
            float taperW = lerp(0.56, 0.11, saturate(pow(max(yRel, 0.0), 0.82)))
                         * smoothstep(-0.96, -0.46, q.y)
                         * smoothstep(1.00, 0.52, q.y);
            float xNorm = q.x / max(taperW, 0.06);
            float env = exp(-xNorm * xNorm * 1.65) * smoothstep(-0.95, -0.48, q.y) * smoothstep(1.00, 0.36, q.y);
            if (env < 0.008) {
                discard;
            }

            // Sample animated 2x2 native s31261_a flipbook (frames 0..3) with smooth cross-fade
            float2 localUv = float2(saturate(q.x * 0.68 + 0.5), saturate(0.5 - q.y * 0.48));
            float fCycle = time * 4.6 + seed * 1.37;
            int idx0 = ((int)floor(fCycle)) & 3;
            int idx1 = (idx0 + 1) & 3;
            float fBlend = frac(fCycle);
            float2 cell0 = float2((idx0 & 1) * 0.5, (idx0 >> 1) * 0.5);
            float2 cell1 = float2((idx1 & 1) * 0.5, (idx1 >> 1) * 0.5);
            float2 innerUv = clamp(localUv, 0.03, 0.97) * 0.5;
            float fl0 = GraceFlameTex.Sample(GraceClampSamp, cell0 + innerUv);
            float fl1 = GraceFlameTex.Sample(GraceClampSamp, cell1 + innerUv);
            float flameTex = lerp(fl0, fl1, fBlend);

            // Upward-licking s26041_a gossamer flame wisps along the teardrop rim
            float wisp = GraceSilkTex.Sample(GraceWrapSamp, float2(q.y * 0.38 - time * 0.34 + seed * 0.21, 0.5 + xNorm * 0.32));
            float flameShell = saturate((0.46 + 0.88 * flameTex) * (0.62 + 0.58 * wisp) * env * 1.35);

            // Signature Elden Ring Site-of-Grace dark humanity sprite core (center at y=-0.16)
            float cy = (q.y + 0.16) / (q.y > -0.16 ? 0.40 : 0.24);
            float coreTaper = lerp(0.22, 0.06, saturate(max(cy, 0.0)));
            float cx = (q.x - sin(time * 2.7 + q.y * 3.0 + seed) * 0.015) / max(coreTaper, 0.04);
            float coreDist = sqrt(cx * cx + cy * cy);

            float darkCore = smoothstep(1.02, 0.42, coreDist) * smoothstep(0.42, -0.40, q.y);
            float irisRim  = exp(-pow((coreDist - 1.06) / 0.34, 2.0)) * smoothstep(0.62, -0.52, q.y);

            float totalAlpha = saturate(max(flameShell * 0.86 + irisRim * 0.52, darkCore * 0.92));
            if (totalAlpha < 0.010) {
                discard;
            }

            // Rich celestial spirit-cyan outer flame -> luminous ice-cyan iris -> deep abyssal humanity black-indigo core
            float3 outerCyan = float3(0.03, 0.48, 0.95);
            float3 midCyan   = float3(0.10, 0.82, 1.00);
            float3 irisCyan  = float3(0.58, 0.97, 1.00);
            float3 abyssCore = float3(0.008, 0.022, 0.052);

            float3 shellCol = lerp(outerCyan, midCyan, saturate(flameShell * 1.15));
            shellCol = lerp(shellCol, irisCyan, saturate(irisRim * 0.85));
            rgb = lerp(shellCol, abyssCore, saturate(darkCore * 0.96));
            alpha = totalAlpha * inp.color.a;
            // Keep HDR boost strictly <= 0.88 on flame/iris and ~0.12 on dark humanity core so PQ never clips cyan into white!
            hdrBoost = lerp(0.56 + irisRim * 0.30 + flameShell * 0.14, 0.10, darkCore);
        }
    } else if (inp.uv.w >= 3.5) {
        // Experimental "星辰导虫（实验）" (starry_grace, ticket 20261125-144512-a8e76490)
        float uArc = inp.uv.z;
        float kindBucket = floor(inp.uv.w + 0.3);
        float h1 = frac(sin(uArc * 12.9898 + kindBucket * 78.233) * 43758.5453);
        float surge = pow(0.5 + 0.5 * sin(uArc * 0.62 - time * 5.85), 2.4);
        bool nonRule = (inp.color.g < 0.66);

        if (inp.uv.w >= 5.5) {
            // kind=6: Vanilla Elden Ring Guidance of Grace gossamer silk spine
            float2 q = inp.uv.xy;
            float headX = (q.x - 0.36) / (q.x > 0.36 ? 0.64 : 1.36);
            float r2 = headX * headX + q.y * q.y * 1.45;
            if (r2 > 1.0) {
                discard;
            }
            float silk = GraceSilkTex.Sample(GraceWrapSamp, float2(uArc * 0.065 - q.x * 0.12 - time * 0.22 + h1, 0.5 + q.y * 0.45));
            float radial = smoothstep(1.0, 0.05, r2);
            float spine = exp(-q.y * q.y * 18.0) * smoothstep(-1.0, 0.45, q.x);
            float core = exp(-r2 * 16.0);
            float mask = saturate(((0.38 + 0.88 * silk) * spine * 0.78 + core * 0.75) * radial);
            if (mask < 0.012) {
                discard;
            }
            float3 coreGold = nonRule ? float3(1.00, 0.86, 0.58) : float3(1.00, 0.96, 0.80);
            float3 midGold  = nonRule ? float3(1.00, 0.64, 0.22) : lerp(inp.color.rgb, float3(1.00, 0.84, 0.38), 0.82);
            rgb = lerp(inp.color.rgb, midGold, saturate(mask * 1.30));
            rgb = lerp(rgb, coreGold, saturate(core * 0.85 + surge * spine * 0.35));
            alpha = mask * inp.color.a;
            hdrBoost = 1.06 + core * 1.20 + surge * 0.42;
        } else if (inp.uv.w >= 4.5) {
            // kind=4.8 (Nebula pinpoint star) & kind=5.2 (4-point celestial cross-star)
            float2 q = inp.uv.xy;
            float2 tuv = q * 0.5 + 0.5;
            bool isCross = (inp.uv.w > 5.0);
            float sparkTex = GraceSparkTex.Sample(GraceClampSamp, tuv);
            float glintTex = isCross ? GraceGlintTex.Sample(GraceClampSamp, tuv) : 0.0;
            float r2 = dot(q, q);

            // Subtle celestial starlight hue variance (warm Erdtree gold <-> champagne <-> pale starlight)
            float3 starTint = nonRule
                ? lerp(float3(1.00, 0.60, 0.18), float3(1.00, 0.84, 0.48), h1)
                : lerp(inp.color.rgb, float3(1.00, 0.94, 0.74), 0.35 + 0.55 * h1);
            float3 hotWhiteGold = nonRule ? float3(1.00, 0.90, 0.66) : float3(1.00, 0.98, 0.88);

            if (isCross) {
                float crossMask = saturate(pow(max(glintTex, 0.0), 0.72) * 1.35 + pow(max(sparkTex, 0.0), 1.30) * 0.75);
                if (crossMask < 0.015) {
                    discard;
                }
                float nucleus = exp(-r2 * 18.0);
                rgb = lerp(starTint, hotWhiteGold, saturate(crossMask * 0.75 + nucleus * 0.65));
                alpha = crossMask * inp.color.a;
                hdrBoost = 1.42 + crossMask * 1.30 + surge * 0.45;
            } else {
                float pinpoint = saturate(pow(max(sparkTex, 0.0), 1.55) * 1.45 + exp(-r2 * 24.0) * 0.85);
                if (pinpoint < 0.016) {
                    discard;
                }
                float hot = saturate(exp(-r2 * 14.0) + pow(max(sparkTex, 0.0), 1.05) * 0.65);
                rgb = lerp(starTint, hotWhiteGold, hot);
                alpha = pinpoint * inp.color.a;
                hdrBoost = 1.32 + hot * 1.25 + surge * 0.38;
            }
        } else {
            // kind=4: Monster Hunter Wilds Scoutfly directional comet-chevron
            // Sharp incandescent leading star-head at q.x = +0.56 + swept-back V-chevron golden silk wake!
            float2 q = inp.uv.xy;
            // Forward-pointing chevron coordinate: outer wings sweep backward as |q.y| grows
            float chevX = q.x + 0.36 * abs(q.y);
            float headDx = (q.x - 0.54) / (q.x > 0.54 ? 0.46 : 1.54);
            // Taper width narrower toward tail (-1.0) and wider near the chevron shoulders (+0.35)
            float widthEnv = lerp(0.42, 1.0, smoothstep(-1.0, 0.45, q.x));
            float normY = q.y / max(widthEnv, 0.20);
            float r2 = headDx * headDx + normY * normY * 1.15;
            if (r2 > 1.05 || chevX > 0.98) {
                discard;
            }

            float2 dHead = float2((q.x - 0.56) * 2.35, q.y * 1.45);
            float headStar = exp(-dot(dHead, dHead) * 5.8);
            float chevRidge = exp(-pow((chevX - 0.52) * 3.4, 2.0)) * exp(-q.y * q.y * 3.2) * 0.68;
            float silk = GraceSilkTex.Sample(GraceWrapSamp, float2(uArc * 0.085 - q.x * 0.18 - time * 0.32 + h1, 0.5 + normY * 0.52));
            float jetCore = exp(-normY * normY * 11.0) * smoothstep(-1.0, 0.56, q.x) * smoothstep(0.92, 0.42, q.x);
            float tailFade = smoothstep(-1.02, 0.35, q.x);
            float radial = smoothstep(1.05, 0.08, r2);

            float mask = saturate((headStar * 0.95 + chevRidge + jetCore * (0.48 + 0.72 * silk)) * radial * (0.38 + 0.62 * tailFade));
            if (mask < 0.014) {
                discard;
            }

            float3 trailGold = nonRule ? float3(0.98, 0.52, 0.14) : lerp(inp.color.rgb, float3(1.00, 0.80, 0.30), 0.75);
            float3 crestGold = nonRule ? float3(1.00, 0.76, 0.34) : float3(1.00, 0.90, 0.54);
            float3 noseStar  = nonRule ? float3(1.00, 0.92, 0.72) : float3(1.00, 0.98, 0.86);

            rgb = lerp(trailGold, crestGold, saturate(mask * 1.25 + chevRidge));
            rgb = lerp(rgb, noseStar, saturate(headStar * 0.95 + chevRidge * 0.45 + surge * 0.22));
            alpha = mask * inp.color.a;
            hdrBoost = 1.18 + headStar * 1.35 + chevRidge * 0.55 + surge * 0.50;
        }
    } else if (inp.uv.w >= 2.5) {
        // Pure-particle mode (kind=3): independent tapered golden comet-wisp sprite
        // Leading tip at uv.x = +0.35 glows pale champagne-gold; trailing tail feathers smoothly to uv.x = -1.0
        float2 q = inp.uv.xy;
        float headX = (q.x - 0.32) / (q.x > 0.32 ? 0.68 : 1.32);
        float r2 = headX * headX + q.y * q.y * 1.15;
        if (r2 > 1.0) {
            discard;
        }
        float2 tuv = float2(saturate(headX * 0.5 + 0.5), saturate(q.y * 0.5 + 0.5));
        float texMask = GraceSparkTex.Sample(GraceClampSamp, tuv);
        float radial = smoothstep(1.0, 0.08, r2);
        float core = exp(-r2 * 14.0);
        float tailFeather = smoothstep(-1.0, 0.30, q.x);
        float mask = saturate((pow(max(texMask, 0.0), 0.95) * 0.72 + core * 0.78) * radial * (0.45 + 0.55 * tailFeather));
        if (mask < 0.012) {
            discard;
        }
        float3 coreGold = float3(1.00, 0.94, 0.70);
        float3 midGold  = lerp(inp.color.rgb, float3(1.00, 0.82, 0.34), 0.78);
        rgb = lerp(inp.color.rgb, midGold, saturate(mask * 1.25));
        rgb = lerp(rgb, coreGold, saturate(core * 0.88));
        alpha = mask * inp.color.a;
        hdrBoost = 1.02 + core * 1.15;
    } else {
        // Native Elden Ring Grace particles:
        // kind=1 -> s10020_a crisp glowing golden pinpoint star-dust (tightened outer halo to eliminate gray fog)
        // kind=2 -> s10091_a 4-point horizontal anamorphic lens glint
        float2 tuv = inp.uv.xy * 0.5 + 0.5;
        bool isSpark = (inp.uv.w < 1.5);
        float mask = isSpark
            ? GraceSparkTex.Sample(GraceClampSamp, tuv)
            : GraceGlintTex.Sample(GraceClampSamp, tuv);
        if (mask < 0.015) {
            discard;
        }
        bool isCoolTint = (inp.color.b > inp.color.r + 0.25);
        float3 coreGold = isCoolTint ? float3(0.52, 0.95, 1.00) : float3(1.00, 0.95, 0.78);
        float m = max(mask, 0.0);
        if (isSpark) {
            float crisp = saturate(pow(m, 1.35) * 1.35);
            float hot = saturate(pow(m, 0.90));
            rgb = lerp(inp.color.rgb, coreGold, isCoolTint ? (hot * 0.65) : hot);
            alpha = crisp * inp.color.a;
            hdrBoost = isCoolTint ? (0.58 + hot * 0.28) : (1.15 + hot * 1.10);
        } else {
            float glint = saturate(pow(m, 0.75) * 1.30);
            rgb = lerp(inp.color.rgb, coreGold, isCoolTint ? saturate(glint * 0.55) : saturate(glint * 0.90 + 0.20));
            alpha = glint * inp.color.a;
            hdrBoost = isCoolTint ? (0.62 + glint * 0.26) : (1.25 + glint * 1.15);
        }
    }

    if (alpha < 0.004) {
        discard;
    }

    // Read-only Reverse-Z SceneDepth soft occlusion (ticket 20261130-120315-430ef96d:
    // make occluded route segments unmistakably distinct from unoccluded ones via cool ghost-blue
    // hue, dimmed luminance, reduced alpha, and arc-space dashed modulation while preserving body width)
    float occDim = 1.0;
    if (depthParams.w > 0.5) {
        float2 suv = inp.pos.xy / max(depthDim.zw, float2(1.0, 1.0));
        int2 maxPx = max(int2(depthDim.xy) - int2(1, 1), int2(0, 0));
        int2 px = clamp(int2(suv * depthDim.xy), int2(0, 0), maxPx);
        float sceneD = SceneDepth.Load(int3(px, 0));
        if (sceneD > 1e-6) {
            float n = depthParams.x;
            float f = depthParams.y;
            float sceneDist = (n * f) / max(sceneD * (f - n) + n, 1e-6);
            float fragDist = max(inp.viewZ, n);
            float biasMeters = max(0.15, fragDist * 0.012);
            float occ = saturate((fragDist - sceneDist - biasMeters) / 0.35);
            if (occ > 0.001) {
                if (depthParams.z <= 0.001) {
                    alpha *= (1.0 - occ);
                } else if (depthParams.z < 0.999) {
                    float bodyAlpha = pow(saturate(alpha), 0.72);
                    bool ribbon = inp.uv.w < 0.5 || trailIsRibbon(inp.uv.w);
                    float arcM = ribbon ? inp.uv.x : inp.uv.z;
                    bool hasArc = ribbon || (inp.uv.w >= 3.5 && inp.uv.w < 6.5) || inp.uv.w > 11.5;
                    float dash = hasArc ? (0.52 + 0.48 * smoothstep(-0.22, 0.22, sin(arcM * 5.2359877))) : 1.0;
                    alpha = lerp(alpha, bodyAlpha * depthParams.z * dash, occ);
                    bool isCool = (inp.color.b > inp.color.r + 0.25);
                    float3 occTint = isCool ? float3(0.32, 0.86, 0.98) : float3(0.38, 0.66, 0.96);
                    rgb = lerp(rgb, lerp(rgb, occTint, isCool ? 0.35 : 0.80), occ);
                    hdrBoost *= lerp(1.0, 0.45, occ);
                    occDim = lerp(1.0, 0.66, occ);
                }
                if (alpha < 0.004) {
                    discard;
                }
            }
        }
    }

    float mode = camPosAndMode.w;
    if (mode > 1.5) {
        // scRGB (R16G16B16A16_FLOAT): 1.0 == 80 nits
        rgb = srgbToLinear(rgb) * (fadeParams.w * hdrBoost / 80.0);
    } else if (mode > 0.5) {
        // HDR10 ST.2084 PQ (R10G10B10A2_UNORM)
        float3 lin2020 = rec709ToRec2020(srgbToLinear(rgb));
        rgb = linearToPQ(lin2020 * (fadeParams.w * hdrBoost / 10000.0));
    } else {
        // SDR
        rgb = saturate(rgb * (0.94 + 0.16 * hdrBoost) * occDim);
    }
    return float4(rgb, alpha);
}
