"""TDD tests for per-request timeout, CHAT_ROUTES split routing, fallback, and multi-turn RetICL framing."""

from __future__ import annotations

from types import SimpleNamespace
from typing import Any

import pytest

from app.bog_a import BogA
from app.corpus import CorpusBundle, LorebookResolver, RetICLHit
from app.router import LLMRouter, ProviderConfig, RouteResult, RouteSpec


class _FakeCompletions:
    def __init__(self, log: list[dict[str, Any]], content: str = "ок") -> None:
        self._log = log
        self._content = content

    def create(self, **kwargs: Any) -> Any:
        self._log.append({"kind": "create", "kwargs": kwargs})
        return SimpleNamespace(
            model=kwargs.get("model", "m"),
            choices=[SimpleNamespace(message=SimpleNamespace(content=self._content), finish_reason="stop")],
        )


class _FakeClient:
    def __init__(self, log: list[dict[str, Any]]) -> None:
        self._log = log
        self.chat = SimpleNamespace(completions=_FakeCompletions(log))

    def with_options(self, **opts: Any) -> "_FakeClient":
        self._log.append({"kind": "with_options", "opts": opts})
        return self


class _SpyRouter:
    def __init__(self, label: str, *, reply: str = "ну лан", fail: bool = False) -> None:
        self.label = label
        self.routes = [RouteSpec("stub", label)]
        self.breaker = SimpleNamespace(
            is_open=lambda _k: False,
            record_success=lambda _k: None,
            record_failure=lambda _k, **_kw: False,
        )
        self.reply = reply
        self.fail = fail
        self.calls: list[dict[str, Any]] = []

    @property
    def ready(self) -> bool:
        return True

    @property
    def primary_route(self) -> RouteSpec:
        return self.routes[0]

    def call_route(self, route: RouteSpec, messages: list[dict], **kw: Any) -> RouteResult:
        self.calls.append({"route": route.key, "messages": messages, "kw": kw})
        if self.fail:
            raise RuntimeError(f"{self.label} down")
        return RouteResult(
            content=self.reply,
            route_key=route.key,
            provider=route.provider,
            model_used=f"{self.label}/{route.model_id}",
            latency_ms=10,
        )

    def stream_route(self, route: RouteSpec, messages: list[dict], **kw: Any):
        self.calls.append({"route": route.key, "messages": messages, "kw": kw, "stream": True})
        if self.fail:
            raise RuntimeError(f"{self.label} stream down")
        yield self.reply


class _WindowRetICL:
    def __init__(self) -> None:
        self.last_top_k: int | None = None
        self.last_source_filter: str | None = None

    @property
    def ready(self) -> bool:
        return True

    @property
    def vectors_enabled(self) -> bool:
        return True

    def search(self, query: str, *, top_k: int = 3, source_filter: str | None = None) -> list[RetICLHit]:
        self.last_top_k = top_k
        self.last_source_filter = source_filter
        return [
            RetICLHit(
                pair_id="w1",
                setup="го катку",
                arthur="ща",
                date="2026-12-01",
                score=0.9,
                window_text="p1: ну че там\np2: го катку\nартур: ща",
                scope="group_safe",
            )
        ]


def _make_corpus(reticl: Any = None, *, reticl_k: int = 2, chat_reticl_k: int = 6) -> CorpusBundle:
    return CorpusBundle(
        corpus_dir=None,
        soul_text="Ты Артур.",
        soul_source="test",
        author_note="пиши коротко",
        fewshots=[],
        lorebook=LorebookResolver(entities_data={"entities": {}}),
        reticl=reticl,
        reticl_k=reticl_k,
        chat_reticl_k=chat_reticl_k,
    )


def test_router_call_route_applies_per_request_with_options_timeout() -> None:
    log: list[dict[str, Any]] = []
    cfg = ProviderConfig(name="stub", base_url="http://local", api_key_env="NONE", requires_api_key=False)
    router = LLMRouter(
        [RouteSpec("stub", "nemotron-test")],
        providers={"stub": cfg},
        client_factory=lambda _c, _k: _FakeClient(log),
    )
    res = router.call_route(
        RouteSpec("stub", "nemotron-test"),
        [{"role": "user", "content": "привет"}],
        timeout_sec=20.0,
    )
    assert res.content == "ок"
    assert any(item["kind"] == "with_options" and item["opts"] == {"timeout": 20.0, "max_retries": 0} for item in log)


