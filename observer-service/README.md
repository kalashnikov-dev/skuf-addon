# Skuf Observer Service

Python/FastAPI-сервис ИИ-наблюдателя («Бог А») рядом с сервером Minecraft: принимает игровые события от мода, подмешивает локальную память и опциональный RAG (Qdrant), обращается к LLM и возвращает реплику для чата (или `null`, если лучше промолчать). Также предоставляет debug-эндпоинты и FastMCP-инструменты для взаимодействия из внешних агентов.

## Требования

- Python 3.10+ (рекомендуется 3.11/3.12)
- Docker / Docker Compose — для деплоя на VM (см. [deploy/docker-compose.yml](../deploy/docker-compose.yml) и [deploy/AUTO_DEPLOY.md](../deploy/AUTO_DEPLOY.md))
- Опционально: Qdrant (`QDRANT_URL`) для семантического поиска поверх файловой памяти

## Настройка провайдера (`.env`)

Скопируй [`.env.example`](.env.example) в `.env` (файл `.env` в `.gitignore`, не коммить). Выбор LLM-провайдера идёт по приоритету:

1. **Любой OpenAI-совместимый API** (высший приоритет): задай `OPENAI_BASE_URL`, `OPENAI_MODEL` (и `OPENAI_API_KEY`).
2. **Azure AI Foundry / Azure OpenAI**: задай `AZURE_OPENAI_API_KEY`, `AZURE_OPENAI_ENDPOINT` (`https://<resource>.services.ai.azure.com/api/projects/<project>/openai/v1`) и `AZURE_OPENAI_DEPLOYMENT` (по умолчанию `gpt-5-mini`).
3. **Gemini** (через OpenAI-совместимый эндпоинт Google AI Studio): задай `GEMINI_API_KEY` (опционально `DEFAULT_MODEL`).

Ключевые параметры в [`.env.example`](.env.example):
- `MEMORY_DIR=./data` — каталог файловой памяти (`facts.json`, `history.json`, атомарная запись через `.tmp` + `os.replace`). Работает всегда, даже без Qdrant.
- `AUTO_FACT_EXTRACTION=true` — фоновое извлечение фактов из чата (явная команда «запомни …» работает всегда).
- `RAG_ENABLED=false`, `QDRANT_URL`, `AZURE_EMBEDDING_DEPLOYMENT` — опциональный семантический слой поверх `knowledge/*.md` и прошлых реплик.
- `DEBUG_ENDPOINTS=true`, `MCP_ENABLED`, `DEBUG_API_KEY` — доступ к debug REST и FastMCP (`/mcp`).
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
- `/mcp` (FastMCP): инструменты `health`, `read_memory`, `read_chat`, `say_to_boga`, `send_chat`, `read_logs` (см. [app/mcp_server.py](app/mcp_server.py)).

## Тесты

Из каталога `observer-service/`:

```bash
pip install -r requirements.txt
pip install pytest
python -m pytest tests -q
```

Покрытие: разбор команд памяти (`test_commands.py`), хранилище/дедупликация фактов (`test_facts.py`), чанкинг `knowledge/` и локальная сессионная память (`test_rag_unit.py`).
