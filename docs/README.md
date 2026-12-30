# ArthurTech / SkufAddon — документация

[Путь скуфа · интерактивный справочник](skufopedia.html) открывается в браузере локально.
Внутри есть единый маршрут Steam → UHV, квесты с зависимостями и наградами, каталог и интерактивные расчёты механик.
Рапорты и Observer описаны в «Механиках». Предложения и проверки собраны в [плане разработки](roadmap.md).
После изменения книги обнови встроенные данные командой `python scripts/update_roadmap.py` из корня проекта.
При правках строительных рецептов сверь состав партий в scripts/construction.py, подсказки FTB и quests/recipe-audit.md.

| Файл | Что это | Роль |
|---|---|---|
| [skufopedia.html](skufopedia.html#road) | **Прохождение Steam → UHV** | Цели, постройки, ключевые крафты и лор |
| [roadmap.md](roadmap.md) | План разработки | Предложения и проверки для совместной игры |
| [season1-roadmap.md](season1-roadmap.md) | Предыдущий план Steam → IV | История задач и развития Бога А. В новом маршруте финал на UHV |
| [archive/roadmap.md](archive/roadmap.md) | Архивный роадмап (v2026-07-22) | Справочник: §13 геймплейный аудит (V1+V3+A+V4, два счётчика тильта) |
| [archive/masterplan.md](archive/masterplan.md) | Мастер-план v4.5 (архив) | Первоначальная задумка десяти эр |
| [archive/linear.md](archive/linear.md) | Исторический срез Linear (архив) | Срез от 2026-07-28. Актуальные тикеты ведутся в Linear |
| [archive/endgame-ladder.md](archive/endgame-ladder.md) | Лестница IV→UHV (архив) | Дизайн Эр 6–9 |
| [archive/philosophy.md](archive/philosophy.md) | «Философия Артура в GregTech» (архив) | Ранний дизайн-док по тону; активный справочник — [skufopedia.html](skufopedia.html) |
| [archive/concept.md](archive/concept.md) | ArthurTech v3 (архив) | Ранний замысел механик (§17–21), написан до кода. Концепцию ВП заменил [промышленный разгон](vp.md) |
| [archive/lore.md](archive/lore.md) | «GregTech: Правильные Вещи Урала» (архив) | Ранний лор-черновик, не обновляется |
| [archive/quests.md](archive/quests.md) | Черновик квестбука (архив) | Устаревший черновик; реальная книга — `quests/` и [skufopedia.html](skufopedia.html) |
| [vp.md](vp.md) | «Ваще похуй» от IV до UHV | Схема руки, расход сети и модернизация старых построек |
| [logic.md](logic.md) | Описание логики проекта | **Источник истины по коду.** Пакеты, классы, механики, рецепты |
| [craft-tree.md](craft-tree.md) | Дерево крафтов | Генерируется `scripts/generate_craft_tree.py` — **не править руками** |
| [newcomer.md](newcomer.md) | Объяснение для новичка | Введение в проект |
| [idea-prompt.md](idea-prompt.md) | Промпт для генерации идей | Рамка проверки любой новой механики |
| [playtest-prompt.md](playtest-prompt.md) | Промпт для геймплейного аудита | Проверка **реализованного** глазами новичка. Зеркало idea-prompt |

> Личные заметки можно вести в `docs/*.local.md` под `.gitignore`. Отобранные предложения попадают в [роадмап](roadmap.md), согласованные задачи — в Linear.

## Порядок чтения

**Новому участнику:** newcomer.md → skufopedia.html.

**Перед новой механикой:** idea-prompt.md, затем [механики](skufopedia.html#mechanics), [план разработки](roadmap.md), archive/roadmap.md §13 (аудит тильта) и logic.md.

**Перед релизом фазы:** playtest-prompt.md — аудит того, что уже в коде, глазами новичка.

## Правило приоритета

Текущую реализацию проверяй по коду и книге FTB Quests. Для планирования используй roadmap.md. Числа для будущих рецептов требуют плейтеста.

archive/concept.md описывает ранний замысел, не реализацию. Многое там помечено «Да, базово» / «Частично», хотя в коде отсутствует — archive/roadmap.md §1 и §13 фиксируют реальное состояние.
