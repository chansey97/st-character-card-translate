"""Validate each TOML layer before merging its connection and stage settings."""

import sys
import tomllib
from dataclasses import dataclass
from importlib.resources import files
from pathlib import Path

from platformdirs import user_config_path

APP_NAME = "st-character-card-translate"
_STAGE_FIELDS = {"reasoning_effort", "temperature"}
_FIELDS = {
    "openai": {"base_url", "api_key", "model", "max_retries"},
    "discover": _STAGE_FIELDS,
    "translate": _STAGE_FIELDS,
    "review": {"reasoning_effort", "max_rounds", "temperatures"},
}


class ConfigError(ValueError):
    pass


@dataclass(frozen=True)
class StageConfig:
    reasoning_effort: str = "none"
    temperature: float | None = None


@dataclass(frozen=True)
class ReviewConfig:
    reasoning_effort: str = "none"
    max_rounds: int = 3
    temperatures: tuple[float, ...] = (0, 0.2, 0.5)


@dataclass(frozen=True)
class OpenAIConfig:
    base_url: str
    api_key: str
    model: str
    max_retries: int
    discover: StageConfig = StageConfig()
    translate: StageConfig = StageConfig()
    review: ReviewConfig = ReviewConfig()


def _valid_temperature(value) -> bool:
    return type(value) in (int, float) and 0 <= value <= 2


def _validate_table(table: str, settings: dict) -> None:
    if not isinstance(settings, dict):
        raise ValueError(f"{table} must be a table")
    unknown = settings.keys() - _FIELDS[table]
    if unknown:
        raise ValueError(f"Unknown {table} fields: {', '.join(sorted(unknown))}")
    for name, value in settings.items():
        if name in ("max_retries", "max_rounds"):
            if type(value) is not int or value < 0:
                raise ValueError(f"{table}.{name} must be a nonnegative integer")
        elif name == "temperatures":
            if not isinstance(value, list) or not all(_valid_temperature(t) for t in value):
                raise ValueError("review.temperatures must be an array of numbers between 0 and 2")
        elif name == "temperature":
            if not _valid_temperature(value):
                raise ValueError(f"{table}.temperature must be a number between 0 and 2")
        elif not isinstance(value, str) or not value.strip():
            raise ValueError(f"{table}.{name} must be a nonempty string")


def _load_layer(path) -> dict:
    try:
        with path.open("rb") as stream:
            document = tomllib.load(stream)
        unknown = document.keys() - _FIELDS.keys()
        if unknown:
            raise ValueError(f"Unknown tables: {', '.join(sorted(unknown))}")
        for table, settings in document.items():
            _validate_table(table, settings)
        return document
    except (OSError, ValueError) as exc:
        raise ConfigError(f"{path}: {exc}") from exc


def load_config(config_file: Path | None = None) -> OpenAIConfig:
    layers = [files(__package__).joinpath("config.default.toml")]
    if getattr(sys, "frozen", False):
        config_dir = Path(sys.executable).resolve().parent
    else:
        config_dir = user_config_path(APP_NAME, appauthor=False)
    local_file = config_dir / "config.toml"
    if local_file.exists():
        layers.append(local_file)
    if config_file is not None:
        layers.append(config_file)

    settings = {table: {} for table in _FIELDS}
    for path in layers:
        for table, values in _load_layer(path).items():
            settings[table].update(values)
    review = settings["review"]
    if "temperatures" in review:
        review["temperatures"] = tuple(review["temperatures"])
    return OpenAIConfig(
        **settings["openai"],
        discover=StageConfig(**settings["discover"]),
        translate=StageConfig(**settings["translate"]),
        review=ReviewConfig(**review),
    )
