"""Specialized generated-collision graph; native Graph and its cache stay intact."""
import json
import math
import pathlib
import sys
import numpy as np
import route_server as native

PROJECT=pathlib.Path(__file__).resolve().parents[3]
sys.path.insert(0,str(PROJECT/'tools/recast-navmesh-baker'))
from support_field import SupportField


class CollisionGraph(native.Graph):
    def __init__(self, path):
        data=json.loads(path.read_text(encoding='utf8'))
        if not data.get('supportField') or data.get('evidence',{}).get('scope')!='collision_verified_walkable_floor':
            raise ValueError('Generated collision graph lacks layer evidence')
        self.support=None
        super().__init__([path])
        _,offset=native.normalize(data['map'],[0,0,0])
        self.support=SupportField(data['supportField'],offset)

    def nearest(self,p,allowed=None,horizontal=1.5,vertical=2.2):
        if self.support is None:return super().nearest(p,allowed,horizontal,vertical)
        _,indices=self.tree.query(p,k=min(256 if allowed else 64,len(self.polys)));best=None
        for i in np.atleast_1d(indices):
            if allowed and not allowed(self.face_maps[i]):continue
            poly=self.v[self.polys[i]]
            for k in range(1,len(poly)-1):
                q=native.closest_tri(p,poly[0],poly[k],poly[k+1]);delta=q-p
                if math.hypot(delta[0],delta[2])>horizontal or abs(delta[1])>vertical:continue
                if not self.support.accepts(p,q):continue
                score=float(delta@delta)
                if best is None or score<best[0]:best=(score,int(i),q)
        return best
