"""Disposable project, registry and client homes. No remote inference or device access."""
import json
import os
import shlex
import subprocess
import sys
import unittest
from unittest.mock import patch

from test_learning import Lab
from test_trials import ROOT
from test_replay import response
import adoption
import isolated
import learning
import local_model
import native

SOURCE = """def solve(request, inputs):
    import io, csv
    rows = list(csv.reader(io.StringIO(next(iter(inputs.values())))))
    out = io.StringIO()
    writer = csv.writer(out, lineterminator=chr(10))
    writer.writerow(rows[0])
    writer.writerows(dict.fromkeys(map(tuple, rows[1:])))
    return out.getvalue()
"""
INPUT = 'sku,name\n001,"One, Inc"\n002,Two\n001,"One, Inc"\n'
RESULT = 'sku,name\n001,"One, Inc"\n002,Two\n'


@unittest.skipUnless(os.name == "posix", "requires POSIX directory handles")
class Native(Lab):
    def setUp(self):
        super().setUp()
        self.learn("start", capture=False)
        self.spec = dict(name="learned-csv", terms=["duplicate"], skill="CSV", source=SOURCE,
                         image="sha256:" + "a" * 64)
        self.rev = adoption.install(self.db, self.scope, self.spec, {})["activated"]
        self.input = self.folder / "source.csv"
        self.input.write_text(INPUT)
        self.output = self.folder / "reports/clean.csv"
        self.output.parent.mkdir()
        self.item = None
        self.db.commit()

    def call(self, op, **options):
        install = op in ("native-plan", "native-install")
        args = dict(input=[self.input.name] if install else [], output="reports/clean.csv" if install else None,
                    revision=self.rev,
                    candidate=None, item=self.item, mode=None)
        try:
            result = self.learn(op, **{**args, **options})
            self.db.commit()
            return result
        except Exception:
            self.db.rollback()
            raise

    def install(self, mode="manual"):
        self.call("policy", mode=mode)
        plan = self.call("native-plan", consent=False)
        result = self.call("native-install", candidate=plan["candidate"])
        self.item = result["installed"]
        for path in result["paths"]:
            self.assertEqual((self.folder / path).read_text(), plan["content"])
            self.assertNotIn(SOURCE, plan["content"])
        return [self.folder / path for path in result["paths"]]

    def test_reject_sandbox_missing_consent_and_changed_permissions(self):
        with self.assertRaises(ValueError):
            self.call("native-plan")
        self.call("policy", mode="manual")
        token = self.call("native-plan")["candidate"]
        for options in (dict(consent=False), dict(output="another.csv"), dict(input=["../outside.csv"]),
                        dict(revision=self.rev + 1), dict(project=str(self.root))):
            with self.assertRaises(ValueError):
                self.call("native-install", candidate=token, **options)
        self.call("policy", mode="automatic")
        with self.assertRaises(ValueError):
            self.call("native-install", candidate=token)
        self.assertFalse((self.folder / ".claude").exists())

    def test_removed_grant_cannot_be_replayed(self):
        self.call("policy", mode="automatic")
        token = self.call("native-plan")["candidate"]
        self.call("native-install", candidate=token)
        self.call("native-remove")
        with self.assertRaises(ValueError):
            self.call("native-install", candidate=token)
        self.assertEqual(self.call("native-list"), [])

    def test_second_client_conflict_rolls_back_first(self):
        self.call("policy", mode="manual")
        plan = self.call("native-plan")
        first, second = (self.folder / path for path in plan["paths"])
        second.parent.mkdir(parents=True)
        second.write_text("existing")
        with self.assertRaises(FileExistsError):
            self.call("native-install", candidate=plan["candidate"])
        self.assertFalse(first.exists())
        self.assertEqual(second.read_text(), "existing")
        self.assertEqual(self.call("native-list"), [])

    def test_manual_exact_approval_and_undo(self):
        paths = self.install()
        with patch.object(isolated, "transform", return_value=response(RESULT)):
            token = self.call("csv-preview")["candidate"]
            self.assertFalse(self.output.exists())
            for options in (dict(consent=False), dict(item="another"), dict(output="wrong.csv"), dict(candidate="other")):
                with self.assertRaises(ValueError):
                    self.call("csv-run", **{"candidate": token, **options})
            self.input.write_text(INPUT + "002,Two\n")
            with self.assertRaises(ValueError):
                self.call("csv-run", candidate=token)
            token = self.call("csv-preview")["candidate"]
            self.assertEqual(self.call("csv-run", candidate=token)["removed"], 2)
            self.assertEqual(self.output.read_text(), RESULT)
            self.call("csv-undo")
            self.assertFalse(self.output.exists())
            with self.assertRaises(ValueError):
                self.call("csv-run", candidate=token)
        self.call("native-remove")
        self.assertFalse(any(path.exists() for path in paths))
        self.assertTrue(self.input.exists())

    def test_automatic_conflicts_revocation_and_edits(self):
        paths = self.install("automatic")
        with patch.object(isolated, "transform", return_value=response(RESULT)):
            self.call("csv-run", consent=False)
            self.output.write_text("edited")
            with self.assertRaises(FileExistsError):
                self.call("csv-run", consent=False)
            with self.assertRaises(ValueError):
                self.call("csv-undo")
            paths[0].write_text("my instructions")
            self.call("revoke")
            self.call("policy", mode="automatic")
            with self.assertRaisesRegex(ValueError, "scope changed"):
                self.call("csv-run")
            self.assertTrue(self.call("native-remove")["preserved"])
        self.assertEqual(self.output.read_text(), "edited")
        self.assertEqual(paths[0].read_text(), "my instructions")
        self.assertFalse(paths[1].exists())

    def test_editor_replaces_file_during_undo(self):
        self.install("automatic")
        with patch.object(isolated, "transform", return_value=response(RESULT)):
            self.call("csv-run")
        read = native.files.snapshot
        replacement = self.folder / "new.csv"
        replacement.write_text("concurrent change")

        def replace(fd, name):
            result = read(fd, name)
            if replacement.exists():
                replacement.replace(self.output)
            return result

        with patch.object(native.files, "snapshot", side_effect=replace), self.assertRaises(ValueError):
            self.call("csv-undo")
        self.assertEqual(self.output.read_text(), "concurrent change")

    def test_worker_failure_malformed_output_and_revocation_mid_run(self):
        self.install("automatic")

        def revoke(*args):
            self.call("revoke")
            return response(RESULT)

        for effect in (ValueError("offline"), lambda *a: response("sku\n1"), revoke):
            with patch.object(isolated, "transform", side_effect=effect), self.assertRaises(ValueError):
                self.call("csv-run")
            self.assertFalse(self.output.exists())

    def test_replaced_directory_input_link_and_edited_launcher(self):
        paths = self.install("automatic")
        old = self.output.parent.rename(self.root / "old")
        self.output.parent.symlink_to(old)
        with self.assertRaises(OSError):
            self.call("csv-run")
        self.output.parent.unlink()
        old.rename(self.output.parent)
        original = self.input.rename(self.root / "external.csv")
        self.input.symlink_to(original)
        with self.assertRaises(OSError):
            self.call("csv-run")
        self.input.unlink()
        original.rename(self.input)
        paths[1].write_text("different")
        with self.assertRaisesRegex(ValueError, "Skill changed"):
            self.call("csv-run")

    def test_changed_version_and_stop_allow_cleanup_only(self):
        paths = self.install("automatic")
        self.call("remove")
        with self.assertRaises(ValueError):
            self.call("csv-run")
        self.call("stop")
        with self.assertRaises(ValueError):
            self.call("csv-run")
        self.call("native-remove")
        self.assertFalse(any(path.exists() for path in paths))

    def test_independent_validation_checks_values_order_and_formulas(self):
        for data in (RESULT.replace("001", "1"), RESULT.replace("Two", "=formula"), INPUT, '"invalid'):
            with self.assertRaises(ValueError):
                native.validate(INPUT, data)
        with self.assertRaises(ValueError):
            native.validate("a\n =1\n", "a\n =1\n")

    @unittest.skipUnless(os.environ.get("HARNESS_DOCKER_TEST"), "explicit local Docker integration")
    def test_worker_has_no_external_route(self):
        empty = self.root / "empty"
        empty.mkdir()
        # A disconnected container can have dormant tunnel interfaces. UDP connect performs
        # a route lookup without sending a datagram. Both documentation addresses must fail.
        probe = """
import errno, socket
for family, host in [(socket.AF_INET, "192.0.2.1"), (socket.AF_INET6, "2001:db8::1")]:
    try:
        with socket.socket(family, socket.SOCK_DGRAM) as sock:
            status = sock.connect_ex((host, 9))
    except OSError as exc:
        status = exc.errno
    print(errno.errorcode.get(status, status))
"""
        cmd = isolated.docker() + ["--config", str(empty), "run", *isolated.FLAGS, isolated.image(),
                                   "-I", "-B", "-S", "-c", probe]
        errors = subprocess.check_output(cmd, env=isolated.environment(), cwd=empty, timeout=isolated.TIMEOUT)
        ipv4, ipv6 = errors.splitlines()
        self.assertEqual(ipv4, b"ENETUNREACH")
        self.assertIn(ipv6, (b"ENETUNREACH", b"EAFNOSUPPORT"))

    @unittest.skipUnless(os.environ.get("HARNESS_DOCKER_TEST"), "explicit local Docker integration")
    def test_replay_to_approved_csv_cli(self):
        request = "Remove duplicate CSV records"
        for i in range(4):
            learning.add(self.db, self.scope, str(i), request, {"source.csv": INPUT.replace("002", f"01{i}")},
                         "bad", None, RESULT.replace("002", f"01{i}"))
        self.db.commit()
        analysis = dict(title=request, cause="Duplicates", cases=[1, 2], terms=["duplicate csv"],
                        procedure="Preserve order when removing duplicates.")
        answers = [response(json.dumps(analysis)), response(SOURCE)] + [response("bad")] * 3
        with patch.object(local_model, "engine", return_value=["offline"]), patch.object(
                local_model.Session, "ask", side_effect=answers):
            replayed = self.call("replay")
            self.rev = self.call("approve", candidate=replayed["candidate"])["activated"]
        paths = self.install()
        # Run the command carried by the actual client instructions. Only resolve the
        # trusted plugin path and interpreter, using the same environment as the test.
        args = shlex.split(paths[0].read_text().split(chr(96))[1])
        self.assertEqual(args[:7], ["python3", "-X", "utf8", "-B", "SCRIPT", "learn", "csv-preview"])
        args[0], args[4] = sys.executable, str(ROOT / "scripts/app.py")

        def invoke(op, *extra):
            command = [op if arg == "csv-preview" else arg for arg in args] + list(extra)
            return json.loads(subprocess.check_output(command, cwd=self.folder))

        preview = invoke("csv-preview")
        self.assertEqual(preview["result"], RESULT)
        self.assertFalse(self.output.exists())
        invoke("csv-run", "--candidate", preview["candidate"], "--consent")
        self.assertEqual(self.output.read_text(), RESULT)
        self.assertEqual(self.input.read_text(), INPUT)
        invoke("csv-undo", "--consent")
        self.assertFalse(self.output.exists())
        self.call("native-remove")
        self.install("automatic")
        args[-1] = self.item
        invoke("csv-run")
        self.assertEqual(self.output.read_text(), RESULT)
        invoke("csv-undo", "--consent")
        self.assertFalse(self.output.exists())

    @unittest.skipUnless(os.environ.get("HARNESS_CLIENT_TEST"), "explicit installed client integration")
    def test_real_client_discovery_across_restarts(self):
        home = self.root / "home"
        home.mkdir()
        env = dict(HOME=str(home), PATH=os.environ["PATH"], CODEX_HOME=str(home / ".codex"),
                   CLAUDE_CONFIG_DIR=str(home / ".claude"), ANTHROPIC_BASE_URL="http://127.0.0.1:1",
                   CLAUDE_CODE_DISABLE_NONESSENTIAL_TRAFFIC="1")

        def discover(expected):
            def client(*cmd, data=""):
                return subprocess.run(cmd, input=data, env=env, cwd=self.folder, text=True,
                                      capture_output=True, check=True, timeout=90).stdout
            control = dict(type="control_request", request_id="1", request=dict(subtype="initialize"))
            events = client("claude", "-p", "--input-format", "stream-json", "--output-format", "stream-json",
                            "--verbose", "--no-session-persistence", data=json.dumps(control) + "\n")
            init = next(json.loads(line)["response"]["response"] for line in events.splitlines()
                        if json.loads(line)["type"] == "control_response")
            self.assertEqual(self.item in [c["name"] for c in init["commands"] if c.get("source") == "project"],
                             expected)
            prompt = client("codex", "debug", "prompt-input")
            self.assertEqual(f"{self.item}/SKILL.md" in prompt, expected)

        self.install()
        discover(True)
        self.call("native-remove")
        discover(False)
