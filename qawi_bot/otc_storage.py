"""Validated, atomic persistence for manually supplied OTC closes."""
from __future__ import annotations

import json
import math
import os
from pathlib import Path


def load_otc_data(path: str | Path) -> dict[str, list[float]]:
    target = Path(path)
    if not target.exists():
        return {}
    try:
        raw = json.loads(target.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError) as exc:
        raise ValueError("OTC storage is unreadable; preserve the file and inspect it before continuing.") from exc
    if not isinstance(raw, dict):
        raise ValueError("OTC storage must contain a JSON object.")

    cleaned: dict[str, list[float]] = {}
    for pair, values in raw.items():
        if not isinstance(pair, str) or not pair.strip() or not isinstance(values, list):
            raise ValueError("OTC storage contains an invalid pair entry.")
        parsed: list[float] = []
        for value in values:
            if isinstance(value, bool) or not isinstance(value, (int, float)):
                raise ValueError("OTC storage contains a non-numeric close.")
            number = float(value)
            if not math.isfinite(number) or number <= 0:
                raise ValueError("OTC storage contains a non-finite or non-positive close.")
            parsed.append(number)
        cleaned[pair] = parsed[-60:]
    return cleaned


def save_otc_data(path: str | Path, data: dict[str, list[float]]) -> None:
    if not isinstance(data, dict):
        raise ValueError("OTC data must be a mapping.")
    normalized: dict[str, list[float]] = {}
    for pair, values in data.items():
        if not isinstance(pair, str) or not pair.strip() or not isinstance(values, list):
            raise ValueError("OTC data contains an invalid pair entry.")
        parsed: list[float] = []
        for value in values:
            if isinstance(value, bool) or not isinstance(value, (int, float)):
                raise ValueError("OTC data contains a non-numeric close.")
            number = float(value)
            if not math.isfinite(number) or number <= 0:
                raise ValueError("OTC data contains a non-finite or non-positive close.")
            parsed.append(number)
        normalized[pair] = parsed[-60:]

    target = Path(path)
    target.parent.mkdir(parents=True, exist_ok=True)
    temporary = target.with_name(target.name + ".tmp")
    try:
        with temporary.open("w", encoding="utf-8") as stream:
            json.dump(normalized, stream, ensure_ascii=False, separators=(",", ":"))
            stream.flush()
            os.fsync(stream.fileno())
        os.replace(temporary, target)
    finally:
        try:
            temporary.unlink(missing_ok=True)
        except OSError:
            pass
