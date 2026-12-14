# Skuf Addon — GregTech Mod & LLM Observer Service

A Minecraft 1.20.1 Forge / GregTech CEu Modern addon paired with a Python/FastAPI LLM observer service featuring dual-layer memory, optional Qdrant RAG, MCP tooling, and automated GCP deployment.

## Highlights

- **LLM integration:** FastAPI backend supporting OpenAI-compatible APIs (highest priority), Azure AI Foundry, and Gemini.
- **RAG:** embeddings and optional Qdrant vector search over a Markdown knowledge base (`knowledge/`) and past interactions.
- **Persistent memory:** local JSON storage (`facts.json`, `history.json`) with atomic file writes, working even when Qdrant is offline.
- **Java–Python bridge:** asynchronous HTTP client (`skuf-observer-http` / `skuf-observer-chat` workers) plus optional localhost inbound HTTP / RCON chat injection and FastMCP tools (`/mcp`).
- **GregTech CEu Modern mod:** custom machines, multiblocks, progression recipes, tiered FTB Quests, and an F8/Xaero player-report system.
- **CI/CD & Deployment:** GitHub Actions builds the Forge jar, syncs quest chapters, and deploys the Dockerized observer service to a Google Cloud VM over SSH.

## How it works

```text
Java addon (events and messages)
           |
           | POST /events
           v
      FastAPI service
           |
           +-- Memory & RAG (local JSON / optional Qdrant)
           |
           +-- LLM provider (OpenAI-compatible / Azure Foundry / Gemini)
           |
           +-- Optional FastMCP & debug API (/mcp, /chat, /send_chat)
           |
           v
     Response or null
           |
           v
        Java addon
```

The Java addon streams game events to the Python API on background worker threads. The service gathers local memory and optional semantic matches, calls the configured model off the async event loop (`asyncio.to_thread`), and returns a chat comment or `null`. The Python service can be run and tested standalone via an in-process harness (`observe_local.py`).

## Minecraft Mod (GregTech CEu Modern 1.20.1)

- **Platform:** Minecraft `1.20.1`, Forge `47.4.0`, Java `17`, GTCEu Modern `7.5.1`, LDLib `1.0.40.b`.
- **Systems:** custom singleblock and multiblock machines, recipes across voltage tiers, custom soundtrack mixin, persistent F8 player reports with Xaero HUD integration, and the observer HTTP bridge.
- **Quests & Docs:** tiered FTB Quests with recipe audit in [quests/README.md](quests/README.md); design, lore, code overview, and roadmap in [docs/README.md](docs/README.md).

## RAG and memory

The observer combines two memory layers:

- **Local memory (always on):** stores facts and recent conversation turns as JSON (`MEMORY_DIR`), updated atomically via temp file + `os.replace`. Supports explicit `"запомни ..."` commands and optional background LLM fact extraction with deduplication.
- **Semantic search (optional):** splits Markdown files in `observer-service/knowledge/` into chunks, computes embeddings, and queries Qdrant (`RAG_ENABLED=true`). If Qdrant or embeddings are unavailable, the service degrades gracefully to local memory.

## Engineering notes

- **Responsiveness:** Java isolates HTTP calls on dedicated worker threads; FastAPI runs blocking LLM calls in worker threads via `asyncio.to_thread`.
- **Failure handling:** temporary model API errors (`429`/`503`) use retry backoff; retrieval failures are isolated from core response generation.
- **CI/CD:** [gradle.yml](.github/workflows/gradle.yml) verifies Gradle builds; [deploy-gcp.yml](.github/workflows/deploy-gcp.yml) builds the mod jar, syncs quest chapters, and updates the Docker container on GCP over SSH (see [deploy/AUTO_DEPLOY.md](deploy/AUTO_DEPLOY.md)).

## Tech stack

- **AI / backend:** Python, FastAPI, OpenAI SDK, FastMCP, embeddings, Qdrant
- **Minecraft mod:** Java 17, Forge 1.20.1, GregTech CEu Modern, Gradle, Spotless
- **Infrastructure:** Docker Compose, Google Cloud Platform, GitHub Actions

## Quick start & Tests

**Python observer tests** (from `observer-service/`):

```bash
pip install -r requirements.txt
pip install pytest
python -m pytest tests -q
```

**Local observer harness** (no Minecraft server required, from `observer-service/`):

```bash
python observe_local.py --scenario scenarios/demo.json --dump-memory
```

**Java mod build** (from repo root):

```bash
./gradlew spotlessCheck build
```

Full observer setup, `.env` variables, and MCP endpoints are documented in [observer-service/README.md](observer-service/README.md).

## Repository structure

```text
src/                   Java Forge/GTCEu mod (machines, recipes, reports, observer bridge)
observer-service/
  app/main.py          FastAPI endpoints (/events, /health, /memory, debug)
  app/bog_a.py         LLM client, prompts, retry/backoff
  app/mcp_server.py    FastMCP tools (/mcp)
  app/rag/             Chunking, embeddings, Qdrant store, local JSON memory
  knowledge/           Markdown knowledge base for RAG
  scenarios/           Demo event scenarios for observe_local.py
  tests/               Python unit tests (commands, facts, RAG chunking/memory)
  observe_local.py     Standalone in-process REPL and scenario runner
  Dockerfile           API container
quests/                FTB Quests chapters, merge script, and recipe audit
docs/                  Design docs, code reference (logic.md), roadmap, craft tree
scripts/               Asset, FTB Quests, and craft-tree generators
deploy/                Docker Compose, GCP setup, and remote update scripts
.github/workflows/     Gradle CI and GCP auto-deploy workflows
```

## Limitations

- Semantic retrieval requires an external Qdrant instance and an embedding deployment; without them, only local JSON memory is active.
- Retrieval and response quality are not yet evaluated against an automated benchmark suite.

## License

GNU Lesser General Public License v3.0 — see [LICENSE.MD](LICENSE.MD).
