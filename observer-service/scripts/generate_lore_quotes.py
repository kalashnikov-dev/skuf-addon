#!/usr/bin/env python3
"""Caption-first generator for standalone Arthur-style quest quotes and .lore lines.

Uses SOUL.md + Lorebook + pam-reticl-v2 (group_safe, Arthur phrases only without setup->)
and approved canon captions instead of reactive chat turns. Never edits HINTS or
functional machine tooltips.

Usage:
    cd observer-service
    python scripts/generate_lore_quotes.py --keys c2_cnc --anchor "c2_cnc=..."
    python scripts/generate_lore_quotes.py --spec items.json --out-dir data-local/lore_quotes
"""

from __future__ import annotations

import argparse
import json
import random
import re
import string
import sys
from collections.abc import Callable
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

_SERVICE_ROOT = Path(__file__).resolve().parent.parent
_REPO_ROOT = _SERVICE_ROOT.parent
if str(_SERVICE_ROOT) not in sys.path:
    sys.path.insert(0, str(_SERVICE_ROOT))

from app.corpus import load_corpus  # noqa: E402
from app.router import LLMRouter, RouteSpec  # noqa: E402

_MC_COLOR_RE = re.compile(r"§[0-9a-fk-or]", re.IGNORECASE)
_QUEST_COLOR_RE = re.compile(r"&[0-9a-fk-or]", re.IGNORECASE)

DEFAULT_MODELS = (
    "gemini:gemini-3.1-flash-lite@minimal",
    "gemini:gemini-3.1-flash-lite@medium",
)
NEMOTRON_PASS_ROUTES = (
    RouteSpec("openrouter", "nvidia/nemotron-3.5-super-vl:free"),
    RouteSpec("kilo", "nvidia/nemotron-3.5-super-vl:free"),
)
DEFAULT_NEMOTRON_EFFORT = "medium"
DEFAULT_NEMOTRON_TIMEOUT_SEC = 120.0
DEFAULT_GEMINI_TIMEOUT_SEC = 60.0
DEFAULT_MAX_LEN = 105
DEFAULT_LORE_MAX_LEN = 95

CANON_QUOTE_KEYS: tuple[str, ...] = (
    "c2_distill",
    "crystal",
    "e_schem",
    "luv_collider",
    "zpm_prime",
    "uv_controller",
)
_PHONE_RE = re.compile(r"(?:\+?7|8)[\s\-()]?\d{3}[\s\-()]?\d{3}[\s\-]?\d{2}[\s\-]?\d{2}")
_EMAIL_RE = re.compile(r"[\w.\-+]+@[\w\-]+\.[\w.\-]+")
_BANNED_CLICHES: tuple[str, ...] = (
    "чувак",
    "гений",
    "балбес",
    "рукожоп",
    "дичь",
    "челик",
    "идиот",
    "бот",
)


@dataclass(frozen=True)
class ModelPass:
    pass_id: str
    routes: tuple[RouteSpec, ...]
    effort: str = "medium"
    timeout_sec: float = DEFAULT_GEMINI_TIMEOUT_SEC
    temperature: float = 0.9


@dataclass(frozen=True)
class QuoteTarget:
    key: str
    title: str
    subtitle: str = ""
    anchor: str = ""
    current_quote: str = ""
    context_hint: str = ""
    kind: str = "custom"  # quest_quote | lore | custom
    max_len: int = DEFAULT_MAX_LEN


@dataclass
class RepoCatalog:
    quests: dict[str, dict[str, Any]] = field(default_factory=dict)
    hints: dict[str, str] = field(default_factory=dict)
    quotes: dict[str, str] = field(default_factory=dict)
    lang_ru: dict[str, str] = field(default_factory=dict)


def _strip_mc_codes(text: str) -> str:
    s = _MC_COLOR_RE.sub("", str(text or ""))
    s = _QUEST_COLOR_RE.sub("", s)
    return re.sub(r"\s+", " ", s).strip()


