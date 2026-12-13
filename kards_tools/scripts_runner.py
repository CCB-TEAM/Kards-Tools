from __future__ import annotations

import ast
import asyncio
from contextlib import redirect_stderr, redirect_stdout
import importlib.util
import io
import os
from pathlib import Path
from typing import Any

import httpx

from .models import AccountProfile, AppSettings

BASE_URL = "https://kards.live.1939api.com"
PROJECT_ROOT = Path(__file__).resolve().parent.parent


def get_scripts_dir() -> Path:
    env_dir = os.environ.get("KARDS_TOOLS_SCRIPTS_DIR")
    if env_dir:
        return Path(env_dir).resolve()
    return (PROJECT_ROOT / "scripts").resolve()


class ScriptContext:
    """Execution context injected into scripts/*.py `run(ctx)`."""

    def __init__(
        self,
        *,
        alias: str,
        player_id: int,
        jwt: str,
        profile: AccountProfile,
        settings: AppSettings,
    ) -> None:
        self.alias = alias
        self.player_id = player_id
        self.jwt = jwt
        self.profile = profile
        self.settings = settings
        self.logs: list[str] = []

    def log(self, message: str) -> None:
        self.logs.append(str(message))

    def _headers(self) -> dict[str, str]:
        headers = {
            "Accept": "application/json",
            "Content-Type": "application/json",
            "Authorization": f"JWT {self.jwt}",
            "User-Agent": "kards/++UE5+Release-5.6-Fork-CL-0 (http-eventloop) Windows/10.0.19045.1.256.64bit",
        }
        if self.settings.api_key.strip():
            headers["X-Api-Key"] = self.settings.api_key.strip()
        return headers

    async def request(
        self,
        method: str,
        path: str,
        *,
        params: dict[str, Any] | None = None,
        json: Any = None,
    ) -> Any:
        url = path if path.startswith("http") else f"{BASE_URL}{path}"
        async with httpx.AsyncClient(timeout=15.0) as client:
            resp = await client.request(
                method,
                url,
                headers=self._headers(),
                params=params,
                json=json,
            )
        resp.raise_for_status()
        if not resp.text.strip():
            return None
        try:
            return resp.json()
        except Exception:
            return resp.text

    async def get(self, path: str, params: dict[str, Any] | None = None) -> Any:
        return await self.request("GET", path, params=params)

    async def post(self, path: str, json: Any = None) -> Any:
        return await self.request("POST", path, json=json)

    async def put(self, path: str, json: Any = None) -> Any:
        return await self.request("PUT", path, json=json)


def _extract_script_metadata(path: Path) -> dict[str, str]:
    title = path.stem
    description = ""
    try:
        source = path.read_text(encoding="utf-8")
        tree = ast.parse(source, filename=str(path))
        doc = ast.get_docstring(tree)
        if doc:
            description = doc.strip().splitlines()[0]
        for node in tree.body:
            if isinstance(node, ast.Assign) and len(node.targets) == 1:
                target = node.targets[0]
                if isinstance(target, ast.Name) and isinstance(node.value, ast.Constant):
                    val = str(node.value.value)
                    if target.id == "NAME" and val.strip():
                        title = val.strip()
                    elif target.id == "DESCRIPTION" and val.strip():
                        description = val.strip()
    except Exception:
        pass
    return {
        "fileName": path.name,
        "name": title,
        "description": description or "自定义 Python 脚本",
    }


def list_custom_scripts() -> list[dict[str, str]]:
    scripts_dir = get_scripts_dir()
    if not scripts_dir.exists():
        return []
    items: list[dict[str, str]] = []
    for file_path in sorted(scripts_dir.glob("*.py")):
        if file_path.name.startswith("_"):
            continue
        items.append(_extract_script_metadata(file_path))
    return items


async def run_custom_script(
    script_name: str,
    ctx: ScriptContext,
    timeout_sec: float = 30.0,
) -> dict[str, Any]:
    if not script_name.endswith(".py") or "/" in script_name or "\\" in script_name or ".." in script_name:
        raise ValueError("非法的脚本文件名")

    scripts_dir = get_scripts_dir()
    target = (scripts_dir / script_name).resolve()
    if not target.is_relative_to(scripts_dir) or not target.is_file():
        raise FileNotFoundError(f"找不到脚本文件: {script_name}")

    spec = importlib.util.spec_from_file_location(f"kards_user_script_{target.stem}", target)
    if spec is None or spec.loader is None:
        raise RuntimeError(f"无法加载脚本模块: {script_name}")

    module = importlib.util.module_from_spec(spec)
    stdout_buf = io.StringIO()
    stderr_buf = io.StringIO()

    try:
        with redirect_stdout(stdout_buf), redirect_stderr(stderr_buf):
            spec.loader.exec_module(module)
            entry = getattr(module, "run", None)
            if not callable(entry):
                raise AttributeError("脚本必须定义 `async def run(ctx)` 或 `def run(ctx)` 入口函数")

            if asyncio.iscoroutinefunction(entry):
                result = await asyncio.wait_for(entry(ctx), timeout=timeout_sec)
            else:
                result = await asyncio.wait_for(asyncio.to_thread(entry, ctx), timeout=timeout_sec)

        combined_logs = list(ctx.logs)
        if stdout_buf.getvalue().strip():
            combined_logs.extend(stdout_buf.getvalue().rstrip().splitlines())
        if stderr_buf.getvalue().strip():
            combined_logs.extend(f"[stderr] {line}" for line in stderr_buf.getvalue().rstrip().splitlines())

        return {
            "ok": True,
            "logs": combined_logs,
            "result": result,
            "error": None,
        }
    except Exception as err:
        combined_logs = list(ctx.logs)
        if stdout_buf.getvalue().strip():
            combined_logs.extend(stdout_buf.getvalue().rstrip().splitlines())
        if stderr_buf.getvalue().strip():
            combined_logs.extend(f"[stderr] {line}" for line in stderr_buf.getvalue().rstrip().splitlines())
        return {
            "ok": False,
            "logs": combined_logs,
            "result": None,
            "error": str(err) or type(err).__name__,
        }
