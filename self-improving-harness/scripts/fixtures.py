"""Opt-in checks of a learned artifact against an independent reference. No live targets."""
import hashlib
import html
import http.client
import io
import json
import os
from pathlib import Path
import re
import shutil
import subprocess
import tempfile
import time

import author
import isolated
import learning
import local_model
import replay

TIMEOUT = 25
CHROME = "/Applications/Google Chrome.app/Contents/MacOS/Google Chrome"
BUILD = "import sys; compile(sys.stdin.read(), 'candidate.py', 'exec')"
SCHEMA = """
CREATE TABLE IF NOT EXISTS fixture_results(
 project TEXT, instant REAL, revision INTEGER, case_id INTEGER, adapter TEXT,
 status TEXT, elapsed_ms INTEGER, digest TEXT);
"""


class Unsupported(ValueError):
    """A missing prerequisite cannot be counted as a successful comparison."""


def tool(name):
    path = shutil.which(name)
    if not path or not Path(path).is_absolute():
        raise Unsupported(f"{name} unavailable")
    return path


def command(root, argv, data=b"", extra=None):
    """No shell, inherited service credentials, project config or user-provided flags."""
    env = dict(isolated.environment(), HOME=str(root), GIT_CONFIG_NOSYSTEM="1", GIT_CONFIG_GLOBAL=os.devnull)
    env.update(extra or {})
    result = subprocess.run(argv, cwd=root, env=env, input=data, timeout=TIMEOUT, capture_output=True)
    if result.returncode:
        raise ValueError("Fixture process failed")
    return result.stdout


def document(root, original, value, expected, device):
    before, copy = root / "original.txt", root / "copy.txt"
    before.write_bytes(original)
    shutil.copyfile(before, copy)
    copy.write_bytes(value)
    return copy.read_bytes() == expected and before.read_bytes() == original


def code(root, original, value, expected, device):
    """Use a private repository. Never load a project's Git filters or execute its build scripts."""
    git = [tool("git"), "-c", "core.hooksPath=" + os.devnull]
    command(root, git + ["init", "-q", "--template=", "base"])
    try:
        command(root, git + ["-C", "base", "worktree", "add", "--orphan", "-b", "test/fixture", str(root / "edit")])
        image = isolated.image()
    except ValueError as exc:
        raise Unsupported("Require Git orphan worktrees and the local Docker image") from exc
    file = root / "edit/candidate.py"
    file.write_bytes(original)
    command(root, git + ["-C", "edit", "add", "--", "candidate.py"])
    file.write_bytes(value)
    command(root, git + ["-C", "edit", "diff", "--no-ext-diff", "--check"])
    command(root, isolated.docker() + ["--config", str(root), "run", *isolated.FLAGS,
                                      image, "-I", "-B", "-S", "-c", BUILD], file.read_bytes())
    return file.read_bytes() == expected


def browser(root, original, value, expected, device):
    """Only trusted markup reaches Chrome. Render the candidate as text in a fresh profile."""
    chrome = next((shutil.which(x) for x in ("chromium", "google-chrome", "chromium-browser", CHROME)
                   if shutil.which(x)), None)
    if not chrome or not Path(chrome).is_absolute():
        raise Unsupported("Local Chrome or Chromium unavailable")
    file = root / "fixture.html"
    prefix = """<!doctype html><meta charset=utf-8><meta http-equiv="Content-Security-Policy"
        content="default-src 'none'"><output id="artifact">"""
    file.write_text(prefix + html.escape(value.decode()) + "</output>", encoding="utf-8")
    dom = command(root, [chrome, "--headless", "--use-mock-keychain", "--no-first-run", "--no-default-browser-check",
                         "--disable-background-networking", "--disable-extensions", "--disable-sync",
                         "--host-resolver-rules=MAP * ~NOTFOUND", "--user-data-dir=" + str(root / "profile"),
                         "--dump-dom", file.as_uri()]).decode()
    matches = re.findall('<output id="artifact">(.*?)</output>', dom, re.S)
    return len(matches) == 1 and html.unescape(matches[0]).encode() == expected


def unique(pairs):
    """Ambiguous wire data must fail even when the last value matches the reference."""
    mapping = dict(pairs)
    if len(mapping) != len(pairs):
        raise ValueError("Duplicate JSON key")
    return mapping


class MockConnection(http.client.HTTPConnection):
    """Use the standard request encoder with an in-memory destination and no socket."""

    def __init__(self):
        super().__init__("fixture.invalid")
        self.wire = io.BytesIO()

    def connect(self):
        raise ValueError("Fixture connections are offline")

    def send(self, data):
        self.wire.write(data)

    def receive(self):
        self.wire.seek(0)
        method, path, _ = self.wire.readline().decode("ascii").split()
        headers = http.client.parse_headers(self.wire)
        body = self.wire.read()
        if len(body) != int(headers["Content-Length"]) or headers["Content-Type"] != "application/json":
            raise ValueError("Invalid fixture framing")
        return dict(method=method, path=path, body=json.loads(body, object_pairs_hook=unique))


