"""Disposable, loopback-only #287 walkthrough using the production frontend and API.

Run from backend with python -m acceptance.assistant_sandbox. The default mode uses
the deterministic acceptance fixture. --live is the only mode that contacts DeepSeek.
Neither mode opens an existing store database. This module is excluded from Docker.
"""

import argparse
import asyncio
import getpass
import os
import secrets
from datetime import datetime, timedelta
from functools import partial
from pathlib import Path
from tempfile import TemporaryDirectory
from zoneinfo import ZoneInfo

import httpx
import uvicorn
from alembic import command
from alembic.config import Config
from fastapi import HTTPException
from fastapi.responses import FileResponse
from fastapi.staticfiles import StaticFiles
from pydantic import SecretStr
from pydantic_settings import BaseSettings, SettingsConfigDict
from starlette.middleware.trustedhost import TrustedHostMiddleware

from acceptance.server import OfflineWeather, configure

ROOT = Path(__file__).resolve().parents[2]
DIST = ROOT / "frontend" / "dist"
USER = "demo"


class ModelSettings(BaseSettings):
    # Read only the optional provider credentials, never a database or backup path.
    model_config = SettingsConfigDict(
        env_file=ROOT / ".env", env_prefix="AUTOLAVA_", extra="ignore"
    )
    deepseek_api_key: SecretStr = SecretStr("")
    deepseek_model: str = "deepseek-flash"
    deepseek_use_system_proxy: bool = True


async def seed(app, name: str, password: str):
    from app.core.database import async_session_factory, engine
    from app.scripts.create_admin import create_admin

    async with async_session_factory.begin() as session:
        await create_admin(session, USER, password)

    async with httpx.AsyncClient(
        transport=httpx.ASGITransport(app=app), base_url="http://127.0.0.1/api/"
    ) as client:

        async def api(method, path, **data):
            response = await client.request(method, path, json=data or None)
            response.raise_for_status()
            return response.json() if response.content else None

        await api("POST", "auth/login", username=USER, password=password)
        store = await api(
            "POST",
            "admin/stores",
            name=name,
            address="Rome",
            latitude="41.9",
            longitude="12.5",
            timezone="Europe/Rome",
        )
        sid = store["id"]
        await api("PATCH", f"admin/stores/{sid}", wash_count_enabled=False)
        await api("PATCH", f"admin/stores/{sid}", company_settlement_enabled=True)
        days = {"2025-10-01": 7800, "2025-11-01": 7600, "2025-11-12": None, "2025-11-13": None}
        today = datetime.now(ZoneInfo("Europe/Rome")).date()
        for offset, amount in ((6, 185), (5, 280), (4, 0), (3, 260), (2, 310), (0, 290)):
            day = (today - timedelta(days=offset)).isoformat()
            if day[:7] not in {"2025-10", "2025-11"}:
                days[day] = amount
        for day, revenue in days.items():
            path = f"ledger/{sid}/{day}"
            config = await api("GET", path + "/form-config")
            await api(
                "PUT",
                path,
                is_open="未统计" if revenue is None else "营业",
                daily_revenue=revenue,
                expected_identity=None,
                expected_revision=None,
                expected_config_revision=config["config_revision"],
            )

        path = f"settlements/{sid}/"
        company = await api("POST", path + "companies", name="测试公司")
        for month, amount, paid in (("10", 1200, True), ("11", 500, True), ("11", 400, False)):
            record = await api(
                "POST",
                path + "records",
                company_id=company["id"],
                opening_month="2025-" + month,
                amount=amount,
            )
            if paid:
                await api(
                    "POST", path + f"records/{record['id']}/confirm", revision=record["revision"]
                )
        for month, expected in (("10", 9000), ("11", 8100)):
            totals = await api("GET", path + "months/2025-" + month)
            if totals["daily_ledger_revenue"] + totals["confirmed_settlement_income"] != expected:
                raise RuntimeError("试用账目初始化校验失败")
    await engine.dispose()


def run(directory: Path, *, port: int, model: ModelSettings | None, password: str):
    configure(directory)
    os.environ.update(
        AUTOLAVA_JWT_SECRET=secrets.token_urlsafe(40),
        AUTOLAVA_BOOTSTRAP_USERNAME=USER,
        AUTOLAVA_BACKUP_DIRECTORY=str(directory / "backups"),
    )
    if model:
        os.environ.update(
            AUTOLAVA_DEEPSEEK_API_KEY=model.deepseek_api_key.get_secret_value().strip(),
            AUTOLAVA_DEEPSEEK_MODEL=model.deepseek_model,
            AUTOLAVA_DEEPSEEK_USE_SYSTEM_PROXY=str(model.deepseek_use_system_proxy),
        )
    command.upgrade(Config(str(ROOT / "backend" / "alembic.ini")), "head")

    from app.core.database import engine
    from app.main import create_app

    if model is None:
        from acceptance.assistant_model import complete
        from app.assistant import deepseek

        deepseek.complete = partial(complete, invoice_amount=400)

    app = create_app(weather_service=OfflineWeather())
    app.add_middleware(TrustedHostMiddleware, allowed_hosts=["127.0.0.1"])
    app.mount("/assets", StaticFiles(directory=DIST / "assets"))
    name = "虚构门店 · DeepSeek" if model else "虚构门店 · 离线演示"
    asyncio.run(seed(app, name, password))

    @app.get("/{path:path}", include_in_schema=False)
    async def frontend(path: str):
        if path.split("/")[0] == "api":
            raise HTTPException(404)
        return FileResponse(DIST / "index.html", headers={"Cache-Control": "no-store"})

    print(f"{name}   http://127.0.0.1:{port}/login   用户名 {USER}", flush=True)
    if not model:
        print("离线密码 demo-287，只会响应预设提问，不调用模型。", flush=True)
    try:
        uvicorn.run(app, host="127.0.0.1", port=port, log_level="warning", access_log=False)
    finally:
        # SQLite's pooled connections must close before Windows can remove the demo.
        asyncio.run(engine.dispose())


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--port", type=int, default=5187)
    parser.add_argument("--live", action="store_true", help="使用 DeepSeek 官方 API，产生实际用量")
    args = parser.parse_args()
    if not (DIST / "index.html").is_file():
        parser.error("请先在 frontend 目录执行 npm run build。")
    model = ModelSettings() if args.live else None
    if model and not (
        model.deepseek_api_key.get_secret_value().strip() and model.deepseek_model.strip()
    ):
        parser.error("请先在本地 .env 中设置 AUTOLAVA_DEEPSEEK_API_KEY 和模型名。")
    password = (
        getpass.getpass("请设置临时试用密码（8–128 位，非 API 密钥）") if model else "demo-287"
    )
    if not 8 <= len(password.strip()) <= 128:
        parser.error("试用密码长度应为 8–128 位。")
    with TemporaryDirectory(prefix="autolava-assistant-demo-") as directory:
        run(Path(directory), port=args.port, model=model, password=password)


if __name__ == "__main__":
    main()