def _parse_single_model_spec(raw: str) -> ModelPass:
    token = raw.strip()
    if not token:
        raise ValueError("Empty model spec")
    effort = "medium"
    spec_part = token
    if "@" in token:
        spec_part, eff_raw = token.rsplit("@", 1)
        effort = eff_raw.strip().lower() or "medium"
    if ":" in spec_part:
        provider, model_id = spec_part.split(":", 1)
        provider = provider.strip().lower()
        model_id = model_id.strip()
    elif "/" in spec_part:
        provider, model_id = "openrouter", spec_part.strip()
    else:
        provider, model_id = "gemini", spec_part.strip()
    if not provider or not model_id:
        raise ValueError(f"Invalid model spec: {raw!r}")
    timeout_sec = DEFAULT_NEMOTRON_TIMEOUT_SEC if provider in {"openrouter", "kilo"} else DEFAULT_GEMINI_TIMEOUT_SEC
    pass_id = f"{provider}:{model_id}@{effort}"
    return ModelPass(
        pass_id=pass_id,
        routes=(RouteSpec(provider, model_id),),
        effort=effort,
        timeout_sec=timeout_sec,
    )


def parse_model_specs(
    models_raw: str | None = None,
    *,
    with_nemotron: bool = False,
) -> list[ModelPass]:
    if models_raw and models_raw.strip():
        passes = [_parse_single_model_spec(part) for part in models_raw.split(",") if part.strip()]
    else:
        passes = [_parse_single_model_spec(part) for part in DEFAULT_MODELS]
    if with_nemotron:
        passes.append(
            ModelPass(
                pass_id=f"nemotron@{DEFAULT_NEMOTRON_EFFORT}",
                routes=NEMOTRON_PASS_ROUTES,
                effort=DEFAULT_NEMOTRON_EFFORT,
                timeout_sec=DEFAULT_NEMOTRON_TIMEOUT_SEC,
            )
        )
    return passes


def load_repo_catalog(repo_root: Path | None = None) -> RepoCatalog:
    root = repo_root or _REPO_ROOT
    scripts_dir = root / "scripts"
    catalog = RepoCatalog()

    if scripts_dir.is_dir():
        added = False
        if str(scripts_dir) not in sys.path:
            sys.path.insert(0, str(scripts_dir))
            added = True
        try:
            import quest_text as qt  # type: ignore[import-not-found]

            catalog.hints = dict(getattr(qt, "HINTS", {}) or {})
            catalog.quotes = dict(getattr(qt, "QUOTES", {}) or {})
        except Exception:
            pass
        try:
            import generate_ftbquests as g  # type: ignore[import-not-found]

            catalog.quests = dict(getattr(g, "Q", {}) or {})
        except Exception:
            pass
        if added and str(scripts_dir) in sys.path:
            sys.path.remove(str(scripts_dir))

    ru_path = root / "src" / "main" / "resources" / "assets" / "skufaddon" / "lang" / "ru_ru.json"
    if ru_path.is_file():
        try:
            catalog.lang_ru = json.loads(ru_path.read_text(encoding="utf-8"))
        except Exception:
            pass
    return catalog


def _resolve_single_key(
    key: str,
    *,
    anchor: str,
    catalog: RepoCatalog,
    title: str = "",
    subtitle: str = "",
    max_len: int | None = None,
) -> QuoteTarget:
    if key in catalog.quests or key in catalog.quotes:
        meta = catalog.quests.get(key, {})
        return QuoteTarget(
            key=key,
            title=title or str(meta.get("title", key)),
            subtitle=subtitle or str(meta.get("subtitle", "")),
            anchor=anchor,
            current_quote=str(catalog.quotes.get(key, "")),
            context_hint=_strip_mc_codes(catalog.hints.get(key, "")),
            kind="quest_quote",
            max_len=max_len if max_len is not None else DEFAULT_MAX_LEN,
        )
    if key.endswith(".lore") or ".lore." in key or key in catalog.lang_ru:
        current = _strip_mc_codes(catalog.lang_ru.get(key, ""))
        return QuoteTarget(
            key=key,
            title=title or key,
            subtitle=subtitle or ("Лор-строка ru_ru.json" if ".lore" in key else ""),
            anchor=anchor,
            current_quote=current,
            kind="lore" if ".lore" in key else "custom",
            max_len=max_len if max_len is not None else (DEFAULT_LORE_MAX_LEN if ".lore" in key else DEFAULT_MAX_LEN),
        )
    return QuoteTarget(
        key=key,
        title=title or key,
        subtitle=subtitle,
        anchor=anchor,
        kind="custom",
        max_len=max_len if max_len is not None else DEFAULT_MAX_LEN,
    )


