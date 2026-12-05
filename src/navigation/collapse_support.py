"""Exclude a missing, asset-owned walking surface without closing the room underneath it."""
import math
import numpy as np


def _clipped_range(a,b,low,high):
    lo,hi=0.,1.
    for x,y,minimum,maximum in zip(a,b,low,high):
        delta=y-x
        if abs(delta)<1e-10:
            if x<minimum or x>maximum:return None
            continue
        p,q=sorted(((minimum-x)/delta,(maximum-x)/delta))
        lo,hi=max(lo,p),min(hi,q)
        if lo>hi:return None
    return lo,hi


def _surfaces(triangles):
    tri=np.asarray(triangles,dtype=float).reshape(-1,3,3)
    a=tri[:,0];ab=tri[:,1]-a;ac=tri[:,2]-a
    det=ab[:,0]*ac[:,2]-ab[:,2]*ac[:,0]
    good=np.abs(det)>1e-8
    return a[good],ab[good],ac[good],det[good]


def _supported(p,surface):
    a,ab,ac,det=surface
    x=p[0]-a[:,0];z=p[2]-a[:,2]
    u=(x*ac[:,2]-z*ac[:,0])/det;v=(ab[:,0]*z-ab[:,2]*x)/det
    eligible=(u>=-1e-5)&(v>=-1e-5)&(u+v<=1.00001)
    return bool(np.any(eligible & (np.abs(a[:,1]+u*ab[:,1]+v*ac[:,1]-p[1])<=.55)))


_cache={}
def blocked(root,req,result):
    if not result or result.get('state')!='ready':return False
    import route_server as rs
    registry=root.parent/'guides/collapse-floors.json'
    if not registry.is_file():return False
    points=result.get('points') or ()
    for row in rs._json_cached(registry).get('observedFloors',()):
        if row.get('map')!=result.get('map') or not row.get('supportMask'):continue
        flag=str(row['destroyedFlag']);flags=req.get('openEntranceFlags') or ()
        if '!'+flag in flags and flag not in flags:continue
        mask=registry.parent/row['supportMask'];stamp=mask.stat().st_mtime_ns
        cache_key=(str(mask),stamp)
        if cache_key not in _cache:
            data=rs._json_cached(mask)
            if data['map']!=row['map'] or data['entity'] not in row.get('entities',()):raise ValueError('Collapse surface identity mismatch')
            _cache.clear()
            _cache[cache_key]=(_surfaces(data['slab']),_surfaces(data['independent']))
        slab,other=_cache[cache_key]
        low=list(row['slabBox']['min']);high=list(row['slabBox']['max']);low[1]-=.55;high[1]+=.55
        for a,b in zip(points,points[1:]):
            interval=_clipped_range(a,b,low,high)
            if interval is None:continue
            t0,t1=interval;count=max(1,math.ceil((t1-t0)*math.dist(a,b)/.20))
            for i in range(count+1):
                t=t0+(t1-t0)*i/count;p=[x+t*(y-x) for x,y in zip(a,b)]
                if _supported(p,slab) and not _supported(p,other):return True
    return False
