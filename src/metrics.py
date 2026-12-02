"""
Evaluation metrics for ranked lists. There are no real listening logs, so these
measure fit, coverage of the listener's preferences, and variety, not accuracy.
"""

from collections import Counter
from typing import Dict, List, Mapping, Sequence, Tuple

from .explain import Result, base_fit
from .recommender import ScoringStrategy, _normalize, _parse_tags


def _matches_a_label(preferences: Mapping[str, object], song: Mapping[str, object]) -> bool:
    for label in ("genre", "mood"):
        wanted = preferences.get(label)
        if wanted is not None and str(wanted).strip() and _normalize(wanted) == _normalize(song.get(label, "")):
            return True
    wanted_tags = set(_parse_tags(preferences.get("mood_tags")))
    return bool(wanted_tags & set(_parse_tags(song.get("mood_tags"))))


def list_metrics(
    preferences: Mapping[str, object], results: Sequence[Result], strategy: ScoringStrategy
) -> Dict[str, float]:
    """Per-list metrics, each from 0 to 1 (higher is better, except where noted)."""
    if not results:
        return {"top_fit": 0.0, "mean_fit": 0.0, "label_hit_rate": 0.0,
                "genre_variety": 0.0, "artist_variety": 0.0, "novelty": 0.0}
    songs = [song for song, _, _ in results]
    fits = [base_fit(preferences, song, strategy) for song in songs]
    popularity = [song["popularity"] for song in songs if song.get("popularity") is not None]
    return {
        # How close #1 and the whole list come to the best possible score.
        "top_fit": fits[0],
        "mean_fit": sum(fits) / len(fits),
        # Share of songs matching the listener's genre, mood, or a mood tag.
        "label_hit_rate": sum(_matches_a_label(preferences, song) for song in songs) / len(songs),
        # Distinct genres / artists divided by list length (1.0 = no repeats).
        "genre_variety": len({_normalize(song.get("genre", "")) for song in songs}) / len(songs),
        "artist_variety": len({_normalize(song.get("artist", "")) for song in songs}) / len(songs),
        # 1 - mean popularity / 100: higher means less mainstream picks.
        "novelty": 1 - sum(popularity) / len(popularity) / 100 if popularity else 0.0,
    }


def gini(values: Sequence[float]) -> float:
    """Gini coefficient: 0 = perfectly even, approaching 1 = concentrated on one item."""
    ordered = sorted(values)
    total = sum(ordered)
    if not ordered or total == 0:
        return 0.0
    n = len(ordered)
    weighted = sum((index + 1) * value for index, value in enumerate(ordered))
    return (2 * weighted) / (n * total) - (n + 1) / n


def aggregate_metrics(
    lists: Mapping[str, Sequence[Result]], catalog: Sequence[Mapping[str, object]]
) -> Dict[str, object]:
    """Exposure metrics across many profiles: who gets recommended, and how evenly."""
    exposure: Counter = Counter({song["title"]: 0 for song in catalog})
    for results in lists.values():
        for song, _, _ in results:
            exposure[song["title"]] += 1
    most_exposed: Tuple[str, int] = exposure.most_common(1)[0] if exposure else ("", 0)
    recommended = [title for title, count in exposure.items() if count]
    return {
        "catalog_coverage": len(recommended) / len(catalog) if catalog else 0.0,
        "most_exposed_song": most_exposed[0],
        "most_exposed_share": most_exposed[1] / len(lists) if lists else 0.0,
        "exposure_gini": gini(list(exposure.values())),
        "never_recommended": sorted(title for title, count in exposure.items() if not count),
    }


def mean_metrics(metrics: List[Dict[str, float]]) -> Dict[str, float]:
    if not metrics:
        return {}
    return {key: sum(m[key] for m in metrics) / len(metrics) for key in metrics[0]}
