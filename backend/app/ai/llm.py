"""Anthropic Claude wrapper with a clean live / offline switch.

* Live when ``settings.anthropic_api_key`` is set and ``settings.llm_force_offline`` is false.
* Every failure (auth, rate limit, API status, network, refusal, truncation) is recorded in the
  status and re-raised as ``LlmUnavailable`` so the caller can fall back to the offline engine
  for that step. An authentication failure switches the process to offline until restart.
* No request sends ``temperature`` / ``top_p`` / ``top_k``, a thinking budget, an assistant
  prefill or a forced ``tool_choice``: current-generation models reject them.
* The client can be injected (``LlmClient(client=fake)``) for offline unit tests.
"""
from __future__ import annotations

import json
import logging
import threading
from dataclasses import dataclass, field
from typing import Any, Callable, Iterator

from app.ai.util import extract_json, now_iso, truncate
from app.config import settings
from app.contracts import LlmStatus, ToolCall

log = logging.getLogger(__name__)

OFFLINE_ENGINE = "Rule + template engine grounded in retrieved guidelines"
PROVIDER = "anthropic"

#: Models for which the server-side refusal fallback is requested (clinical text can trip a
#: safety classifier; the API then re-runs the request on a fallback model inside the same call).
_REFUSAL_FALLBACK_MODELS = frozenset({
    "claude-opus-5-5", "claude-opus-5", "claude-sonnet-5-5", "claude-fable-5-1", "claude-fable-5-2",
})
_FALLBACK_BETA = "server-side-fallback-2026-07-01"
#: Model families that do not accept ``output_config.effort``.
_NO_EFFORT_PREFIXES = ("claude-haiku-4-5", "claude-sonnet-4-5", "claude-3")


class LlmUnavailable(RuntimeError):
    """A live call was not possible or failed. Callers fall back to the offline engine."""


@dataclass
class LlmResult:
    text: str
    model: str
    input_tokens: int = 0
    output_tokens: int = 0
    llm_calls: int = 1
    stop_reason: str | None = None
    tool_calls: list[ToolCall] = field(default_factory=list)


@dataclass
class ToolSpec:
    """A client-side tool the model may call during ``LlmClient.run_tools``."""

    name: str
    description: str
    input_schema: dict[str, Any]
    handler: Callable[..., Any]

    def definition(self) -> dict[str, Any]:
        return {"name": self.name, "description": self.description,
                "input_schema": self.input_schema, "strict": True}


def _usage(response: Any) -> tuple[int, int]:
    usage = getattr(response, "usage", None)
    if usage is None:
        return 0, 0
    input_tokens = sum(int(getattr(usage, name, 0) or 0) for name in
                       ("input_tokens", "cache_creation_input_tokens", "cache_read_input_tokens"))
    return input_tokens, int(getattr(usage, "output_tokens", 0) or 0)


def _text(response: Any) -> str:
    parts = [getattr(block, "text", "") for block in (getattr(response, "content", None) or [])
             if getattr(block, "type", None) == "text"]
    return "".join(parts).strip()


