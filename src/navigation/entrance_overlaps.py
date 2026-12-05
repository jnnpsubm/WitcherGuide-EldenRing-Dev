"""Join coincident native floors at a registered interior entrance.

Overlapping polygons need not share boundary edges. No horizontal gap is
inferred and the existing six-metre entrance neighbourhood is not enlarged.
"""
import math
import numpy as np

def connect(graph, interior, anchor):
    anchor=np.asarray(anchor,float); candidates=[]
    for face in graph.tree.query_ball_point(anchor,12):
        mid=graph.face_maps[face]
        if mid!=interior and not mid.startswith(('m60_','m61_')): continue
        poly=graph.v[graph.polys[face]]
        normal=np.cross(poly[1]-poly[0],poly[2]-poly[0])
        if abs(normal[1])/max(np.linalg.norm(normal),1e-9)<math.cos(math.radians(50)): continue
        other=(lambda m:m.startswith(('m60_','m61_'))) if mid==interior else (lambda m:m==interior)
        for point in poly:
            if np.linalg.norm((point-anchor)[[0,2]])>6 or abs(point[1]-anchor[1])>1.25: continue
            hit=graph.nearest(point,other,horizontal=.002,vertical=.03)
            if hit is None or graph.component_labels[face]==graph.component_labels[hit[1]]: continue
            target=graph.v[graph.polys[hit[1]]]
            n=np.cross(target[1]-target[0],target[2]-target[0])
            if abs(n[1])/max(np.linalg.norm(n),1e-9)<math.cos(math.radians(50)): continue
            candidates.append((float(np.linalg.norm(point-anchor)),face,hit[1],point,hit[2]))
    connected=set()
    for _,a,b,p,q in sorted(candidates,key=lambda x:x[0]):
        pair=tuple(sorted((int(graph.component_labels[a]),int(graph.component_labels[b]))))
        if pair in connected: continue
        connected.add(pair)
        for u,v,start,end in ((a,b,p,q),(b,a,q,p)):
            graph.static_edges.setdefault(u,[]).append((v,dict(id='native-floor-overlap:'+interior,
                kind='entrance',**{'from':start.tolist(),'to':end.tolist()},
                evidence='Registered entrance; coincident native standable polygons, horizontal <=2mm, vertical <=3cm')))
    return len(connected)
