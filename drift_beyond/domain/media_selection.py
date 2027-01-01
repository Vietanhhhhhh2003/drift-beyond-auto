"""Metadata rules for scientific lunar documentary imagery."""
import re


_CONTEXT_QUERIES = (
    (r'\b(?:protoplanet\w*|planetesimals?|planetary collisions?|giant (?:impact|collision)s?|planet formation)\b',
     ('giant impact', 'planet formation', 'protoplanetary disk', 'planetary accretion',
      'asteroid impact', 'asteroid belt', 'early solar system', 'solar system')),
    (r'\b(?:uranus|neptune|ice giants?|outer solar system)\b',
     ('Uranus', 'Neptune', 'Voyager', 'planetary rings', 'outer planets', 'solar system')),
    (r'\b(?:miranda|ariel|umbriel|titania|oberon|icy moons?|verona rupes)\b',
     ('Uranus moons', 'Uranus', 'Voyager', 'icy satellites', 'Europa', 'Enceladus',
      'Galilean moons', 'outer planets', 'solar system')),
    (r'\b(?:planetary (?:interior|mantle|atmosphere)|convection|geodynamo|superionic)\b',
     ('planetary atmosphere', 'gas giant', 'Jupiter atmosphere', 'Saturn atmosphere',
      'planetary interior', 'exoplanet atmosphere', 'planetary science')),
    (r'\b(?:diamond anvil|high pressure|laser (?:compression|shock)|synchrotron|physics laboratory)\b',
     ('high pressure experiment', 'laser laboratory', 'optics laboratory', 'physics laboratory',
      'laboratory experiment', 'particle accelerator')),
    (r'\b(?:magnetospheres?|magnetometers?|magnetic fields?|geodynamo)\b',
     ('magnetosphere', 'Earth magnetic field', 'Jupiter magnetosphere', 'solar wind', 'aurora')),
    (r'\b(?:voyager|orbiter|spacecraft|space probes?)\b',
     ('Voyager spacecraft', 'space probe', 'planetary mission', 'spacecraft animation',
      'Deep Space Network', 'spacecraft trajectory')),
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
    (r'\b(?:ctd|hydrophone|acoustic mooring|cast|rosette|deployment)\b',
     ('ocean instruments', 'research vessel', 'oceanographic survey', 'water column transect', 'ROV deployment')),
    (r'\b(?:hydrophone|acoustic mooring|ocean acoustics|backscatter|sonar)\b',
     ('sonar', 'mapping survey', 'ocean mapping', 'research ship')),
    (r'\b(?:sea surface|sunlight|coastal upwelling|sea surface temperature)\b',
     ('surface ocean', 'ocean offshore', 'ocean water column', 'plankton', 'water column transect')),
    (r'\b(?:midwater|marine snow|larvacean|atolla|barreleye|photophore|water column|bioluminescence|diel)\b',
     ('midwater transect', 'water column transect', 'midwater fish', 'gelatinous zooplankton',
      'water column particles', 'deep sea plankton', 'midwater', 'pelagic')),
    (r'\b(?:sediment core|push core|bioturbation|abyssal plain|seafloor mud|baited lander)\b',
     ('seafloor transect', 'benthic transect', 'soft sediment', 'seafloor sediment', 'ROV sampling')),
    (r'\b(?:cold seep|methane seep|anacapa seep|microbial mats?)\b',
     ('methane seep', 'bacterial mat', 'seep', 'methane', 'Cascadia margin', 'seafloor transect')),
    (r'\b(?:ocean trench|challenger deep|hadal|mariana trench|submarine canyon|monterey canyon)\b',
     ('ocean trench', 'submarine canyon', 'deep sea canyon', 'continental slope', 'seafloor transect')),
    (r'\b(?:pillow basalt|pillow lava|black smoker|hydrothermal vents?)\b',
     ('pillow lava', 'hydrothermal vent', 'seamount', 'volcanic seafloor', 'deep sea basalt')),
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
    other_world = re.search(
        r'\b(europa|titan|enceladus|jupiter|mars|saturn|uranus|neptune|triton|ganymede|callisto|io|'
        r'miranda|ariel|umbriel|titania|oberon|icy moon)\b', query,
    )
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
