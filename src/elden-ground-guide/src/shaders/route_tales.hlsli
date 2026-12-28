// Six courses and their moving marks. All distances on the strip use the
// original arc in metres. In each mark +X points along the projected path.
// No scene textures, supplementary geometry, or derivatives inside branches.
void taleLine(float kind, float u, float v, float aa, float t,
              out float3 rgb, out float coverage, out float light) {
    float wave = 1.57*u-3.1*t;
    float pulse = 0.5+0.5*cos(wave);
    float s = abs(v);
    float core = trailThread(v,0.050,aa);
    float glow = trailBell(v,0.38);
    float detail = 1-smoothstep(0.09,0.44,aa);
    [branch] if (kind < 23.5) {
        // Travelling crystal lattice. The acute end is the leading end.
        float a = frac(u/1.10-0.74*t);
        float prism = max(0,min(a*1.04,(1-a)*0.43));
        float facet = trailThread(s-prism,0.025,aa);
        float glint = trailBell(a-0.87,0.12)*trailBell(v,0.18);
        light = saturate(0.72*core+0.44*facet+0.63*glint);
        coverage = core*(0.62+0.26*pulse)+facet*0.49+0.22*glow+0.43*glint;
        rgb = lerp(float3(0.06,0.32,0.94),float3(0.52,1,1),light);
    } else if (kind < 24.5) {
        // Slow, rose-coloured tide. Two long ripples slip out of phase.
        float y = v-0.105*sin(wave);
        float tide = trailThread(y,0.057,aa);
        float fringe = trailThread(v+0.23*sin(1.47*u-2.36*t),0.032,aa);
        float swell = trailBell(y,0.23+0.19*pulse);
        light = saturate(0.62*tide+0.31*fringe+0.15*pulse);
        coverage = 0.29*core+0.56*tide+0.36*fringe+0.26*swell;
        rgb = lerp(float3(0.35,0.12,0.89),float3(1,0.61,0.89),light);
    } else if (kind < 25.5) {
        // Molten seams run through dark basalt. The two edges meet at a crest.
        float y = v-0.11*sin(2.67*u-3.68*t);
        float seam = abs(y)-0.115-0.058*sin(3.43*u-4.9*t);
        float lava = trailThread(seam,0.048,aa);
        float fissure = trailThread(y,0.035,aa)*pulse;
        float crack = abs(frac(u*1.95+0.42*abs(y)-0.36*t)-0.5);
        float coal = trailBell(y,0.18)*(1-0.6*detail*trailBell(crack,0.08));
        light = saturate(lava*(0.63+0.33*pulse)+0.71*fissure);
        coverage = 0.65*coal+0.68*lava+0.39*fissure+0.28*glow;
        rgb = lerp(float3(0.68,0.035,0.022),float3(1,0.37,0.025),light);
        rgb = lerp(rgb,float3(1,0.87,0.32),light*light*pulse);
    } else if (kind < 26.5) {
        // Alternating small gold steps flank a bright verdigris cable.
        float y = v+0.052*sin(wave*1.5);
        float cord = trailThread(y,0.061,aa);
        float rung = frac(2.35*u-1.6*t+0.22*sign(y));
        float foot = trailThread(abs(y)-0.27+0.11*rung,0.050,aa)
                   * trailBell(rung-0.58,0.21)*detail;
        light = saturate(0.75*cord+foot);
        coverage = cord*(0.65+0.27*pulse)+foot*0.76+glow*0.19+0.14*core;
        rgb = lerp(float3(0.016,0.45,0.24),float3(0.43,1,0.52),light);
        rgb = lerp(rgb,float3(1,0.81,0.23),saturate(1.9*foot));
    } else if (kind < 27.5) {
        // Faint receding wake, capped with twin lines of white foam.
        float wakes = frac(0.635*u-0.53*t);
        float bow = 0.47*sqrt(saturate(1-wakes));
        float foam = trailThread(s-bow,0.034,aa)*smoothstep(0,0.72,wakes);
        float swell = trailThread(s-0.10-0.058*cos(wave),0.034,aa);
        light = saturate(0.46*core+0.64*foam+0.67*swell);
        coverage = 0.48*core+0.53*swell+0.52*foam+glow*(0.18+0.13*pulse);
        rgb = lerp(float3(0.09,0.31,0.55),float3(0.75,0.97,1),light);
    } else {
        // A narrow shadow with a gilded corona on either side.
        float bead = frac(0.81633*u-0.47*t);
        float flare = trailBell(bead-0.76,0.115);
        float gold = trailThread(s-0.095-0.085*flare,0.044,aa);
        float shadow = trailBell(v,0.132);
        light = saturate(gold*(0.61+0.39*pulse)+core*flare);
        coverage = 0.69*shadow+0.71*gold+glow*(0.16+0.18*flare);
        rgb = lerp(float3(0.63,0.31,0.06)*(1-0.89*shadow),float3(1,0.81,0.32),
                   saturate(1.48*gold+flare*core));
    }
    coverage *= 1-smoothstep(0.65,0.98,s);
}

