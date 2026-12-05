cbuffer FrameCB : register(b0) {
    row_major float4x4 viewProj;
    float4 camPosAndMode;
    float4 fadeParams;
    float4 depthParams;
    float4 depthDim;
};

struct VSIn {
    float3 localPos     : POSITION;
    float4 instPosScale : TEXCOORD0;
    float4 instDir      : TEXCOORD1;
    float4 instColor    : TEXCOORD2;
};

struct VSOut {
    float4 pos   : SV_POSITION;
    float4 color : COLOR0;
    float  viewZ : TEXCOORD0;
};

VSOut main(VSIn inp) {
    VSOut o;
    float3 center = inp.instPosScale.xyz;
    float scale = inp.instPosScale.w;
    float3 d = inp.instDir.xyz;
    float dlen = max(length(d), 1e-4);
    d /= dlen;
    float h = length(d.xz);
    float3 side = (h > 0.01) ? float3(-d.z / h, 0.0, d.x / h) : float3(1.0, 0.0, 0.0);
    float3 up = cross(d, side);
    float3 worldPos = center + (side * inp.localPos.x + up * inp.localPos.y + d * inp.localPos.z) * scale;
    o.pos = mul(float4(worldPos, 1.0), viewProj);
    o.viewZ = o.pos.w;

    float dist = length(center - camPosAndMode.xyz);
    float t = saturate((dist - fadeParams.x) / max(1.0, fadeParams.y - fadeParams.x));
    float alphaMul = lerp(1.0, fadeParams.z, t);
    o.color = float4(inp.instColor.rgb, inp.instColor.a * alphaMul);
    return o;
}
