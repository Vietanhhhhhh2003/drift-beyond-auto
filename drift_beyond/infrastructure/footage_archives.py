"""Additional public science and government footage catalogs."""

from collections.abc import Iterator
from dataclasses import dataclass
from datetime import date, timedelta
import re
from urllib.parse import urlencode, urljoin, urlsplit

from bs4 import BeautifulSoup
import requests

from drift_beyond.domain.media_selection import is_earth_moon_query, is_lunar_documentary_asset


@dataclass(frozen=True)
class ArchiveVideo:
    provider: str
    title: str
    credit: str
    asset_key: str
    source_url: str
    download_url: str
    license: str = "Public domain"
    suffix: str = ".mp4"
    playback_rate: float = 1.0


_PAGES: dict[str, str] = {}
_ASTRONOMY_ARCHIVES = (
    ("ESO", "https://www.eso.org/public/videos/", "cdn.eso.org", "list"),
    ("ESA/Hubble", "https://esahubble.org/videos/", "cdn.esahubble.org", "page"),
    ("ESA/Webb", "https://esawebb.org/videos/", "cdn.esawebb.org", "page"),
)
_ASTRONOMY = re.compile(
    r"\b(?:space|planet\w*|chariklo|haumea|rings?|occultation|centaurs?|comets?|asteroid\w*|"
    r"saturn|jupiter|uranus|neptune|mars|titan|enceladus|cassini|voyager|solar|sun|"
    r"stars?|stellar|telescope\w*|observator\w*|galax\w*|nebula\w*|"
    r"black holes?|quasars?|pulsars?|webb|hubble|gaia|moon|lunar|apollo)\b", re.I,
)
_SUN = re.compile(r"\b(?:sun|sunspots?|solar (?:flare\w*|storm\w*|wind|corona|surface|activity|prominence\w*)|coronal)\b", re.I)
_SCORED_OR_RESTRICTED = re.compile(
    r"\b(?:music|soundtrack|sonification|royalty.free|all rights reserved|"
    r"used (?:with|by) permission|non.commercial|may not be (?:used|reproduced)|"
    r"copyright held by)\b|©", re.I,
)
_VISUAL = re.compile(r"\b(?:artist.s (?:impression|concept)|animat\w*|"
                     r"time[ -]lapse|pan(?:ning)?|zoom|simulation|observation\w*|movie)\b", re.I)
_PRODUCTION = re.compile(
    r"\b(?:esocast|hubblecast|space sparks|documentary|trailer|interview|press conference|annotated)\b", re.I,
)
_USGS = "https://www.sciencebase.gov/catalog/item/56422b6fe4b0831b7d62e7da"
_NPS = "https://www.nps.gov/grca/learn/photosmultimedia/"
_FISHERIES = "https://videos.fisheries.noaa.gov"
_USGS_FILES: list[dict] | None = None


def _page(session: requests.Session, url: str) -> BeautifulSoup:
    if url not in _PAGES:
        response = session.get(url, timeout=8)
        response.raise_for_status()
        if len(_PAGES) >= 256:
            _PAGES.pop(next(iter(_PAGES)))
        _PAGES[url] = response.text
    return BeautifulSoup(_PAGES[url], "html.parser")


def _astronomy_videos(session: requests.Session, query: str, min_duration: float) -> Iterator[ArchiveVideo]:
    for provider, base, cdn_host, page_style in _ASTRONOMY_ARCHIVES:
        try:
            yield from _search_astronomy_archive(session, query, min_duration, provider, base, cdn_host, page_style)
        except requests.RequestException as exc:
            print(f"{provider} footage search failed: {type(exc).__name__}")


