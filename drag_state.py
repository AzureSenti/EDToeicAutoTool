"""Keep drag placement and the site's task completion evidence separate."""

import hashlib
import json
import re


def clean_text(value):
    return ' '.join(str(value).split())


def drag_context(snapshot):
    site = snapshot.get('site', {})
    activity = site.get('dragActivity') or {}
    if not activity.get('active'):
        return None
    return (site.get('unit', ''), site.get('lesson', ''), site.get('step', ''),
            site.get('question') or activity.get('prompt', ''))


def placement_signature(snapshot):
    zones = snapshot.get('site', {}).get('dropZones', [])
    values = [(zone.get('id'), zone.get('prompt'),
               [clean_text(item.get('text', '')) for item in zone.get('items', [])]) for zone in zones]
    return hashlib.sha256(json.dumps(values, ensure_ascii=False).encode()).hexdigest()


def placement_problem(snapshot):
    zones = snapshot.get('site', {}).get('dropZones', [])
    if not zones:
        return 'No supported drop targets are identified. Inspect the drag activity; do not skip it.'
    empty = [zone.get('id') or zone.get('selector', '?') for zone in zones
             if not any(clean_text(item.get('text', '')) for item in zone.get('items', []))]
    if empty:
        return 'Drag answers into every required target before leaving. Empty targets: ' + ', '.join(empty)
    return None


def leaves_drag_activity(name, label, metadata):
    if name in {'switch', 'return_to_lesson', 'advance_test'}:
        return True
    if name != 'click':
        return False
    if re.search(r'\blearning__(?:nextItem|prevItem|tasksNav_s|tasksNav_task|tasksNav_pager_intro)(?:\b|Link\b)', metadata):
        return True
    if re.search(r'learning__dropDown(?:List_item|Li)(?:\b|[_-])', metadata):
        return True
    return bool(re.match(r'^(?:next|back|submit|continue|start test|home|(?:exit|close) lesson)\b', label, re.I))
