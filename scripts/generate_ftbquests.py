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

import os, sys, hashlib
from graphlib import TopologicalSorter

if __name__ == "__main__":
    sys.stdout.reconfigure(encoding="utf-8")

OUT = os.path.join(os.path.dirname(__file__), "..", "quests")
QDIR = os.path.join(OUT, "config", "ftbquests", "quests")
CDIR = os.path.join(QDIR, "chapters")
MID = "skufaddon"
NODE_SPACING = 0.9  # Scale the layout around (0, 0) without shrinking the icons.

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
def t_item(item_id, count=1, *, previous_task=None):
    return {"k": "item", "item": item_id, "count": count, "previous_task": previous_task}
def t_tag(tag, count=1):      return {"k": "tag",  "tag": tag,   "count": count}
def t_fluid(fluid_id, mb=1000): return {"k": "fluid", "fluid": fluid_id, "amount": mb}
def t_check():                return {"k": "check"}
def r_item(item_id, count=1, bonus=0):
    return {"item": item_id, "count": count, "bonus": bonus}

def task_id(t, quest_key, idx):
    # Keep progress when an existing task moves into a quest of its own.
    source, slot = t.get("previous_task") or (quest_key, idx)
    return det_id(f"task:{source}:{slot}")

def emit_task(t, quest_key, idx):
    tid = task_id(t, quest_key, idx)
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
    x = round(q["x"] * NODE_SPACING, 2)
    y = round(q["y"] * NODE_SPACING, 2)
    o += [f'\t\tx: {x}d', f'\t\ty: {y}d', f'\t\tshape: "{shape}"', f'\t\tsize: {size:.1f}d']
    if q.get("desc"):
        o.append(f'\t\tdescription: {s_desc(q["desc"])}')
    if q.get("deps"):
        o.append('\t\tdependencies: [%s]' % ", ".join(f'"{d}"' for d in q["deps"]))
    if q.get("any_dependency"):
        o.append("\t\tmin_required_dependencies: 1")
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

def emit_chapter(filename, title, icon, order, quests):
    cid = det_id(f"chapter:{filename}")
    b = ["{", "\tdefault_hide_dependency_lines: false", '\tdefault_quest_shape: ""',
         f'\tfilename: "{filename}"', f'\tgroup: "{GROUP_ID}"',
         '\ticon: "%s"' % _full(icon), f'\tid: "{cid}"', "\timages: [ ]",
         f'\torder_index: {order}', f'\ttitle: {s_str(title)}']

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
        "&7Если не знаешь, куда идёт предмет, наведи на него курсор и нажми &eU&7. Клавиша &eR&7 покажет, как его получить.",
        "&o«Артур уже нашёл жилу. Координаты забыл.»"],
  tasks=[t_item("raw_skufit", 8)], rewards=[r_item("minecraft:torch", 6, bonus=2)])

q("c1_normie", title="1.2 · Прах Нормиса", subtitle="Переработка органики", icon="normie_dust_dust",
  shape="circle", size=1.0, x=-2, y=2.5,
  desc=["&bСобери 4 порции Праха Нормиса.",
        "&7Подойдёт паровой дробитель GregTech. Загрузи 8 кусков гнилой плоти по два за цикл. Оставь выход пара свободным.",
        "&7Сохрани ещё четыре куска для первой платы на LV.",
        "&o«Вот и первая польза от ночной смены.»"],
  tasks=[t_item("normie_dust_dust", 4)], rewards=[r_item("minecraft:rotten_flesh", 4, bonus=2)], deps_keys=["c1_skufit"])

q("c1_skufit_ingot", title="1.3 · Слитки Скуфита", subtitle="Основа сплавов", icon="skufit_ingot",
  shape="square", size=1.2, x=2, y=2.5,
  desc=["&bВыплавь 2 слитка Скуфита.",
        "&7Первую руду отправь в обычную печь. Из куска сырого Скуфита получится один слиток. Остальную руду выгоднее дробить и промывать по цепочке GregTech."],
  tasks=[t_item("skufit_ingot", 2)], rewards=[r_item("minecraft:coal", 3)], deps_keys=["c1_skufit"])

q("c1_steel", title="1.4 · Честная Сталь", subtitle="Переход к LV", icon="honest_steel_ingot",
  shape="hexagon", size=1.8, x=0, y=5,
  desc=["&bПолучи 4 слитка Честной Стали.",
        "&7Сплавная печь за цикл превращает 1 слиток Скуфита и 2 порции Праха Нормиса в 2 слитка Честной Стали.",
        "&7Подойдёт паровая сплавная печь. Пластины понадобятся для первой платы и корпусов. Проволоку оставь для кабелей LV.",
        "&o«Дальше сталь пойдёт на плиты, кабели и нервы.»"],
  tasks=[t_item("honest_steel_ingot", 4)], rewards=[r_item("honest_steel_plate", 2)], deps_keys=["c1_normie", "c1_skufit_ingot"])

# ============================ CHAPTER 2: LV ============================
q("c2_hull", title="2.1 · Тлеющий Пукан LV", subtitle="Корпус LV", icon="lv_smoldering_pukan",
  shape="hexagon", size=1.6, x=-3, y=0,
  desc=["&bСобери Тлеющий Пукан LV.",
        "&7Согни 8 плит Честной Стали. Ещё один слиток протяни в проволочном станке на программе &e1&7. Соедини одинарный провод с резиновой пластиной.",
        "&7На верстаке окружи кабель плитами. Сборщик выдаёт сразу два корпуса за те же материалы.",
        "&o«Он уже тлеет. Как и ты.»"],
  tasks=[t_item("lv_smoldering_pukan")], rewards=[r_item("honest_steel_single_cable", 2)], deps_keys=["c1_steel"])

q("c2_dodik1", title="2.2 · Плата Додика I", subtitle="Первые капли тильта", icon="dodik_circuit_1",
  shape="hexagon", size=1.6, x=3, y=0,
  desc=["&bСделай Плату Додика I в обычном сборщике LV.",
        "&7Пока фильтра нет, прогони 4 куска гнилой плоти через центрифугу по два за цикл. Получишь &a200 мБ Пота&7.",
        "&7Добавь плиту Честной Стали, 2 одинарных медных провода без изоляции и 2 резистора. Программа не нужна.",
        "&o«Я не потел. Я паял.»"],
  tasks=[t_item("dodik_circuit_1")], rewards=[r_item("honest_steel_single_cable")], deps_keys=["c1_steel"])

q("c2_filter", title="2.3 · Нормис Фильтратор LV", subtitle="Производство Пота", icon="lv_normis_filtration_machine",
  shape="gear", size=1.5, x=0, y=5.75,
  desc=["&bСобери Нормис Фильтратор LV.",
        "&7На верстаке поставь Тлеющий Пукан LV между двумя одинарными кабелями Честной Стали. Сверху положи Плату Додика I между двумя листами бумаги. Под корпусом поставь электропомпу LV, справа от неё Прах Нормиса.",
        "&7В сборщике LV хватит одного кабеля. Остальные детали те же. Это правило работает для всех четырёх станков LV.",
        "&o«Артур, ты зачем прах в фильтр засыпал?» — «А как он поймёт, что ловить?»",
        "&7Станки с УТ при работе тратят всё больше энергии. Если линия встала, сначала проверь питание и свободное место в выходах."],
  tasks=[t_item("lv_normis_filtration_machine")], rewards=[r_item("minecraft:bucket")], deps_keys=["c2_hull", "c2_dodik1"])

q("c1_sweat", title="2.4 · Пот пошёл", subtitle="Первое полное ведро", icon="sweat_bucket",
  shape="circle", size=1.0, x=3, y=5.75,
  desc=["&bСобери 1 000 мБ Пота.",
        "&7В Фильтре Нормиса ведро воды даёт 200 мБ Пота. Пяти циклов хватит на ведро Пота.",
        "&7Можно переработать гнилую плоть. За штуку получишь 100 мБ Пота и Прах Нормиса.",
        "&7Для партии плат прогони ведро Пота через центрифугу на программе &e1&7. Забери 250 мБ Концентрата Пота и выведи 750 мБ воды.",
        "&7В &3сборщике микросхем LV&7 соедини Концентрат, 2 плиты Честной Стали, 4 шт. медной проволоки и 4 резистора. Получишь &a4 Платы Додика I&7.",
        "&o«Артур уверяет, что играл в расслабленном режиме.»"],
  tasks=[t_item("sweat_bucket")], deps_keys=["c2_filter"])

q("smoke", title="2.5 · Дым от Пыхчения", subtitle="Второй вход миксера", icon="puff_smoke_bucket",
  shape="circle", size=1.2, x=6, y=3,
  desc=["&bНабери 1 000 мБ Дыма от Пыхчения.",
        "&7В центрифуге на программе &e5&7 одна порция Праха Нормиса даёт 250 мБ дыма. Для ведра нужны четыре цикла.",
        "&7Дым понадобится в миксере, а позже и в дуговой печи."],
  tasks=[t_item("puff_smoke_bucket")], rewards=[r_item("normie_dust_dust", 2)], deps_keys=["c1_normie"])

