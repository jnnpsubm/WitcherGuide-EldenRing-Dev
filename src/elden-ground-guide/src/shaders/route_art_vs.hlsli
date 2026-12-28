// Trail-only geometry. These kinds are owned by route_visuals.rs.
// Arc length is world-locked. Motion is evaluated per vertex on the GPU.
float3 trailUnit(float3 x, float3 fallback) {
    float q = dot(x, x);
    return q > 1e-8 ? x * rsqrt(q) : fallback;
}

float trailDistanceFade(float dist) {
    float fade = lerp(1, fadeParams.z, saturate((dist - fadeParams.x) / max(fadeParams.y - fadeParams.x,1)));
    return fade * smoothstep(0.35,1.05,dist);
}

PSIn trailVertex(VSIn v, float time) {
    const float tau = 6.2831853;
    PSIn o;
    float kind = v.uv.w;
    float3 pos = v.pos;
    float3 toEye = camPosAndMode.xyz - pos;
    float dist = max(length(toEye), 0.001);
    float3 look = trailUnit(toEye, float3(0,0,-1));
    float fade = trailDistanceFade(dist);
    float3 axis = abs(look.y) > 0.975 ? float3(0,0,1) : float3(0,1,0);
    float3 right = trailUnit(cross(axis,look),float3(1,0,0));
    float3 up = cross(look,right);
    float sizeBoost = 1 + 0.55 * saturate((dist - 9) / 42);
    o.uv=v.uv;
    if (kind < 11.5 || (kind > 16.5 && kind < 19.5) || (kind > 22.5 && kind < 28.5) || (kind > 34.5 && kind < 37.5)) {
        float3 d = v.vel.xyz;
        float3 side = cross(d,look);
        float s = length(side);
        // Keep a useful cross-section head-on, narrow at the singularity.
        side = s > 0.001 ? side / s : right;
        // On a bend pointing at the eye the projected inner radius shrinks
        // quadratically. Thin the veil before adjacent triangles can overlap.
        float width = v.vel.w * sizeBoost * (0.16 + 0.84 * smoothstep(0.08,0.53,s));
        width = max(width, min(v.vel.w, dist * 0.0026));
        pos += side * width * v.uv.y;
        // Interpolate signed metres and width separately so the diagonal
        // of a tapered quad cannot shear the centre line in screen space.
        o.uv.yz=float2(v.uv.y*width,width);
        o.color = float4(v.color.rgb, v.color.a * fade * v.uv.z);
    } else {
        float u = v.uv.z;
        float rnd = frac(sin(floor(u*31.0+kind)*0.8237)*634.294);
        float phase = frac(time*(0.39+0.12*rnd)+rnd*7.9);
        float life = smoothstep(0,0.16,phase)*(1.0-smoothstep(0.63,1.0,phase));
        float angle = time*(1.9+rnd) + rnd*23.0;
        float3 along = v.vel.xyz;
        float3 tint = v.color.rgb;
        float pulse = 0.5+0.5*cos(u*1.14-time*3.1);
        float r = v.color.a*sizeBoost;
        float opacity = life;
        if (kind < 12.5) {
            // Alternating folds, slight banking, two distinct flight paths.
            float fold = sin(time*(9.6+3.0*rnd)+rnd*27);
            float roll = sin(angle)*0.33 + 0.56*(rnd-0.5);
            float3 wing = right*cos(roll)+up*sin(roll);
            float3 spine = up*cos(roll)-right*sin(roll);
            pos += along*phase + right*(0.075*sin(angle)) + up*(0.075*cos(angle*1.24)+0.085*phase);
            pos += r*(wing*v.uv.x*(0.72+0.30*fold)+spine*v.uv.y);
            opacity = (0.56+0.44*life)*(0.80+0.20*pulse);
            // Fade the wrap so a new flight never jumps backwards.
            opacity *= smoothstep(0,0.07,phase)*(1-smoothstep(0.85,1.0,phase));
        } else if (kind < 13.5) {
            // Anchored bloom. Successive flowers open towards the destination.
            float open = pulse*pulse;
            float a = rnd*tau + 0.17*sin(time*1.35+u);
            float2 q = float2(v.uv.x*cos(a)-v.uv.y*sin(a),v.uv.x*sin(a)+v.uv.y*cos(a));
            pos += (right*q.x+up*q.y)*r*(0.62+0.55*open);
            opacity = 0.56+0.44*open;
        } else if (kind < 14.5) {
            float a=angle+phase*2.7;
            float2 q=v.uv.xy*float2(0.45+0.45*abs(cos(a*1.7)),1.0);
            pos += along*phase + up*(0.32*phase+0.035*sin(angle))+right*(0.07*sin(angle));
            pos += r*(right*(q.x*cos(a)-q.y*sin(a))+up*(q.x*sin(a)+q.y*cos(a)));
        } else if (kind < 15.5) {
            pos += along*phase + float3(0,phase*phase*(0.10+0.15*rnd),0);
            pos += right*(0.025*sin(angle))+(right*v.uv.x+up*v.uv.y)*r;
            opacity = life*(0.48+0.52*pow(saturate(0.5+0.5*sin(time*4+rnd*67)),2));
        } else if (kind < 16.5) {
            // Elongated glints aligned to the projected travel vector.
            float3 tangent=along-look*dot(look,along);
            float3 lineDir=trailUnit(tangent,right);
            float3 widthDir=cross(look,lineDir);
            pos += along*phase + float3(0,0.055*phase,0);
            float stretch = 1.0+3.8*saturate(length(tangent));
            pos += r*(lineDir*v.uv.x*stretch+widthDir*v.uv.y*0.75);
        } else {
            // The nose, toe and leaf tip share the local +X axis. Project the
            // actual direction onto the view plane, including ladders and slopes.
            // 38..40 use the spare RGB payload for a quadratic's midpoint
            // offset in world metres. Its analytic derivative steers the nose.
            float3 heading = along;
            float driftSky = 0;
            if (kind > 37.5) {
                float rate = kind < 38.5 ? 0.255 : kind < 39.5 ? 0.39 : 0.44;
                driftSky = frac(time*rate - u*0.153);
                float3 sag = v.color.rgb;
                float k = driftSky;
                pos += along*k + sag*(4.0*k*(1.0-k));
                heading += sag*(4.0-8.0*k);
                tint = kind < 38.5 ? float3(0.52,0.98,0.92) :
                       kind < 39.5 ? float3(0.82,0.43,1) : float3(0.42,0.58,1);
                look = trailUnit(camPosAndMode.xyz-pos,look);
            }
            float3 d = trailUnit(heading,up);
            float3 proj = d-look*dot(look,d);
            float alignment = smoothstep(0.012,0.135,length(proj));
            float3 nose = trailUnit(proj,up);
            float3 wing = cross(look,nose);
            float2 xy = v.uv.xy;
            if (kind < 20.5) {
                // A leaf banks about its midrib. Vary the size of the two faces.
                float twist = sin(u*4.1 + time*2.7);
                float glide = frac(u*0.718 + 0.41*time);
                float roll = 0.22*twist;
                xy.y *= 0.77+0.23*cos(angle);
                xy = float2(xy.x-roll*xy.y,xy.y+roll*xy.x);
                pos += along*glide + float3(0,0.115*sin(glide*3.14159),0);
                opacity = smoothstep(0,0.16,glide)*(1-smoothstep(0.76,1,glide));
            } else if (kind < 21.5) {
                // A planted print lights heel-first. Its world position is fixed.
                float beat = frac(0.58*time-u/4.48);
                float stepLight = smoothstep(0,0.065,beat)*(1-smoothstep(0.11,0.59,beat));
                opacity = 0.51+0.49*stepLight;
                xy.x *= 1.10;
            } else if (kind < 22.5) {
                // Glide, then beat twice. Wing joints and feathers are in the PS.
                float flight = frac(time*0.315 + u*0.235);
                pos += along*flight + float3(0,0.072*sin(6.28318*flight),0);
                opacity = smoothstep(0,0.10,flight)*(1-smoothstep(0.86,1,flight));
                xy.x *= 0.94;
            } else if (kind > 37.5) {
                float beat = 0.5+0.5*cos(3.35*time-1.6*u);
                if (kind < 38.5) {
                    xy.y *= 0.82+0.20*beat;
                    xy.x *= 1.06;
                    pos.y += 0.047*beat;
                } else if (kind < 39.5) {
                    xy.y *= 0.83+0.13*sin(3.3*time-u);
                } else {
                    xy.x *= 1.32;
                    xy.y *= 0.84+0.10*beat;
                }
                dist = length(camPosAndMode.xyz-pos);
                fade = trailDistanceFade(dist);
                opacity = smoothstep(0,0.14,driftSky)*(1-smoothstep(0.8,1,driftSky));
                opacity *= 1-0.77*smoothstep(23,66,dist);
            } else {
                // Stagger the wrap along the arc. A local chord ends before
                // the next bend. Only its positive direction is ever flown.
                float rate = kind < 29.5 ? 0.51 : kind < 30.5 ? 0.29 :
                             kind < 31.5 ? 0.43 : kind < 32.5 ? 0.36 : 0.26;
                float drift = frac(time*rate - u*0.137);
                float swim = sin(3.14*time-u*1.1);
                float glide = drift;
                float lift = 0;
                if (kind < 29.5) {
                    xy.y *= 0.92+0.08*cos(3*time-u);
                } else if (kind < 30.5) {
                    // The bell closes on the power stroke and refills slowly.
                    glide -= 0.044*sin(2*tau*drift);
                    xy.y *= 0.98+0.13*cos(2*tau*drift);
                    lift = 0.044*swim;
                } else if (kind < 31.5) {
                    xy.x *= 1.06;
                } else if (kind < 32.5) {
                    lift = 0.015*sin(8*time-u);
                } else if (kind < 33.5) {
                    glide -= 0.026*sin(2*tau*drift);
                    lift = 0.013*swim;
                } else {
                    xy *= 0.97+0.04*swim;
                }
                pos += along*glide + float3(0,lift,0);
                float lifeMask = smoothstep(0,0.12,drift)*(1-smoothstep(0.82,1,drift));
                // At a distance leave the moving spine as the primary signal.
                opacity = lifeMask*(1-0.77*smoothstep(23,66,dist));
            }
            // Looking straight down a chord leaves no meaningful 2D arrow.
            // Fade only the symbol there. The travelling ribbon remains visible.
            pos += r*(nose*xy.x+wing*xy.y);
            opacity *= alignment;
        }
        o.color=float4(tint,opacity*fade*v.vel.w);
    }
    o.pos=mul(float4(pos,1),viewProj);
    o.viewZ=o.pos.w;
    return o;
}