def resolve_items(
    *,
    keys: list[str] | None = None,
    anchors: dict[str, str] | None = None,
    spec_path: Path | None = None,
    catalog: RepoCatalog | None = None,
) -> list[QuoteTarget]:
    cat = catalog if catalog is not None else load_repo_catalog()
    anchor_map = anchors or {}
    out: list[QuoteTarget] = []
    seen: set[str] = set()

    if spec_path is not None:
        raw = json.loads(spec_path.read_text(encoding="utf-8"))
        if not isinstance(raw, list):
            raise ValueError(f"Spec file must contain a JSON array: {spec_path}")
        for entry in raw:
            if not isinstance(entry, dict) or not str(entry.get("key", "")).strip():
                raise ValueError(f"Each spec entry must be an object with non-empty 'key': {entry!r}")
            key = str(entry["key"]).strip()
            if key in seen:
                continue
            seen.add(key)
            ml = entry.get("max_len")
            out.append(
                _resolve_single_key(
                    key,
                    anchor=str(entry.get("anchor") or anchor_map.get(key, "")).strip(),
                    catalog=cat,
                    title=str(entry.get("title", "")).strip(),
                    subtitle=str(entry.get("subtitle", "")).strip(),
                    max_len=int(ml) if ml is not None else None,
                )
            )

    for raw_key in keys or []:
        key = raw_key.strip()
        if not key or key in seen:
            continue
        seen.add(key)
        out.append(
            _resolve_single_key(
                key,
                anchor=str(anchor_map.get(key, "")).strip(),
                catalog=cat,
            )
        )
    return out


def _contains_pii(text: str) -> bool:
    return bool(_PHONE_RE.search(text) or _EMAIL_RE.search(text))


def load_canon_examples(catalog: RepoCatalog | None = None) -> list[tuple[str, str]]:
    cat = catalog if catalog is not None else load_repo_catalog()
    examples: list[tuple[str, str]] = []
    for key in CANON_QUOTE_KEYS:
        quote = cat.quotes.get(key, "").strip()
        if not quote:
            continue
        title = str(cat.quests.get(key, {}).get("title", key)).strip()
        examples.append((title, quote))
    return examples


def build_reticl_vocab(
    corpus: Any,
    batch_items: list[QuoteTarget],
    *,
    max_chars: int = 1400,
    top_k: int = 3,
) -> list[str]:
    reticl = getattr(corpus, "reticl", None)
    if not reticl or not getattr(reticl, "ready", False):
        return []
    phrases: list[str] = []
    seen: set[str] = set()
    used = 0
    for item in batch_items:
        query = " ".join(part for part in (item.title, item.subtitle, item.anchor) if part).strip()
        if not query:
            continue
        try:
            hits = reticl.search(query, top_k=top_k, source_filter="group_safe")
        except Exception:
            hits = []
        for hit in hits:
            pid = str(getattr(hit, "pair_id", "") or "")
            if pid and pid in seen:
                continue
            arthur = re.sub(r"\s+", " ", str(getattr(hit, "arthur", "") or "")).strip()
            if not arthur or len(arthur) > 140 or _contains_pii(arthur):
                continue
            if used + len(arthur) + 3 > max_chars:
                return phrases
            if pid:
                seen.add(pid)
            phrases.append(arthur)
            used += len(arthur) + 3
    return phrases