q("c2_jizhnyak", title="2.6 · Жижняк", subtitle="Сырьё для перегонки", icon="jizhnyak_bucket",
  shape="square", size=1.2, x=6, y=5.75,
  desc=["&bЗабери ведро Жижняка из миксера LV.",
        "&7Смешай одну порцию Праха Нормиса с 1 000 мБ Пота и 1 000 мБ Дыма от Пыхчения. Получится &a2 000 мБ Жижняка&7.",
        "&7На MV отложи 250 мБ на Людскую Плату, 500 мБ на сборку Потогонного Аппарата и 1 000 мБ на первую перегонку. Останется 250 мБ на вторую плату."],
  tasks=[t_item("jizhnyak_bucket")], rewards=[r_item("skufit_rod", 4)], deps_keys=["c1_sweat", "smoke"])

q("c2_cnc", title="2.7 · ЧПУ-станок LV", subtitle="Ручная работа Артура", icon="lv_cnc_machine",
  shape="gear", size=1.5, x=0, y=1.25,
  desc=["&bСобери ЧПУ-станок LV.",
        "&7Первый ЧПУ-резец сделай вручную. Положи на верстаке в один ряд напильник слева и пруток Честной Стали справа.",
        "&7На верстаке поставь Тлеющий Пукан LV между двумя одинарными кабелями Честной Стали. Над корпусом поставь электромотор LV, справа от мотора Плату Додика I. Внизу положи ЧПУ-резец между двумя прутками Честной Стали.",
        "&7В сборщике LV сэкономишь один кабель. Подготовь три прутка с учётом ручного резца.",
        "&o«Люфт в пределах допуска. Допуск я сам выставил.»"],
  tasks=[t_item("lv_cnc_machine")], rewards=[r_item("honest_steel_rod", 2)], deps_keys=["c2_hull", "c2_dodik1"])

q("c2_bit", title="2.8 · Резак ЧПУ", subtitle="Два резца и одна плита", icon="cnc_cutter",
  shape="circle", size=1.2, x=0, y=3.5,
  desc=["&bСделай Резак ЧПУ для Правильной Вещи.",
        "&7Программа 1 на ЧПУ превращает пруток Честной Стали в 2 ЧПУ-резца.",
        "&7Переключись на программу 2 и добавь к обоим резцам плиту Честной Стали."],
  tasks=[t_item("cnc_cutter")], rewards=[r_item("honest_steel_plate", 2)], deps_keys=["c2_cnc"])

q("c2_distill", title="2.9 · Потогонный Аппарат LV", subtitle="Побочная ветка", icon="lv_pot_distillery",
  shape="gear", size=1.5, x=0, y=-4,
  desc=["&bСобери Потогонный Аппарат LV.",
        "&7На верстаке поставь Тлеющий Пукан LV между двумя одинарными кабелями Честной Стали. Над корпусом положи Плату Додика I, справа от неё блок стекла. Внизу поставь раму Скуфита между двумя медными плитами.",
        "&7На раму нужны 4 прутка Скуфита и программа &e4&7 в сборщике. Там же можно собрать аппарат с одним кабелем.",
        "&7Из 1 000 мБ дыма получишь 500 мБ Газа Угара. Оставь дым для первого Жижняка. Для его перегонки понадобится MV."],
  tasks=[t_item("lv_pot_distillery")], rewards=[r_item("minecraft:bucket")], deps_keys=["c2_hull", "c2_dodik1"])

q("lv_stab", title="2.10 · Стабилизатор Вайба LV", subtitle="Дым за половину праха", icon="lv_vibe_stabilizer",
  shape="gear", size=1.2, x=0, y=-1.25,
  desc=["&7На верстаке поставь Тлеющий Пукан LV между двумя одинарными кабелями Честной Стали. Сверху поставь нотный блок между двумя порциями редстоуна. Под корпусом положи Плату Додика I, справа от неё раму Скуфита.",
        "&7В сборщике LV хватит одного кабеля. Из 500 мБ Пота и порции Праха станок выдаст 500 мБ дыма.",
        "&7Это запасной путь к Жижняку. Сам Вайб появится на MV.",
        "&o«Поставил ноту фа. Остальное Артур допел сам.»"],
  tasks=[t_item("lv_vibe_stabilizer")], deps_keys=["c2_hull", "c2_dodik1"])

q("ugar", title="2.11 · Газ Угара", subtitle="Побочная линия", icon="ugar_gas_bucket",
  shape="circle", size=1.2, x=6, y=-4,
  desc=["&bСобери 1 000 мБ Газа Угара.",
        "&7Перегони два ведра дыма в Потогонном Аппарате. Второй способ — отправь Останки Кабеля (3 шт.) в центрифугу. Получишь 500 мБ газа и 2 порции Праха.",
        "&7Сохрани газ для химреактора EV."],
  tasks=[t_item("ugar_gas_bucket")], deps_keys=["c2_distill", "smoke"])

q("c3_isotope", title="2.12 · Уральский Изотоп (MV)", subtitle="Побочная ветка", icon="ural_isotope_dust",
  shape="circle", size=1.0, x=9, y=5.75,
  desc=["&bНа MV накопи 4 порции пыли Уральского Изотопа.",
        "&7На программе 2 центрифуга MV при 120 EU/t извлечёт из 4 000 мБ Жижняка одну порцию изотопа и вернёт 500 мБ Пота.",
        "&7Изотоп пригодится для Антизумерного Ядра. На HV Челябинский Провал позволит получать его из сланца."],
  tasks=[t_item("ural_isotope_dust", 4)], deps_keys=["c2_jizhnyak"])

# ============================ CHAPTER 3: MV ============================
q("c3_pokhuit", title="3.1 · Первый Похуит", subtitle="Сначала в шахту", icon="pokhuit_ingot",
  shape="square", size=1.2, x=0, y=-6,
  desc=["&bВыплавь 4 слитка Похуита.",
        "&7Ищи руду от Y=−16 до Y=24 или в жилах Скуфита. Первые слитки пойдут на платы и кабели. Постоянный источник откроется после сборки Скуфизатора."],
  tasks=[t_item("pokhuit_ingot", 4)], rewards=[r_item("pokhuit_plate", 2)], deps_keys=["c2_dodik1"])

q("c3_dodik2", title="3.2 · Людская Плата", subtitle="Электроника MV", icon="dodik_circuit_2",
  shape="hexagon", size=1.6, x=3.5, y=0,
  desc=["&bИзготовь Людскую Плату в обычном сборщике MV.",
        "&7Соедини 2 Платы Додика I, плиту Похуита и 2 диода. Подай &a250 мБ Жижняка&7. Программа не нужна.",
        "&7Первую плату отложи на Потогонный Аппарат MV. После стабилизации Вайба сможешь выпускать платы парами.",
        "&o«Теперь с тобой хотя бы станок заговорит по-человечески.»"],
  tasks=[t_item("dodik_circuit_2")], rewards=[r_item("pokhuit_rod", 4)], deps_keys=["c3_pokhuit", "c2_dodik1", "c2_jizhnyak"])

q("mv_hull", title="3.3 · Тлеющий Пукан MV", subtitle="Новая обшивка", icon="mv_smoldering_pukan",
  shape="hexagon", size=1.2, x=-3.5, y=0,
  desc=["&7Отправь провод Похуита в сборщик с жидкой резиной. Для провода подойдёт проволочный станок на программе &e1&7.",
        "&7В сборщике MV соедини одинарный кабель с 8 плитами Похуита. Получишь один корпус. Второй кабель нужен самому станку."],
  tasks=[t_item("mv_smoldering_pukan")], rewards=[r_item("pokhuit_single_wire", 2)], deps_keys=["c3_pokhuit"])

q("c3_distill", title="3.4 · Потогонный Аппарат MV", subtitle="Перегонка Жижняка", icon="mv_pot_distillery",
  shape="gear", size=1.5, x=0, y=1.5,
  desc=["&7В сборщик MV положи Тлеющий Пукан MV, Людскую Плату и одинарный кабель Похуита. Добавь электропомпу MV, раму Скуфита и 4 медные плиты для змеевика. На пробный прогон уйдут 500 мБ Жижняка.",
        "&o«Полведра ушло на проверку герметичности. Артур, вытри стол.»",
        "&7Подай Жижняк из миксера LV. Для перегонки нужны 48 EU/t. Выводи и пыль, и дым, иначе следующий цикл остановится."],
  tasks=[t_item("mv_pot_distillery")], deps_keys=["c3_dodik2", "mv_hull", "c2_jizhnyak"])

q("c2_matter", title="3.5 · Правильная Материя", subtitle="Кристаллы и пыль", icon="correct_matter_gem",
  shape="circle", size=1.2, x=1.75, y=3.5,
  desc=["&bВырасти 2 кристалла Правильной Материи.",
        "&7В Потогонном Аппарате 1 000 мБ Жижняка дают 1 пыль Правильной Материи и 500 мБ дыма при 48 EU/t.",
        "&7На кристалл в автоклаве уйдут 1 пыль и 250 мБ воды при 60 EU/t. Отложи ещё пыль для Вайба.",
        "&7Для первой плиты разрежь кристалл на ЧПУ MV с программой &e3&7. Другой вариант — сжать кристаллы в блок и распилить его с водой."],
  tasks=[t_item("correct_matter_gem", 2)], rewards=[r_item("correct_matter_dust", 2)], deps_keys=["c3_distill"])

