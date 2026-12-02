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


def print_recommendations(user_prefs: dict, recommendations: list) -> None:
    """Print ranked recommendations with each scoring reason on its own line."""
    profile = ", ".join(f"{key}={value}" for key, value in user_prefs.items())
    print("=" * WIDTH)
    print(f" Top {len(recommendations)} recommendations")
    print(f" Profile: {profile}")
    print("=" * WIDTH)

    for rank, (song, score, _) in enumerate(recommendations, start=1):
        _, reasons = score_song(user_prefs, song)
        print(f"\n{rank}. {song['title']} — {song['artist']}")
        print(f"   Score: {score:.2f}")
        if reasons:
            for reason in reasons:
                print(f"     • {reason}")
        else:
            print("     • No preferences matched")

    print("\n" + "=" * WIDTH)


def main() -> None:
    """Load songs, recommend for a sample profile, and print the results."""
    songs = load_songs(str(SONGS_CSV))
    print(f"Loaded songs: {len(songs)}\n")

    # Starter example profile
    user_prefs = {"genre": "pop", "mood": "happy", "energy": 0.8}

    recommendations = recommend_songs(user_prefs, songs, k=5)
    print_recommendations(user_prefs, recommendations)


if __name__ == "__main__":
    main()