float markSegment(float2 p, float2 a, float2 b) {
    float2 d = b-a;
    return length(p-a-d*saturate(dot(p-a,d)/max(dot(d,d),0.00001)));
}

void glintSpindle(float2 q, float u, float t, float aa,
                  out float3 rgb, out float m, out float hot) {
    // Unequal diamond cuts, a long point, two smaller orbiting splinters.
    float x = q.x;
    float y = abs(q.y);
    float twist = cos(2.45*t-u);
    float width = min((x+0.59)*0.88,(0.86-x)*0.34);
    float edge = y-width;
    float face = trailFill(edge,aa);
    float ridge = q.y-width*0.43*twist;
    float cut = x+0.18-0.42*y;
    float caustic = trailBell(cut+0.17-0.22*twist,0.094);
    float split = trailThread(cut,0.018,aa);
    float facet = 0.48+0.23*sign(ridge)-0.16*sign(cut)+0.12*twist;
    float side = abs(y-0.316+0.16*(x+0.14))-min(0.38*(x+0.80),0.17*(0.20-x));
    float shard = trailFill(side,aa);
    float lead = length(float2(x-0.64,q.y));
    float flare = trailBell(lead,0.115)+trailThread(q.y,0.019,aa)*trailBell(x-0.58,0.33);
    hot = saturate(0.79*trailThread(edge,0.026,aa)+0.68*trailThread(side,0.019,aa)
        +face*(0.77*trailThread(ridge,0.022,aa)+0.59*caustic+0.56*split)+flare);
    rgb = lerp(float3(0.06,0.13,0.68),float3(0.05,0.90,1),saturate(facet+0.17*shard));
    rgb = lerp(rgb,float3(0.81,1,1),hot);
    m = 0.97*face+0.74*shard+0.59*hot+0.27*trailBell(edge,0.14);
}

void spiritJelly(float2 q, float u, float t, float aa,
                 out float3 rgb, out float m, out float hot) {
    // Glass bell with a scalloped skirt. Tentacles lag behind the pulse.
    float x = q.x;
    float y = abs(q.y);
    float beat = t*3.64-u*1.72;
    float dome = length(float2(x-0.107,y*1.12))-0.573;
    float skirt = 0.037+0.043*cos(y*26.0+0.55*sin(beat))-x;
    float edge = max(dome,skirt);
    float veil = trailFill(edge,aa);
    float rib = trailThread(y-0.31+0.86*(x-0.04)*(x-0.04),0.019,aa)*veil;
    float heart = trailBell(length(float2(x-0.225,y*0.72))-0.115,0.079);
    float bend = sin(x*8.6-beat)*saturate(0.13-x);
    float inner = abs(q.y+0.12*bend)-0.13-0.053*sin(6.6*x-beat+0.4);
    float outer = abs(q.y-0.16*bend)-0.38-0.046*cos(9.4*x-beat);
    float tail = (trailThread(inner,0.036,aa)*smoothstep(-0.88,-0.41,x)
                 +trailThread(outer,0.022,aa)*smoothstep(-0.65,-0.31,x))
                 *(1-smoothstep(0.04,0.2,x));
    float crown = trailThread(edge,0.033,aa);
    hot = saturate(crown*0.86+0.74*heart+0.48*rib+0.62*tail);
    rgb = lerp(float3(0.48,0.18,0.99),float3(1,0.42,0.80),saturate(0.72-x+heart));
    rgb = lerp(rgb,float3(1,0.92,1),hot);
    m = veil*(0.49+0.29*heart)+0.67*crown+0.33*rib+0.88*tail+0.28*trailBell(edge,0.18);
}