q("mv_cnc", title="3.6 · ЧПУ-станок MV", subtitle="Плиты по одной", icon="mv_cnc_machine",
  shape="gear", size=1.2, x=0, y=-1,
  desc=["&7В сборщик MV положи Тлеющий Пукан MV, Людскую Плату и одинарный кабель Похуита. Добавь электромотор MV, Резак ЧПУ из задания 2.8 и 2 прутка Похуита. Подай 250 мБ Пота.",
        "&7Программа &e3&7 режет один кристалл Правильной Материи или Окаменевшего Пота Додика в одну плиту. Первый кристалл оставь для Стабилизатора."],
  tasks=[t_item("mv_cnc_machine")], deps_keys=["mv_hull", "c3_dodik2", "c2_bit", "c1_sweat"])

q("mv_filter", title="3.7 · Нормис Фильтратор MV", subtitle="Больше Пота для линии", icon="mv_normis_filtration_machine",
  shape="gear", size=1.2, x=0, y=-3.5,
  desc=["&7В сборщик MV положи Тлеющий Пукан MV, Людскую Плату и одинарный кабель Похуита. Добавь электропомпу MV, 2 листа бумаги и 4 порции Праха Нормиса. Пропитай фильтр 250 мБ Пота.",
        "&7Ускоренная переработка плоти даёт оба ресурса для Жижняка. Подключи вывод предметов и отвод Пота."],
  tasks=[t_item("mv_normis_filtration_machine")], deps_keys=["mv_hull", "c3_dodik2", "c1_sweat"])

q("c4_cap", title="3.8 · Конденсатор Терпения", subtitle="Заготовка для матрицы", icon="capacitor",
  shape="circle", size=1.0, x=-6, y=0,
  desc=["&7В сборщике MV на программе &e4&7 соедини две плиты Честной Стали и пыль Похуита при 120 EU/t.",
        "&7Один конденсатор оставь целым для Стабилизатора MV. На экране HV каждые четыре матрицы требуют один подгоревший конденсатор. На весь экран уйдёт 17 штук.",
        "&o«Артур, он и должен был так пахнуть?»"],
  tasks=[t_item("capacitor")], deps_keys=["c3_pokhuit"])

q("c3_stab", title="3.9 · Стабилизатор Вайба MV", subtitle="Стабильность по расписанию", icon="mv_vibe_stabilizer",
  shape="gear", size=1.5, x=-0.5, y=4,
  desc=["&bСобери Стабилизатор Вайба MV.",
        "&7В сборщик MV положи Тлеющий Пукан MV, Людскую Плату и одинарный кабель Похуита. Добавь нотный блок, Конденсатор Терпения из задания 3.8 и плиту Правильной Материи. Подай 500 мБ Пота.",
        "&7Сборка займёт 30 секунд при 120 EU/t. Всего понадобится 72 000 EU.",
        "&7Закажи для первого цикла пыль Правильной Материи и 1 000 мБ Пота. Пыль можно забрать из награды."],
  tasks=[t_item("mv_vibe_stabilizer")], rewards=[r_item("correct_matter_dust", 1)], deps_keys=["mv_hull", "c3_dodik2", "c4_cap", "c2_matter", "c1_sweat"])

q("vibe", title="3.10 · Стабилизированный Вайб", subtitle="Первое ведро", icon="stabilized_vibe_bucket",
  shape="circle", size=1.2, x=3.5, y=7.5,
  desc=["&7В Стабилизаторе MV смешай пыль Правильной Материи с ведром Пота. Из первых 1 000 мБ отложи 250 на Скрипт и 500 на две Правильные Вещи.",
        "&7Оставшиеся 250 мБ подай в &3сборщик микросхем MV&7. Из 2 Плат Додика I, 2 плит Похуита и 2 диодов получишь &a2 Людские Платы&7.",
        "&7Для быстрой партии в автоклаве смешай 2 порции пыли с 1 000 мБ Вайба. За 15 секунд получишь 3 кристалла вместо одного за 20 секунд на воде."],
  tasks=[t_item("stabilized_vibe_bucket")], deps_keys=["c3_stab", "c1_sweat"])

q("c3_myposhko", title="3.11 · Скрипт Мыпошко", subtitle="Автоматизация по-артуровски", icon="myposhko_script",
  shape="circle", size=1.2, x=3.5, y=5,
  desc=["&bСобери Скрипт Мыпошко.",
        "&7В сборщик положи 2 порции Праха Нормиса, кристалл Правильной Материи и Людскую Плату. Подай 250 мБ Стабилизированного Вайба.",
        "&o«На моём компе работало.»"],
  tasks=[t_item("myposhko_script")], deps_keys=["c3_dodik2", "c2_matter", "vibe"])

q("c3_vesh", title="3.12 · Правильная Вещь", subtitle="Главная цель MV", icon="pravilnaya_vesh",
  shape="hexagon", size=1.8, x=5.5, y=3.5,
  desc=["&bСобери первую Правильную Вещь.",
        "&7В сборщике соедини 2 кристалла Правильной Материи, 2 плиты Честной Стали, Резак ЧПУ и Людскую Плату. Добавь 250 мБ Стабилизированного Вайба.",
        "&7Для Скуфизатора понадобятся две такие Вещи. Забери запасной Резак ЧПУ в наградах для второй сборки.",
        "&o«Артур, не трогай. Хоть одна вещь на базе сделана правильно.»"],
  tasks=[t_item("pravilnaya_vesh")], rewards=[r_item("cnc_cutter")], deps_keys=["c3_dodik2", "c2_matter", "vibe", "c2_bit"])

q("c5_dense", title="3.13 · Плотный Жижняк", subtitle="Два продукта за цикл", icon="dense_jizhnyak_bucket",
  shape="circle", size=1.0, x=9, y=3,
  desc=["&bНабери 1 000 мБ Плотного Жижняка.",
        "&7В центрифуге MV на программе 3 переработай 2 000 мБ Жижняка при 120 EU/t. Во второй выход пойдёт 500 мБ Жижняка Потерь.",
        "&7Сохраняй обе жидкости. Густая фракция нужна для Челябинского Провала, а из потерь можно получить Шлак Игнора.",
        "&7Для зачёта возьми полное ведро. На Скуфизатор потребуется четыре цикла, на контроллер Провала хватит двух."],
  tasks=[t_fluid("dense_jizhnyak")], deps_keys=["c2_jizhnyak"])

q("loss", title="3.14 · Жижняк Потерь", subtitle="Второй выход центрифуги", icon="zhizhnyak_loss_bucket",
  shape="circle", size=1.2, x=9, y=6.5,
  desc=["&7Два цикла на программе &e3&7 дадут 1 000 мБ Жижняка Потерь. Первые два ведра отложи на Скуфизатор.",
        "&7Для возврата сырья используй программу &e4&7. Ведро даст 400 мБ Пота и порцию Праха. На программе &e5&7 получишь Шлак Игнора и дым."],
  tasks=[t_item("zhizhnyak_loss_bucket")], deps_keys=["c5_dense"])

q("slag", title="3.15 · Шлак Игнора", subtitle="Осадок после катки", icon="slag_ignore_dust",
  shape="circle", size=1.2, x=9, y=9,
  desc=["&7В центрифуге MV выставь &e5&7 и подай 1 000 мБ Жижняка Потерь. Выведи пыль Шлака Игнора и 250 мБ дыма.",
        "&7Оставь запас для Обугленных Плат Разработчика и Нормисных Сингулярностей."],
  tasks=[t_item("slag_ignore_dust")], deps_keys=["loss"])

q("c3_skufizator", title="3.16 · Скуфизатор", subtitle="Производство Похуита", icon="skufizator",
  shape="gear", size=2, x=6.5, y=6.5,
  desc=["&bСобери контроллер Скуфизатора.",
        "&7Подготовь 2 000 мБ Жижняка Потерь. В центрифуге MV на программе 3 проведи четыре цикла по 2 000 мБ Жижняка. За каждый цикл получишь 500 мБ потерь и 1 000 мБ Плотного Жижняка.",
        "&7В сборщике на программе 6 соедини Скрипт Мыпошко, 2 Правильные Вещи, 4 рамы Скуфита и весь Жижняк Потерь.",
        "&7Собранный мультиблок из 1 слитка Скуфита и 250 мБ Пота сделает 2 слитка Похуита.",
        "&7Размер &f5×5×6&7. В центре колонна из 5 блоков Правильной Материи. В проекции с обслуживанием останется 43 рамы Скуфита. Подключи питание MV, вход Пота и две предметные шины."],
  tasks=[t_item("skufizator")], rewards=[r_item("correct_matter_gem", 4)], deps_keys=["c3_vesh", "c3_myposhko", "loss"])

# ============================ CHAPTER 4: HV ============================
q("concentrate", title="4.1 · Концентрат Пота", subtitle="Заготовка для проводки HV", icon="condensed_sweat_bucket",
  shape="circle", size=1.2, x=-3, y=0,
  desc=["&7Начни на оборудовании MV. В центрифуге с программой &e1&7 каждое ведро Пота даст 250 мБ Концентрата и 750 мБ воды.",
        "&7Освободи оба выхода и проведи четыре цикла. Концентрат нужен в химреакторе.",
        "&o«Это вода. Просто очень рейтинговая.»"],
  tasks=[t_item("condensed_sweat_bucket")], deps_keys=["c1_sweat"])

