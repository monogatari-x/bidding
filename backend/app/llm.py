"""模型网关客户端（Anthropic 协议，公司 llm-transfer）。

约定：
- 只走 Settings.llm_base_url 指定的获准端点，不自动换供应商；
- API Key 绝不出现在日志/异常信息里；
- 每次调用返回 usage，供 UsageEvent 记账（D5 接任务表后落库）。
"""
import json
import ssl
import time
import logging
from urllib.parse import urlparse
from dataclasses import dataclass, field

import httpx

from app.config import settings
logger = logging.getLogger(__name__)


NETWORK_FAILURE_HINTS = {
    "tls": "连接模型网关时 TLS 握手中断，请检查当前网络或代理线路；尚未取得模型响应。",
    "timeout": "等待模型网关响应超时；尚未取得本批结果。",
    "proxy": "连接代理失败，请检查代理是否在当前网络可达。",
    "connection": "无法建立模型网关连接，请检查当前网络、域名解析及网关入口。",
    "protocol": "模型网关连接被中途断开；尚未取得本批结果。",
    "other": "模型网关网络请求失败，请检查当前网络连接。",
}


def network_failure_reason(exc: httpx.HTTPError) -> str:
    """Classify locally; never expose raw errors containing URLs or credentials."""
    current, seen = exc, set()
    while current is not None and id(current) not in seen:
        seen.add(id(current))
        if isinstance(current, ssl.SSLError) or any(
            marker in str(current).upper() for marker in ("[SSL:", "CERTIFICATE_VERIFY_FAILED", "TLSV1_ALERT")
        ):
            return "tls"
        current = current.__cause__ or current.__context__
    if isinstance(exc, httpx.TimeoutException):
        return "timeout"
    if isinstance(exc, httpx.ProxyError):
        return "proxy"
    if isinstance(exc, httpx.ConnectError):
        return "connection"
    if isinstance(exc, httpx.ProtocolError):
        return "protocol"
    return "other"


class LLMError(Exception):
    def __init__(self, code: str, message: str, status: int | None = None, *, network_reason: str | None = None):
        self.code = code
        self.status = status
        self.network_reason = network_reason
        super().__init__(message)


@dataclass
class LLMResult:
    text: str
    thinking: str
    model: str
    input_tokens: int
    output_tokens: int
    raw: dict
    requested_model: str = ""


@dataclass
class ToolLoopResult:
    """工具执行循环的聚合结果（D19）。

    - text：各轮文本按顺序拼接，最终回答在末尾；
    - tool_calls：逐次调用审计（name/input 摘要/状态/耗时/结果长度/错误）；
    - messages：完整对话（含原样 assistant content 与 tool_result），供排查与复现；
    - stop_reason：最后一轮网关返回的 stop_reason（end_turn / tool_use / max_tokens…）。
    """

    text: str
    thinking: str
    model: str
    input_tokens: int
    output_tokens: int
    tool_calls: list[dict] = field(default_factory=list)
    rounds: int = 0
    stop_reason: str = ""
    messages: list[dict] = field(default_factory=list)
    raw: dict = field(default_factory=dict)


_MAX_TOOL_RESULT_CHARS = 24000


def quality_client(client_type=None):
    """Same authorized endpoint/key, explicit requested and expected quality model.

    Keeping the constructor injectable preserves offline tests without weakening
    response identity checks in the real client.
    """
    client = (client_type or AnthropicCompatClient)()
    requested = settings.llm_quality_model.strip()
    expected = settings.llm_quality_expected_model.strip()
    if not requested or not expected:
        raise LLMError('LLM_NOT_CONFIGURED', '请明确配置方案生成的请求模型及预期回显模型，不能自动回退到通用别名。')
    client.model = requested
    client.expected_model = expected
    client.timeout = max(getattr(client, 'timeout', 0) or 0, settings.llm_quality_timeout_seconds)
    return client


def _summarize_input(value, limit: int = 300) -> str:
    try:
        text = json.dumps(value, ensure_ascii=False, default=str)
    except (TypeError, ValueError):
        text = str(value)
    return text[:limit]


