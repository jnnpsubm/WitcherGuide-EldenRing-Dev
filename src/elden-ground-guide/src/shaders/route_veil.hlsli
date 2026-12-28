// Three atmosphere studies. x is the direction of travel for every motif.
// Ribbon coordinates use the unmodified navigation arc, in metres.
float veilHash(float x) {
    x = frac(x*0.1031);
    x *= x+33.33;
    return frac(x*(x+x));
}

float veilSpark(float2 q, float w, float aa) {
    float2 p = abs(q);
    float d = min(p.x,p.y) + 0.18*max(p.x,p.y);
    return trailThread(d,w,aa) + 0.32*trailBell(length(q),4.3*w);
}

// One row of stars locked to the arc. Independent twinkle, no scrolling
// noise, no texture lookups. Cell edges are outside the visible star core.
float veilStars(float x, float y, float du, float dv, float t) {
    float seed = floor(x);
    float a = veilHash(seed+12.0);
    float b = veilHash(2.0*seed+0.372);
    float2 p = float2(frac(x)-0.25-0.50*a,y-0.95*(b-0.5));
    float size = 0.018+0.040*b*b;
    float2 w = max(float2(du,dv)*0.63,size);
    float2 r = p/w;
    return exp2(-1.5*dot(r,r))*saturate(size*size*1.72/(w.x*w.y))
        *(0.76+0.24*cos(t*(1.9+2.8*a)+18*b));
}

void veilRibbon(float kind, float u, float v, float aa, float du, float t,
                out float3 rgb, out float m, out float hot) {
    float taper = 1-smoothstep(0.65,0.98,abs(v));
    [branch] if (kind < 35.5) {
        // Opaline laminae lap over each other like slow curtains of light.
        float w = 1.17*u-1.07*t;
        float y = v-0.052*sin(w);
        float lane = 0.185*sin(w*0.93-0.59*t)+0.051*sin(2.45*u-1.16*t);
        float pulse = pow(saturate(0.5+0.5*cos(1.87*u-2.61*t)),3);
        float rim = trailThread(y-lane,0.024,aa)+0.72*trailThread(y+0.85*lane,0.022,aa);
        float curl = trailThread(y+0.32*sin(0.74*w-0.5*t),0.018,aa);
        float core = trailThread(y,0.044,aa);
        float mist = trailBell(y-0.38*lane,0.32+0.082*sin(w));
        hot = saturate(core*(0.66+0.42*pulse)+rim*0.42+0.25*curl);
        rgb = lerp(float3(0.075,0.51,0.62),float3(0.52,1,0.87),mist);
        rgb = lerp(rgb,float3(1,0.99,0.88),hot);
        m = 0.75*core + (0.32+0.22*pulse)*rim + 0.26*curl + mist*(0.13+0.17*pulse);
    } else if (kind < 36.5) {
        // Spectral refraction: a hairline seen through two sliding glass faces.
        float phase = frac(u*0.435-t*0.39);
        float flare = smoothstep(0.15,0.70,phase)*(1-smoothstep(0.7,0.98,phase));
        float y = v-0.032*sin(1.54*u-1.9*t);
        float facet = 1-abs(2*phase-1);
        float split = 0.048+0.31*facet*facet;
        float twin = trailThread(abs(y)-split,0.031,aa);
        float echo = trailThread(abs(y)-split*0.64,0.017,aa);
        float filament = trailThread(y,0.052,aa);
        float veil = trailBell(y,0.18+0.21*facet);
        float b = 0.50+0.5*sin(2.2*u-2.0*t);
        hot=saturate(filament*(0.58+0.39*flare)+0.56*twin+0.17*echo);
        rgb=lerp(float3(0.44,0.17,0.91),float3(1,0.24,0.69),saturate(0.44+1.6*y+0.13*b));
        rgb=lerp(rgb,float3(1,0.89,0.98),hot);
        m=0.76*filament+(0.26+0.6*flare)*twin+0.30*echo+0.24*veil;
    } else {
        // A visible blue-violet river, with two scales of stable pin stars.
        float w = u*1.06-t*0.59;
        float y = v-0.063*sin(w+0.41*cos(w));
        float lane = 0.14*cos(1.38*w)+0.15*sin(0.51*u-0.48*t);
        float sky = trailBell(y,0.37+0.087*cos(0.95*w));
        float whorl = trailBell(y-lane,0.13+0.09*(0.5+0.5*cos(w)));
        float pulse = pow(saturate(0.5+0.5*cos(1.72*u-3.57*t)),4);
        float dust = veilStars(2.4*u,v,2.4*du,aa,t)+veilStars(4.7*u+19.2,-v,4.7*du,aa,t+0.7);
        float orbit = trailThread(y-0.31*cos(w*0.67),0.011,aa);
        float core = trailThread(y,0.037,aa);
        hot = saturate(0.66*core + dust + 0.6*pulse*whorl + 0.23*orbit);
        rgb=lerp(float3(0.24,0.17,0.78),float3(0.15,0.62,1),whorl);
        rgb=lerp(rgb,float3(0.92,0.95,1),hot);
        rgb=lerp(rgb,float3(1,0.88,0.55),saturate(dust*1.2));
        m=0.34*sky+0.34*whorl+0.69*core+1.7*dust+0.35*orbit;
    }
    m *= taper;
}

