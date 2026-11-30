"""Редактор сигнатур по диапазонам (Tk).

В правой панели — только список диапазонов и кнопки. По «+ Диапазон» и
«Редактировать» открывается отдельное окно с полями: имя, границы частот,
параметры сигнатуры, цвет закраски участка и графический предпросмотр зоны
допустимого сигнала (ширина × уровень над полкой). Шаблоны: встроенные + свои.
"""

import signatures as sig

BG = "#0d141c"
FG = "#d9e3ef"
ACCENT = "#83e6b7"
GREY = "#7c8794"
ENTRY_BG = "#1b2a3d"

# Поля диапазона в окне: имя, границы, затем параметры сигнатуры.
RANGE_FIELDS = ([("name", "Имя", "str"),
                 ("from_mhz", "От, МГц", "float"),
                 ("to_mhz", "До, МГц", "float")]
                + [(k, label, kind) for k, label, kind, _b in sig.SIGNATURE_FIELDS])


def parse_value(kind, text):
    """Разобрать значение поля. Возвращает (ok, value). Для opt_float пусто -> None."""
    text = str(text).strip()
    if kind == "str":
        return (True, text) if text else (False, None)
    if kind == "opt_float" and text in ("", "∞", "inf"):
        return True, None
    try:
        return True, float(text.replace(",", "."))
    except ValueError:
        return False, None