q("crystal", title="4.2 · Окаменевший Пот Додика", subtitle="От пыли до кабеля", icon="crystallized_dodik_sweat_gem",
  shape="circle", size=1.2, x=-3, y=-2.5,
  desc=["&7Пыль Правильной Материи и 1 000 мБ Концентрата Пота в химреакторе MV на программе &e2&7 дадут 2 порции пыли Окаменевшего Пота.",
        "&7В автоклаве MV вырасти кристалл из одной порции и 250 мБ воды. На ЧПУ MV программа &e3&7 сделает из него плиту.",
        "&7Для кабеля протяни кристалл в проволочном станке на программе &e1&7 и изолируй провод резиной в сборщике."],
  tasks=[t_item("crystallized_dodik_sweat_gem")], rewards=[r_item("crystallized_dodik_sweat_dust", 2)], deps_keys=["concentrate", "c2_matter"])

q("c4_dodik3", title="4.3 · Запиздош-мейнфрейм", subtitle="Электроника HV", icon="dodik_circuit_3",
  shape="hexagon", size=1.8, x=0, y=5,
  desc=["&bСобери Запиздош-мейнфрейм.",
        "&7Подготовь 2 Людские Платы, 2 плиты Окаменевшего Пота Додика и 4 транзистора.",
        "&7В обычном сборщике HV добавь 500 мБ Концентрата Пота. Получишь &a1 мейнфрейм&7 без программы.",
        "&7После задания 4.20 подай те же детали и 500 мБ Скрытого Пота в сборщик микросхем HV. Получишь &a2 мейнфрейма&7.",
        "&o«Если никто не видел, как я потел, КПД в два раза выше.»"],
  tasks=[t_item("dodik_circuit_3")], rewards=[r_item("crystallized_dodik_sweat_single_wire", 2)], deps_keys=["crystal", "concentrate", "c3_dodik2"])

q("hv_hull", title="4.4 · Тлеющий Пукан HV", subtitle="Корпус из Окаменевшего Пота", icon="hv_smoldering_pukan",
  shape="hexagon", size=1.2, x=-6, y=5,
  desc=["&7Подготовь 8 плит и одинарный кабель Окаменевшего Пота Додика. Собери корпус в сборщике HV при 480 EU/t.",
        "&7К каждому корпусу потребуется ещё один такой кабель и Запиздош-мейнфрейм. Для первых машин запасись кристаллами."],
  tasks=[t_item("hv_smoldering_pukan")], deps_keys=["crystal"])

q("burnt", title="4.5 · Подгоревший Конденсатор", subtitle="Гарантия закончилась", icon="burnt_capacitor",
  shape="circle", size=1.2, x=2, y=8,
  desc=["&7Подай Конденсатор Терпения и 2 000 мБ Дыма от Пыхчения в дуговую печь MV. Слей из входа кислород перед сменой рецепта.",
        "&7Если конденсаторы остались, два подгоревших и 250 мБ Концентрата Пота вернут слиток Честной Стали."],
  tasks=[t_item("burnt_capacitor")], deps_keys=["c4_cap", "smoke"])

q("hv_normis_filtration_machine", title="4.6 · Нормис Фильтратор HV", subtitle="Модернизация линии", icon="hv_normis_filtration_machine",
  shape="gear", size=1.2, x=-3, y=2.5,
  desc=["&7В сборщике HV соедини Тлеющий Пукан HV, Запиздош-мейнфрейм и одинарный кабель Окаменевшего Пота Додика. Добавь электропомпу HV, 4 порции Праха Нормиса и пыль Шлака Игнора. Подай 250 мБ Концентрата Пота.",
        "&7На одну партию из четырёх матриц уйдёт две порции Праха. Подведи к фильтратору гнилую плоть и отводи Пот в центрифугу для производства Концентрата."],
  tasks=[t_item("hv_normis_filtration_machine")], deps_keys=["hv_hull", "c4_dodik3", "concentrate", "slag"])

q("hv_cnc_machine", title="4.7 · ЧПУ-станок HV", subtitle="Модернизация линии", icon="hv_cnc_machine",
  shape="gear", size=1.2, x=-3, y=5,
  desc=["&7В сборщике HV соедини Тлеющий Пукан HV, Запиздош-мейнфрейм и одинарный кабель Окаменевшего Пота Додика. Добавь электромотор HV, Резак ЧПУ и Скрипт Мыпошко. Для прошивки подай 250 мБ Стабилизированного Вайба.",
        "&o«Скрипт проверенный. На моём станке работало.»",
        "&7Оставь на программе &e3&7 поток плит Окаменевшего Пота. На 4 станка HV уйдут 32 плиты для корпусов и ещё 8 для мейнфреймов."],
  tasks=[t_item("hv_cnc_machine")], deps_keys=["hv_hull", "c4_dodik3", "c2_bit", "c3_myposhko", "vibe"])

q("hv_pot_distillery", title="4.8 · Потогонный Аппарат HV", subtitle="Модернизация линии", icon="hv_pot_distillery",
  shape="gear", size=1.2, x=-3, y=7.5,
  desc=["&7В сборщике HV соедини Тлеющий Пукан HV, Запиздош-мейнфрейм и одинарный кабель Окаменевшего Пота Додика. Добавь электропомпу HV, 2 рамы Скуфита и 2 блока стекла. Подай 500 мБ Плотного Жижняка.",
        "&7Для 17 партий матриц нужны 17 кристаллов Правильной Материи. Перегони 17 вёдер Жижняка, пыль отправь в автоклав, дым подай в дуговую печь."],
  tasks=[t_item("hv_pot_distillery")], deps_keys=["hv_hull", "c4_dodik3", "c5_dense"])

q("hv_vibe_stabilizer", title="4.9 · Стабилизатор Вайба HV", subtitle="Модернизация линии", icon="hv_vibe_stabilizer",
  shape="gear", size=1.2, x=-3, y=10,
  desc=["&7В сборщике HV соедини Тлеющий Пукан HV, Запиздош-мейнфрейм и одинарный кабель Окаменевшего Пота Додика. Добавь датчик HV, Подгоревший Конденсатор и плиту Правильной Материи. Подай 500 мБ Стабилизированного Вайба.",
        "&o«С целым конденсатором он слишком близко всё принимает.»",
        "&7Сборка займёт 30 секунд при 480 EU/t. Сохрани станок для переработки Скрытого Пота после Разбора."],
  tasks=[t_item("hv_vibe_stabilizer")], deps_keys=["hv_hull", "c4_dodik3", "burnt", "c2_matter", "vibe"])

q("c5_shale", title="4.10 · Челябинский Сланец", subtitle="Сырьё для Провала", icon="chelyabinsk_shale_dust",
  shape="circle", size=1.2, x=-10, y=0,
  desc=["&bДобудь 4 порции пыли Челябинского Сланца.",
        "&7Ищи жилы от Y=−64 до Y=−20. Сырой сланец можно переплавить прямо в пыль. На контроллер с бетоном уйдут &a24 порции&7, ещё 72 на 18 замесов для чаши."],
  tasks=[t_item("chelyabinsk_shale_dust", 4)])

q("concrete", title="4.11 · Провальный Бетон", subtitle="Опалубка для карьера", icon="casing_proval_concrete",
  shape="circle", size=1.2, x=-11, y=2.5,
  desc=["&7В миксере HV смешай 4 пыли сланца, пыль Честной Стали и цельный стальной корпус GregTech. За цикл получишь &a4 блока&7.",
        "&7Первые два замеса уйдут в контроллер. На корпус по схеме хватит ещё 18 замесов."],
  tasks=[t_item("casing_proval_concrete", 8)], rewards=[r_item("gtceu:solid_machine_casing", 2)], deps_keys=["c5_shale"])

q("c4_proval", title="4.12 · Челябинский Провал", subtitle="Изотопы из сланца", icon="chelyabinsk_proval",
  shape="gear", size=2, x=-10, y=5,
  desc=["&bСобери контроллер Челябинского Провала.",
        "&7Сборщику HV на программе 8 нужны 8 блоков Провального Бетона, 4 рамы Похуита, 2 Людские Платы, 16 пыли Челябинского Сланца и 2 000 мБ Плотного Жижняка.",
        "&7В готовом мультиблоке переработай 4 пыли сланца, 1 порцию Праха Нормиса и 1 000 мБ Плотного Жижняка. Получишь 2 пыли Уральского Изотопа и с шансом 70% ещё и Шлак Игнора.",
        "&7Собери чашу &f9×9×4&7 с закалённым стеклом на дне. В схеме с обслуживанием 70 блоков бетона. Нужны питание HV, ввод жидкости, шины ввода и вывода.",
        "&o«Артур назвал это карьерным ростом.»"],
  tasks=[t_item("chelyabinsk_proval")], rewards=[r_item("chelyabinsk_shale_dust", 8)], deps_keys=["c5_shale", "concrete", "c3_dodik2", "c5_dense"])