def build_caption_messages(
    corpus: Any,
    batch_items: list[QuoteTarget],
    *,
    canon_examples: list[tuple[str, str]] | None = None,
    catalog: RepoCatalog | None = None,
) -> list[dict[str, str]]:
    examples = canon_examples if canon_examples is not None else load_canon_examples(catalog)
    cliche_list = ", ".join(_BANNED_CLICHES)

    sys_lines = [
        str(getattr(corpus, "soul_text", "") or "").strip(),
        "",
        "=== ЗАДАЧА: САМОДОСТАТОЧНЫЕ ПОДПИСИ К КАРТОЧКАМ И .LORE-СТРОКАМ ===",
        "Ты пишешь НЕ ответ в чате игроку, а самодостаточную короткую лор-подпись для карточки предмета/станка.",
        "Верни СТРОГО валидный JSON-объект вида {\"key\": [\"вариант 1\", \"вариант 2\"]} без пояснений и markdown.",
        "Правила:",
        "- Живой разговорный голос: строчные буквы, естественный ритм, без канцелярита и офисных штампов.",
        "- НЕ обращайся к собеседнику как в чате (не отвечай на вопрос, описывай сам предмет/явление).",
        "- Длина: 1 строка, не превышай max_len каждого объекта.",
        f"- Без ИИ-клише ({cliche_list}) и без PII (телефоны, почты, фамилии).",
        "- Без переносов строк, без внешних кавычек и без подписи автора.",
        "- Вариант 1: сырее и разговорнее. Вариант 2: собраннее и чётче, но тем же живым голосом.",
    ]
    if examples:
        sys_lines.append("")
        sys_lines.append("Эталонные подписи (ориентир по жанру и ритму):")
        for label, quote in examples:
            sys_lines.append(f"{label} -> «{quote}»")

    batch_blob = " ".join(
        part for it in batch_items for part in (it.title, it.subtitle, it.anchor, it.context_hint) if part
    )
    lore_block = ""
    lorebook = getattr(corpus, "lorebook", None)
    if lorebook is not None:
        try:
            lore_block, _entities = lorebook.build_lorebook_block(batch_blob)
        except Exception:
            lore_block = ""

    vocab = build_reticl_vocab(corpus, batch_items)
    payload = [
        {
            "key": it.key,
            "title": it.title,
            "subtitle": it.subtitle,
            "anchor": it.anchor,
            "max_len": it.max_len,
            **({"context_hint": it.context_hint} if it.context_hint else {}),
            **({"current_quote": it.current_quote} if it.current_quote else {}),
        }
        for it in batch_items
    ]

    user_lines = [
        "Справка из лорбука:",
        lore_block.strip() if lore_block and lore_block.strip() else "(нет)",
        "",
        "Живые фразы для словаря и ритма (НЕ копировать дословно, НЕ воспринимать как чат):",
        "\n".join(f"- {p}" for p in vocab) if vocab else "(нет)",
        "",
        "Сгенерируй по 2 разных варианта подписи для каждого объекта:",
        json.dumps(payload, ensure_ascii=False, indent=2),
    ]

    return [
        {"role": "system", "content": "\n".join(sys_lines)},
        {"role": "user", "content": "\n".join(user_lines)},
    ]


_THINK_RE = re.compile(r"<think>.*?</think>", re.DOTALL | re.IGNORECASE)
_FENCE_RE = re.compile(r"```(?:json)?\s*(.*?)\s*```", re.DOTALL | re.IGNORECASE)
_OUTER_QUOTES = "«»\"'“”„"
_CLICHE_PATTERNS: tuple[tuple[str, re.Pattern[str]], ...] = tuple(
    (word, re.compile(rf"(?<!\w){re.escape(word)}(?!\w)", re.IGNORECASE))
    for word in _BANNED_CLICHES
)


def clean_candidate(text: str) -> str:
    s = str(text or "").strip().replace("\r\n", "\n").replace("\r", "\n")
    s = re.sub(r"[ \t]+", " ", s).strip()
    s = s.strip(_OUTER_QUOTES)
    s = re.sub(r"\s*[—–-]\s*Артур\s*$", "", s, flags=re.IGNORECASE).strip()
    s = s.strip(_OUTER_QUOTES).strip()
    return s


