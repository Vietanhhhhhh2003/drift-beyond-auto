"""Recover attributable provider IDs from archived Drift Beyond asset filenames."""
import argparse
from collections import Counter
import json
from pathlib import Path
import re
from urllib.parse import quote

from drift_beyond.infrastructure.media import _slug_hash
from drift_beyond.infrastructure.runtime_state import atomic_json
from drift_beyond.paths import PROJECT_ROOT


def recover_sources(history: Path, registry: Path, *, apply: bool) -> Counter:
    registered = json.loads(registry.read_text(encoding="utf-8"))
    nasa_ids = {f"nasa_{_slug_hash(value)}": value for value in registered
                if re.fullmatch(r"[A-Za-z0-9_-]+", value)
                and not value.startswith(("pexels_", "pixabay_", "wiki_", "noaa_", "archive_", "ov_", "science_"))}
    counts = Counter()
    for path in sorted(history.glob("*.json")):
        visuals = json.loads(path.read_text(encoding="utf-8-sig"))
        if not isinstance(visuals, list):
            continue
        modified = False
        for item in visuals:
            if not isinstance(item, dict) or not isinstance(item.get("source"), str):
                continue
            counts["rows"] += 1
            filename = Path(item["source"]).stem
            if not item.get("source_url"):
                match = re.fullmatch(r"pexels_([vi])_(\d+)", filename)
                if match:
                    kind, identifier = match.groups()
                    endpoint = "videos" if kind == "v" else "photos"
                    item.update(
                        provider="Pexels", source_id=identifier, source_url=f"https://api.pexels.com/v1/{endpoint}/{identifier}",
                        license="Pexels Content License", license_url="https://www.pexels.com/license/",
                        source_status="Recovered provider ID; API authentication required; item page and creator not checked",
                    )
                    counts["pexels"] += 1
                    modified = True
                elif identifier := nasa_ids.get(filename):
                    item.update(provider="NASA Image and Video Library", source_id=identifier,
                                source_url=f"https://images.nasa.gov/details/{quote(identifier, safe='')}",
                                source_status="Recovered from registry; item rights not checked")
                    counts["nasa"] += 1
                    modified = True
            if not item.get("source_url") or not item.get("license"):
                counts["unresolved"] += 1
        if modified:
            counts["manifests"] += 1
            if apply:
                atomic_json(path, visuals)
    return counts


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--apply", action="store_true")
    args = parser.parse_args()
    print(dict(recover_sources(PROJECT_ROOT / "queue" / "media_history",
                               PROJECT_ROOT / "assets_cache" / "used_nasa_ids.json", apply=args.apply)))


if __name__ == "__main__":
    main()
