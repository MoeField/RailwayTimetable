"""Community-editable transfer times.

The data lives in ``data/transfer_times.csv``.  Each row is one observation for
a station pair, a line direction (``from_line`` -> ``to_line``), and a walking
or running mode.  Rows are optional: if a pair has no row, the router falls
back to the default for the transfer type.

Line fields accept either an exact line name (e.g. ``广州地铁8号线``) or a
category (``地铁``, ``广州城际``, ``国铁``, ``城际``; legacy ``仅12306`` is accepted).  Station fields use
the map's station names.  The router tries exact matches first, then category
fallbacks.
"""
from __future__ import annotations

import csv
import statistics
from dataclasses import dataclass, field
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
DEFAULT_FILE = ROOT / "data" / "transfer_times.csv"

TRANSFER_TYPES = {"in_station", "out_of_station", "same_platform", "hk_transfer", "hk_boarding", "border", "shuttle"}
TYPE_ALIASES = {
    "in_station": "in_station",
    "inside": "in_station",
    "same_station": "in_station",
    "站内": "in_station",
    "同站": "in_station",
    "out_of_station": "out_of_station",
    "out": "out_of_station",
    "站外": "out_of_station",
    "出站": "out_of_station",
    "same_platform": "same_platform",
    "同台": "same_platform",
    "hk_transfer": "hk_transfer",
    "香港换乘": "hk_transfer",
    "hk_boarding": "hk_boarding",
    "香港上车": "hk_boarding",
    "border": "border",
    "border_crossing": "border",
    "口岸": "border",
    "跨境": "border",
    "shuttle": "shuttle",
    "shuttle_bus": "shuttle",
    "接驳": "shuttle",
    "接驳车": "shuttle",
}

# Defaults are deliberately simple and documented in the README.  A missing
# transfer entry always falls back to one of these values.
DEFAULTS = {
    "in_station_metro": {"walk": 3.0, "run": 2.0},
    "in_station_rail": {"walk": 5.0, "run": 3.0},
    "in_station_mixed": {"walk": 5.0, "run": 3.0},
    "out_of_station": {"walk": 10.0, "run": 6.0},
    "same_platform": {"walk": 2.0, "run": 1.0},
    # G/T/D services to/from Hong Kong West Kowloon.  The user-facing rule is
    # a flat 30-minute transfer involving a cross-border through train, and a
    # 45-minute boarding buffer at Hong Kong West Kowloon itself.
    "hk_transfer": {"walk": 30.0, "run": 30.0},
    "hk_boarding": {"walk": 45.0, "run": 45.0},
    # Cross-border footbridge/immigration at Luohu or Futian Port; the
    # Lo Wu/Lok Ma Chau to Sheung Shui East Rail shuttle and waiting are
    # folded into this 30-minute allowance.
    "border": {"walk": 30.0, "run": 30.0},
    # Cross-city metro shuttle (梅塘—深理工); not a walking transfer, but the
    # planner treats it as a fixed 20-minute connection with no extra wait.
    "shuttle": {"walk": 20.0, "run": 20.0},
}


def default_minutes(
    transfer_type: str,
    from_is_metro: bool,
    to_is_metro: bool,
    mode: str,
) -> float:
    """Default transfer time for an unlisted pair.

    ``mode`` is ``"walk"`` or ``"run"``.  The same-station rail/metro defaults
    are intentionally conservative; they are only a fallback when no measured
    row exists.
    """
    transfer_type = TYPE_ALIASES.get((transfer_type or "").strip(), "in_station")
    if transfer_type == "hk_boarding":
        table = DEFAULTS["hk_boarding"]
    elif transfer_type == "hk_transfer":
        table = DEFAULTS["hk_transfer"]
    elif transfer_type == "border":
        table = DEFAULTS["border"]
    elif transfer_type == "shuttle":
        table = DEFAULTS["shuttle"]
    elif transfer_type == "out_of_station":
        table = DEFAULTS["out_of_station"]
    elif transfer_type == "same_platform":
        table = DEFAULTS["same_platform"]
    elif from_is_metro and to_is_metro:
        table = DEFAULTS["in_station_metro"]
    elif from_is_metro or to_is_metro:
        table = DEFAULTS["in_station_mixed"]
    else:
        table = DEFAULTS["in_station_rail"]
    return float(table["run" if mode == "run" else "walk"])


@dataclass
class Measurement:
    walk: list[float] = field(default_factory=list)
    run: list[float] = field(default_factory=list)
    transfer_type: str = "in_station"
    sources: list[str] = field(default_factory=list)
    notes: list[str] = field(default_factory=list)