def validate_candidate(text: str, *, max_len: int = DEFAULT_MAX_LEN) -> list[str]:
    issues: list[str] = []
    if not text or not text.strip():
        return ["empty"]
    if "\n" in text or "\r" in text:
        issues.append("multiline")
    if len(text.strip()) > max_len:
        issues.append("too_long")
    for word, pat in _CLICHE_PATTERNS:
        if pat.search(text):
            issues.append(f"banned_cliche:{word}")
    if _contains_pii(text):
        issues.append("pii")
    return issues


def parse_batch_response(raw_text: str, expected_keys: list[str]) -> dict[str, list[str]]:
    cleaned = _THINK_RE.sub("", str(raw_text or "")).strip()
    fence = _FENCE_RE.search(cleaned)
    if fence:
        cleaned = fence.group(1).strip()
    match = re.search(r"\{.*\}", cleaned, re.DOTALL)
    if not match:
        raise ValueError(f"No JSON object found in model output: {cleaned[:200]!r}")
    data = json.loads(match.group(0))
    if not isinstance(data, dict):
        raise ValueError("Model JSON root must be an object")

    expected = set(expected_keys)
    out: dict[str, list[str]] = {}
    for key, val in data.items():
        if key not in expected:
            continue
        if isinstance(val, list):
            items = [clean_candidate(v) for v in val if clean_candidate(v)]
        elif isinstance(val, str):
            c = clean_candidate(val)
            items = [c] if c else []
        else:
            items = []
        if items:
            out[key] = items
    return out


@dataclass(frozen=True)
class Candidate:
    pass_id: str
    route: str
    effort: str
    variant: int
    text: str
    warnings: list[str] = field(default_factory=list)


def chunk_items(items: list[QuoteTarget], batch_size: int = 6) -> list[list[QuoteTarget]]:
    size = max(1, batch_size)
    return [items[i : i + size] for i in range(0, len(items), size)]


def load_cache(cache_path: Path) -> dict[str, Any]:
    if cache_path.is_file():
        data = json.loads(cache_path.read_text(encoding="utf-8"))
        if isinstance(data, dict) and isinstance(data.get("entries"), dict):
            return data
    return {"entries": {}}


def save_cache(cache_path: Path, cache: dict[str, Any]) -> None:
    cache_path.parent.mkdir(parents=True, exist_ok=True)
    cache_path.write_text(json.dumps(cache, ensure_ascii=False, indent=2), encoding="utf-8")


def make_router_caller() -> Callable[[ModelPass, list[dict[str, str]]], tuple[str, str]]:
    routers: dict[tuple[RouteSpec, ...], LLMRouter] = {}

    def _call(pass_spec: ModelPass, messages: list[dict[str, str]]) -> tuple[str, str]:
        router = routers.get(pass_spec.routes)
        if router is None:
            router = LLMRouter(list(pass_spec.routes))
            routers[pass_spec.routes] = router
        last_exc: Exception | None = None
        for route in pass_spec.routes:
            try:
                res = router.call_route(
                    route,
                    messages,
                    temperature=pass_spec.temperature,
                    max_tokens=0,
                    reasoning_effort=pass_spec.effort,
                    timeout_sec=pass_spec.timeout_sec,
                )
                return res.content, res.route_key
            except Exception as exc:
                last_exc = exc
        raise RuntimeError(f"All routes failed for {pass_spec.pass_id}: {last_exc}")

    return _call


