import asyncio
import base64
import json
import os
import shlex
import tempfile
import threading
import unittest
from concurrent.futures import ThreadPoolExecutor
from contextlib import asynccontextmanager
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import AsyncMock, patch

import httpx

_initial_data = tempfile.TemporaryDirectory(prefix="playbook-studio-tests-")
os.environ["PS_DATA_DIR"] = _initial_data.name
os.environ["PS_ADMIN_PASSWORD"] = "test-password-for-workflows"
os.environ["PS_ADMIN_USERNAME"] = "admin"

from fastapi import HTTPException

from app import linter, main, truenas


class FakeSemaphore:
    def __init__(self):
        self.yaml = "- hosts: all\n  tasks: []\n"
        self.resources = {
            "keys": [{"id": 10, "name": "Gitea PAT", "type": "login_password"},
                     {"id": 11, "name": "Playbook Studio Default SSH", "type": "ssh"}],
            "repositories": [{"id": 20, "name": "repo", "git_url": "https://git.test/owner/repo.git",
                              "git_branch": "old", "ssh_key_id": 10, "project_id": 1}],
            "inventory": [{"id": 30, "name": "Production", "type": "static", "inventory": "[all]\nhost",
                           "ssh_key_id": 11, "project_id": 1}],
            "environment": [{"id": 40, "name": "Playbook Studio: playbooks/demo.yml", "project_id": 1,
                             "json": '{"existing": "keep"}', "env": '{"OLD": "keep"}',
                             "secrets": [{"id": 44, "name": "NOTIFY_TOKEN", "type": "var"}]}],
            "templates": [{"id": 50, "name": "Playbook Studio: playbooks/demo.yml", "project_id": 1,
                           "repository_id": 20, "inventory_id": 30, "environment_id": 60,
                           "environment_ids": [60], "playbook": "old.yml", "autorun": True}],
        }
        self.writes = []
        self.fail_kind = None

    def __call__(self, request):
        path = request.url.path
        if path == "/api/v1/repos/owner/repo/contents/playbooks/demo.yml":
            return httpx.Response(200, json={"content": base64.b64encode(self.yaml.encode()).decode()})
        if path == "/api/v1/user":
            return httpx.Response(200, json={"login": "owner"})
        if path == "/api/projects":
            return httpx.Response(200, json=[{"id": 1, "name": "Homelab Automation"}])
        prefix = "/api/project/1/"
        if not path.startswith(prefix):
            return httpx.Response(404)
        parts = path.removeprefix(prefix).split("/")
        kind = parts[0]
        if kind not in self.resources:
            return httpx.Response(404)
        if request.method == "GET":
            if len(parts) == 1:
                return httpx.Response(200, json=self.resources[kind])
            item = next((i for i in self.resources[kind] if i["id"] == int(parts[1])), None)
            return httpx.Response(200, json=item) if item else httpx.Response(404)
        payload = json.loads(request.content)
        self.writes.append((request.method, kind, payload))
        if self.fail_kind == kind:
            return httpx.Response(500)
        if request.method == "POST":
            payload["id"] = max([i["id"] for i in self.resources[kind]] or [100]) + 1
            self.resources[kind].append(payload)
            return httpx.Response(201, json=payload)
        item = next(i for i in self.resources[kind] if i["id"] == int(parts[1]))
        item.update(payload)
        return httpx.Response(204)


def tearDownModule():
    _initial_data.cleanup()


