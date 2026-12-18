"""Run a single transformation in a new, unprivileged, local container with no project mount."""
import json
import os
from pathlib import Path
import re
import secrets
import shutil
import subprocess
import tempfile
import time

import author
import learning

IMAGE = "python:3.12-slim"
TIMEOUT = 12
MAX_REPLY = 65536
FLAGS = ["--rm", "--interactive", "--pull=never", "--network=none", "--read-only", "--ipc=none",
         "--user=65534:65534", "--cap-drop=ALL", "--security-opt=no-new-privileges", "--pids-limit=16",
         "--memory=96m", "--memory-swap=96m", "--cpus=0.5", "--ulimit=cpu=3:4", "--ulimit=nofile=32:32",
         "--log-driver=none", "--entrypoint=python3"]
# This code runs only inside the disposable container. Neither model text nor user data enters argv.
WORKER = """
import json, os, sys, resource
resource.setrlimit(resource.RLIMIT_FSIZE, (0, 0))
channel = os.fdopen(os.dup(1), "w", encoding="utf-8")
os.dup2(os.open(os.devnull, os.O_WRONLY), 1)
os.dup2(1, 2)
job = json.load(sys.stdin)
namespace = {}
try:
    exec(compile(job["program"], "skill", "exec"), namespace)
    output = namespace["solve"](job["request"], job["inputs"])
    if not isinstance(output, str) or len(output) > job["limit"]:
        raise ValueError("Expected a bounded string")
    channel.write(json.dumps({"text":output}, ensure_ascii=False))
except BaseException as error:
    channel.write(json.dumps({"error":type(error).__name__}))
channel.close()
"""


def endpoint():
    """Refuse remote daemons even when the user's current Docker context is remote."""
    if os.name == "nt":
        return "npipe:////./pipe/docker_engine"
    for path in (Path("/var/run/docker.sock"), Path.home() / ".docker/run/docker.sock",
                 Path("/run/user") / str(os.getuid()) / "docker.sock"):
        if path.is_socket():
            return "unix://" + str(path)
    raise ValueError("Local Docker socket unavailable. No transformation ran.")


def docker():
    binary = shutil.which("docker")
    if not binary or not Path(binary).is_absolute():
        raise ValueError("Local Docker CLI unavailable. No transformation ran.")
    return [binary, "--host", endpoint()]


def environment():
    # An empty Docker config prevents automatic injection of client proxy credentials.
    return {k: os.environ[k] for k in ("PATH", "SystemRoot", "TMPDIR") if k in os.environ}


def image():
    """Pin the local image at the start of the comparison. Pulling is never implicit."""
    with tempfile.TemporaryDirectory() as blank:
        try:
            result = subprocess.run(docker() + ["--config", blank, "image", "inspect", IMAGE,
                                    "--format", "{{.Id}}"], env=environment(), cwd=blank,
                                    capture_output=True, timeout=TIMEOUT)
        except subprocess.TimeoutExpired as exc:
            raise ValueError("Local Docker did not answer") from exc
    identity = result.stdout.decode().strip()
    if result.returncode or not re.fullmatch(r"sha256:[0-9a-f]{64}", identity):
        raise ValueError(f"Require an existing local {IMAGE} image for Python replay")
    return identity


def transform(identity, source, request, inputs):
    """Return one bounded result. The judge and reference answer remain outside the container."""
    if not re.fullmatch(r"sha256:[0-9a-f]{64}", identity):
        raise ValueError("Missing immutable image identity")
    payload = json.dumps(dict(program=author.program(source), request=request, inputs=inputs,
                              limit=learning.MAX_CHARS)).encode()
    name = "skill-" + secrets.token_hex(16)
    start = time.monotonic()
    with tempfile.TemporaryDirectory() as blank:
        cli = docker() + ["--config", blank]
        command = cli + ["run", "--name", name, *FLAGS, identity, "-I", "-B", "-S", "-c", WORKER]
        try:
            run = subprocess.run(command, input=payload, cwd=blank, env=environment(), capture_output=True,
                                 timeout=TIMEOUT)
        except subprocess.TimeoutExpired as exc:
            subprocess.run(cli + ["kill", name], cwd=blank, env=environment(), capture_output=True, timeout=TIMEOUT)
            raise ValueError("Transformation timed out") from exc
    if run.returncode or len(run.stdout) > MAX_REPLY:
        raise ValueError("Isolated transformation failed or exceeded the output limit")
    result = json.loads(run.stdout)
    if not isinstance(result, dict):
        raise ValueError("Invalid isolated result")
    if "error" in result:
        raise ValueError("Isolated solve failed: " + str(result["error"])[:64])
    return dict(text=learning.check(result.get("text")), tokens=0, api_cost_usd=0,
                elapsed_ms=int((time.monotonic() - start) * 1000))
