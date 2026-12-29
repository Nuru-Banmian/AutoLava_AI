"""Real HTTP server on a migrated disposable database, with external I/O substitutes."""

import argparse
import asyncio
import os
from pathlib import Path
from tempfile import TemporaryDirectory

USERNAME = "ci-owner"
PASSWORD = "ci-acceptance-password"


class OfflineWeather:
    async def get_daily(self, store, record_date):
        return None


def configure(data_dir):
    # Ignore inherited secrets and .env files before importing database/app modules.
    for key in list(os.environ):
        if key.startswith("AUTOLAVA_"):
            del os.environ[key]
    os.environ.update({
        "AUTOLAVA_DEEPSEEK_API_KEY": "offline-acceptance-only",
        "AUTOLAVA_DATABASE_PATH": str(data_dir / "acceptance.sqlite3"),
        "AUTOLAVA_JWT_SECRET": "acceptance-only-secret-with-at-least-32-bytes",
        "AUTOLAVA_BOOTSTRAP_USERNAME": USERNAME,
    })
    from app.core.config import Settings

    Settings.model_config["env_file"] = None


async def seed_owner():
    from app.core.database import async_session_factory, engine
    from app.scripts.create_admin import create_admin

    async with async_session_factory() as session, session.begin():
        assert await create_admin(session, USERNAME, PASSWORD)
    await engine.dispose()


def serve(data_dir, port):
    from alembic import command
    from alembic.config import Config
    import uvicorn

    configure(data_dir)
    command.upgrade(Config(str(Path(__file__).resolve().parents[1] / "alembic.ini")), "head")
    asyncio.run(seed_owner())
    from acceptance.assistant_model import complete
    from app.assistant import deepseek
    from app.main import create_app

    deepseek.complete = complete
    uvicorn.run(create_app(weather_service=OfflineWeather()),
                host="127.0.0.1", port=port, log_level="warning")


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--port", type=int, default=8000)
    parser.add_argument("--data-dir", type=Path)
    args = parser.parse_args()
    if args.data_dir:
        if not args.data_dir.is_dir() or any(args.data_dir.iterdir()):
            parser.error("--data-dir must be an existing empty disposable directory")
        serve(args.data_dir.resolve(), args.port)
    else:
        with TemporaryDirectory(prefix="autolava-acceptance-") as directory:
            serve(Path(directory), args.port)


if __name__ == "__main__":
    main()
