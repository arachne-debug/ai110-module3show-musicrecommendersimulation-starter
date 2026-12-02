"""
Command line runner for the Music Recommender Simulation.

Loads the song catalog, scores every song against sample user profiles,
and prints the top recommendations as a table with the reasons for each score.

Run from the project root with:
    python -m src.main                          # balanced mode, every profile
    python -m src.main --mode energy-focused    # pick a scoring mode
    python -m src.main --mode all --profile pop # compare every mode for one profile
    python -m src.main --diverse                # penalize repeated artists / genres
    python -m src.main --list-modes
    python -m src.main --agent --profile conflicting   # plan, critique and revise (agentic loop)
    python -m src.main --evaluate                      # baseline vs agent metrics for every profile
    python -m src.main --agent -v                      # also stream the agent's log to the terminal

Every run writes a full DEBUG log to logs/recommender.log.
"""

import argparse
import textwrap
from pathlib import Path
from typing import Dict, List, Optional, Sequence

from tabulate import tabulate

from .agent import LOG_FILE, AgentResult, RecommendationAgent, configure_logging
from .explain import KnowledgeBase
from .metrics import aggregate_metrics, mean_metrics
from .recommender import (
    ARTIST_PENALTY,
    GENRE_PENALTY,
    SCORING_MODES,
    load_songs,
    rank_songs,
)

SONGS_CSV = Path(__file__).resolve().parent.parent / "data" / "songs.csv"
WIDTH = 78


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

# Listeners who use the advanced features (popularity, decade, mood tags,
# instrumentalness, speechiness).
ADVANCED_PROFILES = {
    "Nostalgic 80s Night Drive": {
        "genre": "synthwave", "mood": "moody", "energy": 0.7,
        "release_decade": 1980, "mood_tags": ["nostalgic", "cinematic"],
        "popularity": 55, "instrumentalness": 0.6,
    },
    "Hidden-Gem Study Session": {
        "mood": "focused", "energy": 0.35, "mood_tags": ["focused", "cozy"],
        "popularity": 30, "instrumentalness": 0.9, "speechiness": 0.03,
    },
    "Modern Hype Workout": {
        "genre": "hip-hop", "mood": "intense", "energy": 0.9,
        "mood_tags": ["pumped", "confident"], "release_decade": 2020,
        "popularity": 80, "speechiness": 0.3,
    },
}

ALL_PROFILES = {**STANDARD_PROFILES, **ADVERSARIAL_PROFILES, **ADVANCED_PROFILES}


def format_value(value: object) -> str:
    if isinstance(value, (list, tuple)):
        return "|".join(str(item) for item in value)
    return repr(value)


def recommendation_table(recommendations: list, confidences: Optional[Sequence[float]] = None) -> str:
    """Render ranked recommendations as a grid with each scoring reason on its own line.

    With confidences, adds a column showing how close each song comes to the best possible score.
    """
    from .reliability import confidence_label

    rows = []
    for rank, (song, score, reasons) in enumerate(recommendations, start=1):
        row = [
            rank,
            f"{song['title']}\n{song['artist']}",
            f"{song['genre']}\n{song['mood']}",
            f"{score:.2f}",
        ]
        if confidences is not None:
            row.append(f"{confidences[rank - 1]:.0%}\n{confidence_label(confidences[rank - 1])}")
        row.append("\n".join(reasons) if reasons else "No preferences matched")
        rows.append(row)
    headers = ["#", "Song / Artist", "Genre / Mood", "Score"]
    colalign = ["right", "left", "left", "right"]
    if confidences is not None:
        headers.append("Fit")
        colalign.append("right")
    headers.append("Why (score breakdown)")
    colalign.append("left")
    return tabulate(
        rows, headers=headers, tablefmt="rounded_grid", colalign=colalign, disable_numparse=True
    )


def print_recommendations(
    name: str, user_prefs: dict, recommendations: list, mode: str, diversity: bool
) -> None:
    """Print a header for the profile, then the recommendation table."""
    profile = ", ".join(f"{key}={format_value(value)}" for key, value in user_prefs.items())
    diversity_note = (
        f"on (artist -{ARTIST_PENALTY:g}, genre -{GENRE_PENALTY:g} per repeat)"
        if diversity
        else "off"
    )
    print("=" * WIDTH)
    print(f" {name}: top {len(recommendations)}")
    print(f" Profile:   {profile or '(none)'}")
    print(f" Mode:      {mode}: {SCORING_MODES[mode].description}")
    print(f" Diversity: {diversity_note}")
    print("=" * WIDTH)
    print(recommendation_table(recommendations))
    print()


