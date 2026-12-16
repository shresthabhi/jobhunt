"""Text rules copied from the scoring notebook: titles, requirements sections, skills, years.

Every list and pattern comes from scoring.yaml (see `config.py`). Every function accepts
`None` or a non-string and returns its empty result, so a job without a description is
simply scored without one. No numpy here.
"""

from __future__ import annotations

import re
from collections.abc import Iterable
from functools import lru_cache
from typing import Any

from jobhunt.matching.config import (
    DescriptionYears,
    RequirementsConfig,
    ScoringConfig,
    TitleConfig,
)


@lru_cache(maxsize=256)
def _rx(pattern: str, flags: int = re.IGNORECASE) -> re.Pattern[str]:
    """Compile once per pattern; the config is frozen, so its patterns never change."""
    return re.compile(pattern, flags)


# --- titles -------------------------------------------------------------------------------
def normalize_title(title: Any, cfg: TitleConfig) -> tuple[str, str | None]:
    """'Sr. Software Engineer II (Remote)' -> ('software engineer ii', 'senior').

    Returns (core title, level word or None). When every word is removed, the core falls
    back to the cleaned title itself. An empty or missing title gives ('', None).
    """
    if not isinstance(title, str):
        return "", None
    t = _rx(cfg.bracket_pattern).sub(" ", title.lower())
    for pattern, replacement in cfg.spelling_merges:
        t = _rx(pattern).sub(replacement, t)
    drop = _rx(cfg.drop_word_pattern)
    words: list[str] = []
    for w in _rx(cfg.token_pattern).findall(t):
        if drop.fullmatch(w):
            continue
        words.extend(cfg.abbreviations.get(w, w).split())
    level = next((cfg.level_words[w] for w in words if w in cfg.level_words), None)
    noise = set(cfg.noise_words)
    core = [w for w in words if w not in cfg.level_words and w not in noise]
    return " ".join(core) or t.strip(), level


# --- requirements section -----------------------------------------------------------------
def _is_heading(line: str, pattern: re.Pattern[str], cfg: RequirementsConfig) -> bool:
    s = line.strip().strip(cfg.heading_strip_chars).strip()
    return 0 < len(s) <= cfg.heading_max_chars and pattern.search(s) is not None


def requirements_section(text: Any, cfg: RequirementsConfig) -> str | None:
    """Text under the first requirements heading, up to the next end heading. None if none."""
    if not isinstance(text, str):
        return None
    start_rx, end_rx = _rx(cfg.heading_pattern), _rx(cfg.end_heading_pattern)
    lines = text.splitlines()
    start = next((i for i, line in enumerate(lines) if _is_heading(line, start_rx, cfg)), None)
    if start is None:
        return None
    body: list[str] = []
    for line in lines[start + 1 :]:
        if _is_heading(line, end_rx, cfg):
            break
        body.append(line)
    return "\n".join(body).strip() or None


def requirements_text(text: Any, cfg: ScoringConfig) -> str:
    """The requirements section, else the first `fallback_chars` of the description."""
    if not isinstance(text, str):
        return ""
    section = requirements_section(text, cfg.requirements)
    return section if section is not None else text[: cfg.requirements.fallback_chars]


# --- skills -------------------------------------------------------------------------------
class SkillMatcher:
    """Finds dictionary skills in text. Longest alias wins; an alias must not touch other
    letters (`alias_boundary_chars`); `case_sensitive_aliases` match only in that exact case.

    `resume_skills` are the resume's skill names (`name`, `canonical_name` pairs). As in the
    notebook, each is added to the dictionary so a job asking for it is found, unless one of
    its spellings is already an alias of a dictionary skill: then it maps to that skill and
    is not added again, so no alias ever names two skills.
    """

    def __init__(
        self,
        cfg: RequirementsConfig,
        resume_skills: Iterable[tuple[str | None, str | None]] = (),
    ):
        self.exact = set(cfg.case_sensitive_aliases)
        self.alias_to_skill: dict[str, str] = {}
        for skill, aliases in cfg.skills.items():
            for a in aliases:
                self.alias_to_skill[self._key(a)] = skill
        for name, canonical in resume_skills:
            spellings = [s.strip() for s in (name, canonical) if isinstance(s, str) and s.strip()]
            if not spellings:
                continue
            if any(self._key(s) in self.alias_to_skill for s in spellings):
                continue  # already a dictionary skill (or added by an earlier resume skill)
            skill = spellings[-1]  # the canonical name when there is one
            for s in spellings:
                self.alias_to_skill[s.lower()] = skill
        boundary = cfg.alias_boundary_chars
        self._ci = self._build(
            [a for a in self.alias_to_skill if a not in self.exact], boundary, re.I
        )
        self._cs = self._build([a for a in self.alias_to_skill if a in self.exact], boundary, 0)

    def _key(self, alias: str) -> str:
        return alias if alias in self.exact else alias.lower()

    @staticmethod
    def _build(aliases: list[str], boundary: str, flags: int) -> re.Pattern[str] | None:
        if not aliases:
            return None
        body = "|".join(re.escape(a) for a in sorted(aliases, key=len, reverse=True))
        return re.compile(rf"(?<![{boundary}])({body})(?![{boundary}])", flags)

    @property
    def skills(self) -> set[str]:
        return set(self.alias_to_skill.values())

    def find(self, text: Any) -> set[str]:
        """Canonical names of the skills mentioned in the text."""
        if not isinstance(text, str) or not text:
            return set()
        found: set[str] = set()
        if self._ci is not None:
            found |= {self.alias_to_skill[m.lower()] for m in self._ci.findall(text)}
        if self._cs is not None:
            found |= {self.alias_to_skill[m] for m in self._cs.findall(text)}
        return found


# --- years from a description -------------------------------------------------------------
def years_from_description(text: Any, cfg: DescriptionYears) -> tuple[float, float | None] | None:
    """'3-5 years of experience' -> (3.0, 5.0); '5+ years experience' -> (5.0, None).

    The first sentence that mentions experience and a number of years wins. With none, a
    fresher phrase ('entry-level', 'freshers') gives `fresher_years`. Else None.
    """
    if not isinstance(text, str):
        return None
    years, context = _rx(cfg.years_pattern), _rx(cfg.context_pattern)
    for sentence in _rx(cfg.sentence_split_pattern).split(text):
        if len(sentence) > cfg.max_sentence_chars:
            continue
        if context.search(sentence) and (m := years.search(sentence)):
            lo = float(m[1])
            hi = float(m[2]) if m.re.groups >= 2 and m[2] else None
            if lo <= cfg.max_min_years and (hi is None or lo <= hi <= cfg.max_max_years):
                return lo, hi
    if _rx(cfg.fresher_pattern).search(text):
        return float(cfg.fresher_years[0]), float(cfg.fresher_years[1])
    return None
