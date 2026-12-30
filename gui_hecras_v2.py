# Ferramenta de Automação de Simulações Dam Break no HEC-RAS
# Copyright (C) 2026 Kayky Gabriel dos Santos Silva, Manuella Anaís Rodrigues Fagundes
# Licença GPLv3 — mantenha os créditos ao redistribuir/modificar.

"""Interface escura com navegação lateral e painel Run Window sobreposto.

Dependências da interface:
    pip install ttkbootstrap

Para executar, mantenha este arquivo e backend_hecras_v2.py na mesma pasta.
"""

from __future__ import annotations

import re
import tkinter as tk
from tkinter import filedialog, messagebox
from tkinter.scrolledtext import ScrolledText
from typing import Optional

import ttkbootstrap as tb

from backend_hecras_v2 import Backend


# ----------------------------------------------------------------------
# Paleta
# ----------------------------------------------------------------------
#BG = "#101720"
BG="#CCCCCC"
SIDEBAR = "#0A111A"
PANEL = "#172330"
PANEL_ALT = "#1C2B3A"
INPUT = "#0E1822"
BORDER = "#2A4053"
TEXT = "#F1F6FA"
MUTED = "#9DB0C0"
MUTED2 = "#424242"
BLUE = "#1677B8"
BLUE_HOVER = "#1D91D8"
GREEN = "#16B98A"
GREEN_HOVER = "#20D7A2"
RED = "#D95763"


