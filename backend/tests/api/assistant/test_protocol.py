"""Start at the authenticated chat endpoint and mock only the provider HTTP exchange."""

import json

import httpx
import respx

from app.assistant import deepseek
from app.assistant.deepseek import COMPLETIONS_URL, complete


def _stream(*deltas, reason="tool_calls"):
    events = [{"delta": delta, "finish_reason": None} for delta in deltas]
    events.append({"delta": {}, "finish_reason": reason})
    chunks = ["data: " + json.dumps({"choices": [event]}) + "\n\n" for event in events]
    return httpx.Response(
        200,
        headers={"Content-Type": "text/event-stream"},
        text=": keep-alive\n\n" + "".join(chunks) + "data: [DONE]\n\n",
    )


async def test_streamed_tools_round_trip_through_the_authenticated_chat_api(site, monkeypatch):
    monkeypatch.setattr(deepseek, "complete", complete)
    await site.save("2025-11-12", state="未统计")
    with respx.mock() as provider:
        route = provider.post(COMPLETIONS_URL)
        route.side_effect = [
            _stream(
                {
                    "tool_calls": [
                        {
                            "index": 0,
                            "id": "read",
                            "function": {"name": "query_ledger", "arguments": '{"start":'},
                        },
                        {
                            "index": 1,
                            "id": "sum",
                            "function": {"name": "calculate", "arguments": '{"expression":"(5'},
                        },
                    ]
                },
                {
                    "tool_calls": [
                        {"index": 1, "function": {"arguments": '0+2)*10"}'}},
                        {"index": 0, "function": {"arguments": '"2025-11-12","end":"2025-11-12"}'}},
                    ]
                },
            ),
            _stream(
                {
                    "tool_calls": [
                        {
                            "index": 0,
                            "id": "draft",
                            "function": {
                                "name": "prepare_ledger_save",
                                "arguments": '{"date":"2025-11-12","daily_revenue":520}',
                            },
                        }
                    ]
                }
            ),
            _stream({"content": "请核对。"}, reason="stop"),
        ]
        reply = await site.send("核对 2025 年 11 月 12 日，将营业额补为 (50+2)×10")
        assert reply["status"] == "done"
        assert route.call_count == 3
        requests = [json.loads(call.request.content) for call in route.calls]
        assert not site.model.sent
        assert "isolated-model-test" not in str(requests)
        assert site.epoch not in str(requests)
        assert "expected_revision" not in str(requests)
        offered = {tool["function"]["name"] for tool in requests[0]["tools"]}
        assert {"query_ledger", "calculate", "prepare_ledger_save"} <= offered
        assert not {"execute_action", "confirm", "execute_sql"} & offered
        second_turn = requests[1]["messages"]
        assert [item["tool_call_id"] for item in second_turn[-2:]] == ["read", "sum"]
        assert json.loads(second_turn[-2]["content"])["rows"][0]["status"] == "未统计"
        assert json.loads(second_turn[-1]["content"])["result"] == "520"
        last = requests[2]["messages"][-1]
        assert last["tool_call_id"] == "draft" and not json.loads(last["content"])["committed"]

    path = "/api/ledger/1/2025-11-12"
    assert (await site.desktop.get(path)).json()["daily_revenue"] is None
    assert len(reply["cards"]) == 1
    receipt = await site.decide(reply["cards"][0], client=site.mobile)
    assert receipt["status"] == "done"
    assert (await site.desktop.get(path)).json()["daily_revenue"] == 520


async def test_provider_interruption_after_prepare_never_publishes_a_pending_card(
    site, monkeypatch
):
    monkeypatch.setattr(deepseek, "complete", complete)
    with respx.mock() as provider:
        route = provider.post(COMPLETIONS_URL)
        route.side_effect = [
            _stream(
                {
                    "tool_calls": [
                        {
                            "id": "pending",
                            "function": {
                                "name": "prepare_ledger_save",
                                "arguments": '{"date":"2025-11-12","daily_revenue":500}',
                            },
                        }
                    ]
                }
            ),
            httpx.Response(429, text="private provider diagnostic"),
        ]
        turn = await site.send("11 月 12 日营业额 500 欧")
    assert turn["status"] == "error" and not turn["cards"]
    assert "private provider diagnostic" not in str(await site.get())
    assert (await site.desktop.get("/api/ledger/1/2025-11-12")).status_code == 404
