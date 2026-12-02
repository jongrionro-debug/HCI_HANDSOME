#!/usr/bin/env python3
"""ADR 0025: one row of RQ metrics per study request, from the graph checkpoints and the memory store.

Run with the graph venv (the checkpoints are LangGraph's):
  PYTHONPATH=src ~/.venvs/lumi-graph/bin/python scripts/extract_study_metrics.py \
      --db "$STYLEMATE_DB" [--cards cards.json] [--format csv|jsonl] > metrics.csv

--db is the memory SQLite the consumer ran with; its graph checkpoints are next to it (<stem>.graph.sqlite3).
--cards maps request_id to the participant's intent card {"must": {axis: [values]}, "want": {axis: [values]}}.
Participant files and the output stay outside the repository.
"""

from __future__ import annotations

import argparse
import csv
import json
import sqlite3
import sys
from pathlib import Path

from stylemate_memory.graph import study


def intents(graph_db: Path):
    from langgraph.checkpoint.sqlite import SqliteSaver

    conn = sqlite3.connect(str(graph_db))
    try:
        saver = SqliteSaver(conn)
        threads = [r[0] for r in conn.execute("SELECT DISTINCT thread_id FROM checkpoints ORDER BY thread_id")]
        for thread_id in threads:
            found = saver.get_tuple({"configurable": {"thread_id": thread_id}})
            intent = (found.checkpoint.get("channel_values") or {}).get("intent") if found else None
            if intent:
                yield intent
    finally:
        conn.close()


def finals(memory_db: Path) -> dict[str, dict]:
    conn = sqlite3.connect(f"file:{memory_db}?mode=ro", uri=True)
    try:
        rows = conn.execute("SELECT id, final_selection_json FROM requests WHERE final_selection_json IS NOT NULL")
        return {rid: json.loads(raw) for rid, raw in rows}
    finally:
        conn.close()


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--db", required=True, type=Path, help="memory SQLite (STYLEMATE_DB)")
    parser.add_argument("--graph-db", type=Path, help="graph checkpoints (default: <db stem>.graph.sqlite3)")
    parser.add_argument("--cards", type=Path, help="intent cards JSON: {request_id: {must, want}}")
    parser.add_argument("--format", choices=("csv", "jsonl"), default="csv")
    args = parser.parse_args(argv)
    graph_db = args.graph_db or args.db.with_name(args.db.stem + ".graph.sqlite3")
    for path in (args.db, graph_db):
        if not path.exists():
            parser.error(f"not found: {path}")
    cards = json.loads(args.cards.read_text(encoding="utf-8")) if args.cards else {}
    chosen = finals(args.db)
    rows = [row for intent in intents(graph_db)
            if (row := study.summarize(intent, chosen.get(intent["request_id"]), cards.get(intent["request_id"])))]
    if args.format == "jsonl":
        for row in rows:
            print(json.dumps(row, ensure_ascii=False, sort_keys=True))
        return 0
    if rows:
        writer = csv.DictWriter(sys.stdout, fieldnames=list(rows[0]))
        writer.writeheader()
        for row in rows:
            writer.writerow(row | {key: json.dumps(row[key], sort_keys=True) for key in ("panel_edits_by_action", "panel_applied_operations")})
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
