"""Collect Pro Check's run directly from the trusted cloud and bind CI build metadata."""
import argparse
import hashlib
import http.client
import json
import os
from pathlib import Path
import re
from urllib.parse import urlsplit


def sha(path):
    h = hashlib.sha256()
    with path.open("rb") as stream:
        for chunk in iter(lambda: stream.read(1024 * 1024), b""):
            h.update(chunk)
    return h.hexdigest()


def fetch(origin, run_id, token):
    url = urlsplit(origin)
    if (not url.hostname or url.username or url.path not in ("", "/") or url.query or url.fragment
            or not re.fullmatch(r"run-[a-zA-Z0-9-]+", run_id) or not token):
        raise ValueError("invalid cloud or run")
    if url.scheme == "https":
        client = http.client.HTTPSConnection(url.hostname, url.port, timeout=20)
    elif url.scheme == "http" and url.hostname in {"127.0.0.1", "::1"}:
        client = http.client.HTTPConnection(url.hostname, url.port, timeout=20)
    else:
        raise ValueError("HTTPS required outside loopback")
    try:
        client.request("GET", "/api/v1/runs/" + run_id, headers={"Authorization": "Bearer " + token})
        response = client.getresponse()
        if response.status != 200:
            raise ValueError("cloud returned HTTP " + str(response.status))
        data = response.read(32 * 1024 * 1024 + 1)
        if len(data) > 32 * 1024 * 1024 or json.loads(data)["runId"] != run_id:
            raise ValueError("invalid run response")
        return data
    finally:
        client.close()


def collect(folder, cloud, run_id, token):
    # metadata.json comes from the protected build/deploy job, never from the candidate tree.
    spec = json.loads((folder / "metadata.json").read_bytes())
    for key in ("base", "head"):
        artifact = spec[key]
        if artifact["file"] != key + ".jar" or sha(folder / artifact["file"]) != artifact["sha256"]:
            raise ValueError("build metadata mismatch: " + key)
    data = fetch(cloud, run_id, token)
    run = json.loads(data)
    for key in ("repositoryId", "mrIid", "snapshotId", "baseSha", "headSha"):
        if run[key] != spec[key]:
            raise ValueError("cloud run mismatch: " + key)
    spec["run"] = {"file": "run.json", "sha256": hashlib.sha256(data).hexdigest()}
    with (folder / "run.json").open("xb") as output:
        output.write(data)
    manifest = folder / "manifest.json"
    with manifest.open("xb") as output:
        output.write(json.dumps(spec, sort_keys=True).encode())
    return sha(manifest)


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("folder", type=Path)
    args = parser.parse_args()
    print(collect(args.folder, os.environ["PC_CLOUD"], os.environ["PC_RUN_ID"], os.environ["PC_READ_TOKEN"]))
