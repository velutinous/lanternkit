"""One call, `generate`, for every model connection. Structured output only, no silent fallback, no hidden retry."""
from __future__ import annotations

from dataclasses import dataclass
from typing import Any

from ..core import offline
from ..core.tool import UserError
from . import check, keys
from .check import BadAnswer, CheckFailed

# What each connection supports through LanternKit. “no” comes with the reason shown to people.
CAN = {
    "openai": {"text": True, "structured output": True, "vision": "LanternKit doesn't send images to a provider", "tool calls": "LanternKit tools are offered over MCP instead", "streaming": "Answers are checked whole before they're shown", "embeddings": "LanternKit uses its own local embedding model"},
}
CAN["anthropic"] = CAN["gemini"] = CAN["ollama"] = CAN["lmstudio"] = CAN["openai"]
DROPPED = {"minItems", "maxItems", "minLength", "maxLength", "pattern", "default", "minimum", "maximum"}


@dataclass(frozen=True)
class Reply:
    text: str
    provider: str
    model: str  # the name the provider reported, which can differ from the one asked for
    place: str  # local | cloud
    tokens_in: int | None = None
    tokens_out: int | None = None


class Meter:
    """Hard limits for one run. Everything is checked before a request is sent, using the worst case."""

    def __init__(self, max_requests: int = 1, max_output: int = 2000, seconds: float = 90, spend: float = 0.0,
                 price_in: float | None = None, price_out: float | None = None):
        self.max_requests, self.max_output, self.seconds, self.cap = max_requests, max_output, seconds, spend
        self.price_in, self.price_out = price_in, price_out  # USD per million tokens, entered by the person
        self.requests, self.spent, self._held = 0, 0.0, 0.0

    def before(self, cloud: bool, characters: str) -> None:
        if self.requests >= self.max_requests:
            raise UserError(f"This run is limited to {self.max_requests} model request{'s' if self.max_requests > 1 else ''}, retries included.")
        if cloud:
            if self.cap <= 0:
                raise UserError("Paid requests are off. The spending limit for hosted models is zero until you raise it.")
            if self.price_in is None or self.price_out is None:
                raise UserError("Enter your provider's current prices first. LanternKit won't guess them, so it can't check the limit.")
            most_in = len(characters.encode()) + 2000  # a token is at least one byte; the extra covers the wrapper
            self._held = (most_in * self.price_in + self.max_output * self.price_out) / 1e6
            if self.spent + self._held > self.cap:
                raise UserError(f"This could cost up to ${self.spent + self._held:.4f}, over your limit of ${self.cap:.4f}. Nothing was sent.")
            self.spent += self._held  # kept if the request fails, because the provider may still charge for it
        self.requests += 1

    def after(self, reply: Reply) -> None:
        if reply.place == "cloud" and reply.tokens_in is not None and reply.tokens_out is not None:
            self.spent += (reply.tokens_in * self.price_in + reply.tokens_out * self.price_out) / 1e6 - self._held


def simpler(schema: Any) -> Any:
    """Providers accept a subset of JSON Schema. The full schema is still checked here afterwards."""
    if isinstance(schema, dict):
        return {k: ({n: simpler(s) for n, s in v.items()} if k == "properties" else simpler(v)) for k, v in schema.items() if k not in DROPPED}
    return [simpler(s) for s in schema] if isinstance(schema, list) else schema


def generate(provider: str, model: str, system: str, user: str, schema: dict[str, Any], meter: Meter) -> Reply:
    if not check.MODEL.fullmatch(model):
        raise UserError("That model name has characters that aren't allowed.")
    cloud = provider in check.CLOUD
    if cloud and offline.active():
        raise UserError("LanternKit is offline here, so it can't use a hosted model. Use the LanternKit app or your own terminal.")
    if not cloud:
        about = check.inventory(provider).get(model)
        if about is None or check.runs_elsewhere(provider, model, about):
            raise UserError(f"{model} isn't installed on this computer. LanternKit won't switch to another model by itself.")
    meter.before(cloud, system + user + str(schema))
    reply = (_cloud if cloud else generate_local)(provider, model, system, user, simpler(schema), meter.max_output, meter.seconds)
    meter.after(reply)
    return reply


