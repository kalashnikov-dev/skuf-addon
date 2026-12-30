"""Construction recipes for the detailed quest text and the offline player guide."""
from typing import NamedTuple


class Batch(NamedTuple):
    id: str
    key: str
    tier: str
    circuit: int
    count: int
    seconds: int
    required: int  # standard EMI preview, with maintenance enabled
    ingredients: str
    machine: str = "assembler"
    build_tier: str = ""  # when a later build uses a lower-tier machine

    @property
    def station(self):
        name = {"assembler": "Сборщик", "mixer": "Миксер"}[self.machine]
        return f"{name} {self.tier}"

    def summary(self):
        program = f", схема {self.circuit}" if self.circuit else ""
        return f"{self.station}{program} · {self.ingredients}. Выход — {self.count} шт. за {self.seconds} с."


BATCHES = [
    Batch("casing_pohuit_reinforced", "vp_casing", "IV", 16, 16, 4, 285,
          "18 плит Похуита + 4 рамы Похуита + 8 стальных болтов + 2 Людские Платы + 1 000 мБ Вайба"),
    Batch("collision_casing", "luv_collider", "LuV", 11, 8, 8, 136,
          "4 усиленных корпуса + 3 плиты палладия с родиевым покрытием + 2 стеклянные панели + 1 пыль Шлака Игнора + 250 мБ Угарного Гудрона"),
    Batch("ugar_focus_module", "luv_focus_module", "LuV", 0, 1, 10, 4,
          "Фокусатор Угара + усиленный корпус + плита палладия с родиевым покрытием + 2 стеклянные панели + 4 тонких золотых провода + 250 мБ Угарного Гудрона"),
    Batch("silence_casing", "zpm_tower", "ZPM", 12, 8, 8, 179,
          "4 усиленных корпуса + 3 плиты сплава наквада + 2 резиновые пластины + 2 Праха Нормиса + 250 мБ Прайма Ивана"),
    Batch("silence_lattice", "zpm_tower", "ZPM", 13, 8, 8, 72,
          "4 каркаса Похуита + 3 плиты вольфрамостали + 8 тонких медных проводов + 2 редстоуна + 250 мБ Прайма Ивана"),
    Batch("silence_projector", "zpm_projectors", "ZPM", 0, 1, 8, 12,
          "Излучатель Тишины + каркас Похуита + плита сплава наквада + нотный блок + 125 мБ Прайма Ивана"),
    Batch("factory_casing", "uv_controller", "UV", 14, 8, 8, 24,
          "4 усиленных корпуса + 3 плиты сплава наквада + 4 железные решётки + 2 порции Жмыха с Параши + 250 мБ Вайба Строгого Режима"),
    Batch("heart_conduit", "uv_controller", "UV", 15, 8, 8, 48,
          "4 каркаса Похуита + 2 плиты палладия с родиевым покрытием + 2 малые жидкостные трубы из нержавеющей стали + 4 редстоуна + 250 мБ Вайба Строгого Режима"),
    Batch("factory_truss", "uv_trusses", "UV", 9, 4, 4, 156,
          "4 Каркаса Генератора ПВ + 4 стальных болта"),
    Batch("casing_proval_concrete", "uv_controller", "HV", 0, 4, 5, 169,
          "4 пыли Челябинского Сланца + пыль Честной Стали + стальной корпус GT",
          machine="mixer", build_tier="UV"),
    Batch("ural_heart_block", "uv_install", "UV", 0, 1, 5, 1,
          "Уральское Сердце + компаратор + 4 тонких золотых провода"),
    Batch("checkpoint_casing", "uhv_gate", "UV", 16, 16, 8, 499,
          "4 усиленных корпуса + 3 плиты вольфрамостали + 4 блока каменных кирпичей + 2 железные решётки + 250 мБ Деревенской Тишины"),
    Batch("dusk_lantern", "uhv_gate", "UV", 17, 8, 8, 129,
          "8 блоков светокамня + 2 золотые пластины + 8 стеклянных панелей + 2 красных факела + 250 мБ Деревенской Тишины"),
    Batch("gate_section", "uhv_sections", "UV", 0, 8, 10, 40,
          "Пролёт Колючки + 4 железные решётки + 2 цепи"),
]
