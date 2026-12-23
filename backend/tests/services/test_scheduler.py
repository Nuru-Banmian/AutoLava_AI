import asyncio
import sqlite3
from contextlib import closing
from datetime import UTC, date, datetime
from decimal import Decimal
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import AsyncMock
from zoneinfo import ZoneInfo

import pytest
from sqlalchemy import select

import app.services.ledger as ledger_service_module
from app.core.database import async_session_factory, engine
from app.models.base import Base
from app.models.identity import Store, User
from app.models.ledger import StoreDailyRecord
from app.models.operations import ScheduledTaskLog
from app.services.briefing import BriefingService
from app.services.baidu_backup import BaiduBackup
from app.services.scheduler import (
    BackgroundRefreshScheduler,
    DailyScheduler,
    apply_refreshed_weather,
    make_sqlite_maintenance_callback,
    make_refresh_callback,
)
from app.services.ledger import LedgerService
from app.services.weather import WeatherResult


async def _reset_database() -> None:
    async with engine.begin() as connection:
        await connection.exec_driver_sql("PRAGMA defer_foreign_keys=ON")
        for table in reversed(Base.metadata.sorted_tables):
            await connection.execute(table.delete())


def test_refreshed_weather_preserves_user_edited_final_value() -> None:
    record = StoreDailyRecord(
        weather="手工天气", weather_auto="旧天气", weather_edited=True
    )
    apply_refreshed_weather(record, WeatherResult("晴", 0, 30.0, 20.0, 0.0))
    assert record.weather == "手工天气"
    assert record.weather_auto == "晴"


def test_unknown_provider_code_cannot_create_a_record_weather() -> None:
    record = SimpleNamespace(
        weather=None, weather_auto=None, weather_code=None,
        temperature_max=None, temperature_min=None, precipitation=None,
        weather_edited=False,
    )
    apply_refreshed_weather(record, WeatherResult("供应商未知天气", 500, 30.0, 20.0, 0.0))
    assert record.weather is None
    assert record.weather_auto is None


async def test_background_refresh_is_bounded_and_can_be_stopped() -> None:
    async def hang() -> None:
        await asyncio.sleep(60)

    refresh = AsyncMock(side_effect=hang)
    scheduler = BackgroundRefreshScheduler(
        refresh, interval_seconds=0.01, timeout_seconds=0.01
    )
    scheduler.start()
    await asyncio.sleep(0.04)
    await scheduler.stop()
    assert refresh.await_count >= 1
    assert scheduler.running is False


async def test_daily_scheduler_skips_startup_callback_for_valid_today_backup() -> None:
    callback = AsyncMock()
    sleep_started = asyncio.Event()

    async def sleeper(_seconds: float) -> None:
        sleep_started.set()
        await asyncio.Event().wait()

    scheduler = DailyScheduler(
        callback,
        timezone=ZoneInfo("Europe/Rome"),
        startup_complete=lambda today: today == date(2026, 7, 19),
        clock=lambda: datetime(2026, 7, 19, 4, tzinfo=ZoneInfo("Europe/Rome")),
        sleeper=sleeper,
    )
    scheduler.start()
    await asyncio.wait_for(sleep_started.wait(), timeout=1)
    await scheduler.stop()

    callback.assert_not_awaited()
    assert scheduler.running is False


async def test_daily_scheduler_catches_up_then_sleeps_until_next_local_0300() -> None:
    callback = AsyncMock()
    delays: list[float] = []
    sleep_started = asyncio.Event()

    async def sleeper(seconds: float) -> None:
        delays.append(seconds)
        sleep_started.set()
        await asyncio.Event().wait()

    scheduler = DailyScheduler(
        callback,
        timezone=ZoneInfo("Europe/Rome"),
        startup_complete=lambda _today: False,
        clock=lambda: datetime(2026, 7, 19, 4, tzinfo=ZoneInfo("Europe/Rome")),
        sleeper=sleeper,
    )
    scheduler.start()
    await asyncio.wait_for(sleep_started.wait(), timeout=1)
    await scheduler.stop()

    callback.assert_awaited_once_with()
    assert delays == [23 * 60 * 60]


async def test_daily_scheduler_defaults_to_startup_catch_up_for_timezone_name() -> None:
    callback = AsyncMock()
    sleep_started = asyncio.Event()

    async def sleeper(_seconds: float) -> None:
        sleep_started.set()
        await asyncio.Event().wait()

    scheduler = DailyScheduler(
        callback,
        timezone="Europe/Rome",
        clock=lambda: datetime(2026, 7, 19, 4, tzinfo=ZoneInfo("Europe/Rome")),
        sleeper=sleeper,
    )
    scheduler.start()
    await asyncio.wait_for(sleep_started.wait(), timeout=1)
    await scheduler.stop()

    callback.assert_awaited_once_with()


