"""TDD: CircuitBreaker exponential/429 backoff, shared router health, and NIM background timeouts."""

from __future__ import annotations


def test_circuit_breaker_exponential_and_rate_limit_backoff() -> None:
    from app.router import CircuitBreaker, is_rate_limit_error

    assert is_rate_limit_error(RuntimeError("Error code: 429 - Too Many Requests")) is True
    assert is_rate_limit_error(RuntimeError("timeout")) is False

    cb = CircuitBreaker(failure_threshold=1, cooldown_sec=120.0, max_cooldown_sec=900.0, rate_limit_cooldown_sec=300.0)
    t = 1000.0

    # 1st timeout failure -> trips for 120s
    assert cb.record_failure("nvidia:z-ai/glm-5.3-flash", now=t) is True
    assert cb.is_open("nvidia:z-ai/glm-5.3-flash", now=t + 60.0) is True
    assert cb.is_open("nvidia:z-ai/glm-5.3-flash", now=t + 121.0) is False

    # 2nd consecutive failure -> doubles cooldown to 240s
    assert cb.record_failure("nvidia:z-ai/glm-5.3-flash", now=t + 125.0) is True
    assert cb.is_open("nvidia:z-ai/glm-5.3-flash", now=t + 300.0) is True
    assert cb.is_open("nvidia:z-ai/glm-5.3-flash", now=t + 366.0) is False

    # 3rd consecutive failure -> 480s
    assert cb.record_failure("nvidia:z-ai/glm-5.3-flash", now=t + 370.0) is True
    assert cb.is_open("nvidia:z-ai/glm-5.3-flash", now=t + 800.0) is True

    # Success resets streak back to 120s base
    cb.record_success("nvidia:z-ai/glm-5.3-flash")
    assert cb.record_failure("nvidia:z-ai/glm-5.3-flash", now=t + 900.0) is True
    assert cb.is_open("nvidia:z-ai/glm-5.3-flash", now=t + 1025.0) is False

    # Rate limit (429) immediately opens for >= 300s on first hit
    assert cb.record_failure("gemini:gemini-3.5-flash-lite", now=t, rate_limited=True) is True
    assert cb.is_open("gemini:gemini-3.5-flash-lite", now=t + 250.0) is True
    assert cb.is_open("gemini:gemini-3.5-flash-lite", now=t + 305.0) is False


def test_shared_breaker_propagates_across_main_extract_and_dream_routers(monkeypatch) -> None:
    from app.router import CircuitBreaker, LLMRouter, RouteResult, RouteSpec

    shared = CircuitBreaker(failure_threshold=1, cooldown_sec=120.0)
    called_primary: list[str] = []

    class _SimRouter(LLMRouter):
        def call_route(self, route, messages, **kwargs):
            called_primary.append(f"{id(self)}:{route.key}")
            if route.key == "gemini:gemini-3.1-flash-lite":
                raise RuntimeError("Error code: 429 Too Many Requests")
            return RouteResult(content="ok", route_key=route.key, provider=route.provider, model_used=route.model_id, latency_ms=5)

    r_chat = _SimRouter(
        [RouteSpec("gemini", "gemini-3.1-flash-lite"), RouteSpec("kilo", "nvidia/nemotron-3.5-super-vl:free")],
        breaker=shared,
    )
    r_extract = _SimRouter(
        [RouteSpec("gemini", "gemini-3.1-flash-lite"), RouteSpec("openrouter", "nvidia/nemotron-3.5-super-vl:free")],
        breaker=shared,
    )

    res1 = r_chat.complete([{"role": "user", "content": "hi"}])
    assert res1.route_key == "kilo:nvidia/nemotron-3.5-super-vl:free"

    # Extract router must skip already-opened gemini-3.1-flash-lite immediately without hitting 429 again
    called_primary.clear()
    res2 = r_extract.complete([{"role": "user", "content": "extract"}])
    assert res2.route_key == "openrouter:nvidia/nemotron-3.5-super-vl:free"
    assert not any("gemini-3.1-flash-lite" in c for c in called_primary)


def test_env_routes_separate_fast_chat_from_background_nvidia_with_60s_timeout(monkeypatch) -> None:
    from app.router import LLMRouter

    monkeypatch.setenv("GEMINI_API_KEY", "gem-test")
    monkeypatch.setenv("OPENROUTER_API_KEY", "or-test")
    monkeypatch.setenv("NVIDIA_API_KEY", "nv-test")
    monkeypatch.delenv("NVIDIA_HTTP_TIMEOUT", raising=False)

    monkeypatch.setenv(
        "LLM_ROUTES",
        "gemini:gemini-3.1-flash-lite,gemini:gemini-3.5-flash-lite,openrouter:nvidia/nemotron-3.5-super-vl:free,kilo:nvidia/nemotron-3.5-super-vl:free",
    )
    monkeypatch.setenv(
        "EXTRACT_ROUTES",
        "nvidia:minimaxai/minimax-m3.1-flash,nvidia:z-ai/glm-5.3-flash,kilo:nvidia/nemotron-3.5-super-vl:free",
    )
    monkeypatch.setenv(
        "DREAM_ROUTES",
        "nvidia:minimaxai/minimax-m3.1-flash,nvidia:z-ai/glm-5.3-flash,kilo:nvidia/nemotron-3.5-super-vl:free",
    )

    chat_r = LLMRouter.from_env(routes_env="LLM_ROUTES", fallback_default=False)
    ext_r = LLMRouter.from_env(routes_env="EXTRACT_ROUTES", fallback_default=False)
    drm_r = LLMRouter.from_env(routes_env="DREAM_ROUTES", fallback_default=False)

    # Chat: gemini -> openrouter -> kilo (no nvidia blocking live turns)
    assert [r.provider for r in chat_r.routes] == ["gemini", "gemini", "openrouter", "kilo"]
    assert ext_r.routes[0].key == "nvidia:minimaxai/minimax-m3.1-flash"
    assert drm_r.routes[0].key == "nvidia:minimaxai/minimax-m3.1-flash"
    # Slow background NVIDIA NIM timeout default >= 60s
    assert drm_r.providers["nvidia"].timeout_sec >= 60.0