def _search_astronomy_archive(
    session: requests.Session, query: str, min_duration: float, provider: str, base: str,
    cdn_host: str, page_style: str,
) -> Iterator[ArchiveVideo]:
    search = urlencode({"title": query})
    for page_number in range(1, 3):
        suffix = "" if page_number == 1 else f"{page_style}/{page_number}/"
        listing = _page(session, f"{base}archive/search/{suffix}?{search}")
        candidates: dict[str, str] = {}
        for link in listing.select(".video-thumbnail a[href], .caption a[href]"):
            source_url = urljoin(base, str(link.get("href") or ""))
            if not re.fullmatch(re.escape(base) + r"[a-zA-Z0-9_-]+/", source_url):
                continue
            title = link.get_text(" ", strip=True)
            if title and title != "Info and downloads" and not _PRODUCTION.search(title):
                candidates[source_url] = title
        for source_url, title in list(candidates.items())[:36]:
            try:
                detail = _page(session, source_url)
            except requests.RequestException:
                continue
            credit = detail.select_one(".credit")
            description = detail.select_one(".left-column")
            if not credit or not description:
                continue
            text = " ".join(fragment for fragment in description.stripped_strings
                            if not fragment.casefold().startswith("usage of "))
            # Limit the press archive to stand-alone observations and visualizations.
            if _SCORED_OR_RESTRICTED.search(text) or not _VISUAL.search(text):
                continue
            if is_earth_moon_query(query) and not is_lunar_documentary_asset({"title": title, "description": text}):
                continue
            duration = re.search(r"\bDuration:\s*(\d+)\s*s\b", detail.get_text(" ", strip=True))
            if not duration or not min_duration - 1 / 30 <= int(duration[1]) <= 300:
                continue
            for anchor in detail.select('a[href*="/hd_1080p25_screen/"]'):
                download_url = str(anchor.get("href") or "")
                url = urlsplit(download_url)
                if url.scheme == "https" and url.hostname == cdn_host and url.path.endswith(".mp4"):
                    yield ArchiveVideo(provider, title, credit.get_text(" ", strip=True), source_url,
                                       source_url, download_url, "CC BY 4.0")
                    break
        if len(candidates) < 12:
            break


def _sdo_videos(session: requests.Session) -> Iterator[ArchiveVideo]:
    # These dates contain well-documented periods of solar activity.
    for start in (date(2024, 5, 10), date(2017, 9, 6), date(2024, 10, 3), date(2022, 3, 30)):
        for offset in range(4):
            day = start + timedelta(days=offset)
            directory = f"https://sdo.gsfc.nasa.gov/assets/img/dailymov/{day:%Y/%m/%d}/"
            try:
                listing = _page(session, directory)
            except requests.RequestException:
                continue
            for anchor in listing.select("a[href]"):
                name = str(anchor.get("href") or "")
                if match := re.fullmatch(fr"{day:%Y%m%d}_1024_(0094|0131|0171|0193|0211|0304|0335)\.mp4", name):
                    url = directory + name
                    yield ArchiveVideo("NASA SDO", f"Solar disk {day:%Y-%m-%d}, AIA {int(match[1])} Å",
                                       "NASA / SDO / AIA", url, directory, url, playback_rate=0.4)


def _soho_videos(session: requests.Session) -> Iterator[ArchiveVideo]:
    source = "https://soho.nascom.nasa.gov/data/realtime/mpeg/"
    root = "https://soho.nascom.nasa.gov"
    listing = _page(session, source)
    for anchor in listing.select("a[href]"):
        path = str(anchor.get("href") or "")
        if match := re.fullmatch(r"/data/LATEST/current_(c2|c3)\.mp4", path):
            url = root + path
            yield ArchiveVideo("SOHO", f"LASCO {match[1].upper()} solar corona",
                               "ESA / NASA SOHO / LASCO", url, source, url)


def _ccor_videos() -> Iterator[ArchiveVideo]:
    root = "https://ccor.nrl.navy.mil/"
    for suffix, title in (("MinBckgnd", "Solar corona, minimum background"),
                          ("RunDiff", "Solar corona, running difference")):
        url = f"{root}ccor_realtime/CCOR1_realtime_{suffix}.mp4"
        yield ArchiveVideo("NRL CCOR", title, "NOAA / U.S. Naval Research Laboratory CCOR-1",
                           url, root + "realtime-movie", url, playback_rate=0.75)


def _goes_videos() -> Iterator[ArchiveVideo]:
    root = "https://cdn.star.nesdis.noaa.gov/GOES19/ABI/SECTOR/"
    for sector, label, width in (("cam", "Central America", "1000x1000"), ("na", "North America", "900x540"),
                                  ("mex", "Gulf of Mexico", "1000x1000"), ("nsa", "Northern South America", "900x540")):
        source = f"{root}{sector}/GEOCOLOR/"
        url = f"{source}GOES19-{sector.upper()}-GEOCOLOR-{width}.mp4"
        yield ArchiveVideo("NOAA NESDIS / STAR", f"GOES-19 GeoColor over {label}",
                           "NOAA NESDIS / STAR", url, source, url, playback_rate=0.2)


def _usgs_videos(session: requests.Session) -> Iterator[ArchiveVideo]:
    global _USGS_FILES
    if _USGS_FILES is None:
        response = session.get(_USGS, params={"format": "json"}, timeout=12)
        response.raise_for_status()
        _USGS_FILES = sorted(response.json().get("files", []), key=lambda f: f.get("size") or 0, reverse=True)
    for item in _USGS_FILES:
        name = item.get("name", "")
        url = item.get("downloadUri", "")
        if (re.fullmatch(r"AWB_[A-Z0-9]+\.mpg", name) and 15_000 < (item.get("size") or 0) <= 96 * 1024**2
                and url.startswith("https://www.sciencebase.gov/catalog/file/get/56422b6fe4b0831b7d62e7da?")):
            yield ArchiveVideo("USGS ScienceBase", f"Fagaʻalu Bay underwater transect {name[:-4]}",
                               "USGS / A. E. Gibbs and N. L. D’Antonio", name, _USGS, url, suffix=".mpg")


