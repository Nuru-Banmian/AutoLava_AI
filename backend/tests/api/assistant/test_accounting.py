import asyncio
import json

from sqlalchemy import func, select

from app.models.assistant import AssistantOperation
from app.models.identity import Store

DAY = "2025-11-12"
DEBIT = ("prepare_ledger_save", {"date": DAY, "daily_revenue": 520})
COMPARE = (
    "query_analytics",
    {
        "start": "2025-11-01",
        "end": "2025-11-30",
        "compare": "last_month",
        "display": "bar",
    },
)


async def test_reconcile_then_confirm_and_requery_the_known_example(site):
    for month, daily, amount in (("2025-10", 7800, 1200), ("2025-11", 7600, 500)):
        await site.save(month + "-01", daily)
        invoice = await site.invoice(month, amount)
        assert (
            await site.desktop.post(
                f"/api/settlements/1/records/{invoice['id']}/confirm",
                json={"revision": 1},
            )
        ).status_code == 200
    await site.invoice("2025-11", 400)
    for day in [DAY, "2025-11-13"]:
        await site.save(day, state="未统计")

    message = await site.send(
        "比较10月",
        COMPARE,
        "本月收入 99999 欧。",
        start="2025-11-01",
        end="2025-11-30",
    )
    assert "99999" not in message["text"] and "€8.100" in message["text"]
    assert "总收入差额 −€900" in message["text"] and "已确认结算差额 −€700" in message["text"]
    assert "台账差额 −€200" in message["text"]
    assert "未统计日期为 2025-11-12、2025-11-13" in message["text"]
    assert "经营日均台账营业额 €7.600" in message["text"]
    assert message["blocks"][0]["type"] == "bar"
    assert any(e["date"] == DAY for e in message["evidence"])
    assert any(e["kind"] == "analysis" for e in message["evidence"])
    latest = json.loads(site.model.sent[-1][0][-1]["content"])
    assert latest["current"]["total_income"] == 8100
    assert latest["previous"]["total_income"] == 9000
    assert latest["delta"]["daily_ledger_revenue"] == -200
    assert latest["delta"]["confirmed_settlement_income"] == -700
    assert latest["current"]["unreported_dates"] == [DAY, "2025-11-13"]
    proposal = await site.send("12 号实际营业额 520", DEBIT, "已保存")
    card = proposal["cards"][0]
    assert "已保存" not in proposal["text"] and card["status"] == "pending"
    assert "payload" not in card and "target_key" not in card
    ack = await site.send("好的")
    assert "尚未提交" in ack["text"] and not ack["cards"]
    assert (await site.desktop.get(f"/api/ledger/1/{DAY}")).json()["is_open"] == "未统计"
    receipt = await site.decide(card, client=site.mobile)
    assert receipt["status"] == "done" and receipt["processed_at"]
    assert receipt["evidence"][0]["identity"]
    again = await site.send("现在差多少", COMPARE, "差额为 380 欧")
    assert "总收入差额 −€380" in again["text"] and again["blocks"] != message["blocks"]
    assert "€8.620" in again["text"] and "未统计日期为 2025-11-13" in again["text"]
    assert (await site.get())["messages"][1]["blocks"] == message["blocks"]
    actual = (await site.desktop.get("/api/charts/1?start=2025-11-01&end=2025-11-30")).json()
    assert actual["income_summary"]["total_income"] == 8620
    assert actual["period_coverage"]["unreported_days"] == 1


async def test_same_numbers_cannot_change_business_metric_sign_date_or_receipt(site):
    await site.save("2025-10-01", 1300)
    await site.save("2025-11-01", 400)
    await site.save(DAY, state="未统计")
    await site.invoice("2025-11", 300, name="North Fleet")
    filters = {"company_name": "  north   FLEET  ", "opening_month": "2025-11"}
    message = await site.send(
        "核对这两个月和待到账",
        [COMPARE, ("query_settlements", filters)],
        "总收入 €300，已到账 €300，增加 €900。15 号休息。建议先核对未统计日期。",
    )
    text = message["text"]
    assert "总收入差额 −€900" in text and "已知总收入 €400" in text
    assert "总收入 €300" not in text and "增加" not in text and "已到账" not in text
    assert "15 号" not in text and "未统计日期为 2025-11-12" in text
    assert "North Fleet" in text and "待到账 €300" in text
    assert "建议先核对未统计日期" in text and not message["cards"]
    proposal = await site.send(
        "先核对 North Fleet 整笔到账", ("prepare_settlement_confirm", filters), "已到账"
    )
    assert proposal["cards"][0]["status"] == "pending" and "已到账" not in proposal["text"]


