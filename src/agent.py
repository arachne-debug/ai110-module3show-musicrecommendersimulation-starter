"""
Agentic recommendation loop with planning and error logging.

    plan     -> validate the listener's preferences, note expected risks, and
                set the steps and the iteration budget
    act      -> rank songs with the current scoring mode / diversity setting
    observe  -> explain (RAG), validate the explanations, detect bias, score reliability
    critique -> pick the first untried fix suggested by the bias flags
    revise   -> re-rank with that fix; keep it only if reliability does not drop
    stop     -> when there is nothing left to fix or the iteration budget runs out

Every step goes into an AgentResult trace (printed by the CLI) and into the
"recommender" logger. configure_logging() writes the full DEBUG log to
logs/recommender.log; bad input and failures are logged rather than crashing.
"""

import logging
import math
from dataclasses import dataclass, field
from pathlib import Path
from typing import Dict, List, Mapping, Optional, Sequence, Tuple

from .explain import BiasFlag, Explanation, KnowledgeBase, ValidationResult, detect_bias, explain, validate_explanation
from .metrics import list_metrics
from .recommender import ALL_NUMERIC_FEATURES, SCORING_MODES, get_scoring_mode, rank_songs
from .reliability import ReliabilityReport, assess, critique, should_accept

LOG_FILE = Path(__file__).resolve().parent.parent / "logs" / "recommender.log"
LABEL_KEYS = ("genre", "mood")
logger = logging.getLogger("recommender.agent")


def configure_logging(log_file: Optional[Path] = LOG_FILE, verbose: bool = False) -> None:
    """Send DEBUG logs to a file and warnings (or INFO with verbose) to stderr. Safe to call twice."""
    root = logging.getLogger("recommender")
    root.setLevel(logging.DEBUG)
    for handler in list(root.handlers):
        root.removeHandler(handler)
        handler.close()

    console = logging.StreamHandler()
    console.setLevel(logging.INFO if verbose else logging.WARNING)
    console.setFormatter(logging.Formatter("%(levelname)s %(message)s"))
    root.addHandler(console)

    if log_file is not None:
        log_file.parent.mkdir(parents=True, exist_ok=True)
        file_handler = logging.FileHandler(log_file, encoding="utf-8")
        file_handler.setLevel(logging.DEBUG)
        file_handler.setFormatter(logging.Formatter("%(asctime)s %(levelname)-7s %(name)s: %(message)s"))
        root.addHandler(file_handler)


@dataclass
class Step:
    kind: str       # plan, act, observe, critique, revise, accept, reject, error, stop, final
    message: str


@dataclass
class Attempt:
    mode: str
    diversity: bool
    results: List[Tuple[Mapping[str, object], float, List[str]]]
    explanations: List[Explanation]
    validations: List[ValidationResult]
    flags: List[BiasFlag]
    metrics: Dict[str, float]
    reliability: ReliabilityReport

    @property
    def label(self) -> str:
        return f"{self.mode}{' + diversity' if self.diversity else ''}"


@dataclass
class AgentResult:
    name: str
    preferences: Dict[str, object]
    plan: List[str]
    steps: List[Step] = field(default_factory=list)
    attempts: List[Attempt] = field(default_factory=list)
    final: Optional[Attempt] = None
    errors: List[str] = field(default_factory=list)


