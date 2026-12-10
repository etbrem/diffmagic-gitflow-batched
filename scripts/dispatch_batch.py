#!/usr/bin/env python3
"""Dispatch independent Diffmagic case workflows with bounded concurrency and persist run IDs."""
from __future__ import annotations

import csv
import json
import os
from pathlib import Path
import re
import sys
import time
import urllib.error
import urllib.parse
import urllib.request
from datetime import datetime, timezone

API = "https://api.github.com"
REPO_RE = re.compile(r"^[A-Za-z0-9_.-]+/[A-Za-z0-9_.-]+$")
SHA_RE = re.compile(r"^[0-9a-fA-F]{40}$")
REQUIRED = ("repo", "sha", "parent_sha", "url", "date", "committing_author",
            "claude_trailer", "files_changed", "lines_changed", "java_files",
            "java_lines_changed", "non_test_java_lines_changed", "subject")


def api(method: str, path: str, token: str, payload: dict | None = None) -> dict | None:
    url = API + path
    body = json.dumps(payload).encode() if payload is not None else None
    headers = {
        "Accept": "application/vnd.github+json",
        "Authorization": f"Bearer {token}",
        "User-Agent": "diffmagic-gitflow-batched",
        "X-GitHub-Api-Version": "2022-11-28",
    }
    if body is not None:
        headers["Content-Type"] = "application/json"
    for attempt in range(5):
        request = urllib.request.Request(url, data=body, headers=headers, method=method)
        try:
            with urllib.request.urlopen(request, timeout=45) as response:
                raw = response.read()
                return json.loads(raw) if raw else None
        except urllib.error.HTTPError as exc:
            detail = exc.read().decode("utf-8", "replace")[:700]
            if exc.code in (403, 429, 500, 502, 503, 504) and attempt < 4:
                delay = int(exc.headers.get("Retry-After", "0") or 0)
                time.sleep(max(delay, 2 ** attempt))
                continue
            raise RuntimeError(f"GitHub API {method} {path} returned HTTP {exc.code}: {detail}") from exc
        except (urllib.error.URLError, TimeoutError) as exc:
            if attempt == 4:
                raise RuntimeError(f"GitHub API request failed: {exc}") from exc
            time.sleep(2 ** attempt)
    raise RuntimeError(f"GitHub API request failed: {method} {path}")


def load_cases(path: Path) -> list[dict]:
    with path.open(newline="", encoding="utf-8-sig") as handle:
        reader = csv.DictReader(handle)
        missing = [name for name in REQUIRED if name not in (reader.fieldnames or [])]
        if missing:
            raise RuntimeError(f"CSV is missing required columns: {', '.join(missing)}")
        rows = []
        seen = set()
        for line, raw in enumerate(reader, start=2):
            row = {key: (value or "").strip() for key, value in raw.items() if key}
            if not any(row.values()):
                continue
            repo, sha, parent = row["repo"], row["sha"], row["parent_sha"]
            if not REPO_RE.fullmatch(repo):
                raise RuntimeError(f"CSV line {line}: invalid repo {repo!r}")
            if not SHA_RE.fullmatch(sha) or not SHA_RE.fullmatch(parent):
                raise RuntimeError(f"CSV line {line}: sha and parent_sha must be full 40-character SHAs")
            if sha.lower() == parent.lower():
                raise RuntimeError(f"CSV line {line}: commit cannot be its own parent")
            if sha.lower() in seen:
                raise RuntimeError(f"CSV line {line}: duplicate commit SHA {sha}")
            seen.add(sha.lower())
            expected_url = f"https://github.com/{repo}/commit/{sha}"
            if row["url"] and row["url"].rstrip("/") != expected_url:
                raise RuntimeError(f"CSV line {line}: url does not match repo and sha; expected {expected_url}")
            row["url"] = expected_url
            row["test_id"] = "case-" + sha[:12].lower()
            rows.append(row)
    if not rows:
        raise RuntimeError(f"No dataset rows found in {path}")
    return rows


def dispatch_case(repo: str, workflow: str, ref: str, token: str, row: dict, batch_id: str) -> str:
    path = f"/repos/{repo}/actions/workflows/{urllib.parse.quote(workflow, safe='')}/dispatches"
    api("POST", path, token, {
        "ref": ref,
        "inputs": {
            "test_id": row["test_id"],
            "source_repository": row["repo"],
            "before": row["parent_sha"].lower(),
            "after": row["sha"].lower(),
            "batch_id": batch_id,
        },
    })
    return f"Diffmagic {row['test_id']} [{batch_id}]"


def list_runs(repo: str, workflow: str, ref: str, token: str) -> list[dict]:
    path = (f"/repos/{repo}/actions/workflows/{urllib.parse.quote(workflow, safe='')}/runs"
            f"?event=workflow_dispatch&branch={urllib.parse.quote(ref, safe='')}&per_page=100")
    result = api("GET", path, token) or {}
    return result.get("workflow_runs", [])


