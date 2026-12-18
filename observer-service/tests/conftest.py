"""Ensure local .env settings never leak API keys, routes, or live network calls into pytest."""

from __future__ import annotations

import ipaddress
import os
import socket
from typing import Any

import dotenv
import pytest

_SCRUB_ENV_VARS = (
    "GEMINI_API_KEY",
    "GOOGLE_API_KEY",
    "OPENROUTER_API_KEY",
    "KILO_API_KEY",
    "NVIDIA_API_KEY",
    "GROQ_API_KEY",
    "OPENAI_API_KEY",
    "AZURE_OPENAI_API_KEY",
    "AZURE_OPENAI_ENDPOINT",
    "LLM_ROUTES",
    "EXTRACT_ROUTES",
    "DREAM_ROUTES",
    "VOICE_CALL_MODELS",
    "VOICE_LIVE_MODELS",
)

# Force deterministic offline defaults BEFORE app modules import
os.environ.setdefault("MCP_ENABLED", "false")
os.environ.setdefault("DEBUG_ENDPOINTS", "false")
os.environ.setdefault("VOICE_ENABLED", "false")
os.environ.setdefault("VOICE_STT_ENABLED", "false")
os.environ.setdefault("VOICE_STT_PRELOAD", "false")
os.environ.setdefault("EMBEDDING_PROVIDER", "none")

# Prevent import-time load_dotenv(".env") in app.main / app.bog_a from leaking dev machine secrets
dotenv.load_dotenv = lambda *args, **kwargs: False  # type: ignore[assignment]
for _key in _SCRUB_ENV_VARS:
    os.environ.pop(_key, None)


def _is_loopback_address(address: Any) -> bool:
    if not isinstance(address, tuple) or not address:
        return True  # AF_UNIX / non-INET
    host = address[0]
    if not isinstance(host, str) or not host or host.lower() == "localhost":
        return True
    try:
        return ipaddress.ip_address(host).is_loopback
    except ValueError:
        return False


@pytest.fixture(autouse=True)
def _isolate_test_env_and_network(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(dotenv, "load_dotenv", lambda *args, **kwargs: False)
    for key in _SCRUB_ENV_VARS:
        monkeypatch.delenv(key, raising=False)
    monkeypatch.setenv("MCP_ENABLED", "false")
    monkeypatch.setenv("DEBUG_ENDPOINTS", "false")
    monkeypatch.setenv("VOICE_ENABLED", "false")
    monkeypatch.setenv("VOICE_STT_ENABLED", "false")
    monkeypatch.setenv("VOICE_STT_PRELOAD", "false")
    monkeypatch.setenv("EMBEDDING_PROVIDER", "none")

    real_connect = socket.socket.connect

    def _guarded_connect(self: socket.socket, address: Any) -> Any:
        if not _is_loopback_address(address):
            raise RuntimeError(f"Blocked outbound network connect in pytest: {address!r}")
        return real_connect(self, address)

    monkeypatch.setattr(socket.socket, "connect", _guarded_connect)