void magmaSerpent(float2 q, float u, float t, float aa,
                  out float3 rgb, out float m, out float hot) {
    float x = q.x;
    float coil = 8.5*x-4.1*t+u;
    float sine = sin(coil);
    float y = abs(q.y-0.274*sine*smoothstep(-0.26,0.28,0.28-x));
    float body = y-0.171*saturate((x+0.89)*1.26)*(1+0.47*abs(cos(coil)));
    body = max(body,max(x-0.35,-0.90-x));
    float h = abs(q.y);
    float head = max(max(h-0.292+0.36*abs(x-0.37),0.156-x),x+0.41*h-0.70);
    float edge = min(body,head);
    float face = trailFill(edge,aa);
    float scale = trailThread(frac(x*5.25+1.94*y+0.25)-0.5,0.081,aa*6.4)
                * (1-smoothstep(0.055,0.135,aa))*trailFill(body,aa)*(1-trailFill(head,aa));
    float tongue = markSegment(float2(x,h),float2(0.64,0),float2(0.80,0));
    tongue = min(tongue,markSegment(float2(x,h),float2(0.80,0),float2(0.91,0.07)));
    float fork = trailThread(tongue,0.022,aa);
    float eye = trailBell(length(float2(x-0.456,h-0.154)),0.067);
    float rim = trailThread(edge,0.036,aa);
    float brow = trailThread(x-0.52+0.73*h,0.031,aa)*trailFill(head,aa);
    hot = saturate(0.72*rim+0.46*scale+0.75*fork+0.55*brow+1.40*eye);
    rgb = lerp(float3(0.42,0.012,0.028),float3(1,0.19,0.013),saturate(0.73+0.36*sine+0.21*x));
    rgb = lerp(rgb,float3(1,0.72,0.095),hot);
    rgb = lerp(rgb,float3(1,1,0.65),eye);
    m = 0.96*face+0.57*rim+fork+0.23*trailBell(edge,0.17);
}

void gleamScarab(float2 q, float u, float t, float aa,
                 out float3 rgb, out float m, out float hot) {
    // Split wing cases, articulated gilt feet and a rolling bead of light.
    float2 p = float2(q.x,abs(q.y));
    float x = p.x;
    float y = p.y;
    float tick = sin(7.5*t+u*1.78+1.51*sign(q.y));
    float back = length(float2(0.78*(x+0.29),y))-0.326;
    float collar = length(float2(1.13*(x-0.085),y))-0.269;
    float shell = min(back,collar);
    float face = trailFill(shell,aa);
    float rear = markSegment(p,float2(-0.4,0.22),float2(-0.55,0.46));
    rear = min(rear,markSegment(p,float2(-0.55,0.46),float2(-0.79+0.075*tick,0.52)));
    float mid = markSegment(p,float2(-0.16,0.26),float2(-0.07,0.53));
    mid = min(mid,markSegment(p,float2(-0.07,0.53),float2(-0.23-0.084*tick,0.62)));
    float front = markSegment(p,float2(0.10,0.18),float2(0.27,0.371));
    front = min(front,markSegment(p,float2(0.27,0.371),float2(0.56+0.052*tick,0.247)));
    float feet = trailThread(min(min(rear,mid),front),0.041,aa);
    float seam = min(abs(collar),min(abs(shell),max(y,x+0.15)));
    float trim = trailThread(seam,0.026,aa);
    float enamel = trailBell(y-0.166+0.5*(x+0.30)*(x+0.30),0.074)*face;
    float2 ball = q-float2(0.59,0);
    float r = length(ball);
    float orb = trailFill(r-0.25,aa);
    float band = trailThread(dot(ball,float2(cos(4*t),sin(4*t))),0.031,aa)*orb;
    float gleam = trailBell(r,0.15)+0.87*trailThread(r-0.244,0.032,aa);
    hot = saturate(0.73*trim+0.49*feet+0.27*enamel+gleam+0.48*band);
    rgb = lerp(float3(0.014,0.27,0.16),float3(0.28,1,0.53),enamel);
    rgb = lerp(rgb,float3(1,0.75,0.18),saturate(orb+1.55*feet+1.3*trim));
    rgb = lerp(rgb,float3(1,1,0.74),hot*hot);
    m = 0.96*face+0.93*feet+0.65*trim+orb+0.40*trailBell(r,0.41);
}

