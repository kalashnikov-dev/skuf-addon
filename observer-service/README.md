# Skuf Observer Service

Python/FastAPI-сервис ИИ-наблюдателя («Бог А») рядом с сервером Minecraft: принимает игровые события от мода, подмешивает единую локальную память SQLite (`data/memory.db`: FTS5 + `sqlite-vec` RRF + долговременная память скринов `vision_frames/`), обращается к LLM и возвращает реплику для чата (или `null`, если лучше промолчать). Также предоставляет debug-эндпоинты и FastMCP-инструменты для взаимодействия из внешних агентов.

## Требования

- Python 3.10+ (рекомендуется 3.11/3.12)
- Docker / Docker Compose — для деплоя на VM (см. [deploy/docker-compose.yml](../deploy/docker-compose.yml) и [deploy/AUTO_DEPLOY.md](../deploy/AUTO_DEPLOY.md))
- `sqlite-vec` + (`GEMINI_API_KEY` для `gemini-embedding-2` по умолчанию или `fastembed` для офлайн `EMBEDDING_PROVIDER=local`) — без внешнего Qdrant-сервера

## Настройка провайдера и корпуса (`.env`)

Скопируй [`.env.example`](.env.example) в `.env` (файл `.env` в `.gitignore`, не коммить).

1. **Внешний корпус персоны (`CORPUS_DIR` + `RETICL_K`):**
   - `CORPUS_DIR` указывает на внешний каталог `arthur_corpus/` (`knowledge/SOUL.md`, `author_note.txt`, `fewshots.json`, `entities.json`, `config/player_nicknames.json`). Если не задан — используется встроенный фоллбэк `app/persona/`.
   - `RETICL_K=0` (по умолчанию) — лёгкий приватный режим (~80 МБ RAM, без `reticl_index.sqlite` и FastEmbed). `RETICL_K=3` включает поиск похожих реплик (чистый stdlib FTS5 BM25 + time-decay; для векторного гибрида доустанови `pip install -r requirements-reticl.txt` и задай `RETICL_USE_VECTORS=true`).
2. **Config-driven LLM Router (`app/router.py`):**
   - `LLM_ROUTES=openrouter:meta/muse-ember-1.1:free,openrouter:nvidia/nemotron-3.5-super-vl:free,gemini:gemini-3.1-flash-lite` — упорядоченная цепочка `provider:model` с in-memory Circuit Breaker (3 сбоя → cooldown 60 с) и реактивным откатом при HTTP 403.
   - `DREAM_ROUTES` — отдельный маршрут для фонового Dreaming / CORE-экстракции.
   - Встроенные провайдеры: `openrouter`, `gemini`, `openai` (`OPENAI_BASE_URL`), `azure`, `groq`, `together`, `deepseek`, `ollama`. Новые OpenAI-совместимые провайдеры подключаются через `LLM_PROVIDERS_JSON` без правок кода.

Ключевые параметры в [`.env.example`](.env.example):
- `EVENTS_API_KEY` — shared secret (`Authorization: Bearer ...` / `X-Api-Key`) для `POST /events` (совпадает с `ObserverConfig.API_KEY` в Java-моде, обязательно для отдельной VM).
- `MEMORY_DIR=./data` — каталог памяти (`memory.db` с WAL + FTS5 + `sqlite-vec`, кольцевой буфер `vision_frames/` до 50 JPEG, `trajectories.jsonl`, `ratings.jsonl`, `dream_history/`). Существующие `facts.json`/`history.json` мигрируют автоматически в `.bak`.
- `AUTO_FACT_EXTRACTION=true` — фоновое CORE-извлечение фактов с фильтром «реальность vs стёб» в `T2` (`Defer`); явная команда «запомни …» пишется сразу в `T1` (с защитой T0 от инъекций).
- `DREAM_ENABLED=false`, `DREAM_IDLE_MINUTES=60` — фоновая idle-консолидация (`T2 → T1` при ≥2 подтверждениях, мягкое `invalid_at`, дифф для отката через MCP-тул `dream`).
- `RAG_ENABLED=true`, `EMBEDDING_PROVIDER=gemini` (`gemini-embedding-2`, 768d мультимодально для текста+JPEG) или `local` (`intfloat/multilingual-e5-small`, 384d), `SQLITE_VEC_ENABLED=true`, `VISION_MAX_DISK_FRAMES=50`.
- `DEBUG_ENDPOINTS=true`, `MCP_ENABLED`, `DEBUG_API_KEY`, `DEBUG_REQUIRE_KEY` — доступ к debug REST и FastMCP (`/mcp`).
- `SEND_CHAT_BACKEND=rcon|mod|none` — отправка сообщений в игровой чат через RCON (`RCON_*`) или входящий HTTP мода (`MOD_CHAT_URL`, порт `8081`).

## Запуск локально

```powershell
cd observer-service
python -m venv .venv
.\.venv\Scripts\Activate.ps1
pip install -r requirements.txt
uvicorn app.main:app --host 127.0.0.1 --port 8080 --reload
```

### Локальный харнесс (без Minecraft)

[observe_local.py](observe_local.py) поднимает реальное FastAPI-приложение in-process через `TestClient` (с памятью, провайдером и RAG):

```powershell
# Интерактивный REPL
python observe_local.py

# Сценарный прогон с выводом памяти
python observe_local.py --scenario scenarios/demo.json --delay 2 --dump-memory
```

### Docker Compose

Из каталога `deploy/`:

```bash
docker compose up -d --build
```

Контейнер `skuf-observer` пробрасывает `127.0.0.1:8080`, монтирует `../observer-service/data:/app/data` (память сохраняется при пересборке) и использует `host.docker.internal` для доступа к RCON/моду на хосте.

## HTTP API и MCP

Основные эндпоинты:
- `GET /health` — статус сервиса, активный провайдер/модель, состояние памяти/RAG.
- `GET /memory` — текущие сохранённые факты и недавняя история.
- `POST /events` — приём батча игровых событий от мода; возвращает `{"comment": "..."}` или `{"comment": null}`.

Формат `POST /events`:

```json
{
  "events": [
    {
      "event_id": "…",
      "timestamp": 1710000000,
      "player": "Nick",
      "type": "death",
      "payload": {},
      "dimension": "minecraft:overworld",
      "pos": [0, 64, 0]
    }
  ],
  "online_players": ["Nick"]
}
```

Debug / MCP (требуют `DEBUG_ENDPOINTS=true` / `MCP_ENABLED=true`, опционально `Authorization: Bearer <DEBUG_API_KEY>` или `X-Debug-Key`):
- `POST /chat`, `GET /logs`, `GET /logs/stream`, `POST /send_chat`
- `/mcp` (FastMCP): инструменты `health`, `read_memory`, `read_chat`, `say_to_boga`, `send_chat`, `read_logs`, `dream`, `rate_reply` (см. [app/mcp_server.py](app/mcp_server.py)).

## Тесты

Из каталога `observer-service/`:

```bash
pip install -r requirements.txt
pip install pytest
python -m pytest tests -q
```

Покрытие: разбор команд памяти (`test_commands.py`), хранилище/дедупликация фактов (`test_facts.py`), чанкинг `knowledge/` и локальная сессионная память (`test_rag_unit.py`).
