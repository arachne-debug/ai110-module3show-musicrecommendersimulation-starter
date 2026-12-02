"""
Explanation module: retrieval-grounded explanations, validation, and bias detection.

Retrieval-augmented generation (RAG), without an LLM:
    1. Retrieve: for each recommended song, look up the most relevant passages
       in data/knowledge_base.json (keyword/topic + TF-IDF scoring).
    2. Generate: build the explanation from the song's real score breakdown
       plus the retrieved passages, citing each passage as [doc-id].
    3. Validate: re-check every claim in the explanation against the scoring
       math and the knowledge base, so nothing is stated that isn't true.

Bias detection inspects a ranked list for known failure modes of this
recommender (documented in model_card.md) and attaches a knowledge-base
citation and, where one exists, a suggested fix the agent can try.
"""

import json
import math
import re
from collections import Counter
from dataclasses import dataclass, field
from pathlib import Path
from typing import Dict, Iterable, List, Mapping, Optional, Sequence, Set, Tuple

from .recommender import ScoringStrategy, _normalize, _parse_tags

KNOWLEDGE_BASE_JSON = Path(__file__).resolve().parent.parent / "data" / "knowledge_base.json"

Result = Tuple[Mapping[str, object], float, List[str]]

# Thresholds for bias detection. They are explained in the README.
LABEL_SHARE_THRESHOLD = 0.6     # labels supply >= 60% of the song's score...
WEAK_SOUND_FIT = 0.5            # ...while it earns < 50% of the numeric points
STRONG_SOUND_FIT = 0.8          # ...and some other song fits the sound >= 80%
GENRE_SHARE_THRESHOLD = 0.6     # > 60% of the list is one genre
POPULARITY_SKEW_POINTS = 10.0   # list is >= 10 popularity points above the catalog mean
WEAK_MATCH_FIT = 0.25           # a song earning < 25% of the possible score is "weak"


# --- Retrieval -----------------------------------------------------------------


def _tokens(text: str) -> List[str]:
    return re.findall(r"[a-z0-9&]+(?:-[a-z0-9]+)*", text.casefold())


@dataclass(frozen=True)
class Document:
    id: str
    kind: str
    topics: Tuple[str, ...]
    text: str


@dataclass(frozen=True)
class Retrieved:
    document: Document
    score: float


class KnowledgeBase:
    """A tiny in-memory retriever over short passages about genres, moods, features and biases."""

    def __init__(self, documents: Sequence[Document]):
        ids = [doc.id for doc in documents]
        duplicates = [doc_id for doc_id, count in Counter(ids).items() if count > 1]
        if duplicates:
            raise ValueError(f"Duplicate knowledge-base ids: {', '.join(duplicates)}")
        self.documents = list(documents)
        self._by_id = {doc.id: doc for doc in self.documents}
        self._doc_tokens = [Counter(_tokens(doc.text + " " + " ".join(doc.topics))) for doc in self.documents]
        document_frequency = Counter(token for tokens in self._doc_tokens for token in tokens)
        total = len(self.documents)
        self._idf = {
            token: math.log((1 + total) / (1 + count)) + 1 for token, count in document_frequency.items()
        }

    @classmethod
    def load(cls, path: Path = KNOWLEDGE_BASE_JSON) -> "KnowledgeBase":
        with open(path, encoding="utf-8") as kb_file:
            raw = json.load(kb_file)
        try:
            documents = [
                Document(
                    id=item["id"],
                    kind=item["kind"],
                    topics=tuple(_normalize(topic) for topic in item["topics"]),
                    text=item["text"],
                )
                for item in raw
            ]
        except (KeyError, TypeError) as error:
            raise ValueError(f"{path} has a malformed entry: {error}") from error
        return cls(documents)

    def get(self, doc_id: str) -> Optional[Document]:
        return self._by_id.get(doc_id)

    def retrieve(
        self, terms: Iterable[object], k: int = 2, kinds: Optional[Set[str]] = None
    ) -> List[Retrieved]:
        """Rank passages for the query terms: exact topic hits count most, then shared words (TF-IDF)."""
        query = [_normalize(term) for term in terms if term is not None and str(term).strip()]
        query_tokens = Counter(token for term in query for token in _tokens(term))
        if not query:
            return []

        ranked = []
        for doc, doc_tokens in zip(self.documents, self._doc_tokens):
            if kinds and doc.kind not in kinds:
                continue
            topic_hits = len(set(query) & set(doc.topics))
            overlap = sum(self._idf[token] * count for token, count in query_tokens.items() if token in doc_tokens)
            score = 2.0 * topic_hits + overlap / max(1, sum(query_tokens.values()))
            if score > 0:
                ranked.append(Retrieved(doc, score))
        # Stable sort keeps knowledge-base order for ties.
        ranked.sort(key=lambda hit: hit.score, reverse=True)
        return ranked[:k]


