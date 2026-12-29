"""Small, bounded client for DeepSeek's OpenAI-compatible tool protocol."""

import asyncio
import json
from dataclasses import dataclass, field
from functools import lru_cache
from ssl import SSLContext

import httpx

from app.core.config import get_settings

COMPLETIONS_URL = "https://api.deepseek.com/chat/completions"
MAX_CONTENT = 12_000
MAX_CALLS = 12
MAX_ARGUMENTS = 8_192


@lru_cache(maxsize=1)
def _tls_context() -> SSLContext:
    # Loading trust roots can block for seconds on Windows. Reuse the verified
    # context across requests without sharing client cookies or authorization.
    return httpx.create_ssl_context()


class ModelError(Exception):
    """Only user-safe, local messages may leave this boundary."""


@dataclass
class ToolCall:
    id: str = ""
    name: str = ""
    arguments: str = ""

    def wire(self) -> dict:
        return {
            "id": self.id,
            "type": "function",
            "function": {"name": self.name, "arguments": self.arguments},
        }


@dataclass
class Reply:
    text: str = ""
    calls: list[ToolCall] = field(default_factory=list)

    def append(self, delta: dict) -> None:
        self.text += delta.get("content") or ""
        if len(self.text) > MAX_CONTENT:
            raise ModelError("回答过长，请缩小提问范围。")
        for position, fragment in enumerate(delta.get("tool_calls") or []):
            index = fragment.get("index", position)
            if type(index) is not int or not 0 <= index <= len(self.calls) or index >= MAX_CALLS:
                raise ModelError("工具调用过多或顺序异常，请分次提问。")
            if index == len(self.calls):
                self.calls.append(ToolCall())
            call = self.calls[index]
            function = fragment.get("function") or {}
            call.id += fragment.get("id") or ""
            call.name += function.get("name") or ""
            call.arguments += function.get("arguments") or ""
            if len(call.arguments) > MAX_ARGUMENTS or max(len(call.id), len(call.name)) > 128:
                raise ModelError("操作信息过长，请分次处理。")

    def validate(self, reason: str | None) -> None:
        if reason == "length":
            raise ModelError("回答达到长度限制，请缩小范围再试。")
        if reason == "content_filter":
            raise ModelError("模型未能回答这项请求，请调整提问。")
        if reason == "tool_calls" and self.calls:
            if all(c.id and c.name for c in self.calls) and len({c.id for c in self.calls}) == len(
                self.calls
            ):
                return
        if reason == "stop" and not self.calls and self.text.strip():
            return
        raise ModelError("模型返回不完整，请重试。")


async def _read_response(response: httpx.Response) -> Reply:
    reply = Reply()
    if "application/json" in response.headers.get("content-type", ""):
        raw = bytearray()
        async for part in response.aiter_bytes():
            if len(raw) + len(part) > 512_000:
                raise ModelError("模型返回过大，请缩小查询范围。")
            raw.extend(part)
        choice = json.loads(raw)["choices"][0]
        reply.append(choice["message"])
        reply.validate(choice["finish_reason"])
        return reply
    size = 0
    reason = None
    async for line in response.aiter_lines():
        size += len(line)
        if size > 2_000_000:
            raise ModelError("模型返回过大，请缩小查询范围。")
        if not line.startswith("data:"):
            continue
        data = line[5:].strip()
        if data == "[DONE]":
            reply.validate(reason)
            return reply
        chunk = json.loads(data)
        choices = chunk.get("choices")
        if choices == [] and chunk.get("usage"):
            continue
        choice = choices[0]
        if reason is not None or choice.get("index", 0) != 0:
            raise ModelError("模型返回顺序异常，请重试。")
        reply.append(choice.get("delta") or {})
        reason = choice.get("finish_reason")
    raise ModelError("连接已中断，未完成的操作不会提交。")


_ERRORS = {
    401: "DeepSeek 密钥无效，请检查服务端配置。",
    402: "DeepSeek 账户余额不足，请联系管理员。",
    429: "DeepSeek 请求较多，请稍后重试。",
}


async def complete(messages: list[dict], tools: list[dict]) -> Reply:
    settings = get_settings()
    token = settings.deepseek_api_key.get_secret_value().strip()
    if not token:
        raise ModelError("尚未配置 DeepSeek 密钥，请联系管理员。")
    body = {
        "model": settings.deepseek_model.strip(),
        "messages": messages,
        **({"tools": tools} if tools else {}),
        "thinking": {"type": "disabled"},
        "max_tokens": 4096,
        "stream": True,
    }
    try:
        tls = await asyncio.to_thread(_tls_context)
        async with httpx.AsyncClient(
            verify=tls,
            trust_env=settings.deepseek_use_system_proxy,
            timeout=httpx.Timeout(45, connect=10),
        ) as client:
            async with client.stream(
                "POST",
                COMPLETIONS_URL,
                headers={"Authorization": "Bearer " + token},
                json=body,
            ) as response:
                if response.status_code != 200:
                    raise ModelError(
                        _ERRORS.get(response.status_code, "DeepSeek 暂时无法提供回答，请稍后重试。")
                    )
                return await _read_response(response)
    except httpx.TimeoutException:
        raise ModelError("等待 DeepSeek 响应超时，请重试。") from None
    except httpx.HTTPError:
        raise ModelError("无法连接到 DeepSeek，请稍后重试。") from None
    except (ValueError, TypeError, AttributeError, IndexError, KeyError, RecursionError):
        raise ModelError("模型响应格式异常，请重试。") from None