def generate_local(provider: str, model: str, system: str, user: str, schema: dict[str, Any], most: int, seconds: float = 90) -> Reply:
    talk = [{"role": "system", "content": system}, {"role": "user", "content": user}]
    if provider == "ollama":
        got = check.loopback("ollama", "/api/chat", {"model": model, "stream": False, "format": schema, "messages": talk, "options": {"temperature": 0, "num_predict": most}}, seconds)
        if got.get("done") is not True or got.get("done_reason") == "length":
            raise BadAnswer("The model stopped before it finished.")
        message, used = got.get("message"), (got.get("prompt_eval_count"), got.get("eval_count"))
    else:
        got = check.loopback("lmstudio", "/v1/chat/completions", {"model": model, "stream": False, "messages": talk, "temperature": 0, "max_tokens": most,
                                                                  "response_format": {"type": "json_schema", "json_schema": {"name": "answer", "strict": True, "schema": schema}}}, seconds)
        choices = got.get("choices")
        first = choices[0] if isinstance(choices, list) and choices and isinstance(choices[0], dict) else {}
        if first.get("finish_reason") != "stop":
            raise BadAnswer("The model stopped before it finished.")
        usage = got.get("usage") if isinstance(got.get("usage"), dict) else {}
        message, used = first.get("message"), (usage.get("prompt_tokens"), usage.get("completion_tokens"))
    if not isinstance(message, dict) or not isinstance(message.get("content"), str):
        raise BadAnswer("The reply had no usable message.")
    named = got.get("model")
    counts = [n if isinstance(n, int) else None for n in used]
    return Reply(message["content"], provider, named if isinstance(named, str) and check.MODEL.fullmatch(named) else model, "local", *counts)


def _cloud(provider: str, model: str, system: str, user: str, schema: dict[str, Any], most: int, seconds: float) -> Reply:
    key = keys.get(provider)
    try:
        reply = {"openai": _openai, "anthropic": _anthropic, "gemini": _gemini}[provider](key, model, system, user, schema, most, seconds)
    except ImportError:
        raise UserError(f"The {check.NAMES[provider]} library isn't installed. Run: pip install 'lanternkit[{provider}]'") from None
    except UserError:
        raise
    except Exception as error:  # provider errors can repeat the request or the key, so only the status number is used
        status = getattr(error, "status_code", None) or getattr(error, "code", None)
        slow = "timeout" in type(error).__name__.lower()
        text = check.explain_status(status) if isinstance(status, int) else "The provider took too long to answer." if slow else "Couldn't reach the provider, or its reply couldn't be read."
        raise CheckFailed(text) from None
    if not isinstance(reply.text, str) or not reply.text:
        raise BadAnswer("The provider sent an empty answer.")
    return reply


def _http(seconds: float):
    import httpx2

    return httpx2.Client(timeout=seconds, follow_redirects=False)


def _openai(key, model, system, user, schema, most, seconds) -> Reply:
    import openai

    with _http(seconds) as http:
        client = openai.OpenAI(api_key=key, base_url="https://api.openai.com/v1", max_retries=0, timeout=seconds, http_client=http)
        got = client.responses.create(model=model, instructions=system, input=user, max_output_tokens=most, store=False,
                                      text={"format": {"type": "json_schema", "name": "answer", "schema": schema, "strict": True}})
    if got.status != "completed":
        raise BadAnswer("The model stopped before it finished.")
    if any(getattr(part, "type", "") == "refusal" for item in got.output for part in getattr(item, "content", None) or []):
        raise BadAnswer("The model declined to answer.")
    return Reply(got.output_text, "openai", got.model, "cloud", got.usage.input_tokens if got.usage else None, got.usage.output_tokens if got.usage else None)


def _anthropic(key, model, system, user, schema, most, seconds) -> Reply:
    import anthropic

    # Server-side fallback is left off on purpose: it can answer with a different model, and LanternKit never switches models silently.
    with _http(seconds) as http:
        client = anthropic.Anthropic(api_key=key, base_url="https://api.anthropic.com", max_retries=0, timeout=seconds, http_client=http)
        got = client.messages.create(model=model, max_tokens=most, system=system, messages=[{"role": "user", "content": user}],
                                     output_config={"format": {"type": "json_schema", "schema": schema}})
    if got.stop_reason == "refusal":
        raise BadAnswer("The model declined to answer.")
    if got.stop_reason != "end_turn":
        raise BadAnswer("The model stopped before it finished, or didn't keep to the required form.")
    used = got.usage.input_tokens + (got.usage.cache_creation_input_tokens or 0) + (got.usage.cache_read_input_tokens or 0)
    return Reply("".join(b.text for b in got.content if b.type == "text"), "anthropic", got.model, "cloud", used, got.usage.output_tokens)


def _gemini(key, model, system, user, schema, most, seconds) -> Reply:
    from google import genai
    from google.genai import types

    with _http(seconds) as http:
        options = types.HttpOptions(base_url="https://generativelanguage.googleapis.com", timeout=int(seconds * 1000), retry_options=types.HttpRetryOptions(attempts=1), httpx_client=http)
        client = genai.Client(api_key=key, vertexai=False, http_options=options)
        got = client.models.generate_content(model=model, contents=user, config=types.GenerateContentConfig(
            system_instruction=system, max_output_tokens=most, response_mime_type="application/json", response_json_schema=schema))
    if not got.candidates or got.candidates[0].finish_reason != types.FinishReason.STOP:
        raise BadAnswer("The model declined, or stopped before it finished.")
    use = got.usage_metadata
    out = (use.candidates_token_count or 0) + (use.thoughts_token_count or 0) if use else None
    return Reply(got.text, "gemini", got.model_version or model, "cloud", use.prompt_token_count if use else None, out)
