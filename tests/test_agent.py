import logging

import pytest

from src.agent import RecommendationAgent, configure_logging
from src.explain import (
    Document,
    KnowledgeBase,
    detect_bias,
    explain,
    validate_explanation,
)
from src.metrics import aggregate_metrics, gini, list_metrics
from src.recommender import BALANCED, ENERGY_FOCUSED, load_songs, rank_songs
from src.reliability import ReliabilityReport, assess, critique, should_accept

CONFLICTING = {
    "genre": "classical", "mood": "melancholic", "energy": 0.95,
    "tempo_bpm": 160, "acousticness": 0.0,
}
POP = {
    "genre": "pop", "mood": "happy", "energy": 0.85, "tempo_bpm": 125,
    "valence": 0.8, "danceability": 0.85, "acousticness": 0.1,
}


@pytest.fixture(scope="module")
def songs():
    return load_songs("data/songs.csv")


@pytest.fixture(scope="module")
def kb():
    return KnowledgeBase.load()


@pytest.fixture
def agent(songs, kb):
    configure_logging(None)
    return RecommendationAgent(songs, kb)


# --- Scoring breakdown --------------------------------------------------------

def test_breakdown_sums_to_score_and_max_score_counts_only_set_preferences(songs):
    song = songs[0]
    contributions = BALANCED.breakdown(POP, song)

    assert sum(c.points for c in contributions) == pytest.approx(BALANCED.score(POP, song)[0])
    assert BALANCED.max_score(POP) == 30 + 30 + 5 * 8
    assert BALANCED.max_score({"energy": 0.5}) == 8
    assert BALANCED.max_score({}) == 0


# --- Retrieval (RAG) ----------------------------------------------------------

def test_retrieval_ranks_topic_matches_first(kb):
    hits = kb.retrieve(["lofi", "chill"], k=2)

    assert hits[0].document.id == "genre-lofi"
    assert all(hit.score > 0 for hit in hits)


def test_retrieval_with_no_terms_returns_nothing(kb):
    assert kb.retrieve([None, "  "]) == []


def test_knowledge_base_rejects_duplicate_ids():
    doc = Document("x", "genre", ("pop",), "text")
    with pytest.raises(ValueError, match="Duplicate"):
        KnowledgeBase([doc, doc])


def test_explanation_cites_the_songs_own_genre(songs, kb):
    gym_hero = next(song for song in songs if song["title"] == "Gym Hero")
    result = (gym_hero, *BALANCED.score({"mood": "intense", "speechiness": 0.3}, gym_hero))

    explanation = explain(result, {"mood": "intense", "speechiness": 0.3}, BALANCED, kb)

    assert "genre-pop" in explanation.citations
    assert "genre-hip-hop" not in explanation.citations


# --- Validation ---------------------------------------------------------------

def _explained(songs, kb, prefs=POP):
    result = rank_songs(prefs, songs, k=1)[0]
    return result, explain(result, prefs, BALANCED, kb)


def test_valid_explanation_passes(songs, kb):
    result, explanation = _explained(songs, kb)

    validation = validate_explanation(explanation, result, POP, BALANCED, kb)

    assert validation.passed, validation.issues
    assert len(explanation.citations) == 2


def test_validation_catches_inflated_claim(songs, kb):
    result, explanation = _explained(songs, kb)
    explanation.reasons[0] = "Genre match (+50)"

    issues = validate_explanation(explanation, result, POP, BALANCED, kb).issues

    assert any("not supported" in issue for issue in issues)
    assert any("add up to" in issue for issue in issues)


def test_validation_catches_bad_citations(songs, kb):
    result, explanation = _explained(songs, kb)
    explanation.citations += ["made-up-source", "genre-metal"]
    explanation.retrieved_ids.append("genre-metal")

    issues = validate_explanation(explanation, result, POP, BALANCED, kb).issues

    assert any("unknown source [made-up-source]" in issue for issue in issues)
    assert any("[genre-metal] for a pop song" in issue for issue in issues)


def test_validation_accepts_diversity_penalties(songs, kb):
    prefs = {"genre": "lofi", "mood": "chill"}
    results = rank_songs(prefs, songs, k=3, diversity=True)

    for result in results:
        explanation = explain(result, prefs, BALANCED, kb)
        assert validate_explanation(explanation, result, prefs, BALANCED, kb).passed


