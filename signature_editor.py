"""Редактор диапазонов и критериев детекции (Tk).

В правой панели — список диапазонов и кнопки. По «+ Диапазон»/«Редактировать»
открывается окно. Детекция диапазона задаётся НАБОРОМ независимых критериев
(порог пика, ширина над полкой, ширина по x-дБ SM.328, занимаемая β% SM.328):
каждый критерий включается своей галочкой и настраивается отдельно; сигнал «свой»,
если проходит ВСЕ включённые критерии (И). Шаблоны — это пресеты набора критериев.
"""

import signatures as sig

BG = "#0d141c"
FG = "#d9e3ef"
ACCENT = "#83e6b7"
GREY = "#7c8794"
ENTRY_BG = "#1b2a3d"

# Критерии детекции: (заголовок, [(ключ, подпись, тип)], ключи-признаки включения, значения по умолчанию).
# Критерий считается включённым, если ВСЕ его enable-ключи заданы (не пусто).
CRITERIA = [
    ("Порог пика",
     [("min_peak_db", "Пик над полкой ≥, дБ", "opt_float"),
      ("max_level_db", "Пик ≤, дБ (пусто = ∞)", "opt_float")],
     ["min_peak_db"],
     {"min_peak_db": 10.0}),
    ("Ширина над полкой",
     [("width_min_khz", "Ширина от, кГц", "opt_float"),
      ("width_max_khz", "Ширина до, кГц", "opt_float"),
      ("min_level_db", "на уровне ≥, дБ над полкой", "opt_float")],
     ["width_min_khz", "width_max_khz"],
     {"width_min_khz": 60.0, "width_max_khz": 600.0, "min_level_db": 3.0}),
    ("Ширина по x-дБ (SM.328)",
     [("xdb_level_db", "уровень −x от пика, дБ", "opt_float"),
      ("xdb_min_khz", "Ширина от, кГц", "opt_float"),
      ("xdb_max_khz", "Ширина до, кГц", "opt_float")],
     ["xdb_level_db"],
     {"xdb_level_db": 10.0, "xdb_min_khz": 60.0, "xdb_max_khz": 400.0}),
    ("Занимаемая полоса β% (SM.328)",
     [("occupied_beta_percent", "β, %", "opt_float"),
      ("occupied_min_khz", "Ширина от, кГц", "opt_float"),
      ("occupied_max_khz", "Ширина до, кГц", "opt_float")],
     ["occupied_beta_percent"],
     {"occupied_beta_percent": 1.0, "occupied_min_khz": 60.0, "occupied_max_khz": 400.0}),
]

HEAD_FIELDS = [("name", "Имя", "str"), ("from_mhz", "От, МГц", "float"),
               ("to_mhz", "До, МГц", "float")]
