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
            # YAML reads 2026-01-02 as a date, which JSON has no type for.
            content = json.dumps(data, indent=2, sort_keys=True, default=str)
        except TypeError:  # names of different types cannot be sorted
            content = json.dumps(data, indent=2, default=str)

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
