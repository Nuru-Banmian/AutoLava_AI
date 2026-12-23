import json
import sqlite3
import subprocess
from contextlib import closing
from unittest.mock import Mock

import pytest

from app.scripts import baidu_backup as cli
from app.services.baidu_backup import BaiduBackup, check_directory


def result(code, **data):
    return subprocess.CompletedProcess([], code, json.dumps({"code": code, "data": data}).encode())


MISSING = subprocess.CompletedProcess([], 0, b'{"code":1,"data":null,"error":"-9"}')
EMPTY = subprocess.CompletedProcess([], 0, b"[]")


@pytest.mark.parametrize(
    "path",
    [
        "",
        "/outside",
        "a/../b",
        "a/./b",
        "a//b",
        "a\\b",
        "a\nb",
        "--flag",
        "a/%2e%2e/b",
    ],
)
def test_invalid_directory(path):
    with pytest.raises(ValueError):
        check_directory(path)


def test_setup_confirms_login_and_creates_missing_folder_without_upload(tmp_path, monkeypatch):
    drive = BaiduBackup(tmp_path / "state")
    monkeypatch.setattr(cli, "install", lambda drive: None)
    inputs = iter(["y", "y", ""])
    monkeypatch.setattr("builtins.input", lambda _: next(inputs))
    commands = Mock(
        side_effect=[
            result(2, status="confirmation_required", message="Confirm"),
            result(2, status="authorization_required", auth_url="https://pan.baidu.com/test"),
            result(0, status="authenticated"),
            MISSING,
            result(0),
            EMPTY,
            MISSING,
            result(0),
            EMPTY,
        ]
    )
    monkeypatch.setattr(BaiduBackup, "run", commands)
    cli.setup(drive, cli.DEFAULT_FOLDER)
    assert [call.args[0] for call in commands.call_args_list] == [
        "login",
        "login",
        "login",
        "ls",
        "mkdir",
        "ls",
        "ls",
        "mkdir",
        "ls",
    ]
    assert [c.args[1] for c in commands.call_args_list if c.args[0] == "mkdir"] == [
        "AutoLava",
        cli.DEFAULT_FOLDER,
    ]
    assert commands.call_args_list[1].args[-1] == "--auth-confirmed"
    assert drive.target.read_text(encoding="utf-8") == cli.DEFAULT_FOLDER


@pytest.mark.parametrize("failure", [result(1), MISSING])
def test_setup_does_not_replace_target_if_directory_unavailable(tmp_path, monkeypatch, failure):
    drive = BaiduBackup(tmp_path)
    drive.target.write_text("Existing")
    monkeypatch.setattr(cli, "install", lambda drive: None)
    monkeypatch.setattr("builtins.input", lambda _: "y")
    monkeypatch.setattr(
        BaiduBackup,
        "run",
        Mock(
            side_effect=[
                result(0, status="authenticated"),
                failure,
                result(1),
                failure,
            ]
        ),
    )
    with pytest.raises(SystemExit, match="目录"):
        cli.setup(drive, "Other")
    assert drive.target.read_text() == "Existing"


def test_existing_directories_only_need_readback(tmp_path, monkeypatch):
    commands = Mock(side_effect=[EMPTY, EMPTY])
    monkeypatch.setattr(BaiduBackup, "run", commands)
    cli.ensure_directory(BaiduBackup(tmp_path), cli.DEFAULT_FOLDER)
    assert [c.args[0] for c in commands.call_args_list] == ["ls", "ls"]


def test_setup_cancellation_never_requests_authorization(tmp_path, monkeypatch):
    drive = BaiduBackup(tmp_path)
    monkeypatch.setattr(cli, "install", lambda drive: None)
    inputs = iter(["y", "n"])
    monkeypatch.setattr("builtins.input", lambda _: next(inputs))
    commands = Mock(return_value=result(2, status="confirmation_required", message="Confirm"))
    monkeypatch.setattr(BaiduBackup, "run", commands)
    with pytest.raises(SystemExit, match="取消"):
        cli.setup(drive, "New")
    commands.assert_called_once_with("login")
    assert not drive.target.exists()


@pytest.fixture
def snapshot(tmp_path):
    path = tmp_path / "autolava-20261221.sqlite3"
    with closing(sqlite3.connect(path)) as db:
        db.executescript("""
            CREATE TABLE users (id, username, password_hash);
            CREATE TABLE stores (id, name);
            CREATE TABLE store_daily_records (id, store_id, date, daily_revenue);
        """)
    return path


def test_upload_only_verified_snapshot_to_chinese_directory(tmp_path, snapshot, monkeypatch):
    drive = BaiduBackup(tmp_path)
    directory = "门店 A/数据库备份"
    drive.target.write_text(directory, encoding="utf-8")
    remote = f"{directory}/{snapshot.name}"
    run = Mock(
        return_value=result(
            0,
            action="created",
            saved_path=f"我的应用数据/bdpan/{remote}",
            remote_path=f"/apps/bdpan/{remote}",
            verification="metadata",
            content_verified=False,
        )
    )
    monkeypatch.setattr(subprocess, "run", run)
    monkeypatch.setattr(BaiduBackup, "verify_binary", lambda self: None)
    drive.upload(snapshot)
    args = run.call_args.args[0]
    assert args[-3:] == ["upload", str(snapshot.resolve()), remote]
    assert "--overwrite" not in args
    assert "AUTOLAVA_JWT_SECRET" not in run.call_args.kwargs["env"]
    assert run.call_args.kwargs["timeout"] == 600
    snapshot.write_bytes(b"broken")
    with pytest.raises(ValueError, match="completed daily"):
        drive.upload(snapshot)
    run.assert_called_once()


@pytest.mark.parametrize(
    "response",
    [
        result(2, status="authorization_required"),
        result(0, action="unknown"),
        result(0, action="created", saved_path="/apps/bdpan/elsewhere/file.sqlite3"),
        result(
            0, action="created", saved_path="/apps/bdpan/AutoLava/autolava-20261221.sqlite3", size=1
        ),
        subprocess.CompletedProcess([], 0, b"invalid"),
    ],
)
def test_unconfirmed_results_fail_without_overwriting_or_retry(
    tmp_path, snapshot, response, monkeypatch
):
    drive = BaiduBackup(tmp_path)
    drive.target.write_text("AutoLava")
    run = Mock(return_value=response)
    monkeypatch.setattr(BaiduBackup, "run", run)
    with pytest.raises((RuntimeError, ValueError)):
        drive.upload(snapshot)
    run.assert_called_once()
    assert snapshot.exists()


def test_rejects_unverified_executable(tmp_path, monkeypatch):
    monkeypatch.setattr("platform.machine", lambda: "x86_64")
    drive = BaiduBackup(tmp_path)
    drive.binary.write_bytes(b"not the official binary")
    with pytest.raises(ValueError, match="校验失败"):
        drive.run("login")
