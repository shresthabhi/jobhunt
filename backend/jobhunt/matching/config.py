"""Load and check scoring.yaml, the hand-edited file that holds every number the scoring uses.

`load_config()` reads the file on every call (no cache), so an edit takes effect on the next
run. Anything wrong (the file, a type, a range, a pattern) raises `ConfigError` naming the key,
for example ``weights: must add up to 1, got 1.1``. There are no defaults to fall back on: a
key missing from the file is an error.

The checked config is turned into canonical JSON (sorted keys, no spaces); its SHA-256 names
the config in `match_configs`, so every run records exactly which numbers produced it.
"""

from __future__ import annotations

import hashlib
import json
import re
from dataclasses import dataclass
from pathlib import Path
from typing import Annotated, Any, Literal

import yaml
from pydantic import BaseModel, ConfigDict, Field, StrictInt, StrictStr, ValidationError

from jobhunt.settings import get_settings

# --- value types --------------------------------------------------------------------------
Score = Annotated[float, Field(ge=0, le=1)]  # scores, weights, bars, cut-offs: 0..1
Years = Annotated[float, Field(ge=0)]
PositiveInt = Annotated[StrictInt, Field(gt=0)]
Word = Annotated[StrictStr, Field(min_length=1)]  # StrictStr: YAML's true/1 are rejected


class _Strict(BaseModel):
    """Every section: an unknown or misspelt key is an error, not silently ignored."""

    model_config = ConfigDict(extra="forbid", frozen=True)


# --- sections, mirroring scoring.yaml -----------------------------------------------------
class EmbeddingConfig(_Strict):
    model: Word
    requirements_max_chars: PositiveInt
    experience_max_chars: PositiveInt


class Weights(_Strict):
    title: Score
    requirements: Score
    experience: Score
    recency: Score


class TierBars(_Strict):
    title: Score
    requirements: Score
    experience: Score


class Tiers(_Strict):
    A: TierBars
    B: TierBars


class Shortlist(_Strict):
    min_title_score: Score


class Rescale(_Strict):
    low: Score
    high: Score


class FitWeights(_Strict):
    core: Score
    adjacent: Score
    stretch: Score


class PastTitleWeights(_Strict):
    most_recent: Score
    older: Score


class TitleConfig(_Strict):
    overlap_weight: Score
    rescale: Rescale
    fit_weights: FitWeights
    past_title_weights: PastTitleWeights
    bracket_pattern: Word
    spelling_merges: list[tuple[Word, Word]]  # a list, so the order survives the JSON round trip
    token_pattern: Word
    drop_word_pattern: Word
    abbreviations: dict[Word, Word]
    level_words: dict[Word, Word]
    noise_words: list[Word]


class EvidenceWeights(_Strict):
    used_in_experience: Score
    used_in_project: Score
    listed_only: Score


class RequirementsConfig(_Strict):
    keyword_weight: Score
    min_skill_count: PositiveInt
    no_description_score: Score = 0.0  # default: runs saved before 2026-12-25 scored these 0
    rescale: Rescale
    fallback_chars: PositiveInt
    heading_max_chars: PositiveInt
    heading_strip_chars: Word
    alias_boundary_chars: Word
    heading_pattern: Word
    end_heading_pattern: Word
    evidence_weights: EvidenceWeights
    case_sensitive_aliases: list[Word]
    skills: dict[Word, Annotated[list[Word], Field(min_length=1)]]


class RecencyConfig(_Strict):
    full_days: Annotated[StrictInt, Field(ge=0)]
    half_at_days: PositiveInt
    old_score: Score


class Confidence(_Strict):
    stated: Score
    description: Score
    title_level: Score
    similar_titles: Score


class SimilarTitles(_Strict):
    min_cosine: Score
    neighbours: PositiveInt


class DescriptionYears(_Strict):
    years_pattern: Word
    sentence_split_pattern: Word
    context_pattern: Word
    fresher_pattern: Word
    fresher_years: tuple[Years, Years]
    max_sentence_chars: PositiveInt
    max_min_years: Years
    max_max_years: Years


class ExperienceConfig(_Strict):
    missing_max_adds: Years
    under_penalty_per_year: Years
    over_penalty_per_year: Years
    over_floor: Score
    neutral_score: Score
    confidence: Confidence
    level_years: dict[Word, tuple[Years, Years]]
    seniority_years: dict[Word, Years]
    unknown_seniority_years: Years
    missing_min_years: Years
    similar_titles: SimilarTitles
    description: DescriptionYears


class ScoringConfig(_Strict):
    version: Literal[1]
    embedding: EmbeddingConfig
    weights: Weights
    tiers: Tiers
    shortlist: Shortlist
    title: TitleConfig
    requirements: RequirementsConfig
    recency: RecencyConfig
    experience: ExperienceConfig


# --- errors and the loaded result ---------------------------------------------------------
class ConfigError(Exception):
    """A problem in scoring.yaml. `key` is the dotted path (`tiers.A.title`) or `file`."""

    def __init__(self, key: str, message: str):
        super().__init__(f"{key}: {message}")
        self.key = key
        self.message = message


@dataclass(frozen=True)
class LoadedConfig:
    config: ScoringConfig
    raw_text: str  # the file as read, comments included
    body: dict[str, Any]  # what match_configs.body stores
    canonical_json: str
    sha256: str


