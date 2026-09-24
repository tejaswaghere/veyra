"""Skill matching with aliases (HANDOFF §3.1 skills, §8 Skills).

Each skill counts at most once. The skill name matches as a whole word (spaces/hyphens interchangeable);
`aliases` add regexes. `gap` = `watch` skills the JD mentions.
"""

from __future__ import annotations

import re
from dataclasses import dataclass
from functools import lru_cache

from veyra.config.models import Skills


@dataclass(frozen=True)
class SkillMatch:
    core: tuple[str, ...]  # matched core skills, in config order
    other: tuple[str, ...]  # matched other skills, in config order
    gap: tuple[str, ...]  # watch skills present in the text

    @property
    def matched(self) -> tuple[str, ...]:
        return self.core + self.other


def _name_pattern(name: str) -> str:
    return r"[\s-]+".join(re.escape(part) for part in name.split())


@lru_cache(maxsize=1024)
def _skill_rx(name: str, aliases: tuple[str, ...]) -> re.Pattern[str]:
    alternatives = [_name_pattern(name), *aliases]
    return re.compile("|".join(rf"(?<![\w])(?:{a})(?![\w])" for a in alternatives), re.IGNORECASE)


def skill_present(name: str, text: str, skills: Skills) -> bool:
    return bool(_skill_rx(name, tuple(skills.aliases.get(name, ()))).search(text))


def match_skills(text: str | None, skills: Skills) -> SkillMatch:
    if not text:
        return SkillMatch((), (), ())

    def hits(names: list[str]) -> tuple[str, ...]:
        return tuple(dict.fromkeys(n for n in names if skill_present(n, text, skills)))

    core = hits(skills.core)
    other = tuple(n for n in hits(skills.other) if n not in core)
    gap = tuple(n for n in hits(skills.watch) if n not in core and n not in other)
    return SkillMatch(core=core, other=other, gap=gap)