class RecommendationAgent:
    """Plans, ranks, critiques, and revises a recommendation list for one listener at a time."""

    def __init__(
        self,
        songs: Sequence[Mapping[str, object]],
        knowledge_base: KnowledgeBase,
        k: int = 5,
        max_iterations: int = 3,
        tolerance: float = 0.02,
    ):
        if max_iterations < 1:
            raise ValueError("max_iterations must be at least 1")
        self.songs = songs
        self.knowledge_base = knowledge_base
        self.k = k
        self.max_iterations = max_iterations
        self.tolerance = tolerance

    # -- plan -----------------------------------------------------------------

    def _record(self, result: AgentResult, kind: str, message: str, level: int = logging.INFO) -> None:
        result.steps.append(Step(kind, message))
        logger.log(level, "[%s] %s: %s", result.name, kind, message)

    def sanitize(self, result: AgentResult, preferences: Mapping[str, object]) -> Dict[str, object]:
        """Keep valid preferences; log and drop anything the scorer can't use instead of crashing."""
        clean: Dict[str, object] = {}
        for key, value in preferences.items():
            if value is None:
                continue
            if key in LABEL_KEYS:
                clean[key] = str(value)
            elif key == "mood_tags":
                clean[key] = value
            elif key in ALL_NUMERIC_FEATURES:
                try:
                    number = float(value)
                    if not math.isfinite(number):
                        raise ValueError("not a finite number")
                except (TypeError, ValueError) as error:
                    message = f"dropped invalid preference {key}={value!r} ({error})"
                    result.errors.append(message)
                    self._record(result, "error", message, logging.WARNING)
                    continue
                clean[key] = number
            else:
                message = f"ignored unknown preference {key}={value!r}"
                result.errors.append(message)
                self._record(result, "error", message, logging.WARNING)
        return clean

    def make_plan(self, preferences: Mapping[str, object], mode: str, diversity: bool) -> List[str]:
        """Write the steps the agent will take, plus the risks it can already see from the profile."""
        plan = [
            f"Validate the {len(preferences)} usable preference(s).",
            f"Rank the top {self.k} songs with {mode} mode{' and diversity' if diversity else ''}.",
            "Explain each pick from the knowledge base and validate every claim.",
            "Critique the list for bias, then score its reliability.",
            f"Revise with the critique's fixes, at most {self.max_iterations - 1} time(s); "
            "keep a revision only if reliability does not drop.",
        ]
        catalog_labels = {
            label: {str(song.get(label, "")).strip().casefold() for song in self.songs} for label in LABEL_KEYS
        }
        for label in LABEL_KEYS:
            wanted = preferences.get(label)
            if wanted and str(wanted).strip().casefold() not in catalog_labels[label]:
                plan.append(f"Risk: {label} {str(wanted).strip()!r} is not in the catalog; expect low confidence.")
        if not preferences:
            plan.append("Risk: no preferences, so there is nothing to personalize on.")
        return plan

    # -- act + observe ---------------------------------------------------------

    def attempt(self, preferences: Mapping[str, object], mode: str, diversity: bool) -> Attempt:
        strategy = get_scoring_mode(mode)
        results = rank_songs(dict(preferences), self.songs, k=self.k, mode=strategy, diversity=diversity)
        explanations = [explain(r, preferences, strategy, self.knowledge_base) for r in results]
        validations = [
            validate_explanation(e, r, preferences, strategy, self.knowledge_base)
            for e, r in zip(explanations, results)
        ]
        flags = detect_bias(preferences, results, self.songs, strategy)
        return Attempt(
            mode=strategy.name,
            diversity=diversity,
            results=results,
            explanations=explanations,
            validations=validations,
            flags=flags,
            metrics=list_metrics(preferences, results, strategy),
            reliability=assess(preferences, results, strategy, validations, flags),
        )

    def _observe(self, result: AgentResult, attempt: Attempt) -> None:
        failed = [v for v in attempt.validations if not v.passed]
        for validation, explanation in zip(attempt.validations, attempt.explanations):
            for issue in validation.issues:
                self._record(result, "error", f"explanation for {explanation.title} failed validation: {issue}", logging.ERROR)
        flags = ", ".join(flag.code for flag in attempt.flags) or "none"
        self._record(
            result, "observe",
            f"{attempt.label}: reliability {attempt.reliability.summary()}; "
            f"{len(attempt.validations) - len(failed)}/{len(attempt.validations)} explanations valid; flags: {flags}",
        )

    # -- the loop --------------------------------------------------------------

    def run(
        self, name: str, preferences: Mapping[str, object], mode: str = "balanced", diversity: bool = False
    ) -> AgentResult:
        result = AgentResult(name=name, preferences={}, plan=[])
        if mode not in SCORING_MODES:
            self._record(result, "error", f"unknown mode {mode!r}; falling back to balanced", logging.WARNING)
            result.errors.append(f"unknown mode {mode!r}")
            mode = "balanced"

        clean = self.sanitize(result, preferences)
        result.preferences = clean
        result.plan = self.make_plan(clean, mode, diversity)
        for line in result.plan:
            self._record(result, "plan", line, logging.DEBUG)

        tried: List[str] = []
        target_code = ""
        current: Optional[Attempt] = None
        for iteration in range(1, self.max_iterations + 1):
            self._record(result, "act", f"iteration {iteration}: ranking with {mode}{' + diversity' if diversity else ''}")
            try:
                candidate = self.attempt(clean, mode, diversity)
            except Exception as error:  # log and keep the last good list rather than crash
                message = f"iteration {iteration} failed: {error}"
                result.errors.append(message)
                result.steps.append(Step("error", message))
                logger.exception("[%s] %s", name, message)
                break
            result.attempts.append(candidate)
            self._observe(result, candidate)

            if current is not None:
                resolved = target_code not in {flag.code for flag in candidate.flags}
                change = f"reliability {current.reliability.score:.2f} -> {candidate.reliability.score:.2f}"
                outcome = f"{target_code} {'resolved' if resolved else 'still present'}"
                if should_accept(current.reliability, candidate.reliability, self.tolerance, resolved):
                    self._record(result, "accept", f"kept {candidate.label}: {change}, {outcome}")
                    current = candidate
                else:
                    self._record(
                        result, "reject",
                        f"reverted to {current.label}: {candidate.label} gave {change}, {outcome}",
                    )
                    mode, diversity = current.mode, current.diversity
            else:
                current = candidate

            critiques = critique(current.flags, tried)
            for item in critiques:
                self._record(result, "critique", f"[{item.severity}] {item.issue}", logging.DEBUG)
            next_fix = next((c for c in critiques if c.action and c.action not in tried), None)
            if next_fix is None:
                self._record(result, "stop", "no untried fixes left")
                break
            if iteration == self.max_iterations:
                self._record(result, "stop", f"iteration budget used; untried fix: {next_fix.action}")
                break

            tried.append(next_fix.action)
            target_code = next_fix.code
            if next_fix.action.startswith("switch_mode:"):
                mode = next_fix.action.split(":", 1)[1]
            elif next_fix.action == "enable_diversity":
                diversity = True
            self._record(result, "revise", f"trying {next_fix.action} because: {next_fix.issue}")

        result.final = current
        if current is not None:
            self._record(result, "final", f"{current.label}, reliability {current.reliability.score:.2f} ({current.reliability.label})")
        return result
