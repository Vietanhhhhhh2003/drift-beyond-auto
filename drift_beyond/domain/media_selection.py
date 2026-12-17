"""Metadata rules for scientific lunar documentary imagery."""
import re


def broader_visual_queries(query: str) -> list[str]:
    """Search related context after a specialist phrase runs out of sources."""
    simplified = re.sub(r'\b(NASA|NOAA|animation|animations|footage|tracking)\b', '', query, flags=re.I)
    simplified = ' '.join(simplified.split())
    queries = [simplified] if simplified and simplified.casefold() != query.casefold() else []
    if re.search(r'asteroid|yarkovsky|bennu|osiris[ -]?rex', query, re.I):
        queries.extend(['asteroid', 'Bennu', 'OSIRIS REx', 'asteroid belt', 'solar system'])
    return list(dict.fromkeys(q for q in queries if q.casefold() != query.casefold()))


def is_earth_moon_query(query: str) -> bool:
    query = query.lower()
    if 'apollo' in query or 'lunar' in query:
        return True
    other_world = re.search(r'\b(europa|titan|enceladus|jupiter|mars|saturn|uranus|neptune|triton|ganymede|callisto|io)\b', query)
    return bool(re.search(r'\bmoon\b', query)) and not other_world


def is_lunar_documentary_asset(metadata: dict) -> bool:
    text = ' '.join(str(metadata.get(key, '')) for key in ('title', 'description', 'keywords')).lower()
    excluded = ('parade', 'festival', 'celebration', 'celebrating', 'scholarship',
                'grand marshal', 'red carpet', 'cocoa beach', 'press conference',
                'ribbon cutting', 'visitor complex', 'award ceremony', 'gala',
                'book signing', 'holiday', 'costume', 'concert', 'moon tree',
                'tree dedication', 'panel discussion', 'replica - plaque', 'reflects on apollo')
    if any(term in text for term in excluded):
        return False
    if re.search(r'\b(mars|martian|europa|enceladus|titan|jupiter|venus|mercury)\b', text):
        return False
    if re.match(r'AS\d{2}[-_]', str(metadata.get('nasa_id', '')), re.IGNORECASE):
        return True
    lunar = any(term in text for term in ('lunar', 'moon', 'apollo'))
    scientific = any(term in text for term in ('surface', 'crater', 'regolith', 'seism',
        'geolog', 'fault', 'interior', 'crust', 'orbiter', 'lunar module', 'alsep',
        's-ivb', 'saturn v', 'lro', 'instrument', 'lunar reconnaissance', 'landing site'))
    return lunar and scientific