def test_boga_routes_chat_to_chat_router_and_events_or_guides_to_main_router() -> None:
    reticl = _WindowRetICL()
    main_r = _SpyRouter("main-31lite", reply="main_ok")
    chat_r = _SpyRouter("chat-nemotron", reply="chat_ok")
    boga = BogA(
        router=main_r,  # type: ignore[arg-type]
        chat_router=chat_r,  # type: ignore[arg-type]
        chat_timeout_sec=20.0,
        corpus=_make_corpus(reticl=reticl, reticl_k=2, chat_reticl_k=6),
    )

    # 1. Casual chat turn -> chat_router with timeout_sec=20.0, chat_reticl_k=6, window_text & anti-copy frame
    r1 = boga.observe_detailed([{"type": "chat", "payload": {"player": "p1", "message": "че делаете пацаны"}}])
    assert r1.reply == "chat_ok"
    assert len(chat_r.calls) == 1
    assert len(main_r.calls) == 0
    assert chat_r.calls[0]["kw"].get("timeout_sec") == 20.0
    assert reticl.last_top_k == 6
    user_txt = chat_r.calls[0]["messages"][-1]["content"]
    assert "НЕ КОПИРУЙ ЧУЖУЮ ТЕМУ" in user_txt
    assert "p1: ну че там" in user_txt

    # 2. Guide question -> main_router (NOT chat_router), reticl_k=2
    r2 = boga.observe_detailed([{"type": "chat", "payload": {"player": "p1", "message": "как скрафтить паровую турбину?"}}])
    assert r2.reply == "main_ok"
    assert len(chat_r.calls) == 1
    assert len(main_r.calls) == 1
    assert reticl.last_top_k == 2

    # 3. Game event -> main_router (NOT chat_router)
    r3 = boga.observe_detailed([{"type": "tilt_discharge", "payload": {"player": "p1", "deaths": 3}}])
    assert r3.reply == "main_ok"
    assert len(chat_r.calls) == 1
    assert len(main_r.calls) == 2

    # 4. chat_router fails -> automatic fallback to main_router
    failing_chat = _SpyRouter("chat-down", fail=True)
    boga_fb = BogA(
        router=main_r,  # type: ignore[arg-type]
        chat_router=failing_chat,  # type: ignore[arg-type]
        chat_timeout_sec=20.0,
        corpus=_make_corpus(),
    )
    r4 = boga_fb.observe_detailed([{"type": "chat", "payload": {"player": "p1", "message": "го на базу"}}])
    assert r4.reply == "main_ok"
    assert len(failing_chat.calls) == 1
    assert len(main_r.calls) == 3

    # 5. observe_stream mirrors routing & fallback
    stream_chat = _SpyRouter("chat-stream-down", fail=True)
    boga_st = BogA(
        router=main_r,  # type: ignore[arg-type]
        chat_router=stream_chat,  # type: ignore[arg-type]
        chat_timeout_sec=20.0,
        corpus=_make_corpus(reticl=reticl, reticl_k=2, chat_reticl_k=6),
    )
    holder: dict[str, Any] = {}
    chunks = list(
        boga_st.observe_stream(
            [{"type": "chat", "payload": {"player": "p1", "message": "здарова"}}],
            result_holder=holder,
        )
    )
    assert "".join(chunks) == "main_ok"
    assert holder["result"].reply == "main_ok"
    assert len(stream_chat.calls) == 1
    assert stream_chat.calls[0]["kw"].get("timeout_sec") == 20.0
    assert reticl.last_top_k == 6


