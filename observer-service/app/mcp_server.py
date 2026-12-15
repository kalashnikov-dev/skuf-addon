"""FastMCP tools: Claude ↔ observer / Minecraft chat / Dreaming / Rating."""

from __future__ import annotations

import logging
import os
import time
from typing import Any

from fastmcp import FastMCP

logger = logging.getLogger("observer.mcp")

mcp = FastMCP("skuf-observer")


def _debug_ok() -> bool:
    return (os.getenv("DEBUG_ENDPOINTS") or "").strip().lower() in {"1", "true", "yes", "on"}


@mcp.tool
def health() -> dict[str, Any]:
    """Статус observer / Бог А / роутер / корпус / память."""
    from app.azure_client import azure_configured
    from app.main import bog_arthur
    from app.rag import rag_status

    return {
        "status": "ok",
        "debug_endpoints": _debug_ok(),
        "azure_configured": azure_configured(),
        "boga_ready": bog_arthur is not None,
        "model_id": getattr(bog_arthur, "model_id", None) if bog_arthur else None,
        "router": bog_arthur.router.health_snapshot() if bog_arthur else None,
        "reticl_k": bog_arthur.corpus.reticl_k if bog_arthur else 0,
        "memory": rag_status(),
        "ts": time.time(),
    }


@mcp.tool
def read_memory(limit: int = 20) -> dict[str, Any]:
    """Факты T1/T2 и недавние реплики/события из памяти Бог А."""
    from app.rag import get_pipeline

    pipe = get_pipeline()
    facts = [
        {
            "text": f.text,
            "origin": f.origin,
            "player": f.source_player,
            "tier": f.tier,
            "tag": f.tag,
            "confirmations": f.confirmations,
        }
        for f in (pipe.facts.all() if pipe.facts else [])
    ]
    recent = [
        {
            "role": t.role,
            "player": t.player,
            "type": t.event_type,
            "text": t.text,
            "ts": getattr(t, "ts", None),
        }
        for t in (pipe.session.recent(limit) if pipe.session else [])
    ]
    return {"facts": facts, "recent": recent}


@mcp.tool
def read_chat(limit: int = 30, since_id: str | None = None) -> dict[str, Any]:
    """
    Недавний чат/события из session memory.
    since_id — опционально пропустить записи до этого ts (строка float) или текста.
    """
    from app.rag import get_pipeline

    pipe = get_pipeline()
    turns = list(pipe.session.recent(max(limit, 50)) if pipe.session else [])
    items = []
    for t in turns:
        items.append(
            {
                "id": str(getattr(t, "ts", "")),
                "role": t.role,
                "player": t.player,
                "type": t.event_type,
                "text": t.text,
            }
        )
    if since_id:
        filtered = []
        seen = False
        for it in items:
            if seen:
                filtered.append(it)
            elif it["id"] == since_id or it["text"] == since_id:
                seen = True
        items = filtered if seen else items
    return {"messages": items[-limit:], "count": len(items[-limit:])}


@mcp.tool
async def say_to_boga(message: str, persist: bool = False, guide_context: str = "") -> dict[str, Any]:
    """Прямой разговор с Бог А (мимо игрового чата). Возвращает reply и reply_id для оценки."""
    from app.main import talk_to_boga

    return await talk_to_boga(message, persist=persist, guide_context=guide_context)


@mcp.tool
async def send_chat(text: str) -> dict[str, Any]:
    """Написать в игровой чат (RCON или HTTP мода — см. SEND_CHAT_BACKEND)."""
    from app.chat_send import send_to_game_chat

    return await send_to_game_chat(text)


@mcp.tool
def read_logs(limit: int = 80) -> dict[str, Any]:
    """Последние строки логов observer."""
    from app.logbuf import get_log_lines

    lines = get_log_lines(limit)
    return {"lines": lines, "count": len(lines)}


@mcp.tool
def dream(dry_run: bool = False, rollback_id: str | None = None) -> dict[str, Any]:
    """
    Запустить консолидацию памяти Dreaming (T2 -> T1 при >=2 подтверждениях + мягкое устаревание).
    - dry_run=True: только показать, что изменится, без записи.
    - rollback_id="dream_...": откатить память к снапшоту до указанного прогона.
    """
    from app.main import run_dream_action

    return run_dream_action(dry_run=dry_run, rollback_id=rollback_id)


@mcp.tool
def rate_reply(
    reply_id: str,
    rating: str,
    ideal_rewrite: str | None = None,
    note: str | None = None,
) -> dict[str, Any]:
    """Оценить реплику Бога А (good / bad + опциональный ideal_rewrite) для датасета KTO/DPO/ORPO."""
    from app.main import get_trajectory_logger

    return get_trajectory_logger().rate_reply(
        reply_id=reply_id,
        rating=rating,
        ideal_rewrite=ideal_rewrite,
        note=note,
    )
