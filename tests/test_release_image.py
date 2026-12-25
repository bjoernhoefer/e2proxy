"""Verify promoted OCI indexes and both image configurations without layers."""
import hashlib
import json
import pathlib
import sys

import pytest

ROOT = pathlib.Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "deploy"))
import verify_release_image as verifier  # noqa: E402

SHA = "a" * 40


def registry(arm_sha=SHA, amd_sha=SHA, arm_branch="main", omit=None, config_change=None):
    objects = {}

    def store(obj):
        body = json.dumps(obj, separators=(",", ":")).encode()
        digest = "sha256:" + hashlib.sha256(body).hexdigest()
        objects[digest] = body
        return digest

    entries = []
    for arch, sha, branch in (("arm64", arm_sha, arm_branch), ("amd64", amd_sha, "main")):
        if arch == omit:
            continue
        config_obj = {"os": "linux", "architecture": arch, "config": {
            "Labels": {"org.opencontainers.image.revision": sha},
            "Env": [f"E2PROXY_BUILD_SEQ={sha}", f"E2PROXY_BUILD_BRANCH={branch}"]}}
        if arch == "arm64" and config_change:
            config_change(config_obj)
        config = store(config_obj)
        manifest = store({"config": {"mediaType": "application/vnd.oci.image.config.v1+json",
                                     "digest": config}})
        entries.append({"mediaType": "application/vnd.oci.image.manifest.v1+json", "digest": manifest,
                        "platform": {"os": "linux", "architecture": arch}})
    digest = store({"mediaType": "application/vnd.oci.image.index.v1+json", "manifests": entries})

    def fetch(url, token=None):
        if "/token?" in url:
            return b'{"token":"public"}'
        return objects[url.rsplit("/", 1)[-1]]

    return digest, fetch


def test_valid_index_and_both_build_configs(monkeypatch):
    digest, fetch = registry()
    monkeypatch.setattr(verifier, "fetch", fetch)
    verifier.verify("example", digest, SHA)


@pytest.mark.parametrize("changes", [
    {"arm_sha": "b" * 40}, {"amd_sha": "b" * 40},
    {"arm_branch": "local"}, {"omit": "arm64"}, {"omit": "amd64"},
])
def test_invalid_platform_or_identity_fails(monkeypatch, changes):
    digest, fetch = registry(**changes)
    monkeypatch.setattr(verifier, "fetch", fetch)
    with pytest.raises(ValueError):
        verifier.verify("example", digest, SHA)


def test_rejects_bad_digest_and_non_main_before_registry_access(monkeypatch):
    monkeypatch.setattr(verifier, "fetch", lambda *args: pytest.fail("unexpected registry request"))
    with pytest.raises(ValueError):
        verifier.verify("example", "sha256:abc", SHA)
    with pytest.raises(ValueError):
        verifier.verify("example", "sha256:" + "a" * 64, SHA, "dev")


def test_metadata_bytes_must_match_digest(monkeypatch):
    digest, fetch = registry()
    monkeypatch.setattr(verifier, "fetch", lambda url, token=None:
                        fetch(url, token) if "/token?" in url else b'{}')
    with pytest.raises(ValueError, match="digest mismatch"):
        verifier.verify("example", digest, SHA)


@pytest.mark.parametrize("change", [
    lambda config: config["config"]["Labels"].update({"org.opencontainers.image.revision": "b" * 40}),
    lambda config: config["config"]["Env"].__setitem__(0, "E2PROXY_BUILD_SEQ=" + "b" * 40),
    lambda config: config["config"]["Env"].append("E2PROXY_BUILD_SEQ=" + SHA),
    lambda config: config["config"]["Env"].__setitem__(1, "E2PROXY_BUILD_BRANCH=dev"),
])
def test_each_build_identity_field_is_independently_required(monkeypatch, change):
    digest, fetch = registry(config_change=change)
    monkeypatch.setattr(verifier, "fetch", fetch)
    with pytest.raises(ValueError):
        verifier.verify("example", digest, SHA)
