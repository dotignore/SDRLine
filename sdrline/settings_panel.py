"""Панель настроек: правка всех параметров, онлайн-применение, сохранение, сброс.

Логика (разбор/валидация/вложенные ключи/сброс) отделена от Tk и покрыта тестами.
SettingsForm строится в любой Tk-контейнер (встраивается в главное окно сбоку).
"""

import copy
from viewer_config import DEFAULTS

BG = "#0d141c"
FG = "#d9e3ef"
ACCENT = "#83e6b7"
ENTRY_BG = "#1b2a3d"

# Поля редактора: (ключ, подпись, тип, (min, max) | None).
# Ключ с точкой — вложенный (display_band.from_mhz). "group" — заголовок секции.
FIELDS = [
    ("group", "Линии и подписи на графике", None, None),
    ("show_median", "Скользящая медиана", "bool", None),
    ("show_threshold", "Линия порога", "bool", None),
    ("show_merge", "Линия объединения", "bool", None),
    ("show_peak_labels", "Подписи сигналов", "bool", None),
    ("show_signal_fill", "Заливка сигналов", "bool", None),
    ("group", "Накопление по проходам (max-hold)", None, None),
    ("show_persistence", "Накопление по проходам", "bool", None),
    ("show_pass_layers", "Проходы отдельными цветами", "bool", None),
    ("persistence_passes", "Сколько проходов", "int", (1, 50)),
    ("group", "Детекция", None, None),
    ("detection_threshold_db", "Порог обнаружения, дБ", "float", (0.1, 60)),
    ("merge_above_noise_db", "Объединение сигнала, дБ", "float", (0, 60)),
    ("minimum_signal_width_khz", "Мин. ширина сигнала, кГц", "float", (0, 100000)),
    ("spur_mask_enabled", "Маска спуров (50 Ом)", "bool", None),
    ("spur_mask_tolerance_khz", "Допуск маски спуров, кГц", "float", (0, 1000)),
    ("narrow_spike_removal", "Гасить узкие спуры (иголки)", "bool", None),
    ("narrow_spike_max_width_khz", "Макс. ширина спура, кГц", "float", (0.5, 100)),
    ("narrow_spike_min_prom_db", "Порог спура над фоном, дБ", "float", (1, 60)),
    ("blank_ranges_mhz", "Глушить диапазоны, МГц (995-1000)", "ranges", None),
    ("iq_image_removal", "Гасить IQ-зеркала", "bool", None),
    ("iq_image_min_rejection_db", "Зеркало слабее источника, дБ", "float", (6, 60)),
    ("iq_image_source_min_db", "Искать у пиков выше фона, дБ", "float", (3, 60)),
    ("iq_image_tolerance_khz", "Допуск зеркала, кГц", "float", (0.5, 100)),
    ("peak_min_prominence_db", "Prominence пика, дБ", "float", (0, 60)),
    ("peak_side_offset_khz", "Боковой отступ, кГц", "float", (0.1, 10000)),
    ("group", "Таблица / полоса показа", None, None),
    ("show_signal_table", "Показывать таблицу сигналов", "bool", None),
    ("display_band.enabled", "Ограничить полосу показа", "bool", None),
    ("display_band.from_mhz", "Полоса показа: от, МГц", "float", (0, 100000)),
    ("display_band.to_mhz", "Полоса показа: до, МГц", "float", (0, 100000)),
    ("group", "Параметры в подписях и таблице", None, None),
    ("show_parameters.frequency", "Частота", "bool", None),
    ("show_parameters.snr", "SNR", "bool", None),
    ("show_parameters.in_band_percent", "% мощности в полосе", "bool", None),
    ("show_parameters.signal_width", "Ширина сигнала", "bool", None),
    ("group", "Шрифты", None, None),
    ("axis_font_size", "Шрифт осей", "int", (5, 32)),
    ("peak_label_font_size", "Шрифт подписей", "int", (5, 32)),
    ("table_font_size", "Шрифт таблицы", "int", (5, 32)),
    ("control_font_size", "Шрифт кнопок", "int", (5, 32)),
    ("font_family", "Семейство шрифта", "str", None),
]

EDITABLE = [row for row in FIELDS if row[2] is not None]

# Эти ключи «Сброс» не трогает: пользовательские полосы и перетащенная высота панели.
RESET_EXCLUDE = {"signal_bandwidths_khz", "signal_band_rules", "spectrum_height_ratio",
                 "signatures", "signature_templates"}


def get_nested(settings, key):
    node = settings
    for part in key.split("."):
        node = node[part]
    return node


def set_nested(settings, key, value):
    parts = key.split(".")
    node = settings
    for part in parts[:-1]:
        node = node[part]
    node[parts[-1]] = value


def format_ranges(value):
    """Список пар [lo,hi] → строка "995-1000, 1200-1210" для поля ввода."""
    if not isinstance(value, (list, tuple)):
        return ""
    parts = []
    for pair in value:
        try:
            parts.append(f"{float(pair[0]):g}-{float(pair[1]):g}")
        except (TypeError, ValueError, IndexError):
            continue
    return ", ".join(parts)


def coerce(kind, text):
    """Преобразовать строку поля в значение нужного типа или бросить ValueError."""
    if kind == "bool":
        return bool(text)
    if kind == "ranges":
        from viewer_config import parse_blank_ranges
        return parse_blank_ranges(text)  # пустая строка = пустой список (глушения нет) — это ок
    if kind == "str":
        value = str(text).strip()
        if not value:
            raise ValueError("пустая строка")
        return value
    number = float(str(text).replace(",", "."))
    if kind == "int":
        if number != int(number):
            raise ValueError("нужно целое число")
        return int(number)
    return number


