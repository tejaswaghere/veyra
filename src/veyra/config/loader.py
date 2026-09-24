"""Load and validate the three config files into one `VeyraConfig` (HANDOFF §3).

Errors are collected across all files and raised together as a `ConfigError`, each message
prefixed with the file name (and line, for YAML syntax errors) so they are easy to act on.
"""

from __future__ import annotations

import hashlib
import json
import re
from dataclasses import dataclass
from functools import cached_property
from pathlib import Path
from typing import Any

import yaml
from pydantic import BaseModel, ValidationError

from veyra.config.models import Profile, Rules, Sources

CONFIG_FILES: dict[str, type[BaseModel]] = {
    "profile.yaml": Profile,
    "rules.yaml": Rules,
    "sources.yaml": Sources,
}

# §3.4: secrets never appear in config. Checked against every mapping key, per `_`/`-`/space-separated
# segment, so `bot_token`, `app_key`, `apikey` and `gmail_app_password` are rejected while the
# defaults' `entry_level_title_tokens` / `technical_override_tokens` (lists of title words) are allowed.
_SECRET_SEGMENT = re.compile(r"^(api)?(token|password|passwd|key|secret)$", re.IGNORECASE)


def _looks_secret(key: str) -> bool:
    return any(_SECRET_SEGMENT.match(seg) for seg in re.split(r"[_\-\s.]+", key))


class ConfigError(Exception):
    def __init__(self, errors: list[str]):
        self.errors = errors
        super().__init__("\n".join(errors))


@dataclass(frozen=True)
class VeyraConfig:
    profile: Profile
    rules: Rules
    sources: Sources

    @cached_property
    def config_hash(self) -> str:
        """Short content hash of the validated config, stored on every evaluation so scores computed under
        older rules can be told apart after tuning. Key order and YAML formatting don't affect it."""
        content = {
            name: json.loads(model.model_dump_json())
            for name, model in (("profile", self.profile), ("rules", self.rules), ("sources", self.sources))
        }
        canonical = json.dumps(content, sort_keys=True, separators=(",", ":"), ensure_ascii=False)
        return hashlib.sha1(canonical.encode("utf-8")).hexdigest()[:12]


def load_config(config_dir: Path | str) -> VeyraConfig:
    from veyra.config.validate import cross_file_errors  # avoid import cycle

    config_dir = Path(config_dir)
    errors: list[str] = []
    models: dict[str, BaseModel] = {}
    for filename, model in CONFIG_FILES.items():
        path = config_dir / filename
        try:
            raw = _read_yaml(path)
        except ConfigError as e:
            errors.extend(e.errors)
            continue
        secret_errors = [f"{filename}: {msg}" for msg in _secret_key_errors(raw)]
        if secret_errors:
            errors.extend(secret_errors)
            continue
        try:
            models[filename] = model.model_validate(raw)
        except ValidationError as e:
            errors.extend(_format_validation_error(filename, e))

    if errors:
        raise ConfigError(errors)

    cfg = VeyraConfig(
        profile=models["profile.yaml"],  # type: ignore[arg-type]
        rules=models["rules.yaml"],  # type: ignore[arg-type]
        sources=models["sources.yaml"],  # type: ignore[arg-type]
    )
    errors = cross_file_errors(cfg)
    if errors:
        raise ConfigError(errors)
    return cfg


def _read_yaml(path: Path) -> Any:
    try:
        text = path.read_text(encoding="utf-8")
    except FileNotFoundError:
        raise ConfigError([f"{path.name}: file not found at {path}"]) from None
    try:
        data = yaml.safe_load(text)
    except yaml.MarkedYAMLError as e:
        mark = e.problem_mark or e.context_mark
        where = f"line {mark.line + 1}, column {mark.column + 1}" if mark else "unknown position"
        raise ConfigError([f"{path.name}:{where}: YAML syntax error: {e.problem or e}"]) from None
    except yaml.YAMLError as e:
        raise ConfigError([f"{path.name}: YAML error: {e}"]) from None
    if not isinstance(data, dict):
        raise ConfigError([f"{path.name}: top level must be a mapping"])
    return data


def _secret_key_errors(node: Any, path: str = "") -> list[str]:
    errors: list[str] = []
    if isinstance(node, dict):
        for key, value in node.items():
            here = f"{path}.{key}" if path else str(key)
            if isinstance(key, str) and _looks_secret(key):
                errors.append(f"{here}: secret-like key (token/password/key/secret); put secrets in env")
            errors.extend(_secret_key_errors(value, here))
    elif isinstance(node, list):
        for i, item in enumerate(node):
            errors.extend(_secret_key_errors(item, f"{path}[{i}]"))
    return errors


def _format_validation_error(filename: str, exc: ValidationError) -> list[str]:
    out = []
    for err in exc.errors():
        loc = ".".join(str(p) for p in err["loc"]) or "<root>"
        msg = err["msg"].removeprefix("Value error, ")
        if err["type"] == "extra_forbidden":
            msg = "unknown key"
        out.append(f"{filename}: {loc}: {msg}")
    return out
