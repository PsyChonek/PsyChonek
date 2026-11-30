#!/usr/bin/env python3
"""Build the animated stat cards for the profile README.

Public stat services only see public repositories, while most of the work here
lives in private ones. This script reads aggregates (contribution counts and
language bytes) with a token that can see private repos and writes SVG cards to
assets/stats/. No repository names end up in the output.

Usage: GH_TOKEN=<token with repo read access> python3 scripts/build_stats.py
"""

from __future__ import annotations

import json
import os
import sys
import urllib.request
from datetime import date
from html import escape
from pathlib import Path

USER = "PsyChonek"
ORGS = ["Appsibly"]
OUT_DIR = Path(__file__).resolve().parent.parent / "assets" / "stats"
TOP_LANGUAGES = 8
IGNORED_LANGUAGES = {"Batchfile", "Dockerfile", "Makefile", "Procfile", "Shell", "PowerShell", "Smarty", "Nix"}

FONT = "-apple-system, 'Segoe UI', Helvetica, Arial, sans-serif"
THEMES = {
    "dark": {
        "surface": "#161b22",
        "border": "#30363d",
        "ink": "#f0efec",
        "ink2": "#c3c2b7",
        "muted": "#898781",
        "grid": "#2c2c2a",
        "bar": "#9085e9",
    },
    "light": {
        "surface": "#ffffff",
        "border": "#d0d7de",
        "ink": "#0b0b0b",
        "ink2": "#52514e",
        "muted": "#6e6d68",
        "grid": "#e1e0d9",
        "bar": "#6250d6",
    },
}


def graphql(query: str, variables: dict | None = None) -> dict:
    token = os.environ.get("GH_TOKEN")
    if not token:
        sys.exit("GH_TOKEN is not set")
    req = urllib.request.Request(
        "https://api.github.com/graphql",
        data=json.dumps({"query": query, "variables": variables or {}}).encode(),
        headers={"Authorization": f"bearer {token}", "User-Agent": "profile-stats"},
    )
    with urllib.request.urlopen(req) as resp:
        body = json.load(resp)
    if body.get("errors"):
        sys.exit(f"GraphQL error: {body['errors'][0].get('message')}")
    return body["data"]


def fetch_calendar() -> tuple[list[dict], list[int]]:
    data = graphql(
        """query($login: String!) {
          user(login: $login) {
            contributionsCollection {
              contributionYears
              contributionCalendar { weeks { contributionDays { date contributionCount } } }
            }
          }
        }""",
        {"login": USER},
    )
    collection = data["user"]["contributionsCollection"]
    days = [d for w in collection["contributionCalendar"]["weeks"] for d in w["contributionDays"]]
    return days, collection["contributionYears"]


def fetch_all_time_total(years: list[int]) -> int:
    total = 0
    for year in years:
        data = graphql(
            """query($login: String!, $from: DateTime!, $to: DateTime!) {
              user(login: $login) {
                contributionsCollection(from: $from, to: $to) {
                  contributionCalendar { totalContributions }
                }
              }
            }""",
            {"login": USER, "from": f"{year}-01-01T00:00:00Z", "to": f"{year}-12-31T23:59:59Z"},
        )
        total += data["user"]["contributionsCollection"]["contributionCalendar"]["totalContributions"]
    return total


REPO_FIELDS = """
  totalCount
  pageInfo { hasNextPage endCursor }
  nodes { languages(first: 20, orderBy: {field: SIZE, direction: DESC}) { edges { size node { name } } } }
"""


def fetch_languages() -> tuple[dict[str, int], int]:
    sizes: dict[str, int] = {}
    repo_count = 0
    owners = [("user", USER)] + [("organization", org) for org in ORGS]
    for kind, login in owners:
        cursor = None
        while True:
            filters = "first: 100, after: $cursor, isFork: false"
            if kind == "user":
                filters += ", ownerAffiliations: OWNER"
            data = graphql(
                f"""query($login: String!, $cursor: String) {{
                  {kind}(login: $login) {{ repositories({filters}) {{ {REPO_FIELDS} }} }}
                }}""",
                {"login": login, "cursor": cursor},
            )
            repos = data[kind]["repositories"]
            for repo in repos["nodes"]:
                repo_count += 1
                for edge in repo["languages"]["edges"]:
                    name = edge["node"]["name"]
                    if name not in IGNORED_LANGUAGES:
                        sizes[name] = sizes.get(name, 0) + edge["size"]
            if not repos["pageInfo"]["hasNextPage"]:
                break
            cursor = repos["pageInfo"]["endCursor"]
    return sizes, repo_count