def select_profiles(query: Optional[str]) -> Dict[str, dict]:
    """Return every profile, or those whose name contains the query (case-insensitive)."""
    if not query:
        return ALL_PROFILES
    matches = {name: prefs for name, prefs in ALL_PROFILES.items() if query.casefold() in name.casefold()}
    if not matches:
        raise SystemExit(
            f"No profile matches {query!r}. Profiles: " + "; ".join(ALL_PROFILES)
        )
    return matches


def parse_args(argv: Optional[List[str]] = None) -> argparse.Namespace:
    parser = argparse.ArgumentParser(description="Music Recommender Simulation")
    parser.add_argument(
        "--mode",
        default="balanced",
        choices=[*SCORING_MODES, "all"],
        help="scoring strategy to rank with ('all' runs every mode)",
    )
    parser.add_argument(
        "--profile", help="only run profiles whose name contains this text, e.g. 'lofi'"
    )
    parser.add_argument("-k", type=int, default=5, help="number of songs to recommend")
    parser.add_argument(
        "--diverse",
        action="store_true",
        help="penalize songs whose artist or genre is already in the top list",
    )
    parser.add_argument("--list-modes", action="store_true", help="describe the scoring modes and exit")
    parser.add_argument(
        "--agent",
        action="store_true",
        help="run the agentic loop: plan, rank, critique for bias, revise, and explain with citations",
    )
    parser.add_argument(
        "--evaluate",
        action="store_true",
        help="compare the baseline ranking with the agent's for every selected profile",
    )
    parser.add_argument(
        "--max-iterations", type=int, default=3, help="agent revision budget (default 3)"
    )
    parser.add_argument("-v", "--verbose", action="store_true", help="stream the agent log to the terminal")
    return parser.parse_args(argv)


def wrap(text: str, indent: str = "   ") -> str:
    return textwrap.fill(
        text, width=WIDTH, initial_indent=indent, subsequent_indent=indent + "  ", break_on_hyphens=False
    )


def print_agent_result(result: AgentResult) -> None:
    """Print the agent's plan, its decision trace, and the final list with fit, flags and citations."""
    profile = ", ".join(f"{key}={format_value(value)}" for key, value in result.preferences.items())
    print("=" * WIDTH)
    print(f" {result.name}: agent run")
    print(f" Profile: {profile or '(none)'}")
    print("=" * WIDTH)
    print(" Plan:")
    for number, line in enumerate(result.plan, start=1):
        print(wrap(f"{number}. {line}"))
    print(" Trace:")
    for step in result.steps:
        if step.kind in ("act", "observe", "revise", "accept", "reject", "stop", "error", "final"):
            print(wrap(f"{step.kind:>7}: {step.message}"))

    final = result.final
    if final is None:
        print(" No recommendations: every attempt failed (see logs/recommender.log).\n")
        return
    print(f"\n Final list ({final.label}), reliability {final.reliability.summary()}")
    print(recommendation_table(final.results, final.reliability.song_confidence))

    print(" Bias check:")
    if not final.flags:
        print("   none found")
    for flag in final.flags:
        print(wrap(f"[{flag.severity}] {flag.message} [{flag.citation}]"))

    print(" Grounded explanations (retrieved from data/knowledge_base.json):")
    for rank, (explanation, validation) in enumerate(zip(final.explanations, final.validations), start=1):
        status = "valid" if validation.passed else "INVALID: " + "; ".join(validation.issues)
        print(wrap(f"{rank}. {explanation.title} ({status}): {explanation.context or 'no passage found'}"))

    metrics = ", ".join(f"{key.replace('_', ' ')} {value:.2f}" for key, value in final.metrics.items())
    print(" Metrics:")
    print(wrap(metrics))
    print()


