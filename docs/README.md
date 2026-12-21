# ArthurTech / SkufAddon — документация

| Файл | Что это | Роль |
|---|---|---|
| [season1-roadmap.md](season1-roadmap.md) | **Актуальный план Сезона 1 (Steam→IV)** | **Единственный Delivery-роадмап в Git.** 2 трека + статус Бога А |
| [philosophy.md](philosophy.md) | «Философия Артура в GregTech» | **Источник истины по тону.** Откуда взялись Похуит, Нормисная Энтропия, радиация Урала |
| [concept.md](concept.md) | ArthurTech v3 | **Источник истины по механикам.** Дихотомия Пота и Угара, §17–21, режимы линии и термодинамика тильта. Концепцию ВП заменил [промышленный разгон](vp.md) |
| [lore.md](lore.md) | «GregTech: Правильные Вещи Урала» | Лор-фон, флейвор-тексты |
| [archive/roadmap.md](archive/roadmap.md) | Архивный роадмап (v2026-07-22) | Справочник: §13 геймплейный аудит (V1+V3+A+V4, два счётчика тильта) |
| [archive/masterplan.md](archive/masterplan.md) | Мастер-план v4.5 (архив) | Задумка 10 Эр (LuV–UHV отложены в Сезон 2) |
| [archive/linear.md](archive/linear.md) | Исторический срез Linear (архив) | Срез от 2026-07-28; актуальные тикеты — в живом Linear и [season1-roadmap.md](season1-roadmap.md) |
| [archive/endgame-ladder.md](archive/endgame-ladder.md) | Лестница IV→UHV (архив) | Дизайн Эр 6–9 |
| [vp.md](vp.md) | «Ваще похуй» от IV до UHV | Схема руки, расход сети и модернизация старых построек |
| [logic.md](logic.md) | Описание логики проекта | **Источник истины по коду.** Пакеты, классы, механики, рецепты |
| [craft-tree.md](craft-tree.md) | Дерево крафтов | Генерируется `scripts/generate_craft_tree.py` — **не править руками** |
| [quests.md](quests.md) | Черновик квестбука | FTB Quests |
| [newcomer.md](newcomer.md) | Объяснение для новичка | Введение в проект |
| [idea-prompt.md](idea-prompt.md) | Промпт для генерации идей | Рамка проверки любой новой механики |
| [playtest-prompt.md](playtest-prompt.md) | Промпт для геймплейного аудита | Проверка **реализованного** глазами новичка. Зеркало idea-prompt |

> **Discovery vs Delivery:** сырые идеи не коммитятся в роадмап или Linear (личные заметки можно вести в `docs/*.local.md` под `.gitignore`), в работу они переносятся в [season1-roadmap.md](season1-roadmap.md) + Linear после фильтра.

## Порядок чтения

**Новому участнику:** newcomer.md → season1-roadmap.md → philosophy.md.

**Перед новой механикой:** idea-prompt.md, затем season1-roadmap.md (что в скоупе), archive/roadmap.md §13 (аудит тильта) и logic.md (что уже в коде).

**Перед релизом фазы:** playtest-prompt.md — аудит того, что уже в коде, глазами новичка.

## Правило приоритета

При расхождении документов: **код > season1-roadmap.md > archive/roadmap.md §13 > concept.md > philosophy.md**.

concept.md описывает замысел, не реализацию. Многое там помечено «Да, базово» / «Частично», хотя в коде отсутствует — archive/roadmap.md §1 и §13 фиксируют реальное состояние.
