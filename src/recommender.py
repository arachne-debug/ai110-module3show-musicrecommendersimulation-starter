import csv
import math
from collections import Counter
from dataclasses import dataclass, field
from typing import Callable, Dict, Iterable, List, Mapping, Optional, Sequence, Tuple, TypeVar, Union


# --- Balanced-mode weights (the original scoring recipe) -------------------
GENRE_WEIGHT = 30
MOOD_WEIGHT = 30
NUMERIC_WEIGHT = 8
MOOD_TAG_WEIGHT = 10

# Original numeric features and the range used to turn a gap into a similarity.
NUMERIC_FEATURES = {
    "energy": 1.0,
    "tempo_bpm": 160.0,
    "valence": 1.0,
    "danceability": 1.0,
    "acousticness": 1.0,
}

# Advanced numeric features (Challenge 1). Release decade is compared on a
# 50-year range, so a song five decades away from the target earns 0 points.
ADVANCED_NUMERIC_FEATURES = {
    "popularity": 100.0,
    "release_decade": 50.0,
    "instrumentalness": 1.0,
    "speechiness": 1.0,
}

ALL_NUMERIC_FEATURES = {**NUMERIC_FEATURES, **ADVANCED_NUMERIC_FEATURES}

# Diversity re-ranking defaults (Challenge 3).
ARTIST_PENALTY = 15.0
GENRE_PENALTY = 8.0

FEATURE_LABELS = {
    "tempo_bpm": "Tempo",
    "release_decade": "Release decade",
}


@dataclass
class Song:
    """Represents a song and its attributes."""

    id: int
    title: str
    artist: str
    genre: str
    mood: str
    energy: float
    tempo_bpm: float
    valence: float
    danceability: float
    acousticness: float
    popularity: Optional[float] = None
    release_decade: Optional[int] = None
    mood_tags: Tuple[str, ...] = ()
    instrumentalness: Optional[float] = None
    speechiness: Optional[float] = None


@dataclass
class UserProfile:
    """Represents a user's taste preferences."""

    favorite_genre: str
    favorite_mood: str
    target_energy: float
    likes_acoustic: bool
    target_tempo_bpm: Optional[float] = None
    target_valence: Optional[float] = None
    target_danceability: Optional[float] = None
    target_popularity: Optional[float] = None
    preferred_decade: Optional[int] = None
    mood_tags: Tuple[str, ...] = ()
    target_instrumentalness: Optional[float] = None
    target_speechiness: Optional[float] = None


def _normalize(label: object) -> str:
    """Lower-case and trim a label so 'LoFi ' and 'lofi' compare equal."""
    return str(label).strip().casefold()


def _parse_tags(tags: object) -> Tuple[str, ...]:
    """Accept 'a|b', ['a', 'b'] or None and return normalized, de-duplicated tags."""
    if tags is None:
        return ()
    items = tags.split("|") if isinstance(tags, str) else tags
    normalized = (_normalize(tag) for tag in items)
    return tuple(dict.fromkeys(tag for tag in normalized if tag))


def _feature_label(feature: str) -> str:
    return FEATURE_LABELS.get(feature, feature.replace("_", " ").title())


# --- Scoring strategies (Challenge 2: Strategy pattern) ---------------------


@dataclass(frozen=True)
class Contribution:
    """How much one preference added to a song's score.

    kind is "label" (genre, mood, mood tags) or "numeric". max_points is what
    this preference could have added; reason is None when it added nothing.
    """

    feature: str
    kind: str
    points: float
    max_points: float
    reason: Optional[str] = None