def print_evaluation(songs: list, agent: RecommendationAgent, profiles: Dict[str, dict], mode: str, diversity: bool) -> None:
    """Score every profile two ways, the plain ranking and the agent's revised one, and compare."""
    rows, baseline_lists, agent_lists = [], {}, {}
    baseline_metrics, agent_metrics = [], []
    for name, prefs in profiles.items():
        result = agent.run(name, prefs, mode=mode, diversity=diversity)
        if result.final is None or not result.attempts:
            rows.append([name, "error", "error", "-", "-", "-"])
            continue
        baseline, final = result.attempts[0], result.final
        baseline_lists[name], agent_lists[name] = baseline.results, final.results
        baseline_metrics.append(baseline.metrics)
        agent_metrics.append(final.metrics)
        valid = sum(v.passed for v in final.validations)
        rows.append([
            name,
            f"{baseline.reliability.score:.2f} {baseline.reliability.label}",
            f"{final.reliability.score:.2f} {final.reliability.label}",
            final.label,
            ", ".join(flag.code for flag in final.flags) or "-",
            f"{valid}/{len(final.validations)}",
        ])
    print("Reliability per profile (baseline = first attempt, before any revision)")
    print(tabulate(
        rows,
        headers=["Profile", "Baseline", "Agent", "Agent's final setting", "Remaining flags", "Valid expl."],
        tablefmt="rounded_grid",
        maxcolwidths=[24, None, None, 18, 26, None],
    ))

    base_avg, agent_avg = mean_metrics(baseline_metrics), mean_metrics(agent_metrics)
    base_agg, agent_agg = aggregate_metrics(baseline_lists, songs), aggregate_metrics(agent_lists, songs)
    summary = [[key.replace("_", " "), f"{base_avg[key]:.2f}", f"{agent_avg[key]:.2f}"] for key in base_avg]
    summary += [
        ["catalog coverage", f"{base_agg['catalog_coverage']:.2f}", f"{agent_agg['catalog_coverage']:.2f}"],
        ["exposure gini (lower = fairer)", f"{base_agg['exposure_gini']:.2f}", f"{agent_agg['exposure_gini']:.2f}"],
        [
            "most recommended song",
            f"{base_agg['most_exposed_song']} ({base_agg['most_exposed_share']:.0%} of lists)",
            f"{agent_agg['most_exposed_song']} ({agent_agg['most_exposed_share']:.0%} of lists)",
        ],
    ]
    print("\nAverage metrics across profiles")
    print(tabulate(summary, headers=["Metric", "Baseline", "Agent"], tablefmt="rounded_grid"))
    never = agent_agg["never_recommended"]
    print(f"\nNever recommended by the agent: {', '.join(never) if never else 'none'}")


def main(argv: Optional[List[str]] = None) -> None:
    """Load songs, recommend for the selected profiles and modes, and print the results."""
    args = parse_args(argv)

    if args.list_modes:
        print(tabulate(
            [[name, strategy.description] for name, strategy in SCORING_MODES.items()],
            headers=["Mode", "What it prioritizes"],
            tablefmt="rounded_grid",
        ))
        return

    profiles = select_profiles(args.profile)
    if (args.agent or args.evaluate) and args.mode == "all":
        raise SystemExit("--agent and --evaluate start from one mode; pick one instead of 'all'.")
    configure_logging(LOG_FILE, verbose=args.verbose)
    songs = load_songs(str(SONGS_CSV))
    print(f"Loaded songs: {len(songs)}\n")

    if args.agent or args.evaluate:
        agent = RecommendationAgent(
            songs, KnowledgeBase.load(), k=args.k, max_iterations=args.max_iterations
        )
        if args.evaluate:
            print_evaluation(songs, agent, profiles, args.mode, args.diverse)
        else:
            for name, user_prefs in profiles.items():
                print_agent_result(agent.run(name, user_prefs, mode=args.mode, diversity=args.diverse))
        print(f"\nFull log: {LOG_FILE.relative_to(Path.cwd()) if LOG_FILE.is_relative_to(Path.cwd()) else LOG_FILE}")
        return

    modes = list(SCORING_MODES) if args.mode == "all" else [args.mode]
    for name, user_prefs in profiles.items():
        for mode in modes:
            recommendations = rank_songs(
                user_prefs, songs, k=args.k, mode=mode, diversity=args.diverse
            )
            print_recommendations(name, user_prefs, recommendations, mode, args.diverse)


if __name__ == "__main__":
    main()