def test_player_report_accepts_singular_reason_and_marks_reporter_vs_target() -> None:
    from app.bog_a import format_game_event

    txt, mentioned = format_game_event(
        "player_report",
        "Dev",
        {"reporter": "Dev", "target": "ArsenMC", "reason": "спалил кабель"},
    )
    assert "спалил кабель" in txt
    assert "без причины" not in txt
    assert "доносчик" in txt
    assert "нарушитель" in txt
    assert "Dev" in mentioned and "ArsenMC" in mentioned


def test_router_call_route_skips_empty_retry_when_wall_clock_budget_exhausted(monkeypatch) -> None:
    import pytest
    from app import router as router_mod
    from app.router import EmptyCompletionError

    class _EmptyThenOkCompletions:
        def __init__(self, log: list[dict[str, Any]], contents: list[str]) -> None:
            self._log = log
            self._contents = list(contents)

        def create(self, **kwargs: Any) -> Any:
            self._log.append({"kind": "create", "kwargs": kwargs})
            txt = self._contents.pop(0) if self._contents else ""
            return SimpleNamespace(
                model=kwargs.get("model", "m"),
                choices=[SimpleNamespace(message=SimpleNamespace(content=txt), finish_reason="stop")],
            )

    class _EmptyClient:
        def __init__(self, log: list[dict[str, Any]], contents: list[str]) -> None:
            self._log = log
            self.chat = SimpleNamespace(completions=_EmptyThenOkCompletions(log, contents))

        def with_options(self, **opts: Any) -> "_EmptyClient":
            self._log.append({"kind": "with_options", "opts": opts})
            return self

    # Case 1: exhausted budget (remaining < 3.0s) -> skip retry, raise immediately after 1 call
    ticks = iter([100.0, 100.95, 101.0])
    monkeypatch.setattr(router_mod.time, "perf_counter", lambda: next(ticks))
    log1: list[dict[str, Any]] = []
    cfg = ProviderConfig(name="stub", base_url="http://local", api_key_env="NONE", requires_api_key=False)
    r1 = LLMRouter(
        [RouteSpec("stub", "nemotron-test")],
        providers={"stub": cfg},
        client_factory=lambda _c, _k: _EmptyClient(log1, ["", "late_ok"]),
    )
    with pytest.raises(EmptyCompletionError):
        r1.call_route(RouteSpec("stub", "nemotron-test"), [{"role": "user", "content": "hi"}], timeout_sec=1.0)
    assert sum(1 for x in log1 if x["kind"] == "create") == 1

    # Case 2: sufficient budget (remaining == 15.0s) -> retry with capped remaining timeout
    ticks2 = iter([200.0, 205.0, 207.0])
    monkeypatch.setattr(router_mod.time, "perf_counter", lambda: next(ticks2))
    log2: list[dict[str, Any]] = []
    r2 = LLMRouter(
        [RouteSpec("stub", "nemotron-test")],
        providers={"stub": cfg},
        client_factory=lambda _c, _k: _EmptyClient(log2, ["", "retry_ok"]),
    )
    res2 = r2.call_route(RouteSpec("stub", "nemotron-test"), [{"role": "user", "content": "hi"}], timeout_sec=20.0)
    assert res2.content == "retry_ok"
    assert sum(1 for x in log2 if x["kind"] == "create") == 2
    wo_calls = [x["opts"] for x in log2 if x["kind"] == "with_options"]
    assert wo_calls[-1] == {"timeout": 15.0, "max_retries": 0}