@dataclass(frozen=True)
class ScoringStrategy:
    """One interchangeable way of scoring a song against a listener's preferences.

    Every mode shares the same scoring algorithm; a mode differs only in how
    much each signal is worth. Adding a mode means adding one entry to
    SCORING_MODES, with no new if/else branches in the scoring code.
    """

    name: str
    description: str
    genre_weight: float
    mood_weight: float
    mood_tag_weight: float
    numeric_weights: Mapping[str, float] = field(default_factory=dict)
    default_numeric_weight: float = NUMERIC_WEIGHT

    def numeric_weight(self, feature: str) -> float:
        return self.numeric_weights.get(feature, self.default_numeric_weight)

    def breakdown(
        self, preferences: Mapping[str, object], song: Mapping[str, object]
    ) -> List["Contribution"]:
        """Return one Contribution per preference the listener set, matched or not.

        This is the single source of truth for scoring: score() sums it, and
        the explanation validator re-checks the reasons text against it.
        """
        contributions: List[Contribution] = []

        for feature, weight in (("genre", self.genre_weight), ("mood", self.mood_weight)):
            preference = preferences.get(feature)
            if preference is None or not str(preference).strip() or weight <= 0:
                continue
            if _normalize(preference) == _normalize(song.get(feature, "")):
                reason = f"{feature.title()} match (+{weight:g})"
                contributions.append(Contribution(feature, "label", float(weight), float(weight), reason))
            else:
                contributions.append(Contribution(feature, "label", 0.0, float(weight)))

        wanted_tags = _parse_tags(preferences.get("mood_tags"))
        if wanted_tags and self.mood_tag_weight > 0:
            matched = [tag for tag in wanted_tags if tag in _parse_tags(song.get("mood_tags"))]
            points = self.mood_tag_weight * len(matched) / len(wanted_tags)
            reason = f"Mood tags {', '.join(matched)} (+{points:.1f})" if matched else None
            contributions.append(
                Contribution("mood_tags", "label", points, float(self.mood_tag_weight), reason)
            )

        for feature, value_range in ALL_NUMERIC_FEATURES.items():
            target = preferences.get(feature)
            song_value = song.get(feature)
            weight = self.numeric_weight(feature)
            if target is None or song_value is None or weight <= 0:
                continue

            try:
                difference = abs(float(song_value) - float(target))
            except (TypeError, ValueError) as error:
                raise ValueError(f"{feature} preference and song value must be numeric") from error

            if not math.isfinite(difference):
                raise ValueError(f"{feature} preference and song value must be finite")

            similarity = max(0.0, 1.0 - difference / value_range)
            points = weight * similarity
            reason = f"{_feature_label(feature)} similarity (+{points:.1f})" if points > 0 else None
            contributions.append(Contribution(feature, "numeric", points, float(weight), reason))

        return contributions

    def score(
        self, preferences: Mapping[str, object], song: Mapping[str, object]
    ) -> Tuple[float, List[str]]:
        """Score a song against the preferences and return (score, reasons)."""
        contributions = self.breakdown(preferences, song)
        score = 0.0
        for contribution in contributions:
            score += contribution.points
        return score, [c.reason for c in contributions if c.reason]

    def max_score(self, preferences: Mapping[str, object]) -> float:
        """Best score any song could get for these preferences in this mode.

        A song's value is not needed to know a feature's maximum, so a
        placeholder song that matches every label is used.
        """
        perfect_song: Dict[str, object] = {
            "genre": preferences.get("genre", ""),
            "mood": preferences.get("mood", ""),
            "mood_tags": preferences.get("mood_tags"),
        }
        for feature in ALL_NUMERIC_FEATURES:
            if preferences.get(feature) is not None:
                perfect_song[feature] = preferences[feature]
        return sum(c.max_points for c in self.breakdown(preferences, perfect_song))


BALANCED = ScoringStrategy(
    name="balanced",
    description="Genre and mood weigh the same; every numeric feature is worth up to 8.",
    genre_weight=GENRE_WEIGHT,
    mood_weight=MOOD_WEIGHT,
    mood_tag_weight=MOOD_TAG_WEIGHT,
)

GENRE_FIRST = ScoringStrategy(
    name="genre-first",
    description="Stay inside the listener's genre; mood and sound only break ties.",
    genre_weight=50,
    mood_weight=15,
    mood_tag_weight=5,
    default_numeric_weight=5,
)

MOOD_FIRST = ScoringStrategy(
    name="mood-first",
    description="Match the feeling across genres: mood and mood tags dominate.",
    genre_weight=10,
    mood_weight=45,
    mood_tag_weight=25,
    default_numeric_weight=4,
    numeric_weights={"valence": 8},
)

