from src.recommender import (
    Recommender,
    Song,
    UserProfile,
    load_songs,
    recommend_songs,
    score_song,
)

def make_small_recommender() -> Recommender:
    songs = [
        Song(
            id=1,
            title="Test Pop Track",
            artist="Test Artist",
            genre="pop",
            mood="happy",
            energy=0.8,
            tempo_bpm=120,
            valence=0.9,
            danceability=0.8,
            acousticness=0.2,
        ),
        Song(
            id=2,
            title="Chill Lofi Loop",
            artist="Test Artist",
            genre="lofi",
            mood="chill",
            energy=0.4,
            tempo_bpm=80,
            valence=0.6,
            danceability=0.5,
            acousticness=0.9,
        ),
    ]
    return Recommender(songs)


def test_recommend_returns_songs_sorted_by_score():
    user = UserProfile(
        favorite_genre="pop",
        favorite_mood="happy",
        target_energy=0.8,
        likes_acoustic=False,
    )
    rec = make_small_recommender()
    results = rec.recommend(user, k=2)

    assert len(results) == 2
    # Starter expectation: the pop, happy, high energy song should score higher
    assert results[0].genre == "pop"
    assert results[0].mood == "happy"


def test_explain_recommendation_returns_non_empty_string():
    user = UserProfile(
        favorite_genre="pop",
        favorite_mood="happy",
        target_energy=0.8,
        likes_acoustic=False,
    )
    rec = make_small_recommender()
    song = rec.songs[0]

    explanation = rec.explain_recommendation(user, song)
    assert isinstance(explanation, str)
    assert explanation.strip() != ""


def test_score_song_uses_equal_genre_and_mood_weights():
    song = {
        "genre": "pop",
        "mood": "happy",
        "energy": 0.8,
        "tempo_bpm": 120,
        "valence": 0.9,
        "danceability": 0.8,
        "acousticness": 0.2,
    }

    genre_score, _ = score_song({"genre": "pop"}, song)
    mood_score, _ = score_song({"mood": "happy"}, song)
    full_score, reasons = score_song(
        {
            "genre": "POP",
            "mood": "happy",
            "energy": 0.8,
            "tempo_bpm": 120,
            "valence": 0.9,
            "danceability": 0.8,
            "acousticness": 0.2,
        },
        song,
    )

    assert genre_score == mood_score == 30
    assert full_score == 100
    assert len(reasons) == 7


def test_recommend_songs_ranks_by_weighted_score():
    songs = [
        {"title": "Mood match", "genre": "rock", "mood": "happy", "energy": 0.8},
        {"title": "Genre match", "genre": "pop", "mood": "sad", "energy": 0.8},
    ]

    recommendations = recommend_songs(
        {"genre": "pop", "mood": "happy"}, songs, k=2
    )

    assert [song["title"] for song, _, _ in recommendations] == [
        "Mood match",
        "Genre match",
    ]
    assert [score for _, score, _ in recommendations] == [30, 30]


def test_load_songs_converts_csv_numeric_fields():
    songs = load_songs("data/songs.csv")

    assert songs
    assert songs[0]["id"] == 1
    assert songs[0]["energy"] == 0.82
    assert songs[0]["tempo_bpm"] == 118.0
