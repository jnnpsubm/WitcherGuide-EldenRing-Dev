"""Finite static-exposure preference, not an aggro/visibility/safety oracle."""
import math
import numpy as np
from scipy.spatial import cKDTree

def static_exposure(points,actors,radius=14.,height_band=3.5):
 if not len(points) or not actors:return np.zeros(len(points))
 enemies=np.asarray([a['position'] for a in actors],dtype=float)
 tree=cKDTree(enemies[:,[0,2]]);dist,ids=tree.query(np.asarray(points)[:,[0,2]],k=min(12,len(enemies)),distance_upper_bound=radius)
 if dist.ndim==1:dist=dist[:,None];ids=ids[:,None]
 valid=np.isfinite(dist);ids=np.minimum(ids,len(enemies)-1)
 delta=np.asarray(points)[:,None,:]-enemies[ids]
 valid&=np.abs(delta[:,:,1])<height_band
 facing=np.ones(dist.shape)
 yaw=np.asarray([math.radians(a['yaw']) if a.get('yaw') is not None else float('nan') for a in actors])[ids]
 along=(delta[:,:,0]*np.sin(yaw)+delta[:,:,2]*np.cos(yaw))/np.maximum(dist,.1)
 facing+=np.where(np.isfinite(yaw),np.maximum(0,along)*.75,0)
 proximity=np.maximum(0,1-np.where(valid,dist,radius)/radius)**2
 vertical=np.maximum(0,1-np.abs(delta[:,:,1])/height_band)
 return np.minimum(2.,np.sum(proximity*vertical*facing,axis=1))
