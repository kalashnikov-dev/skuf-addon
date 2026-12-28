"""Config-driven multi-provider LLM Router with Circuit Breaker and extensible provider registry.

Zero hardcoded model chains in application logic:
- Set LLM_ROUTES="kilo:nvidia/nemotron-3.5-super-vl:free,openrouter:nvidia/nemotron-3.5-super-vl:free,gemini:gemini-3.1-flash-lite"
- Set EXTRACT_ROUTES="kilo:nvidia/nemotron-3.5-super-vl:free,gemini:gemini-3.1-flash-lite"
- Set DREAM_ROUTES="gemini:gemini-4-hydrogen,gemini:gemini-3.8-flash,kilo:nvidia/nemotron-3.5-super-vl:free"
- Add any future OpenAI-compatible provider without code changes via LLM_PROVIDERS_JSON, e.g.:
  {"groq": {"base_url": "https://api.groq.com/openai/v1", "api_key_env": "GROQ_API_KEY"}}
"""

from __future__ import annotations

import json
import logging
import os
import threading
import time
from collections.abc import Callable, Iterator
from dataclasses import dataclass, field
from typing import Any

from openai import OpenAI

logger = logging.getLogger("observer.router")


@dataclass(frozen=True)
class ProviderConfig:
    name: str
    base_url: str
    api_key_env: str
    requires_api_key: bool = True
    anonymous_key: str = "sk-noauth"
    supports_reasoning_effort: bool = False
    supports_reasoning_body: bool = False
    default_reasoning_effort: str = ""
    max_reasoning_effort: str = ""
    default_max_tokens: int | None = 800
    timeout_sec: float = 35.0
    extra_headers: dict[str, str] = field(default_factory=dict)


@dataclass(frozen=True)
class RouteSpec:
    provider: str
    model_id: str

    @property
    def key(self) -> str:
        return f"{self.provider}:{self.model_id}"


@dataclass
class RouteResult:
    content: str
    route_key: str
    provider: str
    model_used: str
    latency_ms: int


# Built-in OpenAI-compatible provider registry (extensible at runtime via LLM_PROVIDERS_JSON)
DEFAULT_PROVIDERS: dict[str, ProviderConfig] = {
    "kilo": ProviderConfig(
        name="kilo",
        base_url="https://ai-gateway.kilo.ai/api/v1",
        api_key_env="KILO_API_KEY",
        requires_api_key=False,
        anonymous_key="anonymous",
        supports_reasoning_body=True,
        default_reasoning_effort="low",
        max_reasoning_effort="medium",
        default_max_tokens=2500,
        timeout_sec=40.0,
    ),
    "openrouter": ProviderConfig(
        name="openrouter",
        base_url="https://openrouter.ai/api/v1",
        api_key_env="OPENROUTER_API_KEY",
        supports_reasoning_body=True,
        default_reasoning_effort="low",
        max_reasoning_effort="medium",
        default_max_tokens=2500,
        timeout_sec=40.0,
    ),
    "gemini": ProviderConfig(
        name="gemini",
        base_url="https://generativelanguage.googleapis.com/v1beta/openai/",
        api_key_env="GEMINI_API_KEY",
        supports_reasoning_effort=True,
        supports_reasoning_body=False,
        default_reasoning_effort="low",
        default_max_tokens=2048,
        timeout_sec=45.0,
    ),
    "nvidia": ProviderConfig(
        name="nvidia",
        base_url="https://integrate.api.nvidia.com/v1",
        api_key_env="NVIDIA_API_KEY",
        supports_reasoning_effort=False,
        supports_reasoning_body=False,
        default_max_tokens=2048,
        timeout_sec=60.0,
    ),
    "groq": ProviderConfig(
        name="groq",
        base_url="https://api.groq.com/openai/v1",
        api_key_env="GROQ_API_KEY",
        default_max_tokens=500,
        timeout_sec=25.0,
    ),
    "together": ProviderConfig(
        name="together",
        base_url="https://api.together.xyz/v1",
        api_key_env="TOGETHER_API_KEY",
        default_max_tokens=500,
        timeout_sec=30.0,
    ),
    "deepseek": ProviderConfig(
        name="deepseek",
        base_url="https://api.deepseek.com/v1",
        api_key_env="DEEPSEEK_API_KEY",
        default_max_tokens=800,
        timeout_sec=35.0,
    ),
    "ollama": ProviderConfig(
        name="ollama",
        base_url="http://127.0.0.1:11434/v1",
        api_key_env="OLLAMA_API_KEY",
        requires_api_key=False,
        default_max_tokens=500,
        timeout_sec=45.0,
    ),
}

