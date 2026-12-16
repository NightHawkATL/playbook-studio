import asyncio
import base64
import json
import os
import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import AsyncMock, patch

import httpx

_initial_data = tempfile.TemporaryDirectory(prefix="playbook-studio-tests-")
os.environ["PS_DATA_DIR"] = _initial_data.name

from fastapi import HTTPException

from app import linter, main


def tearDownModule():
    _initial_data.cleanup()


class WorkflowTests(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        self.directory = tempfile.TemporaryDirectory()
        main.DB_PATH = Path(self.directory.name) / "studio.db"
        main._init_db()

    def tearDown(self):
        self.directory.cleanup()

    def test_restart_preserves_playbooks_but_removes_credentials(self):
        main.save_settings({"onboarding_completed": True, "git_token": "test-token", "ansible_ssh_private_key": "test-key"})
        main.upsert_session(main.SessionIn(id="one", name="one.yml", path="one.yml", tags=["linux"]))

        main.restart_setup()

        self.assertEqual(main.list_sessions()[0]["tags"], ["linux"])
        self.assertFalse(main.get_settings()["onboarding_completed"])
        self.assertFalse(main.get_settings()["has_git_token"])
        self.assertFalse(main.get_settings()["has_ansible_ssh_private_key"])

    def test_recovery_excludes_urls_and_does_not_generate_keys(self):
        main.save_settings({"git_repo_url": "https://example.test/a/b.git", "git_token": "test-token"})
        data = main.recover_stored_tokens()
        self.assertEqual(data["git_token"], "test-token")
        self.assertEqual(data["private_key"], "")
        self.assertNotIn("git_repo_url", data)
        self.assertNotIn("semaphore_url", data)

    def test_notification_url_migration_and_provider_switch(self):
        with main._db() as conn:
            conn.execute("INSERT INTO kv (k, v) VALUES (?, ?)",
                         ("settings", json.dumps({"notify_type": "apprise", "notify_url": "test://secret"})))
        main._init_db()
        self.assertEqual(main._load_settings_raw()["notify_url"], "test://secret")
        self.assertEqual(main.get_settings()["notify_url"], "test://secret")
        with main._db() as conn:
            values = [row["v"] for row in conn.execute("SELECT v FROM kv")]
        self.assertTrue(all("test://secret" not in value for value in values))

        main.save_settings({"notify_type": "pushover", "notify_token": "app-token", "notify_user_key": "user-key"})
        settings = main._load_settings_raw()
        self.assertEqual(settings["notify_url"], "")
        self.assertEqual(settings["notify_token"], "app-token")
        self.assertEqual(settings["notify_user_key"], "user-key")
        main.save_settings({"notify_type": "ntfy"})
        self.assertEqual(main._load_settings_raw()["notify_token"], "")
        self.assertEqual(main._load_settings_raw()["notify_user_key"], "")

    async def test_settings_and_restart_http_routes(self):
        async with httpx.AsyncClient(transport=httpx.ASGITransport(app=main.app), base_url="http://test") as client:
            response = await client.post("/api/settings", json={"onboarding_completed": True, "notify_url": "test://secret", "notify_token": "private-token"})
            self.assertEqual(response.status_code, 200)
            settings = (await client.get("/api/settings")).json()
            self.assertTrue(settings["has_notify_url"])
            self.assertEqual(settings["notify_url"], "test://secret")
            self.assertNotIn("notify_token", settings)
            self.assertEqual((await client.post("/api/settings/restart")).status_code, 200)
            self.assertFalse((await client.get("/api/settings")).json()["onboarding_completed"])

    async def test_import_only_selected_playbooks_without_overwriting(self):
        main.save_settings({"git_repo_url": "https://example.test/a/b.git", "git_token": "test-token"})
        main.upsert_session(main.SessionIn(id="existing", name="old", path="existing.yml", yaml="old"))
        encoded = base64.b64encode(b"- hosts: servers\n  tasks: []\n").decode()

        class FakeClient:
            async def __aenter__(self):
                return self

            async def __aexit__(self, *args):
                pass

            async def get(self, url, **kwargs):
                class Response:
                    status_code = 200

                    def json(self):
                        return {"encoding": "base64", "size": 28, "content": encoded}

                return Response()

        with patch.object(main.httpx, "AsyncClient", return_value=FakeClient()):
            result = await main.import_playbooks(main.ImportPlaybooksIn(paths=["existing.yml", "playbooks/new.yml"]))
        self.assertEqual(result, {"imported": 1, "skipped": ["existing.yml"]})
        sessions = {s["path"]: s for s in main.list_sessions()}
        self.assertEqual(sessions["existing.yml"]["yaml"], "old")
        self.assertEqual(sessions["playbooks/new.yml"]["target"], "servers")
        self.assertTrue(sessions["playbooks/new.yml"]["git_pushed"])

    async def test_import_rejects_non_playbooks_without_writing(self):
        main.save_settings({"git_repo_url": "https://example.test/a/b.git", "git_token": "test-token"})
        encoded = base64.b64encode(b"foo: bar\n").decode()

        class FakeClient:
            async def __aenter__(self):
                return self

            async def __aexit__(self, *args):
                pass

            async def get(self, url, **kwargs):
                class Response:
                    status_code = 200

                    def json(self):
                        return {"encoding": "base64", "size": 9, "content": encoded}

                return Response()

        with patch.object(main.httpx, "AsyncClient", return_value=FakeClient()):
            with self.assertRaises(HTTPException):
                await main.import_playbooks(main.ImportPlaybooksIn(paths=["vars.yml"]))
        self.assertEqual(main.list_sessions(), [])

    async def test_disconnected_generation_cancels_provider_call(self):
        cancelled = asyncio.Event()

        async def call_ai(*args):
            try:
                await asyncio.sleep(10)
            finally:
                cancelled.set()

        class Disconnected:
            async def is_disconnected(self):
                return True

        with patch.object(main, "_call_ai", call_ai):
            with self.assertRaises(HTTPException) as error:
                await main.generate_playbook(main.AiGenerateIn(idea="test", target="all", path="test.yml"), Disconnected())
        self.assertEqual(error.exception.status_code, 499)
        self.assertTrue(cancelled.is_set())

    async def test_generation_requires_a_nonempty_yaml_response(self):
        class Connected:
            async def is_disconnected(self):
                return False

        body = main.AiGenerateIn(idea="test", target="all", path="test.yml")
        for reply in ['{}', '{"yaml": ""}', '{"yaml": null}', 'not json']:
            with self.subTest(reply=reply), patch.object(main, "_call_ai", AsyncMock(return_value=reply)):
                with self.assertRaises(HTTPException) as error:
                    await main.generate_playbook(body, Connected())
                self.assertEqual(error.exception.status_code, 502)
                detail = error.exception.detail
                self.assertIn("AI response", detail["message"] if isinstance(detail, dict) else detail)

        reply = json.dumps({"yaml": "- hosts: all\n  tasks: []\n", "summary": "Done"})
        with patch.object(main, "_call_ai", AsyncMock(return_value=reply)):
            result = await main.generate_playbook(body, Connected())
        self.assertEqual(result["yaml"], "- hosts: all\n  tasks: []\n")
        self.assertIn("lint", result)

        reply = '```json\n{"yaml": "- hosts: all\n  tasks: []\n", "summary": "Done"}\n```'
        with patch.object(main, "_call_ai", AsyncMock(return_value=reply)):
            result = await main.generate_playbook(body, Connected())
        self.assertEqual(result["yaml"], "- hosts: all\n  tasks: []\n")
        self.assertEqual(result["summary"], "Done")

    async def test_generation_reports_provider_timeout(self):
        class Connected:
            async def is_disconnected(self):
                return False

        with patch.object(main, "_call_ai", AsyncMock(side_effect=httpx.ReadTimeout("timeout"))):
            with self.assertRaises(HTTPException) as error:
                await main.generate_playbook(main.AiGenerateIn(idea="test", target="all", path="test.yml"), Connected())
        self.assertEqual(error.exception.status_code, 504)
        self.assertIn("timed out", error.exception.detail)

    async def test_generation_recovers_unescaped_yaml_quotes_without_changing_yaml(self):
        class Connected:
            async def is_disconnected(self):
                return False

        playbook = '---\n- name: Setup\n  hosts: all\n  vars:\n    apt_cache: ""\n  tasks:\n    - name: Example\n      failed_when: "\'error\' not in result.msg"\n'
        response = '```json\n{\n  "yaml": "' + playbook + '  ",\n  "prerequisites": "Review",\n  "summary": "Done"\n}\n```'
        with patch.object(main, "_call_ai", AsyncMock(return_value=response)):
            result = await main.generate_playbook(main.AiGenerateIn(idea="test", target="all", path="test.yml"), Connected())
        self.assertEqual(result["yaml"], playbook + "  ")
        self.assertEqual(result["prerequisites"], "Review")
        self.assertEqual(result["summary"], "Done")

        invalid_yaml = '---\n- hosts: all\n  vars:\n    apt_cache: ""\n  tasks:\n    - name: Notify\n      message: {{ inventory_hostname }}\n'
        response = '{"yaml": "' + invalid_yaml + '",\n"prerequisites": "Review",\n"summary": "Done"}'
        with patch.object(main, "_call_ai", AsyncMock(return_value=response)):
            result = await main.generate_playbook(main.AiGenerateIn(idea="test", target="all", path="test.yml"), Connected())
        self.assertEqual(result["yaml"], invalid_yaml)
        self.assertTrue(any(finding["rule"] == "yaml-syntax" for finding in result["lint"]))

    async def test_recovers_yaml_with_closing_quote_on_final_content_line(self):
        class Connected:
            async def is_disconnected(self):
                return False

        playbook = '---\n- hosts: all\n  vars:\n    url: "{{ NOTIFY_URL }}"\n---'
        response = '```json\n{\n  "yaml": "' + playbook + '",\n  "prerequisites": "Review",\n  "summary": "Done"\n}\n```'
        with patch.object(main, "_call_ai", AsyncMock(return_value=response)):
            result = await main.generate_playbook(main.AiGenerateIn(idea="test", target="all", path="test.yml"), Connected())
        self.assertEqual(result["yaml"], playbook)
        self.assertEqual(result["prerequisites"], "Review")

        response = '{"yaml": "' + playbook + '",\n"reply": "Revised"}'
        self.assertEqual(main._extract_playbook_response(response, "reply"), {"yaml": playbook, "reply": "Revised"})

    async def test_generation_rejects_ambiguous_malformed_responses(self):
        class Connected:
            async def is_disconnected(self):
                return False

        responses = [
            '{"yaml": "---\n  key: ""\n  value: \\\\n\n",\n"prerequisites": "Review",\n"summary": "Done"}',
            '{"yaml": "---\n  key: ""\n",\n"prerequisites": "Review",\n"summary": invalid}',
            '{"yaml": "---\n  key: ""\n",\n"prerequisites": "fake"\n",\n"prerequisites": "Review",\n"summary": "Done"}',
            '{"yaml": "---\n  key: ""\n  note: value",\n"prerequisites": "fake"\n  other: value",\n"prerequisites": "Review",\n"summary": "Done"}',
            '{"yaml": "---\n  key: ""\n  value: \\\\n",\n"prerequisites": "Review",\n"summary": "Done"}',
        ]
        for response in responses:
            with self.subTest(response=response), patch.object(main, "_call_ai", AsyncMock(return_value=response)):
                with self.assertRaises(HTTPException) as error:
                    await main.generate_playbook(main.AiGenerateIn(idea="test", target="all", path="test.yml"), Connected())
                self.assertEqual(error.exception.status_code, 502)
                self.assertEqual(error.exception.detail["ai_response"], response)

    async def test_generation_returns_json_error_and_response_for_inspection(self):
        response = '{"yaml": "private-model-output",\n"summary": }'
        with patch.object(main, "_call_ai", AsyncMock(return_value=response)):
            async with httpx.AsyncClient(transport=httpx.ASGITransport(app=main.app), base_url="http://test") as client:
                result = await client.post("/api/ai/generate-playbook", json={"idea": "test", "target": "all", "path": "test.yml"})
        self.assertEqual(result.status_code, 502)
        detail = result.json()["detail"]
        self.assertIn("Expecting value (line 2, column 12)", detail["message"])
        self.assertNotIn("private-model-output", detail["message"])
        self.assertEqual(detail["ai_response"], response)

    async def test_openai_request_uses_no_tools_and_reports_empty_or_truncated_output(self):
        responses = [
            {"choices": [{"message": {"content": "text"}, "finish_reason": "stop"}]},
            {"choices": [{"message": {"content": None, "tool_calls": []}, "finish_reason": "tool_calls"}]},
            {"choices": [{"message": {"content": "partial"}, "finish_reason": "length"}]},
        ]
        requests = []

        class FakeClient:
            def __init__(self, **kwargs):
                pass

            async def __aenter__(self):
                return self

            async def __aexit__(self, *args):
                pass

            async def post(self, url, **kwargs):
                requests.append(kwargs["json"])
                return httpx.Response(200, json=responses.pop(0))

        settings = {"ai_flavor": "OpenAI-Compatible", "ai_url": "http://example.test/api", "ai_model": "local", "ai_api_key": "test-key"}
        with patch.object(main.httpx, "AsyncClient", FakeClient):
            self.assertEqual(await main._call_ai(settings, "system", [{"role": "user", "content": "test"}]), "text")
            for expected in ("no text", "truncated"):
                with self.assertRaises(HTTPException) as error:
                    await main._call_ai(settings, "system", [{"role": "user", "content": "test"}])
                self.assertIn(expected, error.exception.detail)
        for request in requests:
            self.assertNotIn("tools", request)
            self.assertNotIn("tool_choice", request)

    async def test_lint_refinement_proposes_only_verified_resolved_rules(self):
        before = [
            {"level": "warn", "rule": "injected-facts", "message": "Deprecated fact"},
            {"level": "warn", "rule": "ansible-lint", "message": "Line 4: fqcn[action-core] Use FQCN"},
            {"level": "warn", "rule": "ansible-lint", "message": "Line 8: var-naming[pattern][/] Rename variable"},
        ]
        after = [{"level": "warn", "rule": "ansible-lint", "message": "Line 4: fqcn[action-core] Use FQCN"}]
        response = '{"yaml": "---\\n- hosts: all\\n  tasks: []\\n", "reply": "Fixed"}'
        call = AsyncMock(return_value=response)
        with patch.object(main, "lint_playbook_with_status", side_effect=[(before, True), (after, True)]), patch.object(main, "_call_ai", call):
            result = await main.refine_lint(main.LintIn(yaml="original"))
        self.assertEqual(result["resolved_rules"], ["ansible-lint:var-naming[pattern]", "custom:injected-facts"])
        self.assertTrue(result["rules_verified"])
        self.assertEqual(main.get_lint_lessons()["rules"], [])
        self.assertIn("Deprecated fact", call.call_args.args[2][0]["content"])
        self.assertIn("original", call.call_args.args[2][0]["content"])

        with patch.object(main, "lint_playbook_with_status", side_effect=[(before, True), (after, False)]), patch.object(main, "_call_ai", AsyncMock(return_value=response)):
            result = await main.refine_lint(main.LintIn(yaml="original"))
        self.assertEqual(result["resolved_rules"], [])
        self.assertFalse(result["rules_verified"])

    async def test_approved_lint_rules_persist_in_prompts_and_can_be_cleared(self):
        rules = ["custom:injected-facts", "ansible-lint:fqcn[action-core]"]
        async with httpx.AsyncClient(transport=httpx.ASGITransport(app=main.app), base_url="http://test") as client:
            response = await client.post("/api/ai/lint-lessons", json={"rules": rules})
            self.assertEqual(response.status_code, 200)
            self.assertEqual((await client.get("/api/ai/lint-lessons")).json()["rules"], sorted(rules))
            self.assertEqual((await client.post("/api/ai/lint-lessons", json={"rules": ["custom:private-content"]})).status_code, 400)
            with main._db() as conn:
                stored = conn.execute("SELECT v FROM kv WHERE k='lint_lessons'").fetchone()["v"]
            self.assertEqual(json.loads(stored), sorted(rules))

            class Connected:
                async def is_disconnected(self):
                    return False

            call = AsyncMock(return_value=json.dumps({"yaml": "- hosts: all\n  tasks: []\n"}))
            with patch.object(main, "_call_ai", call):
                await main.generate_playbook(main.AiGenerateIn(idea="test", target="all", path="test.yml"), Connected())
            self.assertIn("ansible-lint:fqcn[action-core]", call.call_args.args[1])
            self.assertIn("custom:injected-facts", call.call_args.args[1])
            self.assertIn("Use ansible_facts instead", call.call_args.args[1])
            self.assertEqual((await client.delete("/api/ai/lint-lessons")).json()["rules"], [])
            self.assertNotIn("custom:injected-facts", main._ai_guardrails(main._load_settings_raw()))

    def test_incomplete_lint_checks_do_not_report_success(self):
        playbook = "- hosts: all\n  tasks: []\n"
        with patch.object(linter.shutil, "which", return_value=None):
            findings, complete = linter.lint_playbook_with_status(playbook)
        self.assertFalse(complete)
        self.assertTrue(any(f["rule"] == "linter-unavailable" for f in findings))

        def result(args, **kwargs):
            return SimpleNamespace(returncode=2, stdout=f"{args[-1]}:4: fqcn[action-core] Use FQCN\n", stderr="")

        with patch.object(linter.shutil, "which", return_value="/usr/bin/ansible-lint"), patch.object(linter.subprocess, "run", side_effect=result):
            findings, complete = linter.lint_playbook_with_status(playbook)
        self.assertTrue(complete)
        self.assertIn("ansible-lint:fqcn[action-core]", main._lint_rule_ids(findings))

    def test_setup_restart_clears_remembered_lint_rules(self):
        main.save_lint_lessons(main.LintLessonsIn(rules=["custom:injected-facts"]))
        main.restart_setup()
        self.assertEqual(main.get_lint_lessons()["rules"], [])

    async def test_lint_refinement_accepts_unescaped_yaml_quotes(self):
        before = [{"level": "warn", "rule": "injected-facts", "message": "Deprecated fact"}]
        after = [{"level": "ok", "rule": "passed", "message": "Passed"}]
        yaml = '---\n- hosts: all\n  vars:\n    example: ""\n'
        response = '{"yaml": "' + yaml + '",\n"reply": "Fixed"}'
        with patch.object(main, "lint_playbook_with_status", side_effect=[(before, True), (after, True)]), patch.object(main, "_call_ai", AsyncMock(return_value=response)):
            result = await main.refine_lint(main.LintIn(yaml="original"))
        self.assertEqual(result["yaml"], yaml)
        self.assertEqual(result["resolved_rules"], ["custom:injected-facts"])


if __name__ == "__main__":
    unittest.main()