ENERGY_FOCUSED = ScoringStrategy(
    name="energy-focused",
    description="Match how the song feels physically: energy and tempo dominate.",
    genre_weight=10,
    mood_weight=10,
    mood_tag_weight=5,
    default_numeric_weight=3,
    numeric_weights={"energy": 40, "tempo_bpm": 20, "danceability": 8},
)

SCORING_MODES: Dict[str, ScoringStrategy] = {
    strategy.name: strategy for strategy in (BALANCED, GENRE_FIRST, MOOD_FIRST, ENERGY_FOCUSED)
}

ModeArg = Union[str, ScoringStrategy]


def get_scoring_mode(mode: ModeArg = "balanced") -> ScoringStrategy:
    """Look up a scoring strategy by name, or pass a strategy object through."""
    if isinstance(mode, ScoringStrategy):
        return mode
    try:
        return SCORING_MODES[_normalize(mode)]
    except KeyError:
        raise ValueError(
            f"Unknown scoring mode {mode!r}; choose from: {', '.join(SCORING_MODES)}"
        ) from None


# --- Ranking and diversity (Challenge 3) ------------------------------------

T = TypeVar("T")


def _rank(
    items: Iterable[T],
    as_dict: Callable[[T], Mapping[str, object]],
    preferences: Mapping[str, object],
    k: int,
    mode: ModeArg,
    diversity: bool,
    artist_penalty: float,
    genre_penalty: float,
) -> List[Tuple[T, float, List[str]]]:
    """Score every item, then pick the top k (greedily, with penalties if diversity is on)."""
    if k < 0:
        raise ValueError("k must be non-negative")
    if artist_penalty < 0 or genre_penalty < 0:
        raise ValueError("diversity penalties must be non-negative")

    strategy = get_scoring_mode(mode)
    scored = []
    for item in items:
        score, reasons = strategy.score(preferences, as_dict(item))
        scored.append((item, score, reasons))
    # Stable sort: ties keep catalog order.
    scored.sort(key=lambda result: result[1], reverse=True)

    if not diversity:
        return scored[:k]

    selected: List[Tuple[T, float, List[str]]] = []
    artist_counts: Counter = Counter()
    genre_counts: Counter = Counter()
    remaining = scored

    def penalized(result: Tuple[T, float, List[str]]) -> Tuple[float, List[str]]:
        song = as_dict(result[0])
        score, reasons = result[1], list(result[2])
        artist_repeats = artist_counts[_normalize(song.get("artist", ""))]
        genre_repeats = genre_counts[_normalize(song.get("genre", ""))]
        if artist_repeats and artist_penalty:
            points = artist_penalty * artist_repeats
            score -= points
            reasons.append(f"Diversity: artist already listed (-{points:g})")
        if genre_repeats and genre_penalty:
            points = genre_penalty * genre_repeats
            score -= points
            reasons.append(f"Diversity: genre already listed x{genre_repeats} (-{points:g})")
        return score, reasons

    while remaining and len(selected) < k:
        # Re-score what is left against what has been picked so far. max()
        # returns the first best item, so ties still keep the earlier rank.
        candidates = [(result, *penalized(result)) for result in remaining]
        best, best_score, best_reasons = max(candidates, key=lambda candidate: candidate[1])
        selected.append((best[0], best_score, best_reasons))
        remaining = [result for result in remaining if result is not best]
        song = as_dict(best[0])
        artist_counts[_normalize(song.get("artist", ""))] += 1
        genre_counts[_normalize(song.get("genre", ""))] += 1

    return selected


def _format_explanation(reasons: List[str]) -> str:
    """Join scoring reasons into a one-sentence explanation."""
    if not reasons:
        return "This song did not match the provided preferences."
    return "Matches your preferences: " + ", ".join(reasons) + "."


