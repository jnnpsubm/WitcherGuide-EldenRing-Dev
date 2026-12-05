"""Rotation-invariant support tests for the player's circular footprint."""
import math
import numpy as np

def stable(probes):
    if not probes or not probes[0]:return False
    if len(probes)==5: # Previously stored cardinal probes: +x,-x,+z,-z.
        return bool((probes[1]and probes[2])or(probes[3]and probes[4]))
    if len(probes)!=17:return False
    return any(probes[1+i]and probes[9+i]for i in range(8))

def floor_probes(vertices,point,radius,ray_hits,max_slope=50):
    offsets=[(0,0)]+[(radius*math.cos(i*math.pi/8),radius*math.sin(i*math.pi/8))for i in range(16)]
    normal=np.cross(vertices[:,1]-vertices[:,0],vertices[:,2]-vertices[:,0])
    walkable=np.abs(normal[:,1])/np.maximum(np.linalg.norm(normal,axis=1),1e-9)>=math.cos(math.radians(max_slope))
    floor=vertices[walkable]
    return [bool(ray_hits(np.asarray(point)+[dx,.4,dz],np.array([0,-.8,0]),floor).any())for dx,dz in offsets]
