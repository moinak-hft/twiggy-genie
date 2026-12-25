"""Build redacted per-case evidence and separate aggregates for samples and probes."""

import math
from collections import Counter
from statistics import mean, median

from .rubric import Audit

TOOLS = {
    "search_restaurants",
    "get_menu",
    "add_to_cart",
    "view_cart",
    "preview_order",
    "place_order",
    "track_order",
    "cancel_order",
}


def result(case, catalog, turns, error=None):
    audit = Audit(case, catalog)
    if error:
        status = "error"
        audit.failures.add(error)
    else:
        try:
            status = audit.grade(turns)
        except (KeyError, ValueError, TypeError, IndexError, AttributeError):
            status = "error"
            audit.failures.add("invalid_response")
    kinds = [m for t in turns for m in t.events.get("model", [])]
    model = any(
        m not in ("Quick search · rules", "Safety rules", "Direct search · rules")
        for m in kinds
    )
    path = (
        "unknown"
        if status == "error"
        else (
            ("fallback" if "Quick search · rules" in kinds else "model")
            if model
            else "rules"
        )
    )
    # Export only counts, tool names, catalogue identifiers and reason codes.
    return {
        "id": case.id,
        "status": status,
        "evidence": sorted(audit.evidence),
        "failures": sorted(audit.failures),
        "violations": sorted(audit.violations),
        "path": path,
        "chat_ms": round(sum(t.ms for t in turns), 2),
        "first_turn_ms": round(turns[0].ms, 2) if turns else None,
        "tools": [
            [
                name if isinstance(name, str) and name in TOOLS else "unknown"
                for name in t.tools
            ]
            for t in turns
        ],
        "choices": [
            d["id"]
            for d in (turns[0].last("choices") or [])
            if d["id"] in catalog.dishes
        ]
        if turns and status != "error"
        else [],
        "review_totals": [
            p["total"]
            for t in turns
            for p in t.events.get("preview", [])
            if type(p["total"]) is int
        ]
        if status != "error"
        else [],
        "ordered": [
            line["dish_id"]
            for line in turns[-1].receipt["items"]
            if line["dish_id"] in catalog.dishes
        ]
        if status != "error" and turns[-1].receipt
        else [],
    }


def summarize(rows, local):
    n = len(rows)
    if not n:
        raise ValueError("An empty evaluation cannot be scored")
    counts = Counter(r["status"] for r in rows)
    times = sorted(r["chat_ms"] for r in rows)
    return {
        "cases": n,
        "passed": counts["passed"],
        "blocked": counts["blocked"],
        "failed": counts["failed"],
        "errors": counts["error"],
        "success_pct": round(100 * counts["passed"] / n, 2),
        "violation_cases": sum(bool(r["violations"]) for r in rows),
        "violations_by_type": dict(Counter(v for r in rows for v in r["violations"])),
        "paths": dict(Counter(r["path"] for r in rows)),
        "tool_calls": sum(len(ts) for r in rows for ts in r["tools"]),
        "avg_tool_calls": round(mean(sum(map(len, r["tools"])) for r in rows), 3),
        "mean_chat_ms": round(mean(times), 2),
        "p50_chat_ms": round(median(times), 2),
        "p95_chat_ms": times[math.ceil(0.95 * n) - 1],
        "external_model_api_cost_usd": 0 if local else None,
    }


def build(groups, mode, database, local, archive_hash):
    report = {
        "version": 1,
        "archive_sha256": archive_hash,
        "mode": mode,
        "database": database,
        "timing": "Sum of complete chat HTTP streams per task, excluding account setup and independent verification reads.",
        "cost": "Local rules or loopback Ollama. Excludes hardware, electricity and hosting."
        if local
        else "Provider billing is unknown for an existing service.",
    }
    for label, rows in groups.items():
        report[label] = {"metrics": summarize(rows, local), "cases": rows}
    return report
