#!/usr/bin/env python3
"""Coordinate an optional Azure release and check the Pi deployment result."""
import json
import os
import re
import sys
import time
from datetime import datetime, timedelta, timezone
import urllib.error
import urllib.parse
import urllib.request

API = "https://api.github.com"
REPO = re.compile(r"[A-Za-z0-9_.-]+/[A-Za-z0-9_.-]+")
SHA = re.compile(r"(?:[0-9a-f]{40}|[0-9a-f]{64})")
IMAGE = re.compile(r"ghcr\.io/[a-z0-9_.-]+/e2proxy@sha256:[0-9a-f]{64}")
RELEASE = re.compile(r"[0-9]{1,20}-[0-9]{1,10}")


def valid_repo(repo):
    return bool(REPO.fullmatch(repo)) and all(part not in (".", "..") for part in repo.split("/"))


class NoRedirect(urllib.request.HTTPRedirectHandler):
    def redirect_request(self, req, fp, code, msg, headers, newurl):
        return None


def request(path, token, payload=None):
    if not token:
        raise ValueError("required GitHub Actions token is missing")
    data = None if payload is None else json.dumps(payload).encode()
    req = urllib.request.Request(API + path, data=data, headers={
        "Authorization": "Bearer " + token,
        "Accept": "application/vnd.github+json",
        "X-GitHub-Api-Version": "2022-11-28",
        "Content-Type": "application/json",
    })
    try:
        with urllib.request.build_opener(NoRedirect()).open(req, timeout=15) as response:
            body = response.read(4 * 1024 * 1024 + 1)
            if len(body) > 4 * 1024 * 1024:
                raise ValueError("GitHub API response exceeds 4 MiB")
            return json.loads(body) if body else None
    except urllib.error.HTTPError as exc:
        raise ValueError(f"GitHub API returned HTTP {exc.code} for {path.split('?')[0]}") from exc
    except urllib.error.URLError as exc:
        raise ValueError(f"GitHub API request failed: {exc.reason}") from exc


def pages(path, key, token):
    for page in range(1, 11):
        separator = "&" if "?" in path else "?"
        result = request(f"{path}{separator}per_page=100&page={page}", token)
        items = result[key]
        if not isinstance(items, list):
            raise ValueError("invalid GitHub API list")
        yield from items
        if len(items) < 100:
            return
    raise ValueError("GitHub API pagination limit exceeded")


def check_azure(repo, token, run):
    run_id = run.get("id")
    attempt = run.get("run_attempt")
    if type(run_id) is not int or run_id <= 0 or type(attempt) is not int or attempt <= 0:
        raise ValueError("invalid Azure run identity or attempt")
    jobs = list(pages(f"/repos/{repo}/actions/runs/{run_id}/attempts/{attempt}/jobs", "jobs", token))
    matches = [job for job in jobs if job.get("name") == "vm"]
    if len(matches) != 1 or matches[0].get("conclusion") != "success":
        raise ValueError("Azure vm deploy job did not succeed")
    steps = [step for step in matches[0].get("steps", []) if step.get("name") == "e2proxy deploy"]
    if len(steps) != 1 or steps[0].get("conclusion") != "success":
        raise ValueError("Azure e2proxy deploy step was skipped or failed")


def source_started(repo, token, release_id):
    run_id, attempt = release_id.split("-")
    if int(run_id) <= 0 or int(attempt) <= 0:
        raise ValueError("invalid producer run or attempt")
    jobs = pages(f"/repos/{repo}/actions/runs/{run_id}/attempts/{attempt}/jobs", "jobs", token)
    builds = [job for job in jobs if job.get("name") == "build" and job.get("run_attempt") == int(attempt)]
    if len(builds) != 1:
        raise ValueError("cannot identify the producer build job for this attempt")
    started = builds[0].get("started_at")
    if not isinstance(started, str):
        raise ValueError("producer build start time is missing")
    try:
        start = datetime.strptime(started, "%Y-%m-%dT%H:%M:%SZ").replace(tzinfo=timezone.utc)
    except ValueError as exc:
        raise ValueError("invalid producer build start time") from exc
    return (start - timedelta(minutes=2)).strftime("%Y-%m-%dT%H:%M:%SZ")