class Recommender:
    """Recommendation logic for Song and UserProfile objects."""

    def __init__(
        self,
        songs: List[Song],
        mode: ModeArg = "balanced",
        diversity: bool = False,
        artist_penalty: float = ARTIST_PENALTY,
        genre_penalty: float = GENRE_PENALTY,
    ):
        """Store the song catalog and the scoring strategy to recommend with."""
        self.songs = songs
        self.strategy = get_scoring_mode(mode)
        self.diversity = diversity
        self.artist_penalty = artist_penalty
        self.genre_penalty = genre_penalty

    @staticmethod
    def _preferences(user: UserProfile) -> Dict[str, object]:
        """Convert a UserProfile into the preference dict used for scoring."""
        return {
            "genre": user.favorite_genre,
            "mood": user.favorite_mood,
            "energy": user.target_energy,
            "tempo_bpm": user.target_tempo_bpm,
            "valence": user.target_valence,
            "danceability": user.target_danceability,
            "acousticness": 1.0 if user.likes_acoustic else 0.0,
            "popularity": user.target_popularity,
            "release_decade": user.preferred_decade,
            "mood_tags": user.mood_tags,
            "instrumentalness": user.target_instrumentalness,
            "speechiness": user.target_speechiness,
        }

    def rank(self, user: UserProfile, k: int = 5) -> List[Tuple[Song, float, List[str]]]:
        """Return the top-k (song, score, reasons) for the user."""
        return _rank(
            self.songs,
            vars,
            self._preferences(user),
            k,
            self.strategy,
            self.diversity,
            self.artist_penalty,
            self.genre_penalty,
        )

    def recommend(self, user: UserProfile, k: int = 5) -> List[Song]:
        """Return the top-k songs ranked by score for the user."""
        return [song for song, _, _ in self.rank(user, k)]

    def explain_recommendation(self, user: UserProfile, song: Song) -> str:
        """Explain in one sentence why a song matches the user."""
        _, reasons = self.strategy.score(self._preferences(user), vars(song))
        return _format_explanation(reasons)


def load_songs(csv_path: str) -> List[Dict]:
    """Load and type-convert songs from a CSV file."""
    required_fields = {
        "id",
        "title",
        "artist",
        "genre",
        "mood",
        "mood_tags",
        *ALL_NUMERIC_FEATURES.keys(),
    }

    with open(csv_path, newline="", encoding="utf-8") as csv_file:
        reader = csv.DictReader(csv_file)
        if reader.fieldnames is None:
            raise ValueError(f"{csv_path} does not contain a CSV header")
        missing_fields = required_fields.difference(reader.fieldnames)
        if missing_fields:
            raise ValueError(
                f"{csv_path} is missing required columns: {', '.join(sorted(missing_fields))}"
            )

        songs = []
        for row in reader:
            if not any(row.values()):
                continue
            song = {
                "id": int(row["id"]),
                "title": row["title"],
                "artist": row["artist"],
                "genre": row["genre"],
                "mood": row["mood"],
                "mood_tags": _parse_tags(row["mood_tags"]),
            }
            song.update({feature: float(row[feature]) for feature in ALL_NUMERIC_FEATURES})
            song["release_decade"] = int(song["release_decade"])
            songs.append(song)
        return songs


def score_song(
    user_prefs: Dict, song: Dict, mode: ModeArg = "balanced"
) -> Tuple[float, List[str]]:
    """Score a song with the chosen scoring mode and explain why."""
    return get_scoring_mode(mode).score(user_prefs, song)


def rank_songs(
    user_prefs: Dict,
    songs: Sequence[Dict],
    k: int = 5,
    mode: ModeArg = "balanced",
    diversity: bool = False,
    artist_penalty: float = ARTIST_PENALTY,
    genre_penalty: float = GENRE_PENALTY,
) -> List[Tuple[Dict, float, List[str]]]:
    """Return the top-k songs as (song, score, reasons), including any diversity penalties."""
    return _rank(
        songs, lambda song: song, user_prefs, k, mode, diversity, artist_penalty, genre_penalty
    )


def recommend_songs(
    user_prefs: Dict,
    songs: Sequence[Dict],
    k: int = 5,
    mode: ModeArg = "balanced",
    diversity: bool = False,
    artist_penalty: float = ARTIST_PENALTY,
    genre_penalty: float = GENRE_PENALTY,
) -> List[Tuple[Dict, float, str]]:
    """Return the top-k songs with their scores and matching preference reasons."""
    return [
        (song, score, _format_explanation(reasons))
        for song, score, reasons in rank_songs(
            user_prefs, songs, k, mode, diversity, artist_penalty, genre_penalty
        )
    ]