def test_boga_silence_gate_skips_join_trivial_ack_and_p2p_addressed_without_llm_call() -> None:
    main_r = _SpyRouter("main-31lite", reply="ok_reply")
    boga = BogA(router=main_r, corpus=_make_corpus())  # type: ignore[arg-type]

    # Silenced cases (0 LLM calls)
    r_join = boga.observe_detailed([{"type": "join", "player": "Dev", "payload": {}}], channel="group")
    assert r_join.reply is None and r_join.stage == "silence_gate"

    r_ack = boga.observe_detailed([{"type": "chat", "player": "Dev", "payload": {"message": "ок"}}], channel="group")
    assert r_ack.reply is None and r_ack.stage == "silence_gate"

    r_p2p = boga.observe_detailed(
        [{"type": "chat", "player": "Dev", "payload": {"message": "ArsenMC скинь 4 меди"}}],
        online_players=["Dev", "ArsenMC"],
        channel="group",
    )
    assert r_p2p.reply is None and r_p2p.stage == "silence_gate"

    holder: dict[str, Any] = {}
    st_chunks = list(
        boga.observe_stream(
            [{"type": "chat", "player": "Dev", "payload": {"message": "ок"}}],
            channel="group",
            result_holder=holder,
        )
    )
    assert st_chunks == []
    assert holder["result"].reply is None and holder["result"].stage == "silence_gate"
    assert len(main_r.calls) == 0

    # Non-silenced counterexamples
    r_dm = boga.observe_detailed([{"type": "chat", "player": "Dev", "payload": {"message": "ок"}}], channel="dm")
    assert r_dm.reply == "ok_reply"
    r_dir = boga.observe_detailed(
        [{"type": "chat", "player": "Dev", "payload": {"message": "Артур, че думаешь?"}}],
        online_players=["Dev", "ArsenMC"],
        channel="group",
    )
    assert r_dir.reply == "ok_reply"
    r_ev = boga.observe_detailed([{"type": "tilt_discharge", "player": "Dev", "payload": {}}], channel="group")
    assert r_ev.reply == "ok_reply"
    r_gossip = boga.observe_detailed(
        [{"type": "chat", "player": "Dev", "payload": {"message": "ArsenMC опять кабель спалил!"}}],
        online_players=["Dev", "ArsenMC"],
        channel="group",
    )
    assert r_gossip.reply == "ok_reply"
    assert len(main_r.calls) == 4


@pytest.mark.parametrize("chat_ready", [True, False])
def test_main_lifespan_wires_chat_router_with_shared_breaker(monkeypatch, tmp_path, chat_ready: bool) -> None:
    import asyncio
    from app import main as main_mod

    monkeypatch.setenv("VOICE_STT_PRELOAD", "false")
    monkeypatch.setenv("DREAM_ENABLED", "false")
    monkeypatch.setenv("MEMORY_DIR", str(tmp_path))

    class _FakePipe:
        def startup(self, **_kw: Any) -> None:
            pass

        def shutdown(self) -> None:
            pass

    monkeypatch.setattr(main_mod, "get_pipeline", lambda: _FakePipe())
    monkeypatch.setattr(
        main_mod,
        "rag_status",
        lambda: {"memory_ready": True, "t1_count": 0, "t2_count": 0, "semantic_ready": False, "dream_enabled": False},
    )

    class _StubRouter:
        def __init__(self, key: str, ready: bool, breaker: Any) -> None:
            self.key = key
            self.ready = ready
            self.breaker = breaker
            self.routes = [RouteSpec("stub", key)] if ready else []
            self.primary_route = self.routes[0] if self.routes else None

    from_env_calls: list[dict[str, Any]] = []
    boga_calls: list[dict[str, Any]] = []
    created: dict[str, _StubRouter] = {}

    def _fake_from_env(*, routes_env: str = "LLM_ROUTES", fallback_default: bool = True, breaker: Any = None, **_kw: Any):
        from_env_calls.append(
            {"routes_env": routes_env, "fallback_default": fallback_default, "breaker": breaker}
        )
        r = _StubRouter(
            routes_env,
            ready=(chat_ready if routes_env == "CHAT_ROUTES" else routes_env == "LLM_ROUTES"),
            breaker=breaker,
        )
        created[routes_env] = r
        return r

    class _FakeBogA:
        def __init__(self, *, router: Any = None, chat_router: Any = None, **_kw: Any) -> None:
            boga_calls.append({"router": router, "chat_router": chat_router})
            self.model_id = "stub/main"
            self.corpus = SimpleNamespace(soul_source="test", reticl_k=2)
            self.chat_reticl_k = 6

    monkeypatch.setattr(main_mod.LLMRouter, "from_env", staticmethod(_fake_from_env))
    monkeypatch.setattr(main_mod, "BogA", _FakeBogA)

    async def _run() -> None:
        async with main_mod.app_lifespan(main_mod.app):
            pass

    asyncio.run(_run())

    chat_call = next(c for c in from_env_calls if c["routes_env"] == "CHAT_ROUTES")
    main_call = next(c for c in from_env_calls if c["routes_env"] == "LLM_ROUTES")
    assert chat_call["fallback_default"] is False
    assert chat_call["breaker"] is not None
    assert chat_call["breaker"] is main_call["breaker"]
    assert len(boga_calls) == 1
    assert boga_calls[0]["router"] is created["LLM_ROUTES"]
    if chat_ready:
        assert boga_calls[0]["chat_router"] is created["CHAT_ROUTES"]
    else:
        assert boga_calls[0]["chat_router"] is None


