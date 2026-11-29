#!/usr/bin/env python3
"""Build a cross-sport daily best-odds summary for the GitHub Action run."""

from __future__ import annotations

import argparse
import json
import os
import subprocess
import sys
from datetime import datetime, timezone
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parent.parent
GAME_SPORTS = ("nba", "mlb", "nfl", "ncaaf", "ncaab", "nhl")
PROP_SCANS = (
    ("nfl", "touchdowns", [sys.executable, "props/covers_props.py", "--sport", "nfl", "--prop-type", "touchdowns", "--limit", "10", "--format", "json", "--output", "nfl_touchdowns.json"]),
    ("nfl", "passing yards", [sys.executable, "props/covers_props.py", "--sport", "nfl", "--prop-type", "passing yards", "--limit", "10", "--format", "json", "--output", "nfl_passing_yards.json"]),
    ("mlb", "home runs", [sys.executable, "props/covers_props.py", "--sport", "mlb", "--prop-type", "home runs", "--limit", "10", "--format", "json", "--output", "mlb_home_runs.json"]),
)


def decimal_to_american(decimal_odds: float) -> str:
    if decimal_odds <= 1.0:
        return "N/A"
    if decimal_odds >= 2.0:
        return f"+{int((decimal_odds - 1) * 100)}"
    return str(int(-100 / (decimal_odds - 1)))


def parse_american(value: str | float | None) -> float:
    if value is None:
        return 0.0
    text = str(value).strip()
    if not text:
        return 0.0
    has_sign = text.startswith(("+", "-"))
    try:
        num = float(text)
    except ValueError:
        return 0.0
    if not has_sign and 1.0 < num < 20.0:
        return num
    if num >= 100 or (has_sign and num > 0):
        return (num / 100) + 1
    if num <= -100 or num < 0:
        return (100 / abs(num)) + 1
    return 0.0


def parse_record(record: dict) -> dict | None:
    if not record.get("odds"):
        return None
    event = record.get("event") or record.get("player") or "Unknown"
    selection = record.get("selection") or record.get("player") or "Unknown"
    market = record.get("market") or "unknown"
    bookmaker = record.get("bookmaker") or "Unknown"
    source = record.get("source") or "Unknown"
    decimal_value = float(record.get("odds") or 0)
    if decimal_value <= 1:
        return None
    return {
        "sport": "general",
        "event": event,
        "market": market,
        "selection": selection,
        "bookmaker": bookmaker,
        "odds": decimal_value,
        "odds_american": decimal_to_american(decimal_value),
        "edge": float(record.get("score_edge") or record.get("ev") or 0.0),
        "source": source,
    }


def scrape_game_summary(limit: int) -> list[dict]:
    rows: list[dict] = []
    for sport in GAME_SPORTS:
        result = subprocess.run(
            [sys.executable, "main.py", "--sport", sport, "--outlier-method", "none", "--limit", str(limit)],
            cwd=REPO_ROOT,
            capture_output=True,
            text=True,
            check=False,
        )
        if result.returncode not in (0, 1):
            print(result.stderr, file=sys.stderr)
        odds_path = REPO_ROOT / "odds_data.json"
        if not odds_path.exists():
            continue
        with odds_path.open("r", encoding="utf-8") as handle:
            payload = json.load(handle)
        for record in payload.get("odds", []):
            parsed = parse_record(record)
            if not parsed:
                continue
            parsed["sport"] = sport.upper()
            rows.append(parsed)
    return rows


def scrape_prop_summary() -> list[dict]:
    rows: list[dict] = []
    for sport, market_label, command in PROP_SCANS:
        result = subprocess.run(command, cwd=REPO_ROOT, capture_output=True, text=True, check=False)
        if result.returncode not in (0, 1):
            print(result.stderr, file=sys.stderr)
        file_name = command[-1]
        file_path = REPO_ROOT / file_name
        if not file_path.exists():
            continue
        with file_path.open("r", encoding="utf-8") as handle:
            payload = json.load(handle)
        for record in payload:
            decimal_value = parse_american(record.get("best_odds"))
            if decimal_value <= 1:
                continue
            rows.append(
                {
                    "sport": sport.upper(),
                    "event": record.get("game") or record.get("player") or "Unknown",
                    "market": record.get("market") or market_label,
                    "selection": record.get("selection") or record.get("player") or "Unknown",
                    "bookmaker": "Covers",
                    "odds": decimal_value,
                    "odds_american": decimal_to_american(decimal_value),
                    "source": "Covers props",
                }
            )
    return rows


