"""Read evidence-backed local passages for the current ERNav prototype (directed only)."""
import json
import math
from pathlib import Path


def load(directory):
    passages = []
    for path in sorted(Path(directory).glob('*.json')):
        document = json.loads(path.read_text(encoding='utf8'))
        if document.get('schemaVersion') != 1 or document.get('map') != path.stem:
            raise ValueError(f'Bad local passage registry: {path}')
        ids = set()
        for row in document['passages']:
            points = row.get('points') or []
            if (row.get('id') in ids or not row.get('id') or row.get('map') != path.stem
                    or row.get('bidirectional') is not False or row.get('evidenceTier') != 'observed_forward'
                    or not row.get('source') or not row.get('recorder') or not row.get('observedSequence')
                    or not 2 <= len(points) <= 128 or row.get('segmentKinds') != ['walk_gap'] * (len(points)-1)):
                raise ValueError(f'Incomplete direction or source record in {path}: {row.get("id")}')
            if not all(isinstance(p,list) and len(p)==3 and all(isinstance(v,(int,float)) and math.isfinite(v) for v in p) for p in points):
                raise ValueError('Invalid local passage coordinates: '+row['id'])
            ids.add(row['id'])
            passages.append(row)
    return passages