def test_execute_events_turn_passes_channel_to_observe_detailed(monkeypatch, tmp_path) -> None:
    import asyncio
    from app import main as main_mod
    from app.bog_a import ObserveResult

    monkeypatch.setenv("MEMORY_DIR", str(tmp_path))
    captured: list[dict[str, Any]] = []

    class _FakeBogA:
        model_id = "stub/main"
        router = None
        corpus = SimpleNamespace(lorebook=SimpleNamespace(resolve_nickname=lambda n: n))

        def observe_detailed(self, events: Any, online_players: Any = None, memory_block: Any = None, **kw: Any) -> ObserveResult:
            captured.append({"events": events, "kw": kw})
            return ObserveResult(reply="ок", model_used="stub/main", stage="primary", latency_ms=5)

    class _NoopPipe:
        ready = False

        def build_memory_block(self, *_a: Any, **_kw: Any) -> str:
            return ""

        def build_context(self, *_a: Any, **_kw: Any) -> Any:
            return SimpleNamespace(block="")

        def remember_events(self, *_a: Any, **_kw: Any) -> None:
            pass

        def remember_observer_reply(self, *_a: Any, **_kw: Any) -> None:
            pass

        def list_pending_interventions(self, **_kw: Any) -> list[Any]:
            return []

        def update_relations_from_events(self, *_a: Any, **_kw: Any) -> None:
            pass

        def format_relations_and_arc_hint(self, *_a: Any, **_kw: Any) -> str:
            return ""

    monkeypatch.setattr(main_mod, "bog_arthur", _FakeBogA())
    monkeypatch.setattr(main_mod, "get_pipeline", lambda: _NoopPipe())
    monkeypatch.setattr(main_mod, "live_voice", SimpleNamespace(is_active=lambda: False))
    monkeypatch.setattr(main_mod, "trajectory_logger", SimpleNamespace(log_turn=lambda **_kw: "id1"))
    monkeypatch.setattr(
        main_mod,
        "mood_engine",
        SimpleNamespace(
            temperature_delta=lambda: 0.0,
            observe_events=lambda *_a, **_kw: None,
            on_events=lambda *_a, **_kw: None,
            prompt_hint=lambda: "",
        ),
    )
    monkeypatch.setattr(
        main_mod,
        "anti_repeat",
        SimpleNamespace(is_repeat=lambda _r: False, record=lambda _r: None, build_hint=lambda: ""),
    )
    monkeypatch.setattr(main_mod, "proactive_arbiter", None)
    monkeypatch.setattr(main_mod, "dossier_store", None)
    monkeypatch.setattr(main_mod, "event_ledger", None)

    pub_req = main_mod.EventsRequest(
        online_players=["Dev"],
        events=[{"event_id": "e1", "timestamp": 1.0, "player": "Dev", "type": "chat", "payload": {"message": "здарова"}}],
    )
    priv_req = main_mod.EventsRequest(
        online_players=["Dev"],
        events=[
            {"event_id": "e2", "timestamp": 2.0, "player": "Dev", "type": "chat", "payload": {"message": "привет", "private": True}}
        ],
    )

    asyncio.run(main_mod._execute_events_turn(pub_req, interjection_sink=None, bypass_coalescer=True))
    asyncio.run(main_mod._execute_events_turn(priv_req, interjection_sink=None, bypass_coalescer=True))

    assert len(captured) == 2
    assert captured[0]["kw"].get("channel") == "group"
    assert captured[1]["kw"].get("channel") == "dm"
