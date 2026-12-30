"""Application-time evidence discovery. A possible match is never a generated claim."""

import re
from dataclasses import dataclass

from veyra.candidate import CandidateProfile

# Related terms help find examples. Related work does not establish a required skill.
TOPICS = {
    "validation": r"evaluat\w*|validat\w*|metrics?|accuracy|auc|benchmarks?|tests?|testing|qa",
    "engineering": r"debug\w*|automation|automated|playwright|software|pipelines?|python|apis?",
    "models": r"models?|machine learning|ml|embeddings?|scikit.learn|xgboost",
    "interfaces": r"json|schema|schemas|data contracts?|interfaces?",
    "speech": r"speech|voice|audio|wavlm|speakers?|ravdess|crema.d",
    "data": r"datasets?|pandas|numpy|data processing",
    "agents": r"agents?|agentic",
    "deployment": r"deploy\w*|browser|hugging face|shipped",
    "product": r"product|requirements|ownership|roadmap",
}


@dataclass(frozen=True)
class Example:
    ref: str
    label: str
    text: str
    topics: tuple[str, ...]
    confirmed: bool


def topics(text):
    return {k for k, v in TOPICS.items() if re.search(r"\b(?:" + v + r")\b", text, re.I)}


def examples(profile: CandidateProfile, description: str):
    target = topics(description)
    results = []

    def consider(ref, label, claim, owner):
        if claim.review == "unconfirmed" or owner.review == "unconfirmed":
            return
        common = tuple(sorted(target & topics(claim.text + " " + " ".join(claim.technologies))))
        if common:
            results.append(
                Example(
                    ref,
                    label,
                    claim.text,
                    common,
                    claim.review == "confirmed" and owner.review == "confirmed",
                )
            )

    for key, role in profile.employment.items():
        for name, claim in role.claims.items():
            consider(f"employment.{key}.{name}", role.title, claim, role)
    for key, project in profile.projects.items():
        if project.status not in {"ongoing", "completed"}:
            continue
        for name, claim in project.contributions.items():
            consider(f"projects.{key}.{name}", project.name, claim, project)
    ranked = sorted(results, key=lambda x: (-len(x.topics), not x.confirmed, x.ref))
    # Avoid spending all available slots on similar claims from a single job.
    seen = set()
    selected = []
    deferred = []
    for item in ranked:
        parent = item.ref.rsplit(".", 1)[0]
        (deferred if parent in seen else selected).append(item)
        seen.add(parent)
    return selected + deferred
