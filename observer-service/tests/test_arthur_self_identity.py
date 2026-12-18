"""TDD: Self-identity grounding so Bog A never mistakes 2nd-person/vocative address for offline IRL Arthur."""

from __future__ import annotations

from app.corpus import CorpusBundle, LorebookResolver
from app.dossier import RecentEventLedger
from app.router import LLMRouter, RouteResult, RouteSpec


def test_split_boga_address_handles_imperatives_discourse_and_keeps_3p_actions() -> None:
    from app.security import split_boga_address, strip_boga_vocatives

    assert split_boga_address("артур расскажи какие квесты про паровоз") == (
        True,
        "расскажи какие квесты про паровоз",
    )
    assert split_boga_address("слушай артур про паровоз и квесты") == (
        True,
        "про паровоз и квесты",
    )
    assert split_boga_address("артур подскажи как крафтить кокс") == (
        True,
        "подскажи как крафтить кокс",
    )
    # 3rd-person physical claim must NOT be treated as bare vocative strip
    assert split_boga_address("артур убил крипера в пещере") == (False, "артур убил крипера в пещере")

    # Mid-sentence vocative stripped cleanly without breaking real claims
    assert "артур" not in strip_boga_vocatives("скажи, артур, что по квестам").lower()
    assert "артур" in strip_boga_vocatives("артур убил крипера в пещере").lower()


def test_detect_contradictions_never_accuses_player_talking_to_boga() -> None:
    ledger = RecentEventLedger(window_sec=900.0)
    t0 = 5000.0
    known = ["Dev", "Арсен", "Артур"]

    def check(msg: str, *, private: bool = False, online: list[str] | None = None) -> str:
        return ledger.detect_contradictions(
            [{"player": "Dev", "type": "chat", "payload": {"message": msg, "private": private}}],
            online if online is not None else ["Dev"],
            known_players=known,
            now=t0,
        )

    # All ways a player talks TO / ABOUT Bog A (AI observer) -> NO lie accusation
    for ok_msg in (
        "артур расскажи про квесты и паровоз",
        "слушай артур что по квестам на сервере",
        "артур ты тут рядом на сервере посмотри",
        "я про тебя артур говорю ты на сервере",
        "артур подскажи про сундук на базе",
        "ты же артур тут в игре видишь всё",
    ):
        assert check(ok_msg) == "", f"False contradiction for: {ok_msg!r}"

    # Private DM to Bog A must never accuse of Arthur being offline
    assert check("артур ты заходил на сервер?", private=True) == ""
    assert check("артур тут квесты сломались", private=True) == ""

    # Genuine 3rd-person physical world claims about offline player Arthur STILL trigger
    assert "[ПРОТИВОРЕЧИЕ" in check("артур убил крипера в пещере")
    assert "[ПРОТИВОРЕЧИЕ" in check("артур копает в пещере")
    assert check("артур убил крипера в пещере", online=["Dev", "Артур"]) == ""


def test_boga_prompt_grounds_self_identity_and_skips_self_lorebook_on_vocative() -> None:
    from app.bog_a import BogA

    seen_prompts: list[str] = []

    class _CapRouter(LLMRouter):
        def call_route(self, route, messages, **kwargs):
            seen_prompts.append(messages[-1]["content"])
            return RouteResult(
                content="вижу твой паровоз",
                route_key=route.key,
                provider=route.provider,
                model_used=route.model_id,
                latency_ms=5,
            )

    lore = LorebookResolver(
        entities_data={
            "Артур": {
                "type": "person",
                "description": "настоящий Артур ИРЛ",
                "aliases": ["артур", "артура"],
                "facts": ["живёт в реале и работает"],
            }
        }
    )
    bundle = CorpusBundle(
        corpus_dir=None,
        soul_text="Ты — Бог А (Артур).",
        soul_source="test",
        author_note="пиши строчными",
        fewshots=[],
        lorebook=lore,
        reticl=None,
        reticl_k=0,
    )
    boga = BogA(router=_CapRouter([RouteSpec("kilo", "nvidia/nemotron-3.5-super-vl:free")]), corpus=bundle)
    res = boga.observe_detailed(
        [{"player": "Dev", "type": "chat", "payload": {"message": "Артур, расскажи про квесты на паровоз"}}],
        online_players=["Dev"],
    )
    assert res.reply == "вижу твой паровоз"
    prompt = seen_prompts[0]
    assert "наблюдатель" in prompt.lower()
    assert "настоящий Артур ИРЛ" not in prompt
