// Directional symbols: +x always follows the projected course. The ribbon's
// x is in metres, so crests flow through a corner without changing speed.
bool trailIsRibbon(float kind) {
    return (kind > 8.5 && kind < 11.5) || (kind > 16.5 && kind < 19.5)
        || (kind > 22.5 && kind < 28.5) || (kind > 34.5 && kind < 37.5);
}

void emblemLine(float kind, float u, float v, float aa, float t,
                out float3 rgb, out float coverage, out float light) {
    float crest = frac(u*0.197-t*0.53);
    float flash = smoothstep(0.25,0.82,crest)*(1-smoothstep(0.82,0.96,crest));
    if (kind < 17.5) {
        // Gilt bough: two hairline offshoots open and rejoin at a travelling bud.
        float bend = 0.042*sin(1.42*u-2.27*t);
        float y = v-bend;
        float bud = frac(u*0.60606-t*0.41);
        float frond = 0.25*sin(3.141593*bud)*(1.12-bud);
        float filigree = trailThread(abs(y)-frond,0.026,aa);
        float stem = trailThread(y,0.047,aa);
        float haze = trailBell(y,0.32);
        light = saturate(stem*(0.66+0.38*flash)+0.45*filigree);
        rgb = lerp(float3(0.90,0.43,0.055),float3(1,0.96,0.56),light);
        coverage = 0.76*stem+(0.34+0.24*flash)*filigree+0.17*haze;
    } else if (kind < 18.5) {
        // Two soft banks of glacial mist leave the alternating prints readable.
        float wave = 1.4025*u-3.6442*t;
        float echo = 0.5+0.5*cos(wave);
        float y = v+0.045*sin(2.0*wave+u);
        float mist = trailBell(y,0.40+0.14*echo);
        float ridge = trailThread(y-0.18*sin(wave),0.04,aa);
        float edge = trailThread(y+0.26*sin(wave*0.76+0.62*u),0.022,aa);
        float spine = trailThread(y,0.046,aa);
        light = saturate(0.48*spine+0.42*ridge*echo+0.24*edge);
        rgb = lerp(float3(0.05,0.45,0.59),float3(0.54,1,0.88),light+0.12);
        coverage = (0.25+0.48*echo)*spine+0.25*edge+0.33*ridge+mist*(0.18+0.13*echo);
    } else {
        // Storm slipstream. A pair of tapering chevrons chases a silver cord.
        float v0 = v-0.04*sin(1.4*u-2.7*t);
        float wake = frac(0.548*u-1.10*t);
        float split = 0.39*(1-wake);
        float barb = trailThread(abs(v0)-split,0.036,aa)*smoothstep(0.0,0.55,wake);
        float vein = trailThread(v0,0.049,aa);
        float vapor = trailBell(v0,0.34);
        light = saturate(0.81*vein+barb*0.56);
        rgb = lerp(float3(0.31,0.27,0.76),float3(0.92,0.95,1),light);
        coverage = vein*(0.61+0.33*flash)+0.65*barb+vapor*0.22;
    }
    coverage *= 1-smoothstep(0.70,1.0,abs(v));
}

void giltLeaf(float2 q, float u, float t, float aa,
              out float3 rgb, out float coverage, out float light) {
    // A long tapered apex, asymmetric serrations, recessed veins and a gold rim.
    float p = saturate((q.x+0.54)/1.40);
    float midrib = 0.095*sin(3.141593*p)*cos(3.4*u+1.9*t);
    float y = q.y-midrib;
    float ridge = abs(y);
    float width = 0.45*sqrt(saturate(4*p*(1-p)))*(1.20-0.92*p);
    float veinPhase = p*5.2-ridge*3.0+(y<0?0.31:0);
    float tooth = 0.094*sin(6.283185*veinPhase)*saturate(1.05-aa*10);
    float edge = max(ridge-width*(1+tooth),max(-0.54-q.x,q.x-0.86));
    float face = trailFill(edge,aa);
    float rim = trailThread(edge,0.025,aa);
    float stem = trailThread(y,0.023,aa)*smoothstep(-0.95,-0.73,q.x)*(1-smoothstep(0.70,0.87,q.x));
    float vein = trailThread(frac(veinPhase+0.5)-0.5,0.053,aa*2.7)*face;
    float tip = trailBell(q.x-0.73,0.14)*trailBell(q.y,0.15);
    float gilding = saturate(0.44+0.43*p+0.22*sin(4.4*u+2.7*t)+0.18*sign(y));
    rgb = lerp(float3(0.72,0.25,0.022),float3(1,0.83,0.16),gilding);
    light = saturate(stem+0.85*rim+0.53*vein+tip);
    rgb = lerp(rgb,float3(1,1,0.72),light);
    coverage = face*0.93+stem+rim*0.52+tip+0.21*exp2(-3.2*dot(q,q));
}

