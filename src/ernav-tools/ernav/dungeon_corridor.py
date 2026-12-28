"""Produce an offline, metric-cost singleton dungeon corridor; all arc types retain their source geometry."""
import math
import numpy as np
from scipy.sparse import csr_matrix
from scipy.sparse.csgraph import dijkstra

from audit_baked_dungeons import Y_GUIDES
from door_gates import crosses_door
from lift_shafts import footprint


def detail(edge, reverse):
    row=edge.row
    if edge.kind in ('transport','waygate'):
        # A future transport stage can terminate at the entry. Never draw across a teleport.
        return None
    if edge.kind=='lift' and row.get('rideGeometry'):
        line=row['rideGeometry'];kinds=row['rideKinds']
    elif edge.kind=='trace_lift':
        line=row['points']
        bstate=row.get('boardingState','a')
        kinds=row.get('segmentKinds') or ['lift_'+bstate]*(len(line)-1)
    elif edge.kind=='lift':
        fp=footprint(Y_GUIDES.parents[3],row)
        a,b=edge.start,edge.end
        x,z=fp['center'] if fp else (0.5*(a[0]+b[0]),0.5*(a[2]+b[2]))
        line=[a,[x,a[1],z],[x,b[1],z],b]
        kinds=['walk','lift_a','walk']
    else:
        line=row.get('points') or [edge.start,edge.end]
        default={'ladder':'ladder','door':'walk','cyclic':'lift_b'}.get(edge.kind,row.get('kind','walk_gap'))
        kinds=row.get('segmentKinds') or [default]*(len(line)-1)
    if len(kinds)!=len(line)-1:raise ValueError('Mismatched authored actions: '+row['id'])
    if reverse:
        line=line[::-1]
        kinds=['lift_b' if k=='lift_a' else ('lift_a' if k=='lift_b' else k) for k in kinds[::-1]]
    return np.asarray(line,float),list(kinds),row['id']


def _clamp_in_poly(b, offset, poly, pt, inset=0.05):
    w = np.asarray(pt, float) + offset
    if hasattr(b, 'clamp_in_poly_world'):
        cw = b.clamp_in_poly_world(poly, float(w[0]), float(w[1]), float(w[2]), inset=inset)
        return np.asarray(cw, float) - offset
    x0, x1 = float(b.rx0[poly]), float(b.rx1[poly])
    z0, z1 = float(b.rz0[poly]), float(b.rz1[poly])
    ix = min(inset, max(0.0, (x1 - x0) * 0.25))
    iz = min(inset, max(0.0, (z1 - z0) * 0.25))
    wx = min(max(float(w[0]), x0 + ix), x1 - ix)
    wz = min(max(float(w[2]), z0 + iz), z1 - iz)
    floor = b.floor_at(wx, float(w[1]), wz, up=1.5, down=1.5)
    if floor is None:
        floor = b.floor_at(wx, float(b.cy[poly]), wz, up=1.5, down=1.5)
    wy = float(b.cy[poly]) if floor is None else float(floor)
    return np.array([wx, wy, wz], float) - offset


def _in_bounds(pt, bnd):
    if not isinstance(bnd, dict) or 'min' not in bnd or 'max' not in bnd:
        return False
    mn, mx = bnd['min'], bnd['max']
    return all(float(mn[k]) <= float(pt[k]) <= float(mx[k]) for k in range(3))


