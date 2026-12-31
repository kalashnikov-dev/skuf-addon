"""Offline unit tests for observer-service/scripts/generate_lore_quotes.py."""

from __future__ import annotations

import json
import sys
from pathlib import Path

_SCRIPT_DIR = Path(__file__).resolve().parent.parent / "scripts"
if str(_SCRIPT_DIR) not in sys.path:
    sys.path.insert(0, str(_SCRIPT_DIR))

import generate_lore_quotes as glq  # noqa: E402


def test_parse_model_specs_defaults_and_flags() -> None:
    defaults = glq.parse_model_specs()
    assert len(defaults) == 2
    assert defaults[0].pass_id == "gemini:gemini-3.1-flash-lite@minimal"
    assert defaults[0].effort == "minimal"
    assert [r.key for r in defaults[0].routes] == ["gemini:gemini-3.1-flash-lite"]
    assert defaults[1].pass_id == "gemini:gemini-3.1-flash-lite@medium"
    assert defaults[1].effort == "medium"
    assert [r.key for r in defaults[1].routes] == ["gemini:gemini-3.1-flash-lite"]

    with_nemo = glq.parse_model_specs(with_nemotron=True)
    assert len(with_nemo) == 3
    nemo = with_nemo[2]
    assert nemo.effort == "medium"
    assert nemo.timeout_sec == 120.0
    assert [r.key for r in nemo.routes] == [
        "openrouter:nvidia/nemotron-3.5-super-vl:free",
        "kilo:nvidia/nemotron-3.5-super-vl:free",
    ]

    custom = glq.parse_model_specs(
        models_raw="openrouter:nvidia/nemotron-3.5-super-vl:free@medium, gemini:gemini-3.1-flash-lite@low"
    )
    assert len(custom) == 2
    assert custom[0].routes[0].provider == "openrouter"
    assert custom[0].routes[0].model_id == "nvidia/nemotron-3.5-super-vl:free"
    assert custom[0].effort == "medium"
    assert custom[1].routes[0].provider == "gemini"
    assert custom[1].routes[0].model_id == "gemini-3.1-flash-lite"
    assert custom[1].effort == "low"


def test_resolve_items_keys_anchors_and_spec_json(tmp_path: Path) -> None:
    catalog = glq.load_repo_catalog(Path(__file__).resolve().parents[2])
    items = glq.resolve_items(
        keys=["c2_cnc", "skufaddon.vp.lore", "my_custom_thing"],
        anchors={
            "c2_cnc": "базовый ЧПУ-станок в цеху",
            "my_custom_thing": "самопальный агрегат",
        },
        catalog=catalog,
    )
    assert len(items) == 3

    cnc = items[0]
    assert cnc.key == "c2_cnc"
    assert cnc.kind == "quest_quote"
    assert cnc.max_len == 105
    assert cnc.title
    assert cnc.anchor == "базовый ЧПУ-станок в цеху"
    assert cnc.context_hint  # pulled read-only from quest_text.HINTS

    vp = items[1]
    assert vp.key == "skufaddon.vp.lore"
    assert vp.kind == "lore"
    assert vp.max_len == 95
    assert "§" not in vp.current_quote
    assert vp.current_quote

    custom = items[2]
    assert custom.key == "my_custom_thing"
    assert custom.kind == "custom"
    assert custom.max_len == 105
    assert custom.anchor == "самопальный агрегат"

    spec_file = tmp_path / "items.json"
    spec_file.write_text(
        json.dumps(
            [
                {
                    "key": "new_lore_1",
                    "title": "Новый агрегат",
                    "subtitle": "Описание",
                    "anchor": "мем про гараж",
                    "max_len": 80,
                }
            ],
            ensure_ascii=False,
        ),
        encoding="utf-8",
    )
    spec_items = glq.resolve_items(spec_path=spec_file, catalog=catalog)
    assert len(spec_items) == 1
    assert spec_items[0].key == "new_lore_1"
    assert spec_items[0].title == "Новый агрегат"
    assert spec_items[0].anchor == "мем про гараж"
    assert spec_items[0].max_len == 80