void spiritPrint(float2 q, float u, float t, float aa,
                 out float3 rgb, out float coverage, out float light) {
    // Cloven hoof: twin pointed toes, two smaller dewclaws behind. A ripple
    // blooms on contact and falls away while the next impression ignites.
    float s = abs(q.y);
    float tread = saturate((q.x+0.35)/1.06);
    float center = 0.30-0.215*tread*tread;
    float toeWidth = 0.255*sqrt(saturate(4*tread*(1-tread)))*(1.18-0.77*tread);
    float toe = max(abs(s-center)-toeWidth,max(-0.35-q.x,q.x-0.71));
    float heel = length(float2((q.x+0.54)*0.81,s-0.29))-0.106;
    float shape = min(toe,heel);
    float printMask = trailFill(shape,aa);
    float rim = trailThread(shape,0.033,aa);
    float beat = frac(0.58*t-u/4.48);
    float impact = smoothstep(0,0.065,beat)*(1-smoothstep(0.08,0.48,beat));
    float ring = trailThread(length(q)-0.40-1.42*beat,0.025,aa)*impact;
    float stamp = trailBell(q.x+0.68-beat*6.6,0.33)*printMask;
    light = saturate(0.8*rim+stamp+0.52*ring+0.25*impact);
    rgb = lerp(float3(0.10,0.87,0.76),float3(0.86,1,0.95),light);
    coverage = 0.88*printMask+0.50*rim+0.60*ring+trailBell(shape,0.18)*0.24;
}

void stormHawk(float2 q, float u, float t, float aa,
               out float3 rgb, out float coverage, out float light) {
    // A broad-shouldered raptor in plan view. Sweep the outer primaries
    // behind a nearly rigid inner wing, then settle into a long glide.
    float wingbeat = frac(0.37*t+0.14*u);
    float flap = sin(wingbeat*19.0)*smoothstep(0,0.16,wingbeat)*(1-smoothstep(0.46,0.75,wingbeat));
    float y = abs(q.y);
    float x = q.x;
    float s = y+(0.13+0.29*flap)*max(y-0.34,0.0);
    float tip = saturate((s-0.34)/0.67);
    float shoulder = 0.175 + 0.156 * smoothstep(0.04,0.48,s);
    float front = shoulder - 0.56*tip*tip + 0.16*flap*tip;
    // Raked overlapping primaries, with softer grooves towards the shoulder.
    float station = 7.25*(s+0.24*x-0.12*x*x);
    float feather = abs(frac(station)-0.5)*2;
    float slot = feather*feather*feather*saturate(1.22-7*aa);
    float back = -0.285 + 0.18*smoothstep(0.08,0.45,s) - 0.43*tip*tip
                 + 0.095*flap*tip + (0.062+0.15*tip)*slot;
    float wing = max(max(x-front,back-x),max(s-1.0,0.055-s));
    float trunk = length(float2((x-0.048)*0.345,y))-0.129;
    float crown = length(float2(0.78*(x-0.417),y))-0.106;
    float beak = max(y-0.41*(0.684-x),0.49-x);
    float fan = max(y-(0.008-0.30*x),max(-0.683-x+0.36*y*y+0.022*cos(y*68),x+0.22));
    float edge = min(min(wing,trunk),min(min(crown,beak),fan));
    float mask = trailFill(edge,aa);
    float rim = trailThread(edge,0.016,aa);
    float vane = trailThread(feather,0.073,aa*9.0)*trailFill(wing,aa);
    float mantle = trailThread(x-front+0.095,0.029,aa)*mask;
    float crest = trailThread(abs(x-0.10)-0.33*y,0.023,aa)*trailBell(y,0.19);
    float glint = trailBell(x-0.44,0.124)*trailBell(y,0.10);
    float storm = saturate(0.43+0.84*x+0.17*flap-0.16*tip);
    rgb = lerp(float3(0.16,0.11,0.45),float3(0.57,0.79,1),storm);
    light = saturate(0.81*rim+0.28*vane+0.82*mantle+glint+0.34*crest);
    rgb = lerp(rgb,float3(0.91,0.96,1),light);
    float gilt = 0.85*mantle*trailBell(s-0.29,0.18)+trailFill(beak,aa);
    rgb = lerp(rgb,float3(1,0.72,0.18),saturate(gilt));
    coverage = 0.97*mask+rim*0.52+glint*0.46+0.18*trailBell(edge,0.16);
}