def api(root, original, value, expected, device):
    """Compare a mock response or the request received by an in-memory HTTP endpoint."""
    actual = json.loads(value, object_pairs_hook=unique)
    reference = json.loads(expected, object_pairs_hook=unique)
    if not isinstance(actual, dict):
        return False
    if set(actual) == {"method", "path", "body"}:
        if (actual["method"] not in ("POST", "PUT", "PATCH") or not isinstance(actual["path"], str)
                or not re.fullmatch(r"/[a-zA-Z0-9_/-]+", actual["path"]) or "//" in actual["path"]):
            return False
        receiver = MockConnection()
        receiver.request(actual["method"], actual["path"], body=json.dumps(actual["body"], allow_nan=False).encode(),
                         headers={"Content-Type": "application/json"})
        actual = receiver.receive()
    elif set(actual) != {"status", "body"} or type(actual["status"]) is not int or not 100 <= actual["status"] <= 599:
        return False
    return json.dumps(actual, sort_keys=True, allow_nan=False) == json.dumps(reference, sort_keys=True, allow_nan=False)


def ios(root, original, value, expected, device):
    """Exercise the simulator's XML parser without installing an app or touching its UI."""
    if not re.fullmatch(r"[0-9A-Fa-f]{8}(?:-[0-9A-Fa-f]{4}){3}-[0-9A-Fa-f]{12}", device or ""):
        raise Unsupported("Select a booted iOS simulator UUID")
    cli = [tool("xcrun"), "simctl"]
    env = {"HOME": str(Path.home())}
    devices = json.loads(command(root, cli + ["list", "devices", "booted", "-j"], extra=env))["devices"]
    if not any(d["udid"] == device for runtime, group in devices.items() if ".iOS-" in runtime for d in group):
        raise Unsupported("Selected iOS simulator is unavailable")
    xml = b"<fixture>" + html.escape(value.decode()).encode() + b"</fixture>"
    data = command(root, cli + ["spawn", device, "xmllint", "--nonet", "--xpath", "string(/fixture)", "-"], xml, env)
    return data.removesuffix(b"\n") == expected


def android(root, original, value, expected, device):
    """Only a local emulator can receive a fixture. Digest the bytes without persisting them."""
    if not re.fullmatch(r"emulator-[0-9]{4,5}", device or ""):
        raise Unsupported("Select a local Android emulator serial")
    cli = [tool("adb"), "-H", "127.0.0.1", "-s", device, "shell", "-T"]
    try:
        emulated = command(root, cli + ["getprop", "ro.kernel.qemu"]).strip()
    except ValueError as exc:
        raise Unsupported("Selected Android emulator unavailable") from exc
    if emulated != b"1":
        raise Unsupported("Emulator identity unconfirmed")
    return command(root, cli + ["sha256sum"], value).split()[0] == hashlib.sha256(expected).hexdigest().encode()


CHECKS = {"document": document, "code": code, "browser": browser, "api": api, "ios": ios, "android": android}
EVIDENCE = {"document": "temporary-copy", "code": "git-worktree-docker-compile", "browser": "headless-dom",
            "api": "mock-json", "ios": "simulator-xml", "android": "emulator-sha256"}


def check(kind, original, value, expected, device=None):
    """Expose a classification, never the fixture or a process error containing private data."""
    result = dict(adapter=kind, evidence=EVIDENCE[kind], live_service=False)
    try:
        with tempfile.TemporaryDirectory() as tmp:
            ok = CHECKS[kind](Path(tmp).resolve(), original.encode(), value.encode(), expected.encode(), device)
        return dict(result, status="passed" if ok else "failed")
    except Unsupported as exc:
        return dict(result, status="unsupported", reason=str(exc))
    except (OSError, ValueError, subprocess.TimeoutExpired, RecursionError):
        return dict(result, status="failed", reason="Fixture failed or timed out")


def validate(db, scope, args, unpack):
    """Validate the selected approved revision on one matching, independently referenced example."""
    if not args.consent or args.adapter not in CHECKS:
        raise ValueError("Select a fixture and consent to the temporary run")
    row = db.execute("""SELECT * FROM pilot_versions WHERE project=? AND id=? AND state='active'
                        AND task GLOB 'learned-*'""", (scope, args.revision)).fetchone()
    case = next((c for c in learning.cases(db, scope) if c["id"] == args.case), None)
    if not row or not case or case["expected"] is None or len(case["inputs"]) != 1:
        raise ValueError("Select an active learned revision and a referenced one-input case")
    spec = unpack(row)
    if not author.route(spec["terms"], case["request"]):
        raise ValueError("Case does not match this Skill")
    db.commit()
    session = local_model.Session(db, scope)
    start = time.monotonic()
    output = replay.execute_task(session, case, spec)
    session.current()
    result = check(args.adapter, next(iter(case["inputs"].values())), output["text"], case["expected"], args.device)
    db.execute("BEGIN IMMEDIATE")
    session.current()
    if not db.execute("SELECT 1 FROM pilot_versions WHERE project=? AND id=? AND state='active' AND plan=?",
                      (scope, args.revision, row["plan"])).fetchone():
        raise ValueError("Revision changed during validation")
    elapsed = int((time.monotonic() - start) * 1000)
    db.execute("INSERT INTO fixture_results VALUES(?,?,?,?,?,?,?,?)",
               (scope, time.time(), args.revision, args.case, args.adapter, result["status"], elapsed, learning.digest(spec)))
    return dict(result, case=args.case, revision=args.revision, elapsed_ms=elapsed)