def test_build_caption_messages_is_caption_first_without_chat_turns() -> None:
    calls: list[dict[str, object]] = []

    class _FakeHit:
        def __init__(self, pair_id: str, setup: str, arthur: str) -> None:
            self.pair_id = pair_id
            self.setup = setup
            self.arthur = arthur

    class _FakeRetICL:
        ready = True

        def search(self, query: str, *, top_k: int = 3, source_filter: str = "") -> list[_FakeHit]:
            calls.append({"query": query, "top_k": top_k, "source_filter": source_filter})
            return [
                _FakeHit("p1", "ПРИВЕТ_ИЗ_СЕТАПА_1", "чисто движ без лишних базаров"),
                _FakeHit("p2", "ПРИВЕТ_ИЗ_СЕТАПА_2", "звони мне на +7 999 123-45-67 щас"),
                _FakeHit("p3", "ПРИВЕТ_ИЗ_СЕТАПА_3", "пиши на test@example.com срочно"),
            ]

    class _FakeLorebook:
        def build_lorebook_block(self, text: str) -> tuple[str, list[str]]:
            return ("Факт из лорбука про цех.", ["ceh"])

    class _FakeCorpus:
        soul_text = "SOUL_MARKER: живой разговорный голос."
        lorebook = _FakeLorebook()
        reticl = _FakeRetICL()
        fewshots = [{"setup": "CHAT_FEWSHOT_SETUP", "arthur": "CHAT_FEWSHOT_REPLY"}]

    items = [
        glq.QuoteTarget(
            key="c2_cnc",
            title="ЧПУ-станок",
            subtitle="Токарный работяга",
            anchor="точит болванки сам",
            context_hint="Собери ЧПУ на верстаке",
            kind="quest_quote",
            max_len=105,
        )
    ]
    canon = [("Эталонный станок", "чисто в кашу мнёт")]

    messages = glq.build_caption_messages(_FakeCorpus(), items, canon_examples=canon)

    assert [m["role"] for m in messages] == ["system", "user"]
    sys_content = messages[0]["content"]
    user_content = messages[1]["content"]

    assert "SOUL_MARKER" in sys_content
    assert "Эталонный станок -> «чисто в кашу мнёт»" in sys_content
    assert "CHAT_FEWSHOT_SETUP" not in sys_content
    assert "CHAT_FEWSHOT_REPLY" not in sys_content
    assert "Факт из лорбука про цех." in user_content
    assert "чисто движ без лишних базаров" in user_content
    assert "ПРИВЕТ_ИЗ_СЕТАПА_1" not in sys_content
    assert "ПРИВЕТ_ИЗ_СЕТАПА_1" not in user_content
    assert "+7 999 123-45-67" not in user_content
    assert "test@example.com" not in user_content
    assert '"key": "c2_cnc"' in user_content
    assert calls and all(c["source_filter"] == "group_safe" for c in calls)


def test_clean_and_validate_candidate_flags_all_violations() -> None:
    assert glq.clean_candidate("  «текст цитаты» — Артур  ") == "текст цитаты"
    assert glq.clean_candidate('"ещё одна строка" - артур') == "ещё одна строка"

    clean_55 = "а" * 55
    assert glq.validate_candidate(clean_55, max_len=95) == []

    assert "empty" in glq.validate_candidate("   ", max_len=95)
    assert "multiline" in glq.validate_candidate("первая строка\nвторая строка", max_len=95)
    assert "too_long" in glq.validate_candidate("б" * 96, max_len=95)
    assert "banned_cliche:чувак" in glq.validate_candidate("ну ты Чувак выдал конечно", max_len=95)
    assert "banned_cliche:гений" in glq.validate_candidate("чистый гений сборки", max_len=95)
    assert "pii" in glq.validate_candidate("звони на +7 912 345-67-89 щас", max_len=95)
    assert "pii" in glq.validate_candidate("пиши на a@b.ru потом", max_len=95)

    parsed = glq.parse_batch_response(
        '<think>раздумья</think>\n```json\n{"k1": ["«первый» — Артур", "второй"], "extra": ["игнор"]}\n```',
        expected_keys=["k1", "k2"],
    )
    assert parsed == {"k1": ["первый", "второй"]}


def test_run_generation_caches_batches_and_supports_selective_only(tmp_path: Path) -> None:
    class _FakeCorpus:
        soul_text = "SOUL"
        lorebook = None
        reticl = None

    items = [
        glq.QuoteTarget(key="k1", title="Один", anchor="якорь 1"),
        glq.QuoteTarget(key="k2", title="Два", anchor="якорь 2"),
    ]
    passes = glq.parse_model_specs()
    cache_path = tmp_path / "cache.json"
    calls: list[tuple[str, list[str]]] = []
    counter = {"n": 0}

    def fake_caller(pass_spec: glq.ModelPass, messages: list[dict[str, str]]) -> tuple[str, str]:
        counter["n"] += 1
        user_txt = messages[1]["content"]
        requested = [k for k in ("k1", "k2") if f'"key": "{k}"' in user_txt]
        calls.append((pass_spec.pass_id, requested))
        payload = {k: [f"{k}_{pass_spec.effort}_v{counter['n']}_1", f"{k}_{pass_spec.effort}_v{counter['n']}_2"] for k in requested}
        return json.dumps(payload, ensure_ascii=False), pass_spec.routes[0].key

    # 1. First run generates both items across both passes.
    res1 = glq.run_generation(
        items=items,
        passes=passes,
        corpus=_FakeCorpus(),
        cache_path=cache_path,
        call_pass=fake_caller,
        canon_examples=[],
    )
    assert len(calls) == 2
    assert cache_path.is_file()
    assert len(res1["k1"]) == 4
    assert len(res1["k2"]) == 4
    k1_first = [c.text for c in res1["k1"]]

    # 2. Second identical run reuses cache -> 0 new calls.
    calls.clear()
    res2 = glq.run_generation(
        items=items,
        passes=passes,
        corpus=_FakeCorpus(),
        cache_path=cache_path,
        call_pass=fake_caller,
        canon_examples=[],
    )
    assert calls == []
    assert [c.text for c in res2["k1"]] == k1_first

    # 3. Selective --only k2 re-runs ONLY k2 and keeps k1 intact.
    calls.clear()
    res3 = glq.run_generation(
        items=items,
        passes=passes,
        corpus=_FakeCorpus(),
        cache_path=cache_path,
        call_pass=fake_caller,
        only={"k2"},
        canon_examples=[],
    )
    assert len(calls) == 2
    assert all(req == ["k2"] for _pid, req in calls)
    assert [c.text for c in res3["k1"]] == k1_first
    assert all("_v3_" in c.text or "_v4_" in c.text for c in res3["k2"])