async def test_ledger_lookup_needs_explicit_detail_request_for_weather_and_event(site):
    await site.save(DAY, 300)
    body = (await site.desktop.get(f"/api/ledger/1/{DAY}")).json()
    config = (await site.desktop.get(f"/api/ledger/1/{DAY}/form-config")).json()
    response = await site.desktop.put(
        f"/api/ledger/1/{DAY}",
        json={
            "expected_revision": body["revision"],
            "expected_identity": body["identity"],
            "expected_config_revision": config["config_revision"],
            "is_open": "营业",
            "daily_revenue": 300,
            "weather": "晴",
            "weather_edited": True,
            "activity": "私人记录",
        },
    )
    assert response.status_code == 200
    dates = {"start": DAY, "end": DAY}
    message = await site.send("当天营业额", ("query_ledger", dates), "当天休息")
    assert "2025-11-12 营业 €300" in message["text"] and "休息" not in message["text"]
    assert "私人记录" not in str(site.model.sent[-1][0])
    assert "weather" not in json.loads(site.model.sent[-1][0][-1]["content"])["rows"][0]
    detail = await site.send(
        "当天事件和天气", ("query_ledger", {**dates, "details": True}), "当天是阴天"
    )
    assert "私人记录" in detail["text"] and "记录天气「晴」" in detail["text"]
    assert "阴天" not in detail["text"]


async def test_multi_day_edit_and_explicit_per_card_confirmation(site):
    fields = [
        DEBIT,
        ("prepare_ledger_save", {"date": "2025-11-13", "is_open": "休息"}),
        ("prepare_ledger_save", {"date": "2025-11-14", "daily_revenue": 300}),
    ]
    message = await site.send("记三天账", fields, "完成")
    first, second, third = message["cards"]
    await site.decide(first)
    assert (await site.decide(second, "skip"))["status"] == "skipped"
    await site.decide(third, fields={"daily_revenue": "1"}, expected=422)
    revised = await site.decide(third, "edit", fields={"daily_revenue": "350"})
    assert revised["version"] == third["version"] + 1
    await site.decide(third, expected=409)
    assert (await site.decide(revised))["status"] == "done"
    assert (await site.desktop.get("/api/ledger/1/2025-11-14")).json()["daily_revenue"] == 350
    assert (await site.desktop.get("/api/ledger/1/2025-11-13")).status_code == 404
    assert (await site.desktop.get(f"/api/ledger/1/{DAY}")).json()["daily_revenue"] == 520


async def test_action_collision_two_clients_one_receipt_and_replay(site):
    card = (await site.send("补记", DEBIT, "请确认"))["cards"][0]
    body = {"epoch": site.epoch, "version": card["version"], "command": "confirm"}
    for actor, code in ((site.owner, 409), (site.employee, 403)):
        response = await actor.post(site.base + "/cards/" + card["id"], json=body)
        assert response.status_code == code
    assert (
        await site.mobile.post("/api/assistant/2/cards/" + card["id"], json=body)
    ).status_code == 409
    first, second = await asyncio.gather(site.decide(card), site.decide(card, client=site.mobile))
    assert first == second == await site.decide(card)
    async with site.sessions() as db:
        assert await db.scalar(select(func.count()).select_from(AssistantOperation)) == 1
    actual = (await site.desktop.get(f"/api/ledger/1/{DAY}")).json()
    assert actual["revision"] == 1
    assert actual["daily_revenue"] == 520
    assert actual["created_by"] == 2