q("c4_monitor", title="4.13 · Матрица Последней Нервной Клетки", subtitle="Гарантийный случай", icon="block_broken_monitor",
  shape="gear", size=1.5, x=5, y=8,
  desc=["&7В сборщик HV на программе &e7&7 положи Подгоревший Конденсатор, 2 порции Праха Нормиса, плиту Честной Стали, кристалл Правильной Материи и 4 блока обычного стекла.",
        "&7За цикл получишь &a4 матрицы&7. На экран 13×5 нужны 65 штук. Подготовь 17 конденсаторов и 68 блоков стекла. После первой партии забери 16 блоков в награде.",
        "&o«По словам Артура, трещина уже была.»"],
  tasks=[t_item("block_broken_monitor")], rewards=[r_item("minecraft:glass", 16)], deps_keys=["burnt", "c2_matter"])

q("debris", title="4.14 · Останки Кабеля", subtitle="Две пары для контроллера", icon="burnt_cable_debris",
  shape="circle", size=1.2, x=6, y=5,
  desc=["&7В дуговой печи переработай 2 одинарных кабеля Честной Стали с 500 мБ Дыма от Пыхчения. Повтори дважды для четырёх штук.",
        "&7Лишние Останки отправляй в центрифугу по три. Получишь 2 порции Праха и 500 мБ Газа Угара."],
  tasks=[t_item("burnt_cable_debris", 4)], deps_keys=["c1_steel", "smoke"])

q("c4_charred", title="4.15 · Обугленная Плата Разработчика", subtitle="Остатки дедлайна", icon="charred_developer_circuit",
  shape="circle", size=1.2, x=10, y=2,
  desc=["&bСобери Обугленную Плату Разработчика.",
        "&7Чтобы получить пыль Шлака Игнора, прогони 1 000 мБ Жижняка Потерь через центрифугу на программе 5.",
        "&7В сборщике HV на программе 5 соедини эту пыль, Людскую Плату и 100 мБ Стабилизированного Вайба.",
        "&7Сделай ещё несколько плат для Демки, Разбора и Правильной Разрабской Схемы."],
  tasks=[t_item("charred_developer_circuit")], deps_keys=["c3_dodik2", "slag", "vibe"])

q("c4_demo", title="4.16 · Демка", subtitle="Запись матча", icon="demo",
  shape="square", size=1.2, x=10, y=5,
  desc=["&bСобери Демку.",
        "&7В сборщике HV на программе 9 соедини Обугленную Плату Разработчика, Скрипт Мыпошко, 2 порции Праха Нормиса и 250 мБ Стабилизированного Вайба.",
        "&7Забери вторую Демку в наградах. Одна уйдёт на контроллер, другая на разбор.",
        "&o«У Артура на демке всё работало.»"],
  tasks=[t_item("demo")], rewards=[r_item("demo")], deps_keys=["c4_charred", "c3_myposhko", "vibe"])

q("c4_razbor", title="4.17 · Разбор Геймплея", subtitle="Аналитический комплекс", icon="razbor_geympleya",
  shape="gear", size=2, x=7.5, y=8,
  desc=["&7На программе &e12&7 сборщика HV соедини Демку, Скрипт Мыпошко, 2 Обугленные Платы Разработчика, Останки Кабеля (4 шт.) и 2 000 мБ Дыма от Пыхчения.",
        "&7Экран &f15×7&7 в два слоя. Сзади каркасы Похуита, спереди 65 матриц в рамке. Контроллер снизу по центру. Замени 4 каркаса на люк энергии HV, вход предметов, выход жидкости и обслуживание. Останется 140 каркасов.",
        "&7Сохрани вторую Демку для пробного запуска."],
  tasks=[t_item("razbor_geympleya")], rewards=[r_item("pokhuit_frame", 8)], deps_keys=["c4_monitor", "debris", "c4_charred", "c4_demo", "c3_myposhko", "smoke"])

q("c4_tears", title="4.18 · Технические Слёзы", subtitle="Результаты разбора", icon="technical_tears_dust",
  shape="hexagon", size=1.8, x=10, y=11,
  desc=["&bВысуши 2 порции пыли Технических Слёз.",
        "&7Прогони вторую Демку через Разбор Геймплея. Из 1 000 мБ Технических Слёз центрифуга HV за два цикла выделит 2 порции пыли. Обе нужны для первого Охладителя.",
        "&o«Артур попросил таймкоды. Ему прислали всю запись.»"],
  tasks=[t_item("technical_tears_dust", 2)], rewards=[r_item("pokhuit_dust", 2)], deps_keys=["c4_demo", "c4_razbor"])

q("c5_coolant", title="4.19 · Охладитель Отрицания", subtitle="Химия HV", icon="coolant_of_denial_bucket",
  shape="circle", size=1.2, x=7, y=13,
  desc=["&7В химреактор HV подай 2 пыли Технических Слёз, пыль Похуита и ведро воды. Получишь 1 000 мБ Охладителя Отрицания.",
        "&7Отложи ведро для ВП на IV. На каждый станок IV уйдёт ещё 500 мБ. Излишки можно пустить на Скрытый Пот.",
        "&o«Я абсолютно спокоен», — сказал Артур и заказал ещё ведро."],
  tasks=[t_item("coolant_of_denial_bucket")], rewards=[r_item("correct_matter_gem", 2), r_item("pokhuit_frame", 4)], deps_keys=["c4_tears"])

q("hidden", title="4.20 · Скрытый Пот", subtitle="В официальную статистику не попал", icon="hidden_sweat_bucket",
  shape="circle", size=1.2, x=3, y=13,
  desc=["&7В химреакторе HV смешай 1 000 мБ Пота и 500 мБ Охладителя Отрицания.",
        "&7Стабилизатор HV превратит ведро Скрытого Пота и 2 порции Праха в &a2 000 мБ Вайба&7 и пыль Шлака Игнора. Освободи оба выхода.",
        "&o«Да я вообще мышку не трогал.»"],
  tasks=[t_item("hidden_sweat_bucket")], deps_keys=["hv_vibe_stabilizer", "c5_coolant", "c1_sweat"])

q("e_anti", title="4.21 · Антизумерное Ядро (EV)", subtitle="Компонент Абсолютного Похуита", icon="antizoomer_core",
  shape="gear", size=1.5, x=-10, y=8,
  desc=["&bНа EV собери Антизумерное Ядро.",
        "&7Четыре порции изотопа дадут два цикла Провала или четыре цикла центрифуги MV.",
        "&7В сборщике EV на программе 10 соедини 2 кристалла Правильной Материи, 2 плиты Честной Стали и 4 пыли Уральского Изотопа при 1 920 EU/t.",
        "&7На сам Абсолютный Похуит отложи ещё 2 порции изотопа. Их можно получить в Провале либо в центрифуге MV."],
  tasks=[t_item("antizoomer_core")], deps_keys=["c3_isotope", "c4_proval"], any_dependency=True)

# ============================ CHAPTER 5: EV ============================
q("c5_sauna", title="5.1 · Ядро Егора", subtitle="Сердце сауны", icon="egor_core",
  shape="hexagon", size=1.6, x=-7, y=0,
  desc=["&bСобери Ядро Егора.",
        "&7На программе 8 сборщика EV соедини 2 кристалла Правильной Материи, 4 плиты Честной Стали и 1 000 мБ Стабилизированного Вайба при 1 920 EU/t."],
  tasks=[t_item("egor_core")], deps_keys=["c2_matter", "vibe"])

q("e_singfrag", title="5.2 · Нормисная Сингулярность", subtitle="Для Сауны Егора", icon="normis_singularity",
  shape="hexagon", size=1.6, x=-4, y=0,
  desc=["&bСожми Нормисную Сингулярность. Для Сауны нужны две.",
        "&7Переработай 1 000 мБ Жижняка Потерь в центрифуге на программе 5, чтобы получить пыль Шлака Игнора.",
        "&7На одну сингулярность сборщику EV нужны программа 16, 16 порций Праха Нормиса и 4 пыли Шлака Игнора. Расход энергии составляет 1 920 EU/t."],
  tasks=[t_item("normis_singularity")], rewards=[r_item("slag_ignore_dust", 2)], deps_keys=["slag"])

q("c5_egor", title="5.3 · Сауна Егора", subtitle="Охлаждение станков с УТ", icon="sauna_egora",
  shape="gear", size=2, x=-5.5, y=3,
  desc=["&bСобери контроллер Сауны Егора.",
        "&7В сборщике EV на программе 8 соедини Ядро Егора, 2 Нормисные Сингулярности, 4 рамы Похуита и 2 000 мБ Стабилизированного Вайба.",
        "&7На сборку нужно &f1 920 EU/t&7. В проекции &f18×11×3&7 с обслуживанием 237 блоков пластобетона и одна рама Похуита. Поставь энерголюк EV, вход воды, выход пара и блок-диод для передачи энергии внутрь.",
        "&7Ставь станки с УТ внутри. Отводи пар, чтобы сауна не остановилась.",
        "&o«Артур зашёл остыть. Егор поддал пару.»"],
  tasks=[t_item("sauna_egora")], rewards=[r_item("gtceu:titanium_plate", 2)], deps_keys=["c5_sauna", "e_singfrag", "vibe"])

