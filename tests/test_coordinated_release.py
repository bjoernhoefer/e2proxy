"""Coordinated release dispatch, verification and failure handling."""
import http.server
import json
import pathlib
import sys
import threading

import pytest

ROOT = pathlib.Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "deploy"))
import coordinated_release as release  # noqa: E402
import selftest  # noqa: E402
from e2proxy.version import INTERNAL_VERSION  # noqa: E402

SHA = "a" * 40
IMAGE = "ghcr.io/example/e2proxy@sha256:" + "b" * 64
AZURE_JOB = {"name": "vm", "conclusion": "success",
             "steps": [{"name": "e2proxy deploy", "conclusion": "success"}]}
SOURCE_STARTED = release.source_started


@pytest.fixture(autouse=True)
def source_start(monkeypatch):
    def started(repo, token, release_id):
        if not token:
            raise ValueError("missing token")
        return "2026-12-25T18:58:00Z"

    monkeypatch.setattr(release, "source_started", started)


def args():
    return ("example/azure", "azure-token", IMAGE, SHA, "123-2", "example/e2proxy", "source-token")


def test_dispatch_and_wait_for_exact_release(monkeypatch):
    calls = []
    runs = iter([[], [{"id": 55, "display_title": "e2proxy-release-123-2",
                       "event": "workflow_dispatch", "head_branch": "main",
                       "path": ".github/workflows/e2proxy.yml", "repository": {"full_name": "example/azure"},
                       "run_attempt": 1, "status": "completed", "conclusion": "success"}], [AZURE_JOB]])
    monkeypatch.setattr(release, "pages", lambda *a: iter(next(runs)))

    def request(path, token, payload=None):
        calls.append((path, token, payload))
        if path.endswith("/git/ref/heads/main"):
            return {"object": {"sha": SHA}}

    monkeypatch.setattr(release, "request", request)
    release.coordinate(*args())
    assert calls[-1] == ("/repos/example/azure/actions/workflows/e2proxy.yml/dispatches", "azure-token",
                         {"ref": "main", "inputs": {"action": "deploy", "image": IMAGE,
                                                    "expected_sha": SHA, "release_id": "123-2"}})


@pytest.mark.parametrize("duplicate", [True, False])
def test_old_history_is_excluded_but_same_attempt_duplicates_are_detected(monkeypatch, duplicate):
    monkeypatch.setattr(release, "source_started", SOURCE_STARTED)
    calls = []

    def request(path, token, payload=None):
        calls.append(path)
        if "/actions/runs/123/attempts/2/jobs" in path:
            return {"jobs": [{"name": "build", "run_attempt": 2, "started_at": "2026-12-25T19:00:00Z"}]}
        if "/workflows/e2proxy.yml/runs?" in path:
            query = release.urllib.parse.parse_qs(release.urllib.parse.urlsplit(path).query)
            # Without the API-side time filter, more than 1000 historical runs fill the pages.
            if query.get("created") != [">=2026-12-25T18:58:00Z"]:
                return {"workflow_runs": [{"display_title": "old"}] * 100}
            return {"workflow_runs": [{"display_title": "e2proxy-release-123-2"}] if duplicate else []}
        if path.endswith("/git/ref/heads/main"):
            return {"object": {"sha": SHA}}
        if path.endswith("/dispatches"):
            return {"workflow_run_id": 45}
        if "/actions/runs/45/attempts/1/jobs" in path:
            return {"jobs": [AZURE_JOB]}
        if path.endswith("/actions/runs/45"):
            return {"id": 45, "run_attempt": 1, "display_title": "e2proxy-release-123-2",
                    "event": "workflow_dispatch", "head_branch": "main",
                    "path": ".github/workflows/e2proxy.yml", "repository": {"full_name": "example/azure"},
                    "status": "completed", "conclusion": "success"}
        raise AssertionError(f"unexpected API call: {path}")

    monkeypatch.setattr(release, "request", request)
    if duplicate:
        with pytest.raises(ValueError, match="already exists"):
            release.coordinate(*args())
        assert len(calls) == 2  # no dispatch and no unbounded history traversal
    else:
        release.coordinate(*args())
        assert len(calls) == 6


def test_missing_source_attempt_start_fails_before_dispatch(monkeypatch):
    monkeypatch.setattr(release, "source_started", SOURCE_STARTED)
    monkeypatch.setattr(release, "pages", lambda *a: iter([{"name": "build", "run_attempt": 1,
                                                             "started_at": "2020-01-01T00:00:00Z"}]))
    with pytest.raises(ValueError, match="cannot identify"):
        release.coordinate(*args())