async def test_changed_record_requires_new_preview_and_rebuilt_target_cannot_be_touched(site):
    await site.save(DAY, 400)
    card = (await site.send("改到 520", DEBIT, "草稿"))["cards"][0]
    await site.save(DAY, 440)
    await site.decide(card, expected=409)
    changed = (await site.get())["messages"][-1]["cards"][0]
    assert changed["status"] == "stale"
    updated = await site.decide(changed, "refresh")
    assert "440" in str(updated["lines"]) and updated["status"] == "pending"
    await site.decide(updated)
    original = (await site.desktop.get("/api/ledger/1/" + DAY)).json()
    delete = ("prepare_ledger_delete", {"date": DAY})
    preview = (await site.send("删除这天", delete, "请核对"))["cards"][0]
    await site.decide(preview, expected=422)
    reviewed = await site.decide(preview, "review_delete")
    assert reviewed["status"] == "delete_review"
    await site.decide(reviewed, "skip")
    assert (await site.mobile.get("/api/ledger/1/" + DAY)).json()["identity"] == original[
        "identity"
    ]
    old = (await site.send("删除这天", delete, "再看一下"))["cards"][0]
    reviewed = await site.decide(old, "review_delete")
    assert (
        await site.mobile.request(
            "DELETE",
            "/api/ledger/1/" + DAY,
            json={
                "expected_revision": original["revision"],
                "expected_identity": original["identity"],
            },
        )
    ).status_code == 204
    await site.save(DAY, 520)
    await site.decide(reviewed, expected=409)
    assert (await site.mobile.get("/api/ledger/1/" + DAY)).json()["identity"] != original[
        "identity"
    ]
    new = (await site.send("删除这条新记录", delete, "核对"))["cards"][0]
    assert (await site.decide(await site.decide(new, "review_delete")))["status"] == "done"
    assert (await site.mobile.get("/api/ledger/1/" + DAY)).status_code == 404


async def test_invoice_duplicates_only_selected_record_and_revoke(site):
    first, second = await site.invoice("2025-11", 300), await site.invoice("2025-11", 300)
    lookup = {"company_name": "Fleet", "opening_month": "2025-11", "amount": 300}
    confirm = ("prepare_settlement_confirm", lookup)
    partial = await site.send("只收了一半", confirm, "没有提交")
    assert not partial["cards"]
    reply = await site.send("确认其中一张发票到账", confirm, "请确认")
    proposal = reply["cards"][0]
    assert proposal["status"] == "incomplete"
    await site.decide(proposal, expected=422)
    revised = await site.decide(proposal, "edit", fields={"record_id": str(first["id"])})
    assert revised["status"] == "pending"
    done = await site.decide(revised)
    assert done["status"] == "done" and done["evidence"][0]["identity"] == first["identity"]
    path = "/api/settlements/1/months/2025-11"
    month = (await site.mobile.get(path)).json()
    assert month["confirmed_settlement_income"] == 300
    assert month["pending_amount"] == 300 and month["daily_ledger_revenue"] == 0
    assert {r["id"]: r["status"] for r in month["records"]} == {
        first["id"]: "confirmed",
        second["id"]: "pending",
    }
    revoke = await site.send("上笔确认错了，撤销", ("prepare_settlement_revoke", lookup), "撤销")
    await site.decide(revoke["cards"][0])
    month = (await site.desktop.get(path)).json()
    assert month["monthly_total"] == 0 and month["pending_amount"] == 600
    question = await site.send(
        "还有哪些未到账", ("query_settlements", {"status": "pending"}), "有两笔"
    )
    assert len(question["evidence"]) == 2
    async with site.sessions.begin() as session:
        (await session.get(Store, 1)).company_settlement_enabled = False
    hidden = (await site.get())["messages"][-1]
    assert not hidden["evidence"] and "隐藏" in hidden["text"]
    last = await site.send("现在能看发票吗", "请检查开关。")
    assert last["status"] == "done"
    assert "Fleet" not in str(site.model.sent[-1][0])


async def test_same_day_merged_conflicts_and_multiple_delete_rejected(site):
    await site.save(DAY, 200)
    await site.save("2025-11-13", 100)
    other = ("prepare_ledger_save", {"date": DAY, "activity": "清点"})
    msg = await site.send("改金额并更新事件", [DEBIT, other], "OK")
    assert len(msg["cards"]) == 1
    await site.decide(msg["cards"][0])
    latest = (await site.desktop.get("/api/ledger/1/" + DAY)).json()
    assert latest["activity"] == "清点" and latest["daily_revenue"] == 520
    deletes = [("prepare_ledger_delete", {"date": day}) for day in (DAY, "2025-11-13")]
    assert not (await site.send("删两条", deletes, "一次一条"))["cards"]
    conflicts = [("prepare_ledger_save", {"date": DAY, "daily_revenue": n}) for n in [11, 12]]
    assert not (await site.send("或许11或许12", conflicts, "需要确认金额"))["cards"]