def _nps_videos(session: requests.Session, query: str) -> Iterator[ArchiveVideo]:
    pages = (("01", "South Rim summer time-lapse"), ("02", "South Rim winter time-lapse"),
             ("23", "North Rim time-lapse")) if "rim" in query or "time-lapse" in query else (
        ("14", "Waterfall at Deer Creek"), ("11", "Colorado River calm water"),
        ("12", "Colorado River rapids"), ("26", "Little Colorado River"),
    )
    for number, title in pages:
        source = f"{_NPS}b-roll_hd{number}.htm"
        try:
            detail = _page(session, source)
        except requests.RequestException:
            continue
        for media in detail.select('video source[res="720"][src]'):
            url = str(media.get("src") or "")
            if match := re.fullmatch(r"https://www\.nps\.gov/nps-audiovideo/audiovideo/([a-f\d-]+)720p\.mp4", url):
                yield ArchiveVideo("National Park Service", title, "NPS / Grand Canyon National Park",
                                   match[1], source, url)


def _fisheries_videos(session: requests.Session, query: str) -> Iterator[ArchiveVideo]:
    categories = {
        r"\bcoral\w*\b": "corals",
        r"\b(?:fish|shark\w*|rays)\b": "fish-sharks",
        r"\b(?:whale\w*|dolphin\w*)\b": "whales-and-dolphins",
        r"\b(?:sea turtles?|turtles)\b": "sea-turtles",
        r"\b(?:seals|sea lions?)\b": "seals-and-sea-lions",
    }
    for pattern, category in categories.items():
        if not re.search(pattern, query, re.I):
            continue
        listing = _page(session, f"{_FISHERIES}/category/videos/b-roll:-{category}")
        ids = dict.fromkeys(
            str(anchor["href"]).split("/video/")[1].split("/")[0]
            for anchor in listing.select('a[href^="/detail/videos/b-roll:"][href*="/video/"]')
        )
        for asset_id in list(ids)[:10]:
            if not asset_id.isdecimal():
                continue
            source = f"{_FISHERIES}/detail/video/{asset_id}"
            try:
                detail = _page(session, source)
            except requests.RequestException:
                continue
            media = detail.select_one('meta[property="og:video:secure_url"]')
            player = detail.select_one('video[data-video-name^="B-Roll:"]')
            if not media or not player or _SCORED_OR_RESTRICTED.search(str(player.get("data-video-description") or "")):
                continue
            url = str(media.get("content") or "")
            parsed = urlsplit(url)
            if (parsed.scheme == "https" and (parsed.hostname or "").endswith(".brightcovecdn.com")
                    and "/pmp4/static/clear/659677166001/" in parsed.path and parsed.path.endswith(".mp4")):
                yield ArchiveVideo("NOAA Fisheries", str(player["data-video-name"]), "NOAA Fisheries",
                                   asset_id, source, url)


def archive_videos(session: requests.Session, query: str, min_duration: float) -> Iterator[ArchiveVideo]:
    """Try applicable catalogs independently, so an outage in one never stops the next."""
    lower = query.casefold()
    searches: list[Iterator[ArchiveVideo]] = []
    if _ASTRONOMY.search(query):
        searches.append(_astronomy_videos(session, query, min_duration))
    if _SUN.search(query):
        searches.extend((_sdo_videos(session), _soho_videos(session), _ccor_videos()))
    if re.search(r"\b(?:hurricanes?|typhoons?|tropical storms?|goes|weather satellites?)\b", lower):
        searches.append(_goes_videos())
    shallow_seafloor = re.fullmatch(r"(?:coral reefs?|seafloor|sea floor|seabed|underwater|benthic habitats?)", lower)
    if shallow_seafloor:
        searches.append(_usgs_videos(session))
    if re.search(r"\b(?:grand canyon|colorado river)\b", lower) or lower in {"river rapids", "waterfall"}:
        searches.append(_nps_videos(session, lower))
    if not re.search(r"\b(?:deep[ -]sea|deep[ -]water|abyss\w*|hydrothermal|trench)\b", lower):
        searches.append(_fisheries_videos(session, query))
    for search in searches:
        try:
            yield from search
        except (requests.RequestException, ValueError) as exc:
            print(f"Additional archive search failed: {type(exc).__name__}")
