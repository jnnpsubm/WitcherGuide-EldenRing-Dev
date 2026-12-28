// Procedural coverage in normalized cross-section / billboard coordinates.
// No textures or additional draw calls. The caller handles depth, HDR and SDR.
float trailBell(float x, float r) {
    float a = x / max(r, 0.0001);
    return exp2(-1.44*a*a);
}
float trailThread(float x, float r, float aa) {
    float w = max(r, aa*0.68);
    return trailBell(x,w) * saturate(1.40*r/w);
}
float trailOval(float2 p, float2 c, float2 scale, float tilt) {
    float2 q = p-c;
    q.x += q.y * tilt;
    return length(q/scale);
}
float trailFill(float sdf, float aa) {
    return 1.0-smoothstep(-aa,aa,sdf);
}
#include "route_emblems.hlsli"
#include "route_tales.hlsli"
#include "route_veil.hlsli"

void trailShade(PSIn i, float t, out float3 rgb, out float alpha, out float hdrBoost) {
    float kind = i.uv.w;
    float2 q = i.uv.xy;
    float u = q.x;
    bool ribbon = trailIsRibbon(kind);
    float v = ribbon ? q.y / max(i.uv.z,0.0001) : q.y;
    float3 tint = i.color.rgb;
    float aa = clamp(fwidth(v),0.003,0.65);
    float m = 0;
    float hot = 0;
    float r2 = dot(q,q);
    float3 ivory = float3(1.0,0.963,0.78);
    rgb = tint;
    float du = clamp(fwidth(q.x),0.0001,1.0);
    float pixel = clamp(0.65*max(fwidth(q.x),fwidth(q.y)),0.004,0.28);
    [branch] if (kind > 34.5) {
        [branch] if (ribbon) veilRibbon(kind,u,v,aa,du,t,rgb,m,hot);
        else if (kind < 38.5) cloudRay(q,i.uv.z,t,pixel,rgb,m,hot);
        else if (kind < 39.5) mirrorRift(q,i.uv.z,t,pixel,rgb,m,hot);
        else starRiver(q,i.uv.z,t,pixel,rgb,m,hot);
    } else if (kind > 22.5) {
        [branch] if (ribbon) taleLine(kind,u,v,aa,t,rgb,m,hot);
        else taleMark(kind,q,i.uv.z,t,pixel,rgb,m,hot);
    } else if (kind > 16.5) {
        if (ribbon) emblemLine(kind,u,v,aa,t,rgb,m,hot);
        else if (kind < 20.5) giltLeaf(q,i.uv.z,t,pixel,rgb,m,hot);
        else if (kind < 21.5) spiritPrint(q,i.uv.z,t,pixel,rgb,m,hot);
        else stormHawk(q,i.uv.z,t,pixel,rgb,m,hot);
    } else if (kind < 9.5) {
        // Winds of Grace. Separate hairlines gather, thin out and separate
        // again. The crest has a short leading edge and a much longer wake.
        float drift = u*0.63 - t*1.14;
        float center = 0.083*sin(drift)+0.029*sin(1.96*u-1.6*t);
        float fan = 0.14+0.12*sin(0.82*u-0.8*t)+0.058*cos(drift*1.53);
        float y = v-center;
        float gust=frac(0.112*u-0.275*t);
        float crest = smoothstep(0.06,0.79,gust)*(1-smoothstep(0.79,0.96,gust));
        float a = trailThread(y,0.045,aa);
        float b = trailThread(y-fan-0.038*sin(u*1.8-2.7*t),0.024,aa);
        float c = trailThread(y+0.65*fan+0.09*cos(drift),0.029,aa);
        float d = trailThread(y-0.37-0.15*sin(0.52*u-1.05*t),0.017,aa);
        float e = trailThread(y+0.31+0.12*cos(u*0.41-0.94*t),0.014,aa);
        float veil=trailBell(y,0.30)+0.38*trailBell(y-fan,0.40);
        float grain=0.80+0.20*sin(88*y+1.6*u-4.1*t+4*sin(drift))*saturate(1-aa*18);
        // The small filaments dissolve independently in long, soft gusts.
        float wisps=0.5+0.5*sin(2.6*u-5.2*t+1.1*cos(drift));
        float eddy=0.5+0.5*cos(1.53*u-3.68*t+0.84*sin(1.62*u-t));
        float sail=y-0.18*sin(u*0.91-1.8*t)-0.25*wisps;
        float plume=(trailThread(sail,0.023,aa)+0.45*trailThread(sail-0.07,0.028,aa))
                    *wisps*eddy;
        float strands=a*(0.61+0.20*eddy)+b*(0.20+0.55*wisps)+c*(0.18+0.35*eddy)
                      +(d*eddy+e*wisps)*(0.14+0.39*crest)+0.49*plume;
        hot=saturate(strands*(0.66+0.76*crest));
        m=(strands*(0.61+0.61*crest)*grain+veil*(0.085+0.14*crest)
          +0.20*trailBell(y,0.126)+0.10*trailBell(sail,0.16)*wisps)*(1-smoothstep(0.65,1,abs(v)));
        float3 honey = tint.g<0.63 ? float3(1,0.39,0.055) : float3(0.98,0.72,0.275);
        rgb=lerp(honey,ivory,min(0.96, hot*1.05));
    } else if (kind < 10.5) {
        // A cool silver wake, with two narrow intermittent caustics.
        float wave=u*1.23-t*2.15;
        float y=v-0.092*sin(wave);
        float pulse=pow(saturate(0.5+0.5*cos(wave)),4);
        float bow=0.12+0.23*sin(u*1.64-t*1.88);
        float strand=trailThread(y,0.055,aa);
        float echo=trailThread(y-bow,0.022,aa)+trailThread(y+0.9*bow,0.026,aa);
        hot=saturate(strand*(0.58+0.6*pulse)+echo*0.16);
        m=strand*0.64+echo*(0.26+0.26*pulse)+trailBell(y,0.42)*(0.21+0.18*pulse);
        rgb=lerp(lerp(float3(0.30,0.22,0.82),tint,trailBell(y,0.26)),float3(0.86,1,1),hot);
    } else if (kind < 11.5) {
        // A warm brush stroke, lacquer edge below a fine gold spine.
        float wave=u*1.14-t*3.1;
        float pulse=pow(saturate(0.5+0.5*cos(wave)),3);
        float y=v+0.055*cos(wave);
        float brush=y+0.14*sin(wave*1.53)+0.05*cos(u*3.8-t*3);
        float wax=trailBell(brush,0.18+0.08*cos(u*2.35-t*2.1));
        float cut=trailThread(y,0.045,aa);
        float trim=trailThread(brush-0.19,0.018,aa);
        hot=saturate(cut*(0.63+0.45*pulse)+trim*0.52);
        m=0.60*wax+0.27*trailBell(brush,0.43)+0.78*cut+0.34*trim;
        rgb=lerp(float3(0.55,0.024,0.084),float3(1,0.25,0.078),wax);
        rgb=lerp(rgb, float3(1,0.87,0.41), hot);
    } else if (kind < 12.5) {
        // Paired upper and lower wings, scalloped penumbra, veins and eyespots.
        float2 p=float2(abs(q.x),q.y);
        float a=trailOval(p,float2(0.405,0.27),float2(0.295,0.460),-0.63);
        float b=trailOval(p,float2(0.294,-0.232),float2(0.232,0.293),0.26);
        float angle=atan2(p.y+0.02,max(p.x,0.001));
        float edge=min(a,b)+0.049*sin(19*angle);
        float silhouette=trailFill(edge-1.0,aa*2.6);
        float rim=trailBell(edge-0.92,0.075);
        float veins=trailBell(sin(10.0*angle+0.34*p.x),0.155);
        float eye=trailBell(length(p-float2(0.54,0.36))-0.052,0.024);
        float body=trailBell(p.x,0.038)*trailBell(q.y,0.34);
        float halo=exp2(-3.3*r2);
        hot=saturate(rim*0.89+veins*0.43+eye+body);
        rgb=lerp(float3(0.32,0.23,0.90),float3(0.31,0.91,1.0),saturate(0.60+p.y-p.x*0.36));
        rgb=lerp(rgb,float3(0.94,1,1),hot);
        m=silhouette*(0.78+0.22*hot)+0.42*halo+body;
    } else if (kind < 13.5) {
        // An opening carmine corolla. Two offset whorls, gilded stamens.
        float r=length(q);
        float a=atan2(q.y,q.x+0.00001);
        float petals=0.5+0.5*cos(6*a-2.5*r);
        float outer=0.25+0.54*petals;
        float inner=0.32+0.23*cos(6*a+2.35-1.84*r);
        float rim=trailBell(r-outer,0.035);
        float lip=trailBell(r-inner,0.037);
        float discs=trailFill(r-outer,aa)+0.58*trailFill(r-inner,aa);
        float stamen=trailBell(r-0.33-0.08*cos(12*a),0.045)*pow(saturate(0.5+0.5*cos(12*a)),3);
        hot=saturate(stamen+trailBell(r,0.20)+lip*0.5+rim*0.25);
        rgb=lerp(float3(0.79,0.018,0.115),float3(1.0,0.30,0.115),petals);
        rgb=lerp(rgb,float3(1,0.91,0.46),hot);
        m=0.81*discs+0.65*hot+0.24*exp2(-3.3*r2)+0.52*rim;
    } else if (kind < 14.5) {
        float x=q.x+0.27*q.y*q.y;
        float petal=length(float2(x/(0.30+0.105*q.y),q.y*1.38));
        float rim=trailBell(petal-0.91,0.092);
        hot=saturate(0.56+0.54*q.y+rim*0.41);
        m=trailFill(petal-1.0,aa*2.2)+0.29*exp2(-4.3*r2);
        rgb=lerp(float3(0.8,0.005,0.083),float3(1,0.76,0.18),hot*hot);
    } else if (kind < 15.5) {
        // No coincident white sprite sheet. Keep the dust sparse and tinted.
        float spot=exp2(-54*r2);
        float thin=exp2(-30*abs(q.x)-4*abs(q.y))+exp2(-4*abs(q.x)-30*abs(q.y));
        hot=saturate(spot+thin*0.38);
        rgb=lerp(tint, tint.b>0.8 ? float3(0.91,1,1) : ivory, hot);
        m=spot+0.61*thin+0.48*exp2(-5.3*r2);
    } else {
        float2 p=float2(q.x,q.y+0.115*q.x*q.x);
        float falloff=smoothstep(-1.0,0.48,p.x)*(1-smoothstep(0.48,0.88,p.x));
        hot=trailBell(p.y,0.115)*falloff;
        m=hot+0.34*trailBell(p.y,0.40)*falloff;
        rgb=lerp(tint,ivory,hot);
    }
    float boundary = ribbon ? 1 : 1-smoothstep(0.81,1,max(abs(q.x),abs(q.y)));
    alpha=saturate(m)*i.color.a*boundary;
    hdrBoost=0.84+0.91*hot;
}
