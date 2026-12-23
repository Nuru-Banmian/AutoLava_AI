"""Optional Baidu Drive destination for the production SQLite scheduler."""

import hashlib
import json
import os
import platform
import re
import subprocess
from dataclasses import dataclass
from datetime import UTC, datetime
from pathlib import Path, PurePosixPath

from app.services.sqlite_backup import _valid_backup


# SHA-256 of the executable in each official bdpan 3.9.0 Linux distribution.
LINUX_BINARIES = {
    "x86_64": ("amd64", "657392621152ba79a4caf6942eaf3b26ec56b25b03d39456ae227fc680434742"),
    "aarch64": ("arm64", "8d47ca891d78c526e040ba7511b0922b2c38b85d262338e1eb86e5eabb95af25"),
}


def check_directory(directory: str) -> str:
    if (
        not directory
        or directory.startswith(("-", "~", "apps/bdpan/", "我的应用数据/"))
        or re.search(r'[\x00-\x1f\x7f\\:*?"<>|%]', directory)
        or any(part in ("", ".", "..") or part != part.strip() for part in directory.split("/"))
    ):
        raise ValueError("请输入 bdpan 下的相对目录，例如 AutoLava/数据库备份")
    return directory


@dataclass(frozen=True)
class BaiduBackup:
    root: Path

    @property
    def target(self) -> Path:
        # Created atomically by the interactive setup after login and folder checks.
        return self.root / "directory.txt"

    @property
    def binary(self) -> Path:
        return self.root / "bdpan"

    def configured_at(self) -> datetime | None:
        try:
            return datetime.fromtimestamp(self.target.stat().st_mtime, UTC)
        except FileNotFoundError:
            return None

    def verify_binary(self) -> None:
        _, expected = LINUX_BINARIES[platform.machine()]
        with self.binary.open("rb") as binary:
            if hashlib.file_digest(binary, "sha256").hexdigest() != expected:
                raise ValueError("百度网盘工具校验失败，请重新配置")

    def run(self, *args: str, timeout: int = 60) -> subprocess.CompletedProcess:
        self.verify_binary()
        # Keep credentials in the private volume directory and application secrets
        # (e.g. JWT and bootstrap password) out of the subprocess environment.
        return subprocess.run(
            [
                str(self.binary),
                "--config-path",
                str(self.root / "config.json"),
                "--json",
                "--no-check-update",
                *args,
            ],
            env={"HOME": str(self.root), "BDPAN_CONFIG_DIR": str(self.root), "PATH": os.defpath},
            stdin=subprocess.DEVNULL,
            stdout=subprocess.PIPE,
            stderr=subprocess.DEVNULL,
            timeout=timeout,
            check=False,
        )

    def upload(self, snapshot: Path) -> None:
        directory = check_directory(self.target.read_text(encoding="utf-8"))
        if not re.fullmatch(r"autolava-[0-9]{8}\.sqlite3", snapshot.name) or not _valid_backup(
            snapshot, require_schema=True
        ):
            raise ValueError("Expected a completed daily snapshot")
        remote = f"{directory}/{snapshot.name}"
        result = self.run("upload", str(snapshot.resolve()), remote, timeout=600)
        if result.returncode != 0:
            raise RuntimeError("Baidu upload failed")
        payload = json.loads(result.stdout)
        data = payload.get("data") or {}
        # remote_path uses the API root, saved_path is localized for display.
        saved = data.get("remote_path") or data.get("saved_path") or ""
        # bdpan can preserve an existing file by renaming the new one.
        actual = PurePosixPath(
            saved.removeprefix("/apps/bdpan/").removeprefix("我的应用数据/bdpan/")
        )
        if (
            payload.get("code") != 0
            or data.get("action") not in ("created", "unchanged", "renamed")
            or actual.parent != PurePosixPath(directory)
            or (data["action"] != "renamed" and str(actual) != remote)
            or (data["action"] == "renamed" and not actual.name.startswith(snapshot.stem))
            or ("size" in data and int(data["size"]) != snapshot.stat().st_size)
        ):
            raise RuntimeError("Baidu did not confirm the destination")
