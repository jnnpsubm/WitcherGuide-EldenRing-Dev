"""Marker-only legacy records are not evidence for a usable grace warp."""

def handoff_instruction(handoff, request):
    if not str(handoff.get('id', '')).startswith('marker.'):
        return handoff['instruction']
    message = handoff.get('entryInstruction') or (
        '本目标完整通路尚未核实；当前目标标记仅供定位。'
        '请按本段入区指引接近，靠近后会尝试本地导航。'
    )
    # The old marker generator picked a grace by straight distance, without
    # proving activation, its floor, or a connecting path. Even a lit grace
    # cannot turn that unsupported suggestion into a verified travel route.
    flag = handoff.get('referenceGraceFlag')
    name = handoff.get('referenceGraceName')
    if flag and name:
        known = set(request.get('openEntranceFlags') or [])
        if '!' + flag in known:
            message += f'「{name}」赐福尚未激活，不能传送到那里。'
        elif flag not in known:
            message += f'「{name}」赐福的激活状态尚未确认，暂不作为传送建议。'
        else:
            message += f'「{name}」已激活，但本记录未验证它到目标的完整进出通路。'
    return message
