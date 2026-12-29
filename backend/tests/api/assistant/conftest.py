"""Real cookie sessions, independent connections and a deterministic model at the edge."""

import asyncio
import copy
import json
from collections import deque
from contextlib import AsyncExitStack
from uuid import uuid4

import bcrypt
import pytest
from httpx import ASGITransport, AsyncClient
from sqlalchemy import event
from sqlalchemy.ext.asyncio import async_sessionmaker, create_async_engine

from app.assistant import deepseek
from app.core.config import get_settings
from app.core.database import configure_sqlite, get_session, sqlite_url
from app.main import create_app
from app.models.base import Base
from app.models.identity import Store, StoreMember, User


class Model:
    def __init__(self):
        self.replies = deque()
        self.sent = []
        self.started = asyncio.Event()

    def last_tool_result(self):
        messages, _tools = self.sent[-1]
        return json.loads(next(m["content"] for m in reversed(messages) if m["role"] == "tool"))

    def queue(self, *steps):
        for step in steps:
            if isinstance(step, tuple):
                step = [step]
            if isinstance(step, list):
                calls = [
                    deepseek.ToolCall(uuid4().hex, name, json.dumps(args, ensure_ascii=False))
                    for name, args in step
                ]
                step = deepseek.Reply(calls=calls)
            if isinstance(step, str):
                step = deepseek.Reply(text=step)
            self.replies.append(step)

    async def __call__(self, messages, tools):
        self.sent.append((copy.deepcopy(messages), copy.deepcopy(tools)))
        self.started.set()
        reply = self.replies.popleft()
        if isinstance(reply, Exception):
            raise reply
        if isinstance(reply, asyncio.Event):
            await reply.wait()
            return deepseek.Reply(text="迟来的回答")
        return reply


class Site:
    def __init__(self, clients, model, sessions):
        self.desktop, self.mobile, self.owner, self.employee = clients
        self.model = model
        self.sessions = sessions
        self.base = "/api/assistant/1"

    async def get(self, *, client=None, path=None, **params):
        response = await (client or self.desktop).get(path or self.base, params=params)
        assert response.status_code == 200, response.text
        return response.json()

    async def send(self, text, *steps, client=None, request_id=None, start=None, end=None):
        self.model.queue(*steps)
        payload = {"epoch": self.epoch, "request_id": request_id or uuid4().hex, "text": text}
        if start:
            payload.update(range={"start": start, "end": end})
        reply = await (client or self.desktop).post(self.base + "/messages", json=payload)
        assert reply.status_code == 200, reply.text
        return reply.json()["messages"][-1]

    async def decide(self, card, command="confirm", *, client=None, expected=200, **values):
        body = {"epoch": self.epoch, "version": card["version"], "command": command, **values}
        response = await (client or self.desktop).post(
            self.base + "/cards/" + card["id"],
            json=body,
        )
        assert response.status_code == expected, response.text
        if expected == 200:
            return next(
                current
                for msg in response.json()["messages"]
                for current in msg["cards"]
                if current["id"] == card["id"]
            )
        return response.json()["detail"]

    async def save(self, day, amount=None, *, state="营业"):
        path = f"/api/ledger/1/{day}"
        config = (await self.desktop.get(path + "/form-config")).json()
        body = {
            "is_open": state,
            "daily_revenue": amount,
            "expected_identity": config["identity"],
            "expected_revision": config["revision"],
            "expected_config_revision": config["config_revision"],
        }
        response = await self.desktop.put(path, json=body)
        assert response.status_code in {200, 201}, response.text
        return response.json()

    async def invoice(self, month, amount, name="Fleet"):
        base = "/api/settlements/1/"
        companies = (await self.desktop.get(base + "companies")).json()
        company = next((c for c in companies if c["name"] == name), None)
        if not company:
            company = (await self.desktop.post(base + "companies", json={"name": name})).json()
        invoice = await self.desktop.post(
            base + "records",
            json={
                "opening_month": month,
                "amount": amount,
                "company_id": company["id"],
            },
        )
        assert invoice.status_code == 201, invoice.text
        return invoice.json()


@pytest.fixture
async def site(tmp_path, monkeypatch):
    monkeypatch.setenv("AUTOLAVA_DEEPSEEK_API_KEY", "isolated-model-test")
    get_settings.cache_clear()
    model = Model()
    monkeypatch.setattr(deepseek, "complete", model)
    engine = create_async_engine(sqlite_url(tmp_path / "test-assistant.db"))
    event.listen(engine.sync_engine, "connect", configure_sqlite)
    sessions = async_sessionmaker(engine, expire_on_commit=False)
    try:
        async with engine.begin() as connection:
            await connection.run_sync(Base.metadata.create_all)
        async with sessions.begin() as db:
            encoded = bcrypt.hashpw(b"synthetic", bcrypt.gensalt(rounds=4)).decode()
            db.add_all(
                [
                    User(id=1, username="test-primary", role="admin", password_hash=encoded),
                    User(id=2, username="manager", role="admin", password_hash=encoded),
                ]
            )
            await db.flush()
            db.add(User(id=3, username="clerk", role="user", password_hash=encoded, manager_id=1))
            db.add_all(
                [
                    Store(
                        id=i,
                        name=f"测试门店{i}",
                        address="example",
                        latitude=42,
                        longitude=12,
                        company_settlement_enabled=True,
                        wash_count_enabled=False,
                    )
                    for i in (1, 2, 3)
                ]
            )
            await db.flush()
            db.add_all([StoreMember(user_id=u, store_id=s) for u, s in [(2, 1), (2, 2), (3, 1)]])
        app = create_app(session_factory=sessions)

        async def session():
            async with sessions() as db:
                yield db

        app.dependency_overrides[get_session] = session
        async with AsyncExitStack() as stack:
            clients = []
            for username in ("manager", "manager", "test-primary", "clerk"):
                client = await stack.enter_async_context(
                    AsyncClient(
                        transport=ASGITransport(app=app),
                        base_url="http://testserver",
                    )
                )
                login = await client.post(
                    "/api/auth/login", json={"username": username, "password": "synthetic"}
                )
                assert login.status_code == 200
                clients.append(client)
            helper = Site(clients, model, sessions)
            helper.epoch = (await helper.get())["epoch"]
            yield helper
    finally:
        await engine.dispose()
