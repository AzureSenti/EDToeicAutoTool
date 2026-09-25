"""Resolve model references against observed dropdowns, without fuzzy guessing."""


def dropdown_context(snapshot):
    site = snapshot.get('site', {})
    return tuple(site.get(key, '') for key in ('unit', 'lesson', 'step', 'question'))


def resolve_dropdown(snapshot, blank_id='', blank_number=0, option_text=''):
    blanks = snapshot.get('site', {}).get('dropdowns', [])
    if not blanks:
        return None, 'No rendered dropdown blanks were found on the current question.'
    requested = blank_id.strip()
    candidates = blanks
    if requested:
        # Canonical keys take precedence over IDs of a nested selected/option
        # element. Never treat a stale prefix as a wildcard or a CSS selector.
        exact = [item for item in blanks if requested == item.get('id')]
        candidates = exact or [item for item in blanks if requested in item.get('aliases', [])]
    if blank_number:
        candidates = [item for item in candidates if item.get('number') == blank_number]
    if not requested and not blank_number:
        return None, 'Provide blank_id from dropdowns.id or blank_number from dropdowns.number.'
    if len(candidates) > 1 and requested and not blank_number:
        # Sites sometimes repeat the selected element ID. Only the owning,
        # currently open dropdown can disambiguate that actual observed alias.
        opened = [item for item in candidates if item.get('open') and
                  (not option_text or option_text in item.get('options', []))]
        if len(opened) == 1:
            candidates = opened
    if len(candidates) != 1:
        return None, ('Unknown, stale or ambiguous dropdown reference. Use a current dropdowns.id or '
                      'dropdowns.number from the observation below; do not repeat the rejected ID.')
    return candidates[0], None


def same_dropdown(snapshot, original, context):
    if dropdown_context(snapshot) != context:
        return None
    matches = [item for item in snapshot.get('site', {}).get('dropdowns', [])
               if item.get('number') == original.get('number') and item.get('selector') == original.get('selector')]
    return matches[0] if len(matches) == 1 else None