DEFAULT_OPENROUTER_ROUTES = [
    RouteSpec("openrouter", "nvidia/nemotron-3.5-super-vl:free"),
]
DEFAULT_KILO_ROUTES = [
    RouteSpec("kilo", "nvidia/nemotron-3.5-super-vl:free"),
]
DEFAULT_GEMINI_ROUTES = [
    RouteSpec("gemini", "gemini-3.1-flash-lite"),
]


class ContentBlockedError(RuntimeError):
    """Raised on provider HTTP 403 moderation/safety refusal (triggers reactive degradation)."""


class EmptyCompletionError(RuntimeError):
    """Raised when provider returns HTTP 200 with empty content (silent failure)."""


_EFFORT_RANK: dict[str, int] = {
    "minimal": 0,
    "low": 1,
    "medium": 2,
    "high": 3,
    "xhigh": 4,
}


def _cap_effort(effort: str, max_effort: str) -> str:
    eff = (effort or "").strip().lower()
    cap = (max_effort or "").strip().lower()
    if eff in _EFFORT_RANK and cap in _EFFORT_RANK and _EFFORT_RANK[eff] > _EFFORT_RANK[cap]:
        return cap
    return effort


def _strip(val: str | None) -> str:
    s = (val or "").strip()
    if len(s) >= 2 and s[0] == s[-1] and s[0] in "\"'":
        return s[1:-1].strip()
    return s


def is_content_403(exc: Exception) -> bool:
    if isinstance(exc, ContentBlockedError):
        return True
    s = str(exc).lower()
    return "403" in s and any(k in s for k in ("denied", "safety", "prohibited", "blocked", "moderation"))


def is_rate_limit_error(exc: Exception) -> bool:
    name = type(exc).__name__.lower()
    if "ratelimit" in name:
        return True
    s = str(exc).lower()
    return "429" in s or "too many requests" in s or "rate limit" in s or "resource_exhausted" in s


def is_transient_failure(exc: Exception) -> bool:
    if isinstance(exc, EmptyCompletionError):
        return True
    s = str(exc).lower()
    return any(
        tok in s
        for tok in ("429", "502", "503", "504", "500", "rate limit", "overloaded", "timeout", "timed out", "connection")
    )


def parse_route_list(raw: str) -> list[RouteSpec]:
    """Parse comma-separated 'provider:model_id' specs (supports colons inside model IDs like ':free')."""
    routes: list[RouteSpec] = []
    for part in (raw or "").split(","):
        item = part.strip()
        if not item:
            continue
        if ":" in item:
            prov, model = item.split(":", 1)
            prov, model = prov.strip().lower(), model.strip()
            if prov and model:
                routes.append(RouteSpec(prov, model))
        elif "/" in item:
            routes.append(RouteSpec("openrouter", item))
        else:
            routes.append(RouteSpec("gemini", item))
    return routes