def test_render_blind_review_shuffles_hides_models_and_writes_key() -> None:
    items = [
        glq.QuoteTarget(
            key="c2_cnc",
            title="ЧПУ-станок",
            subtitle="Токарный работяга",
            anchor="точит болванки",
            current_quote="старая цитата",
            max_len=95,
        )
    ]
    cands = {
        "c2_cnc": [
            glq.Candidate("gemini:gemini-3.1-flash-lite@minimal", "gemini:gemini-3.1-flash-lite", "minimal", 1, "вар 1", []),
            glq.Candidate("gemini:gemini-3.1-flash-lite@minimal", "gemini:gemini-3.1-flash-lite", "minimal", 2, "вар 2", ["too_long"]),
            glq.Candidate("gemini:gemini-3.1-flash-lite@medium", "gemini:gemini-3.1-flash-lite", "medium", 1, "вар 3", []),
            glq.Candidate("nemotron@medium", "openrouter:nvidia/nemotron-3.5-super-vl:free", "medium", 1, "вар 4", []),
        ]
    }

    md_blind, key_map = glq.render_blind_review(items, cands, seed=42, show_models=False)
    for secret in ("gemini-3.1-flash-lite", "minimal", "medium", "nemotron"):
        assert secret not in md_blind
    assert "**A.**" in md_blind and "**B.**" in md_blind and "**C.**" in md_blind and "**D.**" in md_blind
    assert "[warn: too_long]" in md_blind

    # Deterministic seeded shuffle.
    md_blind_2, key_map_2 = glq.render_blind_review(items, cands, seed=42, show_models=False)
    assert md_blind == md_blind_2
    assert key_map == key_map_2

    assert set(key_map["c2_cnc"].keys()) == {"A", "B", "C", "D"}
    for meta in key_map["c2_cnc"].values():
        assert set(meta.keys()) == {"pass_id", "route", "effort", "variant", "text", "warnings"}

    md_open, _ = glq.render_blind_review(items, cands, seed=42, show_models=True)
    assert "gemini:gemini-3.1-flash-lite@minimal" in md_open
    assert "nemotron@medium" in md_open


def test_cli_main_end_to_end_with_stub_caller(tmp_path: Path, monkeypatch: object) -> None:
    spec_file = tmp_path / "items.json"
    spec_file.write_text(
        json.dumps([{"key": "t1", "title": "Тест", "anchor": "проверка CLI", "max_len": 90}], ensure_ascii=False),
        encoding="utf-8",
    )
    out_dir = tmp_path / "out"

    class _FakeCorpus:
        soul_text = "SOUL"
        lorebook = None
        reticl = None

    monkeypatch.setattr(glq, "load_corpus", lambda: _FakeCorpus())  # type: ignore[attr-defined]
    monkeypatch.setattr(
        glq,
        "make_router_caller",
        lambda: (lambda p, msgs: (json.dumps({"t1": [f"подпись {p.effort} 1", f"подпись {p.effort} 2"]}, ensure_ascii=False), p.routes[0].key)),  # type: ignore[attr-defined]
    )

    rc = glq.main(["--spec", str(spec_file), "--out-dir", str(out_dir), "--seed", "7"])
    assert rc == 0
    assert (out_dir / "review.md").is_file()
    assert (out_dir / "review.key.json").is_file()
    assert (out_dir / "cache.json").is_file()
    review_txt = (out_dir / "review.md").read_text(encoding="utf-8")
    assert "gemini-3.1-flash-lite" not in review_txt
    key_data = json.loads((out_dir / "review.key.json").read_text(encoding="utf-8"))
    assert set(key_data["t1"].keys()) == {"A", "B", "C", "D"}




