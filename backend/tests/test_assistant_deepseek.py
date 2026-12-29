"""Exercise the same transport used locally, never a real provider key."""

import json

import httpx
import pytest
import respx

from app.assistant.deepseek import COMPLETIONS_URL, ModelError, complete


@pytest.fixture(autouse=True)
def fake_settings(monkeypatch):
    monkeypatch.setenv("AUTOLAVA_DEEPSEEK_API_KEY", "fixture-key")


@pytest.mark.parametrize("setting,expected", [(None, True), ("false", False)])
async def test_proxy_setting_is_per_client_and_keeps_tls_verification(
    monkeypatch, setting, expected
):
    import ssl

    from app.core.config import get_settings

    if setting is None:
        monkeypatch.delenv("AUTOLAVA_DEEPSEEK_USE_SYSTEM_PROXY", raising=False)
    else:
        monkeypatch.setenv("AUTOLAVA_DEEPSEEK_USE_SYSTEM_PROXY", setting)
    get_settings.cache_clear()
    original = httpx.AsyncClient
    seen = []

    def client(**kwargs):
        seen.append(kwargs.get("trust_env", True))
        assert kwargs["verify"].verify_mode == ssl.CERT_REQUIRED
        assert kwargs["verify"].check_hostname
        return original(**kwargs)

    with respx.mock() as mock:
        mock.post(COMPLETIONS_URL).return_value = stream({"content": "OK"}, reason="stop")
        monkeypatch.setattr(httpx, "AsyncClient", client)
        assert (await complete([], [])).text == "OK"
    assert seen == [expected]


def stream(*deltas, reason="tool_calls", end=True):
    chunks = [{"choices": [{"delta": delta, "finish_reason": None}]} for delta in deltas]
    chunks.append({"choices": [{"delta": {}, "finish_reason": reason}]})
    body = "".join("data: " + json.dumps(chunk) + "\n\n" for chunk in chunks)
    return httpx.Response(200, text=": keep-alive\n\n" + body + ("data: [DONE]\n\n" if end else ""))


async def test_parallel_streamed_arguments_are_joined_only_after_finish():
    with respx.mock() as mock:
        route = mock.post(COMPLETIONS_URL).respond(
            200, json={"choices": [{"message": {"content": "OK"}, "finish_reason": "stop"}]}
        )
        assert (await complete([], [])).text == "OK"
        route.return_value = stream(
            {"role": "assistant", "content": "", "reasoning_content": "private"},
            {
                "tool_calls": [
                    {
                        "index": 0,
                        "id": "one",
                        "function": {"name": "calculate", "arguments": '{"ex'},
                    },
                    {
                        "index": 1,
                        "id": "two",
                        "function": {"name": "query_rules", "arguments": "{"},
                    },
                ]
            },
            {
                "tool_calls": [
                    {"index": 1, "function": {"arguments": "}"}},
                    {"index": 0, "function": {"arguments": 'pression":"2+3"}'}},
                ]
            },
        )
        reply = await complete([{"role": "user", "content": "算一下"}], [{"type": "function"}])
        assert reply.text == ""
        assert [(c.id, c.name, c.arguments) for c in reply.calls] == [
            ("one", "calculate", '{"expression":"2+3"}'),
            ("two", "query_rules", "{}"),
        ]
        request = route.calls.last.request
        assert request.headers["Authorization"] == "Bearer fixture-key"
        payload = json.loads(request.content)
        assert payload["thinking"] == {"type": "disabled"}
        assert payload["stream"] is True
        assert payload["model"] == "deepseek-flash"
        assert "fixture-key" not in request.content.decode()
        route.return_value = stream({"content": "你"}, {"content": "好"}, reason="stop")
        assert (await complete([], [])).text == "你好"


@pytest.mark.parametrize("status", [401, 402, 429, 500])
async def test_remote_message_and_keys_do_not_leak(status):
    with respx.mock() as mock:
        mock.post(COMPLETIONS_URL).respond(status, text="remote trace fixture-key")
        with pytest.raises(ModelError) as error:
            await complete([], [])
        assert "remote trace" not in str(error.value)
        assert "fixture-key" not in str(error.value)


@pytest.mark.parametrize("reason,end", [("stop", False), ("aborted", True), ("length", True)])
async def test_broken_stream_cannot_become_actionable(reason, end):
    with respx.mock() as mock:
        mock.post(COMPLETIONS_URL).return_value = stream(
            {"tool_calls": [{"id": "id", "function": {"name": "prepare", "arguments": "{}"}}]},
            reason=reason,
            end=end,
        )
        with pytest.raises(ModelError):
            await complete([], [])