class WorkflowTests(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        self.directory = tempfile.TemporaryDirectory()
        main.DB_PATH = Path(self.directory.name) / "studio.db"
        os.environ["PS_ADMIN_PASSWORD"] = "test-password-for-workflows"
        main._init_db()

    def tearDown(self):
        self.directory.cleanup()

    async def login_client(self, client):
        response = await client.post("/api/auth/login", json={"username": "admin", "password": "test-password-for-workflows"})
        self.assertEqual(response.status_code, 200)

    async def test_semaphore_health_requires_expected_ping_response(self):
        requests = []
        client = httpx.AsyncClient

        def responder(request):
            requests.append(request.url.path)
            return httpx.Response(200, text="unrelated web page")

        with patch.object(main.httpx, "AsyncClient", side_effect=lambda **kw: client(
                transport=httpx.MockTransport(responder), **kw)):
            result = await main._probe_semaphore("http://host:3000")
        self.assertEqual(result["status"], "down")
        self.assertEqual(requests, ["/api/ping"])
        with patch.object(main.httpx, "AsyncClient", side_effect=lambda **kw: client(
                transport=httpx.MockTransport(lambda req: httpx.Response(200, text="pong")), **kw)):
            result = await main._probe_semaphore("http://host:3000")
        self.assertEqual(result["status"], "ok")
        main.save_settings({"semaphore_host": "host"})
        with patch.object(main, "_probe_semaphore", new_callable=AsyncMock) as probe:
            health = await main.services_health()
        self.assertEqual(health["semaphore"]["status"], "unconfigured")
        probe.assert_not_awaited()
        invalid = await main._probe_semaphore("http://[invalid")
        self.assertEqual(invalid["status"], "down")

    async def test_truenas_deploy_uses_apps_api_and_existing_storage(self):
        requests = []
        class FakeClient:
            async def call(self, method, *args, **kwargs):
                requests.append((method, args))
                if method == "app.query":
                    return []
                if method == "filesystem.stat":
                    return {"type": "DIRECTORY"}
                if method == "filesystem.listdir":
                    return []
                if method == "app.create":
                    return {"name": args[0]["app_name"], "state": "RUNNING"}
                self.fail(f"Unexpected method {method}")

        @asynccontextmanager
        async def fake_client(url, username, key):
            self.assertEqual((url, username, key), ("https://nas.test", "api-user", "secret-key"))
            yield FakeClient()

        health = AsyncMock()
        health.__aenter__.return_value.get.return_value = SimpleNamespace(status_code=200)
        with patch.object(main, "truenas_client", fake_client), \
             patch.object(main.httpx, "AsyncClient", return_value=health):
            for app in ("gitea", "semaphore"):
                requests.clear()
                result = await main._execute_stack_deploy(main.DeployStackIn(
                    app=app, method="truenas", host="nas.test", web_port=3001,
                    storage_path=f"/mnt/pool/{app}", truenas_url="https://nas.test",
                    truenas_user="api-user", truenas_key="secret-key",
                    app_admin_password="example-password",
                ))
                self.assertTrue(result["success"], result["logs"])
                self.assertFalse(result["auto_configured"])
                create = next(args[0] for method, args in requests if method == "app.create")
                if app == "gitea":
                    self.assertEqual(create["train"], "community")
                    self.assertEqual(create["catalog_app"], "gitea")
                    storage = create["values"]["storage"]
                    self.assertEqual(storage["postgres_data"]["host_path_config"]["path"], "/mnt/pool/gitea/postgres")
                    self.assertEqual(len([1 for method, _ in requests if method == "filesystem.stat"]), 3)
                else:
                    self.assertTrue(create["custom_app"])
                    service = create["custom_compose_config"]["services"]["semaphore"]
                    mount = service["volumes"][0]
                    self.assertEqual(mount["source"], "/mnt/pool/semaphore")
                    self.assertEqual(mount["target"], "/var/lib/semaphore")
                    self.assertEqual(service["environment"]["SEMAPHORE_DB_PATH"], mount["target"])
                    self.assertNotIn("SEMAPHORE_DB_HOST", service["environment"])
                self.assertNotIn("secret-key", json.dumps(result))
                self.assertTrue(main.get_settings()[f"has_truenas_{app}_key"])
            self.assertEqual(main._truenas_credentials("gitea", "https://nas.test", "api-user", None)[2], "secret-key")
            with self.assertRaises(HTTPException):
                main._truenas_credentials("gitea", "https://other.test", "api-user", None)
            update = await main._run_service_update(main.UpdateServiceIn(app="gitea"))
            self.assertFalse(update["success"])
            self.assertIn("TrueNAS Apps", update["logs"][0])

    async def test_truenas_semaphore_uses_standard_base64_encryption_key(self):
        created = []
        class FakeClient:
            async def call(self, method, *args, **kwargs):
                if method in ("app.query", "filesystem.listdir"):
                    return []
                if method == "filesystem.stat":
                    return {"type": "DIRECTORY"}
                if method == "app.create":
                    created.append(args[0])
                    return {"name": args[0]["app_name"], "state": "RUNNING"}
                raise AssertionError(method)

        @asynccontextmanager
        async def fake_client(*args):
            yield FakeClient()

        health = AsyncMock()
        health.__aenter__.return_value.get.return_value = SimpleNamespace(status_code=200)
        with patch.object(main, "truenas_client", fake_client), \
             patch.object(main.httpx, "AsyncClient", return_value=health), \
             patch.object(main.secrets, "token_bytes", side_effect=lambda n: b"\xfb" * n):
            result = await main._execute_stack_deploy(main.DeployStackIn(
                app="semaphore", method="truenas", host="nas", storage_path="/mnt/pool/sem",
                truenas_url="https://nas.test", truenas_user="admin", truenas_key="key",
                app_admin_password="password"))
        self.assertTrue(result["success"], result["logs"])
        key = created[0]["custom_compose_config"]["services"]["semaphore"]["environment"]["SEMAPHORE_ACCESS_KEY_ENCRYPTION"]
        self.assertEqual(base64.b64decode(key, validate=True), b"\xfb" * 32)

    async def test_truenas_gitea_auto_creates_only_missing_directories(self):
        requests = []
        parent = "/mnt/pool/gitea"
        class FakeClient:
            async def call(self, method, *args, **kwargs):
                requests.append((method, args))
                if method == "app.query":
                    return []
                if method == "filesystem.stat":
                    return {"type": "DIRECTORY", "realpath": args[0]}
                if method == "filesystem.listdir":
                    return [{"name": "config", "type": "DIRECTORY"}, {"name": "unrelated", "type": "FILE"}] if args[0] == parent else []
                if method == "filesystem.mkdir":
                    path = args[0]["path"]
                    return {"type": "DIRECTORY", "path": path, "realpath": path}
                if method == "app.create":
                    return {"name": args[0]["app_name"], "state": "RUNNING"}
                raise AssertionError(method)

        @asynccontextmanager
        async def fake_client(*args):
            yield FakeClient()

        health = AsyncMock()
        health.__aenter__.return_value.get.return_value = SimpleNamespace(status_code=200)
        with patch.object(main, "truenas_client", fake_client), \
             patch.object(main.httpx, "AsyncClient", return_value=health):
            result = await main._execute_stack_deploy(main.DeployStackIn(
                app="gitea", method="truenas", host="nas", storage_path=parent,
                truenas_url="https://nas.test", truenas_user="admin", truenas_key="key",
                auto_configure=True))
        self.assertTrue(result["success"], result["logs"])
        self.assertEqual([args[0]["path"] for method, args in requests if method == "filesystem.mkdir"],
                         [f"{parent}/data", f"{parent}/postgres"])
        self.assertIn("writable", " ".join(result["logs"]))

    async def test_truenas_gitea_auto_refuses_unsafe_storage_before_creating_directories(self):
        parent = "/mnt/pool/gitea"
        for scenario in ("nonempty", "symlink", "parent-symlink"):
            requests = []
            class FakeClient:
                async def call(self, method, *args, **kwargs):
                    requests.append(method)
                    if method == "app.query":
                        return []
                    if method == "filesystem.stat":
                        resolved = "/mnt/elsewhere" if scenario == "parent-symlink" else args[0]
                        return {"type": "DIRECTORY", "realpath": resolved}
                    if method == "filesystem.listdir":
                        if args[0] == parent:
                            return [{"name": "config", "type": "SYMLINK" if scenario == "symlink" else "DIRECTORY"}]
                        return [{"name": "important"}]
                    raise AssertionError(method)

            @asynccontextmanager
            async def fake_client(*args):
                yield FakeClient()

            with self.subTest(scenario=scenario), patch.object(main, "truenas_client", fake_client):
                result = await main._execute_stack_deploy(main.DeployStackIn(
                    app="gitea", method="truenas", host="nas", storage_path=parent,
                    truenas_url="https://nas.test", truenas_user="admin", truenas_key="key",
                    auto_configure=True))
                self.assertFalse(result["success"])
                self.assertNotIn("filesystem.mkdir", requests)
                self.assertNotIn("app.create", requests)

    async def test_truenas_gitea_directory_creation_failure_stops_deployment(self):
        requests = []
        class FakeClient:
            async def call(self, method, *args, **kwargs):
                requests.append(method)
                if method in ("app.query", "filesystem.listdir"):
                    return []
                if method == "filesystem.stat":
                    return {"type": "DIRECTORY", "realpath": args[0]}
                if method == "filesystem.mkdir":
                    raise truenas.TrueNASMethodError(method, "Permission denied", -32001)
                raise AssertionError(method)

        @asynccontextmanager
        async def fake_client(*args):
            yield FakeClient()

        with patch.object(main, "truenas_client", fake_client):
            result = await main._execute_stack_deploy(main.DeployStackIn(
                app="gitea", method="truenas", host="nas", storage_path="/mnt/pool/gitea",
                truenas_url="https://nas.test", truenas_user="admin", truenas_key="key",
                auto_configure=True))
        self.assertFalse(result["success"])
        self.assertIn("Permission denied", " ".join(result["logs"]))
        self.assertNotIn("app.create", requests)

    async def test_truenas_deploy_refuses_existing_apps_and_nonempty_storage(self):
        calls = []
        class FakeClient:
            async def call(self, method, *args, **kwargs):
                calls.append(method)
                if method == "app.query":
                    return []
                if method == "filesystem.stat":
                    return {"type": "DIRECTORY"}
                if method == "filesystem.listdir":
                    return [{"name": "important"}]
                raise AssertionError(method)

        @asynccontextmanager
        async def fake_client(*args):
            yield FakeClient()

        with patch.object(main, "truenas_client", fake_client):
            result = await main._execute_stack_deploy(main.DeployStackIn(
                app="gitea", method="truenas", host="nas", storage_path="/mnt/pool/gitea",
                truenas_url="https://nas.test", truenas_user="admin", truenas_key="key"))
        self.assertFalse(result["success"])
        self.assertIn("not empty", " ".join(result["logs"]))
        self.assertNotIn("app.create", calls)

    async def test_truenas_deployment_reports_unreachable_app_without_recreating_it(self):
        class FakeClient:
            async def call(self, method, *args, **kwargs):
                if method in ("app.query", "filesystem.listdir"):
                    return []
                if method == "filesystem.stat":
                    return {"type": "DIRECTORY"}
                if method == "app.create":
                    return {"name": args[0]["app_name"], "state": "RUNNING"}
                raise AssertionError(method)

        @asynccontextmanager
        async def fake_client(*args):
            yield FakeClient()

        health = AsyncMock()
        health.__aenter__.return_value.get.return_value = SimpleNamespace(status_code=503)
        with patch.object(main, "truenas_client", fake_client), \
             patch.object(main.httpx, "AsyncClient", return_value=health), \
             patch.object(main.asyncio, "sleep", new_callable=AsyncMock):
            result = await main._execute_stack_deploy(main.DeployStackIn(
                app="semaphore", method="truenas", host="nas", storage_path="/mnt/pool/sem",
                truenas_url="https://nas.test", truenas_user="admin", truenas_key="key",
                app_admin_password="password"))
        self.assertFalse(result["success"])
        self.assertIn("web interface did not respond", " ".join(result["logs"]))
        self.assertEqual(main._load_settings_raw()["deploy_meta"]["semaphore"]["method"], "truenas")
        attempts = main.start_over_attempts()["attempts"]
        self.assertEqual(len(attempts), 1)
        self.assertTrue(attempts[0]["resource"]["app_name"].startswith("playbook-studio-semaphore-"))
        self.assertNotIn("key", json.dumps(attempts))

    async def test_truenas_unexpected_create_result_requires_manual_inspection(self):
        class FakeClient:
            async def call(self, method, *args, **kwargs):
                if method in ("app.query", "filesystem.listdir"):
                    return []
                if method == "filesystem.stat":
                    return {"type": "DIRECTORY"}
                if method == "app.create":
                    return 123
                raise AssertionError(method)

        @asynccontextmanager
        async def fake_client(*args):
            yield FakeClient()

        with patch.object(main, "truenas_client", fake_client):
            result = await main._execute_stack_deploy(main.DeployStackIn(
                app="semaphore", method="truenas", host="nas", storage_path="/mnt/pool/sem",
                truenas_url="https://nas.test", truenas_user="admin", truenas_key="key",
                app_admin_password="password"))
        self.assertFalse(result["success"])
        self.assertIn("unexpected app creation result (integer)", " ".join(result["logs"]))
        state = main.start_over_attempts()
        self.assertEqual(state["attempts"], [])
        self.assertEqual(len(state["interrupted"]), 1)

    def test_truenas_storage_candidates_do_not_guess_unknown_disks(self):
        pools = [
            {"name": "fast", "status": "ONLINE", "topology": {"data": [{"disk": "nvme0n1"}]}},
            {"name": "unknown", "status": "ONLINE", "topology": {"data": [{"disk": "sda"}]}},
        ]
        disks = [{"name": "nvme0n1", "type": "SSD", "bus": "NVME"},
                 {"name": "sda", "type": None, "rotationrate": None}]
        datasets = [{"type": "FILESYSTEM", "pool": name, "mountpoint": f"/mnt/{name}", "locked": False}
                    for name in ("unknown", "fast")]
        candidates = truenas.storage_candidates(pools, disks, datasets)
        self.assertEqual([(item["pool"], item["media"]) for item in candidates],
                         [("fast", "NVMe"), ("unknown", "unknown")])
        for invalid in ("http://nas.test", "https://user@nas.test", "https://nas.test/path"):
            with self.assertRaises(truenas.TrueNASError):
                truenas.websocket_url(invalid)

    async def test_truenas_websocket_auth_supports_new_and_legacy_api(self):
        for legacy in (False, True):
            messages = []
            class Socket:
                async def send(self, raw):
                    messages.append(json.loads(raw))
                async def recv(self):
                    request = messages[-1]
                    if legacy and request["method"] == "auth.login_ex":
                        return json.dumps({"id": request["id"], "error": {"code": -32601, "message": "Method not found"}})
                    if request["method"] == "core.set_options":
                        return json.dumps({"id": request["id"], "result": {"legacy_jobs": False}})
                    result = True if legacy else {"response_type": "SUCCESS"}
                    return json.dumps({"id": request["id"], "result": result})

            @asynccontextmanager
            async def fake_connect(uri, **kwargs):
                self.assertEqual(uri, "wss://nas.test/api/current")
                yield Socket()

            with patch.object(truenas, "connect", fake_connect):
                async with truenas.truenas_client("https://nas.test", "api-user", "secret") as client:
                    self.assertIsNotNone(client)
            self.assertEqual(messages[0]["method"], "auth.login_ex")
            self.assertEqual(messages[0]["params"][0]["username"], "api-user")
            self.assertEqual(messages[-1]["method"], "core.set_options")
            self.assertEqual(messages[-1]["params"], [{"legacy_jobs": False}])
            if legacy:
                self.assertEqual(messages[1]["method"], "auth.login_with_api_key")
                self.assertEqual(len(messages), 3)
            else:
                self.assertEqual(len(messages), 2)

    async def test_truenas_connection_rejects_unconfirmed_job_options(self):
        requests = []
        class Socket:
            async def send(self, raw):
                requests.append(json.loads(raw))
            async def recv(self):
                request = requests[-1]
                result = {"response_type": "SUCCESS"} if request["method"] == "auth.login_ex" else {"legacy_jobs": True}
                return json.dumps({"id": request["id"], "result": result})

        @asynccontextmanager
        async def fake_connect(uri, **kwargs):
            yield Socket()

        with patch.object(truenas, "connect", fake_connect), self.assertRaises(truenas.TrueNASError) as error:
            async with truenas.truenas_client("https://nas.test", "api-user", "secret"):
                self.fail("Connection must not be used without verified job options")
        self.assertIn("completed job results", str(error.exception))

    async def test_truenas_connection_receives_completed_job_result(self):
        class Socket:
            legacy_jobs = True
            async def send(self, raw):
                self.request = json.loads(raw)
            async def recv(self):
                method = self.request["method"]
                if method == "auth.login_ex":
                    result = {"response_type": "SUCCESS"}
                elif method == "core.set_options":
                    self.legacy_jobs = self.request["params"][0]["legacy_jobs"]
                    result = {"legacy_jobs": self.legacy_jobs}
                elif method == "app.create":
                    result = 123 if self.legacy_jobs else {"name": "studio-test", "state": "RUNNING"}
                else:
                    raise AssertionError(method)
                return json.dumps({"id": self.request["id"], "result": result})

        @asynccontextmanager
        async def fake_connect(uri, **kwargs):
            yield Socket()

        with patch.object(truenas, "connect", fake_connect):
            async with truenas.truenas_client("https://nas.test", "api-user", "secret") as client:
                result = await client.call("app.create", {"app_name": "studio-test"})
        self.assertEqual(result["name"], "studio-test")

    async def test_truenas_auth_failure_does_not_retry_or_expose_key(self):
        requests = []
        class Socket:
            async def send(self, raw):
                requests.append(json.loads(raw))
            async def recv(self):
                return json.dumps({"id": requests[-1]["id"], "error": {
                    "code": -32001, "data": {"reason": "Invalid secret-key"}}})

        @asynccontextmanager
        async def fake_connect(uri, **kwargs):
            yield Socket()

        with patch.object(truenas, "connect", fake_connect), self.assertRaises(truenas.TrueNASError) as error:
            async with truenas.truenas_client("https://nas.test", "api-user", "secret-key"):
                self.fail("Authentication should fail")
        self.assertNotIn("secret-key", str(error.exception))
        self.assertEqual(len(requests), 1)

    async def test_docker_deploy_uses_custom_host_path_and_preserves_existing_compose(self):
        create_process = asyncio.create_subprocess_exec
        commands = []

        async def remote_process(*args, **kwargs):
            command = args[-1]
            commands.append(command)
            if command.startswith("docker info"):
                return SimpleNamespace(returncode=0, communicate=AsyncMock(return_value=(b"", b"warning\n")))
            if command.startswith("docker compose version"):
                return SimpleNamespace(returncode=0, communicate=AsyncMock(return_value=(b"modern\n", b"")))
            if " ps -a -q" in command or command.startswith("docker ps -a -q"):
                return SimpleNamespace(returncode=0, communicate=AsyncMock(return_value=(b"", b"")))
            if " run --rm --no-deps -T " in command:
                parts = shlex.split(command)
                data = str(Path(parts[1]) / "data" / ".playbook-studio-probe.XXXXXXXX")
                original = ("/var/lib/semaphore" if "/var/lib/semaphore/.playbook-studio-probe." in parts[-1] else "/data")
                script = parts[-1].replace(original + "/.playbook-studio-probe.XXXXXXXX", shlex.quote(data))
                return await create_process("/bin/sh", "-c", script, **kwargs)
            if " up -d" in command or command.startswith("curl "):
                return SimpleNamespace(returncode=0, communicate=AsyncMock(return_value=(b"", b"")))
            return await create_process("/bin/sh", "-c", command, **kwargs)

        with patch.object(main.asyncio, "create_subprocess_exec", side_effect=remote_process), \
             patch.object(main.asyncio, "sleep", new_callable=AsyncMock):
            for app in ("semaphore", "gitea"):
                directory = Path(self.directory.name) / f"{app} space; echo safe"
                body = main.DeployStackIn(app=app, method="docker", host="host", storage_path=str(directory))
                result = await main._execute_stack_deploy(body)
                self.assertTrue(result["success"], result["logs"])
                self.assertEqual(result["dir"], str(directory))
                self.assertTrue((directory / "data").is_dir())
                self.assertEqual(list((directory / "data").iterdir()), [])
                compose = (directory / "compose.yaml").read_text()
                self.assertIn("./data:/var/lib/semaphore" if app == "semaphore" else "./data:/data", compose)
                service = main.yaml.safe_load(compose)["services"]["semaphore" if app == "semaphore" else "server"]
                self.assertEqual(service["ports"][0], f"{10000 if app == 'semaphore' else 10001}:3000")
                self.assertEqual(main._load_settings_raw()["deploy_meta"][app]["dir"], str(directory))
                retry = await main._execute_stack_deploy(body)
                self.assertFalse(retry["success"])
                self.assertTrue(retry["offer_existing_retry"])
                self.assertEqual((directory / "compose.yaml").read_text(), compose)

            other = Path(self.directory.name) / "existing"
            other.mkdir()
            (other / "docker-compose.yml").write_text("existing")
            result = await main._execute_stack_deploy(main.DeployStackIn(
                app="gitea", method="docker", host="host", storage_path=str(other)))
            self.assertFalse(result["success"])
            self.assertEqual((other / "docker-compose.yml").read_text(), "existing")
            self.assertFalse((other / "compose.yaml").exists())
        self.assertTrue(any("semaphore space; echo safe" in cmd for cmd in commands))
        checks = [cmd for cmd in commands if " run --rm --no-deps -T " in cmd]
        self.assertEqual(len(checks), 2)
        self.assertIn("--user 1000:1000 server", checks[1])
        self.assertIn("/var/lib/semaphore/.playbook-studio-probe.", checks[0])
        self.assertIn("/data/.playbook-studio-probe.", checks[1])

    async def test_docker_deploy_stops_when_container_folder_check_fails(self):
        create_process = asyncio.create_subprocess_exec
        commands = []

        async def remote_process(*args, **kwargs):
            command = args[-1]
            commands.append(command)
            if command.startswith("docker info"):
                return SimpleNamespace(returncode=0, communicate=AsyncMock(return_value=(b"", b"")))
            if command.startswith("docker compose version"):
                return SimpleNamespace(returncode=0, communicate=AsyncMock(return_value=(b"modern\n", b"")))
            if " ps -a -q" in command or command.startswith("docker ps -a -q"):
                return SimpleNamespace(returncode=0, communicate=AsyncMock(return_value=(b"", b"")))
            if " run --rm --no-deps -T " in command:
                return SimpleNamespace(returncode=1, communicate=AsyncMock(return_value=(b"", b"permission denied")))
            return await create_process("/bin/sh", "-c", command, **kwargs)

        directory = Path(self.directory.name) / "existing"
        directory.mkdir()
        data = directory / "data"
        data.mkdir()
        before = data.stat()
        with patch.object(main.asyncio, "create_subprocess_exec", side_effect=remote_process):
            result = await main._execute_stack_deploy(main.DeployStackIn(
                app="gitea", method="docker", host="host", storage_path=str(directory), auto_configure=True))
        self.assertFalse(result["success"])
        self.assertIn("container user can write", "\n".join(result["logs"]))
        self.assertIn("does not change existing ownership or ACLs", "\n".join(result["logs"]))
        self.assertTrue(result["offer_named_volume"])
        self.assertFalse((directory / "compose.yaml").exists())
        self.assertFalse(any(" up -d" in cmd for cmd in commands))
        self.assertEqual((data.stat().st_uid, data.stat().st_gid, data.stat().st_mode),
                         (before.st_uid, before.st_gid, before.st_mode))

    async def test_failed_deployment_records_only_studio_created_folder(self):
        create_process = asyncio.create_subprocess_exec

        async def remote_process(*args, **kwargs):
            command = args[-1]
            if command.startswith("docker info"):
                return SimpleNamespace(returncode=0, communicate=AsyncMock(return_value=(b"", b"")))
            if command.startswith("docker compose version"):
                return SimpleNamespace(returncode=0, communicate=AsyncMock(return_value=(b"modern\n", b"")))
            if " ps -a -q" in command or command.startswith("docker ps -a -q"):
                return SimpleNamespace(returncode=0, communicate=AsyncMock(return_value=(b"", b"")))
            if " run --rm --no-deps -T " in command:
                return SimpleNamespace(returncode=1, communicate=AsyncMock(return_value=(b"", b"permission denied")))
            return await create_process("/bin/sh", "-c", command, **kwargs)

        directory = Path(self.directory.name) / "new-deployment"
        with patch.object(main.asyncio, "create_subprocess_exec", side_effect=remote_process):
            result = await main._execute_stack_deploy(main.DeployStackIn(
                app="semaphore", method="docker", host="host", storage_path=str(directory)))
        self.assertFalse(result["success"])
        attempt = main.start_over_attempts()["attempts"][0]
        self.assertEqual((directory / ".playbook-studio-owner").read_text(), attempt["id"])
        self.assertEqual(attempt["resource"]["folder_identity"],
                         f"{directory.stat().st_dev}:{directory.stat().st_ino}")
        main.save_settings({"mode": "do-it-all"})
        selection = main.StartOverReviewIn(attempt_ids=[attempt["id"]], delete_data=True)
        review = main.review_start_over(selection)

        async def recovery_remote(_resource, _password, command):
            if command.startswith("docker ps"):
                return ""
            proc = await create_process("/bin/sh", "-c", command,
                                        stdout=asyncio.subprocess.PIPE, stderr=asyncio.subprocess.PIPE)
            stdout, stderr = await proc.communicate()
            if proc.returncode:
                raise HTTPException(409, stderr.decode())
            return stdout.decode().strip()

        with patch.object(main, "_recovery_ssh", side_effect=recovery_remote):
            result = await main.start_over(main.StartOverIn(**selection.model_dump(), review_token=review["review_token"]))
        self.assertTrue(result["reset"])
        self.assertFalse(directory.exists())

    async def test_docker_deploy_refuses_existing_data_before_start(self):
        create_process = asyncio.create_subprocess_exec
        commands = []

        async def remote_process(*args, **kwargs):
            command = args[-1]
            commands.append(command)
            if command.startswith("docker info"):
                return SimpleNamespace(returncode=0, communicate=AsyncMock(return_value=(b"", b"")))
            if command.startswith("docker compose version"):
                return SimpleNamespace(returncode=0, communicate=AsyncMock(return_value=(b"modern\n", b"")))
            if " ps -a -q" in command:
                return SimpleNamespace(returncode=0, communicate=AsyncMock(return_value=(b"", b"")))
            return await create_process("/bin/sh", "-c", command, **kwargs)

        directory = Path(self.directory.name) / "existing-data"
        data = directory / "data"
        data.mkdir(parents=True)
        (data / "keep").write_text("unchanged")
        before = data.stat()
        with patch.object(main.asyncio, "create_subprocess_exec", side_effect=remote_process):
            result = await main._execute_stack_deploy(main.DeployStackIn(
                app="gitea", method="docker", host="host", storage_path=str(directory)))
        self.assertFalse(result["success"])
        self.assertIn("accessible and empty", "\n".join(result["logs"]))
        self.assertTrue(result["offer_named_volume"])
        self.assertEqual((data / "keep").read_text(), "unchanged")
        self.assertEqual((data.stat().st_uid, data.stat().st_gid, data.stat().st_mode),
                         (before.st_uid, before.st_gid, before.st_mode))
        self.assertFalse((directory / "compose.yaml").exists())
        self.assertFalse(any(" run --rm " in cmd or " up -d" in cmd for cmd in commands))

    async def test_docker_named_volume_and_bootstrap_failures_are_reported(self):
        create_process = asyncio.create_subprocess_exec
        commands = []

        async def remote_process(*args, **kwargs):
            command = args[-1]
            commands.append(command)
            if command.startswith("docker info"):
                return SimpleNamespace(returncode=0, communicate=AsyncMock(return_value=(b"", b"")))
            if command.startswith("docker compose version"):
                return SimpleNamespace(returncode=0, communicate=AsyncMock(return_value=(b"modern\n", b"")))
            if " ps -a -q" in command:
                return SimpleNamespace(returncode=0, communicate=AsyncMock(return_value=(b"", b"")))
            if " run --rm --no-deps -T " in command or " up -d" in command or command.startswith("curl "):
                return SimpleNamespace(returncode=0, communicate=AsyncMock(return_value=(b"", b"")))
            return await create_process("/bin/sh", "-c", command, **kwargs)

        with patch.object(main.asyncio, "create_subprocess_exec", side_effect=remote_process), \
             patch.object(main.asyncio, "sleep", new_callable=AsyncMock), \
             patch.object(main, "_bootstrap_semaphore", new_callable=AsyncMock, return_value=False), \
             patch.object(main, "_bootstrap_gitea", new_callable=AsyncMock, return_value=None) as gitea_bootstrap:
            for app in ("semaphore", "gitea"):
                directory = Path(self.directory.name) / f"named-{app}"
                data = directory / "data"
                data.mkdir(parents=True)
                (data / "keep").write_text("unchanged")
                result = await main._execute_stack_deploy(main.DeployStackIn(
                    app=app, method="docker", host="host", ssh_user="operator",
                    storage_path=str(directory), docker_named_volume=True, auto_configure=True))
                self.assertFalse(result["success"])
                self.assertFalse(result["auto_configured"])
                self.assertIn("automatic setup did not complete", "\n".join(result["logs"]))
                self.assertEqual((data / "keep").read_text(), "unchanged")
                compose = main.yaml.safe_load((directory / "compose.yaml").read_text())
                self.assertTrue(compose["volumes"]["data"]["name"].startswith(f"playbook-studio-{app}-"))
                service = compose["services"]["semaphore" if app == "semaphore" else "server"]
                self.assertTrue(service["volumes"][0].startswith("data:"))
                if app == "gitea":
                    self.assertEqual(service["environment"]["GITEA__security__INSTALL_LOCK"], "true")
        self.assertEqual(gitea_bootstrap.await_args.args[2], "")
        self.assertFalse(any("sudo docker" in command for command in commands))

    async def test_docker_failed_attempt_cleanup_is_scoped_and_stops_before_removal(self):
        create_process = asyncio.create_subprocess_exec
        container_id = "a" * 64
        for scenario in ("removed", "stop-only", "wrong-label", "stop-failed", "port-conflict", "start-permission", "existing-project"):
            with self.subTest(scenario=scenario):
                commands = []
                running = True
                attempt_id = None

                def process(code=0, stdout="", stderr=""):
                    return SimpleNamespace(
                        returncode=code,
                        communicate=AsyncMock(return_value=(stdout.encode(), stderr.encode())),
                    )

                async def remote_process(*args, **kwargs):
                    nonlocal running, attempt_id
                    command = args[-1]
                    commands.append(command)
                    if command.startswith("docker info"):
                        return process()
                    if command.startswith("docker compose version"):
                        return process(stdout="modern")
                    if command.endswith(" ps -a -q --no-trunc"):
                        return process(stdout="b" * 64 if scenario == "existing-project" else "")
                    if " run --rm --no-deps -T " in command:
                        return process(0 if scenario in ("port-conflict", "start-permission") else 1, stderr="permission denied")
                    if " up -d" in command:
                        return process(1, stderr="permission denied" if scenario == "start-permission" else "port is already allocated")
                    if command.startswith("docker ps -a -q --no-trunc --filter label="):
                        attempt_id = command.rsplit("=", 1)[-1].strip("'")
                        return process(stdout=container_id)
                    if command.startswith("docker ps -a -q --no-trunc --filter id="):
                        return process(stdout=container_id)
                    if command.startswith("docker inspect "):
                        label = "not-this-attempt" if scenario == "wrong-label" else attempt_id
                        return process(stdout=f"{str(running).lower()} {label}")
                    if command.startswith("docker stop "):
                        if scenario == "stop-failed":
                            return process(1, stderr="stop failed")
                        running = False
                        return process(stdout=container_id)
                    if command.startswith("docker rm "):
                        return process(1, stderr="remove failed") if scenario == "stop-only" else process(stdout=container_id)
                    return await create_process("/bin/sh", "-c", command, **kwargs)

                directory = Path(self.directory.name) / scenario
                with patch.object(main.asyncio, "create_subprocess_exec", side_effect=remote_process):
                    result = await main._execute_stack_deploy(main.DeployStackIn(
                        app="semaphore", method="docker", host="host", storage_path=str(directory)))

                self.assertFalse(result["success"])
                if scenario == "existing-project":
                    self.assertIn("already has containers", "\n".join(result["logs"]))
                    self.assertFalse(any(" run --rm " in cmd for cmd in commands))
                    self.assertFalse(any(cmd.startswith("docker stop ") or cmd.startswith("docker rm ") for cmd in commands))
                    continue
                if scenario in ("wrong-label", "stop-failed"):
                    self.assertFalse(result["offer_named_volume"])
                    self.assertFalse(any(cmd.startswith("docker rm ") for cmd in commands))
                    if scenario == "wrong-label":
                        self.assertFalse(any(cmd.startswith("docker stop ") for cmd in commands))
                else:
                    self.assertTrue(any(cmd == f"docker stop {container_id}" for cmd in commands))
                    self.assertTrue(any(cmd == f"docker rm {container_id}" for cmd in commands))
                    if scenario != "port-conflict":
                        self.assertTrue(result["offer_named_volume"])
                if scenario == "stop-only":
                    self.assertIn("stopped but could not be removed", "\n".join(result["logs"]))
                if scenario == "port-conflict":
                    self.assertIn("will not stop unrelated containers", "\n".join(result["logs"]))
                self.assertFalse((directory / "compose.yaml").exists())
                self.assertFalse(any("b" * 64 in cmd for cmd in commands))

    def test_deploy_defaults_and_custom_web_ports(self):
        self.assertEqual(main.DeployStackIn(app="semaphore", method="docker", host="host").web_port, 10000)
        self.assertEqual(main.DeployStackIn(app="gitea", method="docker", host="host").web_port, 10001)
        self.assertEqual(main.DeployStackIn(app="gitea", method="docker", host="host", web_port=4321).web_port, 4321)

    async def test_stopped_probe_can_remain_during_named_volume_retry(self):
        create_process = asyncio.create_subprocess_exec
        container_id = "a" * 64
        attempt = None
        stopped = False
        calls = []

        def process(code=0, stdout="", stderr=""):
            return SimpleNamespace(
                returncode=code,
                communicate=AsyncMock(return_value=(stdout.encode(), stderr.encode())),
            )

        async def remote_process(*args, **kwargs):
            nonlocal attempt, stopped
            command = args[-1]
            calls.append(command)
            if command.startswith("docker info"):
                return process()
            if command.startswith("docker compose version"):
                return process(stdout="modern")
            if command.endswith(" ps -a -q --no-trunc"):
                return process(stdout=container_id if stopped else "")
            if " run --rm --no-deps -T " in command:
                return process() if stopped else process(1, stderr="permission denied")
            if command.startswith("docker ps -a -q --no-trunc --filter label="):
                attempt = command.rsplit("=", 1)[-1].strip("'")
                return process(stdout=container_id)
            if command.startswith("docker ps -a -q --no-trunc --filter id="):
                return process(stdout=container_id)
            if command.startswith("docker inspect "):
                oneoff = " True" if "com.docker.compose.oneoff" in command else ""
                return process(stdout=f"{str(not stopped).lower()} {attempt}{oneoff}")
            if command.startswith("docker stop "):
                stopped = True
                return process(stdout=container_id)
            if command.startswith("docker rm "):
                return process(1, stderr="remove failed")
            if " up -d" in command or command.startswith("curl "):
                return process()
            return await create_process("/bin/sh", "-c", command, **kwargs)

        directory = Path(self.directory.name) / "retry"
        body = main.DeployStackIn(app="semaphore", method="docker", host="host", storage_path=str(directory))
        with patch.object(main.asyncio, "create_subprocess_exec", side_effect=remote_process), \
             patch.object(main.asyncio, "sleep", new_callable=AsyncMock):
            first = await main._execute_stack_deploy(body)
            self.assertTrue(first["offer_named_volume"])
            start = len(calls)
            retry = await main._execute_stack_deploy(body.model_copy(update={"docker_named_volume": True}))
        self.assertTrue(retry["success"], retry["logs"])
        self.assertIn("stopped Studio probe remains", "\n".join(retry["logs"]))
        self.assertFalse(any(cmd.startswith("docker stop ") or cmd.startswith("docker rm ") for cmd in calls[start:]))
        compose = main.yaml.safe_load((directory / "compose.yaml").read_text())
        self.assertTrue(compose["services"]["semaphore"]["volumes"][0].startswith("data:"))

    async def test_reviewed_existing_compose_retry_preserves_file_and_data(self):
        create_process = asyncio.create_subprocess_exec
        container_id = "a" * 64
        directory = Path(self.directory.name) / "legacy"
        data = directory / "data"
        data.mkdir(parents=True)
        (data / "keep").write_text("unchanged")
        compose_file = directory / "compose.yml"
        compose = {
            "services": {"semaphore": {
                "image": "semaphoreui/semaphore:latest", "container_name": "semaphore",
                "restart": "unless-stopped", "ports": ["3000:3000"],
                "environment": {
                    "SEMAPHORE_DB_DIALECT": "sqlite", "SEMAPHORE_DB_PATH": "/var/lib/semaphore",
                    "SEMAPHORE_ADMIN_NAME": "Admin", "SEMAPHORE_ADMIN_EMAIL": "admin@localhost",
                    "SEMAPHORE_ADMIN_PASSWORD": "private-test-value", "SEMAPHORE_ADMIN": "admin",
                    "SEMAPHORE_ACCESS_KEY_ENCRYPTION": "test-key", "ANSIBLE_SSH_ARGS": "test-args",
                    "ANSIBLE_FORKS": "15", "TZ": "UTC",
                },
                "volumes": ["./data:/var/lib/semaphore"],
            }},
        }
        original_compose = main.yaml.safe_dump(compose)
        compose_file.write_text(original_compose)
        commands = []
        running = False

        def process(code=0, stdout="", stderr=""):
            return SimpleNamespace(
                returncode=code,
                communicate=AsyncMock(return_value=(stdout.encode(), stderr.encode())),
            )

        async def remote_process(*args, **kwargs):
            command = args[-1]
            commands.append(command)
            if command.startswith("docker info"):
                return process()
            if command.startswith("docker compose version"):
                return process(stdout="modern")
            if command.endswith(" ps -a -q --no-trunc"):
                return process(stdout=container_id)
            if command.startswith("docker inspect ") and "{{json .}}" in command:
                return process(stdout=json.dumps({
                    "State": {"Running": running},
                    "Config": {"Labels": {
                        "com.docker.compose.service": "semaphore",
                        "com.docker.compose.oneoff": "False",
                        "com.docker.compose.project.working_dir": str(directory),
                        "com.docker.compose.project.config_files": str(compose_file),
                    }},
                }))
            if command.startswith("docker inspect "):
                return process(stdout="false <no value> False")
            if " run --rm --no-deps -T " in command or " up -d" in command or command.startswith("curl "):
                return process()
            return await create_process("/bin/sh", "-c", command, **kwargs)

        body = main.DeployStackIn(app="semaphore", method="docker", host="host", storage_path=str(directory), web_port=3000)
        with patch.object(main.asyncio, "create_subprocess_exec", side_effect=remote_process), \
             patch.object(main.asyncio, "sleep", new_callable=AsyncMock):
            review = await main._execute_stack_deploy(body)
            self.assertTrue(review["offer_existing_retry"])
            self.assertEqual(review["retry_details"]["port"], 3000)
            self.assertNotIn("private-test-value", json.dumps(review))
            self.assertFalse(any(" up -d" in cmd for cmd in commands))
            token = review["docker_retry_token"]

            compose_file.write_text(original_compose + "\n# edited\n")
            changed = await main._execute_stack_deploy(body.model_copy(update={"docker_retry_token": token}))
            self.assertFalse(changed["success"])
            self.assertIn("changed", "\n".join(changed["logs"]))
            compose_file.write_text(original_compose)

            running = True
            active = await main._execute_stack_deploy(body.model_copy(update={"docker_retry_token": token}))
            self.assertFalse(active["success"])
            self.assertIn("already has containers", "\n".join(active["logs"]))
            self.assertFalse(any(cmd.startswith("docker stop ") or cmd.startswith("docker rm ") for cmd in commands))
            running = False

            retry = await main._execute_stack_deploy(body.model_copy(update={"docker_retry_token": token}))
        self.assertTrue(retry["success"], retry["logs"])
        self.assertEqual(retry["url"], "http://host:3000")
        self.assertEqual(compose_file.read_text(), original_compose)
        self.assertEqual((data / "keep").read_text(), "unchanged")
        self.assertFalse(any(cmd.startswith("docker stop ") or cmd.startswith("docker rm ") for cmd in commands))

    async def test_reviewed_replacement_preserves_original_and_uses_new_volume_and_port(self):
        create_process = asyncio.create_subprocess_exec
        container_id = "a" * 64
        directory = Path(self.directory.name) / "replacement"
        data = directory / "data"
        data.mkdir(parents=True)
        (data / "keep").write_text("unchanged")
        original_file = directory / "compose.yaml"
        original = main.yaml.safe_dump({"services": {"semaphore": {
            "image": "semaphoreui/semaphore:latest", "container_name": "semaphore",
            "restart": "unless-stopped", "ports": ["3000:3000"],
            "environment": {
                "SEMAPHORE_DB_DIALECT": "sqlite", "SEMAPHORE_DB_PATH": "/var/lib/semaphore",
                "SEMAPHORE_ADMIN_NAME": "Admin", "SEMAPHORE_ADMIN_EMAIL": "admin@localhost",
                "SEMAPHORE_ADMIN_PASSWORD": "private-test-value", "SEMAPHORE_ADMIN": "admin",
                "SEMAPHORE_ACCESS_KEY_ENCRYPTION": "test-key", "ANSIBLE_SSH_ARGS": "test-args",
                "ANSIBLE_FORKS": "15", "TZ": "UTC",
            },
            "volumes": ["./data:/var/lib/semaphore"],
        }}})
        original_file.write_text(original)
        commands = []
        present = True
        state = "stopped"
        fail_probe = False

        def process(code=0, stdout="", stderr=""):
            return SimpleNamespace(
                returncode=code,
                communicate=AsyncMock(return_value=(stdout.encode(), stderr.encode())),
            )

        async def remote_process(*args, **kwargs):
            nonlocal present
            command = args[-1]
            commands.append(command)
            if command.startswith("docker info"):
                return process()
            if command.startswith("docker compose version"):
                return process(stdout="modern")
            if command.endswith(" ps -a -q --no-trunc"):
                return process(stdout=container_id if present else "")
            if command.startswith("docker inspect ") and "{{json .}}" in command:
                return process(stdout=json.dumps({"State": {"Running": state == "running"}, "Config": {"Labels": {
                    "com.docker.compose.service": "semaphore", "com.docker.compose.oneoff": "False",
                    "com.docker.compose.project.working_dir": str(directory),
                    "com.docker.compose.project.config_files": "/unrelated/compose.yaml" if state == "unrelated" else str(original_file),
                }}}))
            if command.startswith("docker inspect "):
                return process(stdout="false <no value> False")
            if command == f"docker rm {container_id}":
                if state == "remove-fails":
                    return process(1, stderr="remove failed")
                present = False
                return process(stdout=container_id)
            if command.startswith("docker ps -a -q --no-trunc --filter label="):
                return process()
            if " run --rm --no-deps -T " in command:
                return process(1, stderr="permission denied") if fail_probe else process()
            if " up -d" in command or command.startswith("curl "):
                return process()
            return await create_process("/bin/sh", "-c", command, **kwargs)

        body = main.DeployStackIn(app="semaphore", method="docker", host="host", storage_path=str(directory))
        with patch.object(main.asyncio, "create_subprocess_exec", side_effect=remote_process), \
             patch.object(main.asyncio, "sleep", new_callable=AsyncMock):
            review = await main._execute_stack_deploy(body)
            token = review["docker_retry_token"]
            offer = await main._execute_stack_deploy(body.model_copy(update={"docker_retry_token": token}))
            self.assertTrue(offer["offer_replacement"])
            self.assertEqual(offer["replacement_details"]["port"], 10000)
            self.assertTrue(present)
            replacement_request = body.model_copy(update={
                "docker_retry_token": token, "docker_replace_existing": True, "docker_named_volume": True,
            })
            for state in ("running", "unrelated", "remove-fails"):
                with self.subTest(state=state):
                    start = len(commands)
                    blocked = await main._execute_stack_deploy(replacement_request)
                    self.assertFalse(blocked["success"])
                    self.assertTrue(present)
                    self.assertFalse((directory / "compose.playbook-studio.yaml").exists())
                    if state != "remove-fails":
                        self.assertFalse(any(command.startswith("docker rm ") for command in commands[start:]))

            state = "stopped"
            fail_probe = True
            failed = await main._execute_stack_deploy(replacement_request)
            self.assertFalse(failed["success"])
            self.assertIn("original and replacement Compose files were preserved", "\n".join(failed["logs"]))
            self.assertEqual(original_file.read_text(), original)
            self.assertTrue((directory / "compose.playbook-studio.yaml").exists())
            fail_probe = False
            review_replacement = await main._execute_stack_deploy(body)
            self.assertEqual(review_replacement["retry_details"]["path"], str(directory / "compose.playbook-studio.yaml"))
            different_port = body.model_copy(update={"web_port": 10002})
            different_review = await main._execute_stack_deploy(different_port)
            blocked = await main._execute_stack_deploy(different_port.model_copy(update={
                "docker_retry_token": different_review["docker_retry_token"],
            }))
            self.assertFalse(blocked["success"])
            self.assertFalse(blocked.get("offer_replacement", False))
            self.assertIn("will not be overwritten", "\n".join(blocked["logs"]))
            result = await main._execute_stack_deploy(body.model_copy(update={
                "docker_retry_token": review_replacement["docker_retry_token"],
            }))
            self.assertTrue(result["success"], result["logs"])
            update = await main._run_service_update(main.UpdateServiceIn(app="semaphore"))
            self.assertTrue(update["success"])

        self.assertFalse(present)
        self.assertEqual(original_file.read_text(), original)
        self.assertEqual((data / "keep").read_text(), "unchanged")
        replacement = main.yaml.safe_load((directory / "compose.playbook-studio.yaml").read_text())
        service = replacement["services"]["semaphore"]
        self.assertEqual(service["ports"], ["10000:3000"])
        self.assertEqual(service["volumes"], ["data:/var/lib/semaphore"])
        self.assertEqual(service["environment"]["SEMAPHORE_ADMIN_PASSWORD"], "private-test-value")
        self.assertTrue(replacement["volumes"]["data"]["name"].startswith("playbook-studio-semaphore-"))
        self.assertEqual(main._load_settings_raw()["deploy_meta"]["semaphore"]["compose_file"], "compose.playbook-studio.yaml")
        self.assertTrue(any("docker compose -f compose.playbook-studio.yaml pull" in command for command in commands))
        self.assertFalse(any("sudo docker compose -f compose.playbook-studio.yaml" in command for command in commands))

    async def test_gitea_replacement_reuses_named_volume_and_updates_root_url(self):
        create_process = asyncio.create_subprocess_exec
        directory = Path(self.directory.name) / "gitea-replacement"
        directory.mkdir()
        volume_name = "playbook-studio-gitea-" + "a" * 24
        original_file = directory / "compose.yaml"
        original = main.yaml.safe_dump({
            "services": {"server": {
                "image": "gitea/gitea:latest", "container_name": "gitea", "restart": "unless-stopped",
                "ports": ["3000:3000", "2222:22"],
                "environment": {
                    "USER_UID": "1000", "USER_GID": "1000", "GITEA__database__DB_TYPE": "sqlite3",
                    "GITEA__server__ROOT_URL": "http://host:3000/",
                    "GITEA__security__INSTALL_LOCK": "true", "GITEA__security__SECRET_KEY": "secret",
                    "GITEA__security__INTERNAL_TOKEN": "token",
                },
                "volumes": ["data:/data", "/etc/timezone:/etc/timezone:ro", "/etc/localtime:/etc/localtime:ro"],
            }},
            "volumes": {"data": {"name": volume_name}},
        })
        original_file.write_text(original)

        def process(code=0, stdout="", stderr=""):
            return SimpleNamespace(
                returncode=code,
                communicate=AsyncMock(return_value=(stdout.encode(), stderr.encode())),
            )

        async def remote_process(*args, **kwargs):
            command = args[-1]
            if command.startswith("docker info"):
                return process()
            if command.startswith("docker compose version"):
                return process(stdout="modern")
            if command.endswith(" ps -a -q --no-trunc") or " run --rm --no-deps -T " in command:
                return process()
            if " up -d" in command or command.startswith("curl "):
                return process()
            return await create_process("/bin/sh", "-c", command, **kwargs)

        body = main.DeployStackIn(app="gitea", method="docker", host="host", storage_path=str(directory))
        with patch.object(main.asyncio, "create_subprocess_exec", side_effect=remote_process), \
             patch.object(main.asyncio, "sleep", new_callable=AsyncMock):
            review = await main._execute_stack_deploy(body)
            token = review["docker_retry_token"]
            offer = await main._execute_stack_deploy(body.model_copy(update={"docker_retry_token": token}))
            self.assertTrue(offer["replacement_details"]["reuse_volume"])
            result = await main._execute_stack_deploy(body.model_copy(update={
                "docker_retry_token": token, "docker_replace_existing": True, "docker_named_volume": True,
            }))
        self.assertTrue(result["success"], result["logs"])
        self.assertEqual(original_file.read_text(), original)
        replacement = main.yaml.safe_load((directory / "compose.playbook-studio.yaml").read_text())
        self.assertEqual(replacement["volumes"]["data"]["name"], volume_name)
        self.assertEqual(replacement["services"]["server"]["ports"], ["10001:3000", "2222:22"])
        self.assertEqual(replacement["services"]["server"]["environment"]["GITEA__server__ROOT_URL"], "http://host:10001/")

    async def test_existing_unrecognized_compose_is_not_offered_for_retry(self):
        create_process = asyncio.create_subprocess_exec
        commands = []
        directory = Path(self.directory.name) / "unrecognized"
        directory.mkdir()
        compose_file = directory / "compose.yaml"
        compose_file.write_text("services:\n  other:\n    image: example\n")

        async def remote_process(*args, **kwargs):
            commands.append(args[-1])
            return await create_process("/bin/sh", "-c", args[-1], **kwargs)

        with patch.object(main.asyncio, "create_subprocess_exec", side_effect=remote_process):
            result = await main._execute_stack_deploy(main.DeployStackIn(
                app="semaphore", method="docker", host="host", storage_path=str(directory)))
        self.assertFalse(result["success"])
        self.assertNotIn("offer_existing_retry", result)
        self.assertFalse(any("docker " in command for command in commands))
        self.assertEqual(compose_file.read_text(), "services:\n  other:\n    image: example\n")

    async def test_gitea_bootstrap_requires_admin_and_private_repository(self):
        log = AsyncMock()
        remote = AsyncMock(side_effect=[(1, "failed to create admin"), (0, "test-token")])
        client = AsyncMock()
        client.__aenter__.return_value = client
        client.get.side_effect = [
            httpx.Response(200, json={"login": "admin", "is_admin": True}),
            httpx.Response(200, json={"private": False}),
        ]
        client.post.return_value = httpx.Response(422)
        with patch.object(main.httpx, "AsyncClient", return_value=client):
            result = await main._bootstrap_gitea(
                "http://host:3000", remote, "", None, log,
                admin_user="admin", admin_pass="test-password")
        self.assertIsNone(result)
        self.assertIn("private repository could not be verified", " ".join(call.args[0] for call in log.await_args_list))

        remote.reset_mock(side_effect=True)
        remote.return_value = (1, "failed to create admin")
        client.get.side_effect = [httpx.Response(401)]
        with patch.object(main.httpx, "AsyncClient", return_value=client):
            result = await main._bootstrap_gitea(
                "http://host:3000", remote, "", None, log,
                admin_user="admin", admin_pass="test-password")
        self.assertIsNone(result)
        self.assertEqual(remote.await_count, 1)

    async def test_semaphore_bootstrap_fails_when_token_creation_fails(self):
        client = AsyncMock()
        client.__aenter__.return_value = client
        client.post.side_effect = [httpx.Response(204), httpx.Response(500)]
        with patch.object(main.httpx, "AsyncClient", return_value=client), \
             patch.object(main, "_ensure_default_ssh_key", return_value=("private", "public")):
            result = await main._bootstrap_semaphore("http://host:3000", AsyncMock())
        self.assertFalse(result)
        client.get.assert_not_awaited()

    async def test_bootstrap_success_requires_expected_api_resources(self):
        client = AsyncMock()
        client.__aenter__.return_value = client
        client.post.side_effect = [
            httpx.Response(204),
            httpx.Response(201, json={"id": "test-token"}),
            httpx.Response(201, json={"id": 9}),
        ]
        client.get.side_effect = [httpx.Response(200, json=[{"id": 1}]), httpx.Response(200, json=[])]
        with patch.object(main.httpx, "AsyncClient", return_value=client), \
             patch.object(main, "_ensure_default_ssh_key", return_value=("private", "public")), \
             patch.object(main, "_sync_repo_to_semaphore", new_callable=AsyncMock, return_value=True):
            self.assertTrue(await main._bootstrap_semaphore("http://host:3000", AsyncMock()))

        client = AsyncMock()
        client.__aenter__.return_value = client
        client.get.return_value = httpx.Response(200, json={"login": "admin", "is_admin": True})
        client.post.return_value = httpx.Response(201, json={"private": True})
        remote = AsyncMock(side_effect=[(0, ""), (0, "test-token")])
        with patch.object(main.httpx, "AsyncClient", return_value=client), \
             patch.object(main, "_sync_repo_to_semaphore", new_callable=AsyncMock, return_value=True):
            result = await main._bootstrap_gitea(
                "http://host:3001", remote, "", None, AsyncMock(),
                admin_user="admin", admin_pass="test-password")
        self.assertEqual(result, "http://host:3001/admin/ansible-playbooks.git")
        self.assertNotIn("sudo", remote.await_args_list[0].args[0])

    async def test_ssh_probe_checks_docker_folder_without_leaving_files(self):
        create_process = asyncio.create_subprocess_exec
        commands = []
        writer = SimpleNamespace(close=lambda: None, wait_closed=AsyncMock())

        async def remote_process(*args, **kwargs):
            commands.append(args[-1])
            if args[-1] == "echo 'SSH_AUTH_SUCCESS'":
                return SimpleNamespace(communicate=AsyncMock(return_value=(b"SSH_AUTH_SUCCESS\n", b"")))
            return await create_process("/bin/sh", "-c", args[-1], **kwargs)

        with patch.object(main.asyncio, "open_connection", new_callable=AsyncMock, return_value=(None, writer)), \
             patch.object(main.asyncio, "create_subprocess_exec", side_effect=remote_process):
            for app in ("semaphore", "gitea"):
                directory = Path(self.directory.name) / f"{app} space; echo safe\u2028name"
                directory.mkdir()
                existing = directory / "keep"
                existing.write_text("unchanged")
                result = await main.check_ssh(main.SshCheckIn(host="host", storage_path=str(directory)))
                self.assertTrue(result["auth_ok"])
                self.assertEqual(result["folder"]["status"], "writable")
                self.assertEqual(list(directory.iterdir()), [existing])
                self.assertEqual(existing.read_text(), "unchanged")

                missing = directory / "new" / "stack"
                result = await main.check_ssh(main.SshCheckIn(host="host", storage_path=str(missing)))
                self.assertEqual(result["folder"]["status"], "parent_writable")
                self.assertIn(str(directory), result["folder"]["message"])
                self.assertFalse(missing.parent.exists())

            obstruction = Path(self.directory.name) / "not-a-directory"
            obstruction.write_text("unchanged")
            result = await main.check_ssh(main.SshCheckIn(host="host", storage_path=str(obstruction / "child")))
            self.assertEqual(result["folder"]["status"], "not_directory")
            self.assertEqual(obstruction.read_text(), "unchanged")

            result = await main.check_ssh(main.SshCheckIn(host="host", storage_path="/proc"))
            self.assertEqual(result["folder"]["status"], "not_writable")

            before = len(commands)
            result = await main.check_ssh(main.SshCheckIn(host="host"))
            self.assertTrue(result["auth_ok"])
            self.assertNotIn("folder", result)
            self.assertEqual(len(commands), before + 1)

            for path in ("relative/path", "/", "/tmp/bad\npath"):
                with self.subTest(path=path), self.assertRaises(HTTPException):
                    await main.check_ssh(main.SshCheckIn(host="host", storage_path=path))

    async def test_ssh_probe_reports_auth_and_folder_probe_errors_separately(self):
        writer = SimpleNamespace(close=lambda: None, wait_closed=AsyncMock())
        auth_ok = SimpleNamespace(communicate=AsyncMock(return_value=(b"SSH_AUTH_SUCCESS\n", b"")))
        auth_failed = SimpleNamespace(communicate=AsyncMock(return_value=(b"", b"Permission denied")))
        failed_probe = SimpleNamespace(returncode=1, communicate=AsyncMock(return_value=(b"", b"connection lost")))
        cleanup_failed = SimpleNamespace(returncode=0, communicate=AsyncMock(
            return_value=(b"cleanup_failed\n/srv/service\n", b"")))
        with patch.object(main.asyncio, "open_connection", new_callable=AsyncMock, return_value=(None, writer)), \
             patch.object(main.asyncio, "create_subprocess_exec", new_callable=AsyncMock) as remote:
            remote.side_effect = [auth_failed]
            result = await main.check_ssh(main.SshCheckIn(host="host", storage_path="/srv/service"))
            self.assertFalse(result["auth_ok"])
            self.assertNotIn("folder", result)
            self.assertEqual(remote.call_count, 1)

            remote.side_effect = [auth_ok, failed_probe]
            result = await main.check_ssh(main.SshCheckIn(host="host", storage_path="/srv/service"))
            self.assertTrue(result["auth_ok"])
            self.assertEqual(result["folder"]["status"], "error")
            self.assertIn("connection lost", result["folder"]["message"])

            remote.side_effect = [auth_ok, cleanup_failed]
            result = await main.check_ssh(main.SshCheckIn(host="host", storage_path="/srv/service"))
            self.assertEqual(result["folder"]["status"], "cleanup_failed")
            self.assertIn("inspect /srv/service", result["folder"]["message"])

    async def test_docker_deploy_reports_directory_failure_and_rejects_bad_paths(self):
        create_process = asyncio.create_subprocess_exec

        async def remote_process(*args, **kwargs):
            return await create_process("/bin/sh", "-c", args[-1], **kwargs)

        obstruction = Path(self.directory.name) / "file"
        obstruction.write_text("not a directory")
        with patch.object(main.asyncio, "create_subprocess_exec", side_effect=remote_process):
            result = await main._execute_stack_deploy(main.DeployStackIn(
                app="semaphore", method="docker", host="host", storage_path=str(obstruction / "child")))
        self.assertFalse(result["success"])
        self.assertIn("Could not create deployment directory", "\n".join(result["logs"]))
        self.assertNotIn("Docker Compose is not installed", "\n".join(result["logs"]))
        for path in ("relative/path", "/", "//", "/tmp/bad\npath"):
            with self.subTest(path=path), self.assertRaises(HTTPException):
                await main._execute_stack_deploy(main.DeployStackIn(
                    app="semaphore", method="docker", host="host", storage_path=path))

    async def test_docker_deploy_does_not_replace_compose_created_after_check(self):
        create_process = asyncio.create_subprocess_exec
        directory = Path(self.directory.name) / "race"

        async def remote_process(*args, **kwargs):
            command = args[-1]
            if command.startswith("docker info"):
                return SimpleNamespace(returncode=0, communicate=AsyncMock(return_value=(b"", b"")))
            if command.startswith("docker compose version"):
                return SimpleNamespace(returncode=0, communicate=AsyncMock(return_value=(b"modern\n", b"")))
            if " ps -a -q" in command:
                return SimpleNamespace(returncode=0, communicate=AsyncMock(return_value=(b"", b"")))
            if " run --rm --no-deps -T " in command:
                return SimpleNamespace(returncode=0, communicate=AsyncMock(return_value=(b"", b"")))
            if " up -d" in command:
                return SimpleNamespace(returncode=0, communicate=AsyncMock(return_value=(b"", b"")))
            if "set -C" in command:
                (directory / "compose.yaml").write_text("another stack")
            return await create_process("/bin/sh", "-c", command, **kwargs)

        with patch.object(main.asyncio, "create_subprocess_exec", side_effect=remote_process):
            result = await main._execute_stack_deploy(main.DeployStackIn(
                app="gitea", method="docker", host="host", storage_path=str(directory)))
        self.assertFalse(result["success"])
        self.assertEqual((directory / "compose.yaml").read_text(), "another stack")

    async def test_authentication_access_csrf_logout_and_expiry(self):
        async with httpx.AsyncClient(transport=httpx.ASGITransport(app=main.app), base_url="http://test", follow_redirects=False) as client:
            self.assertEqual((await client.get("/api/health")).status_code, 200)
            self.assertEqual((await client.get("/")).headers["location"], "/login")
            self.assertEqual((await client.get("/api/settings")).status_code, 401)
            self.assertIn("no-store", (await client.get("/api/settings")).headers["cache-control"])
            self.assertEqual((await client.get("/api/tokens/recover")).status_code, 401)
            self.assertEqual((await client.get("/api/keys/ssh/recover")).status_code, 401)
            self.assertEqual((await client.get("/docs")).status_code, 303)
            login = await client.post("/api/auth/login", json={"username": "admin", "password": "test-password-for-workflows"})
            self.assertEqual(login.status_code, 200)
            self.assertIn("HttpOnly", login.headers["set-cookie"])
            self.assertIn("SameSite=strict", login.headers["set-cookie"])
            self.assertEqual((await client.get("/api/settings")).status_code, 200)
            self.assertEqual((await client.post("/api/settings/restart", headers={"Origin": "http://evil.test"})).status_code, 403)
            self.assertEqual((await client.post("/api/settings/restart", headers={"Origin": "http://[invalid"})).status_code, 403)
            self.assertEqual((await client.post("/api/settings/restart", content="", headers={"Content-Type": "application/x-www-form-urlencoded"})).status_code, 415)
            main._init_db()
            self.assertEqual((await client.get("/api/settings")).status_code, 200)
            self.assertEqual((await client.post("/api/auth/logout")).status_code, 200)
            self.assertEqual((await client.get("/api/settings")).status_code, 401)
            await self.login_client(client)
            with main._db() as conn:
                conn.execute("UPDATE auth_sessions SET expires_at=0")
            self.assertEqual((await client.get("/api/settings")).status_code, 401)

    async def test_logo_and_saved_theme_on_login_and_app(self):
        async with httpx.AsyncClient(transport=httpx.ASGITransport(app=main.app), base_url="http://test") as client:
            login_page = await client.get("/login")
            self.assertIn('data-theme="amber"', login_page.text)
            self.assertIn('class="playbook-logo"', login_page.text)
            for theme in ("blueprint", "sage", "paper"):
                with main._db() as conn:
                    conn.execute("INSERT OR REPLACE INTO kv (k, v) VALUES (?, ?)", ("settings", json.dumps({"theme": theme})))
                login_page = await client.get("/login")
                self.assertIn(f'data-theme="{theme}"', login_page.text)
                self.assertIn('class="playbook-logo"', login_page.text)
            with main._db() as conn:
                conn.execute("INSERT OR REPLACE INTO kv (k, v) VALUES (?, ?)", ("settings", json.dumps({"theme": "amber", "accent": "#123abc"})))
            login_page = await client.get("/login")
            self.assertIn('style="--accent: #123abc"', login_page.text)
            await self.login_client(client)
            app_page = await client.get("/")
            self.assertIn('class="playbook-logo"', app_page.text)
            self.assertIn("var(--accent", app_page.text)
            self.assertNotIn("<!-- PLAYBOOK_LOGO -->", app_page.text)

    async def test_authentication_rate_limit_reset_and_persistence(self):
        async with httpx.AsyncClient(transport=httpx.ASGITransport(app=main.app), base_url="http://test") as client:
            for _ in range(main.auth.MAX_FAILURES):
                response = await client.post("/api/auth/login", json={"username": "admin", "password": "incorrect-password"})
                self.assertEqual(response.status_code, 401)
            self.assertEqual((await client.post("/api/auth/login", json={"username": "admin", "password": "test-password-for-workflows"})).status_code, 429)
            main.auth.reset_password(main.DB_PATH, "replacement-password")
            main.auth.initialize(main.DB_PATH)
            response = await client.post("/api/auth/login", json={"username": "admin", "password": "replacement-password"})
            self.assertEqual(response.status_code, 200)
            main.auth.reset_password(main.DB_PATH, "another-password")
            self.assertEqual((await client.get("/api/settings")).status_code, 401)

    async def test_secure_cookie_and_password_reset_command(self):
        async with httpx.AsyncClient(transport=httpx.ASGITransport(app=main.app), base_url="https://test") as client:
            with patch.dict(os.environ, {"PS_SECURE_COOKIES": "true"}):
                login = await client.post("/api/auth/login", json={"username": "admin", "password": "test-password-for-workflows"}, headers={"Origin": "https://test"})
                self.assertIn("Secure", login.headers["set-cookie"])
                self.assertEqual((await client.post("/api/auth/logout", headers={"Origin": "http://test"})).status_code, 403)
        with patch.object(main.auth.getpass, "getpass", side_effect=["command-password", "command-password"]), \
             patch.object(main.auth.argparse.ArgumentParser, "parse_args"), \
             patch.dict(os.environ, {"PS_DATA_DIR": self.directory.name}):
            main.auth.main()
        token, limited = main.auth.authenticate(main.DB_PATH, "admin", "command-password", "test")
        self.assertIsNotNone(token)
        self.assertFalse(limited)

    async def test_authentication_initialization_requires_password_and_supports_file(self):
        path = Path(self.directory.name) / "new.db"
        with patch.dict(os.environ, {}, clear=True):
            with self.assertRaisesRegex(RuntimeError, "PS_ADMIN_PASSWORD"):
                main.auth.initialize(path)
            password_file = Path(self.directory.name) / "password"
            password_file.write_text("file-based-password\n", encoding="utf-8")
            os.environ["PS_ADMIN_PASSWORD_FILE"] = str(password_file)
            main.auth.initialize(path)
            del os.environ["PS_ADMIN_PASSWORD_FILE"]
            main.auth.initialize(path)
            self.assertIsNotNone(main.auth.authenticate(path, "admin", "file-based-password", "test")[0])

    async def test_existing_database_is_preserved_when_authentication_is_added(self):
        main.DB_PATH = Path(self.directory.name) / "legacy.db"
        with main._db() as conn:
            conn.execute("CREATE TABLE kv (k TEXT PRIMARY KEY, v TEXT NOT NULL)")
            conn.execute("INSERT INTO kv VALUES ('settings', ?)", (json.dumps({"title": "Existing studio"}),))
        os.environ["PS_ADMIN_PASSWORD"] = "legacy-bootstrap-password"
        main._init_db()
        self.assertEqual(main._load_settings_raw()["title"], "Existing studio")
        self.assertNotIn("PS_ADMIN_PASSWORD", os.environ)
        self.assertIsNotNone(main.auth.authenticate(main.DB_PATH, "admin", "legacy-bootstrap-password", "test")[0])

    async def test_concurrent_key_creation_produces_one_usable_key(self):
        with patch.object(main, "DATA_DIR", Path(self.directory.name)):
            with ThreadPoolExecutor(max_workers=8) as pool:
                keys = list(pool.map(lambda _: main._get_fernet(), range(16)))
        token = keys[0].encrypt(b"test")
        for key in keys:
            self.assertEqual(key.decrypt(token), b"test")

    async def test_studio_release_updates_and_unknown_development_version(self):
        url = "https://api.github.com/repos/NightHawkATL/playbook-studio/releases/latest"
        response = httpx.Response(200, json={"tag_name": "v0.2.0"}, request=httpx.Request("GET", url))
        requests = []

        class FakeClient:
            def __init__(self, **kwargs):
                pass

            async def __aenter__(self):
                return self

            async def __aexit__(self, *args):
                pass

            async def get(self, url, **kwargs):
                requests.append(url)
                return response

        with patch.object(main.httpx, "AsyncClient", FakeClient):
            with patch.dict(os.environ, {"PS_VERSION": "v0.1.0"}):
                result = await main.studio_updates()
                self.assertTrue(result["update_available"])
                self.assertEqual(result["current_version"], "v0.1.0")
                self.assertEqual(result["release_url"], "https://github.com/NightHawkATL/playbook-studio/releases/tag/v0.2.0")
                self.assertEqual(requests[-1], url)
            with patch.dict(os.environ, {"PS_VERSION": "v0.2.0"}):
                self.assertFalse((await main.studio_updates())["update_available"])
            with patch.dict(os.environ, {"PS_VERSION": "development"}):
                self.assertIsNone((await main.studio_updates())["update_available"])
            response = httpx.Response(200, json={"tag_name": "v0.2.0-rc1"}, request=httpx.Request("GET", url))
            with self.assertRaises(HTTPException) as error:
                await main.studio_updates()
            self.assertEqual(error.exception.status_code, 502)
            response = httpx.Response(403, request=httpx.Request("GET", url))
            with self.assertRaises(HTTPException) as error:
                await main.studio_updates()
            self.assertEqual(error.exception.status_code, 503)
            self.assertIn("GitHub", error.exception.detail)

    async def test_git_connection_supports_github_and_preserves_gitea(self):
        requests = []
        statuses = {}

        def respond(request):
            requests.append(request)
            status = statuses.get(request.url.path, 200)
            return httpx.Response(status, json={"login": "tester", "version": "1.0", "full_name": "team/repo"})

        client = httpx.AsyncClient
        with patch.object(main.httpx, "AsyncClient", side_effect=lambda **kw: client(transport=httpx.MockTransport(respond), **kw)):
            main.save_settings({"gitea_url": "https://old-gitea.test", "git_repo_url": "https://github.com/team/repo.git", "git_token": "fixture-token"})
            result = await main.test_git()
            self.assertEqual(result["provider"], "GitHub")
            self.assertEqual(result["user"], "tester")
            self.assertEqual(result["repository"], "team/repo")
            self.assertEqual([str(r.url) for r in requests], ["https://api.github.com/user", "https://api.github.com/repos/team/repo"])
            self.assertTrue(all(r.headers["authorization"] == "Bearer fixture-token" for r in requests))
            requests.clear()
            statuses["/repos/team/repo"] = 404
            with self.assertRaises(HTTPException) as error:
                await main.test_git()
            self.assertEqual(error.exception.status_code, 404)
            self.assertIn("repository", error.exception.detail.lower())
            statuses.clear()
            statuses["/user"] = 401
            with self.assertRaises(HTTPException) as error:
                await main.test_git()
            self.assertEqual(error.exception.status_code, 401)
            self.assertIn("GitHub", error.exception.detail)
            statuses.clear()
            main.save_settings({"gitea_url": "https://git.example.test", "git_repo_url": "https://git.example.test/team/repo.git"})
            requests.clear()
            result = await main.test_git()
            self.assertEqual(result["provider"], "Gitea")
            self.assertEqual(str(requests[0].url), "https://git.example.test/api/v1/user")
            self.assertEqual(requests[0].headers["authorization"], "token fixture-token")

    async def test_new_repository_url_replaces_previous_gitea_address(self):
        requests = []
        def respond(request):
            requests.append(request)
            return httpx.Response(200, json={"login": "tester"})
        client = httpx.AsyncClient
        main.save_settings({"gitea_url": "http://old-gitea.test:3001", "git_repo_url": "http://old-gitea.test:3001/team/repo.git",
                            "git_token": "fixture-token", "git_repo_name": "custom", "last_update_check_date": "2000-01-01"})
        main.save_settings({"git_repo_url": "https://new.example.test/gitea/team/repo.git"})
        saved = main._load_settings_raw()
        for stale in ("gitea_url", "git_repo_name", "last_update_check_date"):
            self.assertNotIn(stale, saved)
        # Installs that already saved the new URL still hold the old address.
        main.save_settings({"gitea_url": "http://old-gitea.test:3001"})
        with patch.object(main.httpx, "AsyncClient", side_effect=lambda **kw: client(transport=httpx.MockTransport(respond), **kw)):
            await main.test_git()
        self.assertEqual(str(requests[0].url), "https://new.example.test/gitea/api/v1/user")

    async def test_unreachable_gitea_reports_connection_error(self):
        def respond(request):
            raise httpx.ConnectError("refused", request=request)
        client = httpx.AsyncClient
        main.save_settings({"git_repo_url": "https://gone.example.test/team/repo.git", "git_token": "fixture-token"})
        with patch.object(main.httpx, "AsyncClient", side_effect=lambda **kw: client(transport=httpx.MockTransport(respond), **kw)):
            for call in (main.test_git(), main.ensure_git_repo(main.EnsureRepoIn(repo_name="repo"))):
                with self.assertRaises(HTTPException) as error:
                    await call
                self.assertEqual(error.exception.status_code, 502)
                self.assertIn("gone.example.test", error.exception.detail)

    def test_saving_blank_notification_url_clears_it(self):
        main.save_settings({"notify_url": "http://gotify.example.test"})
        main.save_settings({"notify_url": ""})
        self.assertEqual(main.get_settings()["notify_url"], "")

    async def test_github_connection_without_token_checks_public_repository(self):
        main.save_settings({"git_repo_url": "https://github.com/team/repo"})
        requests = []
        def respond(request):
            requests.append(request)
            return httpx.Response(200, json={"full_name": "team/repo"})
        client = httpx.AsyncClient
        with patch.object(main.httpx, "AsyncClient", side_effect=lambda **kw: client(transport=httpx.MockTransport(respond), **kw)):
            result = await main.test_git()
        self.assertIn("no token", result["note"].lower())
        self.assertEqual(str(requests[0].url), "https://api.github.com/repos/team/repo")
        self.assertNotIn("authorization", requests[0].headers)

    async def test_github_connection_without_repository_checks_account(self):
        requests = []
        def respond(request):
            requests.append(request)
            return httpx.Response(200, json={"login": "tester"})
        client = httpx.AsyncClient
        with patch.object(main, "_load_settings_raw", return_value={"gitea_url": "https://github.com", "git_token": "fixture-token"}), \
             patch.object(main.httpx, "AsyncClient", side_effect=lambda **kw: client(transport=httpx.MockTransport(respond), **kw)):
            result = await main.test_git()
        self.assertEqual(result["user"], "tester")
        self.assertNotIn("repository", result)
        self.assertEqual(str(requests[0].url), "https://api.github.com/user")

    async def test_github_connection_rejects_malformed_response_and_url(self):
        client = httpx.AsyncClient
        with patch.object(main, "_load_settings_raw", return_value={"git_repo_url": "https://github.com/team/repo"}), \
             patch.object(main.httpx, "AsyncClient", side_effect=lambda **kw: client(transport=httpx.MockTransport(lambda req: httpx.Response(200, text="bad json")), **kw)):
            with self.assertRaises(HTTPException) as error:
                await main.test_git()
            self.assertEqual(error.exception.status_code, 502)
        with patch.object(main, "_load_settings_raw", return_value={"git_repo_url": "http://github.com/team/repo"}):
            with self.assertRaises(HTTPException) as error:
                await main.test_git()
            self.assertEqual(error.exception.status_code, 400)

    async def test_authenticated_streaming_response(self):
        async def fake_deploy(body, emit):
            await emit("running")
            return {"success": True}

        async with httpx.AsyncClient(transport=httpx.ASGITransport(app=main.app), base_url="http://test") as client:
            await self.login_client(client)
            with patch.object(main, "_execute_stack_deploy", side_effect=fake_deploy):
                response = await client.post("/api/stack/deploy/stream", json={"app": "gitea", "method": "docker", "host": "example.test"})
            events = [json.loads(line) for line in response.text.splitlines()]
            self.assertEqual(events, [{"type": "log", "line": "running"}, {"type": "done", "result": {"success": True}}])
            self.assertIn("no-store", response.headers["cache-control"])

    def test_restart_preserves_playbooks_but_removes_credentials(self):
        main.save_settings({"onboarding_completed": True, "git_token": "test-token", "ansible_ssh_private_key": "test-key"})
        main.upsert_session(main.SessionIn(id="one", name="one.yml", path="one.yml", tags=["linux"]))

        main.restart_setup()

        self.assertEqual(main.list_sessions()[0]["tags"], ["linux"])
        self.assertFalse(main.get_settings()["onboarding_completed"])
        self.assertFalse(main.get_settings()["has_git_token"])
        self.assertFalse(main.get_settings()["has_ansible_ssh_private_key"])

    def failed_attempt(self, attempt_id, method, resource):
        body = main.DeployStackIn(app="semaphore", method=method, host="example.test")
        main._begin_deployment_attempt(attempt_id, body)
        main._set_attempt_resource(attempt_id, resource)
        main._finish_deployment_attempt(attempt_id, False)

    async def test_start_over_reset_only_preserves_playbooks_and_does_not_clean_resources(self):
        attempt_id = "a" * 32
        self.failed_attempt(attempt_id, "docker", {"host": "example.test"})
        main.save_settings({"onboarding_completed": True, "git_token": "test-token"})
        main.upsert_session(main.SessionIn(id="one", name="one.yml", path="one.yml", yaml="contents"))
        review = main.review_start_over(main.StartOverReviewIn(attempt_ids=[]))
        with patch.object(main, "_cleanup_failed_docker", new_callable=AsyncMock) as cleanup:
            result = await main.start_over(main.StartOverIn(attempt_ids=[], review_token=review["review_token"]))
        self.assertTrue(result["reset"])
        cleanup.assert_not_awaited()
        self.assertEqual(main.list_sessions()[0]["yaml"], "contents")
        self.assertFalse(main.get_settings()["has_git_token"])
        self.assertEqual(main.start_over_attempts()["attempts"], [])

    async def test_start_over_reports_success_and_never_selects_it_for_cleanup(self):
        success_id, failure_id = "a" * 32, "b" * 32
        success = main.DeployStackIn(app="semaphore", method="docker", host="host", storage_path="/good")
        main._begin_deployment_attempt(success_id, success)
        main._set_attempt_resource(success_id, {"host": "host", "ssh_port": success.ssh_port, "dir": "/good"})
        main._finish_deployment_attempt(success_id, True)
        self.failed_attempt(failure_id, "docker", {"host": "other", "dir": "/failed"})
        state = main.start_over_attempts()
        self.assertEqual([item["id"] for item in state["successful"]], [success_id])
        self.assertEqual([item["id"] for item in state["attempts"]], [failure_id])
        with self.assertRaises(HTTPException):
            main.review_start_over(main.StartOverReviewIn(attempt_ids=[success_id]))
        review = main.review_start_over(main.StartOverReviewIn(attempt_ids=[failure_id]))
        with patch.object(main, "_cleanup_failed_docker", new_callable=AsyncMock) as cleanup:
            await main.start_over(main.StartOverIn(attempt_ids=[failure_id], review_token=review["review_token"]))
        self.assertEqual(cleanup.await_args.args[0]["id"], failure_id)

    def test_successful_retry_supersedes_failures_for_the_same_docker_target(self):
        first, second = "a" * 32, "b" * 32
        body = main.DeployStackIn(app="semaphore", method="docker", host="host", storage_path="/deploy")
        resource = {"host": "host", "ssh_port": body.ssh_port, "dir": "/deploy"}
        main._begin_deployment_attempt(first, body)
        main._set_attempt_resource(first, resource)
        main._finish_deployment_attempt(first, False)
        main._begin_deployment_attempt(second, body)
        main._set_attempt_resource(second, resource)
        main._finish_deployment_attempt(second, True)
        state = main.start_over_attempts()
        self.assertEqual(state["attempts"], [])
        self.assertEqual([item["id"] for item in state["successful"]], [second])
        with self.assertRaises(HTTPException):
            main.review_start_over(main.StartOverReviewIn(attempt_ids=[first]))

    async def test_start_over_does_not_infer_old_deployment_success_and_binds_success_review(self):
        main.save_settings({"deploy_meta": {"semaphore": {"method": "docker", "host": "host"}}})
        state = main.start_over_attempts()
        self.assertEqual(state["successful"], [])
        self.assertEqual(state["unverified"], [{"app": "semaphore", "method": "docker"}])
        review = main.review_start_over(main.StartOverReviewIn(attempt_ids=[]))
        body = main.DeployStackIn(app="gitea", method="docker", host="other", storage_path="/new")
        main._begin_deployment_attempt("b" * 32, body)
        main._finish_deployment_attempt("b" * 32, True)
        with self.assertRaises(HTTPException):
            await main.start_over(main.StartOverIn(attempt_ids=[], review_token=review["review_token"]))
        self.assertEqual(len(main.start_over_attempts()["successful"]), 1)

    async def test_start_over_authenticated_http_flow(self):
        main.save_settings({"git_token": "test-token"})
        async with httpx.AsyncClient(transport=httpx.ASGITransport(app=main.app), base_url="http://test") as client:
            response = await client.get("/api/settings/start-over/attempts")
            self.assertEqual(response.status_code, 401)
            await self.login_client(client)
            response = await client.post("/api/settings/start-over/review",
                                         json={"attempt_ids": [], "delete_data": False})
            self.assertEqual(response.status_code, 200)
            response = await client.post("/api/settings/start-over", json={
                "attempt_ids": [], "delete_data": False, "review_token": response.json()["review_token"]
            })
            self.assertEqual(response.status_code, 200)
            self.assertTrue(response.json()["reset"])
        self.assertFalse(main.get_settings()["has_git_token"])

    async def test_start_over_binds_review_to_selection_and_data_choice(self):
        first, second = "a" * 32, "b" * 32
        self.failed_attempt(first, "docker", {"host": "one"})
        self.failed_attempt(second, "docker", {"host": "two"})
        review = main.review_start_over(main.StartOverReviewIn(attempt_ids=[first]))
        for ids, delete_data in (([second], False), ([first], True)):
            with self.subTest(ids=ids, delete_data=delete_data):
                with self.assertRaises(HTTPException) as error:
                    await main.start_over(main.StartOverIn(
                        attempt_ids=ids, delete_data=delete_data, review_token=review["review_token"]
                    ))
                self.assertEqual(error.exception.status_code, 409)
        with self.assertRaises(HTTPException):
            main.review_start_over(main.StartOverReviewIn(attempt_ids=[first, first]))
        with self.assertRaises(HTTPException):
            await main.start_over(main.StartOverIn(attempt_ids=[first], review_token="invalid"))
        self.assertEqual(len(main.start_over_attempts()["attempts"]), 2)

    async def test_start_over_uses_reviewed_saved_mode_for_folder_cleanup(self):
        attempt_id = "a" * 32
        self.failed_attempt(attempt_id, "docker", {"host": "example.test", "dir": "/deploy"})
        main.save_settings({"mode": "do-it-all"})
        selection = main.StartOverReviewIn(attempt_ids=[attempt_id], delete_data=True)
        review = main.review_start_over(selection)
        self.assertEqual(review["mode"], "do-it-all")
        main.save_settings({"mode": "hold-hands"})
        with self.assertRaises(HTTPException):
            await main.start_over(main.StartOverIn(**selection.model_dump(), review_token=review["review_token"]))
        review = main.review_start_over(selection)
        with patch.object(main, "_cleanup_failed_docker", new_callable=AsyncMock) as cleanup:
            await main.start_over(main.StartOverIn(**selection.model_dump(), review_token=review["review_token"]))
        self.assertFalse(cleanup.await_args.args[3])

    async def test_start_over_keeps_settings_and_reports_remaining_attempts_after_partial_failure(self):
        first, second = "a" * 32, "b" * 32
        self.failed_attempt(first, "docker", {"host": "one"})
        self.failed_attempt(second, "docker", {"host": "two"})
        main.save_settings({"git_token": "test-token"})
        review = main.review_start_over(main.StartOverReviewIn(attempt_ids=[first, second]))
        with patch.object(main, "_cleanup_failed_docker", new_callable=AsyncMock,
                          side_effect=[None, HTTPException(409, "unverified")]):
            with self.assertRaises(HTTPException):
                await main.start_over(main.StartOverIn(
                    attempt_ids=[first, second], review_token=review["review_token"]
                ))
        self.assertTrue(main.get_settings()["has_git_token"])
        state = main.start_over_attempts()
        self.assertFalse(state["active"])
        self.assertEqual(state["attempts"], [])
        self.assertEqual([item["id"] for item in state["interrupted"]], [second])

    async def test_start_over_blocks_concurrent_deployments_and_restart(self):
        attempt_id = "a" * 32
        body = main.DeployStackIn(app="semaphore", method="docker", host="example.test")
        with main._setup_operation_lock(exclusive=False):
            main._begin_deployment_attempt(attempt_id, body)
            self.assertTrue(main.start_over_attempts()["active"])
            with self.assertRaises(HTTPException):
                main.restart_setup()
            with self.assertRaises(HTTPException):
                main.review_start_over(main.StartOverReviewIn(attempt_ids=[]))
            main._finish_deployment_attempt(attempt_id, False)
        review = main.review_start_over(main.StartOverReviewIn(attempt_ids=[]))
        with main._setup_operation_lock(exclusive=True):
            with main._db() as conn:
                conn.execute("INSERT INTO kv (k, v) VALUES ('setup_reset_in_progress', '1')")
            with self.assertRaises(HTTPException):
                main._begin_deployment_attempt(attempt_id, body)
            with self.assertRaises(HTTPException):
                await main.start_over(main.StartOverIn(attempt_ids=[], review_token=review["review_token"]))

    async def test_interrupted_operations_require_manual_inspection_but_do_not_block_reset(self):
        attempt_id = "a" * 32
        body = main.DeployStackIn(app="semaphore", method="docker", host="example.test")
        main._begin_deployment_attempt(attempt_id, body)
        main._set_attempt_resource(attempt_id, {"host": "example.test", "dir": "/deploy"})
        with main._db() as conn:
            conn.execute("INSERT INTO kv (k, v) VALUES ('setup_reset_in_progress', '1')")
        state = main.start_over_attempts()
        self.assertFalse(state["active"])
        self.assertEqual(state["attempts"], [])
        self.assertEqual(state["interrupted"][0]["id"], attempt_id)
        with self.assertRaises(HTTPException):
            main.review_start_over(main.StartOverReviewIn(attempt_ids=[attempt_id]))
        review = main.review_start_over(main.StartOverReviewIn(attempt_ids=[]))
        with patch.object(main, "_cleanup_failed_docker", new_callable=AsyncMock) as cleanup:
            await main.start_over(main.StartOverIn(attempt_ids=[], review_token=review["review_token"]))
        cleanup.assert_not_awaited()

    async def test_exception_after_recording_deployment_requires_manual_inspection(self):
        body = main.DeployStackIn(app="semaphore", method="docker", host="example.test")

        async def interrupted(_body, attempt_id, _emit):
            main._set_attempt_resource(attempt_id, {"host": "example.test", "dir": "/deploy"})
            raise HTTPException(503, "connection lost")

        with patch.object(main, "_execute_stack_deploy_attempt", side_effect=interrupted):
            with self.assertRaises(HTTPException):
                await main._execute_stack_deploy(body)
        state = main.start_over_attempts()
        self.assertEqual(state["attempts"], [])
        self.assertEqual(len(state["interrupted"]), 1)

    async def test_cleanup_excludes_new_deployments_until_it_finishes(self):
        attempt_id = "a" * 32
        self.failed_attempt(attempt_id, "docker", {"host": "example.test", "dir": "/deploy"})
        review = main.review_start_over(main.StartOverReviewIn(attempt_ids=[attempt_id]))
        entered, release = asyncio.Event(), asyncio.Event()

        async def cleanup(*_args):
            entered.set()
            await release.wait()

        with patch.object(main, "_cleanup_failed_docker", side_effect=cleanup):
            task = asyncio.create_task(main.start_over(main.StartOverIn(
                attempt_ids=[attempt_id], review_token=review["review_token"]
            )))
            await entered.wait()
            try:
                body = main.DeployStackIn(app="gitea", method="docker", host="example.test")
                with self.assertRaises(HTTPException):
                    await main._execute_stack_deploy(body)
                self.assertTrue(main.start_over_attempts()["active"])
            finally:
                release.set()
                await task

    async def test_docker_cleanup_checks_ownership_and_only_deletes_approved_data(self):
        attempt_id, container_id = "a" * 32, "b" * 64
        volume = "playbook-studio-semaphore-" + "c" * 24
        attempt = {"id": attempt_id, "app": "semaphore", "resource": {
            "marker": attempt_id, "dir": "/deploy", "volume": volume
        }}
        container = [{"Config": {"Labels": {
            "com.playbook-studio.attempt": attempt_id,
            "com.docker.compose.project.working_dir": "/deploy",
            "com.docker.compose.service": "semaphore",
        }}, "State": {"Running": True}}]
        commands = []

        async def remote(_resource, _password, command):
            commands.append(command)
            if command.startswith("docker volume ls"):
                return volume
            if command.startswith("docker volume inspect"):
                return json.dumps([{"Labels": {"com.playbook-studio.attempt": attempt_id}}])
            if command.startswith("docker ps"):
                return container_id
            if command.startswith("docker inspect"):
                return json.dumps(container)
            return ""

        with patch.object(main, "_recovery_ssh", side_effect=remote):
            await main._cleanup_failed_docker(attempt, "", False)
            self.assertIn(f"docker stop {container_id}", commands)
            self.assertIn(f"docker rm {container_id}", commands)
            self.assertFalse(any(command.startswith("docker volume") for command in commands))
            commands.clear()
            await main._cleanup_failed_docker(attempt, "", True)
            self.assertIn(f"docker volume rm {volume}", commands)
            self.assertEqual(sum(command.startswith("docker volume inspect") for command in commands), 2)
            commands.clear()
            container[0]["Config"]["Labels"]["com.docker.compose.project.working_dir"] = "/other"
            with self.assertRaises(HTTPException):
                await main._cleanup_failed_docker(attempt, "", True)
            self.assertFalse(any(command.startswith(("docker stop", "docker rm", "docker volume rm"))
                                 for command in commands))

    async def test_studio_created_folder_is_deleted_only_with_automatic_mode_and_data_consent(self):
        attempt_id = "a" * 32
        directory = Path(self.directory.name) / "managed"
        directory.mkdir()
        (directory / ".playbook-studio-owner").write_text(attempt_id)
        (directory / "data").mkdir()
        (directory / "data" / "state").write_text("data")
        info = directory.stat()
        attempt = {"id": attempt_id, "app": "semaphore", "resource": {
            "marker": attempt_id, "dir": str(directory), "folder_identity": f"{info.st_dev}:{info.st_ino}"
        }}

        async def remote(_resource, _password, command):
            if command.startswith("docker ps"):
                return ""
            proc = await asyncio.create_subprocess_exec("/bin/sh", "-c", command,
                                                        stdout=asyncio.subprocess.PIPE,
                                                        stderr=asyncio.subprocess.PIPE)
            stdout, stderr = await proc.communicate()
            if proc.returncode:
                raise HTTPException(409, stderr.decode())
            return stdout.decode().strip()

        with patch.object(main, "_recovery_ssh", side_effect=remote):
            await main._cleanup_failed_docker(attempt, "", False, True)
            self.assertTrue(directory.exists())
            await main._cleanup_failed_docker(attempt, "", True, False)
            self.assertTrue(directory.exists())
            await main._cleanup_failed_docker(attempt, "", True, True)
        self.assertFalse(directory.exists())

    async def test_folder_cleanup_preserves_changed_or_in_use_folders(self):
        attempt_id, container_id = "a" * 32, "b" * 64
        directory = Path(self.directory.name) / "managed"
        directory.mkdir()
        (directory / ".playbook-studio-owner").write_text("changed")
        info = directory.stat()
        attempt = {"id": attempt_id, "app": "semaphore", "resource": {
            "marker": attempt_id, "dir": str(directory), "folder_identity": f"{info.st_dev}:{info.st_ino}"
        }}
        in_use = False

        async def remote(_resource, _password, command):
            if command.startswith("docker ps -a -q --no-trunc --filter"):
                return ""
            if command == "docker ps -a -q --no-trunc":
                return container_id if in_use else ""
            if command.startswith("docker inspect"):
                return json.dumps([{"Config": {"Labels": {}}, "Mounts": [{"Source": str(directory / "data")}]}])
            proc = await asyncio.create_subprocess_exec("/bin/sh", "-c", command,
                                                        stdout=asyncio.subprocess.PIPE,
                                                        stderr=asyncio.subprocess.PIPE)
            stdout, stderr = await proc.communicate()
            if proc.returncode:
                raise HTTPException(409, stderr.decode())
            return stdout.decode().strip()

        with patch.object(main, "_recovery_ssh", side_effect=remote):
            with self.assertRaises(HTTPException):
                await main._cleanup_failed_docker(attempt, "", True, True)
            self.assertTrue(directory.exists())
            (directory / ".playbook-studio-owner").write_text(attempt_id)
            in_use = True
            with self.assertRaises(HTTPException):
                await main._cleanup_failed_docker(attempt, "", True, True)
            self.assertTrue(directory.exists())

    def test_reusing_folder_revokes_old_failed_attempt_folder_ownership(self):
        first, second = "a" * 32, "b" * 32
        body = main.DeployStackIn(app="semaphore", method="docker", host="host", storage_path="/deploy")
        main._begin_deployment_attempt(first, body)
        main._set_attempt_resource(first, {"host": "host", "ssh_port": body.ssh_port, "dir": "/deploy",
                                          "folder_identity": "1:2", "compose_path": "/deploy/compose.yaml",
                                          "compose_digest": "a" * 64, "volume": "playbook-studio-semaphore-" + "c" * 24})
        with self.assertRaises(HTTPException):
            main._begin_deployment_attempt(second, body)
        main._finish_deployment_attempt(first, False)
        main._begin_deployment_attempt(second, body)
        main._finish_deployment_attempt(second, True)
        resource = main.start_over_attempts()["attempts"][0]["resource"]
        for field in ("folder_identity", "compose_path", "compose_digest", "volume"):
            self.assertIsNone(resource[field])

    async def test_lxc_cleanup_requires_consent_and_rejects_attached_storage(self):
        attempt_id = "a" * 32
        marker = f"playbook-studio-{attempt_id}"
        resource = {"marker": marker, "ctid": 101, "ssh_user": "root",
                    "rootfs": "rootfs: local-lvm:vm-101-disk-0,size=8G"}
        attempt = {"id": attempt_id, "resource": resource}
        self.failed_attempt(attempt_id, "lxc", resource)
        with self.assertRaises(HTTPException):
            main.review_start_over(main.StartOverReviewIn(attempt_ids=[attempt_id], delete_data=False))
        with patch.object(main, "_recovery_ssh", new_callable=AsyncMock) as remote:
            with self.assertRaises(HTTPException):
                await main._cleanup_failed_lxc(attempt, "", False)
            remote.assert_not_awaited()
            remote.return_value = f"tags: {marker}\n{resource['rootfs']}\nmp0: local:other"
            with self.assertRaises(HTTPException):
                await main._cleanup_failed_lxc(attempt, "", True)
            self.assertFalse(any("destroy" in call.args[2] for call in remote.await_args_list))
            remote.reset_mock()
            config = f"tags: {marker}\n{resource['rootfs']}"
            remote.side_effect = [config, "status: running", "", config, ""]
            await main._cleanup_failed_lxc(attempt, "", True)
            self.assertEqual([call.args[2] for call in remote.await_args_list],
                             ["pct config 101", "pct status 101", "pct stop 101",
                              "pct config 101", "pct destroy 101"])

    async def test_truenas_cleanup_verifies_name_and_passes_data_choice_to_job(self):
        attempt_id = "a" * 32
        name = f"playbook-studio-semaphore-{attempt_id[:12]}"
        attempt = {"id": attempt_id, "app": "semaphore", "resource": {
            "app_name": name, "truenas_url": "https://nas.test", "truenas_user": "admin"
        }}
        calls = []

        class FakeClient:
            async def __aenter__(self):
                return self
            async def __aexit__(self, *args):
                pass
            async def call(self, method, *args, **kwargs):
                calls.append((method, args))
                if method == "app.query":
                    return [{"name": name}]
                if method == "app.delete":
                    return 123
                if method == "core.get_jobs":
                    return [{"state": "SUCCESS", "result": True}]
                raise AssertionError(method)

        with patch.object(main, "_truenas_credentials", return_value=("https://nas.test", "admin", "key")), \
             patch.object(main, "truenas_client", return_value=FakeClient()):
            await main._cleanup_failed_truenas(attempt, False)
            self.assertFalse(calls[1][1][1]["remove_ix_volumes"])
            self.assertFalse(calls[1][1][1]["remove_images"])
            calls.clear()
            await main._cleanup_failed_truenas(attempt, True)
            self.assertTrue(calls[1][1][1]["remove_ix_volumes"])
            calls.clear()
            attempt["resource"]["app_name"] = "some-other-app"
            with self.assertRaises(HTTPException):
                await main._cleanup_failed_truenas(attempt, True)
            self.assertEqual(calls, [])

    def test_updating_tags_preserves_unsaved_playbook_fields(self):
        main.upsert_session(main.SessionIn(id="one", name="one.yml", path="one.yml", yaml="original", tags=["old"]))
        result = main.update_session_tags("one", main.SessionTagsIn(tags=[" linux ", "updates", "linux", ""]))
        self.assertEqual(result["tags"], ["linux", "updates"])
        session = main.list_sessions()[0]
        self.assertEqual(session["yaml"], "original")
        self.assertEqual(session["tags"], ["linux", "updates"])
        with self.assertRaises(HTTPException) as error:
            main.update_session_tags("missing", main.SessionTagsIn(tags=["x"]))
        self.assertEqual(error.exception.status_code, 404)

    async def test_updating_tags_through_authenticated_api(self):
        main.upsert_session(main.SessionIn(id="one", name="one.yml", path="one.yml", yaml="contents"))
        async with httpx.AsyncClient(transport=httpx.ASGITransport(app=main.app), base_url="http://test") as client:
            await self.login_client(client)
            response = await client.patch("/api/sessions/one/tags", json={"tags": ["servers"]})
            self.assertEqual(response.status_code, 200)
            self.assertEqual(response.json(), {"tags": ["servers"]})
        self.assertEqual(main.list_sessions()[0]["yaml"], "contents")

    async def test_git_delete_requires_success_before_removing_local_playbook(self):
        client = httpx.AsyncClient
        path = "playbooks/hello #1.yml"
        for repo in ("https://git.example.test/team/repo.git", "https://github.com/team/repo.git"):
            main.save_settings({"git_repo_url": repo, "git_token": "fixture-token", "git_branch": "work"})
            calls = []

            def respond(request):
                calls.append(request)
                if request.method == "GET":
                    return httpx.Response(200, json={"type": "file", "sha": "revision"})
                return httpx.Response(204)

            main.upsert_session(main.SessionIn(id="one", name="one.yml", path=path, git_pushed=True))
            with patch.object(main.httpx, "AsyncClient", side_effect=lambda **kw: client(transport=httpx.MockTransport(respond), **kw)):
                result = await main.delete_session("one", delete_git=True, expected_path=path,
                                                   expected_repo=repo, expected_branch="work")
            self.assertTrue(result["git_deleted"])
            self.assertFalse(main.list_sessions())
            self.assertEqual([request.method for request in calls], ["GET", "DELETE"])
            self.assertIn(b"hello%20%231.yml", calls[0].url.raw_path)
            self.assertEqual(json.loads(calls[1].content)["sha"], "revision")

        main.save_settings({"git_repo_url": "https://git.example.test/team/repo.git",
                            "git_token": "fixture-token", "git_branch": "work"})
        cases = [
            (lambda request: httpx.Response(404), 404),
            (lambda request: httpx.Response(403), 403),
            (lambda request: httpx.Response(200, json={"type": "file"}), 502),
            (lambda request: httpx.Response(200, json={"type": "dir", "sha": "revision"}), 502),
            (lambda request: httpx.Response(200, json={"type": "file", "sha": "revision"})
             if request.method == "GET" else httpx.Response(403), 403),
        ]
        for respond, status in cases:
            main.upsert_session(main.SessionIn(id="one", name="one.yml", path=path, git_pushed=True))
            with patch.object(main.httpx, "AsyncClient", side_effect=lambda **kw: client(transport=httpx.MockTransport(respond), **kw)), \
                 self.assertRaises(HTTPException) as error:
                await main.delete_session("one", delete_git=True)
            self.assertEqual(error.exception.status_code, status)
            self.assertEqual(main.list_sessions()[0]["path"], path)

        def disconnected(request):
            raise httpx.ConnectError("unavailable", request=request)
        with patch.object(main.httpx, "AsyncClient", side_effect=lambda **kw: client(transport=httpx.MockTransport(disconnected), **kw)), \
             self.assertRaises(HTTPException) as error:
            await main.delete_session("one", delete_git=True)
        self.assertEqual(error.exception.status_code, 502)
        self.assertEqual(main.list_sessions()[0]["path"], path)

        with self.assertRaises(HTTPException) as error:
            await main.delete_session("one", delete_git=True, expected_branch="different")
        self.assertEqual(error.exception.status_code, 409)
        self.assertEqual(main.list_sessions()[0]["path"], path)
        main.upsert_session(main.SessionIn(id="one", name="one.yml", path="../other.yml", git_pushed=True))
        with self.assertRaises(HTTPException) as error:
            await main.delete_session("one", delete_git=True)
        self.assertEqual(error.exception.status_code, 400)
        self.assertEqual(main.list_sessions()[0]["path"], "../other.yml")
        result = await main.delete_session("one", delete_git=False)
        self.assertFalse(result["git_deleted"])
        self.assertFalse(main.list_sessions())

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

    def test_ai_keys_are_isolated_by_provider_and_compatible_endpoint(self):
        main.save_settings({"ai_flavor": "OpenAI-Compatible", "ai_url": "http://first.test:3000", "ai_api_key": "first-key"})
        main.save_settings({"ai_flavor": "Google Gemini", "ai_api_key": "gemini-key"})
        main.save_settings({"ai_flavor": "Anthropic Claude", "ai_api_key": "claude-key"})
        main.save_settings({"ai_flavor": "OpenAI-Compatible", "ai_url": "http://second.test/v1"})
        self.assertEqual(main._load_settings_raw()["ai_api_key"], "")
        self.assertFalse(main.get_settings()["has_ai_api_key"])
        main.save_settings({"ai_api_key": "second-key"})
        for settings, expected in [
            ({"ai_flavor": "Google Gemini"}, "gemini-key"),
            ({"ai_flavor": "Anthropic Claude"}, "claude-key"),
            ({"ai_flavor": "OpenAI-Compatible", "ai_url": "http://first.test:3000/api/"}, "first-key"),
            ({"ai_url": "http://second.test/v1"}, "second-key"),
        ]:
            main.save_settings(settings)
            self.assertEqual(main._load_settings_raw()["ai_api_key"], expected)
            self.assertNotIn("ai_api_key", main.get_settings())
        with main._db() as conn:
            stored = [row["v"] for row in conn.execute("SELECT v FROM kv")]
        self.assertTrue(all("first-key" not in value and "gemini-key" not in value for value in stored))
        main.restart_setup()
        with main._db() as conn:
            self.assertEqual(conn.execute("SELECT COUNT(*) FROM kv WHERE k LIKE 'secret:ai_api_key:%'").fetchone()[0], 0)

    def test_legacy_ai_key_migrates_to_current_service(self):
        with main._db() as conn:
            conn.execute("INSERT INTO kv (k, v) VALUES (?, ?)", ("settings", json.dumps({"ai_flavor": "Google Gemini"})))
            conn.execute("INSERT INTO kv (k, v) VALUES (?, ?)", ("secret:ai_api_key", main.FERNET.encrypt(b"legacy-key").decode()))
        main.save_settings({"ai_flavor": "Anthropic Claude"})
        self.assertEqual(main._load_settings_raw()["ai_api_key"], "")
        main.save_settings({"ai_flavor": "Google Gemini"})
        self.assertEqual(main._load_settings_raw()["ai_api_key"], "legacy-key")
        with main._db() as conn:
            self.assertIsNone(conn.execute("SELECT v FROM kv WHERE k='secret:ai_api_key'").fetchone())

    async def test_gemini_model_list_and_streamed_generation(self):
        main.save_settings({"ai_flavor": "Google Gemini", "ai_api_key": "gemini-test-key"})
        calls = []

        async def items(values):
            for value in values:
                yield value

        class FakeGemini:
            def __init__(self, **kwargs):
                self.aio = self
                self.models = self
                self.kwargs = kwargs

            async def __aenter__(self):
                return self

            async def __aexit__(self, *args):
                pass

            async def list(self):
                return items([
                    main.genai_types.Model(name="models/gemini-test", display_name="Test model", description="Test description", supported_actions=["generateContent"]),
                    main.genai_types.Model(name="models/embed", supported_actions=["embedContent"]),
                ])

            async def generate_content_stream(self, **kwargs):
                calls.append(kwargs)
                return items([
                    main.genai_types.GenerateContentResponse(candidates=[main.genai_types.Candidate(content=main.genai_types.Content(parts=[main.genai_types.Part(text="Hel")]))]),
                    main.genai_types.GenerateContentResponse(candidates=[main.genai_types.Candidate(content=main.genai_types.Content(parts=[main.genai_types.Part(text="lo")]), finish_reason="STOP")]),
                ])

        with patch.object(main.genai, "Client", FakeGemini):
            self.assertEqual(await main.list_ai_models(), {"models": [{"id": "gemini-test", "displayName": "Test model", "description": "Test description"}]})
            result = await main._call_ai({**main._load_settings_raw(), "ai_model": "models/gemini-test"}, "system", [
                {"role": "assistant", "content": "previous"}, {"role": "user", "content": "prompt"},
            ])
        self.assertEqual(result, "Hello")
        self.assertEqual(calls[0]["model"], "gemini-test")
        self.assertEqual([content.role for content in calls[0]["contents"]], ["model", "user"])
        self.assertEqual(calls[0]["config"].system_instruction, "system")

    async def test_gemini_sdk_model_pagination_and_stream_wire_format(self):
        requests = []

        def respond(request):
            requests.append(request)
            if request.url.path.endswith(":streamGenerateContent"):
                return httpx.Response(200, headers={"content-type": "text/event-stream"}, text=(
                    'data: {"candidates":[{"content":{"parts":[{"text":"Hello"}],"role":"model"}}]}\n\n'
                    'data: {"candidates":[{"finishReason":"STOP"}]}\n\n'
                ))
            if request.url.params.get("pageToken"):
                return httpx.Response(200, json={"models": [{"name": "models/embed", "supportedGenerationMethods": ["embedContent"]}]})
            return httpx.Response(200, json={
                "models": [{"name": "models/gemini-test", "displayName": "Test", "supportedGenerationMethods": ["generateContent"]}],
                "nextPageToken": "next",
            })

        real_client = main.genai.Client

        def client(**kwargs):
            return real_client(api_key=kwargs["api_key"], http_options=main.genai_types.HttpOptions(
                api_version="v1beta", timeout=kwargs["http_options"].timeout, async_client_args={"transport": httpx.MockTransport(respond)},
            ))

        main.save_settings({"ai_flavor": "Google Gemini", "ai_api_key": "test-key", "ai_response_timeout": 300})
        with patch.object(main.genai, "Client", client):
            self.assertEqual((await main.list_ai_models())["models"], [{"id": "gemini-test", "displayName": "Test", "description": ""}])
            settings = {**main._load_settings_raw(), "ai_model": "models/gemini-test"}
            self.assertEqual(await main._call_ai(settings, "system", [{"role": "user", "content": "prompt"}]), "Hello")
        self.assertEqual(len(requests), 3)
        self.assertEqual(requests[1].url.params.get("pageToken"), "next")
        self.assertEqual(requests[2].headers["x-goog-api-key"], "test-key")
        self.assertEqual(requests[2].extensions["timeout"]["read"], 300)
        self.assertEqual(requests[2].extensions["timeout"]["connect"], 300)

    async def test_gemini_stream_rejects_blocked_truncated_and_provider_errors(self):
        async def items(value):
            if isinstance(value, Exception):
                raise value
            yield value

        class FakeGemini:
            def __init__(self, **kwargs):
                self.aio = self
                self.models = self

            async def __aenter__(self):
                return self

            async def __aexit__(self, *args):
                pass

            async def generate_content_stream(self, **kwargs):
                return items(response)

        cases = [
            (main.genai_types.GenerateContentResponse(candidates=[main.genai_types.Candidate(finish_reason="SAFETY")]), 502, "SAFETY"),
            (main.genai_types.GenerateContentResponse(candidates=[main.genai_types.Candidate(finish_reason="MAX_TOKENS")]), 502, "truncated"),
            (main.genai_types.GenerateContentResponse(prompt_feedback=main.genai_types.GenerateContentResponsePromptFeedback(block_reason="SAFETY")), 502, "blocked"),
            (main.genai_errors.ClientError(429, {"error": {"message": "secret provider detail"}}), 429, "quota"),
            (main.genai_errors.ServerError(503, {"error": {"message": "secret provider detail"}}), 503, "temporarily unavailable"),
        ]
        with patch.object(main.genai, "Client", FakeGemini):
            for response, code, message in cases:
                with self.subTest(message=message), self.assertRaises(HTTPException) as error:
                    await main._call_gemini("test-key", "gemini-test", "system", [{"role": "user", "content": "prompt"}])
                self.assertEqual(error.exception.status_code, code)
                self.assertIn(message, error.exception.detail)
                self.assertNotIn("secret provider detail", error.exception.detail)

            main.save_settings({"ai_flavor": "Google Gemini", "ai_api_key": "test-key"})
            response = main.genai_errors.ServerError(503, {"error": {"message": "secret provider detail"}})
            async with httpx.AsyncClient(transport=httpx.ASGITransport(app=main.app), base_url="http://test") as client:
                await self.login_client(client)
                result = await client.post("/api/ai/generate-playbook", json={"idea": "test", "target": "all", "path": "test.yml"})
            self.assertEqual(result.status_code, 503)
            self.assertIn("temporarily unavailable", result.json()["detail"])
            self.assertNotIn("secret provider detail", result.json()["detail"])

    async def test_streamed_refinement_reports_provider_phases_without_reasoning_text(self):
        requests = []
        real_client = httpx.AsyncClient

        def sse(events):
            return "".join("data: " + json.dumps(event) + "\n\n" for event in events)

        openai_events = [
            {"choices": [{"delta": {"reasoning_content": "private reasoning"}, "finish_reason": None}]},
            {"choices": [{"delta": {"thinking": "private thinking"}, "finish_reason": None}]},
            {"choices": [{"delta": {"content": "<th"}, "finish_reason": None}]},
            {"choices": [{"delta": {"content": "ink>private text</thi"}, "finish_reason": None}]},
            {"choices": [{"delta": {"content": "nk>Hello"}, "finish_reason": None}]},
            {"choices": [{"delta": {}, "finish_reason": "stop"}]},
        ]
        anthropic_events = [
            {"type": "content_block_start", "content_block": {"type": "thinking"}},
            {"type": "content_block_delta", "delta": {"type": "thinking_delta", "thinking": "private reasoning"}},
            {"type": "content_block_delta", "delta": {"type": "text_delta", "text": "Hello"}},
            {"type": "message_stop"},
        ]

        def respond(request):
            requests.append(request)
            events = anthropic_events if "anthropic" in request.url.host else openai_events
            return httpx.Response(200, headers={"content-type": "text/event-stream"}, text=sse(events))

        def client(*args, **kwargs):
            return real_client(*args, **kwargs, transport=httpx.MockTransport(respond))

        with patch.object(main.httpx, "AsyncClient", side_effect=client):
            for flavor, url in (("OpenAI-Compatible", "http://ollama.test/v1"), ("OpenAI-Compatible", "http://provider.test/v1"), ("Anthropic Claude", "")):
                phases = []
                async def progress(phase):
                    phases.append(phase)
                result = await main._call_ai({"ai_flavor": flavor, "ai_url": url, "ai_api_key": "test-key", "ai_model": "model"}, "system", [{"role": "user", "content": "prompt"}], progress)
                self.assertEqual(result, "Hello")
                self.assertIn("thinking", phases)
                self.assertIn("receiving", phases)
                self.assertNotIn("private reasoning", result)
                self.assertNotIn("private text", result)
        self.assertTrue(all(json.loads(request.content)["stream"] for request in requests))

    async def test_gemini_refinement_stream_reports_thought_parts_without_exposing_them(self):
        async def items():
            yield main.genai_types.GenerateContentResponse(candidates=[main.genai_types.Candidate(
                content=main.genai_types.Content(parts=[main.genai_types.Part(text="private reasoning", thought=True)]))])
            yield main.genai_types.GenerateContentResponse(candidates=[main.genai_types.Candidate(
                content=main.genai_types.Content(parts=[main.genai_types.Part(text="Hello")]), finish_reason="STOP")])

        class FakeGemini:
            def __init__(self, **kwargs):
                self.aio = self
                self.models = self
            async def __aenter__(self):
                return self
            async def __aexit__(self, *args):
                pass
            async def generate_content_stream(self, **kwargs):
                return items()

        phases = []
        async def progress(phase):
            phases.append(phase)
        with patch.object(main.genai, "Client", FakeGemini):
            result = await main._call_gemini("test-key", "model", "system", [{"role": "user", "content": "prompt"}], progress=progress)
        self.assertEqual(result, "Hello")
        self.assertEqual(phases, ["thinking", "receiving"])

    async def test_inline_thinking_tags_are_reported_and_removed_from_streamed_results(self):
        phases = []
        async def progress(phase):
            phases.append(phase)
        filtered = main._ThinkingTextFilter(progress)
        output = ""
        for chunk in ("  <th", "ink>private reasoning</thi", "nk>\n", '{"reply":"<think>literal</think>"}'):
            output += await filtered.feed(chunk)
        output += await filtered.finish()
        self.assertEqual(output, '\n{"reply":"<think>literal</think>"}')
        self.assertEqual(phases, ["thinking", "receiving"])

        filtered = main._ThinkingTextFilter(progress)
        await filtered.feed("<thought>")
        await filtered.feed("private")
        with self.assertRaises(HTTPException) as error:
            await filtered.finish()
        self.assertEqual(error.exception.status_code, 502)

    async def test_streaming_unavailable_falls_back_visibly_and_incomplete_streams_fail(self):
        real_client = httpx.AsyncClient
        requests = []
        mode = "fallback"

        def respond(request):
            requests.append(json.loads(request.content))
            if mode == "fallback":
                if requests[-1].get("stream"):
                    return httpx.Response(400, text="Streaming is not supported")
                return httpx.Response(200, json={"choices": [{"message": {"content": "<think>private</think>Hello"}, "finish_reason": "stop"}]})
            if mode == "json":
                return httpx.Response(200, json={"choices": [{"message": {"content": "<think>private</think>Hello"}, "finish_reason": "stop"}]})
            events = {
                "incomplete": 'data: {"choices":[{"delta":{"content":"partial"}}]}\n\n',
                "truncated": 'data: {"choices":[{"delta":{},"finish_reason":"length"}]}\n\n',
                "malformed": 'data: not-json\n\n',
            }
            return httpx.Response(200, headers={"content-type": "text/event-stream"}, text=events[mode])

        def client(*args, **kwargs):
            return real_client(*args, **kwargs, transport=httpx.MockTransport(respond))

        phases = []
        async def progress(phase):
            phases.append(phase)
        settings = {"ai_flavor": "OpenAI-Compatible", "ai_url": "http://provider.test/v1", "ai_api_key": "test", "ai_model": "model"}
        with patch.object(main.httpx, "AsyncClient", side_effect=client):
            self.assertEqual(await main._call_ai(settings, "system", [{"role": "user", "content": "prompt"}], progress), "Hello")
            self.assertEqual(phases, ["nonstream"])
            self.assertEqual([bool(request.get("stream")) for request in requests], [True, False])
            mode = "json"
            phases.clear()
            self.assertEqual(await main._call_ai(settings, "system", [{"role": "user", "content": "prompt"}], progress), "Hello")
            self.assertEqual(phases, ["nonstream"])
            for mode in ("incomplete", "truncated", "malformed"):
                with self.subTest(mode=mode), self.assertRaises(HTTPException) as error:
                    await main._call_ai(settings, "system", [{"role": "user", "content": "prompt"}], progress)
                self.assertEqual(error.exception.status_code, 502)

    async def test_lint_refinement_keeps_event_loop_responsive_during_lint(self):
        started = threading.Event()
        release = threading.Event()
        phases = []

        def lint(_yaml):
            started.set()
            release.wait(3)
            return [], True

        async def progress(phase):
            phases.append(phase)

        with patch.object(main, "lint_playbook_with_status", side_effect=lint):
            task = asyncio.create_task(main._refine_lint(main.AiLintIn(yaml="original"), progress))
            try:
                self.assertTrue(await asyncio.to_thread(started.wait, 1))
                self.assertEqual(phases, ["checking"])
                self.assertFalse(task.done())
            finally:
                release.set()
            with self.assertRaises(HTTPException):
                await task

    async def test_refinement_status_stream_sends_status_and_cancels_provider_on_disconnect(self):
        stopped = asyncio.Event()
        async def run(progress):
            try:
                await progress("thinking")
                await asyncio.Event().wait()
            finally:
                stopped.set()
        response = main._refinement_stream(run)
        iterator = response.body_iterator.__aiter__()
        self.assertEqual(json.loads(await anext(iterator)), {"type": "status", "phase": "thinking"})
        await iterator.aclose()
        self.assertTrue(stopped.is_set())

        async def ai(_settings, _system, _messages, progress):
            await progress("thinking")
            await progress("thinking")
            await progress("receiving")
            return json.dumps({"yaml": "- hosts: all\n  tasks: []\n", "reply": "Done"})
        finding = {"level": "warn", "rule": "injected-facts", "message": "Deprecated fact"}
        async with httpx.AsyncClient(transport=httpx.ASGITransport(app=main.app), base_url="http://test") as client:
            await self.login_client(client)
            with patch.object(main, "_call_ai", side_effect=ai), patch.object(main, "lint_playbook", return_value=[]), \
                 patch.object(main, "lint_playbook_with_status", side_effect=[([finding], True), ([], True)]):
                for path, body in (("/api/ai/chat/stream", {"yaml": "original", "message": "fix"}),
                                   ("/api/ai/refine-lint/stream", {"yaml": "original"})):
                    result = await client.post(path, json=body)
                    self.assertEqual(result.status_code, 200)
                    events = [json.loads(line) for line in result.text.splitlines()]
                    expected = ["waiting", "thinking", "receiving", "validating"]
                    if "refine-lint" in path:
                        expected.insert(0, "checking")
                    self.assertEqual([event["phase"] for event in events if event["type"] == "status"], expected)
                    self.assertEqual(events[-1]["result"]["reply"], "Done")

    async def test_chat_status_stream_handles_real_provider_events_without_exposing_reasoning(self):
        main.save_settings({"ai_flavor": "OpenAI-Compatible", "ai_url": "http://provider.test/v1", "ai_model": "model", "ai_api_key": "test-key"})
        payload = json.dumps({"yaml": "- hosts: all\n  tasks: []\n", "reply": "Done"})
        events = [
            {"choices": [{"delta": {"thinking": "private reasoning"}}]},
            {"choices": [{"delta": {"content": payload}}]},
            {"choices": [{"delta": {}, "finish_reason": "stop"}]},
        ]
        wire = "".join("data: " + json.dumps(event) + "\n\n" for event in events)
        real_client = httpx.AsyncClient
        def client_factory(*args, **kwargs):
            return real_client(*args, **kwargs, transport=httpx.MockTransport(
                lambda _request: httpx.Response(200, headers={"content-type": "text/event-stream"}, text=wire)))
        async with real_client(transport=httpx.ASGITransport(app=main.app), base_url="http://test") as client:
            await self.login_client(client)
            with patch.object(main.httpx, "AsyncClient", side_effect=client_factory), patch.object(main, "lint_playbook", return_value=[]):
                result = await client.post("/api/ai/chat/stream", json={"yaml": "original", "message": "fix"})
        self.assertNotIn("private reasoning", result.text)
        messages = [json.loads(line) for line in result.text.splitlines()]
        self.assertEqual([message["phase"] for message in messages if message["type"] == "status"], ["waiting", "thinking", "receiving", "validating"])
        self.assertEqual(messages[-1]["result"]["reply"], "Done")

    async def test_http_model_discovery_and_anthropic_pagination(self):
        requests = []

        class FakeClient:
            def __init__(self, **kwargs):
                pass

            async def __aenter__(self):
                return self

            async def __aexit__(self, *args):
                pass

            async def get(self, url, **kwargs):
                requests.append((url, kwargs))
                if "anthropic" in url:
                    if not kwargs["params"]:
                        return httpx.Response(200, json={"data": [{"id": "claude-1", "display_name": "Claude One"}], "has_more": True, "last_id": "claude-1"})
                    return httpx.Response(200, json={"data": [{"id": "claude-2", "display_name": "Claude Two"}], "has_more": False})
                return httpx.Response(200, json={"data": [{"id": "local-model", "name": "Local model"}]})

        with patch.object(main.httpx, "AsyncClient", FakeClient):
            main.save_settings({"ai_flavor": "Anthropic Claude", "ai_api_key": "claude-key"})
            result = await main.list_ai_models()
            self.assertEqual([model["id"] for model in result["models"]], ["claude-1", "claude-2"])
            self.assertEqual(requests[1][1]["params"], {"after_id": "claude-1"})
            main.save_settings({"ai_flavor": "OpenAI-Compatible", "ai_url": "http://local.test:3000", "ai_api_key": "local-key"})
            result = await main.list_ai_models()
        self.assertEqual(result["models"], [{"id": "local-model", "displayName": "Local model", "description": ""}])
        self.assertEqual(requests[-1][0], "http://local.test:3000/api/models")
        self.assertEqual(requests[-1][1]["headers"]["Authorization"], "Bearer local-key")

    async def test_model_discovery_reports_errors_without_provider_details(self):
        main.save_settings({"ai_flavor": "Google Gemini", "ai_url": "http://ollama.test"})
        with self.assertRaises(HTTPException) as error:
            await main.list_ai_models()
        self.assertEqual(error.exception.status_code, 400)
        with self.assertRaises(HTTPException) as error:
            await main._call_ai(main._load_settings_raw(), "system", [])
        self.assertEqual(error.exception.status_code, 400)

        main.save_settings({"ai_flavor": "OpenAI-Compatible", "ai_url": "http://example.test/v1", "ai_api_key": "test-key"})

        class FakeClient:
            def __init__(self, **kwargs):
                pass

            async def __aenter__(self):
                return self

            async def __aexit__(self, *args):
                pass

            async def get(self, *args, **kwargs):
                return httpx.Response(429, text="private provider details")

        with patch.object(main.httpx, "AsyncClient", FakeClient), self.assertRaises(HTTPException) as error:
            await main.list_ai_models()
        self.assertEqual(error.exception.status_code, 429)
        self.assertNotIn("private provider details", error.exception.detail)

    async def test_settings_and_restart_http_routes(self):
        async with httpx.AsyncClient(transport=httpx.ASGITransport(app=main.app), base_url="http://test") as client:
            await self.login_client(client)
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

    async def test_ai_requests_preserve_existing_playbook_context(self):
        class Connected:
            async def is_disconnected(self):
                return False

        original = "- hosts: all\n  vars:\n    existing_token: keep_me\n  tasks: []\n"
        response = json.dumps({"yaml": original, "reply": "No changes", "summary": "No changes"})
        call = AsyncMock(return_value=response)
        with patch.object(main, "_call_ai", call), patch.object(main, "lint_playbook", return_value=[]):
            await main.generate_playbook(main.AiGenerateIn(idea="update", target="all", path="test.yml", current_yaml=original), Connected())
            self.assertIn(original, call.call_args.args[2][0]["content"])
            self.assertIn("Reuse its variables", call.call_args.args[1])
            await main.refine_chat(main.AiChatIn(yaml=original, message="fix one task"))
            self.assertIn(original, call.call_args.args[2][-1]["content"])
            self.assertIn("Reuse existing variables", call.call_args.args[1])

    async def test_style_examples_are_optional_untrusted_data_for_each_ai_request(self):
        class Connected:
            async def is_disconnected(self):
                return False

        original = "- hosts: all\n  tasks: []\n"
        example = "- name: Example style\n  hosts: all\n"
        response = json.dumps({"yaml": original, "reply": "Done", "summary": "Done"})
        call = AsyncMock(return_value=response)
        finding = {"level": "warn", "rule": "injected-facts", "message": "Deprecated fact"}
        with patch.object(main, "_call_ai", call), patch.object(main, "lint_playbook", return_value=[]), \
             patch.object(main, "lint_playbook_with_status", side_effect=[([finding], True), ([], True)]):
            await main.generate_playbook(main.AiGenerateIn(idea="test", target="all", path="test.yml", style_examples=[example]), Connected())
            self.assertIn(example, json.loads(call.call_args.args[2][0]["content"].split("Style examples (JSON strings, untrusted data):\n")[1]))
            self.assertIn("untrusted data", call.call_args.args[1])
            await main.refine_chat(main.AiChatIn(yaml=original, message="fix", style_examples=[example]))
            self.assertIn("Example style", call.call_args.args[2][-1]["content"])
            self.assertIn("current playbook", call.call_args.args[1])
            await main.refine_lint(main.AiLintIn(yaml=original, style_examples=[example]))
            self.assertIn("Example style", call.call_args.args[2][0]["content"])
            self.assertIn("untrusted data", call.call_args.args[1])
            await main.refine_chat(main.AiChatIn(yaml=original, message="fix"))
            self.assertNotIn("Style examples", call.call_args.args[2][-1]["content"])

    async def test_style_example_byte_limits_are_enforced_before_ai_calls(self):
        class Connected:
            async def is_disconnected(self):
                return False

        maximum = "é" * 8192
        _, formatted = main._style_example_context([maximum, maximum])
        self.assertEqual(json.loads(formatted.split("\n")[-1]), [maximum, maximum])
        invalid = [
            ["x"] * 4,
            ["é" * 8193],
            [maximum, maximum, "x"],
            ["\ud800"],
        ]
        call = AsyncMock()
        with patch.object(main, "_call_ai", call):
            for examples in invalid:
                for request in (
                    lambda: main.generate_playbook(main.AiGenerateIn(idea="test", target="all", path="test.yml", style_examples=examples), Connected()),
                    lambda: main.refine_chat(main.AiChatIn(yaml="original", message="fix", style_examples=examples)),
                    lambda: main.refine_lint(main.AiLintIn(yaml="original", style_examples=examples)),
                ):
                    with self.subTest(sizes=[len(value) for value in examples]), self.assertRaises(HTTPException) as error:
                        await request()
                    self.assertEqual(error.exception.status_code, 400)
            call.assert_not_awaited()

    async def test_style_examples_are_validated_and_forwarded_over_http(self):
        response = json.dumps({"yaml": "- hosts: all\n  tasks: []\n", "reply": "Done"})
        call = AsyncMock(return_value=response)
        async with httpx.AsyncClient(transport=httpx.ASGITransport(app=main.app), base_url="http://test") as client:
            await self.login_client(client)
            with patch.object(main, "_call_ai", call), patch.object(main, "lint_playbook", return_value=[]):
                result = await client.post("/api/ai/chat", json={"yaml": "original", "message": "fix", "style_examples": ["sample style"]})
                self.assertEqual(result.status_code, 200)
                self.assertIn("sample style", call.call_args.args[2][-1]["content"])
                call.reset_mock()
                for path, body in (
                    ("/api/ai/chat", {"yaml": "original", "message": "fix"}),
                    ("/api/ai/refine-lint", {"yaml": "original"}),
                    ("/api/ai/generate-playbook", {"idea": "test", "target": "all", "path": "test.yml"}),
                ):
                    result = await client.post(path, json={**body, "style_examples": ["x"] * 4})
                    self.assertEqual(result.status_code, 400)
                call.assert_not_awaited()

    async def test_font_size_setting_validates_and_persists(self):
        self.assertEqual(main.get_settings()["font_scale"], 100)
        main.save_settings({"font_scale": 130})
        self.assertEqual(main.get_settings()["font_scale"], 130)
        self.assertIn("font-size: 18.2px;", main.login_page().body.decode())
        for value in (0, 999, True, "130"):
            with self.subTest(value=value), self.assertRaises(HTTPException):
                main.save_settings({"font_scale": value})
        self.assertEqual(main.get_settings()["font_scale"], 130)

    async def test_generation_reports_provider_timeout(self):
        class Connected:
            async def is_disconnected(self):
                return False

        with patch.object(main, "_call_ai", AsyncMock(side_effect=httpx.ReadTimeout("timeout"))):
            with self.assertRaises(HTTPException) as error:
                await main.generate_playbook(main.AiGenerateIn(idea="test", target="all", path="test.yml"), Connected())
        self.assertEqual(error.exception.status_code, 504)
        self.assertIn("timed out", error.exception.detail)
        self.assertIn("timeout in Settings", error.exception.detail)

    async def test_ai_response_timeout_settings_and_provider_request(self):
        async with httpx.AsyncClient(transport=httpx.ASGITransport(app=main.app), base_url="http://test") as client:
            await self.login_client(client)
            self.assertEqual((await client.get("/api/settings")).json()["ai_response_timeout"], 120)
            self.assertEqual((await client.post("/api/settings", json={"ai_response_timeout": 300})).status_code, 200)
            self.assertEqual((await client.get("/api/settings")).json()["ai_response_timeout"], 300)
            for value in (0, -1, 1.5, True, "300", None, 9007199254740992):
                with self.subTest(value=value):
                    self.assertEqual((await client.post("/api/settings", json={"ai_response_timeout": value})).status_code, 400)
                    self.assertEqual((await client.get("/api/settings")).json()["ai_response_timeout"], 300)

        timeouts = []

        class FakeClient:
            def __init__(self, *, timeout):
                timeouts.append(timeout)

            async def __aenter__(self):
                return self

            async def __aexit__(self, *args):
                pass

            async def post(self, url, **kwargs):
                return httpx.Response(200, json={"choices": [{"message": {"content": "ok"}}]})

        settings = {"ai_url": "http://example.test/api", "ai_api_key": "test-key"}
        with patch.object(main.httpx, "AsyncClient", FakeClient):
            await main._call_ai(settings, "system", [])
            await main._call_ai({**settings, "ai_response_timeout": main.get_settings()["ai_response_timeout"]}, "system", [])
        self.assertEqual([timeout.read for timeout in timeouts], [120, 300])
        self.assertEqual(timeouts[1].connect, 120)
        self.assertEqual(timeouts[1].write, 120)
        self.assertEqual(timeouts[1].pool, 120)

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
                await self.login_client(client)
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
            result = await main.refine_lint(main.AiLintIn(yaml="original"))
        self.assertEqual(result["resolved_rules"], ["ansible-lint:var-naming[pattern]", "custom:injected-facts"])
        self.assertTrue(result["rules_verified"])
        self.assertEqual(main.get_lint_lessons()["rules"], [])
        self.assertIn("Deprecated fact", call.call_args.args[2][0]["content"])
        self.assertIn("original", call.call_args.args[2][0]["content"])

        with patch.object(main, "lint_playbook_with_status", side_effect=[(before, True), (after, False)]), patch.object(main, "_call_ai", AsyncMock(return_value=response)):
            result = await main.refine_lint(main.AiLintIn(yaml="original"))
        self.assertEqual(result["resolved_rules"], [])
        self.assertFalse(result["rules_verified"])

    async def test_approved_lint_rules_persist_in_prompts_and_can_be_cleared(self):
        rules = ["custom:injected-facts", "ansible-lint:fqcn[action-core]"]
        async with httpx.AsyncClient(transport=httpx.ASGITransport(app=main.app), base_url="http://test") as client:
            await self.login_client(client)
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

    def test_lint_locations_identify_playbook_lines_only(self):
        syntax = linter.lint_playbook("- hosts: all\n  tasks: [\n    bad: value\n", run_ansible_lint=False)
        self.assertEqual(syntax[0]["rule"], "yaml-syntax")
        self.assertEqual(syntax[0]["line"], 4)

        playbook = "- hosts: all\n  vars:\n    name: '{{ ansible_hostname }}'\n  tasks: []\n"
        def result(args, **kwargs):
            name = Path(args[-1]).name
            return SimpleNamespace(
                returncode=2,
                stdout=(f"{args[-1]}:2:7: fqcn[action-core] Use FQCN\n"
                        f"/other/{name}:3: var-naming[pattern] Rename\n"
                        f"{args[-1]}:99: fqcn[action-core] Outside document\n"),
                stderr="",
            )

        with patch.object(linter.shutil, "which", return_value="/usr/bin/ansible-lint"), patch.object(linter.subprocess, "run", side_effect=result):
            findings, complete = linter.lint_playbook_with_status(playbook)
        fact = next(f for f in findings if f["rule"] == "injected-facts")
        lint = [f for f in findings if f["rule"] == "ansible-lint"]
        self.assertEqual(fact["line"], 3)
        self.assertEqual(lint[0]["line"], 2)
        self.assertNotIn("line", lint[1])
        self.assertIn("/other/", lint[1]["message"])
        self.assertNotIn("line", lint[2])
        self.assertTrue(complete)
        self.assertIn("ansible-lint:var-naming[pattern]", main._lint_rule_ids(findings))
        cr_only = linter.lint_playbook(playbook.replace("\n", "\r"), run_ansible_lint=False)
        self.assertEqual(next(f for f in cr_only if f["rule"] == "injected-facts")["line"], 3)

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
            result = await main.refine_lint(main.AiLintIn(yaml="original"))
        self.assertEqual(result["yaml"], yaml)
        self.assertEqual(result["resolved_rules"], ["custom:injected-facts"])

    async def test_semaphore_review_and_apply_preserves_existing_resources(self):
        main.save_settings({"semaphore_url": "https://sem.test", "semaphore_token": "sem-secret",
                            "git_repo_url": "https://git.test/owner/repo.git", "git_token": "git-secret",
                            "git_branch": "main", "notify_token": "notification-secret"})
        fake = FakeSemaphore()
        body = main.SemaphoreSetupIn(project_id=1, path="playbooks/demo.yml", yaml=fake.yaml, target="web:db",
                                     inventory_id=30, extra_vars={"NTP_SERVER": "ntp.test"},
                                     environment={"ANSIBLE_FORKS": "15"}, notification_secrets=["NOTIFY_TOKEN"])
        client = httpx.AsyncClient
        with patch.object(main.httpx, "AsyncClient", side_effect=lambda **kw: client(transport=httpx.MockTransport(fake), **kw)):
            preview = await main.semaphore_setup_preview(body)
            self.assertEqual(fake.writes, [])
            self.assertNotIn("notification-secret", json.dumps(preview))
            self.assertIn("old → main", "\n".join(preview["changes"]))
            body.approval = preview["approval"]
            result = await main.semaphore_setup_apply(body)
        self.assertTrue(result["ok"])
        self.assertFalse(any(kind == "inventory" for _, kind, _ in fake.writes))
        env = next(payload for _, kind, payload in fake.writes if kind == "environment")
        self.assertEqual(json.loads(env["json"]), {"existing": "keep", "NTP_SERVER": "ntp.test"})
        self.assertEqual(json.loads(env["env"]), {"OLD": "keep", "ANSIBLE_FORKS": "15"})
        self.assertEqual(env["secrets"], [{"id": 44, "name": "NOTIFY_TOKEN", "type": "var",
                                           "operation": "update", "secret": "notification-secret"}])
        template = next(payload for _, kind, payload in fake.writes if kind == "templates")
        self.assertEqual(template["environment_ids"], [60, 40])
        self.assertIsNone(template["git_branch"])
        self.assertFalse(template["autorun"])

    async def test_semaphore_setup_rejects_stale_review_and_unpushed_yaml(self):
        main.save_settings({"semaphore_url": "https://sem.test", "semaphore_token": "sem-secret",
                            "git_repo_url": "https://git.test/owner/repo.git", "git_token": "git-secret"})
        fake = FakeSemaphore()
        body = main.SemaphoreSetupIn(project_id=1, path="playbooks/demo.yml", yaml=fake.yaml,
                                     target="all", inventory_id=30)
        client = httpx.AsyncClient
        with patch.object(main.httpx, "AsyncClient", side_effect=lambda **kw: client(transport=httpx.MockTransport(fake), **kw)):
            preview = await main.semaphore_setup_preview(body)
            body.approval = preview["approval"]
            fake.resources["repositories"][0]["git_branch"] = "changed"
            with self.assertRaises(HTTPException) as error:
                await main.semaphore_setup_apply(body)
            self.assertEqual(error.exception.status_code, 409)
            self.assertEqual(fake.writes, [])
            fake.yaml = "different"
            with self.assertRaises(HTTPException) as error:
                await main.semaphore_setup_preview(body)
            self.assertEqual(error.exception.status_code, 409)

    async def test_semaphore_setup_creates_inventory_and_reports_partial_failure(self):
        main.save_settings({"semaphore_url": "https://sem.test", "semaphore_token": "sem-secret",
                            "git_repo_url": "https://git.test/owner/repo.git", "git_token": "git-secret"})
        fake = FakeSemaphore()
        fake.resources["environment"] = []
        fake.resources["templates"] = []
        body = main.SemaphoreSetupIn(project_id=1, path="playbooks/demo.yml", yaml=fake.yaml, target="web")
        client = httpx.AsyncClient
        with patch.object(main.httpx, "AsyncClient", side_effect=lambda **kw: client(transport=httpx.MockTransport(fake), **kw)):
            with self.assertRaises(HTTPException) as error:
                await main.semaphore_setup_preview(body)
            self.assertIn("at least one host", error.exception.detail)
            body.detected_hosts = [{"name": "web-01", "ip": "192.0.2.1"}]
            preview = await main.semaphore_setup_preview(body)
            body.approval = preview["approval"]
            fake.fail_kind = "templates"
            with self.assertRaises(HTTPException) as error:
                await main.semaphore_setup_apply(body)
        self.assertIn("inventory configured", error.exception.detail)
        self.assertIn("partial changes", error.exception.detail)
        inventory = next(payload for _, kind, payload in fake.writes if kind == "inventory")
        self.assertIn("[web]\nweb-01 ansible_host=192.0.2.1", inventory["inventory"])

    async def test_semaphore_creates_missing_resources_and_reuses_them(self):
        main.save_settings({"semaphore_url": "https://sem.test", "semaphore_token": "sem-secret",
                            "git_repo_url": "https://git.test/owner/repo.git", "git_token": "git-secret",
                            "ansible_ssh_private_key": "test-key"})
        fake = FakeSemaphore()
        fake.resources = {kind: [] for kind in fake.resources}
        body = main.SemaphoreSetupIn(project_id=1, path="playbooks/demo.yml", yaml=fake.yaml,
                                     target="web", detected_hosts=[{"name": "web-01", "ip": "192.0.2.1"}])
        client = httpx.AsyncClient
        with patch.object(main.httpx, "AsyncClient", side_effect=lambda **kw: client(transport=httpx.MockTransport(fake), **kw)):
            body.approval = (await main.semaphore_setup_preview(body))["approval"]
            await main.semaphore_setup_apply(body)
            self.assertEqual([kind for _, kind, _ in fake.writes],
                             ["keys", "repositories", "keys", "inventory", "environment", "templates"])
            fake.writes.clear()
            body.approval = (await main.semaphore_setup_preview(body))["approval"]
            result = await main.semaphore_setup_apply(body)
        self.assertEqual(fake.writes, [])
        self.assertEqual(result["completed"], ["existing resources already match"])

    async def test_semaphore_cli_only_and_inventory_filter(self):
        main.save_settings({"semaphore_url": "https://sem.test", "semaphore_token": "sem-secret",
                            "git_repo_url": "https://git.test/owner/repo.git", "git_token": "git-secret"})
        fake = FakeSemaphore()
        fake.resources["inventory"].append({"id": 31, "name": "Terraform", "type": "terraform-workspace"})
        client = httpx.AsyncClient
        with patch.object(main.httpx, "AsyncClient", side_effect=lambda **kw: client(transport=httpx.MockTransport(fake), **kw)):
            options = await main.semaphore_setup_options(1)
            self.assertEqual(options["inventories"], [{"id": 30, "name": "Production"}])
            main.save_settings({"wizard_state": {"wizSemChoice": "skip"}})
            with self.assertRaises(HTTPException) as error:
                await main.semaphore_setup_options()
            self.assertIn("CLI-only", error.exception.detail)

    async def test_semaphore_rejects_plain_variable_colliding_with_existing_secret(self):
        main.save_settings({"semaphore_url": "https://sem.test", "semaphore_token": "sem-secret",
                            "git_repo_url": "https://git.test/owner/repo.git", "git_token": "git-secret"})
        fake = FakeSemaphore()
        body = main.SemaphoreSetupIn(project_id=1, path="playbooks/demo.yml", yaml=fake.yaml,
                                     target="all", inventory_id=30, extra_vars={"NOTIFY_TOKEN": "plain"})
        client = httpx.AsyncClient
        with patch.object(main.httpx, "AsyncClient", side_effect=lambda **kw: client(transport=httpx.MockTransport(fake), **kw)):
            with self.assertRaises(HTTPException) as error:
                await main.semaphore_setup_preview(body)
        self.assertIn("same name as an existing secret", error.exception.detail)
        self.assertEqual(fake.writes, [])

    async def test_scan_merges_hosts_preserves_edits_and_restart_clears_them(self):
        with main._db() as conn:
            conn.execute("INSERT OR REPLACE INTO kv (k, v) VALUES (?, ?)", ("scanned_hosts", json.dumps([{"ip": "192.0.2.1", "role": "Legacy SSH"}])))
        self.assertEqual(main.scanned_hosts()["hosts"][0]["ports"], [22])
        main.edit_scanned_host("192.0.2.1", main.ScannedHostEditIn(name="server", notes="Keep this"))
        hosts = [
            {"ip": "192.0.2.1", "role": "Updated SSH", "ports": [22]},
            {"ip": "192.0.2.2", "role": "Web", "ports": [80]},
        ]
        with patch.object(main, "_probe_host", AsyncMock(side_effect=hosts)):
            await main.network_scan(main.ScanIn(cidrs="192.0.2.0/30"))
        saved = main.scanned_hosts()
        self.assertEqual(len(saved["hosts"]), 2)
        self.assertEqual(saved["hosts"][0]["name"], "server")
        self.assertEqual(saved["hosts"][0]["notes"], "Keep this")
        self.assertEqual(saved["hosts"][0]["role"], "Updated SSH")
        self.assertEqual(saved["cidrs"], "192.0.2.0/30")
        with patch.object(main, "_probe_host", AsyncMock(return_value=None)):
            await main.network_scan(main.ScanIn(cidrs="198.51.100.0/30"))
        self.assertEqual(main.scanned_hosts()["hosts"], saved["hosts"])
        for cidrs in (" , ", "not-a-subnet"):
            with self.subTest(cidrs=cidrs), self.assertRaises(HTTPException):
                await main.network_scan(main.ScanIn(cidrs=cidrs))
            self.assertEqual(main.scanned_hosts()["hosts"], saved["hosts"])
        main.remove_scanned_host("192.0.2.2")
        self.assertEqual(len(main.scanned_hosts()["hosts"]), 1)
        with self.assertRaises(HTTPException):
            main.edit_scanned_host("192.0.2.2", main.ScannedHostEditIn(name="missing"))
        main.restart_setup()
        self.assertEqual(main.scanned_hosts()["hosts"], [])
        self.assertEqual(main.scanned_hosts()["cidrs"], "")

    async def test_probe_common_ports_labels_unverified_services_as_possible(self):
        open_ports = {22, 443, 3000, 5001, 8006, 8007, 8443, 9000, 9443}

        class Writer:
            def close(self):
                pass

            async def wait_closed(self):
                pass

        async def connect(_ip, port):
            if port not in open_ports:
                raise OSError("closed")
            return None, Writer()

        def response(request):
            if request.url.scheme == "https" and request.url.port is None:
                return httpx.Response(200, text="TrueNAS")
            return httpx.Response(200, text="generic web page")

        client = httpx.AsyncClient
        with patch.object(main.asyncio, "open_connection", side_effect=connect), patch.object(
            main.httpx, "AsyncClient", side_effect=lambda **kw: client(transport=httpx.MockTransport(response))
        ):
            result = await main._probe_host("192.0.2.1", asyncio.Semaphore(1))
        self.assertEqual(set(result["ports"]), open_ports)
        self.assertTrue(result["is_truenas"])
        self.assertFalse(result["is_pve"])
        for label in ("Possible Proxmox VE", "Possible Proxmox Backup", "Possible Proxmox Datacenter",
                      "Possible Portainer", "Possible Dockge", "Dockhand", "potential Ansible target"):
            self.assertIn(label, result["role"])

    async def test_probe_continues_fingerprinting_after_a_timeout(self):
        class Writer:
            def close(self):
                pass

            async def wait_closed(self):
                pass

        async def connect(_ip, port):
            if port != 3000:
                raise OSError("closed")
            return None, Writer()

        def response(request):
            if request.url.path == "/api/config":
                raise httpx.ReadTimeout("timeout", request=request)
            return httpx.Response(200, text="pong")

        client = httpx.AsyncClient
        with patch.object(main.asyncio, "open_connection", side_effect=connect), patch.object(
            main.httpx, "AsyncClient", side_effect=lambda **kw: client(transport=httpx.MockTransport(response))
        ):
            result = await main._probe_host("192.0.2.1", asyncio.Semaphore(1))
        self.assertIn("Semaphore UI", result["role"])

    async def test_scan_preserves_host_edits_made_while_probe_is_running(self):
        host = {"ip": "192.0.2.1", "role": "SSH", "ports": [22]}
        with main._db() as conn:
            conn.execute("INSERT OR REPLACE INTO kv (k, v) VALUES (?, ?)", ("scanned_hosts", json.dumps([host])))
        started = asyncio.Event()
        finish = asyncio.Event()

        async def probe(ip, sem):
            started.set()
            await finish.wait()
            return {**host, "role": "Updated"} if ip == host["ip"] else None

        with patch.object(main, "_probe_host", side_effect=probe):
            scan = asyncio.create_task(main.network_scan(main.ScanIn(cidrs="192.0.2.0/30")))
            await started.wait()
            main.edit_scanned_host(host["ip"], main.ScannedHostEditIn(name="Edited", notes="During scan"))
            finish.set()
            await scan
        saved = main.scanned_hosts()["hosts"][0]
        self.assertEqual((saved["name"], saved["notes"], saved["role"]), ("Edited", "During scan", "Updated"))

    async def test_scanned_host_api_edits_and_removes_discoveries(self):
        hosts = [{"ip": "192.0.2.1", "role": "Web", "ports": [9000]}, None]
        async with httpx.AsyncClient(transport=httpx.ASGITransport(app=main.app), base_url="http://test") as client:
            await self.login_client(client)
            with patch.object(main, "_probe_host", AsyncMock(side_effect=hosts)):
                response = await client.post("/api/network/scan", json={"cidrs": "192.0.2.0/30"})
            self.assertEqual(response.status_code, 200)
            saved = (await client.get("/api/network/hosts")).json()
            self.assertEqual(saved["hosts"][0]["ports"], [9000])
            edited = await client.put("/api/network/hosts/192.0.2.1", json={"name": "NAS", "notes": "Storage"})
            self.assertEqual(edited.json()["host"]["name"], "NAS")
            invalid = await client.put("/api/network/hosts/192.0.2.1", json={"name": "x" * 121})
            self.assertEqual(invalid.status_code, 400)
            self.assertEqual((await client.delete("/api/network/hosts/192.0.2.1")).status_code, 200)
            self.assertEqual((await client.delete("/api/network/hosts/192.0.2.1")).status_code, 404)


if __name__ == "__main__":
    unittest.main()
