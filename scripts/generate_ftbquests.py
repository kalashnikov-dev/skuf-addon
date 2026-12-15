#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
Generate Monifactory-style FTB Quests datapack (Minecraft 1.20.1 Forge) for ArthurTech / SkufAddon.

Fixes & Best Practices:
  - Exact registration names verified against Java source (SkufMaterials, SkufBlocks, SkufItems, SkufSingleblockMachines, SkufMultiblockMachines).
  - Fluid icons set to corresponding GTCEu fluid buckets (skufaddon:<fluid>_bucket).
  - Signed 64-bit Long hex IDs: clear MSB (& 0x7FFFFFFFFFFFFFFF) so Long.parseLong(id, 16) in FTB Quests never throws NumberFormatException.
  - All voltage tiers share a stable chapter group, independent of the pack's own groups.
"""

import os, sys, io, hashlib
from graphlib import TopologicalSorter

sys.stdout = io.TextIOWrapper(sys.stdout.buffer, encoding="utf-8")

OUT = os.path.join(os.path.dirname(__file__), "..", "quests")
QDIR = os.path.join(OUT, "config", "ftbquests", "quests")
CDIR = os.path.join(QDIR, "chapters")
MID = "skufaddon"

def _full(iid):
    return iid if ":" in iid else f"{MID}:{iid}"

def det_id(seed: str) -> str:
    val = int(hashlib.md5(seed.encode("utf-8")).hexdigest()[:16], 16) & 0x7FFFFFFFFFFFFFFF
    return f"{val:016X}"

GROUP_ID = det_id("chapter_group:skufaddon")
GROUP_TITLE = "Путь скуфа"

def esc(s): return s.replace("\\", "\\\\").replace('"', '\\"')
def s_str(s): return '"' + esc(s) + '"'
def s_desc(lines): return "[" + ", ".join(s_str(l) for l in lines) + "]"

# Builders
def t_item(item_id, count=1): return {"k": "item", "item": item_id, "count": count}
def t_tag(tag, count=1):      return {"k": "tag",  "tag": tag,   "count": count}
def t_fluid(fluid_id, mb=1000): return {"k": "fluid", "fluid": fluid_id, "amount": mb}
def t_check():                return {"k": "check"}
def r_item(item_id, count=1, bonus=0):
    return {"item": item_id, "count": count, "bonus": bonus}

def emit_task(t, quest_key, idx):
    tid = det_id(f"task:{quest_key}:{idx}")
    o = ["\t\t{", f'\t\t\tid: "{tid}"']
    if t["k"] == "item":
        if t["count"] == 1:
            o += ['\t\t\titem: "%s"' % _full(t["item"]), '\t\t\ttype: "item"']
        else:
            o += ['\t\t\tcount: %dL' % t["count"],
                  '\t\t\titem: { Count: 1, id: "%s" }' % _full(t["item"]),
                  '\t\t\ttype: "item"']
    elif t["k"] == "tag":
        o += ['\t\t\tcount: %dL' % t["count"],
              '\t\t\titem: { Count: 1, id: "itemfilters:tag", tag: { value: "%s" } }' % t["tag"],
              '\t\t\ttype: "item"']
    elif t["k"] == "fluid":
        o += ['\t\t\tamount: %dL' % t["amount"],
              '\t\t\tfluid: "%s"' % _full(t["fluid"]),
              '\t\t\ttype: "fluid"']
    else:
        o += ['\t\t\ttype: "checkmark"']
    o.append("\t\t}")
    return "\n".join(o)

def emit_reward(r, quest_key, idx):
    rid = det_id(f"reward:{quest_key}:{idx}")
    o = ["\t\t{", f'\t\t\tid: "{rid}"']
    o += ['\t\t\ttype: "item"', '\t\t\titem: "%s"' % _full(r["item"])]
    if r["count"] > 1:
        o.append(f'\t\t\tcount: {r["count"]}')
    if r["bonus"]:
        o.append(f'\t\t\trandom_bonus: {r["bonus"]}')
    o.append("\t\t}")
    return "\n".join(o)

def emit_quest(q, quest_key):
    qid = q["id"]
    o = ["\t{", f'\t\tid: "{qid}"', f'\t\ttitle: {s_str(q["title"])}']
    if q.get("subtitle"):
        o.append(f'\t\tsubtitle: {s_str(q["subtitle"])}')
    if q.get("icon"):
        o.append('\t\ticon: "%s"' % _full(q["icon"]))
    shape = q.get("shape", "circle")
    size = q.get("size", 1.0)
    o += [f'\t\tx: {q["x"]:.1f}d', f'\t\ty: {q["y"]:.1f}d', f'\t\tshape: "{shape}"', f'\t\tsize: {size:.1f}d']
    if q.get("desc"):
        o.append(f'\t\tdescription: {s_desc(q["desc"])}')
    if q.get("deps"):
        o.append('\t\tdependencies: [%s]' % ", ".join(f'"{d}"' for d in q["deps"]))
    o.append("\t\ttasks: [")
    o.append("\n".join(emit_task(t, quest_key, i) for i, t in enumerate(q["tasks"])))
    o.append("\t\t]")
    if q.get("rewards"):
        o.append("\t\trewards: [")
        # Slot 0 belonged to the old XP reward. Keep item IDs stable in existing saves.
        o.append(",\n".join(emit_reward(r, quest_key, i) for i, r in enumerate(q["rewards"], start=1)))
        o.append("\t\t]")
    o.append("\t}")
    return "\n".join(o)

def emit_quest_link(link_key, linked_quest_id, x, y, shape="hexagon", size=1.5):
    lid = det_id(f"link:{link_key}")
    return "\n".join([
        "\t\t{",
        f'\t\t\tid: "{lid}"',
        f'\t\t\tlinked_quest: "{linked_quest_id}"',
        f'\t\t\tshape: "{shape}"',
        f'\t\t\tsize: {size:.1f}d',
        f'\t\t\tx: {x:.1f}d',
        f'\t\t\ty: {y:.1f}d',
        "\t\t}"
    ])

def emit_chapter(filename, title, icon, order, quests, links=None):
    cid = det_id(f"chapter:{filename}")
    b = ["{", "\tdefault_hide_dependency_lines: false", '\tdefault_quest_shape: ""',
         f'\tfilename: "{filename}"', f'\tgroup: "{GROUP_ID}"',
         '\ticon: "%s"' % _full(icon), f'\tid: "{cid}"', "\timages: [ ]",
         f'\torder_index: {order}', f'\ttitle: {s_str(title)}']
    
    if links:
        b.append("\tquest_links: [")
        b.append(",\n".join(emit_quest_link(k, lq, x, y, sh, sz) for k, lq, x, y, sh, sz in links))
        b.append("\t]")
    else:
        b.append("\tquest_links: [ ]")

    b.append("\tquests: [")
    b.append(",\n".join(emit_quest(Q[k], k) for k in quests))
    b += ["\t]", "}"]
    return "\n".join(b)

# ---------------------------------------------------------------------------
Q = {}
def q(key, **kw):
    if key in Q:
        raise ValueError(f"Duplicate quest: {key}")
    kw["id"] = det_id(f"quest:{key}")
    Q[key] = kw
    return kw

# ============================ CHAPTER 1: Steam ============================
q("c1_skufit", title="1.1 · Скуфит из земли", subtitle="Первый металл Урала", icon="raw_skufit",
  shape="hexagon", size=2.0, x=0, y=0,
  desc=["&bДобудь 8 кусков сырого Скуфита.",
        "&7Ищи жилы в обычном мире на высоте от Y=16 до Y=90. На поверхности присмотрись к камешкам Скуфита.",
        "&o«Артур уже нашёл жилу. Координаты забыл.»"],
  tasks=[t_item("raw_skufit", 8)], rewards=[r_item("minecraft:torch", 6, bonus=2)])

q("c1_normie", title="1.2 · Нормис-пыль", subtitle="Переработка органики", icon="normie_dust_dust",
  shape="circle", size=1.0, x=-2, y=2.5,
  desc=["&bСобери 4 порции Нормис-пыли.",
        "&7В дробителе 2 куска гнилой плоти дают 1 пыль. На первые четыре порции уйдёт 8 кусков.",
        "&o«Вот и первая польза от ночной смены.»"],
  tasks=[t_item("normie_dust_dust", 4)], rewards=[r_item("minecraft:rotten_flesh", 4, bonus=2)], deps_keys=["c1_skufit"])

q("c1_skufit_ingot", title="1.3 · Слитки Скуфита", subtitle="Основа сплавов", icon="skufit_ingot",
  shape="square", size=1.2, x=2, y=2.5,
  desc=["&bВыплавь 2 слитка Скуфита из добытой руды.",
        "&7Оставь их для сплавной печи."],
  tasks=[t_item("skufit_ingot", 2)], rewards=[r_item("minecraft:coal", 3)], deps_keys=["c1_skufit"])

q("c1_steel", title="1.4 · Честная Сталь", subtitle="Переход к LV", icon="honest_steel_ingot",
  shape="hexagon", size=1.8, x=0, y=5,
  desc=["&bПолучи 4 слитка Честной Стали.",
        "&7Сплавная печь за цикл превращает 1 слиток Скуфита и 2 Нормис-пыли в 2 слитка Честной Стали.",
        "&o«Дальше сталь пойдёт на плиты, кабели и нервы.»"],
  tasks=[t_item("honest_steel_ingot", 4)], rewards=[r_item("honest_steel_plate", 2)], deps_keys=["c1_skufit_ingot", "c1_normie"])

# ============================ CHAPTER 2: LV ============================
q("c2_hull", title="2.1 · Тлеющий Пукан", subtitle="Корпус LV", icon="lv_smoldering_pukan",
  shape="hexagon", size=1.6, x=-2, y=0,
  desc=["&bСобери корпус LV из Честной Стали.",
        "&7Окружи одинарный кабель восемью плитами. Сборщик из тех же материалов выдаёт сразу два корпуса.",
        "&o«Он уже тлеет. Как и ты.»"],
  tasks=[t_item("lv_smoldering_pukan")], rewards=[r_item("honest_steel_single_cable", 2)], deps_keys=["c1_steel"])

q("c2_dodik1", title="2.2 · Плата Додика I", subtitle="Первые капли тильта", icon="dodik_circuit_1",
  shape="hexagon", size=1.6, x=2, y=0,
  desc=["&bИзготовь первую плату в химическом реакторе.",
        "&7Начни с центрифуги LV без схемы. За 10 секунд она выжмет 100 мБ Пота из 2 кусков гнилой плоти. На первую плату уйдут 4 куска за два цикла.",
        "&7Подай 200 мБ Пота в химический реактор, добавь 2 плиты Честной Стали и выставь программу 1.",
        "&7Первую плату используй для сборки Фильтра Нормиса. Он выжимает 100 мБ Пота из одного куска плоти и даёт Нормис-пыль в придачу."],
  tasks=[t_item("dodik_circuit_1")], rewards=[r_item("gtceu:basic_electronic_circuit")], deps_keys=["c1_steel"])

q("c2_filter", title="2.3 · Фильтр Нормиса", subtitle="Производство Пота", icon="lv_normis_filtration_machine",
  shape="gear", size=1.5, x=0, y=2.5,
  desc=["&bСобери Фильтр Нормиса LV.",
        "&7На верстаке положи плату над корпусом, Нормис-пыль под ним, по бокам по кабелю Честной Стали.",
        "&7Для сборщика возьми корпус LV, Плату Додика I, 2 Нормис-пыли и 1 кабель Честной Стали."],
  tasks=[t_item("lv_normis_filtration_machine")], rewards=[r_item("minecraft:bucket")], deps_keys=["c2_hull", "c2_dodik1"])

q("c1_sweat", title="2.4 · Пот пошёл", subtitle="Первое полное ведро", icon="sweat_bucket",
  shape="circle", size=1.0, x=0, y=5,
  desc=["&bСобери 1 000 мБ Пота.",
        "&7В Фильтре Нормиса ведро воды даёт 200 мБ Пота. Пяти циклов хватит на ведро Пота.",
        "&7Можно переработать гнилую плоть. За штуку получишь 100 мБ Пота и Нормис-пыль.",
        "&o«Артур уверяет, что играл в расслабленном режиме.»"],
  tasks=[t_item("sweat_bucket")], deps_keys=["c2_filter"])

q("c2_cnc", title="2.5 · ЧПУ-станок", subtitle="Ручная работа Артура", icon="lv_cnc_machine",
  shape="gear", size=1.5, x=-4, y=2.5,
  desc=["&bСобери ЧПУ-станок LV.",
        "&7Первый ЧПУ-резец сделай вручную. Положи на верстаке в один ряд напильник слева и пруток Честной Стали справа.",
        "&7На верстаке положи плату над корпусом, ЧПУ-резец под ним, по бокам по кабелю Честной Стали.",
        "&7В сборщике соедини корпус LV, Плату Додика I, 2 ЧПУ-резца и 1 кабель Честной Стали. Сам станок на программе 1 даст два резца из одного прутка."],
  tasks=[t_item("lv_cnc_machine")], rewards=[r_item("honest_steel_rod", 2)], deps_keys=["c2_hull", "c2_dodik1"])

q("c2_bit", title="2.6 · Резак ЧПУ", subtitle="Два резца и одна плита", icon="cnc_cutter",
  shape="circle", size=1.2, x=-4, y=5,
  desc=["&bСделай Резак ЧПУ для Правильной Вещи.",
        "&7Программа 1 на ЧПУ превращает пруток Честной Стали в 2 ЧПУ-резца.",
        "&7Переключись на программу 2 и добавь к обоим резцам плиту Честной Стали."],
  tasks=[t_item("cnc_cutter")], deps_keys=["c2_cnc"])

q("c2_distill", title="2.7 · Пот-Дистиллятор LV", subtitle="Побочная ветка", icon="lv_pot_distillery",
  shape="gear", size=1.5, x=4, y=2.5,
  desc=["&bСобери Пот-Дистиллятор LV для переработки дыма.",
        "&7В сборщике соедини корпус LV, раму Скуфита, Плату Додика I и кабель Честной Стали.",
        "&7Из 1 000 мБ Дыма от Пыхчения получишь 500 мБ угарного газа. Для перегонки Жижняка дальше соберём версию MV."],
  tasks=[t_item("lv_pot_distillery")], rewards=[r_item("gtceu:lv_electric_pump")], deps_keys=["c2_hull", "c2_dodik1"])

q("c2_jizhnyak", title="2.8 · Жижняк", subtitle="Сырьё для перегонки", icon="jizhnyak_bucket",
  shape="square", size=1.2, x=0, y=7.5,
  desc=["&bНабери 1 000 мБ Жижняка.",
        "&7Центрифуга на программе 5 даёт 250 мБ Дыма от Пыхчения из одной Нормис-пыли. Проведи четыре цикла.",
        "&7В миксере смешай 1 Нормис-пыль, 1 000 мБ Пота и 1 000 мБ дыма. Получишь 2 000 мБ Жижняка."],
  tasks=[t_item("jizhnyak_bucket")], rewards=[r_item("normie_dust_dust", 2, bonus=2)], deps_keys=["c1_sweat"])

# ============================ CHAPTER 3: MV ============================
q("c3_pokhuit", title="3.1 · Первый Похуит", subtitle="Сначала в шахту", icon="pokhuit_ingot",
  shape="square", size=1.2, x=-2, y=0,
  desc=["&bПолучи 4 слитка Похуита из руды.",
        "&7Ищи жилы в глубинном сланце от Y=−16 до Y=24. Похуит также встречается в жилах Скуфита.",
        "&7Подготовь плиты для Людской Платы. Позже Скуфизатор позволит получать Похуит из Скуфита."],
  tasks=[t_item("pokhuit_ingot", 4)], rewards=[r_item("pokhuit_plate", 2)], deps_keys=["c2_dodik1"])

q("c3_dodik2", title="3.2 · Людская Плата", subtitle="Электроника MV", icon="dodik_circuit_2",
  shape="hexagon", size=1.6, x=-2, y=2.5,
  desc=["&bСобери Людскую Плату в химическом реакторе.",
        "&7В отдельном слоте схемы химреактора MV выставь программу 2. В два предметных слота положи 2 Платы Додика I и 2 плиты Похуита.",
        "&o«Теперь с тобой хотя бы станок заговорит по-человечески.»"],
  tasks=[t_item("dodik_circuit_2")], rewards=[r_item("gtceu:advanced_integrated_circuit")], deps_keys=["c3_pokhuit"])

q("c3_distill", title="3.3 · Пот-Дистиллятор MV", subtitle="Перегонка Жижняка", icon="mv_pot_distillery",
  shape="gear", size=1.5, x=0, y=5,
  desc=["&bСобери Пот-Дистиллятор MV.",
        "&7Для корпуса MV отправь в сборщик 8 плит Похуита и одинарный кабель Похуита.",
        "&7Добавь к корпусу раму Скуфита, Людскую Плату и ещё один кабель Похуита."],
  tasks=[t_item("mv_pot_distillery")], deps_keys=["c3_dodik2", "c2_jizhnyak"])

q("c2_matter", title="3.4 · Правильная Материя", subtitle="Кристаллы и пыль", icon="correct_matter_gem",
  shape="circle", size=1.2, x=0, y=7.5,
  desc=["&bВырасти 2 кристалла Правильной Материи.",
        "&7В Пот-Дистилляторе 1 000 мБ Жижняка дают 1 пыль Правильной Материи и 500 мБ дыма при 48 EU/t.",
        "&7На кристалл в автоклаве уйдут 1 пыль и 250 мБ воды при 60 EU/t. Отложи ещё пыль для Вайба."],
  tasks=[t_item("correct_matter_gem", 2)], rewards=[r_item("correct_matter_dust", 2)], deps_keys=["c3_distill"])

q("c3_stab", title="3.5 · Стабилизатор Вайба", subtitle="Стабильность по расписанию", icon="mv_vibe_stabilizer",
  shape="gear", size=1.5, x=0, y=10,
  desc=["&bСобери Стабилизатор Вайба MV.",
        "&7В сборщике MV соедини корпус MV, плиту Правильной Материи, раму Похуита, Людскую Плату и одинарный кабель Похуита.",
        "&7Сборка займёт 30 секунд при 120 EU/t. Всего понадобится 72 000 EU.",
        "&7Дай стабилизатору 1 пыль Правильной Материи и 1 000 мБ Пота. На выходе получишь 1 000 мБ Стабилизированного Вайба."],
  tasks=[t_item("mv_vibe_stabilizer")], deps_keys=["c2_matter"])

q("c3_isotope", title="3.6 · Уральский Изотоп", subtitle="Побочная ветка", icon="ural_isotope_dust",
  shape="circle", size=1.0, x=5, y=2.5,
  desc=["&bНакопи 4 порции пыли Уральского Изотопа.",
        "&7На программе 2 центрифуга извлечёт из 4 000 мБ Жижняка одну порцию изотопа и вернёт 500 мБ Пота.",
        "&7Изотоп пригодится для Антизумерного Ядра. Первую Правильную Вещь можно собрать без него."],
  tasks=[t_item("ural_isotope_dust", 4)], deps_keys=["c2_jizhnyak"])

q("c3_myposhko", title="3.7 · Скрипт Мыпошко", subtitle="Автоматизация по-артуровски", icon="myposhko_script",
  shape="circle", size=1.2, x=2, y=12.5,
  desc=["&bСобери Скрипт Мыпошко.",
        "&7В сборщик положи 2 Нормис-пыли, кристалл Правильной Материи и Людскую Плату. Подай 250 мБ Стабилизированного Вайба.",
        "&o«На моём компе работало.»"],
  tasks=[t_item("myposhko_script")], deps_keys=["c3_stab"])

q("c3_vesh", title="3.8 · Правильная Вещь", subtitle="Главная цель MV", icon="pravilnaya_vesh",
  shape="hexagon", size=1.8, x=-2, y=12.5,
  desc=["&bСобери первую Правильную Вещь.",
        "&7В сборщике соедини 2 кристалла Правильной Материи, 2 плиты Честной Стали, Резак ЧПУ и Людскую Плату. Добавь 250 мБ Стабилизированного Вайба.",
        "&7Для Скуфизатора понадобятся две такие Вещи. Забери запасной Резак ЧПУ в наградах для второй сборки.",
        "&o«Артур, не трогай. Хоть одна вещь на базе сделана правильно.»"],
  tasks=[t_item("pravilnaya_vesh")], rewards=[r_item("cnc_cutter")], deps_keys=["c3_stab", "c2_bit"])

q("c3_skufizator", title="3.9 · Скуфизатор", subtitle="Производство Похуита", icon="skufizator",
  shape="gear", size=1.5, x=0, y=15,
  desc=["&bСобери контроллер Скуфизатора.",
        "&7Подготовь 2 000 мБ Жижняка Потерь. В центрифуге MV на программе 3 проведи четыре цикла по 2 000 мБ Жижняка. За каждый цикл получишь 500 мБ потерь и 1 000 мБ Плотного Жижняка.",
        "&7В сборщике на программе 6 соедини Скрипт Мыпошко, 2 Правильные Вещи, 4 рамы Скуфита и весь Жижняк Потерь.",
        "&7Собранный мультиблок из 1 слитка Скуфита и 250 мБ Пота сделает 2 слитка Похуита."],
  tasks=[t_item("skufizator")], rewards=[r_item("skufit_ingot", 6, bonus=2)], deps_keys=["c3_vesh", "c3_myposhko"])

q("c4_cap", title="3.10 · Высоковольтный Конденсатор", subtitle="Заготовка для монитора", icon="capacitor",
  shape="circle", size=1.0, x=-5, y=0,
  desc=["&bСобери Высоковольтный Конденсатор.",
        "&7В сборщике MV на программе 4 соедини 2 плиты Честной Стали и пыль Похуита. Рецепт требует 128 EU/t.",
        "&7Для Разбитого Монитора понадобится Подгоревший Конденсатор. Отправь обычный в дуговую печь с 2 000 мБ Дыма от Пыхчения.",
        "&o«Артур, он и должен был так пахнуть?»"],
  tasks=[t_item("capacitor")], deps_keys=["c3_pokhuit"])

q("c5_dense", title="3.11 · Плотный Жижняк", subtitle="Два продукта за цикл", icon="dense_jizhnyak_bucket",
  shape="circle", size=1.0, x=5, y=5,
  desc=["&bНабери 1 000 мБ Плотного Жижняка.",
        "&7В центрифуге MV на программе 3 переработай 2 000 мБ Жижняка при 120 EU/t. Во второй выход пойдёт 500 мБ Жижняка Потерь.",
        "&7Сохраняй обе жидкости. Густая фракция нужна для Челябинского Провала, а из потерь можно получить Шлак Игнора."],
  tasks=[t_item("dense_jizhnyak_bucket")], deps_keys=["c2_jizhnyak"])

# ============================ CHAPTER 4: HV ============================
q("c4_dodik3", title="4.1 · Запиздош-мейнфрейм", subtitle="Электроника HV", icon="dodik_circuit_3",
  shape="hexagon", size=1.8, x=0, y=0,
  desc=["&bСобери плату третьего тира в химическом реакторе HV.",
        "&7Сгусти Пот в центрифуге на программе 1. Из 4 000 мБ Пота получится 1 000 мБ Сгущённого Пота.",
        "&7В химреакторе на программе 2 добавь к нему пыль Правильной Материи. Из Кристаллизованного Пота Додика изготовь 2 плиты.",
        "&7В отдельном слоте схемы химреактора HV выставь программу 3. Соедини обе плиты с двумя Людскими Платами при 512 EU/t.",
        "&7Мейнфрейм пригодится для Стабилизатора Вайба HV. В сборщике HV добавь к нему корпус HV, плиту Правильной Материи, раму Похуита и одинарный кабель Кристаллизованного Пота Додика. Сборка займёт 30 секунд при 480 EU/t."],
  tasks=[t_item("dodik_circuit_3")], deps_keys=["c3_vesh"])

q("c4_monitor", title="4.2 · Разбитый Монитор", subtitle="Гарантийный случай", icon="block_broken_monitor",
  shape="gear", size=1.5, x=-3, y=0,
  desc=["&bСобери Разбитый Монитор.",
        "&7Сожги конденсатор в дуговой печи с 2 000 мБ Дыма от Пыхчения.",
        "&7В сборщике HV на программе 7 добавь к нему 2 Нормис-пыли, плиту Честной Стали и кристалл Правильной Материи.",
        "&o«По словам Артура, трещина уже была.»"],
  tasks=[t_item("block_broken_monitor")], deps_keys=["c4_cap"])

q("c5_shale", title="4.3 · Челябинский Сланец", subtitle="Сырьё для Провала", icon="chelyabinsk_shale_dust",
  shape="circle", size=1.2, x=5, y=0,
  desc=["&bПолучи 4 порции пыли Челябинского Сланца.",
        "&7Ищи жилы в глубинном сланце от Y=−64 до Y=−20 и измельчи руду. Для контроллера и его бетона запасись 32 порциями пыли.",
        "&7В миксере HV смешай 4 пыли сланца, пыль Честной Стали и цельный стальной корпус. Получишь 2 блока Провального Бетона."],
  tasks=[t_item("chelyabinsk_shale_dust", 4)], deps_keys=["c4_dodik3"])

q("c4_proval", title="4.4 · Челябинский Провал", subtitle="Изотопы из сланца", icon="chelyabinsk_proval",
  shape="gear", size=1.6, x=5, y=2.5,
  desc=["&bСобери контроллер Челябинского Провала.",
        "&7Сборщику HV на программе 8 нужны 8 блоков Провального Бетона, 4 рамы Похуита, 2 Людские Платы, 16 пыли Челябинского Сланца и 2 000 мБ Плотного Жижняка.",
        "&7В готовом мультиблоке переработай 4 пыли сланца, 1 Нормис-пыль и 1 000 мБ Плотного Жижняка. Получишь 2 пыли Уральского Изотопа и с шансом 70% ещё и Шлак Игнора.",
        "&o«Артур назвал это карьерным ростом.»"],
  tasks=[t_item("chelyabinsk_proval")], rewards=[r_item("gtceu:stainless_steel_plate", 4)], deps_keys=["c5_shale", "c5_dense"])

q("c4_charred", title="4.5 · Обугленная Плата Разработчика", subtitle="Остатки дедлайна", icon="charred_developer_circuit",
  shape="circle", size=1.2, x=0, y=2.5,
  desc=["&bСобери Обугленную Плату Разработчика.",
        "&7Чтобы получить пыль Шлака Игнора, прогони 1 000 мБ Жижняка Потерь через центрифугу на программе 5.",
        "&7В сборщике HV на программе 5 соедини эту пыль, Людскую Плату и 100 мБ Стабилизированного Вайба.",
        "&7Сделай ещё несколько плат для ДЕМО, Разбора и Правильной Разрабской Схемы."],
  tasks=[t_item("charred_developer_circuit")], deps_keys=["c4_dodik3", "c5_dense"])

q("c4_demo", title="4.6 · Рабочее ДЕМО", subtitle="Продукт к релизу", icon="demo",
  shape="square", size=1.2, x=0, y=5,
  desc=["&bСобери Рабочее ДЕМО.",
        "&7В сборщике HV на программе 9 соедини Обугленную Плату Разработчика, Скрипт Мыпошко, 2 Нормис-пыли и 250 мБ Стабилизированного Вайба.",
        "&7Забери второй экземпляр в наградах. Один уйдёт на контроллер, другой на разбор.",
        "&o«У Артура на демке всё работало.»"],
  tasks=[t_item("demo")], rewards=[r_item("demo")], deps_keys=["c4_charred", "c3_myposhko"])

q("c4_razbor", title="4.7 · Разбор Геймплея", subtitle="Аналитический комплекс", icon="razbor_geympleya",
  shape="gear", size=1.5, x=0, y=7.5,
  desc=["&bСобери контроллер Разбора Геймплея.",
        "&7В дуговой печи из 2 одинарных кабелей Честной Стали и 500 мБ Дыма от Пыхчения получишь 2 Кабельных Обломка. Проведи два цикла.",
        "&7В сборщике HV на программе 12 соедини ДЕМО, Скрипт Мыпошко, 2 обугленные платы, 4 Кабельных Обломка и 2 000 мБ Дыма от Пыхчения."],
  tasks=[t_item("razbor_geympleya")], deps_keys=["c4_demo"])

q("c4_tears", title="4.8 · Технические Слёзы", subtitle="Результаты разбора", icon="technical_tears_dust",
  shape="hexagon", size=1.8, x=0, y=10,
  desc=["&bПолучи пыль Технических Слёз.",
        "&7Прогони второе ДЕМО через Разбор Геймплея. Из 1 000 мБ Технических Слёз центрифуга HV за два цикла выделит 2 порции пыли.",
        "&o«Артур попросил таймкоды. Ему прислали всю запись.»"],
  tasks=[t_item("technical_tears_dust")], rewards=[r_item("gtceu:hv_electric_pump")], deps_keys=["c4_razbor"])

q("c5_coolant", title="4.9 · Охладитель Отрицания", subtitle="Химия HV", icon="coolant_of_denial_bucket",
  shape="circle", size=1.2, x=3, y=10,
  desc=["&bНабери ведро Охладителя Отрицания.",
        "&7В химреакторе HV смешай 2 порции пыли Технических Слёз, пыль Похуита и 1 000 мБ воды при 480 EU/t.",
        "&o«Я абсолютно спокоен», — сказал Артур и заказал ещё ведро."],
  tasks=[t_item("coolant_of_denial_bucket")], deps_keys=["c4_tears"])

# ============================ CHAPTER 5: EV ============================
q("c5_sauna", title="5.1 · Ядро Егора", subtitle="Сердце сауны", icon="egor_core",
  shape="hexagon", size=1.6, x=-4, y=0,
  desc=["&bСобери Ядро Егора.",
        "&7На программе 8 сборщика EV соедини 2 кристалла Правильной Материи, 4 плиты Честной Стали и 1 000 мБ Стабилизированного Вайба при 1 920 EU/t."],
  tasks=[t_item("egor_core")], deps_keys=["c4_tears"])

q("e_singfrag", title="5.2 · Нормисная Сингулярность", subtitle="Для Сауны Егора", icon="normis_singularity",
  shape="hexagon", size=1.6, x=-1, y=0,
  desc=["&bСожми Нормисную Сингулярность. Для Сауны нужны две.",
        "&7Переработай 1 000 мБ Жижняка Потерь в центрифуге на программе 5, чтобы получить пыль Шлака Игнора.",
        "&7На одну сингулярность сборщику EV нужны программа 16, 16 Нормис-пыли и 4 пыли Шлака Игнора. Расход энергии составляет 1 920 EU/t."],
  tasks=[t_item("normis_singularity")], rewards=[r_item("slag_ignore_dust", 2)], deps_keys=["c5_dense"])

q("c5_egor", title="5.3 · Сауна Егора", subtitle="Сборка контроллера при 2 048 EU/t", icon="sauna_egora",
  shape="gear", size=1.8, x=-2.5, y=2.5,
  desc=["&bСобери контроллер Сауны Егора.",
        "&7В сборщике EV на программе 8 соедини Ядро Егора, 2 Нормисные Сингулярности, 4 рамы Похуита и 2 000 мБ Стабилизированного Вайба.",
        "&o«Артур зашёл остыть. Егор поддал пару.»"],
  tasks=[t_item("sauna_egora")], rewards=[r_item("gtceu:titanium_plate", 2, bonus=1)], deps_keys=["c5_sauna", "e_singfrag"])

q("e_micro", title="5.4 · Микрокапсула Правильной Материи", subtitle="Химия EV", icon="correct_matter_microcapsule",
  shape="circle", size=1.2, x=1.5, y=0,
  desc=["&bЗапечатай кристалл Правильной Материи в микрокапсуле.",
        "&7В химреакторе EV смешай 1 000 мБ Плотного Жижняка и 200 мБ Стабилизированного Вайба. Получишь 500 мБ Благородного Газа Падика.",
        "&7В том же реакторе соедини кристалл, ещё 500 мБ Плотного Жижняка и 250 мБ газа. Оба рецепта требуют 1 920 EU/t."],
  tasks=[t_item("correct_matter_microcapsule")], deps_keys=["c5_dense"])

q("e_anti", title="5.5 · Антизумерное Ядро", subtitle="Компонент Абсолютного Похуита", icon="antizoomer_core",
  shape="gear", size=1.5, x=4, y=0,
  desc=["&bСобери Антизумерное Ядро.",
        "&7В сборщике EV на программе 10 соедини 2 кристалла Правильной Материи, 2 плиты Честной Стали и 4 пыли Уральского Изотопа при 2 048 EU/t.",
        "&7Изотоп можно добыть в центрифуге MV или в Челябинском Провале. Оставь ещё 2 порции для IV."],
  tasks=[t_item("antizoomer_core")], deps_keys=["c3_isotope"])

q("e_schem", title="5.6 · Правильная Разрабская Схема", subtitle="Компонент Абсолютного Похуита", icon="correct_developer_schematic",
  shape="square", size=1.5, x=6.5, y=0,
  desc=["&bИзготовь Правильную Разрабскую Схему.",
        "&7В сборщике EV на программе 11 соедини Обугленную Плату Разработчика, кристалл Правильной Материи и 500 мБ Стабилизированного Вайба при 2 048 EU/t.",
        "&o«Впервые в истории проекта схема совпала с тем, что построил Артур.»"],
  tasks=[t_item("correct_developer_schematic")], deps_keys=["c4_charred"])

# ============================ CHAPTER 6: IV ============================
q("e_main", title="6.1 · Артурийский Мейнфрейм", subtitle="Вычислительная ветка IV", icon="arturian_mainframe",
  shape="hexagon", size=1.8, x=-3, y=0,
  desc=["&bСобери Артурийский Мейнфрейм.",
        "&7В сборщике IV на программе 14 соедини 8 плит Честной Стали, 4 кристалла Правильной Материи, Скрипт Мыпошко и 2 000 мБ Стабилизированного Вайба. Рецепт требует 8 192 EU/t.",
        "&o«Теперь Артур может принимать восемь тысяч неправильных решений за тик.»"],
  tasks=[t_item("arturian_mainframe")], deps_keys=["c3_myposhko"])

q("e_pohuit", title="6.2 · Абсолютный Похуит", subtitle="Переход к LuV", icon="absolute_pohuit",
  shape="hexagon", size=2.0, x=1.5, y=0,
  desc=["&bСобери Абсолютный Похуит.",
        "&7Возьми из EV Антизумерное Ядро и Правильную Разрабскую Схему. Добавь Правильную Вещь, 2 пыли Уральского Изотопа и 1 000 мБ Стабилизированного Вайба.",
        "&7В сборщике IV выставь программу 12 и обеспечь 8 192 EU/t.",
        "&o«Артур посмотрел на счёт за электричество. Материал работает.»"],
  tasks=[t_item("absolute_pohuit")], rewards=[r_item("gtceu:rhodium_dust", 1, bonus=1)], deps_keys=["e_anti", "e_schem"])

# ============================ CHAPTER 7: LuV ============================
q("luv_collider", title="7.1 · Усиленный Похуитовый Корпус", subtitle="Запас корпусов для LuV", icon="casing_pohuit_reinforced",
  shape="hexagon", size=2.0, x=0, y=0,
  desc=["&bПолучи один Усиленный Похуитовый Корпус.",
        "&7Рецепт доступен уже в сборщике HV при 512 EU/t. Из 6 плит Похуита, 1 рамы Похуита и Людской Платы получишь сразу 2 корпуса.",
        "&6Дальше по ветке требуются две пыли, для которых в этой версии пока нет способа получения в выживании."],
  tasks=[t_item("casing_pohuit_reinforced", 1)], deps_keys=["e_pohuit"])

q("luv_neutron", title="7.2 · Меметический Нейтрон", subtitle="В разработке", icon="memetic_neutron_dust",
  shape="gear", size=1.5, x=-2.5, y=2.5,
  desc=["&bДля зачёта нужна 1 порция пыли Меметического Нейтрона.",
        "&6Материал зарегистрирован, но рецепта его получения из доступных ресурсов пока нет. Меметический Коллайдер ещё не добавлен.",
        "&o«Артур, в какой ветке у тебя коллайдер?»"],
  tasks=[t_item("memetic_neutron_dust", 1)], deps_keys=["luv_collider"])

q("luv_defective", title="7.3 · Дефектный Смысл", subtitle="В разработке", icon="defective_meaning_dust",
  shape="gear", size=1.5, x=2.5, y=2.5,
  desc=["&bДля зачёта нужна 1 порция пыли Дефектного Смысла.",
        "&6Источника этой пыли в выживании пока нет. В центрифуге HV доступна только переработка.",
        "&7Из 2 порций пыли Дефектного Смысла получаются 1 Нормис-пыль и 1 пыль Шлака Игнора."],
  tasks=[t_item("defective_meaning_dust", 1)], deps_keys=["luv_collider"])

q("luv_stabilizer", title="7.4 · Запас Абсолютного Похуита", subtitle="Временная цель LuV", icon="absolute_pohuit",
  shape="hexagon", size=1.8, x=0, y=5.5,
  desc=["&bПосле двух предыдущих заданий покажи 1 Абсолютный Похуит из главы IV.",
        "&7Сборщик IV на программе 12 принимает Правильную Вещь, 2 пыли Уральского Изотопа, Антизумерное Ядро, Правильную Разрабскую Схему и 1 000 мБ Стабилизированного Вайба.",
        "&6Стабилизатор Смысла ещё в разработке. Книга проверяет только наличие Похуита."],
  tasks=[t_item("absolute_pohuit", 1)], deps_keys=["luv_neutron", "luv_defective"])

# ============================ CHAPTER 8: ZPM ============================
q("zpm_vtykatel", title="8.1 · Сингулярность Вайба", subtitle="Шестнадцать вёдер Вайба", icon="vibe_singularity",
  shape="hexagon", size=2.0, x=0, y=0,
  desc=["&bПолучи 1 Сингулярность Вайба.",
        "&7Положи в автоклав ZPM 2 кристалла Правильной Материи и подай 16 000 мБ Стабилизированного Вайба. Через 40 секунд забери сингулярность.",
        "&o«Артур, куда делся весь вайб с базы?»"],
  tasks=[t_item("vibe_singularity", 1)], deps_keys=["luv_stabilizer"])

q("zpm_singularity", title="8.2 · Запас для Ядра Порядка", subtitle="Повторная проверка", icon="vibe_singularity",
  shape="gear", size=1.5, x=-2.5, y=2.5,
  desc=["&bОставь 1 Сингулярность Вайба в инвентаре для зачёта.",
        "&7Подойдёт та же сингулярность, что в задании 8.1. Она понадобится в сборщике для Ядра Заводского Порядка.",
        "&o«Артур, погоди. Дай ещё раз посмотреть.»"],
  tasks=[t_item("vibe_singularity", 1)], deps_keys=["zpm_vtykatel"])

q("zpm_core", title="8.3 · Ядро Заводского Порядка", subtitle="Сборка ZPM", icon="factory_order_core",
  shape="hexagon", size=1.8, x=0, y=5.5,
  desc=["&bСобери Ядро Заводского Порядка.",
        "&7В сборщике ZPM соедини 1 Сингулярность Вайба, 4 кристалла Правильной Материи, 8 плит Честной Стали и 1 Запиздош-мейнфрейм из главы HV.",
        "&6Для этого рецепта нужна сингулярность из задания 8.1."],
  tasks=[t_item("factory_order_core", 1)], rewards=[r_item("gtceu:naquadah_alloy_plate", 2)], deps_keys=["zpm_singularity"])

# ============================ CHAPTER 9: UV ============================
q("uv_concrete", title="9.1 · Провальный Бетон", subtitle="Стройматериалы для UV", icon="casing_proval_concrete",
  shape="hexagon", size=2.0, x=0, y=0,
  desc=["&bПолучи 1 блок Провального Бетона. Подойдёт запас из главы HV.",
        "&7В миксере HV смешай 4 пыли Челябинского Сланца, 1 пыль Честной Стали и 1 цельный стальной корпус. За цикл при 512 EU/t получишь 2 блока."],
  tasks=[t_item("casing_proval_concrete", 1)], deps_keys=["zpm_core"])

q("uv_frame", title="9.2 · Материал для каркаса", subtitle="Временная цель UV", icon="casing_proval_concrete",
  shape="hexagon", size=1.8, x=0, y=4.5,
  desc=["&bДля зачёта оставь в инвентаре 1 блок Провального Бетона из задания 9.1.",
        "&7Финальная Фабрика ещё в разработке. Книга проверяет наличие блока. Строить каркас и тратить Правильную Вещь для этого задания не нужно.",
        "&o«Артур уже сдал объект. На участке пока один блок.»"],
  tasks=[t_item("casing_proval_concrete", 1)], deps_keys=["uv_concrete"])

# ============================ CHAPTER 10: UHV ============================
q("uhv_gate", title="10.1 · Мейнфрейм для Врат", subtitle="Временная цель UHV", icon="arturian_mainframe",
  shape="hexagon", size=2.0, x=0, y=0,
  desc=["&bПокажи 1 Артурийский Мейнфрейм из задания 6.1.",
        "&7В сборщике IV на программе 14 соедини 8 плит Честной Стали, 4 кристалла Правильной Материи, Скрипт Мыпошко и 2 000 мБ Стабилизированного Вайба.",
        "&6Врата Деревенского Покоя ещё в разработке. Для зачёта достаточно мейнфрейма."],
  tasks=[t_item("arturian_mainframe", 1)], deps_keys=["uv_frame"])

q("uhv_final", title="10.2 · Деревенский Покой", subtitle="Временный финал книги", icon="normis_singularity",
  shape="hexagon", size=2.5, x=0, y=5.0,
  desc=["&bПолучи 1 Нормисную Сингулярность по рецепту из задания 5.2.",
        "&7Для одной штуки в сборщике EV выставь программу 16 и загрузи 16 Нормис-пыли и 4 пыли Шлака Игнора.",
        "&7За сингулярность полагается торт. Переход в Деревенский Покой пока не реализован.",
        "&o«Артур, выключай завод. Ставь чайник.»"],
  tasks=[t_item("normis_singularity", 1)], rewards=[r_item("minecraft:cake")], deps_keys=["uhv_gate"])

# Keep historical keys when moving quests: quest, task and reward IDs depend on them.
TopologicalSorter({k: v.get("deps_keys", []) for k, v in Q.items()}).prepare()

# Resolve deps_keys
for key, quest in Q.items():
    dk = quest.pop("deps_keys", None)
    if dk:
        quest["deps"] = [Q[k]["id"] for k in dk]

# CHAPTERS definition
CHAPTERS = [
    ("steam",   "Steam - Грязный двор",            "skufit_ingot",
     ["c1_skufit", "c1_normie", "c1_skufit_ingot", "c1_steel"], None),
    ("lv",      "&7LV&r - ЧПУ-станкчанин",             "dodik_circuit_1",
     ["c2_hull", "c2_dodik1", "c2_filter", "c1_sweat", "c2_cnc", "c2_bit", "c2_distill", "c2_jizhnyak"],
     [("link_c1_steel", Q["c1_steel"]["id"], 0.0, -2.5, "hexagon", 1.5)]),
    ("mv",      "&bMV&r - Разрабская неоднозначность",  "dodik_circuit_2",
     ["c3_pokhuit", "c3_dodik2", "c3_distill", "c2_matter", "c3_stab", "c3_isotope", "c3_myposhko", "c3_vesh", "c3_skufizator",
      "c4_cap", "c5_dense"],
     [("link_c2_dodik1", Q["c2_dodik1"]["id"], -2, -2.5, "hexagon", 1.5),
      ("link_c2_jizhnyak", Q["c2_jizhnyak"]["id"], 2, 2.5, "square", 1.2),
      ("link_c2_bit", Q["c2_bit"]["id"], -4, 10, "circle", 1.2)]),
    ("hv",      "&6HV&r - Челябинский Провал",          "dodik_circuit_3",
     ["c4_dodik3", "c4_monitor", "c5_shale", "c4_proval", "c4_charred", "c4_demo", "c4_razbor", "c4_tears", "c5_coolant"],
     [("link_c3_vesh", Q["c3_vesh"]["id"], 0, -2.5, "hexagon", 1.5),
      ("link_c4_cap", Q["c4_cap"]["id"], -3, -2.5, "circle", 1.0),
      ("link_c5_dense_hv", Q["c5_dense"]["id"], 2.5, 2.5, "circle", 1.2),
      ("link_c3_myposhko", Q["c3_myposhko"]["id"], -3, 5, "circle", 1.2)]),
    # Preserve the installed filenames and their deterministic chapter IDs.
    ("sauna",   "&5EV&r - Сауна Егора",                "egor_core",
     ["c5_sauna", "e_singfrag", "c5_egor", "e_micro", "e_anti", "e_schem"],
     [("link_c4_tears", Q["c4_tears"]["id"], -4, -2.5, "hexagon", 1.5),
      ("link_c5_dense_ev", Q["c5_dense"]["id"], 0, -2.5, "circle", 1.2),
      ("link_c3_isotope", Q["c3_isotope"]["id"], 4, -2.5, "circle", 1.0),
      ("link_c4_charred", Q["c4_charred"]["id"], 6.5, -2.5, "circle", 1.2)]),
    ("endgame", "&9IV&r - Абсолютный Похуизм",         "absolute_pohuit",
     ["e_main", "e_pohuit"],
     [("link_c3_myposhko_iv", Q["c3_myposhko"]["id"], -3, -2.5, "circle", 1.2),
      ("link_e_anti", Q["e_anti"]["id"], 0, -2.5, "gear", 1.5),
      ("link_e_schem", Q["e_schem"]["id"], 3, -2.5, "square", 1.5)]),
    ("luv",     "&dLuV&r - Распадение Смысла",         "casing_pohuit_reinforced",
     ["luv_collider", "luv_neutron", "luv_defective", "luv_stabilizer"],
     [("link_e_singfrag", Q["e_pohuit"]["id"], 0.0, -2.5, "hexagon", 1.5)]),
    ("zpm",     "&cZPM&r - Сингулярный Порядок",       "vibe_singularity",
     ["zpm_vtykatel", "zpm_singularity", "zpm_core"],
     [("link_luv_stabilizer", Q["luv_stabilizer"]["id"], 0.0, -2.5, "hexagon", 1.5)]),
    ("uv",      "&3UV&r - Обращение Энтропии",          "casing_proval_concrete",
     ["uv_concrete", "uv_frame"],
     [("link_zpm_core", Q["zpm_core"]["id"], 0.0, -2.5, "hexagon", 1.5)]),
    ("uhv",     "&4UHV&r - Деревенский Покой",        "normis_singularity",
     ["uhv_gate", "uhv_final"],
     [("link_uv_frame", Q["uv_frame"]["id"], 0.0, -2.5, "hexagon", 1.5)]),
]

# CHAPTERS follows voltage order. A quest must never require a later tier.
listed = [key for _, _, _, keys, _ in CHAPTERS for key in keys]
if sorted(listed) != sorted(Q):
    raise ValueError("Missing or repeated chapter quest")
earlier = set()
for fn, _, _, keys, links in CHAPTERS:
    local = {Q[k]["id"] for k in keys}
    required = {dep for k in keys for dep in Q[k].get("deps", [])} - local
    if not required <= earlier:
        raise ValueError(f"{fn} requires quests from later tiers: {required - earlier}")
    if required != {link[1] for link in links or []}:
        raise ValueError(f"Check quest links in {fn}")
    earlier.update(local)

# Write SNBT files
os.makedirs(CDIR, exist_ok=True)

# Write data.snbt
with open(os.path.join(QDIR, "data.snbt"), "w", encoding="utf-8") as f:
    f.write("""{
	default_autoclaim_rewards: "disabled"
	default_consume_items: false
	default_quest_disable_jei: false
	default_quest_shape: "circle"
	default_reward_team: false
	detection_delay: 20
	disable_gui: false
	drop_book_on_death: false
	drop_loot_crates: false
	emergency_items_cooldown: 300
	grid_scale: 0.5d
	hide_excluded_quests: false
	lock_message: ""
	loot_crate_no_drop: { boss: 0, monster: 600, passive: 4000 }
	pause_game: false
	progression_mode: "flexible"
	show_lock_icons: true
	title: "ArthurTech: Правильные Вещи"
	version: 13
}
""")

# Write chapter_groups.snbt
with open(os.path.join(QDIR, "chapter_groups.snbt"), "w", encoding="utf-8") as f:
    f.write(f"""{{
	chapter_groups: [
		{{ id: "{GROUP_ID}", title: {s_str(GROUP_TITLE)} }}
	]
}}
""")

# FTB orders chapters within each group independently.
for order, (fn, title, icon, keys, links) in enumerate(CHAPTERS):
    text = emit_chapter(fn, title, icon, order, keys, links)
    with open(os.path.join(CDIR, fn + ".snbt"), "w", encoding="utf-8") as f:
        f.write(text + "\n")

print("Generated:", os.path.abspath(QDIR))
print("Chapters:", ", ".join(c[0] for c in CHAPTERS))
print("Quests total:", len(Q))