class SignatureEditor:
    def __init__(self, parent, settings, on_change):
        import tkinter as tk
        self._tk = tk
        self.settings = settings
        self.settings.setdefault("signatures", [])
        self.settings.setdefault("signature_templates", [])
        self.on_change = on_change   # (None, None) -> применить и сохранить
        self.current = None          # редактируемый диапазон (ссылка на dict)
        self._is_new = False         # True = черновик, ещё не добавленный в список
        self.vars = {}
        self.entries = {}
        self._suppress = False
        # Виджеты окна редактирования создаются лениво (окно может быть закрыто).
        self.window = None
        self._ax = None
        self._swatch = None
        self._save_status = None
        self.template_combo = None
        self.template_name_var = None
        self._template_name_entry = None
        self._selected_template_name = None
        self._template_cache = []
        self._build_panel(parent)
        self._refresh_list()

    # ---------- боковая панель (список + кнопки) ----------
    def _build_panel(self, parent):
        tk = self._tk
        self._parent = parent
        tk.Label(parent, text="Сигнатуры по диапазонам", bg=BG, fg=ACCENT,
                 font=("TkDefaultFont", 10, "bold")).pack(fill="x", padx=8, pady=(10, 2))
        list_frame = tk.Frame(parent, bg=BG)
        list_frame.pack(fill="x", padx=8)
        self.listbox = tk.Listbox(list_frame, height=5, bg=ENTRY_BG, fg=FG,
                                  selectbackground="#39506b", highlightthickness=0,
                                  activestyle="none", exportselection=False)
        self.listbox.pack(side="left", fill="x", expand=True)
        self.listbox.bind("<<ListboxSelect>>", lambda _e: self._on_select())
        self.listbox.bind("<Double-Button-1>", lambda _e: self._edit())
        btns = tk.Frame(parent, bg=BG)
        btns.pack(fill="x", padx=8, pady=2)
        tk.Button(btns, text="+ Диапазон", command=self._add, bg="#2a3a4f", fg=ACCENT,
                  relief="flat").pack(side="left")
        tk.Button(btns, text="Редактировать", command=self._edit, bg="#2a3a4f", fg=FG,
                  relief="flat").pack(side="left", padx=4)
        tk.Button(btns, text="Удалить", command=self._delete, bg="#2a3a4f", fg="#ffb3a7",
                  relief="flat").pack(side="left")

    # ---------- окно редактирования ----------
    def _window_alive(self):
        try:
            return self.window is not None and bool(self.window.winfo_exists())
        except Exception:
            return False

    def _open_window(self):
        if self._window_alive():
            self.window.deiconify()
            self.window.lift()
        else:
            self._build_window()
        if self._save_status is not None:
            self._save_status.configure(text="")
        self._selected_template_name = None
        if self.template_combo is not None:
            self.template_combo.set("")
        if self.template_name_var is not None:
            # По умолчанию имя шаблона = имя диапазона (удобная заготовка, редактируемо).
            self.template_name_var.set(self.current.get("name", "") if self.current else "")
        self._load_fields()
        self._update_swatch()
        self._draw_preview()
        entry = self.entries.get(RANGE_FIELDS[0][0])
        if entry is not None:
            entry.focus_set()
            entry.icursor("end")

    def _field_row(self, parent, key, label, kind):
        tk = self._tk
        row = tk.Frame(parent, bg=BG)
        row.pack(fill="x", pady=2)
        var = tk.StringVar()
        entry = tk.Entry(row, textvariable=var, width=8, bg=ENTRY_BG, fg=FG,
                         insertbackground=FG, relief="flat", justify="right")
        entry.pack(side="right")
        tk.Label(row, text=label, bg=BG, fg=FG, anchor="w").pack(
            side="left", fill="x", expand=True)
        entry.bind("<Return>", lambda _e, k=key, kd=kind: self._on_edit(k, kd))
        entry.bind("<FocusOut>", lambda _e, k=key, kd=kind: self._on_edit(k, kd))
        self.vars[key] = var
        self.entries[key] = entry

    def _build_template_combo(self, parent):
        """Выпадающий список шаблонов (ttk.Combobox) с тёмным оформлением и прокруткой."""
        from tkinter import ttk
        style = ttk.Style(self.window)
        try:
            style.theme_use(style.theme_use())  # не меняем тему, только настраиваем стиль
        except Exception:  # noqa: BLE001
            pass
        style.configure("Sig.TCombobox", fieldbackground=ENTRY_BG, background=ENTRY_BG,
                        foreground=FG, arrowcolor=FG, bordercolor="#334155", relief="flat")
        style.map("Sig.TCombobox",
                  fieldbackground=[("readonly", ENTRY_BG)],
                  foreground=[("readonly", FG)],
                  selectbackground=[("readonly", ENTRY_BG)],
                  selectforeground=[("readonly", FG)])
        # Цвета самого выпадающего перечня (это Tk Listbox).
        for option, value in (("*TCombobox*Listbox.background", ENTRY_BG),
                              ("*TCombobox*Listbox.foreground", FG),
                              ("*TCombobox*Listbox.selectBackground", "#39506b"),
                              ("*TCombobox*Listbox.selectForeground", FG)):
            self.window.option_add(option, value)
        self.template_combo = ttk.Combobox(parent, state="readonly", style="Sig.TCombobox",
                                           height=12)
        self.template_combo.pack(fill="x")
        self.template_combo.bind("<<ComboboxSelected>>", lambda _e: self._on_template_select())

    def _build_window(self):
        tk = self._tk
        self.vars = {}
        self.entries = {}
        self.window = tk.Toplevel(self._parent.winfo_toplevel())
        self.window.title("Диапазон и сигнатура")
        self.window.configure(bg=BG)
        self.window.geometry("980x560")
        # Закрытие окна не разрушает редактор — просто прячем.
        self.window.protocol("WM_DELETE_WINDOW", self.window.withdraw)

        # Нижняя панель: выбор цвета и обе кнопки «Сохранить» в один ряд.
        bottom = tk.Frame(self.window, bg=BG)
        bottom.pack(side="bottom", fill="x", padx=10, pady=(4, 10))
        self._save_status = tk.Label(bottom, text="", bg=BG, fg="#ffb3a7", anchor="w")
        self._save_status.pack(side="top", fill="x", pady=(0, 4))
        row = tk.Frame(bottom, bg=BG)
        row.pack(side="top", fill="x")
        tk.Label(row, text="Цвет закраски:", bg=BG, fg=FG).pack(side="left")
        self._swatch = tk.Button(row, text="  Выбрать  ", command=self._pick_color,
                                 relief="flat", bg=sig.DEFAULT_RANGE_COLOR, fg="#101722",
                                 activebackground=sig.DEFAULT_RANGE_COLOR)
        self._swatch.pack(side="left", padx=(4, 0))
        tk.Button(row, text="Сохранить как шаблон", command=self._save_template,
                  bg="#2a3a4f", fg="#ffd479", relief="flat").pack(side="left", padx=(16, 8))
        tk.Button(row, text="Сохранить диапазон", command=self._save, bg="#1f5c3a",
                  fg=ACCENT, relief="flat", font=("TkDefaultFont", 10, "bold")).pack(side="left")

        main = tk.Frame(self.window, bg=BG)
        main.pack(side="top", fill="both", expand=True, padx=10, pady=(10, 0))
        left = tk.Frame(main, bg=BG, width=250)
        left.pack(side="left", fill="y", padx=(0, 10))
        left.pack_propagate(False)
        middle = tk.Frame(main, bg=BG, width=280)
        middle.pack(side="left", fill="y", padx=(0, 10))
        middle.pack_propagate(False)
        right = tk.Frame(main, bg=BG)
        right.pack(side="left", fill="both", expand=True)

        # Левая колонка: имя, границы частот и выпадающий список шаблонов.
        for key, label, kind in RANGE_FIELDS[:3]:
            self._field_row(left, key, label, kind)
        tk.Label(left, text="Шаблон (выбрать — показать параметры)", bg=BG, fg=ACCENT,
                 font=("TkDefaultFont", 9, "bold")).pack(fill="x", pady=(14, 2))
        self._build_template_combo(left)
        tk.Button(left, text="＋ Новый шаблон", command=self._new_template, bg="#2a3a4f",
                  fg=ACCENT, relief="flat").pack(fill="x", pady=(4, 0))

        # Средняя колонка: имя шаблона (редактируемое) + параметры сигнатуры.
        name_row = tk.Frame(middle, bg=BG)
        name_row.pack(fill="x", pady=(0, 2))
        self.template_name_var = tk.StringVar()
        tk.Label(name_row, text="Имя шаблона", bg=BG, fg=FG, anchor="w").pack(
            side="left", fill="x", expand=True)
        self._template_name_entry = tk.Entry(name_row, textvariable=self.template_name_var,
                                             width=12, bg=ENTRY_BG, fg=FG, insertbackground=FG,
                                             relief="flat", justify="right")
        self._template_name_entry.pack(side="right")
        tk.Label(middle, text="Параметры сигнала", bg=BG, fg=ACCENT,
                 font=("TkDefaultFont", 10, "bold")).pack(fill="x", pady=(6, 4))
        for key, label, kind in RANGE_FIELDS[3:]:
            self._field_row(middle, key, label, kind)

        # Правая колонка: как будет выглядеть сигнал.
        tk.Label(right, text="Как будет выглядеть сигнал", bg=BG, fg=ACCENT,
                 font=("TkDefaultFont", 10, "bold")).pack(fill="x")
        self._build_preview(right)
        self._refresh_templates()

    def _build_preview(self, parent):
        from matplotlib.figure import Figure
        from matplotlib.backends.backend_tkagg import FigureCanvasTkAgg
        self._figure = Figure(figsize=(4.2, 3.2), facecolor=BG)
        self._ax = self._figure.add_axes((0.14, 0.14, 0.82, 0.80))
        self._canvas = FigureCanvasTkAgg(self._figure, master=parent)
        self._canvas.get_tk_widget().pack(fill="both", expand=True, padx=10, pady=(2, 10))

    # ---------- данные ----------
    def _ordered(self):
        return sig.sort_ranges(self.settings["signatures"])

    def _refresh_list(self):
        self.listbox.delete(0, "end")
        for item in self._ordered():
            self.listbox.insert("end", f"{item['from_mhz']:g}–{item['to_mhz']:g} МГц  {item['name']}")
        if self.current in self.settings["signatures"]:
            idx = self._ordered().index(self.current)
            self.listbox.selection_clear(0, "end")
            self.listbox.selection_set(idx)
        if self._window_alive():
            self._load_fields()
            self._update_swatch()
            self._draw_preview()

    def _load_fields(self):
        if not self.vars:
            return
        self._suppress = True
        try:
            for key, _label, kind in RANGE_FIELDS:
                value = self.current.get(key) if self.current else None
                if value is None:
                    self.vars[key].set("" if kind == "opt_float" else ("∞" if self.current else ""))
                elif kind == "str":
                    self.vars[key].set(str(value))
                else:
                    self.vars[key].set(f"{value:g}")
        finally:
            self._suppress = False

    def _update_swatch(self):
        if self._swatch is None:
            return
        color = (self.current or {}).get("color", sig.DEFAULT_RANGE_COLOR)
        state = "normal" if self.current else "disabled"
        self._swatch.configure(bg=color, activebackground=color, state=state)

    def _commit(self):
        """Нормализовать на месте (сохраняя ссылки), пересортировать, применить, сохранить."""
        for item in self.settings["signatures"]:
            normalized = sig.normalize_range(item)
            if normalized is not None:
                item.update(normalized)
        self.settings["signatures"].sort(key=lambda r: r["from_mhz"])
        self.on_change("signatures", None)
        self._refresh_list()

    # ---------- обработчики ----------
    def _on_select(self):
        selection = self.listbox.curselection()
        if selection:
            self.current = self._ordered()[selection[0]]
            if self._window_alive():
                self._load_fields()
                self._update_swatch()
                self._draw_preview()

    def _on_edit(self, key, kind):
        if self._suppress or self.current is None:
            return
        ok, value = parse_value(kind, self.vars[key].get())
        if not ok:
            self._load_fields()
            return
        self.current[key] = value
        if self._is_new:
            self._draw_preview()      # черновик: в список не добавляем до «Сохранить»
        else:
            self._commit()

    def _pick_color(self):
        if self.current is None:
            return
        from tkinter import colorchooser
        initial = self.current.get("color", sig.DEFAULT_RANGE_COLOR)
        chosen = colorchooser.askcolor(color=initial, parent=self.window, title="Цвет закраски")
        if chosen and chosen[1]:
            self.current["color"] = chosen[1]
            self._update_swatch()
            if self._is_new:
                self._draw_preview()
            else:
                self._commit()

    def _collect_fields(self):
        """Считать значения из всех полей в self.current (на случай, если FocusOut не сработал)."""
        if self.current is None:
            return
        for key, _label, kind in RANGE_FIELDS:
            ok, value = parse_value(kind, self.vars[key].get())
            if ok:
                self.current[key] = value

    def _save(self):
        """Добавить черновик в список (или зафиксировать правки) после проверки частот."""
        if self.current is None:
            return
        self._collect_fields()
        normalized = sig.normalize_range(self.current)
        if normalized is None:
            self._save_status.configure(text="Проверьте частоты и параметры (От < До).")
            return
        self.current.update(normalized)
        if self._is_new:
            self.settings["signatures"].append(self.current)
            self._is_new = False
        self._save_status.configure(text="")
        self._commit()

    def _add(self):
        """Открыть окно с новым черновиком; в список он попадёт только по «Сохранить»."""
        self.current = sig.default_range()
        self._is_new = True
        self._open_window()

    def _edit(self):
        """Открыть окно редактирования для выделенного диапазона."""
        selection = self.listbox.curselection()
        if selection:
            self.current = self._ordered()[selection[0]]
            self._is_new = False
        if self.current is None or (not self._is_new
                                    and self.current not in self.settings["signatures"]):
            return
        self._open_window()

    def _delete(self):
        if self.current in self.settings["signatures"]:
            self.settings["signatures"].remove(self.current)
            self.current = None
            self._commit()

    def _all_templates(self):
        # Свой шаблон с тем же именем перекрывает встроенный (без дублей в списке).
        custom = list(self.settings["signature_templates"])
        custom_names = {t["name"] for t in custom}
        builtins = [t for t in sig.BUILTIN_TEMPLATES if t["name"] not in custom_names]
        return builtins + custom

    def _refresh_templates(self):
        if self.template_combo is None:
            return
        self._template_cache = self._all_templates()
        self.template_combo["values"] = [t["name"] for t in self._template_cache]

    def _on_template_select(self):
        """Выбор шаблона — показать его параметры в полях и предпросмотре."""
        index = self.template_combo.current()
        if index < 0 or index >= len(self._template_cache) or self.current is None:
            return
        template = self._template_cache[index]
        self._selected_template_name = template["name"]
        if self.template_name_var is not None:
            self.template_name_var.set(template["name"])  # имя шаблона — в редактируемое поле
        for key, _label, _kind, _b in sig.SIGNATURE_FIELDS:
            self.current[key] = template[key]
        self._load_fields()
        if self._is_new:
            self._draw_preview()
        else:
            self._commit()

    def _new_template(self):
        """Подготовить ввод нового шаблона: снять выбор, очистить имя, навести фокус."""
        self._selected_template_name = None
        if self.template_combo is not None:
            self.template_combo.set("")
        if self.template_name_var is not None:
            self.template_name_var.set("")
        if self._template_name_entry is not None:
            self._template_name_entry.focus_set()
        if self._save_status is not None:
            self._save_status.configure(
                text="Введите имя шаблона и параметры, затем «Сохранить как шаблон».")

    def _save_template(self):
        """Сохранить параметры как шаблон под именем из поля «Имя шаблона» (с переименованием)."""
        if self.current is None:
            return
        self._collect_fields()
        signature = sig.normalize_signature(self.current)
        if signature is None:
            if self._save_status is not None:
                self._save_status.configure(text="Шаблон не сохранён: проверьте параметры сигнала.")
            return
        name = (self.template_name_var.get().strip() if self.template_name_var else "") \
            or (self.current.get("name") or "Шаблон")
        # Удаляем одноимённый и ранее выбранный (если имя изменили — это переименование).
        drop = {name}
        if self._selected_template_name:
            drop.add(self._selected_template_name)
        templates = [t for t in self.settings["signature_templates"] if t["name"] not in drop]
        templates.append({"name": name, **signature})
        self.settings["signature_templates"] = templates
        self._selected_template_name = name
        if self._save_status is not None:
            self._save_status.configure(text=f"Шаблон «{name}» сохранён.")
        self.on_change("signature_templates", None)
        self._refresh_templates()
        self.template_combo.set(name)

    # ---------- предпросмотр ----------
    def _draw_preview(self):
        if self._ax is None:
            return
        ax = self._ax
        ax.clear()
        ax.set_facecolor("#151f2d")
        ax.tick_params(colors=FG, labelsize=8)
        for spine in ax.spines.values():
            spine.set_color("#334155")
        ax.set_xlabel("ширина, кГц", color=FG, fontsize=8)
        ax.set_ylabel("над полкой, дБ", color=FG, fontsize=8)
        signature = sig.normalize_signature(self.current) if self.current else None
        if signature is None:
            ax.text(0.5, 0.5, "нет диапазона", ha="center", va="center",
                    color=GREY, transform=ax.transAxes, fontsize=9)
            self._canvas.draw_idle()
            return
        import numpy as np
        zone = (self.current or {}).get("color", sig.DEFAULT_RANGE_COLOR)
        w0, w1 = signature["width_min_khz"], signature["width_max_khz"]
        peak = signature["min_peak_db"]
        min_level = signature["min_level_db"]
        top = signature["max_level_db"] if signature["max_level_db"] is not None else peak + 12
        ymax = max(top, peak) * 1.15 + 2
        xmax = max(w1 * 1.3, w1 + 5)
        center = xmax / 2.0
        # Зона допустимого сигнала: ширина [w0,w1] × уровень [min_level, top].
        ax.axhline(peak, color=ACCENT, lw=0.8, ls=(0, (4, 3)))
        ax.text(xmax * 0.02, peak, "пик ≥", color=ACCENT, fontsize=7, va="bottom")
        ax.add_patch(_rect(w0, min_level, w1 - w0, top - min_level, zone))
        if signature["max_level_db"] is not None:
            ax.axhline(top, color=ACCENT, lw=0.8, ls=(0, (1, 2)))
        # Полукривая сигнала: колокол с пиком и шириной wsig на уровне min_level.
        wsig = 0.5 * (w0 + w1)
        if peak > min_level > 0 and wsig > 0:
            sigma = (wsig / 2.0) / np.sqrt(2.0 * np.log(peak / min_level))
        else:
            sigma = max(wsig, xmax * 0.1) / 2.355
        sigma = max(sigma, xmax * 0.01)
        x = np.linspace(0, xmax, 240)
        curve = peak * np.exp(-((x - center) ** 2) / (2.0 * sigma ** 2))
        ax.fill_between(x, 0, curve, color=zone, alpha=0.18, zorder=2)
        ax.plot(x, curve, color=zone, lw=1.8, zorder=3)
        ax.set_xlim(0, xmax)
        ax.set_ylim(0, ymax)
        self._canvas.draw_idle()


def _rect(x, y, w, h, color):
    from matplotlib.patches import Rectangle
    return Rectangle((x, y), w, h, facecolor=color, edgecolor=color, alpha=0.25,
                     hatch="////", linewidth=0.8)
