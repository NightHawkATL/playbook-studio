import asyncio
import json
from contextlib import asynccontextmanager
from urllib.parse import urlsplit

from websockets.asyncio.client import connect
from websockets.exceptions import WebSocketException


class TrueNASError(Exception):
    pass


def websocket_url(url: str) -> str:
    try:
        parsed = urlsplit(url.strip())
        port = parsed.port
    except ValueError as exc:
        raise TrueNASError("Invalid TrueNAS URL.") from exc
    if (parsed.scheme != "https" or not parsed.hostname or parsed.username is not None or parsed.password is not None
            or parsed.path not in ("", "/") or parsed.query or parsed.fragment):
        raise TrueNASError("TrueNAS URL must be an HTTPS origin without a path or credentials.")
    host = f"[{parsed.hostname}]" if ":" in parsed.hostname else parsed.hostname
    return f"wss://{host}{f':{port}' if port else ''}/api/current"


class TrueNASClient:
    def __init__(self, socket, key: str):
        self.socket = socket
        self.key = key
        self.next_id = 0

    async def call(self, method: str, *params, timeout: int = 30):
        self.next_id += 1
        request_id = self.next_id
        await self.socket.send(json.dumps({"jsonrpc": "2.0", "id": request_id, "method": method, "params": params}))
        while True:
            try:
                message = json.loads(await asyncio.wait_for(self.socket.recv(), timeout))
            except (ValueError, TypeError) as exc:
                raise TrueNASError("TrueNAS returned an invalid API response.") from exc
            if not isinstance(message, dict):
                raise TrueNASError("TrueNAS returned an invalid API response.")
            if message.get("id") != request_id:
                continue
            if "error" in message:
                error = message["error"]
                if not isinstance(error, dict):
                    raise TrueNASError(f"TrueNAS {method} failed.")
                reason = error.get("data", {}).get("reason") if isinstance(error.get("data"), dict) else None
                reason = reason or error.get("message") or "Unknown API error"
                raise TrueNASMethodError(method, str(reason).replace(self.key, "[redacted]"), error.get("code"))
            if "result" not in message:
                raise TrueNASError("TrueNAS returned an invalid API response.")
            return message["result"]


class TrueNASMethodError(TrueNASError):
    def __init__(self, method: str, reason: str, code):
        super().__init__(f"TrueNAS {method}: {reason}")
        self.method = method
        self.code = code


@asynccontextmanager
async def truenas_client(url: str, username: str, key: str):
    endpoint = websocket_url(url)
    if not key or not username.strip():
        raise TrueNASError("TrueNAS API username and key are required.")
    try:
        async with connect(endpoint, open_timeout=15, close_timeout=5) as socket:
            client = TrueNASClient(socket, key)
            try:
                result = await client.call(
                    "auth.login_ex", {"mechanism": "API_KEY_PLAIN", "username": username, "api_key": key}
                )
            except TrueNASMethodError as exc:
                if exc.code != -32601:
                    raise
                result = await client.call("auth.login_with_api_key", key)
            if result is not True and (not isinstance(result, dict) or result.get("response_type") != "SUCCESS"):
                raise TrueNASError("TrueNAS API authentication failed.")
            options = await client.call("core.set_options", {"legacy_jobs": False})
            if not isinstance(options, dict) or options.get("legacy_jobs") is not False:
                raise TrueNASError("TrueNAS did not enable completed job results for this connection.")
            yield client
    except (OSError, WebSocketException, asyncio.TimeoutError) as exc:
        raise TrueNASError("TrueNAS API connection failed; check the URL, certificate, and network.") from exc


def storage_candidates(pools, disks, datasets):
    if not all(isinstance(value, list) for value in (pools, disks, datasets)):
        raise TrueNASError("TrueNAS returned invalid storage information.")
    disk_by_name = {
        disk["name"]: disk for disk in disks
        if isinstance(disk, dict) and isinstance(disk.get("name"), str)
    }

    def leaves(vdev):
        if not isinstance(vdev, dict):
            return [None]
        children = vdev.get("children")
        if isinstance(children, list) and children:
            return [leaf for child in children for leaf in leaves(child)]
        return [vdev.get("disk")]

    media_by_pool = {}
    for pool in pools:
        if not isinstance(pool, dict) or not isinstance(pool.get("name"), str):
            continue
        topology = pool.get("topology")
        data = topology.get("data") if isinstance(topology, dict) else None
        names = [name for vdev in data for name in leaves(vdev)] if isinstance(data, list) else []
        types = []
        for name in names:
            disk = disk_by_name.get(name)
            kind = str(disk.get("type") or "").upper() if disk else ""
            bus = str(disk.get("bus") or "").upper() if disk else ""
            types.append("NVMe" if kind == "SSD" and bus == "NVME" else
                         "SSD" if kind == "SSD" else "HDD" if kind == "HDD" else "unknown")
        media = "unknown"
        if types and all(kind == "NVMe" for kind in types):
            media = "NVMe"
        elif types and all(kind in ("SSD", "NVMe") for kind in types):
            media = "SSD"
        elif types and all(kind == "HDD" for kind in types):
            media = "HDD"
        elif types and "unknown" not in types:
            media = "mixed"
        media_by_pool[pool["name"]] = (media, pool.get("status"), pool.get("free"))

    result = []
    for dataset in datasets:
        if not isinstance(dataset, dict) or dataset.get("type") != "FILESYSTEM" or dataset.get("locked"):
            continue
        path = dataset.get("mountpoint")
        if isinstance(path, dict):
            path = path.get("value")
        pool = dataset.get("pool")
        if not isinstance(path, str) or not path.startswith("/mnt/") or pool not in media_by_pool:
            continue
        media, status, free = media_by_pool[pool]
        result.append({"path": path, "pool": pool, "media": media, "status": status, "free": free})
    return sorted(result, key=lambda item: ({"NVMe": 0, "SSD": 1}.get(item["media"], 2), item["path"]))
