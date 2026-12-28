"""TDD tests for per-request timeout, CHAT_ROUTES split routing, fallback, and multi-turn RetICL framing."""

from __future__ import annotations

from types import SimpleNamespace
from typing import Any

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
