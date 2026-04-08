#!/usr/bin/env python3
import argparse
import json
from pathlib import Path


def load_log_entries(path: Path):
    entries = []
    if not path.exists():
        raise FileNotFoundError(f"Log file not found: {path}")
    with path.open("r", encoding="utf-8") as handle:
        for line in handle:
            line = line.strip()
            if not line:
                continue
            try:
                entries.append(json.loads(line))
            except json.JSONDecodeError:
                continue
    return entries


def summarize(entries: list[dict]) -> dict:
    summary = {
        "total": len(entries),
        "mismatches": 0,
        "patterns": {},
        "examples": [],
    }
    for entry in entries:
        if entry.get("predicted_intent") != entry.get("canonical_intent"):
            summary["mismatches"] += 1
            hint = entry.get("mismatch_hint") or "unknown"
            summary["patterns"][hint] = summary["patterns"].get(hint, 0) + 1
            if len(summary["examples"]) < 20:
                summary["examples"].append(
                    {
                        "query": entry.get("query"),
                        "predicted": entry.get("predicted_intent"),
                        "canonical": entry.get("canonical_intent"),
                        "hint": hint,
                        "quality_flags": entry.get("quality_flags", []),
                    }
                )
        else:
            hint = entry.get("mismatch_hint")
            if hint:
                summary["patterns"][hint] = summary["patterns"].get(hint, 0)
    return summary


def main() -> None:
    parser = argparse.ArgumentParser(description="Summarize intent mismatch shadow logs.")
    parser.add_argument("--log", type=str, required=True, help="Path to shadow intent log file")
    args = parser.parse_args()
    path = Path(args.log)
    entries = load_log_entries(path)
    summary = summarize(entries)
    print(json.dumps(summary, ensure_ascii=False, indent=2))


if __name__ == "__main__":
    main()