# --- Bias detection -----------------------------------------------------------

def _codes(prefs, songs, strategy=BALANCED, **kwargs):
    results = rank_songs(prefs, songs, k=5, mode=strategy, **kwargs)
    return [flag.code for flag in detect_bias(prefs, results, songs, strategy)]


def test_bias_detects_labels_overriding_sound(songs):
    assert "label_over_sound" in _codes(CONFLICTING, songs)
    assert "label_over_sound" not in _codes(CONFLICTING, songs, ENERGY_FOCUSED)


def test_bias_detects_unknown_labels_and_empty_profiles(songs):
    assert _codes({"genre": "k-pop", "mood": "sad", "energy": 0.9}, songs).count("unknown_label") == 2
    assert _codes({}, songs) == ["no_preferences"]


def test_bias_detects_repetition_and_popularity_skew(songs):
    assert "artist_repetition" in _codes({"genre": "lofi", "mood": "chill"}, songs)
    assert "popularity_skew" in _codes(POP, songs)


def test_warnings_are_listed_before_info(songs):
    results = rank_songs({"genre": "k-pop", "energy": 0.9}, songs, k=5)
    severities = [flag.severity for flag in detect_bias({"genre": "k-pop", "energy": 0.9}, results, songs, BALANCED)]

    assert severities == sorted(severities, key=lambda severity: severity != "warning")


# --- Metrics ------------------------------------------------------------------

def test_gini_bounds():
    assert gini([1, 1, 1, 1]) == 0
    assert gini([0, 0, 0, 4]) == pytest.approx(0.75)
    assert gini([]) == 0


def test_list_metrics(songs):
    metrics = list_metrics({"genre": "lofi", "mood": "chill"}, rank_songs({"genre": "lofi", "mood": "chill"}, songs, k=4), BALANCED)

    assert metrics["top_fit"] == 1.0
    assert metrics["label_hit_rate"] == 1.0
    assert metrics["artist_variety"] == 0.75  # LoRoom appears twice
    assert 0 <= metrics["novelty"] <= 1


def test_aggregate_metrics_track_exposure(songs):
    lists = {"a": rank_songs(POP, songs, k=2), "b": rank_songs(POP, songs, k=2)}

    aggregate = aggregate_metrics(lists, songs)

    assert aggregate["most_exposed_song"] == "Sunrise City"
    assert aggregate["most_exposed_share"] == 1.0
    assert aggregate["catalog_coverage"] == pytest.approx(2 / 18)


# --- Reliability and self-critique ----------------------------------------------

def test_reliability_is_higher_for_a_clear_match(songs, kb):
    def reliability(prefs):
        results = rank_songs(prefs, songs, k=5)
        validations = [validate_explanation(explain(r, prefs, BALANCED, kb), r, prefs, BALANCED, kb) for r in results]
        return assess(prefs, results, BALANCED, validations, detect_bias(prefs, results, songs, BALANCED))

    clear, unknown = reliability(POP), reliability({"genre": "k-pop", "mood": "sad", "energy": 0.9})

    assert 0 <= unknown.score < clear.score <= 1
    assert clear.label == "high"
    assert unknown.label == "low"
    assert len(clear.song_confidence) == 5


def test_critique_puts_untried_fixes_first(songs):
    results = rank_songs({"genre": "lofi", "mood": "chill"}, songs, k=5)
    flags = detect_bias({"genre": "lofi", "mood": "chill"}, results, songs, BALANCED)

    assert critique(flags, [])[0].action == "enable_diversity"
    after_trying = critique(flags, ["enable_diversity"])
    assert len(after_trying) == len(flags)  # issues are still reported...
    assert not [c for c in after_trying if c.action and c.action != "enable_diversity"]  # ...but nothing new to try


def test_should_accept_rejects_a_worse_revision():
    def report(score):
        return ReliabilityReport(score, "x", 0, 0, 0, 0)

    assert should_accept(report(0.5), report(0.6))
    assert not should_accept(report(0.5), report(0.5))                      # changed nothing
    assert should_accept(report(0.5), report(0.49), resolved_issue=True)    # small cost, issue fixed
    assert not should_accept(report(0.5), report(0.49))
    assert not should_accept(report(0.5), report(0.4), resolved_issue=True)