q("sauna_steam", title="5.4 · Тёплый Вайбовый Пар", subtitle="Сауна вышла на режим", icon="warm_vibe_steam_bucket",
  shape="circle", size=1.2, x=-5.5, y=6,
  desc=["&7Подай воду и дождись &a95% жара&7. На EV без станков базовый выпуск — 80 мБ пара в секунду. На прогреве потребуется 1 920 EU/t, после прогрева — 384 EU/t.",
        "&7Набери 1 000 мБ. В центрифуге EV из 1 500 мБ пара получаются ведро воды и 250 мБ Газа Угара.",
        "&o«Артур, ты остыл? — Я и не горел.»"],
  tasks=[t_item("warm_vibe_steam_bucket")], rewards=[r_item("minecraft:bucket")], deps_keys=["c5_egor"])

q("scrubber", title="5.5 · Разбавленный Пот", subtitle="Второй круг воды", icon="diluted_sweat_bucket",
  shape="circle", size=1.2, x=-5.5, y=9,
  desc=["&7В химреакторе EV смешай 1 000 мБ Газа Угара с 500 мБ воды. Из 1 500 мБ Разбавленного Пота набери ведро для зачёта, а затем верни его в линию.",
        "&7Подойдёт газ из задания 2.11 или из 6 000 мБ пара Сауны Егора. Разбавленный Пот отправь в фильтр за Прахом или в стабилизатор за Вайбом."],
  tasks=[t_item("diluted_sweat_bucket")], deps_keys=["ugar", "sauna_steam"], any_dependency=True)

q("padik", title="5.6 · Благородный Газ Падика", subtitle="Атмосфера района", icon="padik_noble_gas_bucket",
  shape="circle", size=1.2, x=3.5, y=0,
  desc=["&7В химреакторе EV смешай 1 000 мБ Плотного Жижняка и 200 мБ Стабилизированного Вайба. За цикл получишь 500 мБ газа и порцию Праха.",
        "&7Проведи два цикла. Ведра хватит на четыре Микродозы."],
  tasks=[t_item("padik_noble_gas_bucket")], deps_keys=["c5_dense", "vibe"])

q("e_micro", title="5.7 · Микродоза Правильной Материи", subtitle="Химия EV", icon="correct_matter_microcapsule",
  shape="circle", size=1.2, x=3.5, y=3,
  desc=["&7В том же химреакторе EV соедини кристалл Правильной Материи, 500 мБ Плотного Жижняка и 250 мБ Благородного Газа Падика.",
        "&7Первая Микродоза пойдёт на сборку Стабилизатора EV, следующие — на выпуск Вайба.",
        "&o«Я по Златоустской методике. Чтоб руки не тряслись.»"],
  tasks=[t_item("correct_matter_microcapsule")], rewards=[r_item("dense_jizhnyak_bucket")], deps_keys=["padik", "c2_matter", "c5_dense"])

q("e_schem", title="5.8 · Правильная Разрабская Схема", subtitle="По схеме на каждый станок EV", icon="correct_developer_schematic",
  shape="square", size=1.5, x=0, y=3,
  desc=["&bИзготовь Правильную Разрабскую Схему.",
        "&7Возьми Запиздош-мейнфрейм, Обугленную Плату Разработчика, кристалл Правильной Материи и 2 чипа RAM.",
        "&7В обычном сборщике EV добавь 500 мБ Стабилизированного Вайба для &a1 схемы&7. Программа не нужна.",
        "&7В сборщике микросхем EV те же детали и 1 000 мБ Тёплого Вайбового Пара из Сауны Егора дадут &a2 схемы&7.",
        "&o«Впервые в истории проекта схема совпала с тем, что построил Артур.»"],
  tasks=[t_item("correct_developer_schematic")], deps_keys=["c4_charred", "c4_dodik3", "c2_matter", "vibe"])

q("ev_hull", title="5.9 · Тлеющий Пукан EV", subtitle="Титановая серия", icon="ev_smoldering_pukan",
  shape="hexagon", size=1.2, x=0, y=9,
  desc=["&7В сборщике EV собери корпус из 8 титановых плит и одинарного алюминиевого кабеля.",
        "&7На каждый станок помимо корпуса запасай Правильную Разрабскую Схему, 2 одинарных алюминиевых кабеля и 500 мБ Стабилизированного Вайба. Понадобятся ещё две профильные детали."],
  tasks=[t_item("ev_smoldering_pukan")], deps_keys=["c4_dodik3"])

q("ev_normis_filtration_machine", title="5.10 · Нормис Фильтратор EV", subtitle="Промышленная линия", icon="ev_normis_filtration_machine",
  shape="gear", size=1.35, x=-3, y=6,
  desc=["&7В сборщик EV положи Тлеющий Пукан EV, Правильную Разрабскую Схему и 2 одинарных алюминиевых кабеля. Подай 500 мБ Стабилизированного Вайба.",
        "&7Добавь электропомпу EV и 8 порций Праха Нормиса.",
        "&7Шлак Игнора и 1 500 мБ Разбавленного Пота дадут 4 порции Праха и 1 000 мБ Пота."],
  tasks=[t_item("ev_normis_filtration_machine")], deps_keys=["ev_hull", "e_schem", "vibe"])

q("ev_cnc_machine", title="5.11 · ЧПУ-станок EV", subtitle="Промышленная линия", icon="ev_cnc_machine",
  shape="gear", size=1.35, x=-1, y=6,
  desc=["&7В сборщик EV положи Тлеющий Пукан EV, Правильную Разрабскую Схему и 2 одинарных алюминиевых кабеля. Подай 500 мБ Стабилизированного Вайба.",
        "&7Добавь электромотор EV и Резак ЧПУ.",
        "&7На программе &e4&7 из 6 слитков Похуита выйдут 4 рамы. Заготовь их для Разбора и промышленной серии корпусов ВП."],
  tasks=[t_item("ev_cnc_machine")], deps_keys=["ev_hull", "e_schem", "vibe", "c2_bit"])

q("ev_pot_distillery", title="5.12 · Потогонный Аппарат EV", subtitle="Промышленная линия", icon="ev_pot_distillery",
  shape="gear", size=1.35, x=1, y=6,
  desc=["&7В сборщик EV положи Тлеющий Пукан EV, Правильную Разрабскую Схему и 2 одинарных алюминиевых кабеля. Подай 500 мБ Стабилизированного Вайба.",
        "&7Добавь электропомпу EV и 2 рамы Скуфита.",
        "&7Ведро Плотного Жижняка даст 3 порции пыли Правильной Материи и 1 000 мБ дыма."],
  tasks=[t_item("ev_pot_distillery")], deps_keys=["ev_hull", "e_schem", "vibe"])

q("ev_vibe_stabilizer", title="5.13 · Стабилизатор Вайба EV", subtitle="Промышленная линия", icon="ev_vibe_stabilizer",
  shape="gear", size=1.35, x=3.5, y=6,
  desc=["&7В сборщик EV положи Тлеющий Пукан EV, Правильную Разрабскую Схему и 2 одинарных алюминиевых кабеля. Подай 500 мБ Стабилизированного Вайба.",
        "&7Добавь датчик EV и Микродозу Правильной Материи.",
        "&7Соедини ещё одну Микродозу с 1 500 мБ Разбавленного Пота. Получишь &a4 000 мБ Вайба&7 за цикл."],
  tasks=[t_item("ev_vibe_stabilizer")], deps_keys=["ev_hull", "e_schem", "vibe", "e_micro"])

# ============================ CHAPTER 6: IV ============================
q("e_main", title="6.1 · Артурийский Мейнфрейм", subtitle="Мозг сети", icon="arturian_mainframe",
  shape="hexagon", size=1.6, x=5, y=0,
  desc=["&7Подготовь 2 Правильные Разрабские Схемы, Скрипт Мыпошко, 8 плит Честной Стали, 4 кристалла Правильной Материи и 8 чипов RAM.",
        "&7В обычном сборщике IV добавь 2 000 мБ Стабилизированного Вайба для &a1 мейнфрейма&7. Программа не нужна.",
        "&7В сборщике микросхем IV те же детали и 1 000 мБ Охладителя Отрицания дадут &a2 мейнфрейма&7. Сохрани ещё ведро для ВП.",
        "&7Отложи первый мейнфрейм на контроллер ВП. Для него нужен и обычный корпус машины IV из GregTech.",
        "&o«Теперь Артур может принимать восемь тысяч неправильных решений за тик.»"],
  tasks=[t_item("arturian_mainframe")], rewards=[r_item("gtceu:tungsten_steel_plate", 8)], deps_keys=["c3_myposhko", "e_schem", "c2_matter"])

q("e_pohuit", title="6.2 · Абсолютный Похуит", subtitle="Последний аргумент Артура", icon="absolute_pohuit",
  shape="hexagon", size=1.6, x=-4, y=0,
  desc=["В &3сборщике IV&r на программе &e12&r соедини Правильную Вещь, Антизумерное Ядро и Правильную Разрабскую Схему. Понадобятся ещё две пыли Уральского Изотопа и ведро Стабилизированного Вайба.",
        "",
        "Первый экземпляр пригодится для &3ВП&r уже на этом тире.",
        "",
        "&o«Артур посмотрел на счёт за электричество. Материал работает.»"],
  tasks=[t_item("absolute_pohuit")], rewards=[r_item("gtceu:iv_sensor")], deps_keys=["e_anti", "e_schem", "c3_vesh", "vibe"])

