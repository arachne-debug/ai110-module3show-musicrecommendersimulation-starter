"""
Reliability scoring and self-critique.

Confidence is never higher than the evidence: it rises with how close the
songs come to the best possible score and with how many explanations passed
validation, and it falls for each bias flag the critique raises.
"""

from dataclasses import dataclass, field
from typing import List, Mapping, Optional, Sequence

from .explain import BiasFlag, Result, ValidationResult, base_fit
from .recommender import ScoringStrategy

# Weights of the reliability score (they sum to 1 before penalties).
TOP_FIT_WEIGHT = 0.5
MEAN_FIT_WEIGHT = 0.3
VALIDATION_WEIGHT = 0.2
FLAG_PENALTY = {"warning": 0.15, "info": 0.05}

HIGH_CONFIDENCE = 0.75
MEDIUM_CONFIDENCE = 0.5


def confidence_label(value: float) -> str:
    if value >= HIGH_CONFIDENCE:
        return "high"
    if value >= MEDIUM_CONFIDENCE:
        return "medium"
    return "low"


@dataclass
class ReliabilityReport:
    score: float
    label: str
    top_fit: float
    mean_fit: float
    validation_rate: float
    penalty: float
    song_confidence: List[float] = field(default_factory=list)

    def summary(self) -> str:
        return (
            f"{self.score:.2f} ({self.label}): top fit {self.top_fit:.0%}, mean fit {self.mean_fit:.0%}, "
            f"explanations valid {self.validation_rate:.0%}, bias penalty -{self.penalty:.2f}"
        )


def assess(
    preferences: Mapping[str, object],
    results: Sequence[Result],
    strategy: ScoringStrategy,
    validations: Sequence[ValidationResult],
    flags: Sequence[BiasFlag],
) -> ReliabilityReport:
    """Score how much to trust a ranked list, from 0 (not at all) to 1."""
    fits = [base_fit(preferences, song, strategy) for song, _, _ in results]
    top_fit = fits[0] if fits else 0.0
    mean_fit = sum(fits) / len(fits) if fits else 0.0
    validation_rate = sum(v.passed for v in validations) / len(validations) if validations else 0.0
    penalty = sum(FLAG_PENALTY.get(flag.severity, 0.0) for flag in flags)
    raw = TOP_FIT_WEIGHT * top_fit + MEAN_FIT_WEIGHT * mean_fit + VALIDATION_WEIGHT * validation_rate - penalty
    score = min(1.0, max(0.0, raw))
    return ReliabilityReport(
        score=score,
        label=confidence_label(score),
        top_fit=top_fit,
        mean_fit=mean_fit,
        validation_rate=validation_rate,
        penalty=penalty,
        song_confidence=fits,
    )


@dataclass(frozen=True)
class Critique:
    """One self-critique finding: what is wrong, and the fix to try next (if any)."""

    issue: str
    severity: str
    action: Optional[str]
    code: str = ""


def critique(flags: Sequence[BiasFlag], tried_actions: Sequence[str]) -> List[Critique]:
    """Turn bias flags into critiques; the first one with an untried action is what to fix next."""
    critiques = [Critique(flag.message, flag.severity, flag.action, flag.code) for flag in flags]
    untried = [c for c in critiques if c.action and c.action not in tried_actions]
    rest = [c for c in critiques if c not in untried]
    return untried + rest


def should_accept(
    current: ReliabilityReport,
    candidate: ReliabilityReport,
    tolerance: float = 0.02,
    resolved_issue: bool = False,
) -> bool:
    """Self-check before keeping a revision.

    Keep it if it makes the list more reliable, or if it fixed the issue it
    targeted at a cost of at most `tolerance`. A revision that fixed nothing
    and gained nothing is dropped, so the agent never changes a list for show.
    """
    if candidate.score > current.score + 1e-9:
        return True
    return resolved_issue and candidate.score >= current.score - tolerance