def longest_streak(days: list[dict]) -> int:
    best = run = 0
    for d in days:
        run = run + 1 if d["contributionCount"] > 0 else 0
        best = max(best, run)
    return best


def fmt(n: int) -> str:
    return f"{n:,}"


def card(width: int, height: int, theme: dict, body: str) -> str:
    return f"""<svg xmlns="http://www.w3.org/2000/svg" width="{width}" height="{height}" viewBox="0 0 {width} {height}" font-family="{FONT}">
<style>
  .grow {{ transform-box: fill-box; transform-origin: 50% 100%; animation: grow 0.9s cubic-bezier(.2,.8,.2,1) both; }}
  .slide {{ transform-box: fill-box; transform-origin: 0% 50%; animation: slide 1.1s cubic-bezier(.2,.8,.2,1) both; }}
  .fade {{ animation: fade 0.8s ease-out both; }}
  @keyframes grow {{ from {{ transform: scaleY(0); }} to {{ transform: scaleY(1); }} }}
  @keyframes slide {{ from {{ transform: scaleX(0); }} to {{ transform: scaleX(1); }} }}
  @keyframes fade {{ from {{ opacity: 0; }} to {{ opacity: 1; }} }}
  @media (prefers-reduced-motion: reduce) {{ .grow, .slide, .fade {{ animation: none; }} }}
</style>
<rect x="0.5" y="0.5" width="{width - 1}" height="{height - 1}" rx="10" fill="{theme['surface']}" stroke="{theme['border']}"/>
{body}
</svg>
"""


def bar_path(x: float, y: float, w: float, h: float, r: float) -> str:
    """Bar anchored to the baseline with rounded top corners only."""
    r = min(r, w / 2, h)
    return (
        f"M{x:.1f},{y + h:.1f} V{y + r:.1f} Q{x:.1f},{y:.1f} {x + r:.1f},{y:.1f} "
        f"H{x + w - r:.1f} Q{x + w:.1f},{y:.1f} {x + w:.1f},{y + r:.1f} V{y + h:.1f} Z"
    )