q("vp_casing", title="6.3 · Усиленный Похуитовый Корпус", subtitle="Первые восемь из 285", icon="casing_pohuit_reinforced",
  shape="square", size=1.3, x=0, y=0,
  desc=["&7В сборщике IV на программе &e16&7 соедини 20 плит Похуита, 4 рамы Похуита, 2 Людские Платы и 1 000 мБ Вайба. Выход — &a8 корпусов&7.",
        "&7Без жидкости программа &e15&7 даст пару из 6 плит, рамы и Людской Платы. На руку нужно 273 корпуса, на кольцо ещё 8, на контроллер 4. С наградой за передатчики хватит 35 больших партий и одной малой."],
  tasks=[t_item("casing_pohuit_reinforced", 8)], rewards=[r_item("minecraft:glowstone_dust", 8), r_item("gtceu:micro_processor_computer")], deps_keys=["c5_coolant", "c3_dodik2", "c3_pokhuit"])

q("vp_transmitter", title="6.4 · Передатчик Похуизма", subtitle="Восемь блоков в кольцо", icon="vp_transmitter",
  shape="circle", size=1.3, x=1.5, y=2,
  desc=["&7В сборщике IV соедини 4 усиленных корпуса, излучатель IV, схему EV, 4 светопыли и 1 000 мБ Вайба. Повтори дважды для &a8 передатчиков&7.",
        "&7Собери из них кольцо у вершины среднего пальца. При запуске руки оно загорится."],
  tasks=[t_item("vp_transmitter", 8, previous_task=("vp_tower", 1))], rewards=[r_item("gtceu:iv_emitter"), r_item("casing_pohuit_reinforced", 4)], deps_keys=["vp_casing", "vibe"])

q("vp_tower", title="6.5 · Ваще похуй", subtitle="Двадцать этажей безразличия", icon="vashche_pohuy",
  shape="gear", size=2.3, x=0, y=5.5,
  desc=["&3ВП&r ускоряет станки с УТ &aвтрое&r. Расход станка &6×2&r (до ×4 с УТ), прирост скрытого УТ &6×1,5&r.",
        "",
        "&7Сборщик IV, 7 680 EU/t. Корпус машины IV GregTech, Артурийский Мейнфрейм, Абсолютный Похуит, по 2 датчика и излучателя IV, 4 усиленных корпуса и 1 000 мБ Охладителя Отрицания.",
        "",
        "Корпуса основания, суставы и редуктор — &aвольфрамостальные&r. В запястье поставь &a12 катушек из РВМ-сплава&r. В основание — один люк IV или два EV.",
        "",
        "Для повышения тира нужны и питание, и катушки. Все пять схем есть в &3JEI/EMI&r.",
        "",
        "&o«Если бы мне было не похуй, я бы ещё вторую руку построил.»"],
  tasks=[t_item("vashche_pohuy")], rewards=[r_item("gtceu:ev_sensor"), r_item("pokhuit_plate", 2)], deps_keys=["e_main", "vp_casing", "vp_transmitter", "e_pohuit", "c5_coolant"])

q("vp_network", title="6.6 · Синхронизатор Безразличия", subtitle="Один инструмент на всю сеть", icon="vp_synchronizer",
  shape="hexagon", size=1.4, x=0, y=8.5,
  desc=["&7В сборщике IV соедини 2 плиты Похуита, датчик и излучатель EV и одну схему IV.",
        "",
        "&eShift + ПКМ&r по контроллеру ВП, затем &eПКМ&r по ретранслятору. Повтори со станком с УТ и тем же ретранслятором.",
        "",
        "&eShift + ПКМ&r по ретранслятору отвяжет его от ВП."],
  tasks=[t_item("vp_synchronizer")], rewards=[r_item("gtceu:ev_emitter", 2), r_item("gtceu:platinum_single_cable", 4)], deps_keys=["vp_tower"])

q("vp_relay", title="6.7 · Ретранслятор Безразличия", subtitle="Четыре канала на IV", icon="vp_relay",
  shape="circle", size=1.4, x=0, y=11,
  desc=["&7В сборщик IV положи 2 рамы Похуита, 2 излучателя EV, датчик EV, схему IV и 4 одинарных платиновых кабеля. Добавь 500 мБ Вайба. Получишь пару ретрансляторов.",
        "&7До руки должно быть не больше 64 блоков по горизонтали в том же измерении.",
        "",
        "По умолчанию на IV рука тратит &9256 EU/t&r и ещё &964&r за каждый включённый канал. Редстоун отключает канал и снимает доплату.",
        "",
        "&9IV&r 4 · &dLuV&r 8 · &cZPM&r 12 · &3UV&r 20 · &4UHV&r 32",
        "",
        "&o«Артур, у тебя кабель плавится. — Это индикатор.»"],
  tasks=[t_item("vp_relay", 2, previous_task=("vp_network", 1))], rewards=[r_item("gtceu:ev_sensor"), r_item("pokhuit_frame", 2)], deps_keys=["vp_network", "vibe"])

q("iv_hull", title="6.8 · Тлеющий Пукан IV", subtitle="Четыре станка на выбор", icon="iv_smoldering_pukan",
  shape="hexagon", size=1.2, x=9, y=10,
  desc=["&7Положи 8 вольфрамостальных плит и одинарный вольфрамовый кабель в сборщик IV. Для контроллера руки используй обычный корпус машины IV, этот оставь станкам с УТ.",
        "&7На IV прежние рецепты получают оверклок GregTech. Выбери, где нужен запас производительности. ВП работает и со станками младших тиров."],
  tasks=[t_item("iv_smoldering_pukan")], deps_keys=["e_schem"])

q("iv_normis_filtration_machine", title="6.9 · Нормис Фильтратор IV", subtitle="Сеть Безразличия", icon="iv_normis_filtration_machine",
  shape="gear", size=1.35, x=5, y=5,
  desc=["&7В сборщик IV положи Тлеющий Пукан IV, Артурийский Мейнфрейм и 2 одинарных вольфрамовых кабеля. Подай 500 мБ Охладителя Отрицания.",
        "&7Добавь электропомпу IV и 8 порций Праха Нормиса.",
        "&7Из Шлака Игнора и 1 500 мБ Разбавленного Пота получишь 4 порции Праха и ведро Пота. Его хватит на один цикл обычного рецепта Вайба."],
  tasks=[t_item("iv_normis_filtration_machine")], deps_keys=["iv_hull", "e_main", "c5_coolant"])

q("iv_cnc_machine", title="6.10 · ЧПУ-станок IV", subtitle="Сеть Безразличия", icon="iv_cnc_machine",
  shape="gear", size=1.35, x=7.5, y=5,
  desc=["&7В сборщик IV положи Тлеющий Пукан IV, Артурийский Мейнфрейм и 2 одинарных вольфрамовых кабеля. Подай 500 мБ Охладителя Отрицания.",
        "&7Добавь электромотор IV и Резак ЧПУ.",
        "&7На программе &e4&7 из 6 слитков Похуита выходят 4 рамы. Одного цикла хватит ровно на одну партию из 8 усиленных корпусов."],
  tasks=[t_item("iv_cnc_machine")], deps_keys=["iv_hull", "e_main", "c5_coolant", "c2_bit"])

q("iv_pot_distillery", title="6.11 · Потогонный Аппарат IV", subtitle="Сеть Безразличия", icon="iv_pot_distillery",
  shape="gear", size=1.35, x=10, y=5,
  desc=["&7В сборщик IV положи Тлеющий Пукан IV, Артурийский Мейнфрейм и 2 одинарных вольфрамовых кабеля. Подай 500 мБ Охладителя Отрицания.",
        "&7Добавь электропомпу IV и 2 рамы Скуфита.",
        "&7Из 1 000 мБ Плотного Жижняка получишь 3 порции пыли Правильной Материи и 1 000 мБ дыма. Верни дым в миксер LV, а пыль подай в Стабилизатор."],
  tasks=[t_item("iv_pot_distillery")], deps_keys=["iv_hull", "e_main", "c5_coolant"])

q("iv_vibe_stabilizer", title="6.12 · Стабилизатор Вайба IV", subtitle="Сеть Безразличия", icon="iv_vibe_stabilizer",
  shape="gear", size=1.35, x=12.5, y=5,
  desc=["&7В сборщик IV положи Тлеющий Пукан IV, Артурийский Мейнфрейм и 2 одинарных вольфрамовых кабеля. Подай 500 мБ Охладителя Отрицания.",
        "&7Добавь датчик IV и Микродозу Правильной Материи.",
        "&7Микродоза и 1 500 мБ Разбавленного Пота дают 4 000 мБ Вайба. Этого хватит сразу на четыре партии усиленных корпусов."],
  tasks=[t_item("iv_vibe_stabilizer")], deps_keys=["iv_hull", "e_main", "c5_coolant", "e_micro"])