# --- Grounded explanations -----------------------------------------------------


@dataclass
class Explanation:
    title: str
    text: str
    reasons: List[str]
    citations: List[str]
    retrieved_ids: List[str]
    context: str = ""


def _song_terms(song: Mapping[str, object], strategy: ScoringStrategy, preferences: Mapping[str, object]) -> List[str]:
    """Query terms for a song: its labels, its mood tags, and the features that earned points."""
    matched_features = [c.feature for c in strategy.breakdown(preferences, song) if c.points > 0 and c.kind == "numeric"]
    return [
        str(song.get("genre", "")),
        str(song.get("mood", "")),
        *_parse_tags(song.get("mood_tags")),
        *matched_features,
    ]


def explain(
    result: Result,
    preferences: Mapping[str, object],
    strategy: ScoringStrategy,
    knowledge_base: KnowledgeBase,
    passages: int = 2,
) -> Explanation:
    """Build a cited explanation from the song's score breakdown and retrieved passages."""
    song, score, reasons = result
    genre = _normalize(song.get("genre", ""))
    # A genre passage is only relevant to songs of that genre, so it is looked
    # up separately; the remaining passages describe the mood or features.
    genre_hits = [
        hit for hit in knowledge_base.retrieve([genre], k=3, kinds={"genre"}) if genre in hit.document.topics
    ][:1]
    other_hits = knowledge_base.retrieve(
        _song_terms(song, strategy, preferences), k=max(0, passages - len(genre_hits)), kinds={"mood", "feature"}
    )
    retrieved = genre_hits + other_hits
    max_score = strategy.max_score(preferences)
    if reasons:
        lead = f"Scored {score:.1f} of {max_score:g} possible: " + "; ".join(reasons) + "."
    else:
        lead = "Matched none of your preferences; it fills an empty slot."
    context = " ".join(f"{hit.document.text} [{hit.document.id}]" for hit in retrieved)
    return Explanation(
        title=str(song.get("title", "")),
        text=f"{lead} {context}".strip(),
        reasons=list(reasons),
        citations=re.findall(r"\[([a-z0-9-]+)\]", context),
        retrieved_ids=[hit.document.id for hit in retrieved],
        context=context,
    )


# --- Validation ----------------------------------------------------------------

_POINTS = re.compile(r"\(([+-])(\d+(?:\.\d+)?)\)\s*$")


@dataclass
class ValidationResult:
    passed: bool
    issues: List[str] = field(default_factory=list)


def validate_explanation(
    explanation: Explanation,
    result: Result,
    preferences: Mapping[str, object],
    strategy: ScoringStrategy,
    knowledge_base: KnowledgeBase,
) -> ValidationResult:
    """Check that every claim in an explanation is backed by the scoring math or a retrieved passage."""
    song, score, _ = result
    issues: List[str] = []

    expected = {c.reason for c in strategy.breakdown(preferences, song) if c.reason}
    scoring_reasons = {reason for reason in explanation.reasons if not reason.startswith("Diversity:")}
    for reason in sorted(scoring_reasons - expected):
        issues.append(f"claim not supported by the score breakdown: {reason!r}")
    for reason in sorted(expected - scoring_reasons):
        issues.append(f"score breakdown item missing from explanation: {reason!r}")

    claimed = 0.0
    for reason in explanation.reasons:
        match = _POINTS.search(reason)
        if not match:
            issues.append(f"reason has no point value: {reason!r}")
            continue
        sign, value = match.groups()
        claimed += float(value) if sign == "+" else -float(value)
    # Each reason is rounded to 1 decimal place, so allow 0.05 per reason.
    tolerance = 0.05 * len(explanation.reasons) + 1e-6
    if abs(claimed - score) > tolerance:
        issues.append(f"reasons add up to {claimed:.2f} but the score is {score:.2f}")

    relevant_terms = set(_normalize(term) for term in _song_terms(song, strategy, preferences) if term)
    for doc_id in explanation.citations:
        doc = knowledge_base.get(doc_id)
        if doc is None:
            issues.append(f"cites unknown source [{doc_id}]")
        elif doc_id not in explanation.retrieved_ids:
            issues.append(f"cites [{doc_id}] which was not retrieved for this song")
        elif doc.kind == "genre" and _normalize(song.get("genre", "")) not in doc.topics:
            issues.append(f"cites genre source [{doc_id}] for a {song.get('genre')} song")
        elif not relevant_terms & set(doc.topics):
            issues.append(f"cited source [{doc_id}] is not about this song's genre, mood or features")

    return ValidationResult(passed=not issues, issues=issues)


# --- Bias detection ------------------------------------------------------------


@dataclass(frozen=True)
class BiasFlag:
    code: str
    severity: str           # "warning" or "info"
    message: str
    citation: str           # knowledge-base id that documents this bias
    action: Optional[str] = None   # a fix the agent can try, e.g. "enable_diversity"


