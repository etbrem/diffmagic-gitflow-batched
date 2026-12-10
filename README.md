# Diffmagic Gitflow — Batched Public-Repository Stress Tests

This repository is the workflow host for running the existing Diffmagic Gitflow against commits in arbitrary public GitHub repositories. The source repositories do not need to install a workflow or grant permissions.

## Architecture

- `.github/workflows/dispatch-diffmagic-batch.yml` prepares this repository's Diffmagic runtime cache, then dispatches independent case workflow runs with bounded concurrency.
- `.github/workflows/run-diffmagic-case.yml` validates that the supplied `before` commit is the direct parent of `after`, then calls the central reusable Diffmagic workflow.
- The central reusable workflows live in [etbrem/diffmagic-gitflow](https://github.com/etbrem/diffmagic-gitflow) and are pinned to immutable commit SHAs.
- Each case run uploads its normal Diffmagic report artifact. The batch-dispatch run uploads a manifest mapping dataset rows to case workflow run IDs and URLs.

## Run a batch

1. Add rows to `dataset/commits.csv`, retaining the supplied columns.
2. In Actions, run **Dispatch Diffmagic batch**.
3. Set the manifest path (default: `dataset/commits.csv`) and maximum parallel cases (default: 3).
4. Open the batch run artifact `diffmagic-batch-dispatch-manifest` to retrieve every case's workflow run ID, URL, and conclusion.

Each commit is an independent workflow run, so its artifacts and logs remain directly addressable by the existing authenticated viewer.

## Run one case

Run **Run Diffmagic case** manually with:
- `source_repository`: public repository in `OWNER/REPO` form
- `before`: full parent commit SHA
- `after`: full commit SHA
- `test_id`: unique short identifier

## Cache behavior

The batch workflow calls the central `install-diffmagic.yml` reusable workflow once before dispatching cases. This warms the cache in this repository; it does not reuse the cache from `tmptest2`. Individual case runs then call the central `run-diffmagic.yml` reusable workflow.

## Dataset fields

The CSV keeps the original source metadata: `repo,sha,parent_sha,url,date,committing_author,claude_trailer,files_changed,lines_changed,java_files,java_lines_changed,non_test_java_lines_changed,subject`.

The dispatcher derives a stable `test_id` from the commit SHA, so no additional column is required. It rejects malformed rows, duplicate commit SHAs, and invalid repository/SHA values before dispatching.

## Scope and safety

Only public source repositories are accepted by this first version. The runner fetches the exact parent/commit pair through the existing Gitflow materializer; it does not clone or mirror complete upstream repositories into this repository. No source files or patches are published to GitHub Pages. Reports remain run-scoped Actions artifacts, subject to GitHub artifact access controls.