def load_config(path: Path | None = None) -> LoadedConfig:
    """Read, parse and check the scoring config. Raises ConfigError on any problem."""
    path = path or get_settings().scoring_config_file
    try:
        raw_text = path.read_text(encoding="utf-8")
    except FileNotFoundError:
        raise ConfigError("file", f"not found: {path}") from None
    except (OSError, UnicodeDecodeError) as e:
        raise ConfigError("file", f"cannot read: {e}") from None
    try:
        data = yaml.safe_load(raw_text)
    except yaml.YAMLError as e:
        mark = getattr(e, "problem_mark", None)
        where = f" at line {mark.line + 1}" if mark is not None else ""
        problem = getattr(e, "problem", None) or str(e)
        raise ConfigError("file", f"invalid YAML{where}: {problem}") from None
    if not isinstance(data, dict) or not data:
        raise ConfigError("file", "empty or not a mapping")
    config = config_from_body(data)
    body = config.model_dump(mode="json")
    canonical = json.dumps(body, sort_keys=True, separators=(",", ":"), ensure_ascii=False)
    sha = hashlib.sha256(canonical.encode("utf-8")).hexdigest()
    return LoadedConfig(config, raw_text, body, canonical, sha)


def config_from_body(data: dict[str, Any]) -> ScoringConfig:
    """Check a config dict: from the file, or from a run's stored match_configs.body."""
    try:
        config = ScoringConfig.model_validate(data)
    except ValidationError as e:
        errors = e.errors()
        # A misspelt key gives both "missing" and "extra"; the extra one names the typo.
        err = next((x for x in errors if x["type"] == "extra_forbidden"), errors[0])
        got = err.get("input")
        shown = json.dumps(got, ensure_ascii=False, default=str)
        detail = (
            err["msg"]
            if err["type"] in ("missing", "extra_forbidden")
            else (f"{err['msg']}, got {shown[:80]}")
        )
        raise ConfigError(_path(err["loc"]), detail) from None
    _check(config)
    return config


def _path(loc: tuple[Any, ...]) -> str:
    """('title', 'noise_words', 12) -> 'title.noise_words[12]'."""
    out = ""
    for part in loc:
        if isinstance(part, int):
            out += f"[{part}]"
        elif part == "[key]":
            out += " (key)"
        else:
            out += f".{part}" if out else str(part)
    return out or "config"


# --- checks pydantic types cannot express ----------------------------------------------------
def _check(c: ScoringConfig) -> None:
    total = sum(c.weights.model_dump().values())
    if abs(total - 1) > 0.001:
        raise ConfigError("weights", f"must add up to 1, got {round(total, 4)}")

    for key, r in (
        ("title.rescale", c.title.rescale),
        ("requirements.rescale", c.requirements.rescale),
    ):
        if not r.low < r.high:
            raise ConfigError(key, f"low must be below high, got low {r.low}, high {r.high}")

    for bar in ("title", "requirements", "experience"):
        a, b = getattr(c.tiers.A, bar), getattr(c.tiers.B, bar)
        if a < b:
            raise ConfigError(f"tiers.A.{bar}", f"must be >= tiers.B.{bar} ({b}), got {a}")

    if not c.recency.half_at_days > c.recency.full_days:
        raise ConfigError(
            "recency.half_at_days",
            f"must be greater than full_days ({c.recency.full_days}), got {c.recency.half_at_days}",
        )

    d = c.experience.description
    if d.max_min_years > d.max_max_years:
        raise ConfigError(
            "experience.description.max_min_years",
            f"must be <= max_max_years ({d.max_max_years}), got {d.max_min_years}",
        )
    _pair("experience.description.fresher_years", d.fresher_years)
    for level, pair in c.experience.level_years.items():
        _pair(f"experience.level_years.{level}", pair)

    patterns = {
        "title.bracket_pattern": c.title.bracket_pattern,
        "title.token_pattern": c.title.token_pattern,
        "title.drop_word_pattern": c.title.drop_word_pattern,
        "requirements.heading_pattern": c.requirements.heading_pattern,
        "requirements.end_heading_pattern": c.requirements.end_heading_pattern,
        "requirements.alias_boundary_chars": f"[{c.requirements.alias_boundary_chars}]",
        "experience.description.years_pattern": d.years_pattern,
        "experience.description.sentence_split_pattern": d.sentence_split_pattern,
        "experience.description.context_pattern": d.context_pattern,
        "experience.description.fresher_pattern": d.fresher_pattern,
    }
    patterns |= {
        f"title.spelling_merges[{i}]": p for i, (p, _) in enumerate(c.title.spelling_merges)
    }
    compiled = {key: _compile(key, p) for key, p in patterns.items()}
    if compiled["experience.description.years_pattern"].groups < 1:
        raise ConfigError(
            "experience.description.years_pattern", "needs a group for the minimum years"
        )

    exact = set(c.requirements.case_sensitive_aliases)
    owner: dict[str, str] = {}
    for skill, aliases in c.requirements.skills.items():
        for alias in aliases:
            k = alias if alias in exact else alias.lower()
            if k in owner and owner[k] != skill:
                raise ConfigError(
                    f"requirements.skills.{skill}",
                    f"alias {alias!r} also belongs to {owner[k]!r}; an alias may name one skill",
                )
            owner[k] = skill


def _pair(key: str, pair: tuple[float, float]) -> None:
    low, high = pair
    if not 0 <= low <= high:
        raise ConfigError(key, f"must be [low, high] with 0 <= low <= high, got [{low}, {high}]")


def _compile(key: str, pattern: str) -> re.Pattern[str]:
    try:
        return re.compile(pattern, re.IGNORECASE)
    except re.error as e:
        raise ConfigError(key, f"invalid pattern: {e}") from None