@pytest.mark.parametrize("index,value", [
    (0, "../azure"), (1, ""), (2, IMAGE.replace("@sha256:", ":latest@sha256:")),
    (3, "a" * 64), (4, "1/2"), (5, "invalid"), (6, ""),
])
def test_invalid_inputs_never_dispatch(monkeypatch, index, value):
    values = list(args())
    values[index] = value
    monkeypatch.setattr(release, "pages", lambda *a: iter([]))
    monkeypatch.setattr(release, "request", lambda path, token, payload=None:
                        (_ for _ in ()).throw(ValueError("missing token")) if not token else
                        {"object": {"sha": SHA}})
    with pytest.raises(ValueError):
        release.coordinate(*values)


def test_stale_main_and_existing_release_never_dispatch(monkeypatch):
    monkeypatch.setattr(release, "pages", lambda *a: iter([]))
    calls = []
    monkeypatch.setattr(release, "request", lambda *a: calls.append(a) or {"object": {"sha": "c" * 40}})
    with pytest.raises(ValueError, match="no longer main"):
        release.coordinate(*args())
    assert len(calls) == 1
    monkeypatch.setattr(release, "pages", lambda *a: iter([{"display_title": "e2proxy-release-123-2"}]))
    with pytest.raises(ValueError, match="already exists"):
        release.coordinate(*args())
    assert len(calls) == 1


@pytest.mark.parametrize("status,conclusion", [("completed", "failure"), ("completed", "cancelled")])
def test_azure_failure_blocks_pi(monkeypatch, status, conclusion):
    run = {"id": 1, "display_title": "e2proxy-release-123-2", "event": "workflow_dispatch",
           "head_branch": "main", "path": ".github/workflows/e2proxy.yml",
           "repository": {"full_name": "example/azure"}, "status": status, "conclusion": conclusion}
    responses = iter([[], [run]])
    monkeypatch.setattr(release, "pages", lambda *a: iter(next(responses)))
    monkeypatch.setattr(release, "request", lambda path, token, payload=None:
                        {"object": {"sha": SHA}} if path.endswith("/main") else None)
    with pytest.raises(ValueError, match="Azure deployment failed"):
        release.coordinate(*args())


def test_azure_timeout_is_explicit(monkeypatch):
    monkeypatch.setattr(release, "pages", lambda *a: iter([]))
    monkeypatch.setattr(release, "request", lambda path, *a:
                        {"object": {"sha": SHA}} if path.endswith("/main") else None)
    with pytest.raises(ValueError, match="may still be running"):
        release.coordinate(*args(), timeout=0)


def test_dispatch_with_run_id_uses_validated_api_path(monkeypatch):
    monkeypatch.setattr(release, "pages", lambda path, *a: iter([AZURE_JOB] if path.endswith("/jobs") else []))
    calls = []

    def request(path, token, payload=None):
        calls.append(path)
        if path.endswith("/main"):
            return {"object": {"sha": SHA}}
        if path.endswith("/dispatches"):
            return {"workflow_run_id": 45, "run_url": "https://evil.invalid"}
        return {"id": 45, "display_title": "e2proxy-release-123-2", "event": "workflow_dispatch",
                "head_branch": "main", "path": ".github/workflows/e2proxy.yml",
                "repository": {"full_name": "example/azure"}, "run_attempt": 1,
                "status": "completed", "conclusion": "success"}

    monkeypatch.setattr(release, "request", request)
    release.coordinate(*args())
    assert calls[-1] == "/repos/example/azure/actions/runs/45"


@pytest.mark.parametrize("jobs", [
    [],
    [{"name": "vm", "conclusion": "skipped", "steps": []}],
    [{"name": "vm", "conclusion": "success", "steps": []}],
    [{"name": "vm", "conclusion": "success",
      "steps": [{"name": "e2proxy deploy", "conclusion": "skipped"}]}],
    [AZURE_JOB, AZURE_JOB],
])
def test_azure_actual_deploy_step_required(monkeypatch, jobs):
    monkeypatch.setattr(release, "pages", lambda *a: iter(jobs))
    with pytest.raises(ValueError, match="Azure"):
        release.check_azure("example/azure", "token", {"id": 45, "run_attempt": 1})


