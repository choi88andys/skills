import os
import unittest
from unittest.mock import patch

from test_learning import Lab
from test_replay import response
import adoption
import fixtures
import learning
import local_model


class Fixtures(Lab):
    def pair(self, adapter, value, device=None):
        for expected, status in ((value, "passed"), (value + "!", "failed")):
            result = fixtures.check(adapter, "before", value, expected, device)
            self.assertEqual(result["status"], status, result)
            self.assertFalse(result["live_service"])

    def test_document_and_mock_response(self):
        self.pair("document", "Hello\n")
        self.pair("api", '{"status":200,"body":"ok"}')
        self.assertEqual(fixtures.check("api", "", "{}", "{}")["status"], "failed")

    def test_read_back_mock_request_without_any_network(self):
        request = '{"method":"POST","path":"/orders","body":{"id":"0001"}}'
        with patch("socket.create_connection", side_effect=AssertionError):
            self.pair("api", request)
            for changed in (request.replace("0001", "1"), request.replace("POST", "PUT"),
                            request.replace("orders", "other"), request.replace('"id":', '"id":1,"id":')):
                self.assertEqual(fixtures.check("api", "", changed, request)["status"], "failed")
            for bad in (request.replace("/orders", "https://example.com"), request.replace("POST", "DELETE"),
                        request.replace('"body":', '"headers":{},"body":')):
                self.assertEqual(fixtures.check("api", "", bad, bad)["status"], "failed")

    def test_denied_device_or_missing_tool_is_not_a_pass(self):
        for adapter in ("ios", "android"):
            self.assertEqual(fixtures.check(adapter, "", "x", "x", "physical")["status"], "unsupported")
        with patch("fixtures.shutil.which", return_value=None):
            for adapter in ("code", "browser"):
                self.assertEqual(fixtures.check(adapter, "", "x", "x")["status"], "unsupported")

    def test_matching_reference_and_consent_required(self):
        self.learn("start", capture=False)
        spec = dict(name="learned-task", terms=["clean"], skill="clean", source="", procedure="Clean")
        rev = adoption.install(self.db, self.scope, spec, {})["activated"]
        learning.add(self.db, self.scope, "a", "clean", {"in.txt": "old"}, "bad", None, "new")
        args = dict(revision=rev, case=1, adapter="document", device=None)
        with self.assertRaises(ValueError):
            self.learn("validate", consent=False, **args)
        with patch.object(local_model.Session, "ask", return_value=response("new")):
            self.assertEqual(self.learn("validate", **args)["status"], "passed")
        self.assertTrue(self.db.execute("SELECT 1 FROM fixture_results").fetchone())
        self.learn("stop")
        self.assertFalse(self.db.execute("SELECT 1 FROM fixture_results").fetchone())

    @unittest.skipUnless(os.getenv("HARNESS_DOCKER_TEST"), "local build")
    def test_compile_without_executing(self):
        self.pair("code", "raise RuntimeError()\n")
        self.assertEqual(fixtures.check("code", "", "if:", "if:")["status"], "failed")

    @unittest.skipUnless(os.getenv("HARNESS_BROWSER_TEST"), "headless browser")
    def test_inert_browser(self):
        self.pair("browser", "<script>bad()</script>&한글")

    @unittest.skipUnless(os.getenv("HARNESS_SIM_TEST"), "explicit simulator")
    def test_ios(self):
        self.pair("ios", "<abc>&", os.environ["HARNESS_SIM_TEST"])

    @unittest.skipUnless(os.getenv("HARNESS_EMU_TEST"), "explicit emulator")
    def test_android(self):
        self.pair("android", "abcd", os.environ["HARNESS_EMU_TEST"])