def run_generation(
    *,
    items: list[QuoteTarget],
    passes: list[ModelPass],
    corpus: Any,
    cache_path: Path,
    call_pass: Callable[[ModelPass, list[dict[str, str]]], tuple[str, str]],
    only: set[str] | None = None,
    batch_size: int = 6,
    canon_examples: list[tuple[str, str]] | None = None,
    catalog: RepoCatalog | None = None,
    retries: int = 1,
) -> dict[str, list[Candidate]]:
    cache = load_cache(cache_path)
    entries: dict[str, dict[str, Any]] = cache.setdefault("entries", {})
    force_keys = only or set()

    for pass_spec in passes:
        pass_bucket = entries.setdefault(pass_spec.pass_id, {})
        to_generate = [
            it
            for it in items
            if (it.key in force_keys) or (it.key not in pass_bucket) or not pass_bucket[it.key].get("variants")
        ]
        for batch in chunk_items(to_generate, batch_size=batch_size):
            messages = build_caption_messages(
                corpus,
                batch,
                canon_examples=canon_examples,
                catalog=catalog,
            )
            expected_keys = [it.key for it in batch]
            parsed: dict[str, list[str]] = {}
            used_route = pass_spec.routes[0].key
            last_err: Exception | None = None
            for attempt in range(retries + 1):
                try:
                    raw_text, used_route = call_pass(pass_spec, messages)
                    parsed = parse_batch_response(raw_text, expected_keys)
                    if parsed:
                        break
                    last_err = ValueError("Empty parsed JSON object")
                except Exception as exc:
                    last_err = exc
                    if attempt >= retries:
                        raise RuntimeError(
                            f"Failed batch {expected_keys} for {pass_spec.pass_id}: {last_err}"
                        ) from exc
            for it in batch:
                variants = parsed.get(it.key, [])
                if variants:
                    pass_bucket[it.key] = {
                        "route": used_route,
                        "effort": pass_spec.effort,
                        "variants": variants,
                    }
            save_cache(cache_path, cache)

    # Assemble validated Candidate list per item in deterministic pass order.
    results: dict[str, list[Candidate]] = {}
    for it in items:
        cands: list[Candidate] = []
        for pass_spec in passes:
            rec = entries.get(pass_spec.pass_id, {}).get(it.key)
            if not rec:
                continue
            route_used = str(rec.get("route", pass_spec.routes[0].key))
            effort_used = str(rec.get("effort", pass_spec.effort))
            for idx, raw_variant in enumerate(rec.get("variants", []), start=1):
                text = clean_candidate(str(raw_variant))
                cands.append(
                    Candidate(
                        pass_id=pass_spec.pass_id,
                        route=route_used,
                        effort=effort_used,
                        variant=idx,
                        text=text,
                        warnings=validate_candidate(text, max_len=it.max_len),
                    )
                )
        results[it.key] = cands
    return results


def _label_for_index(idx: int) -> str:
    if idx < 26:
        return string.ascii_uppercase[idx]
    return f"Z{idx - 25}"


def render_blind_review(
    items: list[QuoteTarget],
    candidates_by_key: dict[str, list[Candidate]],
    *,
    seed: int = 42,
    show_models: bool = False,
) -> tuple[str, dict[str, dict[str, dict[str, Any]]]]:
    lines = [
        "# Кандидаты лор-цитат (слепой отбор)" if not show_models else "# Кандидаты лор-цитат",
        "",
        "Выбери букву или предложи правку. `HINTS` и функциональные тултипы этим инструментом не затрагиваются.",
        "",
    ]
    key_map: dict[str, dict[str, dict[str, Any]]] = {}

    for it in items:
        rng = random.Random(f"{seed}:{it.key}")
        pool = list(candidates_by_key.get(it.key, []))
        if not show_models:
            rng.shuffle(pool)

        lines.append(f"## `{it.key}` — {it.title}")
        if it.subtitle:
            lines.append(f"- Подзаголовок: {it.subtitle}")
        if it.anchor:
            lines.append(f"- Якорь: {it.anchor}")
        if it.current_quote:
            lines.append(f"- Текущая: «{it.current_quote}»")
        lines.append(f"- Лимит длины: ≤ {it.max_len} символов")
        lines.append("")

        item_keys: dict[str, dict[str, Any]] = {}
        for idx, cand in enumerate(pool):
            label = _label_for_index(idx)
            item_keys[label] = {
                "pass_id": cand.pass_id,
                "route": cand.route,
                "effort": cand.effort,
                "variant": cand.variant,
                "text": cand.text,
                "warnings": list(cand.warnings),
            }
            warn_suffix = f" `[warn: {', '.join(cand.warnings)}]`" if cand.warnings else ""
            model_prefix = f" (`{cand.pass_id}` #{cand.variant})" if show_models else ""
            lines.append(f"- **{label}.**{model_prefix} «{cand.text}»{warn_suffix}")
        if not pool:
            lines.append("- *(нет кандидатов)*")
        lines.append("")
        key_map[it.key] = item_keys

    return "\n".join(lines).rstrip() + "\n", key_map