def sound_fit(preferences: Mapping[str, object], song: Mapping[str, object], strategy: ScoringStrategy) -> Optional[float]:
    """Share of the available numeric points a song earns, or None if no numeric preferences are set."""
    numeric = [c for c in strategy.breakdown(preferences, song) if c.kind == "numeric"]
    available = sum(c.max_points for c in numeric)
    return sum(c.points for c in numeric) / available if available else None


def base_fit(preferences: Mapping[str, object], song: Mapping[str, object], strategy: ScoringStrategy) -> float:
    """Undiversified score as a share of the best possible score (0 when nothing can be scored)."""
    max_score = strategy.max_score(preferences)
    if not max_score:
        return 0.0
    base, _ = strategy.score(preferences, song)
    return base / max_score


def detect_bias(
    preferences: Mapping[str, object],
    results: Sequence[Result],
    catalog: Sequence[Mapping[str, object]],
    strategy: ScoringStrategy,
) -> List[BiasFlag]:
    """Flag known failure modes in a ranked list. Warnings come before info flags."""
    flags: List[BiasFlag] = []

    if strategy.max_score(preferences) == 0:
        flags.append(BiasFlag(
            "no_preferences", "warning",
            "No usable preferences, so every song scores 0 and the list is just catalog order.",
            "bias-small-catalog",
        ))

    for label in ("genre", "mood"):
        wanted = preferences.get(label)
        if wanted is None or not str(wanted).strip():
            continue
        if _normalize(wanted) not in {_normalize(song.get(label, "")) for song in catalog}:
            flags.append(BiasFlag(
                "unknown_label", "warning",
                f"No song in the catalog has {label} {str(wanted).strip()!r}, so that preference cannot match anything.",
                "bias-exact-labels",
            ))

    best_catalog_fit = max(
        (fit for fit in (sound_fit(preferences, song, strategy) for song in catalog) if fit is not None),
        default=None,
    )
    for rank, (song, _, _) in enumerate(results[:3], start=1):
        fit = sound_fit(preferences, song, strategy)
        if fit is None or best_catalog_fit is None:
            break
        contributions = strategy.breakdown(preferences, song)
        label_points = sum(c.points for c in contributions if c.kind == "label")
        base = sum(c.points for c in contributions)
        if (
            base > 0
            and label_points / base >= LABEL_SHARE_THRESHOLD
            and fit < WEAK_SOUND_FIT
            and best_catalog_fit >= STRONG_SOUND_FIT
        ):
            flags.append(BiasFlag(
                "label_over_sound", "warning",
                f"#{rank} {song.get('title')} is ranked on labels but only fits the requested sound "
                f"{fit:.0%}; other songs fit it {best_catalog_fit:.0%}.",
                "bias-label-dominance",
                action="switch_mode:energy-focused",
            ))
            break

    artists = Counter(_normalize(song.get("artist", "")) for song, _, _ in results)
    repeated = [song.get("artist") for song, _, _ in results if artists[_normalize(song.get("artist", ""))] > 1]
    if repeated:
        names = ", ".join(dict.fromkeys(str(name) for name in repeated))
        flags.append(BiasFlag(
            "artist_repetition", "info", f"The same artist appears more than once: {names}.",
            "bias-filter-bubble", action="enable_diversity",
        ))

    if len(results) >= 3:
        genre, count = Counter(_normalize(song.get("genre", "")) for song, _, _ in results).most_common(1)[0]
        if count / len(results) > GENRE_SHARE_THRESHOLD:
            flags.append(BiasFlag(
                "genre_concentration", "info", f"{count} of {len(results)} songs are {genre}.",
                "bias-filter-bubble", action="enable_diversity",
            ))

    catalog_popularity = [song["popularity"] for song in catalog if song.get("popularity") is not None]
    list_popularity = [song["popularity"] for song, _, _ in results if song.get("popularity") is not None]
    can_score = strategy.max_score(preferences) > 0
    if can_score and preferences.get("popularity") is None and catalog_popularity and list_popularity:
        skew = sum(list_popularity) / len(list_popularity) - sum(catalog_popularity) / len(catalog_popularity)
        if skew >= POPULARITY_SKEW_POINTS:
            flags.append(BiasFlag(
                "popularity_skew", "info",
                f"These songs average {skew:.0f} popularity points above the catalog, though you didn't ask for popular songs.",
                "bias-popularity",
            ))

    if can_score:
        weak = [song for song, _, _ in results if base_fit(preferences, song, strategy) < WEAK_MATCH_FIT]
        if weak:
            flags.append(BiasFlag(
                "weak_matches", "info",
                f"{len(weak)} of {len(results)} songs earn under {WEAK_MATCH_FIT:.0%} of the possible score (filler).",
                "bias-small-catalog",
            ))

    flags.sort(key=lambda flag: flag.severity != "warning")
    return flags
