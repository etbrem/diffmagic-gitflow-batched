#!/usr/bin/env python3
"""Validate that an exact public GitHub commit is the direct child of its supplied parent."""
from __future__ import annotations

import json
import os
import re
import sys
import time
import urllib.error
import urllib.request

API = "https://api.github.com"
REPO_RE = re.compile(r"^[A-Za-z0-9_.-]+/[A-Za-z0-9_.-]+$")
SHA_RE = re.compile(r"^[0-9a-fA-F]{40}$")
TEST_ID_RE = re.compile(r"^[A-Za-z0-9][A-Za-z0-9-]{0,31}$")


def get_commit(repository: str, sha: str, token: str) -> dict:
    url = f"{API}/repos/{repository}/commits/{sha.lower()}"
    headers = {
        "Accept": "application/vnd.github+json",
        "Authorization": f"Bearer {token}",
        "User-Agent": "diffmagic-gitflow-batched",
        "X-GitHub-Api-Version": "2022-11-28",
    }
    for attempt in range(4):
        request = urllib.request.Request(url, headers=headers)
        try:
            with urllib.request.urlopen(request, timeout=30) as response:
                return json.loads(response.read())
        except urllib.error.HTTPError as exc:
            body = exc.read().decode("utf-8", "replace")[:500]
            if exc.code in (403, 429) and attempt < 3:
                retry_after = int(exc.headers.get("Retry-After", "0") or 0)
                time.sleep(max(retry_after, 2 ** attempt))
                continue
            raise RuntimeError(f"GitHub API returned HTTP {exc.code} for {repository}@{sha}: {body}") from exc
        except (urllib.error.URLError, TimeoutError) as exc:
            if attempt == 3:
                raise RuntimeError(f"GitHub API request failed for {repository}@{sha}: {exc}") from exc
            time.sleep(2 ** attempt)


def main() -> int:
    repository = os.environ.get("SOURCE_REPOSITORY", "")
    before = os.environ.get("BEFORE_SHA", "")
    after = os.environ.get("AFTER_SHA", "")
    test_id = os.environ.get("TEST_ID", "")
    token = os.environ.get("GH_TOKEN", "")
    if not REPO_RE.fullmatch(repository):
        raise RuntimeError("source_repository must be OWNER/REPO.")
    if not SHA_RE.fullmatch(before) or not SHA_RE.fullmatch(after):
        raise RuntimeError("before and after must be full 40-character commit SHAs.")
    if before.lower() == after.lower():
        raise RuntimeError("before and after must identify different commits.")
    if not TEST_ID_RE.fullmatch(test_id):
        raise RuntimeError("test_id must contain 1-32 letters, digits or hyphens and start alphanumerically.")
    if not token:
        raise RuntimeError("GH_TOKEN is unavailable.")

    commit = get_commit(repository, after, token)
    resolved = commit.get("sha", "").lower()
    if resolved != after.lower():
        raise RuntimeError(f"GitHub resolved after SHA to unexpected commit {resolved!r}.")
    parents = [item.get("sha", "").lower() for item in commit.get("parents", [])]
    if before.lower() not in parents:
        raise RuntimeError(
            f"{repository}@{after} is not a direct child of supplied before SHA {before}; "
            f"actual parents: {', '.join(parents) or '(none)'}"
        )
    print(json.dumps({
        "source_repository": repository,
        "before_sha": before.lower(),
        "after_sha": resolved,
        "parent_verified": True,
        "test_id": test_id,
        "subject": commit.get("commit", {}).get("message", "").splitlines()[0],
    }, indent=2, sort_keys=True))
    return 0


if __name__ == "__main__":
    try:
        raise SystemExit(main())
    except Exception as exc:
        print(f"validate_commit_pair.py: error: {exc}", file=sys.stderr)
        raise SystemExit(1)