def persist(results: list[dict], path: Path) -> None:
    document = {
        "schema_version": 1,
        "repository": os.environ["GITHUB_REPOSITORY"],
        "batch_run_id": os.environ.get("GITHUB_RUN_ID"),
        "updated_at": datetime.now(timezone.utc).isoformat(),
        "results": results,
    }
    path.write_text(json.dumps(document, indent=2, sort_keys=True) + "\n", encoding="utf-8")


def write_summary(results: list[dict]) -> None:
    summary = Path(os.environ.get("GITHUB_STEP_SUMMARY", "/dev/null"))
    failures = sum(1 for item in results if item.get("status") != "completed" or item.get("conclusion") != "success")
    with summary.open("a", encoding="utf-8") as handle:
        handle.write("\n## Diffmagic batch results\n\n")
        handle.write(f"- Cases: **{len(results)}**\n")
        handle.write(f"- Successful: **{len(results) - failures}**\n")
        handle.write(f"- Failed or uncorrelated: **{failures}**\n\n")
        handle.write("| Test ID | Source commit | Workflow run | Conclusion |\n")
        handle.write("|---|---|---:|---|\n")
        for item in results:
            run_link = f"[{item['run_id']}]({item['run_url']})" if item.get("run_id") else "Not created"
            handle.write(f"| {item['test_id']} | {item['repo']}@{item['sha'][:12]} | {run_link} | {item.get('conclusion') or item.get('status')} |\n")


def main() -> int:
    token = os.environ.get("GH_TOKEN", "")
    harness = os.environ.get("GITHUB_REPOSITORY", "")
    workflow = os.environ.get("CASE_WORKFLOW", "run-diffmagic-case.yml")
    ref = os.environ.get("TARGET_REF", "main")
    manifest = Path(os.environ.get("MANIFEST_PATH", "dataset/commits.csv"))
    max_parallel = int(os.environ.get("MAX_PARALLEL", "3"))
    batch_id = "batch-" + os.environ.get("GITHUB_RUN_ID", str(int(time.time())))
    if not token or not REPO_RE.fullmatch(harness):
        raise RuntimeError("GH_TOKEN or GITHUB_REPOSITORY is invalid.")
    if not 1 <= max_parallel <= 10:
        raise RuntimeError("MAX_PARALLEL must be between 1 and 10.")
    cases = load_cases(manifest)
    results: list[dict] = []
    output = Path("batch-results.json")

    for offset in range(0, len(cases), max_parallel):
        group = cases[offset:offset + max_parallel]
        expected_names = {}
        for row in group:
            item = {
                "test_id": row["test_id"], "repo": row["repo"], "sha": row["sha"],
                "parent_sha": row["parent_sha"], "url": row["url"],
                "subject": row["subject"], "batch_id": batch_id,
                "status": "dispatching", "run_id": None, "run_url": None,
                "conclusion": None,
            }
            results.append(item)
            try:
                expected_names[dispatch_case(harness, workflow, ref, token, row, batch_id)] = item
                item["status"] = "dispatched"
                print(f"Dispatched {row['repo']}@{row['sha']} as {row['test_id']}", flush=True)
            except Exception as exc:
                item["status"] = "dispatch_error"
                item["conclusion"] = str(exc)
                print(f"Dispatch failed for {row['test_id']}: {exc}", file=sys.stderr, flush=True)
        persist(results, output)

        # workflow_dispatch returns HTTP 204 rather than the new run ID. Correlate by unique run-name.
        found = set()
        discovery_deadline = time.monotonic() + 180
        while len(found) < len(expected_names) and time.monotonic() < discovery_deadline:
            for run in list_runs(harness, workflow, ref, token):
                title = run.get("display_title") or run.get("name")
                if title in expected_names:
                    item = expected_names[title]
                    if not item["run_id"]:
                        item["run_id"] = run["id"]
                        item["run_url"] = run.get("html_url")
                        item["status"] = run.get("status", "queued")
                        found.add(title)
            if len(found) < len(expected_names):
                time.sleep(5)
        for name, item in expected_names.items():
            if not item["run_id"]:
                item["status"] = "run_not_found"
                item["conclusion"] = "Dispatch returned successfully, but the workflow run was not found within 180 seconds."

        active = {name for name, item in expected_names.items() if item["run_id"]}
        while active:
            current = {run["id"]: run for run in list_runs(harness, workflow, ref, token)}
            for name in list(active):
                item = expected_names[name]
                run = current.get(item["run_id"])
                if not run:
                    continue
                item["status"] = run.get("status", item["status"])
                item["conclusion"] = run.get("conclusion")
                if run.get("status") == "completed":
                    active.remove(name)
                    print(f"Completed {item['test_id']}: {item['conclusion']}", flush=True)
            persist(results, output)
            if active:
                time.sleep(15)

    persist(results, output)
    write_summary(results)
    failures = [item for item in results if item["status"] != "completed" or item.get("conclusion") != "success"]
    print(f"Recorded {len(results)} case runs; {len(failures)} did not succeed.", flush=True)
    return 1 if failures else 0


if __name__ == "__main__":
    try:
        raise SystemExit(main())
    except Exception as exc:
        print(f"dispatch_batch.py: error: {exc}", file=sys.stderr)
        raise SystemExit(1)