# Все ключи параметров сигнатуры (для копирования пресета и очистки).
SIGNATURE_KEYS = [k for k, _l, _t, _b in sig.SIGNATURE_FIELDS + sig.SM328_FIELDS]
# Все редактируемые поля (имя/частоты + все параметры критериев).
ALL_FIELDS = HEAD_FIELDS + [(k, label, kind) for _title, fields, _e, _d in CRITERIA
                            for (k, label, kind) in fields]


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
        self.on_change = on_change
        self.current = None          # редактируемый диапазон (ссылка на dict)
        self._is_new = False         # True = черновик, ещё не добавленный в список
        self.vars = {}
        self.entries = {}
        self.criterion_vars = {}     # заголовок критерия -> BooleanVar (включён)
        self.filter_vars = {}        # имя шаблона -> BooleanVar (отмечен как фильтр)
        self._filter_body = None
        self._graph_entries = {}     # поля ввода, наложенные на график
        self._suppress = False
        self.window = None
        self._ax = None
        self._swatch = None
        self._summary = None
        self._save_status = None
        self.template_name_var = None
        self._template_cache = []
        self._build_panel(parent)
        self._refresh_list()

    # ---------- боковая панель (список диапазонов + кнопки) ----------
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

    # ---------- окно ----------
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
        if self.template_name_var is not None:
            self.template_name_var.set(self.current.get("name", "") if self.current else "")
        self._load_fields()
        self._sync_criteria()
        self._sync_filter_checks()
        self._update_swatch()
        self._draw_preview()
        # Канва получает реальный размер только после раскладки Tk — пересчитаем поля позже.
        self.window.after(120, self._draw_preview)
        self.window.after(400, self._draw_preview)
        entry = self.entries.get(HEAD_FIELDS[0][0])
        if entry is not None:
            entry.focus_set()
            entry.icursor("end")

    def _field_row(self, parent, key, label, kind, indent=16):
        tk = self._tk
        row = tk.Frame(parent, bg=BG)
        row.pack(fill="x", pady=1, padx=(indent, 0))
        var = tk.StringVar()
        entry = tk.Entry(row, textvariable=var, width=8, bg=ENTRY_BG, fg=FG,
                         insertbackground=FG, relief="flat", justify="right")
        entry.pack(side="right")
        tk.Label(row, text=label, bg=BG, fg=FG, anchor="w").pack(side="left", fill="x", expand=True)
        entry.bind("<Return>", lambda _e, k=key, kd=kind: self._on_edit(k, kd))
        entry.bind("<FocusOut>", lambda _e, k=key, kd=kind: self._on_edit(k, kd))
        self.vars[key] = var
        self.entries[key] = entry

    def _build_window(self):
        tk = self._tk
        self.vars, self.entries, self.criterion_vars = {}, {}, {}
        self.window = tk.Toplevel(self._parent.winfo_toplevel())
        self.window.title("Диапазон и критерии детекции")
        self.window.configure(bg=BG)
        self.window.geometry("1520x880")
        self.window.protocol("WM_DELETE_WINDOW", self.window.withdraw)

        # Нижняя панель: цвет + сохранить-пресет + сохранить-диапазон в один ряд.
        bottom = tk.Frame(self.window, bg=BG)
        bottom.pack(side="bottom", fill="x", padx=10, pady=(4, 10))
        self._save_status = tk.Label(bottom, text="", bg=BG, fg="#ffb3a7", anchor="w")
        self._save_status.pack(side="top", fill="x", pady=(0, 4))
        row = tk.Frame(bottom, bg=BG)
        row.pack(side="top", fill="x")
        tk.Label(row, text="Цвет закраски:", bg=BG, fg=FG).pack(side="left")
        self._swatch = tk.Button(row, text="  Выбрать  ", command=self._pick_color, relief="flat",
                                 bg=sig.DEFAULT_RANGE_COLOR, fg="#101722",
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
        middle = tk.Frame(main, bg=BG, width=320)
        middle.pack(side="left", fill="y", padx=(0, 10))
        middle.pack_propagate(False)
        right = tk.Frame(main, bg=BG)
        right.pack(side="left", fill="both", expand=True)

        # Левая колонка: имя/частоты + список фильтров (чекбоксы) + имя шаблона.
        for key, label, kind in HEAD_FIELDS:
            self._field_row(left, key, label, kind, indent=0)
        tk.Label(left, text="Фильтры диапазона (отметьте нужные)", bg=BG, fg=ACCENT,
                 font=("TkDefaultFont", 9, "bold")).pack(fill="x", pady=(14, 0))
        tk.Label(left, text="сигнал «свой», если подходит под любой отмеченный (ИЛИ);\n"
                           "✎ — показать критерии фильтра в центре",
                 bg=BG, fg=GREY, anchor="w", justify="left", wraplength=240).pack(
            fill="x", pady=(0, 2))
        self._build_filter_checklist(left)
        name_row = tk.Frame(left, bg=BG)
        name_row.pack(fill="x", pady=(8, 2))
        self.template_name_var = tk.StringVar()
        tk.Label(name_row, text="Имя шаблона", bg=BG, fg=FG, anchor="w").pack(
            side="left", fill="x", expand=True)
        tk.Entry(name_row, textvariable=self.template_name_var, width=10, bg=ENTRY_BG, fg=FG,
                 insertbackground=FG, relief="flat", justify="right").pack(side="right")

        # Средняя колонка: критерии детекции отдельными включаемыми блоками.
        tk.Label(middle, text="Критерии детекции (включите нужные, И)", bg=BG, fg=ACCENT,
                 font=("TkDefaultFont", 10, "bold")).pack(fill="x", pady=(0, 2))
        for title, fields, _enable, _defaults in CRITERIA:
            var = tk.BooleanVar(value=False)
            var.trace_add("write", lambda *_a, t=title: self._on_toggle(t))
            tk.Checkbutton(middle, text=title, variable=var, bg=BG, fg=ACCENT, selectcolor=ENTRY_BG,
                           activebackground=BG, activeforeground=ACCENT, anchor="w",
                           highlightthickness=0, bd=0, font=("TkDefaultFont", 9, "bold")).pack(
                fill="x", pady=(8, 0))
            self.criterion_vars[title] = var
            for key, label, kind in fields:
                self._field_row(middle, key, label, kind)

        # Правая колонка: сводка фильтра (human) + предпросмотр формы сигнала.
        tk.Label(right, text="Как будет выглядеть сигнал", bg=BG, fg=ACCENT,
                 font=("TkDefaultFont", 10, "bold")).pack(fill="x")
        self._summary = tk.Label(right, text="", bg="#151f2d", fg=FG, anchor="w", justify="left",
                                 wraplength=360, padx=8, pady=6, font=("TkDefaultFont", 9))
        self._summary.pack(fill="x", pady=(2, 4))
        self._build_preview(right)
        self._refresh_templates()

    def _build_filter_checklist(self, parent):
        """Прокручиваемый список всех шаблонов-фильтров с чекбоксами и кнопкой ✎."""
        tk = self._tk
        wrap = tk.Frame(parent, bg=BG)
        wrap.pack(fill="both", expand=True)
        canvas = tk.Canvas(wrap, bg=BG, highlightthickness=0, width=230)
        scroll = tk.Scrollbar(wrap, orient="vertical", command=canvas.yview)
        self._filter_body = tk.Frame(canvas, bg=BG)
        window = canvas.create_window((0, 0), window=self._filter_body, anchor="nw")
        self._filter_body.bind("<Configure>",
                               lambda _e: canvas.configure(scrollregion=canvas.bbox("all")))
        canvas.bind("<Configure>", lambda e: canvas.itemconfigure(window, width=e.width))
        canvas.configure(yscrollcommand=scroll.set)
        scroll.pack(side="right", fill="y")
        canvas.pack(side="left", fill="both", expand=True)
        for widget in (canvas, self._filter_body):
            widget.bind("<MouseWheel>",
                        lambda e, c=canvas: c.yview_scroll(-1 if e.delta > 0 else 1, "units"))

    def _build_preview(self, parent):
        from matplotlib.figure import Figure
        from matplotlib.backends.backend_tkagg import FigureCanvasTkAgg
        self._figure = Figure(figsize=(5.4, 3.8), facecolor=BG)
        self._ax = self._figure.add_axes((0.11, 0.13, 0.86, 0.82))
        self._canvas = FigureCanvasTkAgg(self._figure, master=parent)
        widget = self._canvas.get_tk_widget()
        widget.pack(fill="both", expand=True, padx=10, pady=(2, 10))
        self._graph_entries = {}       # key -> Entry, наложенные на канву графика
        widget.bind("<Configure>", lambda _e: self._draw_preview())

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
            self._sync_criteria()
            self._sync_filter_checks()
            self._update_swatch()
            self._draw_preview()

    def _load_fields(self):
        if not self.vars:
            return
        self._suppress = True
        try:
            for key, _label, kind in ALL_FIELDS:
                if key not in self.vars:
                    continue
                value = self.current.get(key) if self.current else None
                if value is None:
                    self.vars[key].set("")
                elif kind == "str":
                    self.vars[key].set(str(value))
                else:
                    self.vars[key].set(f"{value:g}")
        finally:
            self._suppress = False

    def _criterion_enabled(self, enable_keys):
        return bool(self.current) and all(self.current.get(k) is not None for k in enable_keys)

    def _sync_criteria(self):
        """Выставить галочки критериев по текущим значениям (без колбэков)."""
        self._suppress = True
        try:
            for title, _fields, enable, _defaults in CRITERIA:
                if title in self.criterion_vars:
                    self.criterion_vars[title].set(self._criterion_enabled(enable))
        finally:
            self._suppress = False

    def _update_swatch(self):
        if self._swatch is None:
            return
        color = (self.current or {}).get("color", sig.DEFAULT_RANGE_COLOR)
        self._swatch.configure(bg=color, activebackground=color,
                               state="normal" if self.current else "disabled")

    def _commit(self):
        for item in self.settings["signatures"]:
            normalized = sig.normalize_range(item)
            if normalized is not None:
                item.update(normalized)
        self.settings["signatures"].sort(key=lambda r: r["from_mhz"])
        self.on_change("signatures", None)
        self._refresh_list()

    def _after_change(self):
        if self._is_new:
            self._sync_criteria()
            self._load_fields()
            self._draw_preview()
        else:
            self._commit()

    # ---------- обработчики ----------
    def _on_select(self):
        selection = self.listbox.curselection()
        if selection:
            self.current = self._ordered()[selection[0]]
            if self._window_alive():
                self._load_fields()
                self._sync_criteria()
                self._sync_filter_checks()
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
        self._after_change()

    def _on_toggle(self, title):
        if self._suppress or self.current is None:
            return
        block = next(c for c in CRITERIA if c[0] == title)
        _title, fields, _enable, defaults = block
        on = self.criterion_vars[title].get()
        for key, _label, _kind in fields:
            if on:
                if self.current.get(key) is None and key in defaults:
                    self.current[key] = defaults[key]
            else:
                self.current[key] = None
        self._after_change()

    def _pick_color(self):
        if self.current is None:
            return
        from tkinter import colorchooser
        chosen = colorchooser.askcolor(color=self.current.get("color", sig.DEFAULT_RANGE_COLOR),
                                       parent=self.window, title="Цвет закраски")
        if chosen and chosen[1]:
            self.current["color"] = chosen[1]
            self._update_swatch()
            self._after_change()

    def _collect_fields(self):
        if self.current is None:
            return
        for key, _label, kind in ALL_FIELDS:
            if key not in self.vars:
                continue
            ok, value = parse_value(kind, self.vars[key].get())
            if ok:
                self.current[key] = value

    def _save(self):
        if self.current is None:
            return
        self._collect_fields()
        self.current["filters"] = [n for n, v in self.filter_vars.items() if v.get()]
        normalized = sig.normalize_range(self.current)
        if normalized is None:
            self._save_status.configure(text="Проверьте частоты и параметры (От < До).")
            return
        self.current.update(normalized)
        if self._is_new:
            self.settings["signatures"].append(self.current)
            self._is_new = False
        self._save_status.configure(text="Диапазон сохранён.")
        self._commit()

    def _add(self):
        self.current = sig.default_range()
        self._is_new = True
        self._open_window()

    def _edit(self):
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

    # ---------- пресеты (шаблоны) ----------
    def _all_templates(self):
        custom = list(self.settings["signature_templates"])
        custom_names = {t["name"] for t in custom}
        builtins = [t for t in sig.BUILTIN_TEMPLATES if t["name"] not in custom_names]
        return builtins + custom

    def _refresh_templates(self):
        """Построить чекбоксы всех шаблонов-фильтров (встроенные + свои) + кнопка ✎."""
        if self._filter_body is None:
            return
        tk = self._tk
        self._template_cache = self._all_templates()
        checked = set((self.current or {}).get("filters") or [])
        for child in self._filter_body.winfo_children():
            child.destroy()
        self.filter_vars = {}
        for template in self._template_cache:
            name = template["name"]
            row = tk.Frame(self._filter_body, bg=BG)
            row.pack(fill="x", pady=1)
            var = tk.BooleanVar(value=name in checked)
            var.trace_add("write", lambda *_a, n=name: self._on_filter_toggle(n))
            tk.Checkbutton(row, text=name, variable=var, bg=BG, fg=FG, selectcolor=ENTRY_BG,
                           activebackground=BG, activeforeground=FG, anchor="w",
                           highlightthickness=0, bd=0).pack(side="left", fill="x", expand=True)
            tk.Button(row, text="✎", command=lambda t=template: self._load_template_to_fields(t),
                      bg="#2a3a4f", fg=FG, relief="flat", padx=4).pack(side="right")
            self.filter_vars[name] = var

    def _sync_filter_checks(self):
        checked = set((self.current or {}).get("filters") or [])
        self._suppress = True
        try:
            for name, var in self.filter_vars.items():
                var.set(name in checked)
        finally:
            self._suppress = False

    def _on_filter_toggle(self, name):
        if self._suppress or self.current is None:
            return
        self.current["filters"] = [n for n, v in self.filter_vars.items() if v.get()]
        self._after_change()

    def _load_template_to_fields(self, template):
        """Показать критерии шаблона в блоках (для просмотра/правки/пересохранения)."""
        if self.current is None:
            return
        for key in SIGNATURE_KEYS:
            self.current[key] = template.get(key)
        if self.template_name_var is not None:
            self.template_name_var.set(template["name"])
        self._sync_criteria()
        self._load_fields()
        self._after_change()

    def _save_template(self):
        if self.current is None:
            return
        self._collect_fields()
        signature = sig.normalize_signature(self.current)
        if signature is None:
            if self._save_status is not None:
                self._save_status.configure(text="Шаблон не сохранён: проверьте параметры.")
            return
        name = (self.template_name_var.get().strip() if self.template_name_var else "") \
            or (self.current.get("name") or "Шаблон")
        templates = [t for t in self.settings["signature_templates"] if t["name"] != name]
        templates.append({"name": name, **signature})
        self.settings["signature_templates"] = templates
        if self._save_status is not None:
            self._save_status.configure(text=f"Шаблон «{name}» сохранён.")
        self.on_change("signature_templates", None)
        self._refresh_templates()

    # ---------- сводка и предпросмотр ----------
    @staticmethod
    def _summary_text(s):
        def g(x):
            return "∞" if x is None else f"{x:g}"
        parts = []
        if s.get("min_peak_db") is not None:
            parts.append(f"пик ≥ {s['min_peak_db']:g} дБ")
        if s.get("max_level_db") is not None:
            parts.append(f"пик ≤ {s['max_level_db']:g} дБ")
        if s.get("width_min_khz") is not None and s.get("width_max_khz") is not None:
            parts.append(f"ширина {g(s['width_min_khz'])}–{g(s['width_max_khz'])} кГц "
                         f"на ≥ {g(s.get('min_level_db') or 0)} дБ над полкой")
        if s.get("xdb_level_db") is not None:
            parts.append(f"ширина по −{s['xdb_level_db']:g} дБ: "
                         f"{g(s.get('xdb_min_khz'))}–{g(s.get('xdb_max_khz'))} кГц")
        if s.get("occupied_beta_percent") is not None:
            parts.append(f"занимаемая {s['occupied_beta_percent']:g}%: "
                         f"{g(s.get('occupied_min_khz'))}–{g(s.get('occupied_max_khz'))} кГц")
        return "Включённые критерии: " + ("; ".join(parts) + "." if parts
                                          else "нет (сигнал всегда «свой»).")

    _PREVIEW_PALETTE = ("#4cc9f0", "#f4b559", "#83e6b7", "#ff6b9d", "#b088f9", "#ffd479")

    def _preview_signatures(self):
        """Что показывать: отмеченные фильтры (имя, сигнатура) либо критерии диапазона."""
        if self.current is None:
            return []
        filters = self.current.get("filters") or []
        if filters:
            library = sig.template_map(self.settings["signature_templates"])
            items = []
            for name in filters:
                resolved = sig.normalize_signature(library.get(name)) if name in library else None
                if resolved is not None:
                    items.append((name, resolved))
            return items
        own = sig.normalize_signature(self.current)
        return [(self.current.get("name", "критерии"), own)] if own is not None else []

    def _update_summary(self):
        if self._summary is None:
            return
        items = self._preview_signatures()
        if not items:
            self._summary.configure(text="Нет диапазона / критериев.")
            return
        if self.current and (self.current.get("filters") or []):
            lines = [f"{name}: {self._summary_text(s)}" for name, s in items]
        else:
            lines = [self._summary_text(items[0][1])]
        self._summary.configure(text="\n".join(lines))

    def _preview_params(self, s):
        """Представительные (ширина0, ширина1, пик, уровень) из включённых критериев."""
        peak = s.get("min_peak_db") or 12.0
        level = s.get("min_level_db") or 3.0
        if s.get("width_min_khz") is not None and s.get("width_max_khz") is not None:
            return s["width_min_khz"], s["width_max_khz"], peak, level
        if s.get("xdb_level_db") is not None and (s.get("xdb_min_khz") or s.get("xdb_max_khz")):
            return (s.get("xdb_min_khz") or 0.0, s.get("xdb_max_khz") or (s.get("xdb_min_khz") or 0) + 50,
                    peak, max(0.0, peak - s["xdb_level_db"]))
        if s.get("occupied_beta_percent") is not None and (s.get("occupied_min_khz") or s.get("occupied_max_khz")):
            return (s.get("occupied_min_khz") or 0.0,
                    s.get("occupied_max_khz") or (s.get("occupied_min_khz") or 0) + 50, peak, level)
        return None

    def _draw_preview(self):
        self._update_summary()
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
        items = self._preview_signatures()
        filters_mode = bool(self.current and (self.current.get("filters") or [])) and len(items) > 1
        positions = []
        if filters_mode:
            self._draw_overlay(ax, items)
        elif items:
            positions = self._draw_annotated(ax, items[0][1])
        else:
            ax.text(0.5, 0.5, "нет диапазона / критериев", ha="center", va="center",
                    color=GREY, transform=ax.transAxes, fontsize=9)
        self._canvas.draw()
        self._place_graph_entries(positions)

    def _draw_overlay(self, ax, items):
        """Несколько фильтров (ИЛИ) — наложение форм с легендой."""
        import numpy as np
        drawn = [(name, s, self._preview_params(s)) for name, s in items]
        drawn = [(name, s, p) for name, s, p in drawn if p is not None]
        if not drawn:
            ax.text(0.5, 0.5, "нет критериев с шириной", ha="center", va="center",
                    color=GREY, transform=ax.transAxes, fontsize=9)
            return
        xmax = max(max(p[1] * 1.3, p[1] + 5) for _n, _s, p in drawn)
        ymax = max(max((s.get("max_level_db") or p[2] + 12), p[2]) for _n, s, p in drawn) * 1.15 + 2
        center = xmax / 2.0
        x = np.linspace(0, xmax, 240)
        for index, (name, s, (w0, w1, peak, level)) in enumerate(drawn):
            color = self._PREVIEW_PALETTE[index % len(self._PREVIEW_PALETTE)]
            top = s.get("max_level_db") or (peak + 12)
            ax.add_patch(_rect(w0, level, w1 - w0, top - level, color))
            curve = _bell(x, center, peak, level, 0.5 * (w0 + w1), xmax)
            ax.fill_between(x, 0, curve, color=color, alpha=0.15, zorder=2)
            ax.plot(x, curve, color=color, lw=1.8, zorder=3, label=name)
        ax.legend(fontsize=6, loc="upper right", facecolor="#151f2d",
                  edgecolor="#334155", labelcolor=FG)
        ax.set_xlim(0, xmax)
        ax.set_ylim(0, ymax)

    def _draw_annotated(self, ax, s):
        """Один набор критериев: колокол + отрезки ширины над ним, ВСЕ поля — на графике.

        Возвращает список (key, x_data, y_data, anchor) — куда наложить поля ввода.
        """
        import numpy as np
        if s is None:
            ax.text(0.5, 0.5, "нет критериев", ha="center", va="center",
                    color=GREY, transform=ax.transAxes, fontsize=9)
            return []
        peak = s.get("min_peak_db") or 12.0
        zone = (self.current or {}).get("color", sig.DEFAULT_RANGE_COLOR)
        # Критерии ширины: (подпись, цвет, уровень измерения y, ключ_уровня, ключ_от, ключ_до, от, до).
        widths = []
        if s.get("width_min_khz") is not None and s.get("width_max_khz") is not None:
            widths.append(("Ширина над полкой", zone, s.get("min_level_db") or 0.0, "min_level_db",
                           "width_min_khz", "width_max_khz", s["width_min_khz"], s["width_max_khz"]))
        if s.get("xdb_level_db") is not None:
            widths.append(("Ширина по −x дБ", "#4cc9f0", max(0.0, peak - s["xdb_level_db"]),
                           "xdb_level_db", "xdb_min_khz", "xdb_max_khz",
                           s.get("xdb_min_khz") or 0.0, s.get("xdb_max_khz") or 0.0))
        if s.get("occupied_beta_percent") is not None:
            widths.append(("Занимаемая β%", "#f4b559", (s.get("min_level_db") or 2.0) * 0.5,
                           "occupied_beta_percent", "occupied_min_khz", "occupied_max_khz",
                           s.get("occupied_min_khz") or 0.0, s.get("occupied_max_khz") or 0.0))
        outer_max = max([w[7] for w in widths], default=200.0)
        half = max(outer_max * 0.62, 50.0)               # половина оси (ось — частота от центра)
        gap = max(peak * 0.34, 4.0)
        n = len(widths)
        ymax = peak + gap * (n + 1) + gap * 0.6
        positions = []
        sigma = _bell_sigma(peak, s.get("min_level_db") or 3.0,
                            0.5 * (widths[0][6] + widths[0][7]) if widths else outer_max, half)
        x = np.linspace(-half, half, 300)
        curve = peak * np.exp(-(x ** 2) / (2.0 * sigma ** 2))
        ax.fill_between(x, 0, curve, color=zone, alpha=0.12, zorder=1)
        ax.plot(x, curve, color=zone, lw=1.6, alpha=0.9, zorder=2)
        # «Порог пика»: вертикальная стрелка высоты по центру + поле; «Пик ≤» сверху.
        if s.get("min_peak_db") is not None:
            ax.annotate("", xy=(0, peak), xytext=(0, 0),
                        arrowprops=dict(arrowstyle="<->", color=ACCENT, lw=1.3, alpha=0.85))
            ax.axhline(peak, color=ACCENT, lw=0.8, ls=(0, (4, 3)), zorder=2)
            ax.text(-half * 0.97, peak + gap * 0.12, "Пик над полкой ≥, дБ", va="bottom",
                    ha="left", color=ACCENT, fontsize=8)
            positions.append(("min_peak_db", half * 0.08, peak * 0.5, "center"))
            max_y = peak + gap * (n + 1)
            if s.get("max_level_db") is not None:
                ax.axhline(s["max_level_db"], color="#ff9f68", lw=0.8, ls=(0, (1, 2)), zorder=2)
            ax.text(-half * 0.97, max_y + gap * 0.12, "Пик ≤, дБ (пусто = ∞)", va="bottom",
                    ha="left", color="#ff9f68", fontsize=8)
            positions.append(("max_level_db", -half * 0.55, max_y, "w"))
        # Критерии ширины: редактируемый размах — СТОПКОЙ над колоколом (не наезжают);
        # на самом сигнале — хорда на уровне измерения + соединитель, чтобы видеть привязку.
        llabels = {"min_level_db": "ур≥, дБ", "xdb_level_db": "−x, дБ",
                   "occupied_beta_percent": "β, %"}
        for index, (label, color, y_true, lkey, kmin, kmax, wmin, wmax) in enumerate(widths):
            y = peak + gap * (index + 1)
            # Размах [от, до] вокруг центра: внешние концы = «до», внутренние метки = «от».
            ax.annotate("", xy=(wmax / 2, y), xytext=(-wmax / 2, y),
                        arrowprops=dict(arrowstyle="<->", color=color, lw=1.6))
            for xi in (-wmin / 2, wmin / 2):
                ax.plot([xi, xi], [y - gap * 0.12, y + gap * 0.12], color=color, lw=1.6)
            ax.text(0, y + gap * 0.16, label, ha="center", va="bottom", color=color,
                    fontsize=8, zorder=5)
            # Привязка к сигналу: хорда на уровне измерения + соединитель к размаху.
            yl = min(max(y_true, 0.4), peak - 0.4)
            hw = sigma * np.sqrt(2.0 * max(1e-6, np.log(peak / max(0.1, yl))))
            ax.plot([-hw, hw], [yl, yl], color=color, lw=1.4, zorder=3)
            ax.plot([hw, wmax / 2], [yl, y], color=color, lw=0.5, ls=":", alpha=0.45, zorder=1)
            ax.text(-half * 0.97, y + gap * 0.16, llabels[lkey], ha="left", va="bottom",
                    color=color, fontsize=7.5)
            positions.append((lkey, -half * 0.80, y, "center"))   # уровень/β слева
            positions.append((kmin, wmin / 2, y, "center"))        # «от» у внутренней метки
            positions.append((kmax, wmax / 2, y, "w"))             # «до» у внешнего конца
        ax.set_xlim(-half, half)
        ax.set_ylim(0, ymax)
        ax.set_xlabel("частота от центра, кГц", color=FG, fontsize=8)
        return positions

    # ---------- поля ввода, наложенные на график ----------
    def _graph_entry(self, key):
        tk = self._tk
        entry = self._graph_entries.get(key)
        if entry is None or not entry.winfo_exists():
            entry = tk.Entry(self._canvas.get_tk_widget(), textvariable=self.vars[key], width=5,
                             bg=ENTRY_BG, fg="#ffffff", insertbackground=FG, relief="flat",
                             justify="center", highlightthickness=1, highlightbackground="#39506b")
            entry.bind("<Return>", lambda _e, k=key: self._on_edit(k, "opt_float"))
            entry.bind("<FocusOut>", lambda _e, k=key: self._on_edit(k, "opt_float"))
            self._graph_entries[key] = entry
        return entry

    def _place_graph_entries(self, positions):
        """Разместить поля ввода на канве: доли фигуры × реальный размер виджета.

        Доли надёжнее абсолютных пикселей: виджет и фигура могут отличаться по размеру,
        пока Tk не завершил раскладку (первый показ / ресайз).
        """
        widget = self._canvas.get_tk_widget()
        ww, wh = widget.winfo_width(), widget.winfo_height()
        fw, fh = self._figure.bbox.width, self._figure.bbox.height
        if ww <= 1 or wh <= 1 or fw <= 1 or fh <= 1:
            for entry in self._graph_entries.values():
                if entry.winfo_exists():
                    entry.place_forget()
            return
        anchors = {"w": "w", "e": "e", "center": "center", "n": "n", "s": "s"}
        used = set()
        for key, x_data, y_data, anchor in positions:
            if key not in self.vars:
                continue
            px, py = self._ax.transData.transform((x_data, y_data))
            entry = self._graph_entry(key)
            entry.place(x=px / fw * ww, y=(1.0 - py / fh) * wh, anchor=anchors.get(anchor, "center"))
            used.add(key)
        for key, entry in self._graph_entries.items():
            if key not in used and entry.winfo_exists():
                entry.place_forget()


def _bell_sigma(peak, level, wsig, xmax):
    """Сигма колокола: пересекает уровень level на ширине wsig."""
    import numpy as np
    if peak > level > 0 and wsig > 0:
        sigma = (wsig / 2.0) / np.sqrt(2.0 * np.log(peak / level))
    else:
        sigma = max(wsig, xmax * 0.1) / 2.355
    return max(sigma, xmax * 0.01)


def _bell(x, center, peak, level, wsig, xmax):
    """Колокол высотой peak, пересекающий уровень level на ширине wsig вокруг center."""
    import numpy as np
    if peak > level > 0 and wsig > 0:
        sigma = (wsig / 2.0) / np.sqrt(2.0 * np.log(peak / level))
    else:
        sigma = max(wsig, xmax * 0.1) / 2.355
    sigma = max(sigma, xmax * 0.01)
    return peak * np.exp(-((x - center) ** 2) / (2.0 * sigma ** 2))


def _rect(x, y, w, h, color):
    from matplotlib.patches import Rectangle
    return Rectangle((x, y), w, h, facecolor=color, edgecolor=color, alpha=0.25,
                     hatch="////", linewidth=0.8)