class TransferTimes:
    def __init__(self, path: Path | None = None):
        self.path = path or DEFAULT_FILE
        self.entries: dict[tuple[str, str, str, str], Measurement] = {}
        self.load_errors: list[str] = []
        self._load()

    @staticmethod
    def _number(value: str) -> float | None:
        value = (value or "").strip()
        if not value:
            return None
        try:
            number = float(value)
        except ValueError:
            return None
        if number <= 0:
            return None
        return number

    def _load(self) -> None:
        if not self.path.exists():
            return
        grouped: dict[tuple[str, str, str, str], list[dict]] = {}
        with self.path.open(encoding="utf-8-sig", newline="") as handle:
            for line_no, row in enumerate(csv.DictReader(handle), start=2):
                station_a = (row.get("from_station") or "").strip()
                station_b = (row.get("to_station") or "").strip()
                line_a = (row.get("from_line") or "").strip()
                line_b = (row.get("to_line") or "").strip()
                if not (station_a and station_b and line_a and line_b):
                    self.load_errors.append(f"line {line_no}: missing station/line field")
                    continue
                walk = self._number(row.get("walk_minutes") or "")
                run = self._number(row.get("run_minutes") or "")
                if walk is None and run is None:
                    self.load_errors.append(f"line {line_no}: no numeric walk/run time")
                    continue
                grouped.setdefault((station_a, station_b, line_a, line_b), []).append(
                    {
                        "walk": walk,
                        "run": run,
                        "type": TYPE_ALIASES.get((row.get("transfer_type") or "").strip(), "in_station"),
                        "source": (row.get("source") or "").strip() or "未注明",
                        "note": (row.get("note") or "").strip(),
                    }
                )
        for key, rows in grouped.items():
            m = Measurement()
            for row in rows:
                if row["walk"] is not None:
                    m.walk.append(row["walk"])
                if row["run"] is not None:
                    m.run.append(row["run"])
                if row["source"] not in m.sources:
                    m.sources.append(row["source"])
                if row["note"] and row["note"] not in m.notes:
                    m.notes.append(row["note"])
                m.transfer_type = row["type"]
            self.entries[key] = m

    @staticmethod
    def _tokens(line_name: str, categories: list[str]) -> list[str]:
        tokens = [line_name]
        for category in categories:
            if category and category not in tokens:
                tokens.append(category)
        return tokens

    @staticmethod
    def _candidate_keys(
        from_tokens: list[str],
        to_tokens: list[str],
    ) -> list[tuple[str, str]]:
        """Exact/exact first, then category fallbacks."""
        exact_from, exact_to = from_tokens[0], to_tokens[0]
        keys: list[tuple[str, str]] = [(exact_from, exact_to)]
        for to_token in to_tokens[1:]:
            keys.append((exact_from, to_token))
        for from_token in from_tokens[1:]:
            keys.append((from_token, exact_to))
        for from_token in from_tokens[1:]:
            for to_token in to_tokens[1:]:
                keys.append((from_token, to_token))
        seen = set()
        unique = []
        for key in keys:
            if key not in seen:
                seen.add(key)
                unique.append(key)
        return unique

    def lookup(
        self,
        from_station: str,
        to_station: str,
        from_line_name: str,
        to_line_name: str,
        from_categories: list[str],
        to_categories: list[str],
        transfer_type: str,
        mode: str,
    ) -> tuple[float, str, str]:
        """Return (minutes, source, note) for a transfer leg.

        If the CSV has no matching row, both mode values fall back to the
        category default.  A row may provide only one mode; the missing mode
        still uses its default.
        """
        from_tokens = self._tokens(from_line_name, from_categories)
        to_tokens = self._tokens(to_line_name, to_categories)
        for from_token, to_token in self._candidate_keys(from_tokens, to_tokens):
            m = self.entries.get((from_station, to_station, from_token, to_token))
            if not m:
                continue
            values = m.run if mode == "run" else m.walk
            if values:
                minutes = statistics.median(values)
                source = " / ".join(m.sources) or "实测"
                note = "；".join(m.notes)
                return float(minutes), source, note
            # The row matched but only provides the other mode.
            break
        from_is_metro = "地铁" in from_categories
        to_is_metro = "地铁" in to_categories
        return (
            default_minutes(transfer_type, from_is_metro, to_is_metro, mode),
            "默认",
            "",
        )
