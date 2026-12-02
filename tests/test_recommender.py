from src.recommender import (
    Recommender,
    Song,
    UserProfile,
    load_songs,
    rank_songs,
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


# --- Challenge 1: advanced song features ------------------------------------

def test_load_songs_parses_advanced_features():
    song = load_songs("data/songs.csv")[0]

    assert song["popularity"] == 82.0
    assert song["release_decade"] == 2010
    assert song["mood_tags"] == ("euphoric", "uplifting")
    assert song["instrumentalness"] == 0.02
    assert song["speechiness"] == 0.06


def test_mood_tags_earn_partial_credit_per_matched_tag():
    song = {"mood_tags": ("nostalgic", "warm")}

    full, _ = score_song({"mood_tags": ["Nostalgic", "warm"]}, song)
    half, reasons = score_song({"mood_tags": "nostalgic|euphoric"}, song)
    none, _ = score_song({"mood_tags": ["aggressive"]}, song)

    assert full == 10
    assert half == 5
    assert none == 0
    assert reasons == ["Mood tags nostalgic (+5.0)"]


def test_advanced_numeric_features_score_by_closeness():
    song = {"release_decade": 1980, "popularity": 60, "instrumentalness": 0.5, "speechiness": 0.1}

    exact, _ = score_song(
        {"release_decade": 1980, "popularity": 60, "instrumentalness": 0.5, "speechiness": 0.1}, song
    )
    two_decades_off, _ = score_song({"release_decade": 2000}, song)
    far_off, _ = score_song({"release_decade": 1900}, song)

    assert exact == 32
    assert round(two_decades_off, 6) == 4.8  # 8 * (1 - 20 / 50)
    assert far_off == 0


def test_missing_song_feature_is_skipped_not_an_error():
    score, reasons = score_song({"popularity": 50, "genre": "pop"}, {"genre": "pop"})

    assert score == 30
    assert reasons == ["Genre match (+30)"]


# --- Challenge 2: scoring modes ---------------------------------------------

def test_scoring_modes_change_the_ranking():
    songs = load_songs("data/songs.csv")
    conflicting = {
        "genre": "classical", "mood": "melancholic", "energy": 0.95,
        "tempo_bpm": 160, "acousticness": 0.0,
    }

    balanced = recommend_songs(conflicting, songs, k=1, mode="balanced")
    energy = recommend_songs(conflicting, songs, k=1, mode="energy-focused")

    assert balanced[0][0]["title"] == "Winter Cathedral"
    assert energy[0][0]["title"] == "Iron Horizon"


def test_genre_first_beats_mood_first_for_a_genre_only_match():
    song = {"genre": "pop", "mood": "sad"}

    genre_first, _ = score_song({"genre": "pop", "mood": "happy"}, song, mode="genre-first")
    mood_first, _ = score_song({"genre": "pop", "mood": "happy"}, song, mode="mood-first")

    assert genre_first > mood_first


def test_unknown_mode_raises_helpful_error():
    import pytest

    with pytest.raises(ValueError, match="balanced"):
        score_song({}, {}, mode="loudest")


def test_recommender_class_accepts_a_mode():
    user = UserProfile(
        favorite_genre="lofi", favorite_mood="happy", target_energy=0.8, likes_acoustic=False
    )
    songs = make_small_recommender().songs

    assert Recommender(songs, mode="genre-first").recommend(user, k=1)[0].genre == "lofi"
    assert Recommender(songs, mode="mood-first").recommend(user, k=1)[0].mood == "happy"


# --- Challenge 3: diversity penalty -----------------------------------------

def _catalog():
    return [
        {"title": "A1", "artist": "Alpha", "genre": "pop", "mood": "happy"},
        {"title": "A2", "artist": "Alpha", "genre": "pop", "mood": "happy"},
        {"title": "B1", "artist": "Beta", "genre": "rock", "mood": "happy"},
    ]


def test_diversity_off_by_default_keeps_original_order():
    results = rank_songs({"genre": "pop", "mood": "happy"}, _catalog(), k=3)

    assert [song["title"] for song, _, _ in results] == ["A1", "A2", "B1"]


def test_diversity_penalizes_repeated_artist_and_genre():
    # All three songs tie at 30 on mood, so the penalties decide the order.
    results = rank_songs({"mood": "happy"}, _catalog(), k=3, diversity=True)

    assert [song["title"] for song, _, _ in results] == ["A1", "B1", "A2"]
    _, score, reasons = results[2]
    assert score == 30 - 15 - 8
    assert "Diversity: artist already listed (-15)" in reasons
    assert "Diversity: genre already listed x1 (-8)" in reasons


def test_diversity_penalty_matches_artist_case_insensitively():
    songs = [
        {"title": "One", "artist": "Neon Echo", "genre": "pop"},
        {"title": "Two", "artist": "  NEON echo", "genre": "rock"},
    ]

    results = rank_songs({}, songs, k=2, diversity=True, genre_penalty=0)

    assert results[1][1] == -15


# --- Challenge 4: summary table ---------------------------------------------

def test_recommendation_table_includes_every_reason():
    from src.main import recommendation_table

    songs = load_songs("data/songs.csv")
    results = rank_songs({"genre": "pop", "mood": "happy", "energy": 0.8}, songs, k=2)
    table = recommendation_table(results)

    assert "Sunrise City" in table
    for _, _, reasons in results:
        for reason in reasons:
            assert reason in table
