"""Render verification results as a console table, Markdown, or JSON.

Format is chosen by file extension, matching the Config Compliance Auditor's
behaviour so the two tools feel like siblings.
"""

from __future__ import annotations

import json
import os
from dataclasses import dataclass, asdict
from datetime import datetime, timezone


@dataclass
class Result:
    category: str   # OSPF, iBGP, eBGP, Reflection, RIB, Data plane
    target: str     # the node, or "node -> peer"
    check: str      # short name of the assertion
    passed: bool
    detail: str


def summarise(results):
    passed = sum(1 for r in results if r.passed)
    return passed, len(results) - passed, len(results)


def render_console(results, elapsed, converged: bool) -> str:
    if not results:
        return "no checks ran"

    w_cat = max(len("CATEGORY"), *(len(r.category) for r in results))
    w_tgt = max(len("TARGET"), *(len(r.target) for r in results))
    w_chk = max(len("CHECK"), *(len(r.check) for r in results))

    lines = []
    header = f"{'':<4}  {'CATEGORY':<{w_cat}}  {'TARGET':<{w_tgt}}  {'CHECK':<{w_chk}}  DETAIL"
    lines.append(header)
    lines.append("-" * (len(header) + 20))

    last = None
    for r in results:
        if last is not None and r.category != last:
            lines.append("")
        last = r.category
        mark = "PASS" if r.passed else "FAIL"
        lines.append(f"{mark:<4}  {r.category:<{w_cat}}  {r.target:<{w_tgt}}  {r.check:<{w_chk}}  {r.detail}")

    passed, failed, total = summarise(results)
    lines.append("")
    lines.append("-" * (len(header) + 20))
    verdict = "CONVERGED" if converged else "NOT CONVERGED"
    lines.append(f"{verdict}: {passed}/{total} checks passed, {failed} failed, in {elapsed:.1f}s")
    return "\n".join(lines)


def render_markdown(results, elapsed, converged: bool) -> str:
    passed, failed, total = summarise(results)
    now = datetime.now(timezone.utc).strftime("%Y-%m-%d %H:%M:%S UTC")

    out = [
        "# Routing lab verification",
        "",
        f"**{'Converged' if converged else 'NOT converged'}** — "
        f"{passed}/{total} checks passed, {failed} failed, in {elapsed:.1f}s.",
        "",
        f"_Generated {now}_",
        "",
    ]

    for category in dict.fromkeys(r.category for r in results):
        rows = [r for r in results if r.category == category]
        cat_passed = sum(1 for r in rows if r.passed)
        out += [
            f"## {category} ({cat_passed}/{len(rows)})",
            "",
            "| | Target | Check | Detail |",
            "|---|---|---|---|",
        ]
        for r in rows:
            detail = r.detail.replace("|", "\\|")
            out.append(f"| {'PASS' if r.passed else 'FAIL'} | `{r.target}` | {r.check} | {detail} |")
        out.append("")

    return "\n".join(out)


def render_json(results, elapsed, converged: bool) -> str:
    passed, failed, total = summarise(results)
    return json.dumps(
        {
            "generated": datetime.now(timezone.utc).isoformat(),
            "converged": converged,
            "elapsedSeconds": round(elapsed, 2),
            "summary": {"passed": passed, "failed": failed, "total": total},
            "checks": [asdict(r) for r in results],
        },
        indent=2,
    )


def write_report(path: str, results, elapsed, converged: bool) -> str:
    """Write a report, picking the format from the file extension."""
    ext = os.path.splitext(path)[1].lower()
    if ext == ".json":
        body = render_json(results, elapsed, converged)
    elif ext in (".md", ".markdown"):
        body = render_markdown(results, elapsed, converged)
    else:
        raise ValueError(f"unsupported report extension {ext!r}; use .md or .json")

    parent = os.path.dirname(os.path.abspath(path))
    os.makedirs(parent, exist_ok=True)
    with open(path, "w", encoding="utf-8") as fh:
        fh.write(body + "\n")
    return path
