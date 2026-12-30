# Промпт: геймплейный и технический аудит SkufAddon (Steam → UHV)

Рамка для **проверки того, что уже реализовано в коде**. Зеркало [idea-prompt.md](idea-prompt.md): тот фильтрует новые идеи до записи, этот вскрывает софтлоки, дюпы, мёртвые ветки, баги и непонятное в готовом моде.

Запускать: перед релизом фазы, после закрытия крупной ветки, при подозрении «механику добавили, а её никто не трогает».

---

## 1. Режимы запуска (`mode`) и N=0 guard

Укажи режим в запросе (если не указан — `full`):

| Режим | Когда | Каналы | Скоуп |
|---|---|---|---|
| `full` | Перед релизом / большим плейтестом | `L1 + L2 + L3` (+ опционально Dump B) | Весь мод: `Steam→IV`, `LuV→UHV`, соц-/кооп-слой |
| `tier <Steam..UHV>` | После правок одной главы | `L1 + релевантный L2` | Указанная глава и стыки с соседними |
| `feature <подсистема>` | После PR / новой механики | `L1 + релевантные L2/L3` | Конкретный модуль, его рецепты, квесты, UI |
| `live` | Проверка визуала, HUD и экранов | `L3` | `runDevClient`: FTB Quests, EMI/JEI, F8, iPhone 13, Бог А, мультиблоки |

> **N=0 guard (обязательно):** если по выбранному скоупу найдено `0` файлов/классов/квестов — **немедленно остановиться** и выдать `NOT ASSESSED — пустой скоуп: <что искали>`. Пустая таблица никогда не означает «багов нет».

---

## 2. Две персоны (вердикты не усреднять)

Оценивай мод раздельно с двух позиций:

- **Заводчанин** — прошёл GregTech CEu/GT5u/GTNH, знает тиры, мультиблоки, оверклок и maintenance, но **впервые ставит SkufAddon**. Следит за рецептами, экономикой, тильтом, ВП, прогрессией `Steam→IV` и `LuV→UHV`, балансом и рутиной (tedium vs QoL).
- **Новичок в коопе (Артур-режим)** — `0` опыта в GregTech/Minecraft. Следит за первым часом, читаемостью квестов/EMI/Jade/тултипов, F8-рапортами, iPhone 13, Богом А и тем, есть ли чем заняться без пота.

**Анти-подхалимство:** не оправдывай дизайн («тут так задумано»). Если обе персоны полностью согласны по спорной механике — перепроверь, не пропустил ли конфликт интересов новичка и ветерана.

---

## 3. Источник истины, доказательства и фильтр шума

**Приоритет:** `код и рантайм > FTB Quests / skufopedia.html > roadmap.md > archive/*`.

1. **Evidence-first:** сначала собери `Файл:строка`, цитату `lang`/SNBT, вывод скрипта или пару state/скриншот **ДО и ПОСЛЕ** — потом выноси вердикт. Находка без доказательства не засчитывается.
2. **Анти-усечение `codegraph`:** перед любым заявлением «поле / аннотация (`@Persisted`) / проверка отсутствует» обязательно перепроверь живым `read_file` вокруг символа (урок ложного срабатывания на усечённом выводе `codegraph_explore`).
3. **Триангуляция для `🔴 P0`:** нужно **≥2 независимых сигнала** (например, код + `audit_economy_lp` / `GameTest` / `devbridge`). При одном источнике понижай до `🟠 P1 [1 источник]`.
4. **Право не знать:** всё, что не проверено в рантайме (UI, рендер, звук, клиент Community Pack), помечай `НЕ ПРОВЕРЕНО В РАНТАЙМЕ` — не додумывай ощущения из Java-кода.
5. **Known-noise фильтр (не выносить в баги):**
   - авто-генерируемые GTCEu ключи `material.*` и `fluid.*` (для ingot+liquid материалов);
   - 39 неиспользуемых каменных вариантов руд;
   - финальный трофей `last_bus_ticket` без рецепта-источника;
   - 5 ванильных `circuit 7` shadowing-перекрытий внутри самого GTCEu;
   - авто-генерируемые GTCEu-рецепты (`alloy_smelt_*`, `bend_*`, `compress_*`, `pack_*`, `engrave_*`, `wash_*`) в выбросах LP.

