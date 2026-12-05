cbuffer FrameCB : register(b0) {
    row_major float4x4 viewProj;
    float4 camPosAndMode;
    float4 fadeParams;
    float4 depthParams;
    float4 depthDim;
};

Texture2D<float> SceneDepth : register(t0);

struct PSIn {
    float4 pos   : SV_POSITION;
    float4 color : COLOR0;
    float  viewZ : TEXCOORD0;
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

float4 main(PSIn inp) : SV_TARGET {
    float alpha = inp.color.a;
    float occBoost = 1.0;
    float occDim = 1.0;
    float3 rgb = inp.color.rgb;
    if (depthParams.w > 0.5) {
        float2 uv = inp.pos.xy / max(depthDim.zw, float2(1.0, 1.0));
        int2 maxPx = max(int2(depthDim.xy) - int2(1, 1), int2(0, 0));
        int2 px = clamp(int2(uv * depthDim.xy), int2(0, 0), maxPx);
        float sceneD = SceneDepth.Load(int3(px, 0));
        if (sceneD > 1e-6) {
            float n = depthParams.x;
            float f = depthParams.y;
            // Elden Ring Reverse-Z (verified clearDepth=0.0):
            // z_ndc = (n * f / (f - n)) / z_view - n / (f - n)
            // => z_view = (n * f) / (z_ndc * (f - n) + n)
            float sceneDist = (n * f) / max(sceneD * (f - n) + n, 1e-6);
            float arrowDist = max(inp.viewZ, n);
            float biasMeters = max(0.15, arrowDist * 0.012);
            float occ = saturate((arrowDist - sceneDist - biasMeters) / 0.35);
            alpha *= lerp(1.0, depthParams.z, occ);
            if (depthParams.z > 0.001 && depthParams.z < 0.999) {
                occBoost = lerp(1.0, 0.48, occ);
                occDim = lerp(1.0, 0.68, occ);
                bool isWarmRoute = (inp.color.r > inp.color.b + 0.25) && (depthParams.z <= 0.40);
                if (isWarmRoute) {
                    rgb = lerp(rgb, float3(0.42, 0.68, 0.96), 0.72 * occ);
                }
            }
            if (alpha < 0.004) {
                discard;
            }
        }
    }

    float mode = camPosAndMode.w;
    if (mode > 1.5) {
        // scRGB (R16G16B16A16_FLOAT): 1.0 == 80 nits
        rgb = srgbToLinear(rgb) * (fadeParams.w * occBoost / 80.0);
    } else if (mode > 0.5) {
        // HDR10 ST.2084 PQ (R10G10B10A2_UNORM)
        float3 lin = rec709ToRec2020(srgbToLinear(rgb)) * (fadeParams.w * occBoost / 10000.0);
        rgb = linearToPQ(lin);
    } else {
        rgb = saturate(rgb * occDim);
    }
    return float4(rgb, alpha);
}
