"""Security regressions against the assembled app, without external services."""
from __future__ import annotations

import asyncio
import os
import subprocess
import sys
import tempfile
from pathlib import Path
from types import SimpleNamespace

import httpx

from src.faster.apps import fast_app
from src.my_tools.security_tools import create_token, get_limiter
from src.my_tools.storage_tools import StorageError
from src.my_tools.storage_tools.local import LocalStorage
from src.settings import SECURITY_CONFIG


async def main():
    fast_app.state.llm = SimpleNamespace(_providers={})
    async with httpx.AsyncClient(transport=httpx.ASGITransport(app=fast_app), base_url="http://test") as client:
        for method, path, body in (
            ("POST", "/security/token", {"subject": "attacker", "role": "admin"}),
            ("POST", "/llm/chat", {"message": "hello"}),
            ("POST", "/tasks/progress_demo/trigger", {}),
            ("GET", "/tasks", None),
        ):
            response = await client.request(method, "/api/sample" + path, json=body)
            assert response.status_code == 401, (path, response.text)

        user_token = create_token({"sub": "user", "role": "user"}, SECURITY_CONFIG["jwt_secret"])
        response = await client.get("/api/sample/tasks", headers={"Authorization": f"Bearer {user_token}"})
        assert response.status_code == 403

        get_limiter().reset()
        for i in range(31):
            response = await client.post(
                "/api/sample/llm/chat", json={"message": "hello"},
                headers={"Authorization": f"Bearer {user_token}"},
            )
            assert response.status_code == (503 if i < 30 else 429), response.text
        get_limiter().reset()

        response = await client.get("/admin/%2e%2e/%2e%2e/pyproject.toml")
        assert response.status_code == 404
        response = await client.get("/admin/login")
        assert response.status_code == 200
        assert "text/html" in response.headers["content-type"]

    with tempfile.TemporaryDirectory() as temp:
        storage = LocalStorage(Path(temp) / "uploads")
        for key in ("../uploads-other/secret", "../secret"):
            try:
                storage._resolve(key)
            except StorageError:
                pass
            else:
                raise AssertionError(f"Path escaped storage: {key}")
        await storage.save("safe/file.txt", b"hello")
        assert await storage.read("safe/file.txt") == b"hello"

    for secret in ("", "short", "fast-sample-secret-change-me"):
        result = subprocess.run(
            [sys.executable, "-c", "import src.settings"],
            env={**os.environ, "FS_JWT_SECRET": secret}, capture_output=True, text=True,
        )
        assert result.returncode != 0
        assert "Set FS_JWT_SECRET" in result.stderr
    print("Security hardening regressions passed")


if __name__ == "__main__":
    asyncio.run(main())