class CircuitBreaker:
    """In-memory per-route circuit breaker with exponential backoff and rate-limit cooldown."""

    def __init__(
        self,
        failure_threshold: int = 3,
        cooldown_sec: float = 60.0,
        *,
        max_cooldown_sec: float = 900.0,
        rate_limit_cooldown_sec: float = 300.0,
    ) -> None:
        self.failure_threshold = max(1, failure_threshold)
        self.cooldown_sec = max(5.0, cooldown_sec)
        self.max_cooldown_sec = max(self.cooldown_sec, float(max_cooldown_sec))
        self.rate_limit_cooldown_sec = max(self.cooldown_sec, float(rate_limit_cooldown_sec))
        self._lock = threading.Lock()
        self._failures: dict[str, int] = {}
        self._trip_streaks: dict[str, int] = {}
        self._open_until: dict[str, float] = {}
        self._successes: dict[str, int] = {}

    def is_open(self, route_key: str, *, now: float | None = None) -> bool:
        t = time.monotonic() if now is None else now
        with self._lock:
            until = self._open_until.get(route_key, 0.0)
            return t < until

    def record_success(self, route_key: str) -> None:
        with self._lock:
            self._failures[route_key] = 0
            self._trip_streaks.pop(route_key, None)
            self._open_until.pop(route_key, None)
            self._successes[route_key] = self._successes.get(route_key, 0) + 1

    def record_failure(
        self,
        route_key: str,
        *,
        now: float | None = None,
        rate_limited: bool = False,
    ) -> bool:
        """Record failure; returns True if circuit just tripped OPEN with exponential backoff."""
        t = time.monotonic() if now is None else now
        with self._lock:
            count = self._failures.get(route_key, 0) + 1
            self._failures[route_key] = count
            if count >= self.failure_threshold:
                streak = self._trip_streaks.get(route_key, 0) + 1
                self._trip_streaks[route_key] = streak
                base = self.rate_limit_cooldown_sec if rate_limited else self.cooldown_sec
                eff_cooldown = min(self.max_cooldown_sec, base * (2 ** (streak - 1)))
                self._open_until[route_key] = t + eff_cooldown
                self._failures[route_key] = 0
                return True
            return False

    def snapshot(self, routes: list[RouteSpec]) -> list[dict[str, Any]]:
        now = time.monotonic()
        out: list[dict[str, Any]] = []
        with self._lock:
            for r in routes:
                until = self._open_until.get(r.key, 0.0)
                is_open = now < until
                out.append(
                    {
                        "route": r.key,
                        "state": "OPEN" if is_open else "CLOSED",
                        "failures": self._failures.get(r.key, 0),
                        "successes": self._successes.get(r.key, 0),
                        "cooldown_remaining_s": round(max(0.0, until - now), 1) if is_open else 0.0,
                    }
                )
        return out