async def test_sqlite_maintenance_runs_retention_after_failed_backup(
    tmp_path, monkeypatch: pytest.MonkeyPatch
) -> None:
    await _reset_database()
    order: list[str] = []

    def fail_backup(_source: Path, _destination: Path, _today: date) -> Path:
        order.append("backup")
        raise RuntimeError("password=secret Cookie=private JWT=private " + "x" * 1000)

    async def record_retention(_session, _now):
        order.append("retention")

    monkeypatch.setattr("app.services.scheduler.backup_sqlite", fail_backup)
    monkeypatch.setattr(
        "app.services.scheduler.prune_operational_rows", record_retention
    )
    callback = make_sqlite_maintenance_callback(
        async_session_factory,
        source=tmp_path / "missing.sqlite3",
        destination=tmp_path / "backups",
        timezone=ZoneInfo("Europe/Rome"),
        clock=lambda: datetime(2026, 7, 19, 1, tzinfo=UTC),
    )

    await callback()

    assert order == ["backup", "retention"]
    async with async_session_factory() as verify:
        task = await verify.scalar(
            select(ScheduledTaskLog).where(
                ScheduledTaskLog.task_type == "sqlite_backup"
            )
        )
        assert task is not None
        assert task.status == "failed"
        assert len(task.message) <= 500
        assert "password=secret" not in task.message
        assert "Cookie=private" not in task.message


async def test_sqlite_maintenance_runs_retention_after_successful_backup(
    tmp_path, monkeypatch: pytest.MonkeyPatch
) -> None:
    await _reset_database()
    source = tmp_path / "source.sqlite3"
    with closing(sqlite3.connect(source)) as connection:
        connection.execute("CREATE TABLE marker (value TEXT)")
        connection.execute("INSERT INTO marker VALUES ('ok')")
    order: list[str] = []

    def observe_backup(source_path: Path, destination: Path, today: date) -> Path:
        order.append("backup")
        from app.services.sqlite_backup import backup_sqlite

        return backup_sqlite(source_path, destination, today)

    async def record_retention(_session, _now):
        order.append("retention")

    monkeypatch.setattr("app.services.scheduler.backup_sqlite", observe_backup)
    monkeypatch.setattr(
        "app.services.scheduler.prune_operational_rows", record_retention
    )
    callback = make_sqlite_maintenance_callback(
        async_session_factory,
        source=source,
        destination=tmp_path / "backups",
        timezone=ZoneInfo("Europe/Rome"),
        clock=lambda: datetime(2026, 7, 19, 1, tzinfo=UTC),
    )

    await callback()

    assert order == ["backup", "retention"]
    async with async_session_factory() as verify:
        task = await verify.scalar(
            select(ScheduledTaskLog).where(
                ScheduledTaskLog.task_type == "sqlite_backup"
            )
        )
        assert task is not None
        assert task.status == "success"


async def test_failed_offsite_copy_keeps_local_backup_and_reports_separate_failure(
    tmp_path, monkeypatch: pytest.MonkeyPatch
) -> None:
    await _reset_database()
    source = tmp_path / "source.sqlite3"
    with closing(sqlite3.connect(source)) as connection:
        connection.execute("CREATE TABLE marker (value TEXT)")
    from app.services.backup_copy import SshBackupDestination

    key = tmp_path / "key"
    known = tmp_path / "known"
    key.touch()
    known.touch()
    destination = SshBackupDestination("backup.example", "operator", "/snapshots", key, known)

    def fail_copy(_snapshot, _destination):
        raise RuntimeError("credential=secret")

    monkeypatch.setattr("app.services.scheduler.copy_verified_snapshot", fail_copy)
    callback = make_sqlite_maintenance_callback(
        async_session_factory, source=source, destination=tmp_path / "local",
        timezone=ZoneInfo("Europe/Rome"), copy_destination=destination,
        clock=lambda: datetime(2026, 7, 19, 1, tzinfo=UTC),
    )
    await callback()
    assert (tmp_path / "local" / "autolava-20260719.sqlite3").exists()
    async with async_session_factory() as session:
        rows = (await session.scalars(select(ScheduledTaskLog).where(
            ScheduledTaskLog.task_type.in_(("sqlite_backup", "sqlite_backup_copy"))
        ))).all()
    assert {row.task_type: row.status for row in rows} == {
        "sqlite_backup": "success", "sqlite_backup_copy": "failed"}
    assert all("secret" not in (row.message or "") for row in rows)


