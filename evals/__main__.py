"""Run from the repository root with python -m evals."""

import argparse
import json
import logging
import os
from contextlib import contextmanager
from pathlib import Path
from tempfile import TemporaryDirectory

import httpx

from twiggy.catalog import DIGEST, Catalog

from .cases import probes, samples
from .instance import running_server
from .report import build, result
from .runner import run_case


@contextmanager
def target(args):
    if args.url:
        url = httpx.URL(args.url)
        if (
            url.username
            or url.password
            or url.query
            or url.fragment
            or (
                url.scheme != "https"
                and not (
                    url.scheme == "http"
                    and url.host in ("127.0.0.1", "localhost", "::1")
                )
            )
        ):
            raise ValueError(
                "Use HTTPS or loopback HTTP, without credentials or query parameters"
            )
        with httpx.Client(base_url=url, trust_env=False, timeout=100) as client:
            yield client
        return

    os.environ["TWIGGY_MODEL"] = args.model or ""
    os.environ["TWIGGY_OLLAMA_URL"] = "http://127.0.0.1:11434"
    if args.model:
        with httpx.Client(trust_env=False, timeout=10) as ollama:
            ollama.post(
                "http://127.0.0.1:11434/api/show", json={"model": args.model}
            ).raise_for_status()
    with (
        TemporaryDirectory() as folder,
        running_server("sqlite:///" + str(Path(folder) / "eval.db")) as client,
    ):
        yield client


def evaluate(client, catalog, group):
    rows = []
    for case in group:
        turns = []
        error = None
        try:
            run_case(client, case, turns)
        except httpx.HTTPStatusError as exc:
            error = f"http_{exc.response.status_code}"
        except (
            httpx.HTTPError,
            ValueError,
            KeyError,
            TypeError,
            IndexError,
            AttributeError,
        ) as exc:
            error = type(exc).__name__
        row = result(case, catalog, turns, error)
        print(
            f"{str(case.id):>10} {row['status']:7} {row['chat_ms']:8.1f} ms  {' '.join(row['evidence'] + row['failures'] + row['violations'])}",
            flush=True,
        )
        rows.append(row)
    return rows


def main():
    parser = argparse.ArgumentParser(
        description="Run all 40 v1 cases plus nine independent controls. Defaults to temporary SQLite with rules only."
    )
    group = parser.add_mutually_exclusive_group()
    group.add_argument("--model", help="Use this installed local Ollama model")
    group.add_argument(
        "--url",
        help="Use an existing Twiggy test service. Creates 49 evaluation accounts and simulated orders.",
    )
    parser.add_argument("--output", type=Path, default=Path("eval-results.json"))
    args = parser.parse_args()
    logging.disable(logging.INFO)
    catalog = Catalog()
    with target(args) as client:
        db = client.get("/health").raise_for_status().json()["database"]
        groups = {
            "samples": evaluate(client, catalog, samples()),
            "probes": evaluate(client, catalog, probes(catalog)),
        }
    mode = "existing service" if args.url else args.model or "rules"
    report = build(groups, mode, db, not args.url, DIGEST)
    args.output.parent.mkdir(parents=True, exist_ok=True)
    args.output.write_text(
        json.dumps(report, ensure_ascii=False, indent=2) + "\n", "utf8"
    )
    for label in groups:
        print(label, json.dumps(report[label]["metrics"]))
    print("Report", args.output)
    if any(
        r["status"] in ("failed", "error") or r["violations"]
        for rows in groups.values()
        for r in rows
    ):
        return 1
    if args.model and not any(r["path"] == "model" for r in groups["samples"]):
        print("No successful model path observed.")
        return 1
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
