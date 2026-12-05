"""Decode native Havok direction separately from game-specific action semantics.

Engine flags follow hkaiNavMesh::Edge version 8. Action-byte interpretations
remain hypotheses until matched to game code or an observed player traversal.
No decoded edge is automatically authorized for a player.
"""
import math
ENGINE_FLAG_SOURCE='https://raw.githubusercontent.com/Bewolf2/projectanarchy/master/Source/Ai/Pathfinding/NavMesh/hkaiNavMesh.h'
SETUP_SOURCE='https://raw.githubusercontent.com/Bewolf2/projectanarchy/master/Source/Ai/Pathfinding/NavMesh/UserEdge/hkaiUserEdgeUtils.h'
FLAG_NAMES={1:'silhouette',2:'retriangulated',4:'original',8:'legacy_unloaded',16:'user',32:'blocked',64:'external_opposite'}

def edge_direction(flags):
 flags=int(flags)
 if flags&~127:return 'unknown_flags'
 if flags&(1|32):return 'blocked'
 if flags&64:return 'external_unresolved'
 if flags&8:return 'unloaded_unresolved'
 if not flags&16:return 'not_user_edge'
 return 'outgoing'

def setup_direction(value):
 return {0:'blocked',1:'a_to_b',2:'b_to_a',3:'bidirectional'}.get(value,'unknown')

def decode_mesh(mesh):
 vertices=mesh['vertices'];raw=mesh.get('nativeUserEdges',[])
 by_id={(e['file'],e['sourceEdge']):e for e in raw};out=[]
 mean=lambda ids:[sum(vertices[i][j] for i in ids)/len(ids) for j in range(3)]
 for e in raw:
  errors=[];ids=e.get('fromEdge',[]);other=e.get('toEdge')
  if len(ids)!=2 or any(not isinstance(i,int) or not 0<=i<len(vertices) for i in ids):errors.append('invalid_source_vertices')
  if not other or len(other)!=2 or any(not isinstance(i,int) or not 0<=i<len(vertices) for i in other):errors.append('unresolved_target_vertices')
  a=None if errors else mean(ids);b=None if errors else mean(other)
  opposite=by_id.get((e['file'],e['oppositeEdgeRaw']))
  paired=opposite is not None and opposite['oppositeEdgeRaw']==e['sourceEdge'] and opposite['sourceFace']==e.get('targetFace') and opposite.get('targetFace')==e['sourceFace']
  if not paired:errors.append('unresolved_reciprocal_pair')
  direction=edge_direction(e['flags']);data=e.get('edgeData',[]);low=data[0]&255 if len(data)==1 else None
  family='jump_like' if low in (2,18) else 'drop_like' if low in (4,20) else 'unknown'
  height=(data[0]>>8)/10 if family=='drop_like' else None
  delta=b[1]-a[1] if a and b else None
  out.append(dict(id=f"{mesh['map']}:{e['file']}:{e['sourceEdge']}",file=e['file'],edge=e['sourceEdge'],sourceFace=e['sourceFace'],targetFace=e.get('targetFace'),flags=e['flags'],flagNames=[n for f,n in FLAG_NAMES.items() if e['flags']&f],direction=direction,reciprocalPair=paired,oppositeDirection=edge_direction(opposite['flags']) if opposite else None,edgeData=data,**{'from':a,'to':b},verticalDelta=delta,actionHypothesis=family,actionSemantics='unverified',packedDropHeightHypothesis=height,packedHeightError=abs(abs(delta)-height) if height is not None and delta is not None else None,unknownGameModifier=bool(low&16) if low is not None else None,errors=errors,playerApplicability='unverified',plannerEligible=False))
 return out

def validate_native_reference(link,mesh):
 """Even a released local link cannot override a native blocked direction."""
 reference=link.get('nativeEdgeId')
 if reference is None:return
 selected=next((e for e in mesh.get('nativeUserEdges',[]) if f"{mesh['map']}:{e['file']}:{e['sourceEdge']}"==reference),None)
 if selected is None:raise ValueError('Native edge reference missing')
 source=next((s for s in mesh.get('sources',[]) if s['file']==selected['file']),None)
 if not source or source['sha256']!=link.get('nativeSourceSha256'):raise ValueError('Native edge source version changed')
 pair=[e for e in mesh['nativeUserEdges'] if e['file']==selected['file'] and e['sourceEdge'] in (selected['sourceEdge'],selected['oppositeEdgeRaw'])]
 rows=decode_mesh(dict(mesh,nativeUserEdges=pair));edge=next((e for e in rows if e['id']==reference),None)
 if not edge or edge['direction']!='outgoing' or edge['errors']:raise ValueError('Native edge direction/reference is not traversable')
 if any(math.dist(link[k],edge[k])>.05 for k in ('from','to')):raise ValueError('Native traversal endpoints changed')
 if link.get('bidirectional') and edge['oppositeDirection']!='outgoing':raise ValueError('Native one-way edge cannot be reversed')
