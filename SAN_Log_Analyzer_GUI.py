import tkinter as tk
from tkinter import ttk, messagebox, scrolledtext
import paramiko
import re
import threading
from datetime import datetime
import os

# ==============================================================================
# CONFIGURACIÓN HARDCODEADA DE TUS SWITCHES SAN BROCADE
# ==============================================================================
CONFIG_SWITCHES = {
    "Switch SAN - Fabric A": {
        "ip": "",
        "usuario": "",
        "password": ""
    },
    "Switch SAN - Fabric B": {
        "ip": "",
        "usuario": "",
        "password": ""
    }
}

# ── PALETA DARK THEME ──────────────────────────────────────────────────────────
BG_DARK    = "#0d1117"
BG_CARD    = "#161b22"
BG_HEADER  = "#1c2128"
ACCENT     = "#238636"
ACCENT2    = "#1f6feb"
FG_PRIMARY = "#e6edf3"
FG_DIM     = "#8b949e"
FG_RED     = "#f85149"
FG_YELLOW  = "#e3b341"
FG_GREEN   = "#3fb950"
BORDER     = "#30363d"
FONT_MONO  = ("Consolas", 10)
FONT_UI    = ("Segoe UI", 10)
FONT_BOLD  = ("Segoe UI", 10, "bold")

SFP_THRESHOLDS = {
    # Shortwave (SW) – fibra multimodo 850nm
    "SW_4G":  {"tx": (-6.0,  0.0), "rx": (-11.0, -1.0), "temp": 70, "label": "Shortwave 4G  (850nm)"},
    "SW_8G":  {"tx": (-6.0,  0.0), "rx": (-11.0, -1.0), "temp": 70, "label": "Shortwave 8G  (850nm)"},
    "SW_16G": {"tx": (-4.0,  2.0), "rx": (-9.5,   2.4), "temp": 70, "label": "Shortwave 16G (850nm)"},
    "SW_32G": {"tx": (-2.2,  2.0), "rx": (-6.0,   2.4), "temp": 70, "label": "Shortwave 32G (850nm)"},
    # Longwave (LW) – fibra monomodo 1310nm
    "LW_4G":  {"tx": (-9.5,  0.5), "rx": (-20.0, -3.0), "temp": 70, "label": "Longwave 4G  (1310nm)"},
    "LW_8G":  {"tx": (-9.5,  0.5), "rx": (-20.0, -3.0), "temp": 70, "label": "Longwave 8G  (1310nm)"},
    "LW_16G": {"tx": (-7.0,  2.0), "rx": (-18.0, -1.0), "temp": 70, "label": "Longwave 16G (1310nm)"},
    "LW_32G": {"tx": (-6.0,  2.0), "rx": (-16.0,  0.0), "temp": 70, "label": "Longwave 32G (1310nm)"},
}

# Umbrales de ADVERTENCIA (zona amarilla = ±20% del límite inferior)
WARN_MARGIN = 2.0  


def _detect_sfp_type(sfpshow_text):
    """Detecta tipo de SFP (SW/LW) y velocidad desde el texto de sfpshow."""
    txt = sfpshow_text.lower()
    # Velocidad
    speed = "16G" 
    for s in ("32g", "32_gbps", "32gbps"):
        if s in txt: speed = "32G"; break
    for s in ("16g", "16_gbps", "16gbps"):
        if s in txt: speed = "16G"; break
    for s in ("8g", "8_gbps", "8gbps"):
        if s in txt: speed = "8G"; break
    for s in ("4g", "4_gbps", "4gbps"):
        if s in txt: speed = "4G"; break
    # Tipo óptico
    wave_type = "SW"  
    if any(k in txt for k in ("long wave", "longwave", "long_wave", "1310", "1550", "lw")):
        wave_type = "LW"
    if any(k in txt for k in ("short wave", "shortwave", "short_wave", "850", "sw")):
        wave_type = "SW"
    key = f"{wave_type}_{speed}"
    return SFP_THRESHOLDS.get(key, SFP_THRESHOLDS["SW_16G"]), key


def _parse_dbm(text):
    """Extrae valor dBm de un string como '-3.3 dBm (467.5uW)' o '520.2 uW'."""
    # Primero busca dBm explícito
    m = re.search(r"(-?\d+\.?\d*)\s*dBm", text, re.IGNORECASE)
    if m:
        return float(m.group(1))
    # Si solo hay uW, convertir
    m = re.search(r"(-?\d+\.?\d*)\s*uW", text, re.IGNORECASE)
    if m:
        uw = float(m.group(1))
        if uw > 0:
            import math
            return round(10 * math.log10(uw / 1000), 2)
    return None


def _semaforo_color(val, low, high, warn_margin=WARN_MARGIN):
    if val is None:
        return "GRAY", "No detectado / No aplica"
    if val < low:
        diff = low - val
        if diff <= warn_margin:
            return "YELLOW", f"{val:.1f} dBm Por debajo del límite mínimo ({low} dBm) por {diff:.1f} dB"
        return "RED", f"{val:.1f} dBm  ✖ FUERA DE RANGO — mín permitido: {low} dBm (déficit: {diff:.1f} dB)"
    if val > high:
        diff = val - high
        if diff <= warn_margin:
            return "YELLOW", f"{val:.1f} dBm Por encima del límite máximo ({high} dBm) por {diff:.1f} dB"
        return "RED", f"{val:.1f} dBm FUERA DE RANGO — máx permitido: {high} dBm (exceso: {diff:.1f} dB)"
    # Dentro del rango: ¿cerca del borde?
    if (val - low) <= warn_margin or (high - val) <= warn_margin:
        return "YELLOW", f"{val:.1f} dBm En zona de advertencia (rango: {low} a {high} dBm)"
    return "GREEN", f"{val:.1f} dBm ÓPTIMO (rango: {low} a {high} dBm)"


def _semaforo_temp(temp_str, max_temp=70):
    """Evalúa temperatura."""
    m = re.search(r"(-?\d+\.?\d*)", temp_str)
    if not m:
        return "GRAY", "No detectada"
    val = float(m.group(1))
    if val >= max_temp:
        return "RED", f"{val:.0f} °C CRÍTICA — límite: {max_temp} °C"
    if val >= max_temp * 0.85:
        return "YELLOW", f"{val:.0f} °C Alta — límite: {max_temp} °C"
    return "GREEN", f"{val:.0f} °C Normal (límite: {max_temp} °C)"


def _semaforo_flags(sfpshow_text):
    alarmas = []
    warnings = []
    for line in sfpshow_text.split("\n"):
        s = line.strip().lower()
        if "alarm flag" in s or "alarm flags" in s:
            vals = re.findall(r"0x([0-9a-f]+)", line, re.IGNORECASE)
            if any(int(v, 16) != 0 for v in vals):
                alarmas.append(line.strip())
        if "warn flag" in s or "warning flag" in s:
            vals = re.findall(r"0x([0-9a-f]+)", line, re.IGNORECASE)
            if any(int(v, 16) != 0 for v in vals):
                warnings.append(line.strip())
    return alarmas, warnings