class LLMRouter:
    """Extensible multi-provider router with circuit breaker and automatic failover."""

    def __init__(
        self,
        routes: list[RouteSpec],
        *,
        providers: dict[str, ProviderConfig] | None = None,
        failure_threshold: int = 3,
        cooldown_sec: float = 60.0,
        client_factory: Callable[[ProviderConfig, str], Any] | None = None,
        breaker: CircuitBreaker | None = None,
    ) -> None:
        self.routes = list(routes)
        self.providers: dict[str, ProviderConfig] = dict(DEFAULT_PROVIDERS)
        if providers:
            self.providers.update(providers)
        self.breaker = breaker if breaker is not None else CircuitBreaker(
            failure_threshold=failure_threshold,
            cooldown_sec=cooldown_sec,
        )
        self._client_factory = client_factory or self._default_client_factory
        self._clients: dict[str, Any] = {}
        self._lock = threading.Lock()
        self._reasoning_unsupported: set[str] = set()

    @staticmethod
    def _default_client_factory(cfg: ProviderConfig, api_key: str) -> OpenAI:
        kwargs: dict[str, Any] = {
            "base_url": cfg.base_url,
            "api_key": api_key or cfg.anonymous_key,
            "timeout": cfg.timeout_sec,
            "max_retries": 0,
        }
        if cfg.extra_headers:
            kwargs["default_headers"] = cfg.extra_headers
        return OpenAI(**kwargs)

    @classmethod
    def from_env(
        cls,
        *,
        routes_env: str = "LLM_ROUTES",
        fallback_default: bool = True,
        failure_threshold: int | None = None,
        breaker: CircuitBreaker | None = None,
    ) -> "LLMRouter":
        """Build router from environment variables (LLM_ROUTES, LLM_PROVIDERS_JSON, provider keys)."""
        providers: dict[str, ProviderConfig] = dict(DEFAULT_PROVIDERS)

        # Generic OpenAI-compatible provider (OPENAI_BASE_URL)
        oa_base = _strip(os.getenv("OPENAI_BASE_URL")).rstrip("/")
        if oa_base:
            providers["openai"] = ProviderConfig(
                name="openai",
                base_url=oa_base,
                api_key_env="OPENAI_API_KEY",
                requires_api_key=False,
                default_max_tokens=800,
                timeout_sec=float(_strip(os.getenv("OPENAI_HTTP_TIMEOUT")) or "45"),
            )

        # Azure AI Foundry / Azure OpenAI
        az_base = _strip(os.getenv("AZURE_OPENAI_ENDPOINT")).rstrip("/")
        if az_base:
            providers["azure"] = ProviderConfig(
                name="azure",
                base_url=az_base,
                api_key_env="AZURE_OPENAI_API_KEY",
                default_max_tokens=int(_strip(os.getenv("AZURE_MAX_TOKENS")) or "800"),
                timeout_sec=float(_strip(os.getenv("AZURE_HTTP_TIMEOUT")) or "45"),
            )

        # OpenRouter reasoning effort override
        or_effort = _strip(os.getenv("OPENROUTER_REASONING_EFFORT")) or "low"
        providers["openrouter"] = ProviderConfig(
            name="openrouter",
            base_url=_strip(os.getenv("OPENROUTER_BASE_URL")) or "https://openrouter.ai/api/v1",
            api_key_env="OPENROUTER_API_KEY",
            supports_reasoning_body=True,
            default_reasoning_effort=or_effort,
            max_reasoning_effort=_strip(os.getenv("OPENROUTER_MAX_REASONING_EFFORT")) or "medium",
            default_max_tokens=int(_strip(os.getenv("OPENROUTER_MAX_TOKENS")) or "2500"),
            timeout_sec=float(_strip(os.getenv("OPENROUTER_HTTP_TIMEOUT")) or "40"),
        )

        # Gemini OpenAI-compat reasoning effort & timeout override
        gem_effort = _strip(os.getenv("GEMINI_REASONING_EFFORT")) or "low"
        gem_mt_raw = _strip(os.getenv("GEMINI_MAX_TOKENS")) or "2048"
        providers["gemini"] = ProviderConfig(
            name="gemini",
            base_url="https://generativelanguage.googleapis.com/v1beta/openai/",
            api_key_env="GEMINI_API_KEY",
            supports_reasoning_effort=True,
            supports_reasoning_body=False,
            default_reasoning_effort=gem_effort,
            default_max_tokens=int(gem_mt_raw) if int(gem_mt_raw) > 0 else None,
            timeout_sec=float(_strip(os.getenv("GEMINI_HTTP_TIMEOUT")) or "45"),
        )

        # NVIDIA NIM timeout & max_tokens override
        nv_mt_raw = _strip(os.getenv("NVIDIA_MAX_TOKENS")) or "2048"
        providers["nvidia"] = ProviderConfig(
            name="nvidia",
            base_url=(_strip(os.getenv("NVIDIA_BASE_URL")) or "https://integrate.api.nvidia.com/v1").rstrip("/"),
            api_key_env="NVIDIA_API_KEY",
            supports_reasoning_effort=False,
            supports_reasoning_body=False,
            default_max_tokens=int(nv_mt_raw) if int(nv_mt_raw) > 0 else 2048,
            timeout_sec=float(_strip(os.getenv("NVIDIA_HTTP_TIMEOUT")) or "60"),
        )

        # Dynamic custom providers via JSON: {"myprov": {"base_url": "...", "api_key_env": "..."}}
        custom_raw = _strip(os.getenv("LLM_PROVIDERS_JSON"))
        if custom_raw:
            try:
                parsed = json.loads(custom_raw)
                if isinstance(parsed, dict):
                    for pname, pcfg in parsed.items():
                        if isinstance(pcfg, dict) and pcfg.get("base_url"):
                            providers[pname.lower()] = ProviderConfig(
                                name=pname.lower(),
                                base_url=str(pcfg["base_url"]).rstrip("/"),
                                api_key_env=str(pcfg.get("api_key_env") or f"{pname.upper()}_API_KEY"),
                                requires_api_key=bool(pcfg.get("requires_api_key", True)),
                                anonymous_key=str(pcfg.get("anonymous_key") or "sk-noauth"),
                                supports_reasoning_effort=bool(pcfg.get("supports_reasoning_effort", False)),
                                supports_reasoning_body=bool(pcfg.get("supports_reasoning_body", False)),
                                default_reasoning_effort=str(pcfg.get("default_reasoning_effort") or ""),
                                max_reasoning_effort=str(pcfg.get("max_reasoning_effort") or ""),
                                default_max_tokens=int(pcfg.get("default_max_tokens") or 800),
                                timeout_sec=float(pcfg.get("timeout_sec") or 35.0),
                            )
            except Exception:
                logger.exception("Invalid LLM_PROVIDERS_JSON — ignoring custom providers")

        # Resolve ordered route list
        explicit = _strip(os.getenv(routes_env))
        routes: list[RouteSpec] = []
        if explicit:
            for r in parse_route_list(explicit):
                if cls._provider_has_credentials(r.provider, providers):
                    routes.append(r)
                else:
                    logger.warning("Skipping route %s: provider credentials not configured", r.key)
        elif fallback_default:
            # Explicit generic OpenAI or Azure overrides take top priority if configured (backwards compat)
            oa_model = _strip(os.getenv("OPENAI_MODEL"))
            if oa_base and oa_model:
                routes.append(RouteSpec("openai", oa_model))
            az_dep = _strip(os.getenv("AZURE_OPENAI_DEPLOYMENT"))
            if az_base and _strip(os.getenv("AZURE_OPENAI_API_KEY")) and az_dep:
                routes.append(RouteSpec("azure", az_dep))
            if _strip(os.getenv("OPENROUTER_API_KEY")):
                routes.extend(DEFAULT_OPENROUTER_ROUTES)
            if _strip(os.getenv("GEMINI_API_KEY")):
                default_gem = _strip(os.getenv("DEFAULT_MODEL")) or "gemini-3.1-flash-lite"
                gem_id = default_gem if default_gem.startswith("gemini-") else f"gemini-{default_gem}"
                routes.append(RouteSpec("gemini", gem_id))

        threshold = (
            max(1, int(failure_threshold))
            if failure_threshold is not None
            else int(_strip(os.getenv("ROUTER_BREAKER_THRESHOLD")) or "3")
        )
        cooldown = float(_strip(os.getenv("ROUTER_BREAKER_COOLDOWN")) or "60")
        return cls(
            routes,
            providers=providers,
            failure_threshold=threshold,
            cooldown_sec=cooldown,
            breaker=breaker,
        )

    @staticmethod
    def _provider_has_credentials(provider: str, providers: dict[str, ProviderConfig]) -> bool:
        cfg = providers.get(provider)
        if cfg is None:
            return False
        if not cfg.requires_api_key:
            return bool(cfg.base_url)
        return bool(_strip(os.getenv(cfg.api_key_env)))

    def _get_client(self, provider: str) -> tuple[ProviderConfig, Any]:
        cfg = self.providers.get(provider)
        if cfg is None:
            raise ValueError(f"Unknown provider '{provider}'")
        with self._lock:
            if provider not in self._clients:
                api_key = _strip(os.getenv(cfg.api_key_env))
                if not api_key and cfg.requires_api_key:
                    raise RuntimeError(f"Missing env key {cfg.api_key_env} for provider '{provider}'")
                self._clients[provider] = self._client_factory(cfg, api_key)
            return cfg, self._clients[provider]

    @property
    def ready(self) -> bool:
        return bool(self.routes)

    @property
    def primary_route(self) -> RouteSpec | None:
        return self.routes[0] if self.routes else None

    def _build_chat_kwargs(
        self,
        cfg: ProviderConfig,
        route: RouteSpec,
        messages: list[dict[str, Any]],
        *,
        temperature: float = 1.0,
        max_tokens: int | None = None,
        reasoning_effort: str | None = None,
        response_format: dict[str, str] | None = None,
        stream: bool = False,
    ) -> dict[str, Any]:
        kwargs: dict[str, Any] = {
            "model": route.model_id,
            "messages": messages,
        }
        if stream:
            kwargs["stream"] = True
        effort = _cap_effort(reasoning_effort or cfg.default_reasoning_effort, cfg.max_reasoning_effort)
        mid_low = route.model_id.lower()

        if "gpt-5" in mid_low:
            if not (max_tokens is not None and max_tokens <= 0) and not (
                max_tokens is None and effort in {"high", "xhigh"}
            ):
                eff_max = max_tokens or cfg.default_max_tokens or 800
                kwargs["max_completion_tokens"] = max(eff_max, 800)
            gpt_effort = reasoning_effort or _strip(os.getenv("AZURE_REASONING_EFFORT")) or "minimal"
            if gpt_effort and route.key not in self._reasoning_unsupported:
                kwargs["reasoning_effort"] = gpt_effort
        else:
            kwargs["temperature"] = temperature
            if max_tokens is not None and max_tokens <= 0:
                pass
            elif max_tokens is None and effort in {"high", "xhigh"}:
                pass
            else:
                eff_max = max_tokens or cfg.default_max_tokens
                if eff_max:
                    if (cfg.supports_reasoning_body or cfg.supports_reasoning_effort) and cfg.default_max_tokens:
                        eff_max = max(eff_max, cfg.default_max_tokens)
                    kwargs["max_tokens"] = eff_max

            if cfg.supports_reasoning_effort and effort and route.key not in self._reasoning_unsupported:
                kwargs["reasoning_effort"] = effort
            elif cfg.supports_reasoning_body and effort and route.key not in self._reasoning_unsupported:
                kwargs["extra_body"] = {"reasoning": {"effort": effort}}

        if response_format is not None:
            kwargs["response_format"] = response_format
        return kwargs

    def call_route(
        self,
        route: RouteSpec,
        messages: list[dict[str, Any]],
        *,
        temperature: float = 1.0,
        max_tokens: int | None = None,
        reasoning_effort: str | None = None,
        response_format: dict[str, str] | None = None,
        timeout_sec: float | None = None,
    ) -> RouteResult:
        """Execute a single route call with provider-specific parameter handling."""
        cfg, client = self._get_client(route.provider)
        req_client = (
            client.with_options(timeout=float(timeout_sec), max_retries=0)
            if timeout_sec is not None and hasattr(client, "with_options")
            else client
        )
        kwargs = self._build_chat_kwargs(
            cfg,
            route,
            messages,
            temperature=temperature,
            max_tokens=max_tokens,
            reasoning_effort=reasoning_effort,
            response_format=response_format,
            stream=False,
        )

        t0 = time.perf_counter()
        deadline = (t0 + float(timeout_sec)) if timeout_sec is not None else None
        try:
            resp = req_client.chat.completions.create(**kwargs)
        except Exception as exc:
            err_s = str(exc).lower()
            if "reasoning" in err_s and any(k in err_s for k in ("unsupported", "unknown", "unexpected")):
                self._reasoning_unsupported.add(route.key)
                kwargs.pop("reasoning_effort", None)
                kwargs.pop("extra_body", None)
                resp = req_client.chat.completions.create(**kwargs)
            elif response_format is not None and "response_format" in err_s:
                kwargs.pop("response_format", None)
                resp = req_client.chat.completions.create(**kwargs)
            else:
                if is_content_403(exc):
                    raise ContentBlockedError(str(exc)) from exc
                raise

        latency_ms = int((time.perf_counter() - t0) * 1000)
        choices = getattr(resp, "choices", None)
        first = choices[0] if choices else None
        content = (getattr(getattr(first, "message", None), "content", None) or "").strip() if first else ""
        finish_reason = str(getattr(first, "finish_reason", "") or "").lower() if first else ""

        # Reasoning models (e.g. nemotron-3.5-super-vl) can either exhaust max_tokens inside hidden
        # thinking (finish_reason='length') or occasionally emit EOS right after thinking
        # (finish_reason='stop', content=''). Retry once only if wall-clock budget allows.
        if not content and finish_reason in {"length", "stop", "", "malformed_response"}:
            retry_client = req_client
            can_retry = True
            if deadline is not None:
                remaining = deadline - (t0 + latency_ms / 1000.0)
                if remaining < 3.0:
                    can_retry = False
                elif hasattr(client, "with_options"):
                    retry_client = client.with_options(timeout=max(1.0, remaining), max_retries=0)
            if can_retry:
                if finish_reason == "length":
                    retry_key = "max_completion_tokens" if "max_completion_tokens" in kwargs else "max_tokens"
                    if retry_key in kwargs:
                        cur_budget = int(kwargs[retry_key] or 800)
                        bumped = min(max(cur_budget * 2, 3200), 4096)
                        if bumped > cur_budget:
                            kwargs[retry_key] = bumped
                logger.info(
                    "Route %s returned empty content (finish_reason=%s) -> retrying once",
                    route.key,
                    finish_reason or "?",
                )
                resp = retry_client.chat.completions.create(**kwargs)
                latency_ms = int((time.perf_counter() - t0) * 1000)
                choices = getattr(resp, "choices", None)
                first = choices[0] if choices else None
                content = (getattr(getattr(first, "message", None), "content", None) or "").strip() if first else ""
                finish_reason = str(getattr(first, "finish_reason", "") or "").lower() if first else ""

        if not content:
            raise EmptyCompletionError(f"Empty completion from {route.key} (finish_reason={finish_reason or '?'})")

        actual_model = getattr(resp, "model", None) or route.model_id
        return RouteResult(
            content=content,
            route_key=route.key,
            provider=route.provider,
            model_used=f"{route.provider}/{actual_model}",
            latency_ms=latency_ms,
        )

    def stream_route(
        self,
        route: RouteSpec,
        messages: list[dict[str, Any]],
        *,
        temperature: float = 1.0,
        max_tokens: int | None = None,
        reasoning_effort: str | None = None,
        timeout_sec: float | None = None,
    ) -> Iterator[str]:
        """Stream text delta chunks from a route with reasoning/403 error handling."""
        cfg, client = self._get_client(route.provider)
        req_client = (
            client.with_options(timeout=float(timeout_sec), max_retries=0)
            if timeout_sec is not None and hasattr(client, "with_options")
            else client
        )
        kwargs = self._build_chat_kwargs(
            cfg,
            route,
            messages,
            temperature=temperature,
            max_tokens=max_tokens,
            reasoning_effort=reasoning_effort,
            stream=True,
        )
        try:
            stream = req_client.chat.completions.create(**kwargs)
        except Exception as exc:
            err_s = str(exc).lower()
            if "reasoning" in err_s and any(k in err_s for k in ("unsupported", "unknown", "unexpected")):
                self._reasoning_unsupported.add(route.key)
                kwargs.pop("reasoning_effort", None)
                kwargs.pop("extra_body", None)
                stream = req_client.chat.completions.create(**kwargs)
            else:
                if is_content_403(exc):
                    raise ContentBlockedError(str(exc)) from exc
                raise

        emitted = False
        try:
            for chunk in stream:
                choices = getattr(chunk, "choices", None)
                first = choices[0] if choices else None
                delta = getattr(first, "delta", None) if first else None
                text = getattr(delta, "content", None) if delta else None
                if text:
                    emitted = True
                    yield str(text)
        except Exception as exc:
            if is_content_403(exc):
                raise ContentBlockedError(str(exc)) from exc
            raise
        if not emitted:
            raise EmptyCompletionError(f"Empty stream from {route.key}")

    def complete(
        self,
        messages: list[dict[str, Any]],
        *,
        temperature: float = 1.0,
        max_tokens: int | None = None,
        reasoning_effort: str | None = None,
        response_format: dict[str, str] | None = None,
        route_filter: Callable[[RouteSpec], bool] | None = None,
    ) -> RouteResult:
        """Try healthy routes in order, skipping OPEN circuit breakers (falls back to all if every route is OPEN)."""
        pool = [r for r in self.routes if route_filter(r)] if route_filter is not None else list(self.routes)
        if not pool:
            raise RuntimeError("No eligible LLM routes configured")

        healthy = [r for r in pool if not self.breaker.is_open(r.key)]
        ordered = healthy if healthy else pool

        last_exc: Exception | None = None
        for route in ordered:
            try:
                res = self.call_route(
                    route,
                    messages,
                    temperature=temperature,
                    max_tokens=max_tokens,
                    reasoning_effort=reasoning_effort,
                    response_format=response_format,
                )
                self.breaker.record_success(route.key)
                return res
            except Exception as exc:
                last_exc = exc
                tripped = self.breaker.record_failure(route.key, rate_limited=is_rate_limit_error(exc))
                logger.warning(
                    "Route %s failed (%s)%s -> trying next fallback",
                    route.key,
                    type(exc).__name__,
                    " [CIRCUIT OPEN]" if tripped else "",
                )
                continue
        raise RuntimeError(f"All LLM routes failed: {last_exc}") from last_exc

    def health_snapshot(self) -> dict[str, Any]:
        return {
            "ready": self.ready,
            "primary": self.primary_route.key if self.primary_route else None,
            "routes": self.breaker.snapshot(self.routes),
        }