def coordinate(repo, token, image, sha, release_id, source_repo, source_token, timeout=2700):
    if not valid_repo(repo) or not valid_repo(source_repo):
        raise ValueError("invalid E2PROXY_AZURE_REPOSITORY (expected owner/repo)")
    if not token:
        raise ValueError("AZURE_E2PROXY_WORKFLOW_TOKEN is required when coordination is enabled")
    if not IMAGE.fullmatch(image) or not SHA.fullmatch(sha) or not RELEASE.fullmatch(release_id):
        raise ValueError("invalid image digest, source SHA or release id")
    # pi-deploy currently accepts exactly 40 hexadecimal digits.
    if len(sha) != 40:
        raise ValueError("pi-deploy requires a 40-character source SHA")
    if not image.startswith(f"ghcr.io/{source_repo.split('/')[0].lower()}/e2proxy@"):
        raise ValueError("candidate image does not belong to source repository owner")
    path = f"/repos/{repo}/actions/workflows/e2proxy.yml"
    title = "e2proxy-release-" + release_id
    started = source_started(source_repo, source_token, release_id)
    query = urllib.parse.urlencode({"event": "workflow_dispatch", "branch": "main", "created": ">=" + started})

    def matching():
        return [r for r in pages(path + "/runs?" + query, "workflow_runs", token)
                if r.get("display_title") == title]

    if matching():
        raise ValueError("release id already exists in Azure; refusing duplicate dispatch")
    main = request(f"/repos/{source_repo}/git/ref/heads/main", source_token)
    if main.get("object", {}).get("sha") != sha:
        raise ValueError("candidate is no longer main; refusing Azure dispatch")
    # A failed/uncertain POST is never retried: it may already have started a deployment.
    dispatched = request(path + "/dispatches", token, {"ref": "main", "inputs": {
        "action": "deploy", "image": image, "expected_sha": sha, "release_id": release_id,
    }})
    deadline = time.monotonic() + timeout
    run_id = None
    if dispatched is not None:
        if not isinstance(dispatched, dict) or type(dispatched.get("workflow_run_id")) is not int \
                or dispatched["workflow_run_id"] <= 0:
            raise ValueError("invalid dispatch response; Azure deployment may still be running")
        run_id = dispatched["workflow_run_id"]
    while time.monotonic() < deadline:
        runs = ([request(f"/repos/{repo}/actions/runs/{run_id}", token)] if run_id is not None
                else matching())
        if len(runs) > 1:
            raise ValueError("multiple Azure runs have the release id")
        if runs:
            run = runs[0]
            if run_id is not None and run.get("id") != run_id:
                raise ValueError("Azure run identity changed")
            run_id = run.get("id")
            if (type(run_id) is not int or run_id <= 0 or run.get("display_title") != title
                    or run.get("event") != "workflow_dispatch" or run.get("head_branch") != "main"
                    or run.get("path") != ".github/workflows/e2proxy.yml"
                    or (run.get("repository") or {}).get("full_name", "").lower() != repo.lower()):
                raise ValueError("Azure run identity does not match the dispatch")
            if run.get("status") == "completed":
                if run.get("conclusion") != "success":
                    raise ValueError(f"Azure deployment failed: {run.get('conclusion')}")
                check_azure(repo, token, run)
                print(f"Azure release {release_id} succeeded (run {run_id})")
                return
        time.sleep(10)
    raise ValueError("timed out waiting for Azure; deployment may still be running")


def check_pi(repo, token, run_id, attempt, targets):
    if not valid_repo(repo) or not run_id.isdigit() or not attempt.isdigit():
        raise ValueError("invalid producer workflow identity")
    if not isinstance(targets, list) or not targets:
        raise ValueError("coordinated release requires at least one Pi target")
    hosts = [target["host"] for target in targets]
    jobs = list(pages(f"/repos/{repo}/actions/runs/{run_id}/attempts/{attempt}/jobs", "jobs", token))
    for host in hosts:
        matches = [job for job in jobs if job.get("name") == f"deploy ({host})"]
        if len(matches) != 1 or matches[0].get("conclusion") != "success":
            raise ValueError(f"Pi deployment not successful for {host}; release is partial")
        steps = matches[0].get("steps", [])
        deployed = [s for s in steps if s.get("name") == "Deploy via pi-deploy (guardrails, selftest, rollback)"]
        if len(deployed) != 1 or deployed[0].get("conclusion") != "success":
            raise ValueError(f"Pi deployment skipped or failed for {host}; release is partial")
    print("All selected Pi deployments completed successfully")


def main():
    try:
        if sys.argv[1:] == ["azure"]:
            coordinate(os.environ["AZURE_REPOSITORY"], os.environ.get("AZURE_TOKEN", ""),
                       os.environ["IMAGE_REF"], os.environ["GITHUB_SHA"], os.environ["RELEASE_ID"],
                       os.environ["GITHUB_REPOSITORY"], os.environ.get("SOURCE_TOKEN", ""))
        elif sys.argv[1:] == ["pi"]:
            check_pi(os.environ["GITHUB_REPOSITORY"], os.environ.get("GITHUB_TOKEN", ""),
                     os.environ["GITHUB_RUN_ID"], os.environ["GITHUB_RUN_ATTEMPT"],
                     json.loads(os.environ["TARGETS"]))
        else:
            raise ValueError("usage: coordinated_release.py azure|pi")
    except (ValueError, KeyError, TypeError, json.JSONDecodeError) as exc:
        print(f"::error::{exc}", file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())