def validate(kind, options, text):
    """(ok, value): разобрать и проверить диапазон. Для bool text — сам bool."""
    try:
        value = coerce(kind, text)
    except (ValueError, TypeError):
        return False, None
    if options is not None and not (options[0] <= value <= options[1]):
        return False, None
    return True, value


def reset_values(settings):
    """Вернуть все значения (кроме RESET_EXCLUDE) к DEFAULTS, на месте."""
    for key, value in DEFAULTS.items():
        if key in RESET_EXCLUDE:
            continue
        settings[key] = copy.deepcopy(value)
    return settings


class SettingsForm:
    """Прокручиваемая форма настроек, встраиваемая в любой Tk-контейнер."""

    def __init__(self, parent, settings, on_change):
        import tkinter as tk
        self._tk = tk
        self.settings = settings
        self.on_change = on_change  # (key, value) после применённого изменения; (None,None) = сброс
        self._suppress = False
        self.vars = {}
        container = tk.Frame(parent, bg=BG)
        container.pack(fill="both", expand=True)
        canvas = tk.Canvas(container, bg=BG, highlightthickness=0, width=375)
        scroll = tk.Scrollbar(container, orient="vertical", command=canvas.yview)
        self.body = tk.Frame(canvas, bg=BG)
        window = canvas.create_window((0, 0), window=self.body, anchor="nw")
        self.body.bind("<Configure>",
                       lambda _e: canvas.configure(scrollregion=canvas.bbox("all")))
        # Внутренняя область шириной с канву — иначе поля ввода уезжают за край.
        canvas.bind("<Configure>", lambda e: canvas.itemconfigure(window, width=e.width))
        canvas.configure(yscrollcommand=scroll.set)
        scroll.pack(side="right", fill="y")
        canvas.pack(side="left", fill="both", expand=True)
        for widget in (canvas, self.body):
            widget.bind("<MouseWheel>",
                        lambda e, c=canvas: c.yview_scroll(-1 if e.delta > 0 else 1, "units"))
        self._build()

    def _build(self):
        tk = self._tk
        for key, label, kind, options in FIELDS:
            if kind is None:
                tk.Label(self.body, text=label, bg=BG, fg=ACCENT, anchor="w",
                         font=("TkDefaultFont", 10, "bold")).pack(
                    fill="x", padx=8, pady=(10, 2))
                continue
            current = get_nested(self.settings, key)
            if kind == "bool":
                var = tk.BooleanVar(value=bool(current))
                var.trace_add("write", lambda *_a, k=key: self._on_bool(k))
                tk.Checkbutton(self.body, text=label, variable=var, bg=BG, fg=FG,
                               selectcolor=ENTRY_BG, activebackground=BG, activeforeground=FG,
                               anchor="w", highlightthickness=0, bd=0).pack(
                    fill="x", padx=(12, 8))
            else:
                line = tk.Frame(self.body, bg=BG)
                line.pack(fill="x", padx=(16, 8), pady=1)
                if kind == "ranges":
                    init = format_ranges(current)
                elif kind == "str":
                    init = str(current)
                else:
                    init = f"{current:g}"
                var = tk.StringVar(value=init)
                entry = tk.Entry(line, textvariable=var, width=18 if kind == "ranges" else 10,
                                 bg=ENTRY_BG, fg=FG,
                                 insertbackground=FG, relief="flat", justify="right")
                entry.pack(side="right")
                tk.Label(line, text=label, bg=BG, fg=FG, anchor="w").pack(
                    side="left", fill="x", expand=True)
                entry.bind("<Return>", lambda _e, k=key, kd=kind, o=options: self._on_text(k, kd, o))
                entry.bind("<FocusOut>", lambda _e, k=key, kd=kind, o=options: self._on_text(k, kd, o))
            self.vars[key] = var
        tk.Button(self.body, text="Сброс к значениям по умолчанию", command=self.reset,
                  bg="#2a3a4f", fg="#ffd479", activebackground="#39506b", relief="flat").pack(
            fill="x", padx=8, pady=12)

    def _apply(self, key, value):
        set_nested(self.settings, key, value)
        self.on_change(key, value)

    def _on_bool(self, key):
        if self._suppress:
            return
        self._apply(key, bool(self.vars[key].get()))

    def _on_text(self, key, kind, options):
        if self._suppress:
            return
        ok, value = validate(kind, options, self.vars[key].get())
        if not ok:
            current = get_nested(self.settings, key)
            if kind == "ranges":
                self.vars[key].set(format_ranges(current))
            else:
                self.vars[key].set(str(current) if kind == "str" else f"{current:g}")
            return
        if value == get_nested(self.settings, key):
            return
        self._apply(key, value)

    def refresh_widgets(self):
        """Обновить поля из текущих настроек (после сброса), без вызова колбэков."""
        self._suppress = True
        try:
            for key, var in self.vars.items():
                current = get_nested(self.settings, key)
                if isinstance(var, self._tk.BooleanVar):
                    var.set(bool(current))
                elif isinstance(current, (list, tuple)):
                    var.set(format_ranges(current))
                else:
                    var.set(str(current) if isinstance(current, str) else f"{current:g}")
        finally:
            self._suppress = False

    def reset(self):
        self.on_change(None, None)  # None -> сбросить настройки, применить и сохранить
        self.refresh_widgets()


class SettingsWindow:
    """Запасной вариант: та же форма в отдельном окне (если встраивание недоступно)."""

    def __init__(self, master, settings, on_change, title="Настройки"):
        import tkinter as tk
        self.window = tk.Toplevel(master)
        self.window.title(title)
        self.window.configure(bg=BG)
        self.window.geometry("300x640")
        self.form = SettingsForm(self.window, settings, on_change)

    def close(self):
        try:
            self.window.destroy()
        except Exception:
            pass