def corridor(mesh,request,*,exclude_codes=(),_staged_warp=False):
    start,end=mesh.snap([request['start'],request['target']],1.5)
    if start<0:
        start=int(mesh.snap([request['start']],1.90)[0])
    if end<0:
        end=int(mesh.snap([request['target']],1.90)[0])
    if start<0:return dict(state='off_mesh',points=[],actions=[])
    closed,blocked=mesh.base_barriers(request)
    _,scoped,general,_=mesh.scenario(request)
    used=np.flatnonzero(~blocked)
    src=mesh.src[used];dst=mesh.dst[used];nbase=len(mesh.src);nwalk=nbase-mesh.ledges_used
    cost=np.linalg.norm(mesh.centres[src]-mesh.centres[dst],axis=1)
    is_ledge=used>=nwalk
    if is_ledge.any():
        anchor=mesh.ledge_anchors[used[is_ledge]-nwalk]
        cost[is_ledge]=(np.linalg.norm(mesh.centres[src[is_ledge]]-anchor[:,0],axis=1)+
                        np.linalg.norm(anchor[:,0]-anchor[:,1],axis=1)+
                        np.linalg.norm(anchor[:,1]-mesh.centres[dst[is_ledge]],axis=1))
    pairs={id(e):tuple(map(int,ab)) for e,ab in zip(mesh.links,mesh.pairs)}
    extras=[];a_list=[];b_list=[];weight=[]
    for a,b,e in general+scoped.get(request['goalId'],[]):
        rev=pairs[id(e)]!=(a,b)
        data=detail(e,rev)
        if data is None:continue
        points,kinds,name=data
        allowed=(request.get('policy') or {}).get('allowedTransitions')
        if allowed is not None and any(k not in allowed and k!='walk' for k in kinds):continue
        extras.append(data);a_list.append(a);b_list.append(b)
        weight.append(math.dist(mesh.centres[a],points[0])+np.linalg.norm(np.diff(points,axis=0),axis=1).sum()+math.dist(mesh.centres[b],points[-1]))
    src=np.r_[src,np.asarray(a_list,dtype=np.int32)];dst=np.r_[dst,np.asarray(b_list,dtype=np.int32)]
    cost=np.r_[cost,weight];code=np.r_[used,nbase+np.arange(len(extras))]
    if len(exclude_codes):
        keep=~np.isin(code,list(exclude_codes))
        src,dst,cost,code=src[keep],dst[keep],cost[keep],code[keep]
    # A pool can contain parallel walk, ledge and authored arcs between the same two polygons.
    # Pick the shortest actual arc; CSR's default duplicate summation would change both cost and witness.
    order=np.lexsort((code,cost,dst,src));src,dst,cost,code=src[order],dst[order],cost[order],code[order]
    unique=np.r_[True,(src[:-1]!=src[1:])|(dst[:-1]!=dst[1:])] if len(src) else np.empty(0,dtype=bool)
    src,dst,cost,code=src[unique],dst[unique],np.maximum(cost[unique],.001),code[unique]
    graph=csr_matrix((cost,(src,dst)),shape=(mesh.block.n,mesh.block.n))
    distances,parent=dijkstra(graph,directed=True,indices=int(start),return_predecessors=True)
    if end<0 or not np.isfinite(distances[end]):
        # Check alternative reachable floor polygons within <=1.65m horizontal & <=1.65m vertical (never across a closed door)
        b_blk=mesh.block;tw=np.asarray(request['target'],float)+mesh.offset;tl=np.asarray(request['target'],float)
        reach_mask=np.isfinite(distances)
        if reach_mask.any():
            dx_r=np.maximum(0.0,np.maximum(b_blk.rx0-tw[0],tw[0]-b_blk.rx1))
            dz_r=np.maximum(0.0,np.maximum(b_blk.rz0-tw[2],tw[2]-b_blk.rz1))
            cand_p=np.flatnonzero(reach_mask&(np.hypot(dx_r,dz_r)<=1.65)&(np.abs(b_blk.cy-tw[1])<=2.0))
            best_alt=-1;best_err=999.0
            for cp in cand_p:
                cp_i=int(cp)
                cl_p=_clamp_in_poly(b_blk,mesh.offset,cp_i,tl,inset=0.05)
                err3=math.dist(cl_p,tl)
                if err3<=1.90 and err3<best_err and not any(crosses_door(cl_p,tl,d) for d in closed):
                    best_err=err3;best_alt=cp_i
            if best_alt>=0:
                end=best_alt
        # Staged same-map waygate / encounter warp: route cleanly to warp entry (never draw across a teleport)
        if not _staged_warp and (end<0 or not np.isfinite(distances[end])):
            gid=str(request.get('goalId') or '')
            for a_w,b_w,e_w in general+scoped.get(gid,[]):
                if e_w.kind not in ('waygate','transport') or a_w<0 or not np.isfinite(distances[a_w]):
                    continue
                rw=e_w.row
                match_goal=gid and gid in (rw.get('goalIds') or ())
                match_bounds=_in_bounds(request['start'],rw.get('sourceBounds')) and _in_bounds(request['target'],rw.get('destinationBounds'))
                if match_goal or match_bounds:
                    sub_req=dict(request,target=[float(v) for v in e_w.start])
                    sub_res=corridor(mesh,sub_req,exclude_codes=exclude_codes,_staged_warp=True)
                    if sub_res.get('state')=='offline_corridor_candidate' and not sub_res.get('missingFloorSamples'):
                        sub_res['stagedWarpId']=rw.get('id')
                        return sub_res
    if end<0:return dict(state='off_mesh',points=[],actions=[])
    if not np.isfinite(distances[end]):return dict(state='disconnected',points=[],actions=[])
    path=[int(end)]
    while path[-1]!=start:path.append(int(parent[path[-1]]))
    path.reverse()
    b=mesh.block
    line=[list(request['start'])];kinds=[];action_ids=[];arc_codes=[];missing=[];warnings=[];action=None
    def add(point,kind,name=None):
        point=[float(v) for v in point]
        if math.dist(line[-1],point)<.001:return
        line.append(point);kinds.append(kind);action_ids.append(name);arc_codes.append(action)
    def walk(point):
        a=np.array(line[-1]);bpt=np.asarray(point,float)
        steps=max(1,int(np.ceil(np.linalg.norm((a-bpt)[[0,2]])/.5)))
        for i in range(1,steps+1):
            p=a+(bpt-a)*i/steps;w=p+mesh.offset
            floor=b.floor_at(*w,up=1.25,down=1.25)
            if floor is None:
                # Sub-voxel capsule nudge (<=0.31m within 0.40m player capsule) when straight interpolation grazes a 1-cell rail/triangle boundary
                nudged=False
                for ox_n,oz_n in ((0.16,0.0),(-0.16,0.0),(0.0,0.16),(0.0,-0.16),(0.28,0.0),(-0.28,0.0),(0.0,0.28),(0.0,-0.28),(0.22,0.22),(0.22,-0.22),(-0.22,0.22),(-0.22,-0.22)):
                    fn=b.floor_at(float(w[0])+ox_n,float(w[1]),float(w[2])+oz_n,up=0.85,down=0.85)
                    if fn is not None:
                        p_try=np.array([float(p[0])+ox_n,fn-mesh.offset[1],float(p[2])+oz_n],float)
                        if not any(crosses_door(line[-1],p_try,d) for d in closed):
                            p=p_try;nudged=True;break
                if not nudged:missing.append(p.round(3).tolist())
            else:p[1]=floor-mesh.offset[1]
            add(p,'walk')
    # If start was snapped across a capsule margin (e.g. grace base), step onto path[0]'s walkable floor first.
    if b.floor_at(*(np.asarray(request['start'], float) + mesh.offset), up=.9, down=.9) is None:
        add(_clamp_in_poly(b, mesh.offset, path[0], request['start'], inset=0.05), 'walk')
    for u,v in zip(path,path[1:]):
        begin=graph.indptr[u];idx=begin+np.searchsorted(graph.indices[begin:graph.indptr[u+1]],v)
        if graph.indices[idx]!=v:raise RuntimeError('Arc disappeared during extraction')
        action=int(code[idx])
        if action<nwalk:
            x0,x1=max(b.rx0[u],b.rx0[v]),min(b.rx1[u],b.rx1[v]);z0,z1=max(b.rz0[u],b.rz0[v]),min(b.rz1[u],b.rz1[v])
            if x0>x1+.01 or z0>z1+.01:warnings.append(dict(reason='non_touching_base_adjacency',polygons=[u,v]))
            portal=np.array([(x0+x1)/2,(b.cy[u]+b.cy[v])/2,(z0+z1)/2])-mesh.offset
            # Stay strictly inside half-open voxel rect [rx0,rx1)x[rz0,rz1) of u, then cross cleanly into v.
            walk(_clamp_in_poly(b, mesh.offset, u, portal, inset=0.02))
            add(_clamp_in_poly(b, mesh.offset, v, portal, inset=0.02), 'walk')
        else:
            if action<nbase:
                j=action-nwalk;points=mesh.ledge_anchors[j]
                kind={'drop':'drop','jump_up':'step_jump','jump_gap':'jump'}.get(mesh.ledge_kind[j],str(mesh.ledge_kind[j]))
                segments=[kind];name='baked:'+str(j)
            else:points,segments,name=extras[action-nbase]
            start_w = np.asarray(points[0], float) + mesh.offset
            in_u = (b.rx0[u] + 0.01 <= float(start_w[0]) <= b.rx1[u] - 0.01) and (b.rz0[u] + 0.01 <= float(start_w[2]) <= b.rz1[u] - 0.01)
            if not in_u or b.floor_at(*start_w, up=.9, down=.9) is None:
                walk(_clamp_in_poly(b, mesh.offset, u, points[0], inset=0.05))
                add(points[0], 'walk', name)
            else:
                walk(points[0]);add(points[0],'walk',name)
            for p,k in zip(points[1:],segments):add(p,k,name)
            end_w = np.asarray(points[-1], float) + mesh.offset
            in_v = (b.rx0[v] + 0.01 <= float(end_w[0]) <= b.rx1[v] - 0.01) and (b.rz0[v] + 0.01 <= float(end_w[2]) <= b.rz1[v] - 0.01)
            if not in_v or b.floor_at(*end_w, up=.9, down=.9) is None:
                add(_clamp_in_poly(b, mesh.offset, v, points[-1], inset=0.05), 'walk')
    action=None
    tgt_pt = np.asarray(request['target'], float)
    clamped_tgt = _clamp_in_poly(b, mesh.offset, path[-1], tgt_pt, inset=0.05)
    walk(clamped_tgt)
    if math.dist(clamped_tgt, tgt_pt) > 0.02 and b.floor_at(*(tgt_pt + mesh.offset), up=.9, down=.9) is not None:
        a_tail = np.asarray(line[-1], float)
        n_tail = max(1, int(np.ceil(np.linalg.norm((a_tail - tgt_pt)[[0, 2]]) / .5)))
        if all(b.floor_at(*(a_tail + (tgt_pt - a_tail) * k / n_tail + mesh.offset), up=1.25, down=1.25) is not None for k in range(1, n_tail + 1)):
            walk(tgt_pt)
    pts=np.asarray(line)
    crossed=[dict(door=d['id'],segment=i) for d in closed for i,(p,q) in enumerate(zip(pts,pts[1:])) if crosses_door(p,q,d)]
    if crossed:
        if len(exclude_codes) < 8:
            bad_arcs = []
            for item in crossed:
                seg_i = item['segment']
                if 0 <= seg_i < len(arc_codes):
                    ac = arc_codes[seg_i]
                    if ac is not None and ac not in exclude_codes and ac not in bad_arcs:
                        bad_arcs.append(ac)
            if bad_arcs:
                return corridor(mesh, request, exclude_codes=(*exclude_codes, *bad_arcs))
        return dict(state='closed_door_conflict',points=[],actions=[],polygonPath=path,closedDoorCrossings=crossed,
                    rejectedDiagnosticLine=pts.round(4).tolist(),readyForDrawing=False)
    return dict(state='offline_corridor_candidate',points=pts.round(4).tolist(),segmentKinds=kinds,readyForDrawing=False,
                segmentSource=action_ids,segmentArc=arc_codes,polygonPath=path,graphCostMeters=round(float(distances[end]),3),
                polylineMeters=round(float(np.linalg.norm(np.diff(pts,axis=0),axis=1).sum()),3),
                endError=round(math.dist(line[-1],request['target']),4),missingFloorSamples=missing,
                geometryWarnings=warnings,closedDoors=[r['id'] for r in closed])