void cloudRay(float2 q,float u,float t,float aa,
              out float3 rgb,out float m,out float hot) {
    // Manta fins roll in a wave from shoulder to tip. The head has two
    // cephalic fins and the tail trails a pair of thread-thin wakes.
    float x=q.x;
    float y=abs(q.y);
    float wave=3.35*t-1.6*u;
    float span=saturate(y/0.85);
    float bend=0.135*sin(wave-3.8*span)*span;
    float bow=0.49-0.80*span*span+bend;
    float aft=-0.42+0.38*sin(3.14159*span)+0.11*span+bend;
    float wing=max(max(x-bow,aft-x),y-0.85);
    float body=(length(float2((x-0.075)*0.47,q.y))-0.219);
    float horn=markSegment(float2(x,y),float2(0.40,0.115),float2(0.62,0.145))-0.030;
    float sdf=min(min(wing,body),horn);
    float mask=trailFill(sdf,aa);
    float border=trailThread(sdf,0.020,aa);
    float spine=trailThread(y,0.019,aa)*trailBell(x-0.13,0.34);
    float rib=trailThread(frac(span*7+0.50*x*x+0.36*x+0.3)-0.5,0.058,aa*6.3)
              *smoothstep(0.12,0.48,y)*mask;
    float lace=trailThread(x-bow+0.047,0.015,aa)*mask;
    float p=saturate((-x-0.21)/0.70);
    float trail=q.y-0.092*p*sin(wave+5.0*x);
    float stream=(trailThread(trail,0.014,aa)+
                  0.50*trailThread(abs(trail)-0.077*p,0.014,aa))
                  *smoothstep(0,0.19,p)*(1-smoothstep(0.74,1,p));
    float eye=trailBell(length(float2(x-0.354,y-0.087)),0.028);
    float pearl=trailBell(length(float2(x-0.372,y)),0.13);
    float edgeLight=0.5+0.5*cos(6.6*x+4.4*y-2.3*t);
    hot=saturate(0.85*border+0.33*rib+0.54*lace+spine+pearl+0.41*stream);
    rgb=lerp(float3(0.055,0.57,0.64),float3(0.62,1,0.88),0.32+0.58*edgeLight);
    rgb=lerp(rgb,float3(0.96,1,0.96),hot);
    rgb=lerp(rgb,float3(1,0.82,0.34),eye);
    m=mask*(0.48+0.24*edgeLight)+0.68*border+0.42*rib+0.64*lace+spine+stream+eye+0.18*trailBell(sdf,0.15);
}