def test_agent_drops_a_revision_that_fixes_nothing(agent):
    # Diversity only reorders the lofi list; LoRoom is still in it twice.
    result = agent.run("lofi", {"genre": "lofi", "mood": "chill", "energy": 0.38, "tempo_bpm": 75, "acousticness": 0.8})

    assert result.final.diversity is False
    assert any(step.kind == "reject" and "still present" in step.message for step in result.steps)


# --- Agent loop and logging -----------------------------------------------------

def test_agent_fixes_the_conflicting_profile(agent):
    result = agent.run("conflicting", CONFLICTING)

    assert result.final.mode == "energy-focused"
    assert result.final.results[0][0]["title"] == "Iron Horizon"
    assert result.final.reliability.score > result.attempts[0].reliability.score
    assert [step.kind for step in result.steps].count("accept") == 1


def test_agent_does_not_fake_confidence_for_unfixable_profiles(agent):
    result = agent.run("k-pop", {"genre": "k-pop", "mood": "sad", "energy": 0.9})

    assert len(result.attempts) == 1
    assert result.final.reliability.label == "low"


def test_agent_logs_and_drops_invalid_input(agent, caplog):
    with caplog.at_level(logging.WARNING, logger="recommender"):
        result = agent.run("bad", {"genre": "pop", "energy": "loud", "tempo_bpm": float("nan"), "volume": 11})

    assert result.preferences == {"genre": "pop"}
    assert len(result.errors) == 3
    assert "dropped invalid preference energy='loud'" in caplog.text
    assert "ignored unknown preference volume=11" in caplog.text
    assert result.final is not None


def test_agent_falls_back_on_unknown_mode(agent):
    result = agent.run("x", POP, mode="loudest")

    assert result.final.mode == "balanced"
    assert "unknown mode 'loudest'" in result.errors


def test_agent_reverts_a_revision_that_lowers_reliability(agent, monkeypatch):
    original = agent.attempt

    def worse_second_try(prefs, mode, diversity):
        attempt = original(prefs, mode, diversity)
        if mode == "energy-focused":
            attempt.reliability.score = 0.0
        return attempt

    monkeypatch.setattr(agent, "attempt", worse_second_try)
    result = agent.run("conflicting", CONFLICTING)

    assert result.final.mode == "balanced"
    assert any(step.kind == "reject" for step in result.steps)


def test_agent_logs_failures_and_keeps_last_good_list(agent, monkeypatch, caplog):
    original = agent.attempt
    calls = []

    def fail_on_revision(prefs, mode, diversity):
        calls.append(mode)
        if len(calls) > 1:
            raise RuntimeError("scoring service down")
        return original(prefs, mode, diversity)

    monkeypatch.setattr(agent, "attempt", fail_on_revision)
    with caplog.at_level(logging.ERROR, logger="recommender"):
        result = agent.run("conflicting", CONFLICTING)

    assert result.final.mode == "balanced"
    assert "scoring service down" in caplog.text
    assert any("iteration 2 failed" in error for error in result.errors)


def test_agent_respects_iteration_budget(songs, kb):
    configure_logging(None)
    result = RecommendationAgent(songs, kb, max_iterations=1).run("conflicting", CONFLICTING)

    assert len(result.attempts) == 1
    assert result.steps[-2].message.startswith("iteration budget used")


def test_configure_logging_writes_a_log_file(tmp_path, agent):
    log_file = tmp_path / "logs" / "run.log"
    configure_logging(log_file)
    agent.run("pop", POP)
    configure_logging(None)

    text = log_file.read_text()
    assert "[pop] act: iteration 1" in text
    assert "DEBUG" in text


# --- CLI ------------------------------------------------------------------------

def test_cli_agent_and_evaluate(tmp_path, monkeypatch, capsys):
    import src.main as cli

    monkeypatch.setattr(cli, "LOG_FILE", tmp_path / "cli.log")
    cli.main(["--agent", "--profile", "conflicting"])
    agent_output = capsys.readouterr().out
    cli.main(["--evaluate", "--profile", "lofi"])
    evaluate_output = capsys.readouterr().out

    assert "revise: trying switch_mode:energy-focused" in agent_output
    assert "[bias-popularity]" in agent_output
    assert "(valid)" in agent_output
    assert "Chill Lofi" in evaluate_output
    assert "exposure gini" in evaluate_output
    configure_logging(None)
