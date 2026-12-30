"""Opt-in employer boards and fixed-size student query rotations. No scheduled config mutations."""

from dataclasses import replace
from datetime import date
from pathlib import Path

import yaml
from pydantic import Field, model_validator

from veyra.config import VeyraConfig
from veyra.config.models import Company, Sources, StrictModel


class Discovery(StrictModel):
    """A separate cohort so new feeds cannot change trial membership."""

    companies: list[Company]

    @classmethod
    def load(cls, path: Path = Path("config/discovery.yaml")):
        return cls.model_validate(yaml.safe_load(path.read_text(encoding="utf8")))

    def boards(self):
        return [f"{c.source.type}:{c.id}" for c in self.companies if c.enabled]

    def configure(self, cfg: VeyraConfig):
        if any(c.source.type not in {"greenhouse", "lever", "ashby"} for c in self.companies):
            raise ValueError("Unsupported discovery board")
        data = cfg.sources.model_dump()
        data["companies"].extend(c.model_dump() for c in self.companies)
        return replace(cfg, sources=Sources.model_validate(data))


class Pilot(StrictModel):
    companies: list[Company]
    rotation_slots: int = Field(gt=0)
    verification_reserve: int = Field(ge=0)
    student_queries: list[str]

    @model_validator(mode="after")
    def validate_plan(self):
        if any(c.source.type not in {"greenhouse", "lever"} for c in self.companies):
            raise ValueError("pilot supports Greenhouse and Lever")
        if len(set(self.student_queries)) != len(self.student_queries) or not all(
            q.strip() for q in self.student_queries
        ):
            raise ValueError("empty or repeated student query")
        if self.rotation_slots > len(self.student_queries):
            raise ValueError("too many rotation slots")
        return self

    @classmethod
    def load(cls, path: Path = Path("config/pilot.yaml")):
        return cls.model_validate(yaml.safe_load(path.read_text(encoding="utf8")))

    def boards(self) -> list[str]:
        return [f"{c.source.type}:{c.id}" for c in self.companies if c.enabled]

    def configure(self, cfg: VeyraConfig, day: date) -> VeyraConfig:
        data = cfg.sources.model_dump()
        data["companies"].extend(c.model_dump() for c in self.companies)
        ad = data["sources"]["adzuna"]
        ad["verification_reserve"] = self.verification_reserve
        wd = data["sources"]["workday"]
        n = self.rotation_slots
        if n >= len(ad["what"]):
            raise ValueError("leave at least one general search")
        offset = day.toordinal()
        general = ad["what"]
        ad["what"] = [self.student_queries[(offset * n + i) % len(self.student_queries)] for i in range(n)]
        ad["what"] += [general[(offset + i) % len(general)] for i in range(len(general) - n)]
        early = wd["early_career_search_texts"]
        if early:
            early[offset % len(early)] = ("intern", "internship")[offset % 2]
        return replace(cfg, sources=Sources.model_validate(data))
