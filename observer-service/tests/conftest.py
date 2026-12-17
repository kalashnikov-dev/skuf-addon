"""Ensure local .env settings never cause FastMCP multi-lifespan conflicts or live voice calls in pytest."""

from __future__ import annotations

import os

os.environ.setdefault("MCP_ENABLED", "false")
os.environ.setdefault("DEBUG_ENDPOINTS", "false")
os.environ.setdefault("VOICE_ENABLED", "false")
os.environ.setdefault("VOICE_STT_ENABLED", "false")
os.environ.setdefault("VOICE_STT_PRELOAD", "false")
os.environ.setdefault("EMBEDDING_PROVIDER", "none")