---

## 4. Три канала верификации (`L1 → L2 → L3`)

### L1 · Статика (`codegraph_explore` first + `Grep` по `lang`/SNBT/конфигам)

Начинай с `codegraph_explore`, не читай Java-файлы вслепую до запроса в граф. `Grep` используй для не-кода: `lang`, `.snbt`, `.json`, `.toml`, `skufopedia.html`.

| Подсистема | Стартовый запрос `codegraph_explore` |
|---|---|
| Точка входа и регистрации | `SkufAddon SkufGTAddon SkufItems SkufBlocks SkufMaterials SkufSingleblockMachines SkufMultiblockMachines` |
| Тильт и скрытый УТ | `SkufTiltMachine SkufTiltRecipeLogic SkufTiltUtils HiddenTiltJam HiddenTiltDischarge` |
| Сауна Егора | `SaunaEgoraMachine SaunaEgoraLogic SaunaEgoraPatterns ISaunaProvider ISaunaReceiver` |
| «Ваще похуй» (IV) | `VpController VpHand VpNetwork VpPanel VpRelay VpSynchronizer` |
| Ранние мультиблоки (MV/HV) | `SkufizatorPatterns ChelyabinskProvalMachine ChelyabinskProvalPatterns RazborGeympleyaPatterns` |
| LuV · Угарный Коллайдер | `MemeticCollider ColliderRing ColliderRender` |
| ZPM · Сингулярный Втыкатель | `SilenceTower SilenceTransmitter VtykanieFields` |
| UV · Генератор Правильных Вещей | `CorrectThingsFactory FactoryCube PaidBatchMachine WorkshopShape` |
| UHV · Врата и Новокопейское | `VillageGate GateArch Novokopiyskoe VillageTravel Milestones LinkedStation` |
| EMI и Jade | `SkufEmiPlugin SkufIndexOrder SkufTiltJadeProvider SkufJadePlugin` |
| Бог А (Observer) | `ObserverEvents ObserverGuideContext FtbQuestsBridge SkyExecutor DmChatNetwork VoiceCallManager` |
| iPhone 13 и рапорты F8 | `PhoneItem PhoneCallManager ReportLedger ReportScreen ReportReason XaeroReportDisplay` |
| Рецепты, руды, баланс | `SkufRecipes LateGameRecipes EndgameRecipes SkufRecipeTypes SkufOres SkufBalanceConfig` |
| Аудит-дамп и автотесты | `AuditDumpHook FullProgressionAuditGameTest` |

Не-код для L1: `src/main/resources/assets/skufaddon/lang/{ru_ru,en_us}.json`, `quests/config/ftbquests/quests/chapters/*.snbt`, `scripts/{generate_ftbquests,quest_text,construction}.py`, `docs/skufopedia.html`, `observer-service/knowledge/game_guide.json`.

### L2 · Авто-гейт (готовый инструментарий в репо)

На Windows перед Gradle останови запущенные `runServer`/клиенты и выставляй JDK 17:

```powershell
$env:JAVA_HOME = "E:\Users\fast1\.gradle\jdks\eclipse_adoptium-17-amd64-windows.2"
./gradlew spotlessCheck checkObserverBoundary runGameTestServer build "-Dskufaddon.dumpAudit=<dir>"
python scripts/audit/audit_progression.py --dump-dir "<dir>" --out "<dir>/audit-1.md"
python scripts/audit/audit_economy_lp.py --dump-dir "<dir>" --out "<dir>/audit-2.md"
python scripts/audit/audit_conflicts_and_quests.py --dump-dir "<dir>" --pack-dir "<pack-dir>" --out "<dir>/audit-3.md"
# В observer-service/:
python -m pytest -p no:deepeval tests -q
```

`--pack-dir` опционален (если путь не передан — используй дефолт или явно пометь совместимость с паком как не проверенную).