def activity_svg(days: list[dict], all_time: int, repo_count: int, theme: dict) -> str:
    width, height = 840, 300
    year_total = sum(d["contributionCount"] for d in days)
    active_days = sum(1 for d in days if d["contributionCount"] > 0)
    tiles = [
        (fmt(year_total), "contributions, 12 months"),
        (fmt(all_time), "contributions, all time"),
        (f"{active_days}", "active days, 12 months"),
        (f"{longest_streak(days)} days", "longest streak"),
        (f"{repo_count}", "repositories"),
    ]
    parts = []
    tile_w = (width - 48) / len(tiles)
    for i, (value, label) in enumerate(tiles):
        x = 24 + i * tile_w
        parts.append(
            f'<g class="fade" style="animation-delay:{i * 0.12:.2f}s">'
            f'<text x="{x:.1f}" y="52" font-size="26" font-weight="700" fill="{theme["ink"]}">{escape(value)}</text>'
            f'<text x="{x:.1f}" y="74" font-size="12" fill="{theme["ink2"]}">{escape(label)}</text></g>'
        )

    weeks = [days[i : i + 7] for i in range(0, len(days), 7)]
    totals = [sum(d["contributionCount"] for d in w) for w in weeks]
    peak = max(totals) or 1
    plot_x, plot_y, plot_w, plot_h = 24, 110, width - 48, 150
    step = plot_w / len(weeks)
    bar_w = max(step - 3, 2)
    base = plot_y + plot_h

    parts.append(f'<text x="24" y="100" font-size="12" font-weight="600" fill="{theme["ink2"]}">Weekly contributions</text>')
    for frac in (0.5, 1.0):
        gy = base - plot_h * frac
        parts.append(f'<line x1="{plot_x}" x2="{plot_x + plot_w}" y1="{gy:.1f}" y2="{gy:.1f}" stroke="{theme["grid"]}" stroke-width="1"/>')
        parts.append(
            f'<text x="{plot_x + plot_w}" y="{gy - 4:.1f}" font-size="10" text-anchor="end" fill="{theme["muted"]}">{fmt(round(peak * frac))}</text>'
        )
    parts.append(f'<line x1="{plot_x}" x2="{plot_x + plot_w}" y1="{base}" y2="{base}" stroke="{theme["grid"]}" stroke-width="1"/>')

    for i, (week, total) in enumerate(zip(weeks, totals)):
        x = plot_x + i * step + (step - bar_w) / 2
        if total > 0:
            h = max(plot_h * total / peak, 2)
            parts.append(
                f'<path class="grow" style="animation-delay:{0.3 + i * 0.015:.3f}s" d="{bar_path(x, base - h, bar_w, h, 4)}" '
                f'fill="{theme["bar"]}"><title>Week of {week[0]['date']}: {total} contributions</title></path>'
            )
        # Label a week where a new month starts; skip a partial first month so labels never collide.
        start = date.fromisoformat(week[0]["date"])
        new_month = start.day <= 7 if i == 0 else start.month != date.fromisoformat(weeks[i - 1][0]["date"]).month
        if new_month and i < len(weeks) - 2:
            parts.append(f'<text x="{x:.1f}" y="{base + 16}" font-size="10" fill="{theme["muted"]}">{start.strftime("%b")}</text>')
    return card(width, height, theme, "\n".join(parts))


def languages_svg(sizes: dict[str, int], theme: dict) -> str:
    ranked = sorted(sizes.items(), key=lambda kv: kv[1], reverse=True)
    total = sum(sizes.values()) or 1
    rows = ranked[:TOP_LANGUAGES]
    other = sum(v for _, v in ranked[TOP_LANGUAGES:])
    if other:
        rows.append(("Other", other))

    width = 840
    label_w, row_h, top = 120, 26, 52
    height = top + len(rows) * row_h + 16
    bar_max = width - 24 - label_w - 70
    peak = rows[0][1]
    parts = [f'<text x="24" y="32" font-size="14" font-weight="600" fill="{theme["ink"]}">Languages across all my repositories</text>']
    for i, (name, size) in enumerate(rows):
        y = top + i * row_h
        w = max(bar_max * size / peak, 2)
        pct = 100 * size / total
        parts.append(
            f'<text x="24" y="{y + 13}" font-size="12" fill="{theme["ink2"]}">{escape(name)}</text>'
            f'<rect class="slide" style="animation-delay:{0.2 + i * 0.08:.2f}s" x="{24 + label_w}" y="{y + 2}" width="{w:.1f}" height="14" rx="4" '
            f'fill="{theme["bar"]}"><title>{escape(name)}: {pct:.1f}%</title></rect>'
            f'<text class="fade" style="animation-delay:{0.9 + i * 0.08:.2f}s" x="{24 + label_w + w + 8:.1f}" y="{y + 13}" font-size="12" fill="{theme["ink"]}">{pct:.1f}%</text>'
        )
    return card(width, height, theme, "\n".join(parts))


def main() -> None:
    days, years = fetch_calendar()
    all_time = fetch_all_time_total(years)
    sizes, repo_count = fetch_languages()
    OUT_DIR.mkdir(parents=True, exist_ok=True)
    for name, theme in THEMES.items():
        (OUT_DIR / f"activity-{name}.svg").write_text(activity_svg(days, all_time, repo_count, theme))
        (OUT_DIR / f"languages-{name}.svg").write_text(languages_svg(sizes, theme))
    print(f"Wrote cards to {OUT_DIR}")


if __name__ == "__main__":
    main()
