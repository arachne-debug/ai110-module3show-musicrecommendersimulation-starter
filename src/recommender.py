import csv
import math
from dataclasses import dataclass
from typing import Dict, List, Optional, Tuple


GENRE_WEIGHT = 30
MOOD_WEIGHT = 30
NUMERIC_WEIGHT = 8
NUMERIC_FEATURES = {
    "energy": 1.0,
    "tempo_bpm": 160.0,
    "valence": 1.0,
    "danceability": 1.0,
    "acousticness": 1.0,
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


def _score_preferences(
    preferences: Dict[str, object], song: Dict[str, object]
) -> Tuple[float, List[str]]:
    """Score a song against the preferences and return (score, reasons)."""
    score = 0.0
    reasons = []

    for feature, weight in (("genre", GENRE_WEIGHT), ("mood", MOOD_WEIGHT)):
        preference = preferences.get(feature)
        if preference is None or not str(preference).strip():
            continue
        if str(preference).strip().casefold() == str(song[feature]).strip().casefold():
            score += weight
            reasons.append(f"{feature.title()} match (+{weight})")

    for feature, value_range in NUMERIC_FEATURES.items():
        target = preferences.get(feature)
        if target is None:
            continue

        try:
            difference = abs(float(song[feature]) - float(target))
        except (TypeError, ValueError) as error:
            raise ValueError(f"{feature} preference and song value must be numeric") from error

        if not math.isfinite(difference):
            raise ValueError(f"{feature} preference and song value must be finite")

        similarity = max(0.0, 1.0 - difference / value_range)
        points = NUMERIC_WEIGHT * similarity
        score += points
        if points > 0:
            reasons.append(f"{feature.replace('_', ' ').title()} similarity (+{points:.1f})")

    return score, reasons


def _format_explanation(reasons: List[str]) -> str:
    """Join scoring reasons into a one-sentence explanation."""
    if not reasons:
        return "This song did not match the provided preferences."
    return "Matches your preferences: " + ", ".join(reasons) + "."


class Recommender:
    """Recommendation logic for Song and UserProfile objects."""

    def __init__(self, songs: List[Song]):
        """Store the song catalog to recommend from."""
        self.songs = songs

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
        }

    def recommend(self, user: UserProfile, k: int = 5) -> List[Song]:
        """Return the top-k songs ranked by score for the user."""
        if k < 0:
            raise ValueError("k must be non-negative")

        preferences = self._preferences(user)
        ranked_songs = sorted(
            self.songs,
            key=lambda song: _score_preferences(preferences, song.__dict__)[0],
            reverse=True,
        )
        return ranked_songs[:k]

    def explain_recommendation(self, user: UserProfile, song: Song) -> str:
        """Explain in one sentence why a song matches the user."""
        _, reasons = _score_preferences(self._preferences(user), song.__dict__)
        return _format_explanation(reasons)


def load_songs(csv_path: str) -> List[Dict]:
    """Load and type-convert songs from a CSV file."""
    required_fields = {
        "id",
        "title",
        "artist",
        "genre",
        "mood",
        *NUMERIC_FEATURES.keys(),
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
            }
            song.update({feature: float(row[feature]) for feature in NUMERIC_FEATURES})
            songs.append(song)
        return songs


def score_song(user_prefs: Dict, song: Dict) -> Tuple[float, List[str]]:
    """Score a song out of the available preference weights and explain why."""
    return _score_preferences(user_prefs, song)


def recommend_songs(
    user_prefs: Dict, songs: List[Dict], k: int = 5
) -> List[Tuple[Dict, float, str]]:
    """Return the top-k songs with their scores and matching preference reasons."""
    if k < 0:
        raise ValueError("k must be non-negative")

    scored_songs = [
        (song, score, _format_explanation(reasons))
        for song in songs
        for score, reasons in [score_song(user_prefs, song)]
    ]
    return sorted(scored_songs, key=lambda result: result[1], reverse=True)[:k]
