"""
Command line runner for the Music Recommender Simulation.

Loads the song catalog, scores every song against a sample user profile,
and prints the top recommendations with an explanation for each.

Run from the project root with:  python -m src.main
"""

from pathlib import Path

from .recommender import load_songs, recommend_songs, score_song

SONGS_CSV = Path(__file__).resolve().parent.parent / "data" / "songs.csv"
WIDTH = 60


# Typical listeners: each should get an obvious, intuitive top result.
STANDARD_PROFILES = {
    "High-Energy Pop": {
        "genre": "pop", "mood": "happy", "energy": 0.85, "tempo_bpm": 125,
        "valence": 0.8, "danceability": 0.85, "acousticness": 0.1,
    },
    "Chill Lofi": {
        "genre": "lofi", "mood": "chill", "energy": 0.38, "tempo_bpm": 75,
        "acousticness": 0.8,
    },
    "Deep Intense Rock": {
        "genre": "rock", "mood": "intense", "energy": 0.92, "tempo_bpm": 150,
        "valence": 0.45, "acousticness": 0.05,
    },
}

# Adversarial / edge-case listeners: designed to "trick" the scoring logic.
ADVERSARIAL_PROFILES = {
    # Labels say slow and sad, numbers say loud and fast.
    "Conflicting: Melancholic but 0.95 Energy": {
        "genre": "classical", "mood": "melancholic", "energy": 0.95,
        "tempo_bpm": 160, "acousticness": 0.0,
    },
    # Neither label exists in the catalog, so only numeric similarity counts.
    "Unknown Labels: K-Pop / Sad": {"genre": "k-pop", "mood": "sad", "energy": 0.9},
    # No song is both pop and chill: genre and mood pull in different directions.
    "Split Labels: Pop + Chill": {"genre": "pop", "mood": "chill", "energy": 0.5},
    # Messy capitalization and whitespace should still match.
    "Messy Casing: '  LoFi ' / 'CHILL'": {"genre": "  LoFi ", "mood": "CHILL"},
    # Targets outside the valid range: similarity must clamp at 0, never go negative.
    "Out of Range: energy 1.5, tempo 300": {"energy": 1.5, "tempo_bpm": 300},
    # No preferences at all: every song ties at 0.
    "Empty Profile": {},
}


def print_recommendations(name: str, user_prefs: dict, recommendations: list) -> None:
    """Print ranked recommendations with each scoring reason on its own line."""
    profile = ", ".join(f"{key}={value!r}" for key, value in user_prefs.items()) or "(none)"
    print("=" * WIDTH)
    print(f" {name}: top {len(recommendations)}")
    print(f" Profile: {profile}")
    print("=" * WIDTH)

    for rank, (song, score, _) in enumerate(recommendations, start=1):
        _, reasons = score_song(user_prefs, song)
        print(f"\n{rank}. {song['title']} — {song['artist']} ({song['genre']}, {song['mood']})")
        print(f"   Score: {score:.2f}")
        if reasons:
            for reason in reasons:
                print(f"     • {reason}")
        else:
            print("     • No preferences matched")

    print("\n" + "=" * WIDTH)


def main() -> None:
    """Load songs, recommend for every test profile, and print the results."""
    songs = load_songs(str(SONGS_CSV))
    print(f"Loaded songs: {len(songs)}\n")

    for name, user_prefs in {**STANDARD_PROFILES, **ADVERSARIAL_PROFILES}.items():
        recommendations = recommend_songs(user_prefs, songs, k=5)
        print_recommendations(name, user_prefs, recommendations)
        print()


if __name__ == "__main__":
    main()
