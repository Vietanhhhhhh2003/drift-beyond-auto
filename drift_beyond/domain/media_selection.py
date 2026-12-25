"""Metadata rules for scientific lunar documentary imagery."""
import re


_CONTEXT_QUERIES = (
    (r'\b(?:magellanic|lmc|smc)\b',
     ('Large Magellanic Cloud', 'Small Magellanic Cloud', 'Magellanic Stream', 'Tarantula Nebula',
      'dwarf galaxy', 'satellite galaxies', 'interacting galaxies', 'galaxy simulation',
      'galaxy', 'Milky Way', 'Hubble deep field', 'star field')),
    (r'\b(?:chariklo|haumea|rings?|shepherd moons?)\b',
     ('ring system', 'planetary rings', 'Saturn rings', 'Cassini Saturn', 'Uranus rings', 'ringed planet',
      'Saturn moons', 'Voyager Saturn', 'outer solar system', 'solar system')),
    (r'\b(?:occultation|light curves?|photometr\w*|astrometr\w*|observator\w*|telescop\w*)\b',
     ('astronomical observatory', 'optical telescope', 'telescope night sky', 'star field')),
    (r'\b(?:asteroids?|yarkovsky|bennu|osiris[ -]?rex|centaur|minor planet|kuiper belt|comets?)\b',
     ('asteroid', 'Bennu', 'OSIRIS REx', 'asteroid belt', 'solar system')),
    (r'\b(?:nebula\w*|galax\w*|black holes?|quasars?|pulsars?|stellar|stars?)\b',
     ('Hubble deep field', 'Milky Way', 'star field', 'galaxy', 'spiral galaxy',
      'galaxy merger', 'Andromeda galaxy', 'galaxy cluster', 'star formation',
      'nebula', 'Hubble', 'James Webb Space Telescope')),
    (r'\b(?:deep sea|ocean|seafloor|seabed|hydrothermal|trenches?|corals?|marine|underwater|abyss\w*)\b',
     ('deep sea', 'seafloor', 'ocean exploration', 'underwater')),
)


def broader_visual_queries(query: str) -> list[str]:
    """Search related context after a specialist phrase runs out of sources."""
    simplified = re.sub(r'\b(NASA|NOAA|animations?|footage|tracking|simulations?|illustrations?|visualizations?)\b',
                        '', query, flags=re.I)
    simplified = ' '.join(simplified.split())
    queries = [simplified] if simplified else []
    for pattern, context in _CONTEXT_QUERIES:
        if re.search(pattern, query, re.I):
            queries.extend(context)
    unique: dict[str, str] = {}
    for candidate in queries:
        if candidate.casefold() != query.casefold():
            unique.setdefault(candidate.casefold(), candidate)
    return list(unique.values())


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