@pytest.mark.parametrize("outcome", ["success", "failed", "not_attempted", "disabled"])
async def test_automatic_baidu_upload_is_independent_of_local_backup_and_retention(
    tmp_path, monkeypatch, outcome, caplog
) -> None:
    await _reset_database()
    source = tmp_path / "source.sqlite3"
    if outcome != "not_attempted":
        with closing(sqlite3.connect(source)) as db:
            db.execute("CREATE TABLE marker (id INTEGER)")
    drive = BaiduBackup(tmp_path)
    order = []

    def transfer(self, snapshot):
        order.append(snapshot)
        if outcome == "failed":
            raise RuntimeError("secret-token")

    async def retain(_session, _now):
        order.append("retention")

    monkeypatch.setattr(BaiduBackup, "upload", transfer)
    monkeypatch.setattr("app.services.scheduler.prune_operational_rows", retain)
    callback = make_sqlite_maintenance_callback(
        async_session_factory, source=source, destination=tmp_path / "local",
        timezone=ZoneInfo("Europe/Rome"), baidu=drive,
        clock=lambda: datetime(2026, 7, 19, 1, tzinfo=UTC),
    )
    if outcome != "disabled":
        drive.target.write_text("AutoLava")
    await callback()
    snapshot = tmp_path / "local" / "autolava-20260719.sqlite3"
    assert snapshot.exists() == (outcome != "not_attempted")
    assert order == ([snapshot, "retention"] if outcome in {"success", "failed"} else ["retention"])
    async with async_session_factory() as session:
        rows = (await session.scalars(select(ScheduledTaskLog))).all()
    expected = {"sqlite_backup": "failed" if outcome == "not_attempted" else "success"}
    if outcome != "disabled":
        expected["sqlite_backup_baidu"] = outcome
    assert {row.task_type: row.status for row in rows} == expected
    assert "secret-token" not in caplog.text
    assert all("secret-token" not in row.message for row in rows)


@pytest.mark.parametrize("manual_weather", ["用户手工天气", None])
async def test_refresh_rechecks_weather_edited_after_network_wait(manual_weather: str | None) -> None:
    await _reset_database()
    async with async_session_factory() as setup:
        user = User(
            username="scheduler-race",
            password_hash="unused",
            role="admin",
            is_active=True,
        )
        store = Store(
            name="Race",
            address="Race address",
            latitude=Decimal("45.000000"),
            longitude=Decimal("9.000000"),
            timezone="Europe/Berlin",
            is_active=True,
        )
        setup.add_all([user, store])
        await setup.flush()
        target = datetime.now(ZoneInfo(store.timezone)).date()
        record = StoreDailyRecord(
            store_id=store.id,
            date=target,
            daily_revenue=0,
            is_open="营业",
            weather="旧天气",
            weather_auto="旧天气",
            weather_edited=False,
            created_by=user.id,
            updated_by=user.id,
        )
        setup.add(record)
        await setup.commit()
        record_id = record.id

    weather_started = asyncio.Event()
    release_weather = asyncio.Event()

    class ControlledWeather:
        async def get_daily(self, store, requested_date):
            weather_started.set()
            await release_weather.wait()
            return WeatherResult("晴", 0, 30.0, 20.0, 0.0)

    refresh_task = asyncio.create_task(
        make_refresh_callback(async_session_factory, ControlledWeather())()
    )
    await weather_started.wait()
    async with async_session_factory() as editor:
        current = await editor.get(StoreDailyRecord, record_id)
        assert current is not None
        current.weather = manual_weather
        current.weather_edited = True
        await editor.commit()
    release_weather.set()
    await refresh_task

    async with async_session_factory() as verify:
        refreshed = await verify.get(StoreDailyRecord, record_id)
        assert refreshed is not None
        assert refreshed.weather_edited is True
        assert refreshed.weather == manual_weather
        assert refreshed.weather_auto == "晴"


