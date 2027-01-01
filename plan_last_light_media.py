"""Allocate distinct NOAA catalog candidates across the January slate."""
from argparse import ArgumentParser
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

import requests

from drift_beyond.domain.media_selection import broader_visual_queries
from drift_beyond.infrastructure.media import load_used_nasa_ids, noaa_video_segments
from drift_beyond.infrastructure.runtime_state import atomic_json
from drift_beyond.paths import PROJECT_ROOT
from generate_last_light import read_plan


def allocate(candidates: dict[int, dict[str, dict]], targets: dict[int, int]) -> dict[int, list[dict]]:
    # An augmenting path can reassign assets when two episodes share a query pool.
    owners: dict[str, int] = {}
    order = sorted(candidates, key=lambda number: (len(candidates[number]), number))

    def assign(number: int, seen: set[int]) -> bool:
        if number in seen:
            return False
        seen.add(number)
        for asset in candidates[number]:
            owner = owners.get(asset)
            if owner is None or assign(owner, seen):
                owners[asset] = number
                return True
        return False

    for slot in range(max(targets.values(), default=0)):
        for number in order:
            if slot < targets[number]:
                assign(number, set())
    selected: dict[int, list[dict]] = {number: [] for number in candidates}
    for asset, number in owners.items():
        selected[number].append(candidates[number][asset])
    return selected


def main() -> None:
    parser = ArgumentParser(description=__doc__)
    parser.add_argument("--out", type=Path, default=PROJECT_ROOT / "output" / "the-last-light-footage.json")
    args = parser.parse_args()
    episodes = read_plan()
    used = load_used_nasa_ids(PROJECT_ROOT / "assets_cache" / "used_nasa_ids.json")
    queries = {episode.number: list(dict.fromkeys([
        *episode.archive_queries,
        *(broader for q in episode.archive_queries for broader in broader_visual_queries(q)),
    ])) for episode in episodes}

    def scan(query: str) -> tuple[str, dict[str, dict]]:
        with requests.Session() as session:
            items = {}
            for clip in noaa_video_segments(query, session, min_duration=45):
                source_id = clip["source_id"]
                if source_id not in used and f"file:{source_id}.mp4" not in used:
                    items[source_id] = {**clip, "query": query}
            return query, items

    terms = list(dict.fromkeys(term for episode_queries in queries.values() for term in episode_queries))
    with ThreadPoolExecutor(max_workers=5) as pool:
        by_query = dict(pool.map(scan, terms))
    candidates: dict[int, dict[str, dict]] = {}
    for number, episode_queries in queries.items():
        bucket: dict[str, dict] = {}
        for term in episode_queries:
            for source_id, clip in by_query[term].items():
                bucket.setdefault(source_id, clip)
        candidates[number] = bucket
    target = 96
    long_candidates = {number: {key: clip for key, clip in bucket.items() if clip["duration"] >= 90}
                       for number, bucket in candidates.items()}
    allocation = allocate(long_candidates, dict.fromkeys(candidates, target))
    allocated_ids = {clip["source_id"] for clips in allocation.values() for clip in clips}
    shorter_candidates = {number: {key: clip for key, clip in bucket.items() if key not in allocated_ids}
                          for number, bucket in candidates.items()}
    supplement = allocate(shorter_candidates, {number: 2 * (target - len(clips))
                                               for number, clips in allocation.items()})
    result = []
    for episode in episodes:
        number = episode.number
        planned = len(allocation[number]) + len(supplement[number]) // 2
        result.append({"episode": number, "day": f"2027-01-{episode.day}", "title": episode.title,
                       "queries": queries[number], "pool_size": len(candidates[number]),
                       "planned_blocks": planned, "candidate_count": len(allocation[number]) + len(supplement[number]),
                       "long_candidates": allocation[number], "split_candidates": supplement[number]})
        print(f"{number:02d} {planned:3d}/{target} blocks ({len(supplement[number])} split candidates): {episode.title}", flush=True)
    atomic_json(args.out, {
        "status": "Catalog candidates only. Check actual footage, rights, credits and scientific relevance.",
        "blocks_per_episode": target, "minimum_source_seconds": 45, "episode_count": len(result), "episodes": result,
    })


if __name__ == "__main__":
    main()