def test_run_id_with_wrong_identity_is_rejected(monkeypatch):
    monkeypatch.setattr(release, "pages", lambda *a: iter([]))

    def request(path, token, payload=None):
        if path.endswith("/main"):
            return {"object": {"sha": SHA}}
        if path.endswith("/dispatches"):
            return {"workflow_run_id": 45}
        return {"id": 45, "display_title": "wrong", "event": "workflow_dispatch", "head_branch": "main",
                "path": ".github/workflows/e2proxy.yml", "repository": {"full_name": "example/azure"},
                "status": "completed", "conclusion": "success"}

    monkeypatch.setattr(release, "request", request)
    with pytest.raises(ValueError, match="identity"):
        release.coordinate(*args())


@pytest.mark.parametrize("job_conclusion,step_conclusion,success", [
    ("success", "success", True), ("success", "skipped", False),
    ("failure", "failure", False), ("success", "failure", False),
])
def test_actual_pi_step_is_required(monkeypatch, job_conclusion, step_conclusion, success):
    job = {"name": "deploy (pi-a)", "conclusion": job_conclusion,
           "steps": [{"name": "Deploy via pi-deploy (guardrails, selftest, rollback)",
                      "conclusion": step_conclusion}]}
    monkeypatch.setattr(release, "pages", lambda *a: iter([job]))
    if success:
        release.check_pi("example/e2proxy", "token", "1", "2", [{"host": "pi-a"}])
    else:
        with pytest.raises(ValueError, match="partial"):
            release.check_pi("example/e2proxy", "token", "1", "2", [{"host": "pi-a"}])


def test_selftest_local_build_without_image_metadata(monkeypatch, tmp_path):
    monkeypatch.setattr(selftest, "BUILD_INFO", tmp_path / "missing-build-info.json")
    monkeypatch.setattr(selftest, "get", lambda path: (200, json.dumps({"internal_version": INTERNAL_VERSION})))
    selftest.check_version()
    monkeypatch.setattr(selftest, "get", lambda path: (200, json.dumps({"internal_version": "wrong"})))
    with pytest.raises(AssertionError):
        selftest.check_version()


def test_selftest_rejects_overridden_build_environment(monkeypatch, tmp_path):
    info = tmp_path / "build-info.json"
    info.write_text(json.dumps({"branch": "main", "sha": SHA}))
    monkeypatch.setattr(selftest, "BUILD_INFO", info)
    monkeypatch.setenv("E2PROXY_BUILD_SEQ", "b" * 40)
    with pytest.raises(AssertionError, match="SHA was overridden"):
        selftest.check_version()


def test_selftest_compares_api_against_baked_build(monkeypatch, tmp_path):
    from e2proxy import version

    info = tmp_path / "build-info.json"
    info.write_text(json.dumps({"branch": "main", "sha": SHA}))
    monkeypatch.setattr(selftest, "BUILD_INFO", info)
    monkeypatch.setenv("E2PROXY_BUILD_SEQ", SHA)
    monkeypatch.setattr(version, "BUILD_BRANCH", "main")
    monkeypatch.setattr(version, "BUILD_SEQ", SHA[:7])
    expected = f"{version.VERSION}+main.{SHA[:7]}"
    monkeypatch.setattr(selftest, "get", lambda path: (200, json.dumps({"internal_version": expected})))
    selftest.check_version()
    monkeypatch.setattr(selftest, "get", lambda path: (200, json.dumps({"internal_version": expected + "x"})))
    with pytest.raises(AssertionError, match="differs"):
        selftest.check_version()


def test_api_does_not_follow_redirect(monkeypatch):
    reached = []

    class Handler(http.server.BaseHTTPRequestHandler):
        def do_GET(self):
            reached.append(self.path)
            self.send_response(302)
            self.send_header("Location", "/leaked")
            self.end_headers()

        def log_message(self, *args):
            pass

    server = http.server.ThreadingHTTPServer(("127.0.0.1", 0), Handler)
    thread = threading.Thread(target=server.serve_forever)
    thread.start()
    try:
        monkeypatch.setattr(release, "API", f"http://127.0.0.1:{server.server_port}")
        with pytest.raises(ValueError, match="HTTP 302"):
            release.request("/start", "secret")
        assert reached == ["/start"]
    finally:
        server.shutdown()
        thread.join()
        server.server_close()
