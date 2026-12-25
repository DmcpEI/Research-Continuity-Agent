"""Deterministic extraction for experiment result payloads."""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any

from rca.extractors.plain_files import UnreadableFileError, read_text

try:
    import yaml
except ImportError:
    yaml = None


def _plain(value: Any, room: list[int]) -> Any:
    """The value in JSON's types. YAML also has dates, and names that are not text.

    `room` is how many characters may still come out: a YAML file can name a value and use it
    again and again, so that 400 bytes stand for more than the memory holds, or for themselves.
    """
    if isinstance(value, dict):
        room[0] -= 1
        result: Any = {str(name): _plain(item, room) for name, item in value.items()}
    elif isinstance(value, list | tuple | set):
        room[0] -= 1
        result = [_plain(item, room) for item in value]
    else:
        result = value if value is None or isinstance(value, bool | int | float) else str(value)
        room[0] -= len(str(result))
    if room[0] < 0:
        raise ValueError("too much")
    return result


class ExperimentExtractor:
    """Load experiment metadata from JSON or YAML files."""

    def extract(self, path: str | Path) -> dict[str, Any]:
        experiment_path = Path(path)
        suffix = experiment_path.suffix.lower()
        raw_text = read_text(experiment_path)

        if suffix == ".json":
            try:
                data = json.loads(raw_text)
            except (ValueError, RecursionError) as exc:
                raise UnreadableFileError(
                    experiment_path.name, f"is not valid JSON ({exc})"
                ) from exc
        elif suffix in {".yaml", ".yml"}:
            if yaml is None:
                raise RuntimeError(
                    "YAML experiment extraction requires the optional 'PyYAML' dependency."
                )
            try:
                data = yaml.safe_load(raw_text) or {}
            except (yaml.YAMLError, ValueError, RecursionError) as exc:
                if "single document" in str(getattr(exc, "context", "")):
                    raise UnreadableFileError(
                        experiment_path.name, "holds more than one run: save each as its own file"
                    ) from exc
                line = getattr(getattr(exc, "problem_mark", None), "line", None)
                where = f" (line {line + 1})" if line is not None else ""
                raise UnreadableFileError(
                    experiment_path.name, f"is not valid YAML{where}"
                ) from exc
        else:
            raise ValueError(f"Unsupported experiment file type: {experiment_path.suffix}")

        if not isinstance(data, dict):
            raise UnreadableFileError(
                experiment_path.name, "is not an experiment: it needs named values, such as a name"
            )
        names = (data.get("name"), data.get("title"))
        title = next((str(name) for name in names if isinstance(name, str | int) and name), "")
        metrics = data.get("metrics", {})
        try:
            plain = _plain(data, [10 * len(raw_text) + 100_000])
            content = json.dumps(plain, indent=2, sort_keys=True)
        except (ValueError, RecursionError) as exc:
            raise UnreadableFileError(
                experiment_path.name, "holds values that repeat or nest without end"
            ) from exc

        return {
            "title": title or experiment_path.stem,
            "content": content,
            "sections": [{"heading": "Experiment", "text": content}],
            "metadata": {
                "kind": "experiment",
                "path": str(experiment_path),
                "metric_names": sorted(str(name) for name in metrics)
                if isinstance(metrics, dict)
                else [],
            },
        }