# Colores de semáforo para canvas
SEMA_COLORS = {
    "GREEN":  {"on": "#00e676", "off": "#0d2818", "label": "ÓPTIMO",      "fg": "#00e676"},
    "YELLOW": {"on": "#ffd600", "off": "#2b2200", "label": "ADVERTENCIA", "fg": "#ffd600"},
    "RED":    {"on": "#ff1744", "off": "#2d0a0a", "label": "ALARMA",      "fg": "#ff1744"},
    "GRAY":   {"on": "#8b949e", "off": "#1c1c1c", "label": "SIN DATOS",   "fg": "#8b949e"},
}


class BrocadeSanAnalyzer:
    def __init__(self, root):
        self.root = root
        self.root.title("Gestor SAN Avanzado — Switches Brocade & Storage  v1.0")
        self.root.geometry("1280x600")
        self.root.configure(bg=BG_DARK)

        self.all_data         = []
        self.current_filtered = []
        self.raw_zoneshow     = ""
        self._last_switch     = None
        self._sort_reverse    = {}

        self._apply_dark_theme()
        self._build_ui()

    # ──────────────────────────────────────────────────────────────────────────
    # TEMA
    # ──────────────────────────────────────────────────────────────────────────
    def _apply_dark_theme(self):
        style = ttk.Style(self.root)
        style.theme_use("clam")
        style.configure(".",
            background=BG_DARK, foreground=FG_PRIMARY,
            fieldbackground=BG_CARD, bordercolor=BORDER,
            troughcolor=BG_CARD, selectbackground=ACCENT2,
            selectforeground=FG_PRIMARY, font=FONT_UI)
        style.configure("TLabelframe",  background=BG_CARD, bordercolor=BORDER, relief="solid")
        style.configure("TLabelframe.Label", background=BG_CARD, foreground=ACCENT2, font=FONT_BOLD)
        style.configure("TButton",  background=BG_HEADER, foreground=FG_PRIMARY,
            bordercolor=BORDER, focuscolor=ACCENT, padding=6, relief="flat")
        style.map("TButton",
            background=[("active", ACCENT2), ("disabled", BG_CARD)],
            foreground=[("disabled", FG_DIM)])
        style.configure("Accent.TButton", background=ACCENT, foreground="#ffffff", padding=6, relief="flat")
        style.map("Accent.TButton", background=[("active", "#2ea043"), ("disabled", BG_CARD)])
        style.configure("TEntry", fieldbackground=BG_HEADER, foreground=FG_PRIMARY,
            insertcolor=FG_PRIMARY, bordercolor=BORDER, relief="flat")
        style.configure("TCombobox", fieldbackground=BG_HEADER, foreground=FG_PRIMARY,
            selectbackground=ACCENT2, arrowcolor=FG_DIM)
        style.configure("Treeview", background=BG_CARD, foreground=FG_PRIMARY,
            fieldbackground=BG_CARD, rowheight=26, bordercolor=BORDER)
        style.configure("Treeview.Heading", background=BG_HEADER, foreground=ACCENT2,
            font=("Segoe UI", 9, "bold"), relief="flat")
        style.map("Treeview",
            background=[("selected", ACCENT2)],
            foreground=[("selected", "#ffffff")])
        style.configure("TNotebook", background=BG_DARK, bordercolor=BORDER, tabmargins=[2, 5, 2, 0])
        style.configure("TNotebook.Tab", background=BG_HEADER, foreground=FG_DIM,
            padding=[14, 6], bordercolor=BORDER)
        style.map("TNotebook.Tab",
            background=[("selected", BG_CARD)],
            foreground=[("selected", FG_PRIMARY)])
        style.configure("TScrollbar", background=BG_HEADER, troughcolor=BG_DARK,
            arrowcolor=FG_DIM, bordercolor=BG_DARK, relief="flat")
        style.configure("TProgressbar", troughcolor=BG_HEADER, background=ACCENT2, bordercolor=BG_DARK)

    # ──────────────────────────────────────────────────────────────────────────
    # UI PRINCIPAL
    # ──────────────────────────────────────────────────────────────────────────
    def _build_ui(self):
        title_bar = tk.Frame(self.root, bg=BG_DARK)
        title_bar.pack(fill="x", padx=14, pady=(12, 0))
        tk.Label(title_bar, text="⬡  SAN FABRIC MANAGER",
                 bg=BG_DARK, fg=FG_PRIMARY, font=("Segoe UI", 15, "bold")).pack(side="left")
        tk.Label(title_bar, text="Brocade  ·  v1.0",
                 bg=BG_DARK, fg=FG_DIM, font=("Segoe UI", 10)).pack(side="left", padx=12)

        conn_frame = ttk.LabelFrame(self.root, text=" 1 · Selección de Switch SAN ")
        conn_frame.pack(fill="x", padx=14, pady=(10, 4))
        ttk.Label(conn_frame, text="Dispositivo:").grid(row=0, column=0, padx=8, pady=10, sticky="e")
        self.switch_selector = ttk.Combobox(conn_frame, values=list(CONFIG_SWITCHES.keys()),
            state="readonly", width=32)
        self.switch_selector.grid(row=0, column=1, padx=6, pady=10, sticky="w")
        if CONFIG_SWITCHES:
            self.switch_selector.current(0)
        self.switch_selector.bind("<<ComboboxSelected>>", self._on_switch_changed)
        self.btn_connect = ttk.Button(conn_frame, text="⚡  Conectar y Auditar SAN",
            style="Accent.TButton", command=self.start_ssh_thread)
        self.btn_connect.grid(row=0, column=2, padx=14, pady=10)
        self.lbl_status = ttk.Label(conn_frame, text="Estado: Listo para conectar",
            foreground=FG_DIM, font=FONT_BOLD)
        self.lbl_status.grid(row=0, column=3, padx=8, pady=10)
        self.progress = ttk.Progressbar(conn_frame, mode="indeterminate", length=220)
        self.progress.grid(row=0, column=4, padx=8, pady=10)

        search_frame = ttk.LabelFrame(self.root, text=" 2 · Filtro de Búsqueda y Exportación ")
        search_frame.pack(fill="x", padx=14, pady=4)
        ttk.Label(search_frame, text="Buscar (Alias / WWN / Puerto / Estado):").pack(side="left", padx=8, pady=10)
        self.entry_search = ttk.Entry(search_frame, width=32)
        self.entry_search.pack(side="left", padx=6, pady=10)
        self.entry_search.bind("<Return>", lambda e: self.filter_data())
        ttk.Button(search_frame, text="Buscar",  command=self.filter_data).pack(side="left", padx=4)
        ttk.Button(search_frame, text="✕  Limpiar", command=self.clear_filter).pack(side="left", padx=4)
        ttk.Button(search_frame, text="Copiar WWN seleccionado",
            command=self.copy_wwn_clipboard).pack(side="left", padx=4)
        ttk.Button(search_frame, text="Guardar LOG",
            command=self.export_to_log, style="Accent.TButton").pack(side="right", padx=14)
        self.lbl_stats = ttk.Label(search_frame, text="", foreground=FG_DIM, font=FONT_UI)
        self.lbl_stats.pack(side="right", padx=10)

        bottom_frame = ttk.LabelFrame(self.root,
            text=" 3 · Mapeo de Puertos  [DOBLE CLIC → Diagnóstico avanzado + Semáforo GBIC] ")
        bottom_frame.pack(fill="both", expand=True, padx=14, pady=(4, 10))

        columns = ("port", "index", "slot", "type", "speed", "status", "wwn", "alias")
        self.tree = ttk.Treeview(bottom_frame, columns=columns, show="headings", selectmode="browse")
        headers = {
            "port":   ("Puerto",         55),  "index":  ("Index",          55),
            "slot":   ("Slot",           50),  "type":   ("Tipo",           65),
            "speed":  ("Velocidad",      75),  "status": ("Estado",         90),
            "wwn":    ("WWN Conectado", 200),  "alias":  ("Alias en la SAN", 280),
        }
        for col, (label, width) in headers.items():
            self.tree.heading(col, text=label, command=lambda c=col: self._sort_column(c))
            self.tree.column(col, width=width,
                anchor="center" if col not in ("wwn", "alias") else "w")
        self.tree.tag_configure("online",    background="#0d2818", foreground=FG_GREEN)
        self.tree.tag_configure("offline",   background="#2d1117", foreground=FG_RED)
        self.tree.tag_configure("no_light",  background="#2b2200", foreground=FG_YELLOW)
        self.tree.tag_configure("no_module", background="#1c1c1c", foreground=FG_DIM)
        self.tree.tag_configure("odd",       background="#13191f")
        self.tree.bind("<Double-1>", self.on_port_double_click)
        vsb = ttk.Scrollbar(bottom_frame, orient="vertical",   command=self.tree.yview)
        hsb = ttk.Scrollbar(bottom_frame, orient="horizontal", command=self.tree.xview)
        self.tree.configure(yscrollcommand=vsb.set, xscrollcommand=hsb.set)
        self.tree.grid(row=0, column=0, sticky="nsew", padx=(5, 0), pady=5)
        vsb.grid(row=0, column=1, sticky="ns", pady=5)
        hsb.grid(row=1, column=0, sticky="ew", padx=5)
        bottom_frame.rowconfigure(0, weight=1)
        bottom_frame.columnconfigure(0, weight=1)

        bar = tk.Frame(self.root, bg=BG_HEADER, height=22)
        bar.pack(fill="x", side="bottom")
        self.lbl_footer = tk.Label(bar, text="SAN Fabric Manager — Listo",
            bg=BG_HEADER, fg=FG_DIM, font=("Segoe UI", 8), anchor="w")
        self.lbl_footer.pack(side="left", padx=10)
        tk.Label(bar, text=f"Brocade SAN Manager v1.0",
            bg=BG_HEADER, fg=FG_DIM, font=("Segoe UI", 8)).pack(side="right", padx=10)

    def _sort_column(self, col):
        rev = self._sort_reverse.get(col, False)
        self.current_filtered.sort(key=lambda r: r.get(col, ""), reverse=rev)
        self._sort_reverse[col] = not rev
        self.update_table(self.current_filtered)

    def _on_switch_changed(self, _):
        selected = self.switch_selector.get()
        if selected != self._last_switch:
            self.all_data = []; self.current_filtered = []; self.raw_zoneshow = ""
            self.update_table([])
            self.lbl_status.config(text="Estado: Listo para conectar", foreground=FG_DIM)
            self.lbl_stats.config(text="")

    # ──────────────────────────────────────────────────────────────────────────
    # CONEXIÓN SSH
    # ──────────────────────────────────────────────────────────────────────────
    def start_ssh_thread(self):
        selected_name = self.switch_selector.get()
        if not selected_name:
            messagebox.showwarning("Atención", "Por favor selecciona un switch.")
            return
        self.btn_connect.config(state="disabled")
        self.lbl_status.config(text=f"Conectando a {selected_name}…", foreground=FG_YELLOW)
        self.progress.start(12)
        creds = CONFIG_SWITCHES[selected_name]
        threading.Thread(target=self.fetch_brocade_data, args=(creds, selected_name), daemon=True).start()

    def fetch_brocade_data(self, creds, switch_name):
        ssh = paramiko.SSHClient()
        ssh.set_missing_host_key_policy(paramiko.AutoAddPolicy())
        try:
            ssh.connect(creds["ip"], username=creds["usuario"], password=creds["password"], timeout=10)
            def run(cmd):
                _, stdout, _ = ssh.exec_command(cmd)
                return stdout.read().decode("utf-8", errors="replace")
            switchshow_out    = run("switchshow")
            aliasshow_out     = run("alishow")
            self.raw_zoneshow = run("zoneshow")
            ssh.close()
            alias_map    = self.parse_aliasshow(aliasshow_out)
            parsed_ports = self.parse_switchshow(switchshow_out, alias_map)
            self.root.after(0, lambda: self.upload_success_ui(parsed_ports, switch_name))
        except Exception as e:
            self.root.after(0, lambda: self.upload_failure_ui(str(e)))

    def upload_success_ui(self, parsed_ports, switch_name):
        self.all_data = parsed_ports; self.current_filtered = list(self.all_data)
        self._last_switch = switch_name
        self.progress.stop(); self.btn_connect.config(state="normal")
        self.lbl_status.config(text=" Datos obtenidos con éxito", foreground=FG_GREEN)
        self.update_table(self.all_data); self._refresh_stats(self.all_data)
        self.lbl_footer.config(text=f"Conectado a: {switch_name}  ·  {datetime.now().strftime('%d/%m/%Y %H:%M:%S')}")

    def upload_failure_ui(self, err_msg):
        self.progress.stop(); self.btn_connect.config(state="normal")
        self.lbl_status.config(text="Error de Conexión", foreground=FG_RED)
        messagebox.showerror("Error de Conexión", f"No se pudo comunicar con el switch:\n{err_msg}")

    # ──────────────────────────────────────────────────────────────────────────
    # PARSERS
    # ──────────────────────────────────────────────────────────────────────────
    def parse_aliasshow(self, output):
        alias_dict = {}; current_alias = None
        for line in output.split("\n"):
            line = line.strip()
            if line.lower().startswith("alias:"):
                parts = line.split(); current_alias = parts[1] if len(parts) > 1 else None
            elif current_alias:
                wwn_match = re.search(r"([0-9a-fA-F]{2}:){7}[0-9a-fA-F]{2}", line)
                if wwn_match:
                    alias_dict[wwn_match.group(0).lower()] = current_alias
        return alias_dict

    def parse_switchshow(self, output, alias_map):
        parsed = []
        port_pattern = re.compile(
            r"^\s*(\d+)\s+(\d+)\s+(?:(\d+)\s+)?\s*(\S+)\s+(\S+)\s+(\S+)"
            r"\s+(Online|Offline|No_Light|No_Module)", re.IGNORECASE)
        for line in output.split("\n"):
            m = port_pattern.search(line)
            if not m: continue
            port_num = m.group(1); idx = m.group(2); slot = m.group(3) or "0"
            port_type = m.group(5); speed = m.group(6); status = m.group(7)
            wwn_m = re.search(r"([0-9a-fA-F]{2}:){7}[0-9a-fA-F]{2}", line)
            wwn   = wwn_m.group(0).lower() if wwn_m else ""
            alias = alias_map.get(wwn, "Sin Alias") if wwn else ""
            parsed.append({"port": port_num, "index": idx, "slot": slot,
                "type": port_type, "speed": speed, "status": status, "wwn": wwn, "alias": alias})
        return parsed

    def update_table(self, data_list):
        for item in self.tree.get_children(): self.tree.delete(item)
        for i, row in enumerate(data_list):
            sk = row["status"].lower().replace(" ", "_").replace("-", "_")
            tag = sk if sk in ("online", "offline", "no_light", "no_module") else ("odd" if i % 2 else "")
            self.tree.insert("", tk.END, tags=(tag,), values=(
                row["port"], row["index"], row["slot"], row["type"],
                row["speed"], row["status"], row["wwn"], row["alias"]))

    def _refresh_stats(self, data):
        if not data: self.lbl_stats.config(text=""); return
        total = len(data); online = sum(1 for r in data if r["status"].lower() == "online")
        no_alias = sum(1 for r in data if r["alias"] in ("Sin Alias", ""))
        self.lbl_stats.config(
            text=f"Total: {total}  ·  🟢 {online}  ·  🔴 {total-online}  · Sin Alias: {no_alias}",
            foreground=FG_DIM)

    def filter_data(self):
        if not self.all_data:
            messagebox.showwarning("Sin Datos", "Primero conecta a un switch."); return
        term = self.entry_search.get().strip().lower()
        if not term:
            self.current_filtered = list(self.all_data)
        else:
            self.current_filtered = [r for r in self.all_data if
                term in r["wwn"].lower() or term in r["alias"].lower() or
                term in r["port"].lower() or term in r["status"].lower() or term in r["type"].lower()]
        self.update_table(self.current_filtered); self._refresh_stats(self.current_filtered)

    def clear_filter(self):
        self.entry_search.delete(0, tk.END)
        self.current_filtered = list(self.all_data)
        self.update_table(self.all_data); self._refresh_stats(self.all_data)

    def copy_wwn_clipboard(self):
        item = self.tree.selection()
        if not item: messagebox.showinfo("Atención", "Selecciona primero una fila."); return
        wwn = self.tree.item(item, "values")[6]
        if not wwn: messagebox.showinfo("Sin WWN", "El puerto no tiene WWN."); return
        self.root.clipboard_clear(); self.root.clipboard_append(wwn)
        self.lbl_footer.config(text=f"WWN copiado: {wwn}")

    # ──────────────────────────────────────────────────────────────────────────
    # DOBLE CLIC → DIAGNÓSTICO
    # ──────────────────────────────────────────────────────────────────────────
    def on_port_double_click(self, event):
        item = self.tree.selection()
        if not item: return
        values = self.tree.item(item, "values")
        port_num = values[0]; wwn_target = values[6]; alias_tgt = values[7]
        if not wwn_target:
            messagebox.showinfo("Puerto Vacío", f"El puerto {port_num} no tiene WWN activo."); return
        dw = tk.Toplevel(self.root)
        dw.title(f"Diagnóstico Avanzado — Puerto {port_num}  |  {alias_tgt}")
        dw.geometry("980x740"); dw.configure(bg=BG_DARK)
        self._apply_dark_theme()
        lbl_loading = ttk.Label(dw,
            text="Consultando telemetría de salud, GBIC y zonificación…",
            font=("Segoe UI", 11, "italic"))
        lbl_loading.pack(pady=24)
        prog = ttk.Progressbar(dw, mode="indeterminate", length=350)
        prog.pack(); prog.start(10)
        creds = CONFIG_SWITCHES[self.switch_selector.get()]
        threading.Thread(target=self.fetch_port_health,
            args=(creds, port_num, wwn_target, alias_tgt, dw, lbl_loading, prog), daemon=True).start()

    def fetch_port_health(self, creds, port_num, wwn, alias, window, loading_label, prog):
        ssh = paramiko.SSHClient()
        ssh.set_missing_host_key_policy(paramiko.AutoAddPolicy())
        try:
            ssh.connect(creds["ip"], username=creds["usuario"], password=creds["password"], timeout=10)
            def run(cmd):
                _, stdout, _ = ssh.exec_command(cmd)
                return stdout.read().decode("utf-8", errors="replace")
            portshow_raw  = run(f"portErrShow {port_num}")
            sfpshow_raw   = run(f"sfpshow {port_num}")
            portstats_raw = run(f"portshow {port_num}")
            ssh.close()
            zones = self.extract_zones_for_wwn(wwn, alias)
            self.root.after(0, lambda: self.render_health_window(
                window, loading_label, prog, port_num, wwn, alias,
                portshow_raw, sfpshow_raw, portstats_raw, zones))
        except Exception as e:
            self.root.after(0, lambda: (prog.stop(),
                loading_label.config(text=f"✖  Error:\n{e}", foreground=FG_RED)))

    # ──────────────────────────────────────────────────────────────────────────
    # ZONAS
    # ──────────────────────────────────────────────────────────────────────────
    def extract_zones_for_wwn(self, wwn, alias):
        if not self.raw_zoneshow: return []
        coincidencias = []; wwn_clean = wwn.replace(":", "").lower()
        alias_clean = alias.lower() if alias and alias != "Sin Alias" else None
        for block in re.split(r"zone:\s+", self.raw_zoneshow):
            lines = block.split("\n"); zone_name = lines[0].strip()
            block_low = block.lower().replace(":", "")
            if wwn_clean in block_low or (alias_clean and alias_clean in block.lower()):
                miembros = [l.strip() for l in lines[1:] if l.strip()
                    and not l.strip().startswith(("defined", "effective"))]
                coincidencias.append({"zona": zone_name, "miembros": miembros})
        return coincidencias

    # ──────────────────────────────────────────────────────────────────────────
    # RENDER VENTANA DE DIAGNÓSTICO
    # ──────────────────────────────────────────────────────────────────────────
    def render_health_window(self, window, loading_label, prog,
                             port, wwn, alias, portshow, sfpshow, portstats, zones):
        loading_label.destroy(); prog.stop(); prog.destroy()

        hdr = tk.Frame(window, bg=BG_HEADER, pady=10)
        hdr.pack(fill="x")
        tk.Label(hdr, text=f"Puerto {port}", bg=BG_HEADER, fg=ACCENT2,
                 font=("Segoe UI", 13, "bold")).pack(side="left", padx=18)
        tk.Label(hdr, text=f"Alias: {alias}", bg=BG_HEADER, fg=FG_PRIMARY,
                 font=("Segoe UI", 11)).pack(side="left", padx=6)
        tk.Label(hdr, text=f"WWN: {wwn}", bg=BG_HEADER, fg=FG_DIM,
                 font=FONT_MONO).pack(side="left", padx=12)

        def export_detail():
            self._export_detail_log(port, wwn, alias, portshow, sfpshow, portstats, zones)
        ttk.Button(hdr, text="Exportar Diagnóstico a LOG",
                   command=export_detail, style="Accent.TButton").pack(side="right", padx=18)

        nb = ttk.Notebook(window)
        nb.pack(fill="both", expand=True, padx=10, pady=8)

        # ── Tab 0: SEMÁFORO GBIC ★ NUEVA PESTAÑA ──────────────────────────────
        self._build_sfp_semaforo_tab(nb, sfpshow, port)

        # ── Tab 1: Zonificación ───────────────────────────────────────────────
        tab_zone = ttk.Frame(nb)
        nb.add(tab_zone, text="Camino de Zonificación  ")
        txt_zone = scrolledtext.ScrolledText(tab_zone, wrap="word", font=FONT_MONO,
            bg=BG_CARD, fg=FG_PRIMARY, insertbackground=FG_PRIMARY, bd=0, relief="flat")
        txt_zone.pack(fill="both", expand=True, padx=6, pady=6)
        txt_zone.insert(tk.END, f"{'='*70}\n  ANÁLISIS DE CAMINO — ALIAS: {alias}\n  WWN: {wwn}\n{'='*70}\n\n")
        if not zones:
            txt_zone.insert(tk.END, " ALERTA: Este WWN está online pero NO tiene Zona activa asignada.\n")
        else:
            for z in zones:
                txt_zone.insert(tk.END, f"  ZONA ACTIVA: [ {z['zona']} ]\n  Dispositivos en este camino:\n")
                for mb in z["miembros"]:
                    is_me = wwn.replace(":", "") in mb.replace(":", "") or \
                            (alias and alias != "Sin Alias" and alias in mb)
                    mark = "  ➡  (Este equipo)" if is_me else "   •"
                    txt_zone.insert(tk.END, f"{mark}  {mb}\n")
                txt_zone.insert(tk.END, f"{'─'*70}\n\n")
        txt_zone.config(state="disabled")

        # ── Tab 2: sfpshow — resumen visual + texto crudo ────────────────────
        tab_sfp = ttk.Frame(nb)
        nb.add(tab_sfp, text=" Estadísticas GBIC (sfpshow)  ")
        self._build_sfp_stats_panel(tab_sfp, sfpshow)

        # ── Tab 3: portErrShow ────────────────────────────────────────────────
        tab_port = ttk.Frame(nb)
        nb.add(tab_port, text=" portErrShow  ")
        txt_port = scrolledtext.ScrolledText(tab_port, wrap="word", font=FONT_MONO,
            bg=BG_CARD, fg=FG_PRIMARY, insertbackground=FG_PRIMARY, bd=0, relief="flat")
        txt_port.pack(fill="both", expand=True, padx=6, pady=6)
        txt_port.insert(tk.END, portshow); txt_port.config(state="disabled")

        # ── Tab 4: portshow ───────────────────────────────────────────────────
        tab_ps = ttk.Frame(nb)
        nb.add(tab_ps, text="  portshow  ")
        txt_ps = scrolledtext.ScrolledText(tab_ps, wrap="word", font=FONT_MONO,
            bg=BG_CARD, fg=FG_PRIMARY, insertbackground=FG_PRIMARY, bd=0, relief="flat")
        txt_ps.pack(fill="both", expand=True, padx=6, pady=6)
        txt_ps.insert(tk.END, portstats); txt_ps.config(state="disabled")

    # ══════════════════════════════════════════════════════════════════════════
    #  TAB ESTADÍSTICAS GBIC — resumen visual grande + texto crudo
    # ══════════════════════════════════════════════════════════════════════════
    def _build_sfp_stats_panel(self, parent, sfpshow_text):
        """Panel con métricas en grande (RX/TX/Temp/Corriente/Voltaje) + sfpshow crudo abajo."""

        # ── Extraer todos los valores clave ──────────────────────────────────
        fields = {
            "rx":      ("No detectado", re.compile(r"rx power",      re.IGNORECASE)),
            "tx":      ("No detectado", re.compile(r"tx power",      re.IGNORECASE)),
            "temp":    ("No detectado", re.compile(r"temperature",   re.IGNORECASE)),
            "current": ("No detectado", re.compile(r"^current\s*:",  re.IGNORECASE)),
            "voltage": ("No detectado", re.compile(r"^voltage\s*:",  re.IGNORECASE)),
            "vendor":  ("No detectado", re.compile(r"vendor name",   re.IGNORECASE)),
            "serial":  ("No detectado", re.compile(r"serial no",     re.IGNORECASE)),
            "pn":      ("No detectado", re.compile(r"vendor pn",     re.IGNORECASE)),
            "wave":    ("No detectado", re.compile(r"wavelength",    re.IGNORECASE)),
            "laser":   ("No detectado", re.compile(r"laser type",    re.IGNORECASE)),
            "speed":   ("No detectado", re.compile(r"speed capab|port speed", re.IGNORECASE)),
        }
        vals = {k: v[0] for k, v in fields.items()}
        for line in sfpshow_text.split("\n"):
            s = line.strip()
            for key, (_, pat) in fields.items():
                if pat.search(s):
                    m = re.search(r":\s*(.+)", s)
                    if m:
                        vals[key] = m.group(1).strip()
                    break

        thresholds, _ = _detect_sfp_type(sfpshow_text)
        rx_dbm  = _parse_dbm(vals["rx"])
        tx_dbm  = _parse_dbm(vals["tx"])
        rx_s, _ = _semaforo_color(rx_dbm,  thresholds["rx"][0],  thresholds["rx"][1])
        tx_s, _ = _semaforo_color(tx_dbm,  thresholds["tx"][0],  thresholds["tx"][1])
        tp_s, _ = _semaforo_temp(vals["temp"], thresholds["temp"])

        STATE_FG = {"GREEN": FG_GREEN, "YELLOW": FG_YELLOW, "RED": FG_RED, "GRAY": FG_DIM}

        # ── Panel superior: tarjetas grandes ─────────────────────────────────
        top = tk.Frame(parent, bg=BG_HEADER)
        top.pack(fill="x", padx=0, pady=0)

        # Título
        tk.Label(top, text="  Muestreo Digital del Transceptor Óptico (SFP)",
                 bg=BG_HEADER, fg=ACCENT2,
                 font=("Segoe UI", 11, "bold")).pack(anchor="w", padx=10, pady=(10, 6))

        # Tarjetas RX / TX / Temperatura
        cards_row = tk.Frame(top, bg=BG_HEADER)
        cards_row.pack(fill="x", padx=10, pady=(0, 8))

        def _card(parent_frame, title, value, unit_hint, state_key, col):
            sc      = SEMA_COLORS[state_key]
            fg_val  = STATE_FG.get(state_key, FG_DIM)
            card    = tk.Frame(parent_frame, bg=BG_CARD,
                               highlightbackground=sc["on"] if state_key != "GRAY" else BORDER,
                               highlightthickness=2)
            card.grid(row=0, column=col, padx=6, pady=4, sticky="nsew")
            parent_frame.columnconfigure(col, weight=1)

            # LED de estado arriba a la derecha
            led_row = tk.Frame(card, bg=BG_CARD)
            led_row.pack(fill="x", padx=10, pady=(8, 0))
            tk.Label(led_row, text=title, bg=BG_CARD, fg=FG_DIM,
                     font=("Segoe UI", 9, "bold")).pack(side="left")
            dot = tk.Canvas(led_row, width=14, height=14, bg=BG_CARD, highlightthickness=0)
            dot.pack(side="right")
            dot.create_oval(1, 1, 13, 13, fill=sc["on"], outline=sc["on"])

            # Valor en grande
            tk.Label(card, text=value, bg=BG_CARD, fg=fg_val,
                     font=("Consolas", 18, "bold"), wraplength=280,
                     justify="center").pack(padx=12, pady=(6, 2))

            # Hint de unidad / rango
            tk.Label(card, text=unit_hint, bg=BG_CARD, fg=FG_DIM,
                     font=("Segoe UI", 8)).pack(padx=12, pady=(0, 10))

        _card(cards_row, "RX Power",
              vals["rx"],
              f"Rango óptimo: {thresholds['rx'][0]} a {thresholds['rx'][1]} dBm",
              rx_s, 0)
        _card(cards_row, "TX Power",
              vals["tx"],
              f"Rango óptimo: {thresholds['tx'][0]} a {thresholds['tx'][1]} dBm",
              tx_s, 1)
        _card(cards_row, "Temperatura",
              vals["temp"],
              f"Límite máximo: {thresholds['temp']} °C",
              tp_s, 2)

        # Fila secundaria: Corriente / Voltaje / Vendor info
        info_row = tk.Frame(top, bg=BG_HEADER)
        info_row.pack(fill="x", padx=16, pady=(0, 10))

        def _kv(f, label, value, fg=FG_PRIMARY):
            tk.Label(f, text=label, bg=BG_HEADER, fg=FG_DIM,
                     font=("Segoe UI", 9)).pack(side="left")
            tk.Label(f, text=value + "   ", bg=BG_HEADER, fg=fg,
                     font=("Consolas", 10, "bold")).pack(side="left")

        _kv(info_row, "Corriente: ",    vals["current"], FG_PRIMARY)
        _kv(info_row, "Voltaje: ",      vals["voltage"], FG_PRIMARY)
        _kv(info_row, "Vendor: ",       vals["vendor"],  ACCENT2)
        _kv(info_row, "S/N: ",          vals["serial"],  FG_DIM)
        _kv(info_row, "P/N: ",          vals["pn"],      FG_DIM)
        _kv(info_row, "Láser: ",        vals["laser"],   FG_PRIMARY)
        _kv(info_row, "λ: ",            vals["wave"],    FG_PRIMARY)

        tk.Frame(parent, bg=BORDER, height=1).pack(fill="x")

        # ── Panel inferior: texto crudo del sfpshow ──────────────────────────
        lbl_raw = tk.Label(parent, text="  Salida completa de sfpshow:",
                           bg=BG_DARK, fg=FG_DIM, font=("Segoe UI", 8, "bold"), anchor="w")
        lbl_raw.pack(fill="x", padx=8, pady=(4, 0))

        txt_sfp = scrolledtext.ScrolledText(parent, wrap="word", font=FONT_MONO,
            bg=BG_CARD, fg=FG_PRIMARY, insertbackground=FG_PRIMARY, bd=0, relief="flat")
        txt_sfp.pack(fill="both", expand=True, padx=6, pady=(2, 6))
        txt_sfp.insert(tk.END, sfpshow_text)
        txt_sfp.config(state="disabled")

    # ══════════════════════════════════════════════════════════════════════════
    #  ★★★  TAB SEMÁFORO GBIC — NUEVO  ★★★
    # ══════════════════════════════════════════════════════════════════════════
    def _build_sfp_semaforo_tab(self, notebook, sfpshow_text, port_num):
        tab = ttk.Frame(notebook)
        notebook.add(tab, text="  🚦  Semáforo GBIC  ")

        thresholds, sfp_key = _detect_sfp_type(sfpshow_text)

        rx_raw = tx_raw = temp_raw = "No detectado"
        current_raw = voltage_raw = "No detectado"
        alarm_flags = warn_flags = "No detectado"

        for line in sfpshow_text.split("\n"):
            s = line.strip()
            if re.search(r"rx power", s, re.IGNORECASE):
                m = re.search(r":\s*(.+)", s)
                if m: rx_raw = m.group(1).strip()
            elif re.search(r"tx power", s, re.IGNORECASE):
                m = re.search(r":\s*(.+)", s)
                if m: tx_raw = m.group(1).strip()
            elif re.search(r"temperature", s, re.IGNORECASE):
                m = re.search(r":\s*(.+)", s)
                if m: temp_raw = m.group(1).strip()
            elif re.search(r"^current\s*:", s, re.IGNORECASE):
                m = re.search(r":\s*(.+)", s)
                if m: current_raw = m.group(1).strip()
            elif re.search(r"^voltage\s*:", s, re.IGNORECASE):
                m = re.search(r":\s*(.+)", s)
                if m: voltage_raw = m.group(1).strip()
            elif re.search(r"alarm flag", s, re.IGNORECASE):
                alarm_flags = s
            elif re.search(r"warn flag", s, re.IGNORECASE):
                warn_flags = s

        rx_dbm   = _parse_dbm(rx_raw)
        tx_dbm   = _parse_dbm(tx_raw)

        rx_state,   rx_msg   = _semaforo_color(rx_dbm,   thresholds["rx"][0], thresholds["rx"][1])
        tx_state,   tx_msg   = _semaforo_color(tx_dbm,   thresholds["tx"][0], thresholds["tx"][1])
        temp_state, temp_msg = _semaforo_temp(temp_raw, thresholds["temp"])

        # Estado general = el peor de los tres
        _order = {"RED": 3, "YELLOW": 2, "GREEN": 1, "GRAY": 0}
        overall_key = max([rx_state, tx_state, temp_state], key=lambda x: _order.get(x, 0))
        overall = SEMA_COLORS[overall_key]

        # Alarmas y warnings desde los flags
        alarmas_activas, warnings_activos = _semaforo_flags(sfpshow_text)

        # ── Layout general ────────────────────────────────────────────────────
        main_frame = tk.Frame(tab, bg=BG_DARK)
        main_frame.pack(fill="both", expand=True, padx=8, pady=8)

        left = tk.Frame(main_frame, bg=BG_DARK, width=220)
        left.pack(side="left", fill="y", padx=(0, 10))
        left.pack_propagate(False)

        right = tk.Frame(main_frame, bg=BG_DARK)
        right.pack(side="left", fill="both", expand=True)

        # ── Tipo de SFP detectado ─────────────────────────────────────────────
        tk.Label(left, text="Tipo de SFP detectado:", bg=BG_DARK, fg=FG_DIM,
                 font=("Segoe UI", 9)).pack(pady=(8, 0))
        tk.Label(left, text=thresholds["label"], bg=BG_DARK, fg=ACCENT2,
                 font=("Segoe UI", 9, "bold"), wraplength=200, justify="center").pack(pady=(2, 12))

        # ── SEMÁFORO VISUAL ────────────────────────────────────────────────────
        tk.Label(left, text="Estado General del GBIC", bg=BG_DARK, fg=FG_DIM,
                 font=FONT_BOLD).pack()
        canvas = tk.Canvas(left, width=100, height=260, bg=BG_CARD,
                           highlightbackground=BORDER, highlightthickness=1)
        canvas.pack(pady=8)

        # Carcasa del semáforo
        canvas.create_rectangle(15, 5, 85, 255, fill="#0a0c10", outline=BORDER, width=2)

        sema_order = [
            ("RED",    "ALARMA",    60),
            ("YELLOW", "ADVERTENCIA", 130),
            ("GREEN",  "ÓPTIMO",   200),
        ]
        for color_key, label, cy in sema_order:
            sc = SEMA_COLORS[color_key]
            is_on = (color_key == overall_key)
            fill_color = sc["on"] if is_on else sc["off"]
            # Glow effect para el encendido
            if is_on:
                canvas.create_oval(22, cy-32, 78, cy+32,
                    fill=fill_color, outline=fill_color, width=0)
                canvas.create_oval(26, cy-28, 74, cy+28,
                    fill=fill_color, outline="#ffffff", width=1)
            else:
                canvas.create_oval(26, cy-28, 74, cy+28,
                    fill=fill_color, outline=BORDER, width=1)

        # Etiqueta estado
        tk.Label(left, text=overall["label"], bg=BG_DARK, fg=overall["fg"],
                 font=("Segoe UI", 13, "bold")).pack(pady=4)

        # Alarmas de flags activas
        if alarmas_activas:
            tk.Label(left, text="⚠ ALARM FLAGS ACTIVOS", bg=BG_DARK, fg=FG_RED,
                     font=("Segoe UI", 8, "bold")).pack(pady=(8, 2))
            for a in alarmas_activas:
                tk.Label(left, text=a, bg=BG_DARK, fg=FG_RED,
                         font=("Consolas", 7), wraplength=200, justify="left").pack(anchor="w", padx=5)
        if warnings_activos:
            tk.Label(left, text="⚠ WARN FLAGS ACTIVOS", bg=BG_DARK, fg=FG_YELLOW,
                     font=("Segoe UI", 8, "bold")).pack(pady=(8, 2))
            for w in warnings_activos:
                tk.Label(left, text=w, bg=BG_DARK, fg=FG_YELLOW,
                         font=("Consolas", 7), wraplength=200, justify="left").pack(anchor="w", padx=5)

        # ── PANEL DERECHO: tabla de indicadores ──────────────────────────────
        tk.Label(right, text="Análisis Detallado de Parámetros Ópticos",
                 bg=BG_DARK, fg=FG_PRIMARY,
                 font=("Segoe UI", 11, "bold")).pack(anchor="w", pady=(8, 6))

        # Tabla de indicadores con barra de estado
        indicadores = [
            ("RX Power",    rx_raw,      rx_state,   rx_msg,
             f"Rango óptimo: {thresholds['rx'][0]} a {thresholds['rx'][1]} dBm"),
            ("TX Power",    tx_raw,      tx_state,   tx_msg,
             f"Rango óptimo: {thresholds['tx'][0]} a {thresholds['tx'][1]} dBm"),
            ("Temperatura", temp_raw,    temp_state, temp_msg,
             f"Límite máximo: {thresholds['temp']} °C"),
            ("Corriente",   current_raw, "GRAY",     current_raw,
             "Rango típico: 4 – 12 mAmps (depende del SFP)"),
            ("Voltaje",     voltage_raw, "GRAY",     voltage_raw,
             "Rango típico: 3100 – 3500 mVolts"),
        ]

        for i, (param, raw_val, state, msg, hint) in enumerate(indicadores):
            sc      = SEMA_COLORS[state]
            row_bg  = "#13191f" if i % 2 else BG_CARD

            row = tk.Frame(right, bg=row_bg, pady=6)
            row.pack(fill="x", padx=4, pady=2)

            # Indicador LED pequeño
            led = tk.Canvas(row, width=18, height=18, bg=row_bg,
                            highlightthickness=0)
            led.pack(side="left", padx=(10, 6))
            led.create_oval(2, 2, 16, 16, fill=sc["on"], outline=sc["on"])

            # Nombre del parámetro
            tk.Label(row, text=f"{param}:", bg=row_bg, fg=FG_DIM,
                     font=FONT_BOLD, width=13, anchor="w").pack(side="left")

            # Valor medido
            tk.Label(row, text=raw_val, bg=row_bg, fg=sc["fg"],
                     font=("Consolas", 10, "bold"), width=28, anchor="w").pack(side="left", padx=6)

            # Evaluación
            tk.Label(row, text=msg, bg=row_bg, fg=sc["fg"],
                     font=("Segoe UI", 9), anchor="w").pack(side="left", padx=4)

        # ── Tabla de umbrales de referencia ──────────────────────────────────
        sep_frame = tk.Frame(right, bg=BORDER, height=1)
        sep_frame.pack(fill="x", padx=4, pady=(14, 6))

        tk.Label(right, text=f"Tabla de Umbrales de Referencia — {thresholds['label']}",
                 bg=BG_DARK, fg=ACCENT2,
                 font=("Segoe UI", 10, "bold")).pack(anchor="w", padx=4, pady=(0, 6))

        # Encabezado de tabla
        hdr_frame = tk.Frame(right, bg=BG_HEADER)
        hdr_frame.pack(fill="x", padx=4)
        for col_text, col_w in [("Parámetro", 16), ("Mínimo", 12), ("Máximo", 12),
                                 ("Tu Valor", 14), ("Estado", 14)]:
            tk.Label(hdr_frame, text=col_text, bg=BG_HEADER, fg=ACCENT2,
                     font=("Segoe UI", 9, "bold"), width=col_w, anchor="w").pack(side="left", padx=4)

        # Filas de tabla
        tabla_rows = [
            ("RX Power (dBm)",
             str(thresholds["rx"][0]), str(thresholds["rx"][1]),
             f"{rx_dbm:.1f}" if rx_dbm is not None else "N/A",
             SEMA_COLORS[rx_state]["label"], rx_state),
            ("TX Power (dBm)",
             str(thresholds["tx"][0]), str(thresholds["tx"][1]),
             f"{tx_dbm:.1f}" if tx_dbm is not None else "N/A",
             SEMA_COLORS[tx_state]["label"], tx_state),
            ("Temperatura (°C)",
             "−20", str(thresholds["temp"]),
             re.search(r"(-?\d+\.?\d*)", temp_raw).group(1) if re.search(r"(-?\d+\.?\d*)", temp_raw) else "N/A",
             SEMA_COLORS[temp_state]["label"], temp_state),
        ]

        for j, (p, mn, mx, val, estado, state_key) in enumerate(tabla_rows):
            sc     = SEMA_COLORS[state_key]
            bg     = "#13191f" if j % 2 else BG_CARD
            trow   = tk.Frame(right, bg=bg)
            trow.pack(fill="x", padx=4)
            for text, width, fg in [
                (p,      16, FG_DIM),
                (mn,     12, FG_PRIMARY),
                (mx,     12, FG_PRIMARY),
                (val,    14, sc["fg"]),
                (estado, 14, sc["fg"]),
            ]:
                tk.Label(trow, text=text, bg=bg, fg=fg,
                         font=FONT_MONO, width=width, anchor="w").pack(side="left", padx=4, pady=4)

        # ── Leyenda del semáforo ──────────────────────────────────────────────
        sep2 = tk.Frame(right, bg=BORDER, height=1)
        sep2.pack(fill="x", padx=4, pady=(14, 6))

        leyenda_frame = tk.Frame(right, bg=BG_DARK)
        leyenda_frame.pack(anchor="w", padx=4, pady=(0, 8))
        tk.Label(leyenda_frame, text="Leyenda:", bg=BG_DARK, fg=FG_DIM,
                 font=FONT_BOLD).pack(side="left", padx=(0, 12))
        for state_key, desc in [
            ("GREEN",  "Dentro del rango óptimo — no requiere acción"),
            ("YELLOW", f"Dentro del margen de advertencia (±{WARN_MARGIN} dBm del límite) — monitorear"),
            ("RED",    "Fuera del rango permitido — requiere intervención"),
            ("GRAY",   "Sin datos / No aplica"),
        ]:
            sc = SEMA_COLORS[state_key]
            dot = tk.Canvas(leyenda_frame, width=12, height=12, bg=BG_DARK, highlightthickness=0)
            dot.pack(side="left", padx=(6, 2))
            dot.create_oval(0, 0, 12, 12, fill=sc["on"], outline=sc["on"])
            tk.Label(leyenda_frame, text=desc + "  ", bg=BG_DARK, fg=FG_DIM,
                     font=("Segoe UI", 8)).pack(side="left")

    # ──────────────────────────────────────────────────────────────────────────
    # EXPORTAR DIAGNÓSTICO
    # ──────────────────────────────────────────────────────────────────────────
    def _export_detail_log(self, port, wwn, alias, portshow, sfpshow, portstats, zones):
        safe_alias = re.sub(r'[\\/*?:"<>|]', "", alias).upper() if alias else "SIN_ALIAS"
        ts = datetime.now().strftime("%Y%m%d_%H%M%S")
        filename = f"DIAG_Puerto{port}_{safe_alias}_{ts}.log"
        try:
            sep = "=" * 80; sep2 = "-" * 80
            thresholds, sfp_key = _detect_sfp_type(sfpshow)
            with open(filename, "w", encoding="utf-8") as f:
                f.write(f"{sep}\n  DIAGNÓSTICO AVANZADO DE PUERTO SAN BROCADE  v3.0\n")
                f.write(f"  Generado : {datetime.now().strftime('%d/%m/%Y %H:%M:%S')}\n")
                f.write(f"  Switch   : {self.switch_selector.get()}\n{sep}\n\n")
                f.write(f"  Puerto : {port}\n  Alias  : {alias}\n  WWN    : {wwn}\n\n")

                # Semáforo en texto
                f.write(f"{sep2}\n  [0] EVALUACIÓN SEMÁFORO GBIC\n{sep2}\n")
                f.write(f"  Tipo SFP detectado : {thresholds['label']}\n\n")
                rx_raw = tx_raw = temp_raw = "No detectado"
                for line in sfpshow.split("\n"):
                    s = line.strip()
                    if re.search(r"rx power", s, re.IGNORECASE):
                        m = re.search(r":\s*(.+)", s)
                        if m: rx_raw = m.group(1).strip()
                    elif re.search(r"tx power", s, re.IGNORECASE):
                        m = re.search(r":\s*(.+)", s)
                        if m: tx_raw = m.group(1).strip()
                    elif re.search(r"temperature", s, re.IGNORECASE):
                        m = re.search(r":\s*(.+)", s)
                        if m: temp_raw = m.group(1).strip()
                rx_dbm = _parse_dbm(rx_raw); tx_dbm = _parse_dbm(tx_raw)
                rx_s, rx_m   = _semaforo_color(rx_dbm,  thresholds["rx"][0],  thresholds["rx"][1])
                tx_s, tx_m   = _semaforo_color(tx_dbm,  thresholds["tx"][0],  thresholds["tx"][1])
                tp_s, tp_m   = _semaforo_temp(temp_raw, thresholds["temp"])
                f.write(f"  RX Power    : {rx_raw}\n    → {rx_s}: {rx_m}\n")
                f.write(f"    Rango óptimo: {thresholds['rx'][0]} a {thresholds['rx'][1]} dBm\n\n")
                f.write(f"  TX Power    : {tx_raw}\n    → {tx_s}: {tx_m}\n")
                f.write(f"    Rango óptimo: {thresholds['tx'][0]} a {thresholds['tx'][1]} dBm\n\n")
                f.write(f"  Temperatura : {temp_raw}\n    → {tp_s}: {tp_m}\n\n")

                f.write(f"{sep2}\n  [1] CAMINO DE ZONIFICACIÓN\n{sep2}\n")
                if not zones:
                    f.write("  ALERTA: Puerto sin zona activa asignada.\n")
                else:
                    for z in zones:
                        f.write(f"\n  ZONA: {z['zona']}\n")
                        for mb in z["miembros"]: f.write(f"    • {mb}\n")
                f.write("\n")

                f.write(f"{sep2}\n  [2] SALIDA COMPLETA: sfpshow {port}\n{sep2}\n")
                f.write(sfpshow + "\n")
                f.write(f"{sep2}\n  [3] SALIDA COMPLETA: portErrShow {port}\n{sep2}\n")
                f.write(portshow + "\n")
                f.write(f"{sep2}\n  [4] SALIDA COMPLETA: portshow {port}\n{sep2}\n")
                f.write(portstats + "\n")
                f.write(f"\n{sep}\n  FIN DEL DIAGNÓSTICO\n{sep}\n")

            messagebox.showinfo("LOG Guardado", f"Diagnóstico exportado:\n\n{filename}")
        except Exception as e:
            messagebox.showerror("Error al exportar", str(e))

    # ──────────────────────────────────────────────────────────────────────────
    # EXPORTAR TABLA PRINCIPAL
    # ──────────────────────────────────────────────────────────────────────────
    def export_to_log(self):
        if not self.all_data:
            messagebox.showwarning("Sin Datos", "Primero conecta a un switch."); return
        term = self.entry_search.get().strip()
        label = term if term else "TODOS"
        safe_label = re.sub(r'[\\/*?:"<>|]', "", label).upper()
        ts = datetime.now().strftime("%Y%m%d_%H%M%S")
        filename = f"LOG_SAN_{safe_label}_{ts}.log"
        try:
            with open(filename, "w", encoding="utf-8") as f:
                f.write("*" * 90 + "\n")
                f.write("  MUESTREO DE INFRAESTRUCTURA SAN — ENTORNO ACTUAL\n")
                f.write(f"  Switch   : {self.switch_selector.get()}\n")
                f.write(f"  Generado : {datetime.now().strftime('%d/%m/%Y %H:%M:%S')}\n")
                f.write("*" * 90 + "\n\n")
                total = len(self.current_filtered)
                online = sum(1 for r in self.current_filtered if r["status"].lower() == "online")
                f.write(f"  Total: {total}  |  Online: {online}  |  Offline: {total-online}\n\n")
                f.write(f"{'Port':<8}{'Index':<8}{'Slot':<6}{'Type':<8}{'Speed':<10}{'Status':<12}{'WWN Conectado':<24}{'Alias SAN'}\n")
                f.write("-" * 110 + "\n")
                for r in self.current_filtered:
                    f.write(f"{r['port']:<8}{r['index']:<8}{r['slot']:<6}{r['type']:<8}"
                            f"{r['speed']:<10}{r['status']:<12}{r['wwn']:<24}{r['alias']}\n")
            messagebox.showinfo("LOG Guardado", f"Guardado como:\n{filename}")
        except Exception as e:
            messagebox.showerror("Error", str(e))

if __name__ == "__main__":
    root = tk.Tk()
    app  = BrocadeSanAnalyzer(root)
    root.mainloop()