class LlmClient:
    def __init__(self, client: Any | None = None, *, api_key: str | None = None,
                 model: str | None = None, fast_model: str | None = None,
                 force_offline: bool | None = None) -> None:
        self._api_key = settings.anthropic_api_key if api_key is None else api_key
        self.model = model or settings.anthropic_model
        self.fast_model = fast_model or settings.anthropic_fast_model or self.model
        self._force_offline = settings.llm_force_offline if force_offline is None else force_offline
        self._client = client
        self._injected = client is not None
        self._lock = threading.Lock()
        self._auth_failed = False
        self._last_error: str | None = None
        self._last_checked_at = now_iso()
        self._totals = {"llm_calls": 0, "input_tokens": 0, "output_tokens": 0}

    # ---- mode --------------------------------------------------------------------------
    @property
    def key_present(self) -> bool:
        return bool(self._api_key) or self._injected

    @property
    def live(self) -> bool:
        return self.key_present and not self._force_offline and not self._auth_failed

    def status(self) -> LlmStatus:
        """No network call: the mode is decided from settings plus the last live-call error."""
        with self._lock:
            last_error, checked = self._last_error, self._last_checked_at
        if self._force_offline:
            reason = "LLM_FORCE_OFFLINE=true, using the offline rule and template engine"
        elif not self.key_present:
            reason = "No ANTHROPIC_API_KEY found, using the offline rule and template engine"
        elif self._auth_failed:
            reason = f"Last live call failed: {last_error}. Offline engine in use until restart"
        elif last_error:
            reason = f"ANTHROPIC_API_KEY is set. Last live call failed and that step used the offline engine: {last_error}"
        else:
            reason = "ANTHROPIC_API_KEY is set"
        live = self.live
        return {
            "mode": "live" if live else "offline", "provider": PROVIDER,
            "model": self.model if live else None, "key_present": self.key_present,
            "reason": reason, "offline_engine": OFFLINE_ENGINE, "last_error": last_error,
            "last_checked_at": checked,
        }

    def usage_totals(self) -> dict[str, int]:
        with self._lock:
            return dict(self._totals)

    # ---- plumbing ----------------------------------------------------------------------
    def _sdk(self) -> Any:
        if self._client is None:
            with self._lock:
                if self._client is None:
                    import anthropic  # imported lazily: importing app.ai must stay cheap

                    self._client = anthropic.Anthropic(
                        api_key=self._api_key, timeout=settings.llm_timeout_seconds, max_retries=2)
        return self._client

    def _record_ok(self, input_tokens: int, output_tokens: int) -> None:
        with self._lock:
            self._last_error = None
            self._last_checked_at = now_iso()
            self._totals["llm_calls"] += 1
            self._totals["input_tokens"] += input_tokens
            self._totals["output_tokens"] += output_tokens

    def _record_error(self, message: str, *, auth: bool = False) -> LlmUnavailable:
        message = truncate(message, 300)
        with self._lock:
            self._last_error = message
            self._last_checked_at = now_iso()
            if auth:
                self._auth_failed = True
        log.warning("LLM call failed (%s)", message)
        return LlmUnavailable(message)

    def _require_live(self) -> None:
        if not self.live:
            raise LlmUnavailable("LLM is in offline mode")

    def _params(self, *, system: str, messages: list[dict[str, Any]], model: str, max_tokens: int,
                effort: str | None, tools: list[dict[str, Any]] | None) -> dict[str, Any]:
        params: dict[str, Any] = {
            "model": model, "max_tokens": max_tokens, "messages": messages,
            # The system prompt is the stable prefix: mark it cacheable.
            "system": [{"type": "text", "text": system, "cache_control": {"type": "ephemeral"}}],
        }
        if effort and not model.startswith(_NO_EFFORT_PREFIXES):
            params["output_config"] = {"effort": effort}
        if tools:
            params["tools"] = tools          # tool_choice stays "auto" (forcing is rejected)
        return params

    def _endpoint(self, model: str) -> tuple[Any, dict[str, Any]]:
        """(messages resource, extra kwargs). Uses the beta endpoint with the server-side
        refusal fallback where the model supports it."""
        client = self._sdk()
        beta = getattr(client, "beta", None)
        if model in _REFUSAL_FALLBACK_MODELS and beta is not None and hasattr(beta, "messages"):
            return beta.messages, {"betas": [_FALLBACK_BETA], "fallbacks": "default"}
        return client.messages, {}

    @staticmethod
    def _minimal(params: dict[str, Any]) -> dict[str, Any]:
        minimal = {key: params[key] for key in ("model", "max_tokens", "messages") }
        minimal["system"] = params["system"][0]["text"]
        if "tools" in params:
            minimal["tools"] = [{k: v for k, v in tool.items() if k != "strict"} for tool in params["tools"]]
        return minimal

    def _create(self, params: dict[str, Any]) -> Any:
        """One Messages API call with the documented error chain (most specific first)."""
        import anthropic

        self._require_live()
        resource, extra = self._endpoint(params["model"])
        try:
            try:
                response = resource.create(**params, **extra)
            except anthropic.BadRequestError as exc:
                # An optional parameter is not accepted by this model / account: retry once
                # with the plain request (no effort, cache marker, strict tools or fallback).
                log.info("Retrying with a minimal request after 400: %s", exc)
                response = self._sdk().messages.create(**self._minimal(params))
        except anthropic.AuthenticationError as exc:
            raise self._record_error(f"Authentication failed: {exc}", auth=True) from exc
        except anthropic.PermissionDeniedError as exc:
            raise self._record_error(f"Permission denied: {exc}", auth=True) from exc
        except anthropic.RateLimitError as exc:
            raise self._record_error(f"Rate limited: {exc}") from exc
        except anthropic.APIStatusError as exc:
            raise self._record_error(f"API error {exc.status_code}: {exc}") from exc
        except anthropic.APIConnectionError as exc:
            raise self._record_error(f"Network error: {exc}") from exc
        except LlmUnavailable:
            raise
        except Exception as exc:  # defensive: never let an SDK surprise abort a pipeline step
            raise self._record_error(f"{type(exc).__name__}: {exc}") from exc
        self._check_stop(response)
        return response

    def _check_stop(self, response: Any) -> None:
        stop = getattr(response, "stop_reason", None)
        if stop == "refusal":
            details = getattr(response, "stop_details", None)
            category = getattr(details, "category", None) if details is not None else None
            raise self._record_error(f"Model declined the request (refusal{': ' + str(category) if category else ''})")
        if stop == "max_tokens":
            raise self._record_error("Response was cut off at max_tokens")

    def _model(self, fast: bool) -> str:
        return self.fast_model if fast else self.model

    # ---- public calls ------------------------------------------------------------------
    def complete(self, system: str, user: str, *, fast: bool = False, max_tokens: int | None = None,
                 effort: str | None = "medium") -> LlmResult:
        """One system + user exchange, returns the text reply."""
        model = self._model(fast)
        params = self._params(system=system, messages=[{"role": "user", "content": user}], model=model,
                              max_tokens=max_tokens or settings.llm_max_tokens, effort=effort, tools=None)
        response = self._create(params)
        input_tokens, output_tokens = _usage(response)
        self._record_ok(input_tokens, output_tokens)
        return LlmResult(text=_text(response), model=getattr(response, "model", None) or model,
                         input_tokens=input_tokens, output_tokens=output_tokens,
                         stop_reason=getattr(response, "stop_reason", None))

    def complete_json(self, system: str, user: str, *, fast: bool = False, max_tokens: int | None = None,
                      effort: str | None = "medium",
                      validate: Callable[[Any], Any] | None = None) -> tuple[Any, LlmResult]:
        """JSON reply, parsed defensively. One retry on a parse or validation failure, then
        ``LlmUnavailable`` (the caller falls back to the offline engine)."""
        total = LlmResult(text="", model=self._model(fast), llm_calls=0)
        prompt = user
        last_error = "invalid JSON"
        for attempt in range(2):
            result = self.complete(system, prompt, fast=fast, max_tokens=max_tokens, effort=effort)
            total.text, total.model, total.stop_reason = result.text, result.model, result.stop_reason
            total.input_tokens += result.input_tokens
            total.output_tokens += result.output_tokens
            total.llm_calls += 1
            try:
                data = extract_json(result.text)
                if validate is not None:
                    data = validate(data)
                return data, total
            except (ValueError, KeyError, TypeError) as exc:
                last_error = str(exc) or type(exc).__name__
                prompt = (f"{user}\n\nYour previous reply could not be used ({truncate(last_error, 160)}). "
                          "Reply again with ONLY the JSON value described in the instructions.")
        raise self._record_error(f"Invalid JSON from the model after one retry: {last_error}")

    def run_tools(self, system: str, user: str, tools: list[ToolSpec], *, fast: bool = False,
                  max_tokens: int | None = None, effort: str | None = "medium",
                  max_rounds: int = 4) -> LlmResult:
        """Manual agentic loop: the model may call the given client-side tools (``tool_choice``
        auto) until it produces a final text answer."""
        model = self._model(fast)
        handlers = {tool.name: tool for tool in tools}
        messages: list[dict[str, Any]] = [{"role": "user", "content": user}]
        total = LlmResult(text="", model=model, llm_calls=0)
        for _ in range(max_rounds + 1):
            params = self._params(system=system, messages=messages, model=model,
                                  max_tokens=max_tokens or settings.llm_max_tokens, effort=effort,
                                  tools=[tool.definition() for tool in tools])
            response = self._create(params)
            input_tokens, output_tokens = _usage(response)
            self._record_ok(input_tokens, output_tokens)
            total.input_tokens += input_tokens
            total.output_tokens += output_tokens
            total.llm_calls += 1
            total.model = getattr(response, "model", None) or model
            total.stop_reason = getattr(response, "stop_reason", None)
            if total.stop_reason != "tool_use":
                total.text = _text(response)
                return total
            # Echo the assistant turn unchanged (thinking blocks included), then answer every
            # tool call in ONE user message.
            messages.append({"role": "assistant", "content": response.content})
            results: list[dict[str, Any]] = []
            for block in response.content:
                if getattr(block, "type", None) != "tool_use":
                    continue
                spec = handlers.get(block.name)
                args = block.input if isinstance(block.input, dict) else {}
                try:
                    if spec is None:
                        raise KeyError(f"unknown tool {block.name}")
                    allowed = set(spec.input_schema.get("properties", {}))
                    output = spec.handler(**{k: v for k, v in args.items() if k in allowed})
                    content, is_error = json.dumps(output, ensure_ascii=False), False
                except Exception as exc:
                    content, is_error = f"Tool error: {exc}", True
                total.tool_calls.append({
                    "name": block.name, "args_summary": truncate(json.dumps(args, ensure_ascii=False), 140),
                    "result_summary": truncate(content, 160)})
                results.append({"type": "tool_result", "tool_use_id": block.id, "content": content,
                                "is_error": is_error})
            messages.append({"role": "user", "content": results})
        raise self._record_error("Tool loop did not converge")

    def stream(self, system: str, messages: list[dict[str, Any]], *, fast: bool = False,
               max_tokens: int | None = None, effort: str | None = "low") -> Iterator[tuple[str, Any]]:
        """Streaming text generation. Yields ``("delta", str)`` chunks and finally
        ``("final", LlmResult)``. Raises ``LlmUnavailable`` on any failure."""
        import anthropic

        self._require_live()
        model = self._model(fast)
        params = self._params(system=system, messages=messages, model=model,
                              max_tokens=max_tokens or settings.llm_max_tokens, effort=effort, tools=None)
        resource, extra = self._endpoint(model)
        parts: list[str] = []
        try:
            with resource.stream(**params, **extra) as stream:
                for text in stream.text_stream:
                    parts.append(text)
                    yield "delta", text
                final = stream.get_final_message()
        except anthropic.AuthenticationError as exc:
            raise self._record_error(f"Authentication failed: {exc}", auth=True) from exc
        except anthropic.RateLimitError as exc:
            raise self._record_error(f"Rate limited: {exc}") from exc
        except anthropic.APIStatusError as exc:
            raise self._record_error(f"API error {exc.status_code}: {exc}") from exc
        except anthropic.APIConnectionError as exc:
            raise self._record_error(f"Network error: {exc}") from exc
        except LlmUnavailable:
            raise
        except Exception as exc:
            raise self._record_error(f"{type(exc).__name__}: {exc}") from exc
        self._check_stop(final)
        input_tokens, output_tokens = _usage(final)
        self._record_ok(input_tokens, output_tokens)
        yield "final", LlmResult(text=(_text(final) or "".join(parts)).strip(),
                                 model=getattr(final, "model", None) or model,
                                 input_tokens=input_tokens, output_tokens=output_tokens,
                                 stop_reason=getattr(final, "stop_reason", None))


_LLM: LlmClient | None = None
_LLM_LOCK = threading.Lock()


def get_llm() -> LlmClient:
    global _LLM
    if _LLM is None:
        with _LLM_LOCK:
            if _LLM is None:
                _LLM = LlmClient()
    return _LLM


def set_llm(client: LlmClient | None) -> None:
    """Replace the process-wide client (tests inject a fake; ``None`` resets to settings)."""
    global _LLM
    with _LLM_LOCK:
        _LLM = client