class DamBreakApp:
    def __init__(self) -> None:
        self.backend = Backend()
        self.root = tb.Window(title="Dam Break Automation | HEC-RAS", themename="darkly")
        self.root.geometry("1450x900")
        self.root.minsize(1180, 740)
        self.root.configure(bg=BG)
        self.root.protocol("WM_DELETE_WINDOW", self.on_close)

        self.current_page = "project"
        self._active_overlay = False
        self._after_id: Optional[str] = None
        self.nav_buttons: dict[str, tk.Button] = {}
        self.pages: dict[str, tk.Frame] = {}
        self.page_titles = {
            "project": ("Projeto", "Conecte o HEC-RAS e selecione o plano de cálculo."),
            "unsteady": ("Unsteady Flow", "Ajuste os intervalos de cálculo, saída e janela temporal."),
            "breach": ("Dam Breach", "Edite a geometria e os parâmetros de formação da brecha."),
        }

        self.project_path_var = tk.StringVar(value="Nenhum projeto carregado")
        self.plan_var = tk.StringVar()
        self.project_title_var = tk.StringVar(value="—")
        self.geometry_var = tk.StringVar(value="—")
        self.unsteady_file_var = tk.StringVar(value="—")
        self.header_status_var = tk.StringVar(value="DESCONECTADO")
        self.plan_status_var = tk.StringVar(value="Aguardando projeto")
        self.run_status_var = tk.StringVar(value="Ocioso")
        self.queue_status_var = tk.StringVar(value="0")
        self.completed_status_var = tk.StringVar(value="0")

        # Os nomes/ordem seguem os campos encontrados no arquivo .p##.
        self.unsteady_fields = [
            ("Computation Interval", "Intervalo de cálculo"),
            ("Instantaneous Interval", "Intervalo instantâneo"),
            ("Mapping Interval", "Intervalo de mapeamento"),
            ("Output Interval", "Intervalo de saída"),
            ("Start Date", "Data inicial (DDMMMYYYY)"),
            ("End Date", "Data final (DDMMMYYYY)"),
            ("Start Time", "Horário inicial (HH:MM)"),
            ("End Time", "Horário final (HH:MM)"),
        ]
        self.unsteady_vars = {key: tk.StringVar() for key, _ in self.unsteady_fields}

        self.breach_fields = [
            ("Center station", "Estaca central"),
            ("Bottom width", "Largura de fundo"),
            ("Bottom elevation", "Cota de fundo"),
            ("Left side slope", "Talude esquerdo"),
            ("Right side slope", "Talude direito"),
            ("Breach time", "Tempo de formação"),
            ("Breach weir", "Coeficiente do vertedouro"),
            ("Starting WS", "Nível d'água inicial"),
        ]
        self.breach_vars = {key: tk.StringVar() for key, _ in self.breach_fields}

        self._build_layout()
        self._build_project_page()
        self._build_unsteady_page()
        self._build_breach_page()
        self._build_run_overlay()
        self._show_page("project")
        self._append_console("Interface iniciada. Selecione um projeto HEC-RAS para começar.", "info")
        self._poll_backend()

    # ------------------------------------------------------------------
    # Layout principal
    # ------------------------------------------------------------------
    def _build_layout(self) -> None:
        shell = tk.Frame(self.root, bg=BG)
        shell.pack(fill="both", expand=True)

        self.sidebar = tk.Frame(shell, bg=SIDEBAR, width=238)
        self.sidebar.pack(side="left", fill="y")
        self.sidebar.pack_propagate(False)

        self.main = tk.Frame(shell, bg=BG)
        self.main.pack(side="left", fill="both", expand=True)

        #LABORATORIO DE GNSS-IR E MODELAGEM HIDRODINAMICA DE PERNAMBUCO
        #HyDROLOGIC 4ND GNSS-IR LAB UFPE
        #HYDR4GNS-UFPE
        # Marca / identificação
        brand = tk.Frame(self.sidebar, bg=SIDEBAR)
        brand.pack(fill="x", padx=18, pady=(24, 28))
        tk.Label(
            brand, text="HYDR4GNSS-UFPE", bg=BLUE, fg="white", font=("Segoe UI", 15, "bold"),
            width=19, height=1, pady=5
        ).pack(anchor="center")
        tk.Label(
            brand, text=" DAM BREAK ", bg=SIDEBAR, fg=TEXT,
            font=("Segoe UI Semibold", 14, "bold")
        ).pack(anchor="center", pady=(12, 1))
        tk.Label(
            brand, text="AUTOMATION WORKSPACE", bg=SIDEBAR, fg=MUTED,
            font=("Segoe UI", 8, "bold")
        ).pack(anchor="center")

        tk.Label(
            self.sidebar, text="NAVEGAÇÃO", bg=SIDEBAR, fg="#71879A",
            font=("Segoe UI", 8, "bold")
        ).pack(anchor="w", padx=20, pady=(0, 9))

        nav_specs = [
            ("project", "01", "Projeto"),
            ("unsteady", "02", "Unsteady Flow"),
            ("breach", "03", "Dam Breach"),
        ]
        for key, number, label in nav_specs:
            button = self._nav_button(self.sidebar, number, label, lambda page=key: self._show_page(page))
            button.pack(fill="x", padx=12, pady=3)
            self.nav_buttons[key] = button

        tk.Frame(self.sidebar, bg=BORDER, height=1).pack(fill="x", padx=18, pady=18)
        tk.Label(
            self.sidebar, text="SIMULAÇÃO", bg=SIDEBAR, fg="#71879A",
            font=("Segoe UI", 8, "bold")
        ).pack(anchor="w", padx=20, pady=(0, 9))
        run_button = self._nav_button(
            self.sidebar, "↗", "Run Window", self._open_run_overlay,
            accent=True
        )
        run_button.pack(fill="x", padx=12, pady=3)
        self.nav_buttons["run"] = run_button

        footer = tk.Frame(self.sidebar, bg=SIDEBAR)
        footer.pack(side="bottom", fill="x", padx=18, pady=20)
        tk.Label(footer, text="HEC-RAS CONTROLLER", bg=SIDEBAR, fg=MUTED,
                 font=("Segoe UI", 8, "bold")).pack(anchor="w")
        tk.Label(footer, text="Python  ·  COM API", bg=SIDEBAR, fg="#71879A",
                 font=("Segoe UI", 8)).pack(anchor="w", pady=(3, 0))



        # Topbar
        topbar = tk.Frame(self.main, bg=BG, height=84)
        topbar.pack(fill="x", padx=26, pady=(18, 6))
        topbar.pack_propagate(False)
        title_block = tk.Frame(topbar, bg=BG)
        title_block.pack(side="left", fill="y")
        self.page_title_label = tk.Label(
            title_block, text="Projeto", bg=BG, fg="black",
            font=("Segoe UI Semibold", 21, "bold")
        )
        self.page_title_label.pack(anchor="w")
        self.page_subtitle_label = tk.Label(
            title_block, text="Conecte o HEC-RAS e selecione o plano de cálculo.",
            bg=BG, fg=MUTED2, font=("Segoe UI", 9)
        )
        self.page_subtitle_label.pack(anchor="w", pady=(4, 0))

        status_block = tk.Frame(topbar, bg=PANEL, padx=13, pady=9,
                                highlightbackground=BORDER, highlightthickness=1)
        status_block.pack(side="right", anchor="center")
        self.status_dot = tk.Label(status_block, text="●", bg=PANEL, fg=RED,
                                   font=("Segoe UI", 10))
        self.status_dot.pack(side="left", padx=(0, 8))
        tk.Label(status_block, textvariable=self.header_status_var, bg=PANEL,
                 fg=TEXT, font=("Segoe UI", 8, "bold")).pack(side="left")

        # Workspace pages
        self.workspace = tk.Frame(self.main, bg=BG)
        self.workspace.pack(fill="both", expand=True, padx=26, pady=(2, 12))

        # Console stays visible on every page, including Run Window overlay.
        console = tk.Frame(self.main, bg=PANEL, height=188,
                           highlightbackground=BORDER, highlightthickness=1)
        console.pack(fill="x", padx=26, pady=(0, 20))
        console.pack_propagate(False)
        console_header = tk.Frame(console, bg=PANEL)
        console_header.pack(fill="x", padx=14, pady=(9, 6))
        tk.Label(console_header, text="CONSOLE / EVENT LOG", bg=PANEL, fg=TEXT,
                 font=("Segoe UI", 9, "bold")).pack(side="left")
        tk.Label(console_header, text="Saídas do backend e do HEC-RAS", bg=PANEL,
                 fg=MUTED, font=("Segoe UI", 8)).pack(side="left", padx=12)
        clear_button = tk.Button(
            console_header, text="Limpar", command=self._clear_console,
            bg=PANEL_ALT, fg=MUTED, activebackground=BORDER, activeforeground=TEXT,
            bd=0, relief="flat", padx=10, pady=3, cursor="hand2",
            font=("Segoe UI", 8)
        )
        clear_button.pack(side="right")
        self.console = ScrolledText(
            console, wrap="word", height=6, bg="#0B131C", fg="#D9E6EF",
            insertbackground=TEXT, selectbackground=BLUE, relief="flat", bd=0,
            font=("Consolas", 9), padx=11, pady=7
        )
        self.console.pack(fill="both", expand=True, padx=10, pady=(0, 10))
        self.console.tag_config("info", foreground="#9CC9E8")
        self.console.tag_config("success", foreground="#42D6A4")
        self.console.tag_config("warning", foreground="#F2C879")
        self.console.tag_config("error", foreground="#FF7A86")

    def _nav_button(self, parent, number: str, label: str, command, accent: bool = False):
        button = tk.Button(
            parent,
            text=f"  {number}     {label}",
            command=command,
            anchor="w",
            bg=("#10283A" if accent else SIDEBAR),
            fg=("#67D8F2" if accent else MUTED),
            activebackground=("#173B50" if accent else PANEL_ALT),
            activeforeground=TEXT,
            bd=0,
            relief="flat",
            padx=12,
            pady=13,
            cursor="hand2",
            font=("Segoe UI", 10, "bold"),
        )
        return button

    def _card(self, parent, title: str, subtitle: str = "") -> tk.Frame:
        card = tk.Frame(parent, bg=PANEL, highlightbackground=BORDER, highlightthickness=1)
        header = tk.Frame(card, bg=PANEL)
        header.pack(fill="x", padx=18, pady=(15, 8))
        tk.Label(header, text=title, bg=PANEL, fg=TEXT,
                 font=("Segoe UI Semibold", 11, "bold")).pack(anchor="w")
        if subtitle:
            tk.Label(header, text=subtitle, bg=PANEL, fg=MUTED,
                     font=("Segoe UI", 8)).pack(anchor="w", pady=(4, 0))
        return card

    def _field(self, parent, label: str, variable: tk.StringVar, row: int, column: int,
               width: int = 24) -> None:
        field = tk.Frame(parent, bg=PANEL)
        field.grid(row=row, column=column, sticky="ew", padx=12, pady=9)
        tk.Label(field, text=label, bg=PANEL, fg=MUTED,
                 font=("Segoe UI", 9)).pack(anchor="w", pady=(0, 6))
        entry = tk.Entry(
            field, textvariable=variable, width=width, bg=INPUT, fg=TEXT,
            insertbackground=TEXT, relief="flat", bd=0,
            highlightthickness=1, highlightbackground=BORDER,
            highlightcolor=BLUE, font=("Segoe UI", 10)
        )
        entry.pack(fill="x", ipady=9)

    def _action_button(self, parent, text: str, command, style: str = "blue"):
        bg = GREEN if style == "green" else BLUE
        active = GREEN_HOVER if style == "green" else BLUE_HOVER
        return tk.Button(
            parent, text=text, command=command, bg=bg, fg="#FFFFFF",
            activebackground=active, activeforeground="#FFFFFF", bd=0,
            relief="flat", padx=17, pady=10, cursor="hand2",
            font=("Segoe UI", 9, "bold")
        )

    # ------------------------------------------------------------------
    # Project page
    # ------------------------------------------------------------------
    def _build_project_page(self) -> None:
        page = tk.Frame(self.workspace, bg=BG)
        self.pages["project"] = page

        top_card = self._card(
            page, "Conexão com o projeto", 
            "Selecione um arquivo .prj para iniciar a sessão com o HEC-RAS Controller."
        )
        top_card.pack(fill="x", padx=44, pady=(22, 14))

        path_row = tk.Frame(top_card, bg=PANEL)
        path_row.pack(fill="x", padx=18, pady=(4, 18))
        self._action_button(path_row, "Selecionar projeto .prj", self._select_project, "green").pack(side="left")
        tk.Label(
            path_row, textvariable=self.project_path_var, bg=PANEL, fg=MUTED,
            font=("Segoe UI", 9), anchor="w", justify="left", wraplength=720
        ).pack(side="left", fill="x", expand=True, padx=15)

        details = self._card(
            page, "Resumo do projeto", "Informações retornadas diretamente pelo Controller após selecionar o plano."
        )
        details.pack(fill="both", expand=True, padx=44, pady=(0, 15))
        details_grid = tk.Frame(details, bg=PANEL)
        details_grid.pack(fill="both", expand=True, padx=18, pady=(8, 18))
        details_grid.columnconfigure(1, weight=1)

        tk.Label(details_grid, text="Plano ativo", bg=PANEL, fg=MUTED,
                 font=("Segoe UI", 9)).grid(row=0, column=0, sticky="w", padx=(0, 14), pady=9)
        self.plan_combo = tb.Combobox(details_grid, textvariable=self.plan_var, state="readonly")
        self.plan_combo.grid(row=0, column=1, sticky="ew", pady=7)
        self.plan_combo.bind("<<ComboboxSelected>>", self._on_plan_selected)

        rows = [
            ("Projeto", self.project_title_var),
            ("Geometria", self.geometry_var),
            ("Unsteady Flow File", self.unsteady_file_var),
        ]
        for index, (label, variable) in enumerate(rows, start=1):
            tk.Label(details_grid, text=label, bg=PANEL, fg=MUTED,
                     font=("Segoe UI", 9)).grid(row=index, column=0, sticky="w", padx=(0, 14), pady=9)
            tk.Label(details_grid, textvariable=variable, bg=INPUT, fg=TEXT,
                     font=("Consolas", 9), anchor="w", padx=10, pady=9,
                     wraplength=760, justify="left").grid(row=index, column=1, sticky="ew", pady=5)

        self.plan_status_label = tk.Label(
            details, textvariable=self.plan_status_var, bg=PANEL, fg="#7FD9B8",
            font=("Segoe UI", 9, "bold")
        )
        self.plan_status_label.pack(anchor="w", padx=18, pady=(0, 16))

    def _select_project(self) -> None:
        file_path = filedialog.askopenfilename(
            title="Selecione o projeto HEC-RAS",
            filetypes=[("Projeto HEC-RAS", "*.prj"), ("Todos os arquivos", "*.*")],
        )
        if not file_path:
            return

        self.project_path_var.set(file_path)
        self.plan_status_var.set("Conectando ao HEC-RAS...")
        self.root.update_idletasks()
        result = self.backend.inicializer(file_path)
        if len(result) < 3:
            self.plan_status_var.set("Falha na conexão")
            self.header_status_var.set("ERRO DE CONEXÃO")
            self.status_dot.configure(fg=RED)
            messagebox.showerror("Falha ao abrir projeto", result[0] if result else "Erro desconhecido.")
            return

        plans = result[2]
        self.header_status_var.set("HEC-RAS CONECTADO")
        self.status_dot.configure(fg=GREEN)
        self.project_title_var.set(self.backend.project_title or "—")
        self.plan_combo["values"] = plans
        self.plan_status_var.set(f"Conectado · {len(plans)} plano(s) localizado(s)")
        self._append_console(result[0], "success")
        self._append_console(result[1], "info")
        if plans:
            self.plan_combo.current(0)
            self._select_plan(str(plans[0]))
        else:
            self._append_console("O projeto abriu, mas o Controller não retornou planos.", "warning")

    def _on_plan_selected(self, _event=None) -> None:
        plan_name = self.plan_var.get().strip()
        if plan_name:
            self._select_plan(plan_name)

    def _select_plan(self, plan_name: str) -> None:
        try:
            self.backend.select_plan(plan_name)
            details = self.backend.get_plan_details()
            self.project_title_var.set(details.get("title") or "—")
            self.geometry_var.set(details.get("geometry") or "—")
            self.unsteady_file_var.set(details.get("unsteady") or "—")
            self.plan_status_var.set(f"Plano ativo: {plan_name}")
            self._load_form_values()
            self._append_console(f"Plano selecionado: {plan_name}", "success")
        except Exception as exc:
            self.plan_status_var.set("Falha ao selecionar plano")
            self._append_console(f"Erro ao selecionar plano: {exc}", "error")
            messagebox.showerror("Erro ao selecionar plano", str(exc))

    def _load_form_values(self) -> None:
        """Preenche os formulários com os valores encontrados no arquivo .p##."""
        text = self.backend.plan_text or ""
        for variable in self.unsteady_vars.values():
            variable.set("")
        for variable in self.breach_vars.values():
            variable.set("")
        for key, _label in self.unsteady_fields[:4]:
            match = re.search(rf"(?m)^\s*{re.escape(key)}\s*=\s*([^\r\n]*)", text)
            self.unsteady_vars[key].set(match.group(1).strip() if match else "")

        date_match = re.search(
            fr"Date=(\d+\w+\d+),([^,]+),(\d+\w+\d+),([^,\s]+)",
            text,
        )
        print(date_match)
        if date_match:
            self.unsteady_vars["Start Date"].set(date_match.group(1).strip())
            print(date_match.group(1).strip())
            self.unsteady_vars["Start Time"].set(date_match.group(2).strip())
            print(date_match.group(2).strip())
            self.unsteady_vars["End Date"].set(date_match.group(3).strip())
            print(date_match.group(3).strip())
            self.unsteady_vars["End Time"].set(date_match.group(4).strip())
            print(date_match.group(4).strip())

        geom_match = re.search(r"(?m)^\s*(?:Breach\s+)?Geom\s*=\s*([^\r\n]*)", text)
        if geom_match:
            geom = geom_match.group(1).split(",")
            geom_map = {
                "Center station": 0, "Bottom width": 1, "Bottom elevation": 2,
                "Left side slope": 3, "Right side slope": 4,
                "Breach time": 8, "Breach weir": 9,
            }
            for key, index in geom_map.items():
                if len(geom) > index:
                    self.breach_vars[key].set(geom[index].strip())

        start_match = re.search(r"(?m)^\s*(?:Breach\s+)?Start\s*=\s*([^\r\n]*)", text)
        if start_match:
            start_values = start_match.group(1).split(",")
            if len(start_values) >= 2:
                self.breach_vars["Starting WS"].set(start_values[1].strip())

    # ------------------------------------------------------------------
    # Unsteady Flow / Breach forms
    # ------------------------------------------------------------------
    def _build_unsteady_page(self) -> None:
        page = tk.Frame(self.workspace, bg=BG)
        self.pages["unsteady"] = page

        card = self._card(
            page, "Parâmetros de Unsteady Flow",
            "Campos em branco mantêm o valor atual. Datas no formato usado pelo plano, por exemplo 22SEP2026."
        )
        card.pack(fill="both", expand=True, padx=44, pady=22)

        form = tk.Frame(card, bg=PANEL)
        form.pack(fill="both", expand=True, padx=13, pady=(4, 10))
        form.columnconfigure(0, weight=1)
        form.columnconfigure(1, weight=1)
        form_fields = self.unsteady_fields
        for index, (key, label) in enumerate(form_fields):
            row, column = divmod(index, 2)
            self._field(form, label, self.unsteady_vars[key], row, column)

        footer = tk.Frame(card, bg=PANEL)
        footer.pack(fill="x", padx=24, pady=(5, 20))
        self._action_button(footer, "Salvar parâmetros", self._save_parameters, "primary").pack(side="left")
        tk.Label(footer, text="A gravação é feita no arquivo de plano selecionado.",
                 bg=PANEL, fg=MUTED, font=("Segoe UI", 8)).pack(side="left", padx=14)

    def _build_breach_page(self) -> None:
        page = tk.Frame(self.workspace, bg=BG)
        self.pages["breach"] = page

        card = self._card(
            page, "Parâmetros de Dam Breach",
            "Os campos correspondem às posições Geom= e Start= presentes no arquivo .p##."
        )
        card.pack(fill="both", expand=True, padx=44, pady=22)

        form = tk.Frame(card, bg=PANEL)
        form.pack(fill="both", expand=True, padx=13, pady=(4, 10))
        form.columnconfigure(0, weight=1)
        form.columnconfigure(1, weight=1)
        for index, (key, label) in enumerate(self.breach_fields):
            row, column = divmod(index, 2)
            self._field(form, label, self.breach_vars[key], row, column)

        footer = tk.Frame(card, bg=PANEL)
        footer.pack(fill="x", padx=24, pady=(5, 20))
        self._action_button(footer, "Salvar parâmetros", self._save_parameters, "green").pack(side="left")
        tk.Label(footer, text="Starting WS altera os dois campos previstos pela estrutura atual.",
                 bg=PANEL, fg=MUTED, font=("Segoe UI", 8)).pack(side="left", padx=14)

    def _save_parameters(self) -> None:
        if not self.backend.plan_loaded:
            messagebox.showwarning("Plano não selecionado", "Abra um projeto e selecione um plano primeiro.")
            return
        unsteady_values = [self.unsteady_vars[key].get() for key, _ in self.unsteady_fields]
        breach_values = [self.breach_vars[key].get() for key, _ in self.breach_fields]
        try:
            status, _content = self.backend.apply_plan_changes(unsteady_values, breach_values)
            if status == "ENFILEIRADO":
                self._append_console("Alterações salvas como próximo cenário da fila.", "warning")
            else:
                self._append_console("Arquivo do plano atualizado com sucesso.", "success")
            self.plan_status_var.set(f"Plano ativo: {self.backend.plan_name} · {status}")
        except Exception as exc:
            self._append_console(f"Falha ao salvar parâmetros: {exc}", "error")
            messagebox.showerror("Erro ao salvar parâmetros", str(exc))

    # ------------------------------------------------------------------
    # Run Window overlay (same app, no new top-level window)
    # ------------------------------------------------------------------
    def _build_run_overlay(self) -> None:
        overlay = tk.Frame(
            self.workspace, bg="#111D29",
            highlightbackground=BLUE, highlightthickness=1
        )
        self.run_overlay = overlay

        header = tk.Frame(overlay, bg="#111D29")
        header.pack(fill="x", padx=26, pady=(24, 14))
        tk.Label(header, text="RUN WINDOW", bg="#111D29", fg="#69D8F4",
                 font=("Segoe UI", 9, "bold")).pack(anchor="w")
        tk.Label(header, text="Controle de execução", bg="#111D29", fg=TEXT,
                 font=("Segoe UI Semibold", 22, "bold")).pack(anchor="w", pady=(5, 3))
        tk.Label(header, text="Inicie o cenário atual. Alterações salvas durante a execução entram na fila e serão simuladas em sequência.",
                 bg="#111D29", fg=MUTED, font=("Segoe UI", 9), wraplength=800,
                 justify="left").pack(anchor="w")

        status_row = tk.Frame(overlay, bg="#111D29")
        status_row.pack(fill="x", padx=26, pady=16)
        status_specs = [
            ("ESTADO", self.run_status_var),
            ("CENÁRIOS NA FILA", self.queue_status_var),
            ("SIMULAÇÕES CONCLUÍDAS", self.completed_status_var),
        ]
        for title, variable in status_specs:
            card = tk.Frame(status_row, bg=PANEL, highlightbackground=BORDER, highlightthickness=1)
            card.pack(side="left", fill="both", expand=True, padx=(0, 12))
            tk.Label(card, text=title, bg=PANEL, fg=MUTED,
                     font=("Segoe UI", 8, "bold")).pack(anchor="w", padx=15, pady=(13, 3))
            tk.Label(card, textvariable=variable, bg=PANEL, fg=TEXT,
                     font=("Segoe UI Semibold", 16, "bold")).pack(anchor="w", padx=15, pady=(0, 13))

        actions = tk.Frame(overlay, bg="#111D29")
        actions.pack(fill="x", padx=26, pady=(12, 10))
        self.start_button = self._action_button(actions, "▶  Iniciar simulação", self._start_simulation, "green")
        self.start_button.pack(side="left")
        tk.Button(
            actions, text="Voltar ao editor", command=self._close_run_overlay,
            bg=PANEL_ALT, fg=TEXT, activebackground=BORDER, activeforeground=TEXT,
            bd=0, padx=18, pady=10, cursor="hand2", font=("Segoe UI", 9, "bold")
        ).pack(side="left", padx=12)

        plan_info = tk.Frame(overlay, bg=PANEL, highlightbackground=BORDER, highlightthickness=1)
        plan_info.pack(fill="x", padx=26, pady=(16, 10))
        tk.Label(plan_info, text="PLANO CONFIGURADO", bg=PANEL, fg=MUTED,
                 font=("Segoe UI", 8, "bold")).pack(anchor="w", padx=15, pady=(12, 4))
        tk.Label(plan_info, textvariable=self.plan_status_var, bg=PANEL, fg=TEXT,
                 font=("Segoe UI", 10), anchor="w", justify="left",
                 wraplength=900).pack(fill="x", padx=15, pady=(0, 13))

        tk.Label(
            overlay,
            text="A janela do HEC-RAS pode aparecer durante o cálculo. Não encerre o processo do RAS enquanto a execução estiver ativa.",
            bg="#111D29", fg="#DDBD7B", font=("Segoe UI", 8), wraplength=850,
            justify="left"
        ).pack(anchor="w", padx=28, pady=(8, 0))

    def _open_run_overlay(self) -> None:
        self._active_overlay = True
        for key, button in self.nav_buttons.items():
            if key == "run":
                button.configure(bg="#173B50", fg="#79E5FA")
            else:
                button.configure(bg=SIDEBAR, fg=MUTED)
        self.page_title_label.configure(text="Run Window")
        self.page_subtitle_label.configure(text="Painel de execução integrado à interface principal.")
        self.run_overlay.place(x=0, y=0, relwidth=1, relheight=1)
        self.run_overlay.lift()

    def _close_run_overlay(self) -> None:
        self._active_overlay = False
        self.run_overlay.place_forget()
        self._show_page(self.current_page)

    def _start_simulation(self) -> None:
        try:
            message = self.backend.start_simulation()
            self._append_console(message, "success")
        except Exception as exc:
            self._append_console(f"Não foi possível iniciar: {exc}", "error")
            messagebox.showerror("Falha ao iniciar simulação", str(exc))

    # ------------------------------------------------------------------
    # Navigation / console / polling
    # ------------------------------------------------------------------
    def _show_page(self, page_name: str) -> None:
        self._active_overlay = False
        if hasattr(self, "run_overlay"):
            self.run_overlay.place_forget()
        self.current_page = page_name
        for key, page in self.pages.items():
            if key == page_name:
                page.place(x=0, y=0, relwidth=1, relheight=1)
                page.lift()
            else:
                page.place_forget()
        for key, button in self.nav_buttons.items():
            if key == page_name:
                button.configure(bg="#173B50", fg="#73DDF4")
            elif key != "run":
                button.configure(bg=SIDEBAR, fg=MUTED)
            else:
                button.configure(bg="#10283A", fg="#67D8F2")
        title, subtitle = self.page_titles[page_name]
        self.page_title_label.configure(text=title)
        self.page_subtitle_label.configure(text=subtitle)

    def _append_console(self, message: str, level: str = "info") -> None:
        if not hasattr(self, "console"):
            return
        self.console.configure(state="normal")
        self.console.insert("end", f"{message}\n", level)
        self.console.see("end")
        self.console.configure(state="disabled")

    def _clear_console(self) -> None:
        self.console.configure(state="normal")
        self.console.delete("1.0", "end")
        self.console.configure(state="disabled")

    def _poll_backend(self) -> None:
        try:
            for message in self.backend.read_queue():
                lowered = message.lower()
                level = "error" if "erro" in lowered or "falha" in lowered else (
                    "success" if "concluída" in lowered or "sucesso" in lowered else "info"
                )
                self._append_console(message, level)

            is_running = self.backend.running
            self.run_status_var.set("EM EXECUÇÃO" if is_running else "OCIOSO")
            self.queue_status_var.set(str(self.backend.queued_count))
            self.completed_status_var.set(str(self.backend.completed_count))
            if is_running:
                self.start_button.configure(state="disabled", text="⏳  Simulação em execução")
            else:
                self.start_button.configure(state="normal", text="▶  Iniciar simulação")
            self._after_id = self.root.after(250, self._poll_backend)
        except tk.TclError:
            # A janela já foi destruída.
            return

    def on_close(self) -> None:
        if self.backend.running:
            messagebox.showwarning(
                "Simulação em andamento",
                "Aguarde o HEC-RAS concluir a simulação antes de fechar a interface."
            )
            return
        try:
            self.backend.end_hec()
        except Exception as exc:
            messagebox.showwarning("Aviso ao encerrar", str(exc))
        if self._after_id:
            try:
                self.root.after_cancel(self._after_id)
            except tk.TclError:
                pass
        self.root.destroy()

    def run(self) -> None:
        self.root.mainloop()


if __name__ == "__main__":
    DamBreakApp().run()
