#!/usr/bin/env python3
"""Verify a public multi-platform release index without downloading layers."""
import hashlib
import json
import os
import re
import sys
import urllib.error
import urllib.parse
import urllib.request

DIGEST = re.compile(r"sha256:[0-9a-f]{64}")
OWNER = re.compile(r"[a-z0-9][a-z0-9-]{0,38}")
SHA = re.compile(r"[0-9a-f]{40}")
INDEX_TYPES = {"application/vnd.oci.image.index.v1+json",
               "application/vnd.docker.distribution.manifest.list.v2+json"}
MANIFEST_TYPES = {"application/vnd.oci.image.manifest.v1+json",
                  "application/vnd.docker.distribution.manifest.v2+json"}
CONFIG_TYPES = {"application/vnd.oci.image.config.v1+json",
                "application/vnd.docker.container.image.v1+json"}
LIMIT = 4 * 1024 * 1024


class SafeRedirect(urllib.request.HTTPRedirectHandler):
    def redirect_request(self, req, fp, code, msg, headers, newurl):
        parsed = urllib.parse.urlsplit(newurl)
        if parsed.scheme != "https" or parsed.netloc != "pkg-containers.githubusercontent.com":
            raise ValueError("untrusted registry redirect")
        # A signed blob URL must never receive the registry bearer token.
        return urllib.request.Request(newurl, headers={"Accept": "application/octet-stream"})


def fetch(url, token=None):
    headers = {"Accept": ", ".join(sorted(INDEX_TYPES | MANIFEST_TYPES | CONFIG_TYPES))}
    if token:
        headers["Authorization"] = "Bearer " + token
    with urllib.request.build_opener(SafeRedirect()).open(
            urllib.request.Request(url, headers=headers), timeout=15) as response:
        data = response.read(LIMIT + 1)
    if len(data) > LIMIT:
        raise ValueError("registry metadata exceeds 4 MiB")
    return data


def checked_json(data, digest):
    if not DIGEST.fullmatch(digest) or "sha256:" + hashlib.sha256(data).hexdigest() != digest:
        raise ValueError("registry metadata digest mismatch")
    obj = json.loads(data)
    if not isinstance(obj, dict):
        raise ValueError("registry metadata is not an object")
    return obj


def verify(owner, digest, sha, branch="main"):
    if not OWNER.fullmatch(owner) or not DIGEST.fullmatch(digest) or not SHA.fullmatch(sha) or branch != "main":
        raise ValueError("invalid owner, image digest, full Git SHA or branch")
    repo = f"{owner}/e2proxy"
    query = urllib.parse.urlencode({"scope": f"repository:{repo}:pull"})
    token_obj = json.loads(fetch(f"https://ghcr.io/token?{query}"))
    token = token_obj.get("token")
    if not isinstance(token, str) or not token:
        raise ValueError("anonymous registry token missing")
    root = f"https://ghcr.io/v2/{repo}"
    index = checked_json(fetch(f"{root}/manifests/{digest}", token), digest)
    if index.get("mediaType") not in INDEX_TYPES or not isinstance(index.get("manifests"), list):
        raise ValueError("candidate is not a multi-platform image index")
    for arch in ("arm64", "amd64"):
        entries = [item for item in index["manifests"] if isinstance(item, dict)
                   and item.get("platform", {}).get("os") == "linux"
                   and item.get("platform", {}).get("architecture") == arch]
        if len(entries) != 1 or entries[0].get("mediaType") not in MANIFEST_TYPES:
            raise ValueError(f"missing or ambiguous linux/{arch} image manifest")
        manifest_digest = entries[0].get("digest", "")
        if not isinstance(manifest_digest, str) or not DIGEST.fullmatch(manifest_digest):
            raise ValueError("invalid image manifest digest")
        manifest = checked_json(fetch(f"{root}/manifests/{manifest_digest}", token), manifest_digest)
        descriptor = manifest.get("config", {})
        config_digest = descriptor.get("digest", "")
        if descriptor.get("mediaType") not in CONFIG_TYPES or not isinstance(config_digest, str) \
                or not DIGEST.fullmatch(config_digest):
            raise ValueError("invalid image config descriptor")
        config = checked_json(fetch(f"{root}/blobs/{config_digest}", token), config_digest)
        if config.get("os") != "linux" or config.get("architecture") != arch:
            raise ValueError(f"linux/{arch} config platform mismatch")
        settings = config.get("config", {})
        if (settings.get("Labels") or {}).get("org.opencontainers.image.revision") != sha:
            raise ValueError(f"linux/{arch} OCI revision mismatch")
        env = settings.get("Env")
        if not isinstance(env, list):
            raise ValueError(f"linux/{arch} build environment missing")
        for key, expected in (("E2PROXY_BUILD_SEQ", sha), ("E2PROXY_BUILD_BRANCH", branch)):
            values = [entry[len(key) + 1:] for entry in env if isinstance(entry, str) and entry.startswith(key + "=")]
            if values != [expected]:
                raise ValueError(f"linux/{arch} {key} mismatch")
    print(f"Verified {repo}@{digest} for linux/arm64 and linux/amd64, main {sha}")


def main():
    try:
        verify(os.environ["IMAGE_OWNER"].lower(), os.environ["IMAGE_DIGEST"],
               os.environ["EXPECTED_SHA"], os.environ.get("EXPECTED_BRANCH", "main"))
    except (ValueError, KeyError, TypeError, json.JSONDecodeError, urllib.error.URLError, OSError) as exc:
        print(f"::error::image verification failed: {exc}", file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())