void ghostSkiff(float2 q, float u, float t, float aa,
                out float3 rgb, out float m, out float hot) {
    // Top-down ferry. The tapered prow carries a blue-white lantern.
    float x = q.x;
    float y = abs(q.y);
    float2 p = float2(x,y);
    float stroke = 3.2673*t-1.7216*u;
    float reach = 0.32*cos(stroke)-0.07;
    float width = 0.262*(1-1.37*(x+0.045)*(x+0.045))-0.068*max(0,x);
    float edge = max(y-width,max(x-0.785,-0.659-x));
    float hull = trailFill(edge,aa);
    float gunwale = trailThread(edge,0.031,aa);
    float bench = trailThread(abs(x+0.13)-0.196,0.029,aa)*hull;
    float oar = markSegment(p,float2(-0.058,0.085),float2(reach-0.058,0.78));
    float blade = markSegment(p,float2(reach*0.73-0.058,0.59),float2(reach-0.058,0.78));
    float row = max(trailThread(oar,0.031,aa),trailThread(blade,0.064,aa));
    float wake = trailThread(y-0.118+0.37*x,0.026,aa)*trailBell(x+0.55,0.28);
    float flame = length(float2(x-0.421,(q.y+0.035*sin(16*x-stroke))*1.36));
    float lamp = trailBell(flame,0.142)+0.64*trailThread(flame-0.165,0.024,aa);
    float keel = trailThread(y,0.029,aa)*smoothstep(0.38,0.68,x)*hull;
    hot = saturate(0.84*gunwale+0.54*bench+0.73*row+0.44*wake+lamp+keel);
    rgb = lerp(float3(0.029,0.094,0.23),float3(0.17,0.65,0.88),saturate(0.77-hull+lamp*1.7));
    rgb = lerp(rgb,float3(0.72,1,1),hot);
    m = 0.93*hull+0.74*gunwale+row+0.58*wake+0.43*trailBell(flame,0.28)+0.20*trailBell(edge,0.22);
}

void eclipseHalo(float2 q, float u, float t, float aa,
                 out float3 rgb, out float m, out float hot) {
    // A black disc eats into an aureole. Where the rings part, the forward
    // ray is longer and brighter than the rest of the corona.
    float2 p = q+float2(0.156,0);
    float x = p.x;
    float y = abs(p.y);
    float r = length(p);
    float arc = atan2(y,x+0.00001);
    float beat = 0.5+0.5*cos(u-2.31*t);
    float moon = length(p+float2(0.112+0.052*beat,0));
    float shade = trailFill(moon-0.412,aa);
    float sun = trailFill(r-0.45,aa)*(1-shade);
    float corona = trailThread(r-0.457,0.029,aa);
    float rim = trailThread(moon-0.417,0.018,aa);
    float ray = trailThread(sin(arc*10.0),0.19,aa*17)*trailBell(r-0.56,0.11)
              * (1-smoothstep(0.07,0.16,aa));
    float tip = max(y-min(0.50*(x-0.36),0.37*(1.025-x)),0.36-x);
    float pointMask = trailFill(tip,aa);
    float fork = trailThread(y-0.27+0.71*(x-0.42),0.029,aa)*trailBell(x-0.525,0.17);
    float flare = trailBell(y,0.058)*trailBell(x-0.57,0.234);
    hot = saturate(0.64*sun+0.85*corona+0.56*rim+0.56*ray+flare+0.62*fork+0.56*pointMask);
    rgb = lerp(float3(0.99,0.47,0.045),float3(0.042,0.019,0.059),shade);
    rgb = lerp(rgb,float3(1,0.92,0.48),hot);
    m = shade+sun+0.67*corona+0.58*rim+0.75*ray+pointMask+fork+0.26*trailBell(r-0.43,0.235);
}

void taleMark(float kind, float2 q, float u, float t, float aa,
              out float3 rgb, out float m, out float hot) {
    [branch] if (kind < 29.5) glintSpindle(q,u,t,aa,rgb,m,hot);
    else if (kind < 30.5) spiritJelly(q,u,t,aa,rgb,m,hot);
    else if (kind < 31.5) magmaSerpent(q,u,t,aa,rgb,m,hot);
    else if (kind < 32.5) gleamScarab(q,u,t,aa,rgb,m,hot);
    else if (kind < 33.5) ghostSkiff(q,u,t,aa,rgb,m,hot);
    else eclipseHalo(q,u,t,aa,rgb,m,hot);
}