def _parse_anchor_args(raw_anchors: list[str] | None) -> dict[str, str]:
    out: dict[str, str] = {}
    for entry in raw_anchors or []:
        if "=" not in entry:
            raise ValueError(f"--anchor must be in KEY=TEXT format, got: {entry!r}")
        k, v = entry.split("=", 1)
        out[k.strip()] = v.strip()
    return out


def build_arg_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        description="Generate standalone caption-first Arthur lore quotes and .lore candidates."
    )
    parser.add_argument("--keys", help="Comma-separated quest/lang/custom keys.")
    parser.add_argument("--anchor", action="append", help="Per-key lore anchor in KEY=TEXT format (repeatable).")
    parser.add_argument("--spec", type=Path, help="JSON file with array of {key, title, subtitle, anchor, max_len}.")
    parser.add_argument("--only", help="Comma-separated subset of keys to force-regenerate in cache.")
    parser.add_argument(
        "--models",
        help="Comma-separated provider:model@effort specs (overrides default minimal+medium Gemini 3.1 panel).",
    )
    parser.add_argument(
        "--with-nemotron",
        action="store_true",
        help="Append Nemotron 3.5 Super VL (openrouter->kilo, effort=medium, timeout=120s).",
    )
    parser.add_argument("--batch-size", type=int, default=6, help="Items per LLM request (default: 6).")
    parser.add_argument("--seed", type=int, default=42, help="Seed for deterministic blind shuffle.")
    parser.add_argument("--show-models", action="store_true", help="Show model/effort labels directly in review.md.")
    parser.add_argument(
        "--out-dir",
        type=Path,
        default=_SERVICE_ROOT / "data-local" / "lore_quotes",
        help="Output directory for cache.json, review.md, and review.key.json.",
    )
    return parser


def main(argv: list[str] | None = None) -> int:
    # Load .env only in CLI execution so pytest conftest isolation is never bypassed at import time.
    from dotenv import load_dotenv

    load_dotenv(_SERVICE_ROOT / ".env", override=False)

    parser = build_arg_parser()
    args = parser.parse_args(argv)

    keys = [k.strip() for k in (args.keys or "").split(",") if k.strip()]
    if not keys and args.spec is None:
        parser.error("Provide --keys and/or --spec.")

    anchors = _parse_anchor_args(args.anchor)
    catalog = load_repo_catalog()
    items = resolve_items(keys=keys, anchors=anchors, spec_path=args.spec, catalog=catalog)
    if not items:
        parser.error("No valid targets resolved.")

    passes = parse_model_specs(args.models, with_nemotron=args.with_nemotron)
    only = {k.strip() for k in (args.only or "").split(",") if k.strip()} or None

    out_dir: Path = args.out_dir
    out_dir.mkdir(parents=True, exist_ok=True)
    cache_path = out_dir / "cache.json"
    review_path = out_dir / "review.md"
    key_path = out_dir / "review.key.json"

    corpus = load_corpus()
    caller = make_router_caller()
    candidates = run_generation(
        items=items,
        passes=passes,
        corpus=corpus,
        cache_path=cache_path,
        call_pass=caller,
        only=only,
        batch_size=args.batch_size,
        catalog=catalog,
    )
    md_text, key_map = render_blind_review(
        items,
        candidates,
        seed=args.seed,
        show_models=args.show_models,
    )
    review_path.write_text(md_text, encoding="utf-8")
    key_path.write_text(json.dumps(key_map, ensure_ascii=False, indent=2), encoding="utf-8")
    print(f"Wrote {review_path} ({len(items)} items, {len(passes)} passes)")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