**Dump B (опционально в `full`):** при наличии пути к реальному инстансу Community Pack (`1.14.5`) прогони изолированный headless dedicated server со свежим `skufaddon-*.jar` и `-Dskufaddon.dumpAudit=<dir-pack>` (оригинальный инстанс **не модифицировать**), затем запусти те же 3 скрипта поверх Dump B. Без него помечай живой старт в паке как `НЕ ПРОВЕРЕНО В РАНТАЙМЕ`.

### L3 · Живой клиент (`./gradlew runDevClient` → `http://127.0.0.1:8089`)

> **Правило before/after probe:** ответ `ok` от `/click`, `/key` или `/chat` — не доказательство. Снимай `/state` + `/screen` + `/screenshot` **ДО и ПОСЛЕ** действия и проверяй лог клиента на ошибки/исключения.

Эндпоинты `DevBridgeHttpServer`:
- Чтение/наблюдение: `/health`, `/state`, `/screen`, `/dm_state`, `/phone_state`, `/voice_status`, `/voice_clips`, `/record_status`.
- Действия: `/join_world`, `/join_server`, `/click`, `/key`, `/text`, `/chat`, `/use_item`, `/screenshot`, `/record_start`, `/record_stop`.

Цели проверки в `full`/`live`: книга квестов (наложения, читаемость), EMI/JEI и тултипы (нет ли сырых ключей), рендер мультиблоков LuV–UHV (нет ли розово-чёрных текстур), F7/F8 оверлеи (не просвечивают ли сквозь открытые GUI), телепорт в Новокопейское и возврат `/pgt home`, экран iPhone 13 и ЛС Бога А.

---

## 5. Девять осей оценки

1. **Первый час** — обе персоны: вход через `steam.snbt`, первая машина/ресурс и видимый эффект аддона; чем занят новичок без опыта GT в первые 15–60 минут.
2. **Замкнутость и орфаны** — по `audit_progression.py`: достижимость `155/155` квестов и всех `skufaddon:*` с нуля (без наград и хардкода IV); для каждого предмета/жидкости: `источник → потребитель → причина трогать`.
3. **Читаемость в момент события** — что игрок поймёт за первые 10 секунд (Jade, звук, частицы, тултипы `ru_ru.json`/`en_us.json`, отсутствие `[debug]` строк). **GTCEu 7.5 check:** отказ рецепта обязан использовать `ModifierFunction.cancel(reason)` / `RecipeLogic.putFailureReason(...)`, а не немой `ModifierFunction.NULL`.
4. **Соблазн vs налог + GTNH tedium-фильтр** — даёт ли механика выбор риск/награда с обеих сторон. Отлавливай объективную рутину по GTNH: повторяемое ручное действие без автоматизации, RNG-няньканье, чисто негативный штраф без апсайда, AFK/спам машин.
5. **Прогрессия, экономика и тупики (`Steam→IV` и `LuV→UHV` раздельно)** — софтлоки, абляция обязательных мультиблоков, опциональность ВП, **HiGHS LP дюп-петли** (включая авто-рециклинг GTCEu в дробителе/дуговой печи), BOM/EU темп и узкие горлышки `>15–20 мин` на одной машине.
6. **Дублирование GTCEu** — проверка заменой проектных названий на нейтральные: что реально добавляет механика сверх базового GTCEu 7.5 (батареи, лазеры, cleanroom, maintenance, оверклок) и не дублируют ли две машины аддона друг друга.
7. **Квесты, онбординг и 2D-layout** — `155` квестов: `&`-экранирование, расстояния узлов (`dist`), наличие подсказки «как получить», явные условия всех 12 ачивок (питание поля, радиус), отсутствие «квестов на объём».
8. **Соц-/кооп-слой и MP-границы** — Бог А (`observer-service`, актуальность `game_guide.json`, отсутствие спойлеров будущих глав), F8-рапорты + Xaero HUD, iPhone 13, музыка, радиусы ачивок и синхронизация на 2–3 игроков, отсутствие прямых импортов `client.*` / `@OnlyIn(Dist.CLIENT)` в `common/` и `observer/` (риск краша dedicated server).
9. **Совместимость со сборкой и деплой** — KubeJS/JEI/EMI и версии модов в Community Pack, наличие `loot_tables` для всех строительных блоков выживания, мёртвые ключи `SkufBalanceConfig` и миграция конфигов, 4-сторонний паритет `Java-код ↔ SNBT ↔ docs/skufopedia.html ↔ game_guide.json` и сверка паттернов мультиблоков с `scripts/construction.py`.

