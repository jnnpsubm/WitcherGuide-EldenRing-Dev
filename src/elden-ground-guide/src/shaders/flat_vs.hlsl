cbuffer FrameCB : register(b0) {
    row_major float4x4 viewProj;
    float4 camPosAndMode;
    float4 fadeParams;
    float4 depthParams;
    float4 depthDim;
};

struct VSIn {
    float3 worldPos : POSITION;
    float4 color    : COLOR0;
};

struct VSOut {
    float4 pos   : SV_POSITION;
    float4 color : COLOR0;
    float  viewZ : TEXCOORD0;
};

VSOut main(VSIn inp) {
    VSOut o;
    o.pos = mul(float4(inp.worldPos, 1.0), viewProj);
    o.viewZ = o.pos.w;
    o.color = inp.color;
    return o;
}