async def test_weather_fetches_overlap_and_store_writes_follow_id_order(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    await _reset_database()
    async with async_session_factory() as setup:
        stores = [
            Store(
                name=name,
                address=name,
                latitude=Decimal("45"),
                longitude=Decimal("9"),
                timezone="Europe/Berlin",
                is_active=True,
            )
            for name in ("One", "Two", "Three")
        ]
        setup.add_all(stores)
        await setup.commit()
        expected_order = [store.id for store in stores]

    seen_stores: set[int] = set()
    all_started = asyncio.Event()

    class ConcurrentWeather:
        async def get_daily(self, store, target):
            seen_stores.add(store.id)
            if len(seen_stores) == 3:
                all_started.set()
            await asyncio.wait_for(all_started.wait(), timeout=1)
            return WeatherResult("晴", 0, 30.0, 20.0, 0.0)

    write_order: list[int] = []

    async def record_write(service, store_id, *_args, **_kwargs):
        write_order.append(store_id)
        return []

    monkeypatch.setattr(
        "app.services.scheduler.BriefingService.regenerate", record_write
    )
    await make_refresh_callback(async_session_factory, ConcurrentWeather())()
    assert seen_stores == set(expected_order)
    assert write_order == expected_order


async def test_refresh_logs_truthful_success_when_no_stores() -> None:
    await _reset_database()
    weather = AsyncMock(side_effect=AssertionError("no stores"))
    await make_refresh_callback(async_session_factory, weather)()
    async with async_session_factory() as verify:
        task = await verify.scalar(select(ScheduledTaskLog))
        assert task is not None
        assert task.status == "success"
        assert task.message == "天气刷新完成：当前没有启用门店"
    weather.assert_not_awaited()


async def _held_ledger_write(
    store: Store, monkeypatch: pytest.MonkeyPatch
) -> tuple[asyncio.Event, asyncio.Task]:
    entered = asyncio.Event()
    release = asyncio.Event()
    target = datetime.now(ZoneInfo(store.timezone)).date()

    async def hold(*_args, **_kwargs):
        entered.set()
        await release.wait()
        return True, 456, target

    async def canonical(*_args, **_kwargs):
        return SimpleNamespace(id=456, date=target)

    async def no_transaction() -> None:
        return None

    async def fresh_access(*_args, **_kwargs):
        return SimpleNamespace(id=77), store

    monkeypatch.setattr(LedgerService, "_upsert_locked", hold)
    monkeypatch.setattr(LedgerService, "_find_record", canonical)
    monkeypatch.setattr(
        ledger_service_module, "require_fresh_store_access", fresh_access
    )
    task = asyncio.create_task(
        LedgerService(
            SimpleNamespace(
                commit=no_transaction,
                rollback=no_transaction,
            )
        ).upsert(
            store_id=store.id,
            record_date=target,
            payload={},
            actor_id=77,
        )
    )
    await entered.wait()
    return release, task


async def test_ledger_write_blocks_scheduler_store_write_but_not_weather_fetch(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    await _reset_database()
    async with async_session_factory() as setup:
        store = Store(
            name="Shared lock store",
            address="Shared lock store",
            latitude=Decimal("45"),
            longitude=Decimal("9"),
            timezone="Europe/Berlin",
            is_active=True,
        )
        setup.add(store)
        await setup.commit()

    release_ledger, ledger_task = await _held_ledger_write(store, monkeypatch)
    weather_entered = asyncio.Event()
    scheduler_write_entered = asyncio.Event()

    class ObservableWeather:
        async def get_daily(self, store, target):
            weather_entered.set()
            return WeatherResult("晴", 0, 30.0, 20.0, 0.0)

    async def observe_store_write(*_args, **_kwargs):
        scheduler_write_entered.set()
        return []

    monkeypatch.setattr(BriefingService, "regenerate", observe_store_write)
    refresh_task = asyncio.create_task(
        make_refresh_callback(async_session_factory, ObservableWeather())()
    )
    await asyncio.wait_for(weather_entered.wait(), timeout=1)
    try:
        await asyncio.wait_for(scheduler_write_entered.wait(), timeout=0.05)
        was_blocked = False
    except TimeoutError:
        was_blocked = True
    release_ledger.set()
    await asyncio.gather(ledger_task, refresh_task)
    assert was_blocked is True
    assert scheduler_write_entered.is_set()


async def test_ledger_write_blocks_scheduler_task_log_commit(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    await _reset_database()
    detached_store = Store(
        id=999,
        name="Lock holder",
        address="Lock holder",
        latitude=Decimal("45"),
        longitude=Decimal("9"),
        timezone="Europe/Berlin",
        is_active=False,
    )
    release_ledger, ledger_task = await _held_ledger_write(
        detached_store, monkeypatch
    )
    refresh_task = asyncio.create_task(
        make_refresh_callback(
            async_session_factory,
            AsyncMock(side_effect=AssertionError("no active stores")),
        )()
    )
    await asyncio.sleep(0.05)
    was_blocked = not refresh_task.done()
    release_ledger.set()
    await asyncio.gather(ledger_task, refresh_task)
    assert was_blocked is True
    async with async_session_factory() as verify:
        assert await verify.scalar(select(ScheduledTaskLog.id)) is not None
