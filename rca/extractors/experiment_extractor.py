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


_ROOM = 100_000  # what a small file may stand for: a run written by hand is far shorter


def _plain(value: Any, room: list[int], indents: list[int], depth: int = 0) -> Any:
    """The value in JSON's types. YAML also has dates, and names that are not text.

    `room` is how many characters may still come out: a YAML file can name a value and use it
    again and again, so that 400 bytes stand for more than the memory holds, or for themselves.
    Names count too, and apart from them the indentation of each line (`indents`), of which a
    long run written without spaces needs far more than it has text.
    """

    def take(characters: int, of: list[int] = room) -> None:
        of[0] -= characters
        if of[0] < 0:
            raise ValueError("too much")

    take(1)
    take(2 * depth, of=indents)
    if isinstance(value, dict):
        named: dict[str, Any] = {}
        for name, item in value.items():
            take(len(str(name)))
            named[str(name)] = _plain(item, room, indents, depth + 1)
        return named
    if isinstance(value, list | tuple | set):
        return [_plain(item, room, indents, depth + 1) for item in value]
    plain = value if value is None or isinstance(value, bool | int | float) else str(value)
    take(len(str(plain)))
    return plain


def _load_yaml(text: str) -> Any:
    """`yaml.safe_load`, with an end to what merged parts ("<<: *a") may add up to: they are written
    out while the file is read, before anything can look at the result."""

    class Loader(yaml.SafeLoader):
        room = _ROOM

        def flatten_mapping(self, node: Any) -> None:
            for name, value in node.value:
                if name.tag == "tag:yaml.org,2002:merge":
                    for part in value.value if isinstance(value, yaml.SequenceNode) else [value]:
                        if isinstance(part, yaml.MappingNode):
                            self.flatten_mapping(part)
                            self.room -= len(part.value)
                            if self.room < 0:
                                raise ValueError("too much")
            super().flatten_mapping(node)

    return yaml.load(text, Loader=Loader)  # noqa: S506 (a SafeLoader)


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
                data = _load_yaml(raw_text) or {}
            except (yaml.YAMLError, ValueError, OverflowError, RecursionError) as exc:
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
        metrics = data.get("metrics", {})
        try:
            title = next((str(name) for name in names if isinstance(name, str | int) and name), "")
            plain = _plain(data, [10 * len(raw_text) + _ROOM], [40 * len(raw_text) + _ROOM])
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
