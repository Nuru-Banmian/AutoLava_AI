"""Interactive setup inside the production API container. Never upload on setup."""

import argparse
import hashlib
import json
import os
import platform
import subprocess
import tarfile
import tempfile
from pathlib import Path
from urllib.parse import urlsplit

import httpx

from app.core.config import get_settings
from app.services.baidu_backup import BaiduBackup, LINUX_BINARIES, check_directory


DEFAULT_FOLDER = "AutoLava/数据库备份"
ARCHIVES = {
    "amd64": "323a75f7fb663535a456934f4b77aa07489d2de7e87b73d201b66d45fb3c8073",
    "arm64": "2359f7cd48b67486bb22c43b6ff6e9faccc1213a7835e611d81fb0f1b7ef77c9",
}


def install(drive: BaiduBackup) -> None:
    if platform.system() != "Linux" or platform.machine() not in LINUX_BINARIES:
        raise ValueError("请在 Linux x86_64 或 ARM64 的 API 容器中运行")
    if drive.binary.exists():
        try:
            drive.verify_binary()
            return
        except ValueError:
            pass
    arch, expected = LINUX_BINARIES[platform.machine()]
    url = (
        f"https://issuecdn.baidupcs.com/issue/netdisk/ai-bdpan/linux-{arch[:3]}"
        f"/3.9.0/bdpan-3.9.0-linux-{arch}.tar.gz"
    )
    print("正在下载并校验百度官方 bdpan 3.9.0…")
    with tempfile.TemporaryDirectory(dir=drive.root) as staging:
        package = Path(staging) / "bdpan.tar.gz"
        digest = hashlib.sha256()
        with httpx.stream("GET", url, timeout=60) as response, package.open("wb") as out:
            response.raise_for_status()
            for chunk in response.iter_bytes():
                digest.update(chunk)
                out.write(chunk)
        if digest.hexdigest() != ARCHIVES[arch]:
            raise ValueError("百度网盘安装包校验失败，已停止安装")
        with tarfile.open(package, "r:gz") as archive:
            binary = archive.extractfile("bdpan/bdpan").read()
        if hashlib.sha256(binary).hexdigest() != expected:
            raise ValueError("百度网盘程序校验失败，已停止安装")
        executable = Path(staging) / "bdpan"
        executable.write_bytes(binary)
        executable.chmod(0o700)
        executable.replace(drive.binary)


def confirm(prompt: str) -> None:
    if input(f"{prompt} [y/N] ").strip().lower() not in {"y", "yes"}:
        raise SystemExit("已取消，未更改自动上传目录。")


def login(drive: BaiduBackup) -> None:
    def request(*flags: str) -> dict:
        result = drive.run("login", *flags)
        payload = json.loads(result.stdout)
        data = payload.get("data") or {}
        if data.get("status") == "authenticated" and (
            result.returncode or payload.get("code") != 0
        ):
            raise SystemExit("无法验证百度网盘登录结果。")
        return data

    data = request()
    if data.get("status") == "confirmation_required":
        print(data["message"])
        confirm("是否继续授权？")
        data = request("--auth-confirmed")
    if data.get("status") == "authorization_required":
        url = data["auth_url"]
        parsed = urlsplit(url)
        if parsed.scheme != "https" or not (parsed.hostname or "").endswith(".baidu.com"):
            raise ValueError("授权地址无效")
        print("请在可信设备上打开以下链接，核对百度账号并授权。不要转发链接。")
        print(url)
        input("看到网页提示授权成功后，请回到这里按回车继续。")
        data = request()
    if data.get("status") != "authenticated":
        raise SystemExit("未确认百度网盘授权，请检查网络和授权状态后重新运行。")


def ensure_directory(drive: BaiduBackup, directory: str) -> None:
    # bdpan 3.9 can exit zero for a missing path and return a JSON error object.
    # A successful ls returns a list, including for an empty folder.
    def accessible(path: str) -> bool:
        result = drive.run("ls", path, "--limit", "1")
        if result.returncode:
            return False
        entries = json.loads(result.stdout)
        if not isinstance(entries, list):
            return False
        return not any(
            item.get("path") == f"/apps/bdpan/{path}" and not item.get("isdir")
            for item in entries
        )

    parent = ""
    for part in check_directory(directory).split("/"):
        parent = f"{parent}/{part}" if parent else part
        if not accessible(parent):
            drive.run("mkdir", parent)
            if not accessible(parent):
                raise SystemExit("无法确认网盘目录，请检查目录名、权限和网络后重新运行。")


def setup(drive: BaiduBackup, directory: str) -> None:
    check_directory(directory)
    print(f"自动备份目标为 我的应用数据/bdpan/{directory}")
    print("将使用本容器的百度网盘授权，原样上传含完整经营数据、账号和密码哈希的 SQLite 文件。")
    print("请使用个人私密目录。手动下载不会上传，网盘旧文件不会自动删除。")
    confirm("确认配置自动上传？")
    drive.root.mkdir(mode=0o700, parents=True, exist_ok=True)
    install(drive)
    login(drive)
    ensure_directory(drive, directory)
    with tempfile.TemporaryDirectory(dir=drive.root) as staging:
        target = Path(staging) / "directory.txt"
        target.write_text(directory, encoding="utf-8")
        target.replace(drive.target)
    print("目录已就绪。下次自动备份时开始上传，可在主管理员的系统状态页查看结果。")


def main() -> None:
    parser = argparse.ArgumentParser(description="配置百度网盘自动备份")
    parser.add_argument("action", choices=["setup", "disable", "status"])
    parser.add_argument("--directory", default=DEFAULT_FOLDER, help="bdpan 下的相对目录")
    args = parser.parse_args()
    settings = get_settings()
    if settings.environment.lower() != "production":
        raise SystemExit("请在生产环境的 autolava-api 容器中运行。")
    os.umask(0o077)
    drive = BaiduBackup(settings.baidu_backup_root)
    try:
        if args.action == "setup":
            setup(drive, args.directory)
        elif args.action == "disable":
            drive.target.unlink(missing_ok=True)
            print("已停用后续自动上传。网盘授权和已上传文件保留。")
        elif drive.target.is_file():
            directory = check_directory(drive.target.read_text(encoding="utf-8"))
            print(f"已启用自动上传至 我的应用数据/bdpan/{directory}")
        else:
            print("百度网盘自动上传未启用。")
    except (
        OSError,
        httpx.HTTPError,
        tarfile.TarError,
        subprocess.TimeoutExpired,
        json.JSONDecodeError,
        KeyError,
        EOFError,
    ) as error:
        raise SystemExit(
            f"配置失败（{type(error).__name__}），请检查网络、磁盘和终端后重试。"
        ) from None
    except ValueError as error:
        raise SystemExit(str(error)) from None


if __name__ == "__main__":
    main()