class AnthropicCompatClient:
    """模型客户端。按 provider 分派协议（类名保留以兼容既有 53 处调用）：

    - anthropic（默认）：Anthropic Messages API，公司 llm-transfer 网关；
    - openai：OpenAI 兼容 Chat Completions，如 DeepSeek 官方（https://api.deepseek.com）。

    两种协议在请求体、鉴权头、响应解析与 tool calling 格式上均不同，内部按 provider 分流；
    Anthropic 路径行为与历史版本逐字一致。
    """

    def __init__(
        self,
        base_url: str | None = None,
        api_key: str | None = None,
        model: str | None = None,
        timeout: float | None = None,
        provider: str | None = None,
    ):
        self.base_url = (base_url or settings.llm_base_url).rstrip("/")
        self.api_key = api_key or settings.llm_api_key
        self.model = model or settings.llm_model
        self.timeout = timeout or settings.llm_timeout_seconds
        self.provider = (provider or getattr(settings, "llm_provider", "") or "anthropic").strip().lower()
        if self.provider not in ("anthropic", "openai"):
            raise LLMError("LLM_NOT_CONFIGURED", f"未知的模型协议 provider={self.provider}（支持 anthropic/openai）")
        if not self.base_url or not self.api_key:
            raise LLMError("LLM_NOT_CONFIGURED", "模型网关未配置（检查 BIDPOC_LLM_* 环境变量或 backend/.env）")

    # ---- OpenAI 兼容协议辅助 ----

    @property
    def is_openai(self) -> bool:
        # 兼容绕过 __init__ 的构造（既有测试/桩对象）：缺省按 anthropic 处理
        return str(getattr(self, "provider", "anthropic") or "anthropic").lower() == "openai"

    @property
    def handles_transport_retries(self):
        return self.is_openai

    def _verified_model(self, actual: str | None) -> str:
        expected = getattr(self, 'expected_model', '')
        if expected and actual != expected:
            raise LLMError('LLM_MODEL_MISMATCH',
                           f'模型回显与配置不符：请求 {self.model}，预期 {expected}，实际 {actual or "未提供"}；本次结果未采用。')
        return actual or self.model

    def _openai_chat_url(self) -> str:
        base = self.base_url.rstrip("/")
        if base.endswith("/v1"):
            return f"{base}/chat/completions"
        return f"{base}/v1/chat/completions"

    @staticmethod
    def _to_openai_tool(tool: dict) -> dict:
        """Anthropic tools({name,description,input_schema}) → OpenAI tools(function/parameters)。"""
        if isinstance(tool, dict) and tool.get("type") == "function":
            return tool
        return {
            "type": "function",
            "function": {
                "name": str(tool.get("name") or ""),
                "description": str(tool.get("description") or ""),
                "parameters": tool.get("input_schema") or {"type": "object", "properties": {}},
            },
        }

    def _post_openai(self, payload: dict, *, retries: int = 1) -> dict:
        """OpenAI 兼容协议请求。对 5xx 与空/非对象响应做指数退避重试（供应商侧抖动不应直接失败）。"""
        headers = {
            "Authorization": f"Bearer {self.api_key}",
            "content-type": "application/json",
        }
        last_error = ""
        from app.services.generation_runtime import progress
        deadline = time.monotonic() + getattr(self, 'total_request_timeout', 360.0)
        for attempt in range(retries + 1):
            remaining = deadline - time.monotonic()
            if remaining <= 0:
                raise LLMError('LLM_NETWORK_ERROR', NETWORK_FAILURE_HINTS['timeout'], network_reason='timeout')
            progress('model_wait', transport_attempt=attempt + 1, timeout_seconds=round(min(self.timeout, remaining), 1))
            try:
                resp = httpx.post(self._openai_chat_url(), json=payload, headers=headers, timeout=min(self.timeout, remaining))
            except httpx.HTTPError as e:
                reason = network_failure_reason(e)
                last_error = NETWORK_FAILURE_HINTS[reason]
                if attempt < retries:
                    progress('model_retry', reason=reason, transport_attempt=attempt + 2)
                    logger.warning('LLM transport retry reason=%s attempt=%s', reason, attempt + 2)
                    time.sleep(2 ** attempt)
                    continue
                raise LLMError("LLM_NETWORK_ERROR", last_error, network_reason=reason) from e
            if resp.status_code >= 500:
                last_error = f"模型网关返回 {resp.status_code}：{resp.text[:300]}"
                if attempt < retries:
                    progress('model_retry', reason='upstream_error', transport_attempt=attempt + 2)
                    time.sleep(2 ** attempt)
                    continue
                raise LLMError("LLM_API_ERROR", last_error, status=resp.status_code)
            if resp.status_code != 200:
                raise LLMError(
                    "LLM_API_ERROR",
                    f"模型网关返回 {resp.status_code}：{resp.text[:300]}",
                    status=resp.status_code,
                )
            data = resp.json()
            if not isinstance(data, dict):
                # 供应商偶发返回空体 / null：重试；仍失败则明确报错，避免下游 None.get
                last_error = f"模型返回非预期响应（HTTP {resp.status_code}）：{resp.text[:200]!r}"
                if attempt < retries:
                    time.sleep(2 ** attempt)
                    continue
                raise LLMError("LLM_API_ERROR", last_error, status=resp.status_code)
            if data.get("error"):
                err = data.get("error") or {}
                if isinstance(err, dict) and str(err.get("type") or "") in ("internal_error", "server_error") and attempt < retries:
                    last_error = str(err)[:300]
                    time.sleep(2 ** attempt)
                    continue
                raise LLMError("LLM_API_ERROR", str(err)[:300])
            return data
        raise LLMError("LLM_API_ERROR", last_error or "模型请求失败")

    def _chat_openai(self, system: str, messages: list[dict], max_tokens: int, tools: list[dict] | None, thinking: bool = False) -> LLMResult:
        convo: list[dict] = []
        if system:
            convo.append({"role": "system", "content": system})
        for item in messages or []:
            convo.append({"role": str(item.get("role")), "content": item.get("content")})
        payload: dict = {"model": self.model, "messages": convo, "max_tokens": max_tokens}
        # This is a documented DeepSeek extension, not a generic OpenAI parameter.
        # Ignoring False on that endpoint lets reasoning consume the entire JSON budget.
        if urlparse(self.base_url).hostname == 'api.deepseek.com':
            payload['thinking'] = {'type': 'enabled' if thinking else 'disabled'}
        if tools:
            payload["tools"] = [self._to_openai_tool(t) for t in tools]
            payload["tool_choice"] = "auto"
        data = self._post_openai(payload)
        choices = data.get("choices") or [{}]
        message = (choices[0] or {}).get("message") or {}
        usage = data.get("usage") or {}
        return LLMResult(
            text=str(message.get("content") or ""),
            thinking=str(message.get("reasoning_content") or ""),
            model=self._verified_model(data.get("model")),
            input_tokens=int(usage.get("prompt_tokens", 0) or 0),
            output_tokens=int(usage.get("completion_tokens", 0) or 0),
            raw=data,
            requested_model=self.model,
        )

    def chat(self, system: str, messages: list[dict], max_tokens: int = 2048, thinking: bool = False, *, tools: list[dict] | None = None) -> LLMResult:
        if self.is_openai:
            return self._chat_openai(system, messages, max_tokens, tools, thinking)
        payload = {
            "model": self.model,
            "max_tokens": max_tokens,
            "system": system,
            "messages": messages,
        }
        if tools:
            payload["tools"] = tools
        # 思考型模型默认关思考：结构化抽取场景 thinking 会吃掉输出额度（实测 16k 全耗尽正文 0 字）
        if not thinking:
            payload["thinking"] = {"type": "disabled"}
        headers = {
            "x-api-key": self.api_key,
            "anthropic-version": "2023-06-01",
            "content-type": "application/json",
        }
        try:
            resp = httpx.post(
                f"{self.base_url}/v1/messages", json=payload, headers=headers, timeout=self.timeout
            )
        except httpx.HTTPError as e:
            reason = network_failure_reason(e)
            raise LLMError("LLM_NETWORK_ERROR", NETWORK_FAILURE_HINTS[reason], network_reason=reason) from e
        if resp.status_code != 200:
            # 不回显请求头/密钥；只回状态码与响应体片段
            raise LLMError(
                "LLM_API_ERROR",
                f"模型网关返回 {resp.status_code}：{resp.text[:300]}",
                status=resp.status_code,
            )
        data = resp.json()
        if data.get("type") == "error":
            raise LLMError("LLM_API_ERROR", str(data.get("error", {}).get("message", ""))[:300])
        text_parts = [b.get("text", "") for b in data.get("content", []) if b.get("type") == "text"]
        thinking_parts = [
            b.get("thinking", "") for b in data.get("content", []) if b.get("type") == "thinking"
        ]
        usage = data.get("usage", {})
        return LLMResult(
            text="\n".join(p for p in text_parts if p),
            thinking="\n".join(p for p in thinking_parts if p),
            model=self._verified_model(data.get("model")),
            input_tokens=int(usage.get("input_tokens", 0) or 0),
            output_tokens=int(usage.get("output_tokens", 0) or 0),
            raw=data,
            requested_model=self.model,
        )

    def chat_with_tools(
        self,
        system: str,
        messages: list[dict],
        tools: list[dict],
        *,
        max_rounds: int = 4,
        budget: int = 8,
        on_tool_call=None,
        max_tokens: int = 2048,
        thinking: bool = False,
        purpose: str = "",
    ) -> ToolLoopResult:
        """工具执行循环（D19）：tool_use → 执行 → tool_result 回传 → 多轮。

        协议要点（Anthropic Messages API）：
        - 回传 assistant 消息时必须**原样携带上一轮完整 content 数组**（含 tool_use 块；
          若网关在思考开启时返回 thinking 块，也必须原样带回），否则网关 400；
        - 每个 tool_use 都必须在紧随其后的 user 消息里有一条对应 tool_use_id 的 tool_result，
          包括预算耗尽/未知工具/执行异常的情况（否则网关同样 400）。

        语义：
        - `budget` 是本次生成允许的**实际执行**工具调用总数（默认 8）；
        - 工具执行异常不中断循环，以 `is_error=True` 的 tool_result 回传，让模型自行处理；
        - 网关/网络错误仍抛 LLMError（评审口径：不是工具的问题，不掩盖）。
        """
        if not isinstance(tools, list) or not tools:
            raise ValueError("chat_with_tools 需要非空 tools 定义")
        if not callable(on_tool_call):
            raise ValueError("chat_with_tools 需要可调用的 on_tool_call(name, input)")
        if self.is_openai:
            return self._chat_with_tools_openai(
                system, messages, tools,
                max_rounds=max_rounds, budget=budget, on_tool_call=on_tool_call,
                max_tokens=max_tokens, purpose=purpose,
            )

        convo: list[dict] = [
            {"role": str(item.get("role")), "content": item.get("content")}
            for item in (messages or [])
        ]
        texts: list[str] = []
        thinking_texts: list[str] = []
        audit: list[dict] = []
        model = ""
        input_tokens = 0
        output_tokens = 0
        stop_reason = ""
        budget_hit = False
        executed = 0
        rounds = 0
        last_raw: dict = {}

        for round_no in range(1, max(1, int(max_rounds)) + 1):
            rounds = round_no
            result = self.chat(
                system,
                convo,
                max_tokens=max_tokens,
                thinking=thinking,
                tools=tools,
            )
            model = result.model or model
            input_tokens += int(result.input_tokens or 0)
            output_tokens += int(result.output_tokens or 0)
            last_raw = result.raw or {}
            stop_reason = str(last_raw.get("stop_reason") or "")
            if result.text:
                texts.append(result.text)
            if result.thinking:
                thinking_texts.append(result.thinking)

            blocks = list(last_raw.get("content") or [])
            calls = [b for b in blocks if isinstance(b, dict) and b.get("type") == "tool_use"]
            if not calls:
                break

            # 原样保留整轮 assistant content（含 thinking / text / tool_use），不得重建
            convo.append({"role": "assistant", "content": blocks})
            replies: list[dict] = []
            executed_this_round = 0
            for call in calls:
                tool_id = str(call.get("id") or "")
                name = str(call.get("name") or "")
                args = call.get("input") if isinstance(call.get("input"), dict) else {}
                if executed >= budget:
                    audit.append(
                        {
                            "round": round_no,
                            "name": name,
                            "input_summary": _summarize_input(args),
                            "status": "budget_exhausted",
                            "executed": False,
                            "elapsed_ms": 0,
                            "result_chars": 0,
                            "error": "",
                        }
                    )
                    replies.append(
                        {
                            "type": "tool_result",
                            "tool_use_id": tool_id,
                            "content": "本次生成的工具调用预算已用尽，未执行该调用。请依据已取得的资料继续，或说明资料缺口。",
                            "is_error": True,
                        }
                    )
                    continue

                executed += 1
                executed_this_round += 1
                started = time.monotonic()
                try:
                    value = on_tool_call(name, args)
                    is_error = False
                    error_text = ""
                except Exception as exc:  # noqa: BLE001 - 工具异常不中断整体
                    value = {
                        "error": type(exc).__name__,
                        "message": str(exc)[:200],
                    }
                    is_error = True
                    error_text = f"{type(exc).__name__}: {str(exc)[:200]}"
                elapsed_ms = int((time.monotonic() - started) * 1000)
                if isinstance(value, str):
                    payload = value
                else:
                    try:
                        payload = json.dumps(value, ensure_ascii=False, default=str)
                    except (TypeError, ValueError):
                        payload = str(value)
                if len(payload) > _MAX_TOOL_RESULT_CHARS:
                    payload = payload[:_MAX_TOOL_RESULT_CHARS] + "…（结果已截断）"
                audit.append(
                    {
                        "round": round_no,
                        "name": name,
                        "input_summary": _summarize_input(args),
                        "status": "error" if is_error else "ok",
                        "executed": True,
                        "elapsed_ms": elapsed_ms,
                        "result_chars": len(payload),
                        "error": error_text,
                    }
                )
                replies.append(
                    {
                        "type": "tool_result",
                        "tool_use_id": tool_id,
                        "content": payload,
                        "is_error": is_error,
                    }
                )
            convo.append({"role": "user", "content": replies})
            if executed >= budget:
                budget_hit = True
                if not executed_this_round:
                    # 连续一轮没有任何实际执行：模型仍在要工具但预算已耗尽 → 停止
                    break
        else:
            # 用完 max_rounds 仍在请求工具：明确标记，不静默当作正常结束
            stop_reason = "max_rounds_reached"


        return ToolLoopResult(
            text="\n".join(texts).strip(),
            thinking="\n".join(thinking_texts).strip(),
            model=model or self.model,
            input_tokens=input_tokens,
            output_tokens=output_tokens,
            tool_calls=audit,
            rounds=rounds,
            # 预算已耗尽优先标记（即便模型随后正常收尾，也要让调用方知道资料被截断）
            stop_reason="budget_exhausted" if budget_hit else stop_reason,
            messages=convo,
            raw=last_raw,
        )

    def _chat_with_tools_openai(
        self,
        system: str,
        messages: list[dict],
        tools: list[dict],
        *,
        max_rounds: int = 4,
        budget: int = 8,
        on_tool_call=None,
        max_tokens: int = 2048,
        purpose: str = "",
    ) -> ToolLoopResult:
        """OpenAI 兼容协议下的工具循环（DeepSeek 官方等）。

        与 Anthropic 版的差异：
        - assistant 消息回传 {"role":"assistant","content":..., "tool_calls":[...]}；
        - 工具结果回传 {"role":"tool","tool_call_id":..., "content":...}（每条一个消息）；
        - stop_reason 取 choices[0].finish_reason（"tool_calls" / "stop" / "length"）。
        预算、异常不中断、审计字段与 Anthropic 版保持同名同义。
        """
        openai_tools = [self._to_openai_tool(t) for t in tools]
        convo: list[dict] = []
        if system:
            convo.append({"role": "system", "content": system})
        for item in messages or []:
            convo.append({"role": str(item.get("role")), "content": item.get("content")})

        texts: list[str] = []
        thinking_texts: list[str] = []
        audit: list[dict] = []
        model = ""
        input_tokens = 0
        output_tokens = 0
        stop_reason = ""
        budget_hit = False
        executed = 0
        rounds = 0
        last_raw: dict = {}

        for round_no in range(1, max(1, int(max_rounds)) + 1):
            rounds = round_no
            payload: dict = {"model": self.model, "messages": convo, "max_tokens": max_tokens,
                             "tools": openai_tools, "tool_choice": "auto"}
            data = self._post_openai(payload)
            last_raw = data
            model = str(data.get("model") or model or self.model)
            usage = data.get("usage") or {}
            input_tokens += int(usage.get("prompt_tokens", 0) or 0)
            output_tokens += int(usage.get("completion_tokens", 0) or 0)
            choice = (data.get("choices") or [{}])[0] or {}
            message = choice.get("message") or {}
            stop_reason = str(choice.get("finish_reason") or "")
            text = str(message.get("content") or "")
            reasoning = str(message.get("reasoning_content") or "")
            if text:
                texts.append(text)
            if reasoning:
                thinking_texts.append(reasoning)

            calls = list(message.get("tool_calls") or [])
            if not calls:
                break

            # 原样回传 assistant 消息（含 tool_calls），OpenAI 协议要求
            convo.append({"role": "assistant", "content": message.get("content"), "tool_calls": calls})
            executed_this_round = 0
            for call in calls:
                fn = call.get("function") or {}
                tool_id = str(call.get("id") or "")
                name = str(fn.get("name") or "")
                raw_args = fn.get("arguments")
                try:
                    args = json.loads(raw_args) if isinstance(raw_args, str) and raw_args.strip() else (
                        raw_args if isinstance(raw_args, dict) else {}
                    )
                except (TypeError, ValueError):
                    args = {}
                if executed >= budget:
                    audit.append({
                        "round": round_no, "name": name, "input_summary": _summarize_input(args),
                        "status": "budget_exhausted", "executed": False, "elapsed_ms": 0,
                        "result_chars": 0, "error": "",
                    })
                    convo.append({
                        "role": "tool", "tool_call_id": tool_id,
                        "content": "本次生成的工具调用预算已用尽，未执行该调用。请依据已取得的资料继续，或说明资料缺口。",
                    })
                    continue

                executed += 1
                executed_this_round += 1
                started = time.monotonic()
                try:
                    value = on_tool_call(name, args)
                    is_error = False
                    error_text = ""
                except Exception as exc:  # noqa: BLE001 - 工具异常不中断整体
                    value = {"error": type(exc).__name__, "message": str(exc)[:200]}
                    is_error = True
                    error_text = f"{type(exc).__name__}: {str(exc)[:200]}"
                elapsed_ms = int((time.monotonic() - started) * 1000)
                if isinstance(value, str):
                    payload_text = value
                else:
                    try:
                        payload_text = json.dumps(value, ensure_ascii=False, default=str)
                    except (TypeError, ValueError):
                        payload_text = str(value)
                if len(payload_text) > _MAX_TOOL_RESULT_CHARS:
                    payload_text = payload_text[:_MAX_TOOL_RESULT_CHARS] + "…（结果已截断）"
                audit.append({
                    "round": round_no, "name": name, "input_summary": _summarize_input(args),
                    "status": "error" if is_error else "ok", "executed": True,
                    "elapsed_ms": elapsed_ms, "result_chars": len(payload_text), "error": error_text,
                })
                convo.append({"role": "tool", "tool_call_id": tool_id, "content": payload_text})
            if executed >= budget:
                budget_hit = True
                if not executed_this_round:
                    break
        else:
            stop_reason = "max_rounds_reached"

        return ToolLoopResult(
            text="\n".join(texts).strip(),
            thinking="\n".join(thinking_texts).strip(),
            model=model or self.model,
            input_tokens=input_tokens,
            output_tokens=output_tokens,
            tool_calls=audit,
            rounds=rounds,
            stop_reason="budget_exhausted" if budget_hit else stop_reason,
            messages=convo,
            raw=last_raw,
        )
