"""Budgeted, offline inference. A failed request consumes its reservation too."""
import json
import os
from pathlib import Path
import subprocess
import sys
import time

import learning
from runner import DAY

ROOT = Path(__file__).resolve().parent
MAX_SECONDS = 75
OUTPUT_LIMIT = 1024
MAX_PROMPT = 14000
RUN_CALLS = 24
WEEK_CALLS = 96
WEEK = 7 * DAY
SCHEMA = """
CREATE TABLE IF NOT EXISTS learning_usage(
    project TEXT, instant REAL, purpose TEXT, tokens INTEGER, elapsed_ms INTEGER);
CREATE INDEX IF NOT EXISTS learning_week ON learning_usage(project,instant);
"""


class Unavailable(ValueError):
    """No fallback to a remote endpoint on budget, model or timeout failures."""


def engine():
    """An explicitly configured local GGUF takes precedence over Apple's system model."""
    local = os.environ.get("HARNESS_LOCAL_GGUF")
    if local:
        model = Path(local)
        if not model.is_absolute() or model.suffix.lower() != ".gguf" or not model.is_file():
            raise Unavailable("Select an installed GGUF file by absolute path")
        return [sys.executable, "-I", "-B", str(ROOT / "gguf.py"), str(model)]
    if sys.platform == "darwin":
        return ["/usr/bin/swift", str(ROOT / "ondevice.swift")]
    raise Unavailable("Configure a local GGUF and llama-cpp-python for offline learning")


class Session:
    """Charge one local call under a short write lock, then release SQLite during generation."""

    def __init__(self, db, scope):
        self.db = db
        self.scope = scope
        cfg = learning.config(db, scope)
        if not cfg:
            raise Unavailable("Local learning is off for this project")
        self.epoch = cfg["epoch"]
        self.calls = 0

    def current(self):
        cfg = learning.config(self.db, self.scope)
        if not cfg or cfg["epoch"] != self.epoch:
            raise Unavailable("Enrollment changed. Discarding the previous run.")

    def ask(self, purpose, instructions, data, structured=False):
        """Return text and measured local cost. Never pass task data on the command line."""
        cmd = engine()
        prompt = json.dumps(data, ensure_ascii=False)
        if len(prompt) + len(instructions) > MAX_PROMPT:
            raise Unavailable("Task exceeds the local model input budget")
        db = self.db
        if not db.in_transaction:
            db.execute("BEGIN IMMEDIATE")
        self.current()
        now = time.time()
        db.execute("DELETE FROM learning_usage WHERE instant<?", (now - WEEK,))
        used, = db.execute("SELECT count(*) FROM learning_usage WHERE project=?", (self.scope,)).fetchone()
        if self.calls >= RUN_CALLS or used >= WEEK_CALLS:
            db.commit()
            raise Unavailable("Local inference budget exhausted")
        key = db.execute("INSERT INTO learning_usage(project,instant,purpose) VALUES(?,?,?)",
                         (self.scope, now, purpose)).lastrowid
        db.commit()
        self.calls += 1
        start = time.monotonic()
        try:
            body = json.dumps(dict(instructions=instructions, prompt=prompt, structured=structured, limit=OUTPUT_LIMIT))
            result = subprocess.run(cmd, cwd=ROOT, input=body.encode(), capture_output=True, timeout=MAX_SECONDS)
            if result.returncode:
                raise Unavailable(f"Local model did not return a result (exit {result.returncode})")
            answer = json.loads(result.stdout)
            text, tokens = learning.check(answer["text"]), int(answer["tokens"])
        except subprocess.TimeoutExpired as exc:
            raise Unavailable("Local generation timed out. Previous stages have been saved.") from exc
        except (OSError, KeyError, TypeError, json.JSONDecodeError) as exc:
            raise Unavailable("Local inference failed. Check the installed model and runtime.") from exc
        elapsed = int((time.monotonic() - start) * 1000)
        db.execute("UPDATE learning_usage SET tokens=?,elapsed_ms=? WHERE rowid=?", (tokens, elapsed, key))
        db.commit()
        self.current()
        return {"text": text, "tokens": tokens, "elapsed_ms": elapsed, "api_cost_usd": 0}