void mirrorRift(float2 q,float u,float t,float aa,
                out float3 rgb,out float m,out float hot) {
    // Unfolding panes of amethyst, with a bright tip and hollow echo.
    float x=q.x, y=abs(q.y);
    float breath=0.5+0.5*cos(2.8*t-u);
    float fan=0.31+0.092*breath;
    float2 p=float2(x,y);
    float2 tip=float2(0.82,0.0);
    float2 joint=float2(-0.02,fan);
    float2 base=float2(-0.52,0.0);
    float gold=trailThread(markSegment(p,joint,tip),0.028,aa);
    float rear=trailThread(markSegment(p,base,joint),0.015,aa);
    float d=max(y-(0.82-x)*fan/0.84, y-(x+0.52)*fan/0.50);
    float inner=max(y-(0.37-x)*fan*0.47/0.59, y-(x+0.52)*fan*0.47/0.30);
    float hollow=trailFill(d,aa)*(1-trailFill(inner,aa));
    float side=trailThread(markSegment(p,joint,float2(0.26,0)),0.011,aa);
    float glint=trailThread(inner,0.014,aa)*smoothstep(-0.56,-0.33,x);
    float prism=trailFill(0.27-x,aa)+(1-trailFill(y-(0.26-x)*1.3,aa))*0.54;
    float echo=trailThread(markSegment(p,float2(-0.77,0.04),float2(-0.26,fan+0.22)),0.027,aa);
    float shard=trailThread(markSegment(p,float2(-0.61,0.38),float2(-0.44,0.62)),0.018,aa);
    float jewel=veilSpark(q-float2(0.62,0),0.031,aa);
    hot=saturate(0.93*gold+side*0.60+glint*0.5+jewel+0.28*echo);
    float3 glass=lerp(float3(0.46,0.16,0.92),float3(1,0.18,0.60),smoothstep(-0.32,0.27,q.y+0.06*sin(u-t)));
    rgb=lerp(glass,float3(0.38,0.95,1),saturate(prism)*0.40);
    rgb=lerp(rgb,float3(1,0.85,1),hot);
    m=0.66*gold+0.78*rear+0.40*side+0.54*glint+jewel+hollow*(0.22+0.35*prism)
      +echo*(0.44+0.42*breath)+shard*breath+0.26*trailBell(d,0.17);
}

void starRiver(float2 q,float u,float t,float aa,
               out float3 rgb,out float m,out float hot) {
    // Constellation with an eight-point lodestar. The forward ray is the
    // longest. A little tilted orbit disappears behind its incandescent core.
    float2 p=q-float2(0.32,0);
    float2 n=float2(p.x*1.33,p.y);
    float d=length(n);
    float spike=trailThread(abs(n.y)+0.056*abs(n.x),0.021,aa)
                *smoothstep(-0.42,0.05,n.x)*(1-smoothstep(0.17,0.72,n.x));
    float crossStar=veilSpark(n,0.046,aa);
    float2 diag=float2(n.x+n.y,n.y-n.x)*0.707107;
    float inner=veilSpark(diag,0.024,aa);
    float2 ring=float2(n.x+0.33*n.y,1.0*n.y-0.32*n.x);
    float ellipse=length(float2(ring.x,ring.y*2.7));
    float orbit=trailThread(ellipse-0.43,0.014,aa*1.6)*smoothstep(-0.1,0.03,ring.y);
    float a=t*0.68+u*1.12;
    float trail=1-smoothstep(-0.66,0.38,q.x);
    float2 s1=float2(-0.10,0.22+0.04*sin(a));
    float2 s2=float2(-0.39,-0.075);
    float2 s3=float2(-0.75,0.14-0.06*cos(a));
    float link=min(markSegment(q,s1,float2(0.32,0)),min(markSegment(q,s1,s2),markSegment(q,s2,s3)));
    float lines=trailThread(link,0.008,aa);
    float tiny=veilSpark(q-s1,0.015,aa)+veilSpark(q-s2,0.022,aa)+veilSpark(q-s3,0.014,aa);
    float plume=trailBell(q.y-0.127*trail*sin(q.x*4+a),0.075+0.10*trail)
                *smoothstep(-0.91,0.05,q.x)*(1-smoothstep(0.23,0.49,q.x));
    float glow=trailBell(d,0.265);
    hot=saturate(crossStar+inner+spike+0.66*tiny+0.36*glow);
    rgb=lerp(float3(0.23,0.40,1),float3(0.62,0.87,1),saturate(tiny+lines+glow));
    rgb=lerp(rgb,float3(1,0.73,0.30),saturate(1.32*glow+orbit+spike));
    rgb=lerp(rgb,float3(1,0.99,0.86),hot*hot);
    m=crossStar+0.74*inner+spike+0.66*orbit+0.43*lines+tiny+0.46*plume+0.58*glow;
}