def render_markdown(rows: list[dict], limit: int) -> str:
    top_rows = sorted(
        rows,
        key=lambda item: (item.get("edge", 0.0), item["odds"]),
        reverse=True,
    )[:limit]
    lines = [
        "# Daily best odds summary",
        f"Generated: {datetime.now(timezone.utc).strftime('%Y-%m-%d %H:%M UTC')}",
        "",
        "| Sport | Market | Matchup | Selection | Book | Odds | Edge |",
        "| --- | --- | --- | --- | --- | --- | --- |",
    ]
    if not top_rows:
        lines.append("No odds were captured.")
        return "\n".join(lines) + "\n"
    for row in top_rows:
        edge_val = row.get("edge", 0.0)
        lines.append(
            f"| {row['sport']} | {row['market']} | {row['event']} | {row['selection']} | {row['bookmaker']} | {row['odds_american']} ({row['odds']:.2f}) | {edge_val:+.2f} |"
        )
    return "\n".join(lines) + "\n"


def render_edges_markdown(edges: list[dict], limit: int) -> str:
    """Render categorized edge tables from ``run_all.py --json-output``."""
    game_edges = sorted(
        (
            e for e in edges
            if e.get("kind") == "GAME" and "moneyline upset" not in e.get("description", "")
        ),
        key=lambda e: e.get("score", 0.0),
        reverse=True,
    )[:limit]
    upset_edges = sorted(
        (
            e for e in edges
            if e.get("kind") == "GAME" and "moneyline upset" in e.get("description", "")
        ),
        key=lambda e: e.get("score", 0.0),
        reverse=True,
    )[:limit]
    prop_edges = sorted(
        (e for e in edges if e.get("kind") == "PROP"),
        key=lambda e: e.get("score", 0.0),
        reverse=True,
    )[:limit]

    lines = [
        "# Daily Covers Edge Summary",
        f"Generated: {datetime.now(timezone.utc).strftime('%Y-%m-%d %H:%M UTC')}",
        "",
    ]

    def _append_section(title: str, items: list[dict], score_label: str) -> None:
        lines.append(f"## {title}")
        if not items:
            lines.append("No edges found.")
            lines.append("")
            return
        lines.append(f"| Rank | {score_label} | Sport | Opportunity | Details |")
        lines.append("| --- | --- | --- | --- | --- |")
        for idx, item in enumerate(items, 1):
            lines.append(
                f"| {idx} | {item.get('score', 0.0):+.2f} | {item.get('sport', '')} | "
                f"{item.get('description', '')} | {item.get('detail', '')} |"
            )
        lines.append("")

    _append_section("Top Game Edges (Spread & Total)", game_edges, "Edge (pts)")
    _append_section("Moneyline Upsets", upset_edges, "Proj Margin")
    _append_section("Top Player Props", prop_edges, "Diff")
    return "\n".join(lines)


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--limit", type=int, default=25)
    parser.add_argument(
        "--edges-json",
        type=str,
        default=None,
        help="Optional path to JSON emitted by run_all.py --json-output (avoids re-scraping)",
    )
    args = parser.parse_args()

    if args.edges_json:
        edges_path = Path(args.edges_json)
        edges = json.loads(edges_path.read_text(encoding="utf-8")) if edges_path.exists() else []
        markdown = render_edges_markdown(edges, args.limit)
    else:
        rows = scrape_game_summary(args.limit)
        rows.extend(scrape_prop_summary())
        markdown = render_markdown(rows, args.limit)
    summary_path = REPO_ROOT / "daily_best_odds.md"
    summary_path.write_text(markdown, encoding="utf-8")
    print(markdown)

    github_summary = os.environ.get("GITHUB_STEP_SUMMARY")
    if github_summary:
        with open(github_summary, "a", encoding="utf-8") as handle:
            handle.write(markdown)

    return 0


if __name__ == "__main__":
    raise SystemExit(main())