q("vp_commission", title="6.13 · Смена без лишних усилий", subtitle="Пусконаладка ВП", icon="minecraft:lever",
  shape="hexagon", size=2, x=0, y=14,
  desc=["&7Подключи первую пару ретрансляторов к ВП и двум станкам с УТ. Попробуй связку Потогонного Аппарата и Стабилизатора. Подай каждому станку своё питание.",
        "&7Включи руку. На IV при двух включённых каналах стандартный расход сети &a384 EU/t&7. На работающем станке проверь строку ВП в Jade.",
        "&7Подай редстоун на один ретранслятор. Расход упадёт до &a320 EU/t&7. Сними сигнал и отметь проверку вручную.",
        "&o«На доказательство того, что мне ваще похуй, ушло всего четыре смены.»"],
  tasks=[t_check()], deps_keys=["vp_relay"])

# ============================ CHAPTER 7: LuV ============================
q("luv_collider", title="7.1 · Усиленный Похуитовый Корпус", subtitle="Запас корпусов для LuV", icon="casing_pohuit_reinforced",
  shape="hexagon", size=2.0, x=0, y=0,
  desc=["&bПолучи один Усиленный Похуитовый Корпус.",
        "&7В сборщике IV на программе 15 из 6 плит Похуита, рамы Похуита и Людской Платы получишь 2 корпуса. Для партии из 8 выбери программу 16.",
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
        "&7Из 2 порций пыли Дефектного Смысла получаются одна порция Праха Нормиса и одна порция пыли Шлака Игнора."],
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
        "&7В миксере HV смешай 4 пыли Челябинского Сланца, 1 пыль Честной Стали и 1 цельный стальной корпус. За цикл при 480 EU/t получишь 4 блока."],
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
        "&7Если первый ушёл на ВП, повтори рецепт 6.1. В обычном сборщике IV используй Вайб, в сборщике микросхем IV — Охладитель Отрицания.",
        "&6Врата Деревенского Покоя ещё в разработке. Для зачёта достаточно мейнфрейма."],
  tasks=[t_item("arturian_mainframe", 1)], deps_keys=["uv_frame"])

q("uhv_final", title="10.2 · Деревенский Покой", subtitle="Временный финал книги", icon="normis_singularity",
  shape="hexagon", size=2.5, x=0, y=5.0,
  desc=["&bПолучи 1 Нормисную Сингулярность по рецепту из задания 5.2.",
        "&7Для одной штуки в сборщике EV выставь программу 16 и загрузи 16 порций Праха Нормиса и 4 пыли Шлака Игнора.",
        "&7Это отметка о завершении книги. Награду за сингулярность можно забрать один раз в задании 5.2.",
        "&o«Артур, выключай завод. Ставь чайник.»"],
  tasks=[t_item("normis_singularity", 1)], deps_keys=["uhv_gate"])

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
     ["c1_skufit", "c1_normie", "c1_skufit_ingot", "c1_steel"]),
    ("lv",      "&7LV&r - ЧПУ-станкчанин",             "dodik_circuit_1",
     ["c2_hull", "c2_dodik1", "c2_filter", "c1_sweat", "smoke",
      "c2_jizhnyak", "c2_cnc", "c2_bit", "c2_distill", "lv_stab",
      "ugar", "c3_isotope"]),
    ("mv",      "&bMV&r - Разрабская неоднозначность",  "dodik_circuit_2",
     ["c3_pokhuit", "c3_dodik2", "mv_hull", "c3_distill", "c2_matter",
      "mv_cnc", "mv_filter", "c4_cap", "c3_stab", "vibe", "c3_myposhko",
      "c3_vesh", "c5_dense", "loss", "slag",
      "c3_skufizator"]),
    ("hv",      "&6HV&r - Челябинский Провал",          "dodik_circuit_3",
     ["concentrate", "crystal", "c4_dodik3", "hv_hull", "burnt", "hv_normis_filtration_machine",
      "hv_cnc_machine", "hv_pot_distillery", "hv_vibe_stabilizer", "c5_shale", "concrete",
      "c4_proval", "c4_monitor", "debris", "c4_charred",
      "c4_demo", "c4_razbor", "c4_tears", "c5_coolant", "hidden", "e_anti"]),
    # Preserve the installed filenames and their deterministic chapter IDs.
    ("sauna",   "&5EV&r - Сауна Егора",                "egor_core",
     ["c5_sauna", "e_singfrag", "c5_egor", "sauna_steam", "scrubber",
      "padik", "e_micro", "e_schem", "ev_hull",
      "ev_normis_filtration_machine", "ev_cnc_machine", "ev_pot_distillery", "ev_vibe_stabilizer"]),
    ("endgame", "&9IV&r - Абсолютный Похуизм",         "vashche_pohuy",
     ["e_main", "e_pohuit", "vp_casing", "vp_transmitter", "vp_tower",
      "vp_network", "vp_relay", "iv_hull", "iv_normis_filtration_machine", "iv_cnc_machine",
      "iv_pot_distillery", "iv_vibe_stabilizer", "vp_commission"]),
    ("luv",     "&dLuV&r - Распадение Смысла",         "casing_pohuit_reinforced",
     ["luv_collider", "luv_neutron", "luv_defective", "luv_stabilizer"]),
    ("zpm",     "&cZPM&r - Сингулярный Порядок",       "vibe_singularity",
     ["zpm_vtykatel", "zpm_singularity", "zpm_core"]),
    ("uv",      "&3UV&r - Обращение Энтропии",          "casing_proval_concrete",
     ["uv_concrete", "uv_frame"]),
    ("uhv",     "&4UHV&r - Деревенский Покой",        "normis_singularity",
     ["uhv_gate", "uhv_final"]),
]

# Check the inputs against task items, independently of quest numbers and keys.
# A path through another quest isn't enough: both links must be visible.
def check_machine_inputs():
    # Late placeholder quests repeat some of the same targets.
    by_item = {t["item"]: Q[key] for _, _, _, keys in CHAPTERS[:6]
               for key in keys for t in Q[key]["tasks"] if t["k"] == "item"}
    for tier, board in (("lv", "dodik_circuit_1"), ("mv", "dodik_circuit_2"),
                        ("hv", "dodik_circuit_3"), ("ev", "correct_developer_schematic"),
                        ("iv", "arturian_mainframe")):
        for model in ("normis_filtration_machine", "cnc_machine", "pot_distillery", "vibe_stabilizer"):
            machine = by_item[f"{tier}_{model}"]
            parts = [f"{tier}_smoldering_pukan", board]
            if model == "cnc_machine" and tier != "lv":
                parts.append("cnc_cutter")
            if model == "vibe_stabilizer" and tier != "lv":
                parts.append({"mv": "capacitor", "hv": "burnt_capacitor"}.get(tier, "correct_matter_microcapsule"))
            deps = machine.get("deps", [])
            for part in parts:
                if machine.get("any_dependency") or by_item[part]["id"] not in deps:
                    raise ValueError(f"{tier}_{model} must directly require {part}")


check_machine_inputs()

# CHAPTERS follows voltage order. A quest must never require a later tier.
listed = [key for _, _, _, keys in CHAPTERS for key in keys]
if sorted(listed) != sorted(Q):
    raise ValueError("Missing or repeated chapter quest")
task_ids = [task_id(t, k, i) for k, quest in Q.items() for i, t in enumerate(quest["tasks"])]
if len(set(task_ids)) != len(task_ids):
    raise ValueError("Duplicate task ID after moving a quest task")
# Cross-chapter requirements use the original ID. No second collectible node.
earlier = {}
rewarded = {}
for chapter, (fn, _, _, keys) in enumerate(CHAPTERS, 1):
    connected = set()
    local = set()
    for pos, k in enumerate(keys, 1):
        quest = Q[k]
        if not quest["title"].startswith(f"{chapter}.{pos} · "):
            raise ValueError(f"Check quest number in {fn}: {k}")
        refs = []
        for dep in quest.get("deps", []):
            if dep in local:
                connected.update((dep, quest["id"]))
                continue
            if dep not in earlier:
                raise ValueError(f"{fn}/{k} requires a later quest: {dep}")
            refs.append(earlier[dep])
        if quest.get("any_dependency"):
            choices = [Q[key]["title"].split()[0] for key in listed if Q[key]["id"] in quest["deps"]]
            quest["desc"].insert(0, "&bДостаточно одного задания — &7" + " или ".join(choices))
        elif refs:
            quest["desc"].insert(0, "&bИз прошлых глав — &7" + " &8/ &7".join(refs))
        local.add(quest["id"])

        # A bucket task and the corresponding fluid task represent the same goal.
        for task in quest["tasks"]:
            if not quest.get("rewards") or task["k"] not in ("item", "fluid"):
                continue
            target = _full(task.get("item") or task["fluid"] + "_bucket")
            first = rewarded.setdefault(target, k)
            if first != k:
                raise ValueError(f"Duplicate reward for {target}: {first}, {k}")
    isolated = [k for k in keys if Q[k]["id"] not in connected]
    if isolated:
        raise ValueError(f"{fn}: quests without a visible in-chapter connection: {isolated}")
    earlier.update({Q[k]["id"]: Q[k]["title"] for k in keys})

if __name__ == "__main__":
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
    for order, (fn, title, icon, keys) in enumerate(CHAPTERS):
        text = emit_chapter(fn, title, icon, order, keys)
        with open(os.path.join(CDIR, fn + ".snbt"), "w", encoding="utf-8") as f:
            f.write(text + "\n")

    print("Generated:", os.path.abspath(QDIR))
    print("Chapters:", ", ".join(c[0] for c in CHAPTERS))
    print("Quests total:", len(Q))