---

## 6. Опциональное делегирование рутины (режим `full` — субагенты / `freebuff`)

В режиме `full` массовую read-only сверку можно распараллелить на 5 пакетов:

| Пакет | Область проверки | Входы |
|---|---|---|
| `FB-1` | Локализация и тултипы | `ru_ru.json`, `en_us.json`, `SkufItems`, `SkufBlocks`, `SkufMaterials`, машины, `Component.translatable` |
| `FB-2` | 155 квестов и гайды | `quest_text.py`, `chapters/*.snbt`, `recipe-audit.md`, `skufopedia.html`, `game_guide.json` |
| `FB-3` | Рецепты и строительные партии | `SkufRecipes`, `LateGameRecipes`, `EndgameRecipes`, `SkufBalanceConfig`, `construction.py` vs `*Patterns.java` |
| `FB-4` | Совместимость с Community Pack | `kubejs/**`, `config/gtceu/`, `config/ftbquests/` инстанса пака |
| `FB-5` | Ассеты, `loot_tables` и границы | `assets/`, `data/`, прямые импорты `client.*` и `@OnlyIn(Dist.CLIENT)` в `common/` |

> **Жёсткое правило:** каждая делегированная находка обязательно перепроверяется основной моделью по коду или дампу до попадания в итоговую таблицу. Статическая сверка не видит авто-рецепты GTCEu — экономику и дюпы закрывает только `L2` HiGHS LP (`audit_economy_lp.py`).

---

## 7. Формат итогового отчёта

1. **Шапка покрытия:** режим, ветка/коммит, статус каждого канала (`L1`, `L2`, `L3`, `Dump B`: выполнено / пропущено / ошибка).
2. **Дневники двух персон раздельно** (короткая проза от первого лица, **без усреднения**):
   - *Заводчанин:* вехи `Steam→IV` и `LuV→UHV`.
   - *Новичок в коопе (Артур-режим):* первый час + квесты, F8, iPhone 13, Бог А.
3. **Таблица находок** (сортировка `🔴 P0` → `🟠 P1` → `🟡 P2` → `🔵 P3`):

| # | Тяжесть | Канал | Ось | Что не так | Доказательство | Что сделать | Регрессионный гейт |
|---:|---|---|---|---|---|---|---|
| 1 | 🔴 P0 | L2 LP + L1 | 5 | ... | `SkufRecipes.java:312` | ... | `audit_economy_lp.py` |

- `🔴 P0` — софтлок, дюп, краш, блокер прохождения (**≥2 независимых источника**).
- `🟠 P1` — баг, мёртвая ветка, риск деплоя/dedicated server, `[debug]`-утечка.
- `🟡 P2` — баланс, tedium, неполные тултипы/карточки, расхождения гайдов.
- `🔵 P3` — шум, техдолг, мелкая полировка.

4. **Что работает (не ломать)** — механически, с привязкой к коду.
5. **Не проверено / ограничения** — явный список непройденных каналов и сред.
6. **Три вопроса дизайнеру** — спорные места, где не ясно, фича это или баг.

**Хранение:** краткую сводку выводи в чат; при `full` полный отчёт сохраняй в артефакт сессии (не захламляй git).

---

## Чего не делать

- Не оценивать по архивным докам (`docs/archive/*`) — это гипотезы, факт только код и рантайм.
- Не предлагать новые фичи в отчёте аудита — идеи идут через [idea-prompt.md](idea-prompt.md).
- Не жаловаться на тон, мат и мемы — это заданный стиль проекта.
- Не хвалить общо («атмосферно» — не вердикт; «игрок строит X ради Y» — вердикт).
- Не списывать дизайн-проблему на «настраивается конфигом».
- Не читать Java-файлы вслепую до `codegraph_explore` (и наоборот — не заявлять об отсутствии символа по усечённому выводу `codegraph` без `read_file`).
- Не ставить `🔴 P0` с одним источником.
- Не править код, рецепты или баланс во время аудита без отдельного запроса.
