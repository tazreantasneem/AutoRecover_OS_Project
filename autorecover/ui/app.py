import sys
import os
import csv
import threading
import time
import tkinter as tk
from tkinter import ttk, messagebox, filedialog
from collections import deque
from pathlib import Path

from autorecover.core.config import AppConfig
from autorecover.core.supervisor import ProcessSupervisor
from autorecover.monitoring.heartbeat import HeartbeatReader
from autorecover.resources.adaptive_monitor import AdaptiveMonitor
from autorecover.resources.resource_analyzer import ResourceAnalyzer
from autorecover.resources.resource_history import ResourceHistoryStore
from autorecover.checkpoint.checkpoint_manager import CheckpointManager
from autorecover.monitoring.windows_processes import WindowsProcessCatalog
from autorecover.monitoring.windows_recovery import LaunchConfigStore, WindowsApplicationRecovery
from tkinter import simpledialog
import psutil


class MiniLineChart(tk.Canvas):
    """Small dependency-free scrolling line chart for live dashboard metrics."""

    def __init__(self, master, title, unit, max_points=60, **kwargs):
        super().__init__(
            master, height=170, background="#101d33",
            highlightthickness=0, **kwargs
        )
        self.title = title
        self.unit = unit
        self.values = deque(maxlen=max_points)
        self.bind("<Configure>", lambda _event: self.draw())

    def add_value(self, value):
        self.values.append(max(0.0, float(value)))
        self.draw()

    def draw(self):
        self.delete("all")
        width = max(self.winfo_width(), 200)
        height = max(self.winfo_height(), 120)
        left, right, top, bottom = 42, width - 12, 28, height - 25

        self.create_text(
            12, 10, anchor="nw", text=self.title,
            fill="#f8fafc", font=("Segoe UI", 9, "bold")
        )

        for fraction in (0, 0.25, 0.5, 0.75, 1):
            y = bottom - fraction * (bottom - top)
            self.create_line(left, y, right, y, fill="#2b3b55")
            self.create_text(
                left - 7, y, anchor="e",
                text=f"{fraction:.0%}", fill="#9aabc3",
                font=("Segoe UI", 7)
            )

        if len(self.values) < 2:
            self.create_text(
                (left + right) / 2, (top + bottom) / 2,
                text="Waiting for samples…", fill="#9aabc3"
            )
            return

        maximum = max(max(self.values) * 1.15, 1.0)
        points = []
        for index, value in enumerate(self.values):
            x = left + index * (right - left) / max(len(self.values) - 1, 1)
            y = bottom - (value / maximum) * (bottom - top)
            points.extend((x, y))

        self.create_line(*points, fill="#48c6ef", width=2.6, smooth=True)
        self.create_text(
            right, top - 2,
            anchor="ne",
            text=f"{self.values[-1]:.1f} {self.unit}",
            fill="#f8fafc", font=("Segoe UI", 8, "bold")
        )


class AutoRecoverApp:
    def __init__(self, root):
        self.root = root
        self.root.title("AutoRecover | Process Recovery Center")
        # Fit the initial window to the available screen. The content itself
        # is vertically scrollable, so lower panels are never clipped.
        screen_width = self.root.winfo_screenwidth()
        screen_height = self.root.winfo_screenheight()
        initial_width = min(1450, max(1000, screen_width - 80))
        initial_height = min(820, max(650, screen_height - 100))
        minimum_width = min(1000, max(800, screen_width - 40))
        minimum_height = min(650, max(500, screen_height - 80))
        self.root.geometry(f"{initial_width}x{initial_height}")
        self.root.minsize(minimum_width, minimum_height)

        self.base_dir = Path(__file__).resolve().parents[2]
        self.data_dir = self.base_dir / "data"
        self.data_dir.mkdir(exist_ok=True)

        self.config_path = self.base_dir / "config.json"
        self.config = AppConfig.load(str(self.config_path))
        self.heartbeat_path = self.data_dir / "heartbeat.json"
        self.heartbeat = HeartbeatReader(str(self.heartbeat_path))

        self.supervisor = ProcessSupervisor(self.config, self._event)
        self.monitor_thread = None
        self.monitor_stop = threading.Event()
        self.last_command = None

        self.active_scenario = None
        self.adaptive_monitor = self._make_adaptive_monitor()
        self.resource_analyzer = self._make_resource_analyzer()
        self.last_interval = self.config.poll_interval
        self.last_priority_recommendation = None
        self.last_hang_stage = None
        self.active_resource_anomalies = set()
        self.resource_history = ResourceHistoryStore(
            self.data_dir / "resource_history.jsonl"
        )
        self.checkpoint_manager = CheckpointManager(
            self.data_dir / "checkpoint.json",
            retention=self.config.checkpoint_retention
        )
        self.last_resource_history_write = 0.0

        self.cpu_samples = deque(maxlen=60)
        self.ram_samples = deque(maxlen=60)

        self.stats_lock = threading.Lock()
        self.failure_count = 0
        self._counted_failure_incidents = set()
        self.recovery_attempts = 0
        self.successful_recoveries = 0
        self.failed_recoveries = 0
        self.pending_recovery_started = None
        self.recovery_durations = []

        self._build()
        self._load_recovery_statistics()
        self._load_previous_crash_history()
        self._refresh_diagnostics_summary()
        self._refresh_optimization_summary()
        self.root.protocol("WM_DELETE_WINDOW", self.close)

    def _make_adaptive_monitor(self):
        return AdaptiveMonitor(
            enabled=getattr(self.config, "adaptive_enabled", True),
            baseline=self.config.poll_interval,
            minimum=getattr(self.config, "min_poll_interval", 0.5),
            maximum=getattr(self.config, "max_poll_interval", 2.0),
            high_cpu=getattr(self.config, "high_activity_cpu", 20.0),
            low_cpu=getattr(self.config, "low_activity_cpu", 5.0)
        )

    def _make_resource_analyzer(self):
        # The memory-pressure lab has an isolated, fixed per-process test limit.
        # Other scenarios continue to use the user's normal application settings.
        memory_scenario = getattr(self, "active_scenario", None) == "memory"
        return ResourceAnalyzer(
            window=self.config.moving_average_window,
            cpu_priority_threshold=getattr(self.config, "cpu_priority_threshold", 70.0),
            memory_limit_mb=35.0 if memory_scenario else self.config.memory_limit_mb,
            memory_limit_is_delta=memory_scenario,
            cpu_limit_percent=getattr(self.config, "cpu_limit_percent", 0.0),
            memory_growth_threshold_mb=getattr(self.config, "memory_growth_threshold_mb", 12.0),
            cpu_spike_threshold_percent=getattr(self.config, "cpu_spike_threshold_percent", 80.0),
            resource_recovery_enabled=True if memory_scenario else getattr(self.config, "resource_recovery_enabled", True),
            resource_recovery_sustain_seconds=0.75 if memory_scenario else getattr(
                self.config, "resource_recovery_sustain_seconds", 3.0
            )
        )

    def _build(self):
        style = ttk.Style()
        try:
            style.theme_use("clam")
        except tk.TclError:
            pass

        # UI-only visual system: calm, high-contrast monitoring workspace.
        # No monitoring, recovery, process, persistence, or configuration logic
        # is changed by this styling layer.
        palette = {
            "page": "#f3f6fb",
            "surface": "#ffffff",
            "surface_alt": "#eaf0f8",
            "ink": "#17243a",
            "muted": "#64748b",
            "line": "#d8e1ee",
            "accent": "#2563eb",
            "accent_hover": "#1d4ed8",
            "danger": "#dc4b55",
            "danger_hover": "#bd3540",
            "success": "#16856b",
            "selected": "#dbeafe",
        }
        self.ui_palette = palette
        self.root.configure(background=palette["page"])

        style.configure(".", font=("Segoe UI", 9), foreground=palette["ink"])
        style.configure("TFrame", background=palette["page"])
        style.configure("TLabel", background=palette["page"],
                        foreground=palette["ink"])
        style.configure("Muted.TLabel", foreground=palette["muted"])
        style.configure("PageTitle.TLabel", font=("Segoe UI", 22, "bold"),
                        foreground=palette["ink"])
        style.configure("PageSubtitle.TLabel", font=("Segoe UI", 9),
                        foreground=palette["muted"])
        style.configure("TLabelframe", background=palette["surface"],
                        bordercolor=palette["line"], relief="solid",
                        borderwidth=1)
        style.configure("TLabelframe.Label", background=palette["surface"],
                        foreground=palette["ink"],
                        font=("Segoe UI", 10, "bold"))
        style.configure("TButton", padding=(12, 8), borderwidth=0,
                        background=palette["surface_alt"],
                        foreground=palette["ink"], font=("Segoe UI", 9, "bold"))
        style.map("TButton",
                  background=[("pressed", "#dbe5f2"), ("active", "#dce7f5")],
                  foreground=[("disabled", "#94a3b8")])
        style.configure("Accent.TButton", padding=(15, 9),
                        background=palette["accent"], foreground="#ffffff")
        style.map("Accent.TButton",
                  background=[("pressed", palette["accent_hover"]),
                              ("active", palette["accent_hover"])],
                  foreground=[("active", "#ffffff")])
        style.configure("Danger.TButton", padding=(12, 8),
                        background="#feecee", foreground=palette["danger"])
        style.map("Danger.TButton",
                  background=[("pressed", "#fbd5d9"), ("active", "#fbd5d9")],
                  foreground=[("active", palette["danger_hover"])])
        style.configure("TEntry", padding=7, fieldbackground=palette["surface"],
                        bordercolor=palette["line"], insertcolor=palette["ink"])
        style.configure("TCombobox", padding=7, fieldbackground=palette["surface"],
                        background=palette["surface"])
        style.map("TCombobox",
                  fieldbackground=[("readonly", palette["surface"])],
                  foreground=[("readonly", palette["ink"])])
        style.configure("TNotebook", background=palette["page"],
                        borderwidth=0, tabmargins=(8, 8, 8, 0))
        style.configure("TNotebook.Tab", padding=(18, 11),
                        background=palette["surface_alt"],
                        foreground=palette["muted"],
                        font=("Segoe UI", 9, "bold"))
        style.map("TNotebook.Tab",
                  background=[("selected", palette["surface"]),
                              ("active", "#e2eaf5")],
                  foreground=[("selected", palette["accent"]),
                              ("active", palette["ink"])])
        style.configure("Treeview", background=palette["surface"],
                        fieldbackground=palette["surface"],
                        foreground=palette["ink"], rowheight=30,
                        bordercolor=palette["line"], borderwidth=0,
                        font=("Segoe UI", 9))
        style.configure("Treeview.Heading", background=palette["surface_alt"],
                        foreground=palette["ink"], padding=(8, 9),
                        font=("Segoe UI", 9, "bold"), relief="flat")
        style.map("Treeview",
                  background=[("selected", palette["selected"])],
                  foreground=[("selected", palette["ink"])])
        style.configure("TScrollbar", background=palette["surface_alt"],
                        troughcolor=palette["page"], borderwidth=0,
                        arrowsize=12)
        style.configure("TCheckbutton", background=palette["surface"],
                        foreground=palette["ink"], padding=4)

        # Two distinct dashboards: operational monitoring and diagnostics/settings.
        notebook = ttk.Notebook(self.root)
        notebook.pack(fill="both", expand=True)
        live_tab = ttk.Frame(notebook)
        details_tab = ttk.Frame(notebook)
        notebook.add(live_tab, text="1. Live Monitor")
        notebook.add(details_tab, text="2. Diagnostics & Recovery")
        self.dashboard_notebook = notebook
        self.process_catalog = WindowsProcessCatalog()
        self.windows_launch_store = LaunchConfigStore(self.data_dir / "windows_launch_configs.json")
        self.windows_recovery = WindowsApplicationRecovery(self.windows_launch_store)
        self._external_failure_prompted = set()
        self.external_monitor_pid = None
        self.external_monitor_created = None
        self.external_hang_counts = {}

        # Scrollable live-monitor page.
        shell = ttk.Frame(live_tab)
        shell.pack(fill="both", expand=True)

        dashboard_canvas = tk.Canvas(
            shell, highlightthickness=0, borderwidth=0
        )
        dashboard_scrollbar = ttk.Scrollbar(
            shell, orient="vertical", command=dashboard_canvas.yview
        )
        dashboard_canvas.configure(yscrollcommand=dashboard_scrollbar.set)
        dashboard_scrollbar.pack(side="right", fill="y")
        dashboard_canvas.pack(side="left", fill="both", expand=True)

        outer = ttk.Frame(dashboard_canvas, padding=12)
        dashboard_window = dashboard_canvas.create_window(
            (0, 0), window=outer, anchor="nw"
        )

        def _update_scroll_region(_event=None):
            dashboard_canvas.configure(
                scrollregion=dashboard_canvas.bbox("all")
            )

        def _fit_dashboard_width(event):
            dashboard_canvas.itemconfigure(
                dashboard_window, width=event.width
            )

        outer.bind("<Configure>", _update_scroll_region)
        dashboard_canvas.bind("<Configure>", _fit_dashboard_width)

        # Windows mouse wheel and Linux wheel-button support.
        dashboard_canvas.bind(
            "<MouseWheel>",
            lambda event: dashboard_canvas.yview_scroll(
                int(-event.delta / 120), "units"
            )
        )
        dashboard_canvas.bind(
            "<Button-4>",
            lambda _event: dashboard_canvas.yview_scroll(-1, "units")
        )
        dashboard_canvas.bind(
            "<Button-5>",
            lambda _event: dashboard_canvas.yview_scroll(1, "units")
        )

        # Separate scrollable diagnostics page. Its widgets are parented here,
        # rather than being appended below the live-monitor dashboard.
        details_shell = ttk.Frame(details_tab)
        details_shell.pack(fill="both", expand=True)
        details_canvas = tk.Canvas(details_shell, highlightthickness=0, borderwidth=0)
        details_scrollbar = ttk.Scrollbar(
            details_shell, orient="vertical", command=details_canvas.yview
        )
        details_canvas.configure(yscrollcommand=details_scrollbar.set)
        details_scrollbar.pack(side="right", fill="y")
        details_canvas.pack(side="left", fill="both", expand=True)
        details_outer = ttk.Frame(details_canvas, padding=12)
        details_window = details_canvas.create_window(
            (0, 0), window=details_outer, anchor="nw"
        )
        details_outer.bind(
            "<Configure>",
            lambda _event: details_canvas.configure(
                scrollregion=details_canvas.bbox("all")
            )
        )
        details_canvas.bind(
            "<Configure>",
            lambda event: details_canvas.itemconfigure(details_window, width=event.width)
        )
        details_canvas.bind(
            "<MouseWheel>",
            lambda event: details_canvas.yview_scroll(int(-event.delta / 120), "units")
        )
        details_canvas.bind(
            "<Button-4>", lambda _event: details_canvas.yview_scroll(-1, "units")
        )
        details_canvas.bind(
            "<Button-5>", lambda _event: details_canvas.yview_scroll(1, "units")
        )
        ttk.Label(
            details_outer, text="Diagnostics & Recovery Center",
            style="PageTitle.TLabel"
        ).pack(anchor="w")
        ttk.Label(
            details_outer,
            text="Review incidents, understand failure causes, inspect optimization and configure recovery."
        ).pack(anchor="w", pady=(0, 10))

        ttk.Label(
            outer, text="AutoRecover — Live Monitor",
            style="PageTitle.TLabel"
        ).pack(anchor="w")

        ttk.Label(
            outer,
            text="Intelligent Process Monitoring, Failure Diagnosis & Recovery",
            style="PageSubtitle.TLabel"
        ).pack(anchor="w", pady=(0, 8))

        self.notification = tk.StringVar(
            value="READY — No active failure notifications."
        )
        self.notification_label = tk.Label(
            outer, textvariable=self.notification,
            bg="#1f2937", fg="#d1fae5",
            anchor="w", padx=10, pady=6
        )
        self.notification_label.pack(fill="x", pady=(0, 8))

        controls = ttk.LabelFrame(
            outer, text="Process controls", padding=8
        )
        controls.pack(fill="x")

        self.mode = tk.StringVar(value="transaction")
        ttk.Label(controls, text="Application:").pack(side="left")
        ttk.Combobox(
            controls, textvariable=self.mode,
            values=["transaction", "file", "memory"],
            state="readonly", width=16
        ).pack(side="left", padx=5)

        ttk.Button(
            controls, text="Launch / Monitor", command=self.launch
        ).pack(side="left", padx=3)
        ttk.Button(
            controls, text="Stop", command=self.stop
        ).pack(side="left", padx=3)
        self.status = tk.StringVar(value="IDLE")
        ttk.Label(
            controls, textvariable=self.status,
            foreground="#166534"
        ).pack(side="right")

        metrics = ttk.Frame(outer)
        metrics.pack(fill="x", pady=8)

        self.pid = tk.StringVar(value="—")
        self.cpu = tk.StringVar(value="—")
        self.ram = tk.StringVar(value="—")
        self.heartbeat_display = tk.StringVar(value="Waiting")
        self.interval_display = tk.StringVar(value="—")

        for title, variable in [
            ("PID", self.pid),
            ("CPU", self.cpu),
            ("RAM", self.ram),
            ("HEARTBEAT", self.heartbeat_display),
            ("POLL INTERVAL", self.interval_display)
        ]:
            card = ttk.LabelFrame(metrics, text=title, padding=8)
            card.pack(side="left", fill="x", expand=True, padx=3)
            ttk.Label(
                card, textvariable=variable,
                font=("Segoe UI", 13, "bold")
            ).pack()

        charts = ttk.Frame(outer)
        charts.pack(fill="x", pady=(0, 8))
        self.cpu_chart = MiniLineChart(
            charts, "CPU utilization", "%", width=560
        )
        self.cpu_chart.pack(
            side="left", fill="both", expand=True, padx=(0, 4)
        )
        self.ram_chart = MiniLineChart(
            charts, "Memory (RSS)", "MB", width=560
        )
        self.ram_chart.pack(
            side="left", fill="both", expand=True, padx=(4, 0)
        )

        stats_frame = ttk.LabelFrame(
            outer, text="Recovery statistics", padding=8
        )
        stats_frame.pack(fill="x", pady=(0, 8))

        self.stat_failures = tk.StringVar(value="0")
        self.stat_attempts = tk.StringVar(value="0")
        self.stat_success = tk.StringVar(value="0")
        self.stat_failed = tk.StringVar(value="0")
        self.stat_average = tk.StringVar(value="—")

        stat_items = [
            ("Failures", self.stat_failures),
            ("Recovery attempts", self.stat_attempts),
            ("Successful recoveries", self.stat_success),
            ("Failed recoveries", self.stat_failed),
            ("Avg. recovery time", self.stat_average)
        ]
        for label, variable in stat_items:
            item = ttk.Frame(stats_frame, padding=4)
            item.pack(side="left", fill="x", expand=True)
            ttk.Label(item, text=label).pack()
            ttk.Label(
                item, textvariable=variable,
                font=("Segoe UI", 13, "bold")
            ).pack()

        incident_frame = ttk.LabelFrame(
            details_outer, text="Recovery incident history — what happened and when", padding=6
        )
        incident_frame.pack(fill="x", pady=(0, 8))
        incident_columns = (
            "started", "incident", "failure", "attempts", "status", "duration", "latest"
        )
        self.incident_table = ttk.Treeview(
            incident_frame, columns=incident_columns, show="headings", height=5
        )
        incident_headings = [
            ("started", "Started", 145),
            ("incident", "Incident ID", 90),
            ("failure", "Failure type", 150),
            ("attempts", "Attempts", 95),
            ("status", "Outcome", 105),
            ("duration", "Recovery time", 95),
            ("latest", "Latest event / explanation", 330)
        ]
        for column, heading, width in incident_headings:
            self.incident_table.heading(column, text=heading)
            self.incident_table.column(column, width=width, anchor="w")
        self.incident_table.pack(fill="x", expand=True)
        ttk.Label(
            incident_frame,
            text=("Failures = detected failure events. Attempts = replacement processes actually launched. "
                  "Failed recoveries = incidents that exhausted the restart limit; individual failed "
                  "attempts are listed separately. Warnings alone do not count as recoveries."),
            foreground="#4b5563"
        ).pack(anchor="w", pady=(4, 0))

        lower = ttk.Panedwindow(outer, orient="horizontal")
        lower.pack(fill="both", expand=True)

        process_frame = ttk.LabelFrame(
            lower, text="Live process table", padding=6
        )
        event_frame = ttk.LabelFrame(
            lower, text="Failure notifications / event history", padding=6
        )
        lower.add(process_frame, weight=1)
        lower.add(event_frame, weight=2)

        self.table = ttk.Treeview(
            process_frame,
            columns=("pid", "state", "uptime", "cpu", "ram"),
            show="headings", height=7
        )
        for column, heading, width in [
            ("pid", "PID", 65),
            ("state", "State", 90),
            ("uptime", "Uptime", 65),
            ("cpu", "CPU", 65),
            ("ram", "RAM", 75)
        ]:
            self.table.heading(column, text=heading)
            self.table.column(column, width=width, anchor="center")
        self.table.pack(fill="both", expand=True)
        self.table.tag_configure("evenrow", background="#ffffff")
        self.table.tag_configure("oddrow", background="#f5f8fc")

        event_toolbar = ttk.Frame(event_frame)
        event_toolbar.pack(fill="x", pady=(0, 5))
        ttk.Button(
            event_toolbar, text="Export Failure Report (CSV)",
            command=self.export_failure_report_csv
        ).pack(side="left", padx=(0, 5))
        ttk.Button(
            event_toolbar, text="Export Event Log (TXT)",
            command=self.export_event_log_txt
        ).pack(side="left")
        ttk.Label(
            event_toolbar,
            text="Per-application logs: data/application_logs/",
            foreground="#4b5563"
        ).pack(side="right")

        self.log = tk.Text(
            event_frame, state="disabled", wrap="word",
            bg="#111827", fg="#e5e7eb",
            font=("Consolas", 9), height=9
        )
        self.log.pack(fill="both", expand=True)

        insight_row = ttk.Frame(details_outer)
        insight_row.pack(fill="x", pady=(7, 0))

        diagnosis_frame = ttk.LabelFrame(
            insight_row, text="Failure diagnosis & recurring patterns", padding=6
        )
        diagnosis_frame.pack(side="left", fill="both", expand=True, padx=(0, 4))
        self.diagnostic_summary_var = tk.StringVar(value="No classified failures recorded.")
        ttk.Label(
            diagnosis_frame, textvariable=self.diagnostic_summary_var,
            justify="left", wraplength=570
        ).pack(anchor="w", fill="x")

        optimization_frame = ttk.LabelFrame(
            insight_row, text="Resource optimization measurements", padding=6
        )
        optimization_frame.pack(side="left", fill="both", expand=True, padx=(4, 0))
        self.optimization_summary_var = tk.StringVar(
            value="Monitoring overhead and checkpoint storage measurements will appear here."
        )
        ttk.Label(
            optimization_frame, textvariable=self.optimization_summary_var,
            justify="left", wraplength=570
        ).pack(anchor="w", fill="x")

        config_frame = ttk.LabelFrame(
            details_outer, text="Configuration settings", padding=8
        )
        config_frame.pack(fill="x", pady=(8, 0))

        self.setting_vars = {}
        setting_specs = [
            ("poll_interval", "Base poll (sec)", self.config.poll_interval),
            ("heartbeat_timeout", "Heartbeat timeout (sec)", self.config.heartbeat_timeout),
            ("memory_limit_mb", "General absolute memory limit (MB) — Memory Lab uses +35 MB above baseline", self.config.memory_limit_mb),
            ("max_restarts", "Max restarts", self.config.max_restarts),
            ("min_poll_interval", "Min adaptive poll (sec)", getattr(self.config, "min_poll_interval", 0.5)),
            ("max_poll_interval", "Max adaptive poll (sec)", getattr(self.config, "max_poll_interval", 2.0)),
            ("cpu_priority_threshold", "CPU advisory threshold (%)", getattr(self.config, "cpu_priority_threshold", 70.0)),
            ("cpu_limit_percent", "CPU resource limit (%) — 0 disables", getattr(self.config, "cpu_limit_percent", 0.0)),
            ("cpu_spike_threshold_percent", "CPU spike threshold (%)", getattr(self.config, "cpu_spike_threshold_percent", 80.0)),
            ("memory_growth_threshold_mb", "Memory growth warning (MB)", getattr(self.config, "memory_growth_threshold_mb", 12.0)),
            ("checkpoint_interval_seconds", "Checkpoint interval (sec)", getattr(self.config, "checkpoint_interval_seconds", 2.0)),
            ("checkpoint_retention", "Checkpoints to retain", getattr(self.config, "checkpoint_retention", 5)),
            ("resource_recovery_sustain_seconds", "Resource auto-recovery sustain (sec)",
             getattr(self.config, "resource_recovery_sustain_seconds", 3.0))
        ]

        for index, (key, label, value) in enumerate(setting_specs):
            row = index // 4
            col = index % 4
            cell = ttk.Frame(config_frame, padding=3)
            cell.grid(row=row, column=col, sticky="ew")
            ttk.Label(cell, text=label).pack(anchor="w")
            variable = tk.StringVar(value=str(value))
            self.setting_vars[key] = variable
            ttk.Entry(cell, textvariable=variable, width=13).pack(fill="x")

        for col in range(4):
            config_frame.columnconfigure(col, weight=1)

        self.resource_recovery_enabled_var = tk.BooleanVar(
            value=getattr(self.config, "resource_recovery_enabled", True)
        )
        ttk.Checkbutton(
            config_frame,
            text="Enable automatic recovery for sustained CPU / memory hard-limit violations",
            variable=self.resource_recovery_enabled_var
        ).grid(row=4, column=0, columnspan=4, sticky="w", padx=3, pady=(4, 0))

        config_buttons = ttk.Frame(config_frame)
        config_buttons.grid(
            row=5, column=0, columnspan=4, sticky="w", pady=(5, 0)
        )
        ttk.Button(
            config_buttons, text="Apply & Save Settings",
            command=self.apply_settings
        ).pack(side="left")

        ttk.Label(
            config_buttons,
            text="Settings are saved in the project's config.json"
        ).pack(side="left", padx=10)

        ttk.Label(
            details_outer,
            text=("Recovery is automatic. CPU / memory hard limits trigger a restart only "
                  "when continuously exceeded for the configured sustain period."),
            foreground="#166534"
        ).pack(anchor="w", pady=(6, 0))

        # Separate, uncluttered workspace for observing ordinary Windows processes.
        process_tab = ttk.Frame(notebook, padding=14)
        notebook.add(process_tab, text="3. Windows Processes")
        ttk.Label(process_tab, text="Windows Process Explorer", font=("Segoe UI", 20, "bold")).pack(anchor="w")
        ttk.Label(process_tab, text="Observe real Windows processes. Restart is available only for executables you explicitly register and authorize; every recovery requires your confirmation.", wraplength=1050).pack(anchor="w", pady=(3, 12))
        toolbar = ttk.Frame(process_tab)
        toolbar.pack(fill="x", pady=(0, 8))
        self.process_search_var = tk.StringVar()
        ttk.Label(toolbar, text="Search name or PID:").pack(side="left")
        search_entry = ttk.Entry(toolbar, textvariable=self.process_search_var, width=28)
        search_entry.pack(side="left", padx=6)
        search_entry.bind("<Return>", lambda _e: self.refresh_process_catalog())
        ttk.Button(toolbar, text="Refresh list", command=self.refresh_process_catalog).pack(side="left", padx=3)
        ttk.Button(toolbar, text="Monitor selected", command=self.monitor_selected_process).pack(side="left", padx=3)
        ttk.Button(toolbar, text="Stop observation", command=self.stop_external_monitor).pack(side="left", padx=3)
        ttk.Button(toolbar, text="Register for recovery…", command=self.register_selected_windows_app).pack(side="left", padx=3)
        ttk.Button(toolbar, text="Restart selected…", command=self.restart_selected_windows_app).pack(side="left", padx=3)
        self.external_monitor_status = tk.StringVar(value="Not monitoring an external process")
        ttk.Label(process_tab, textvariable=self.external_monitor_status, foreground="#166534").pack(anchor="w", pady=(0, 6))
        self.windows_recovery_status = tk.StringVar(value="Recovery is disabled until an executable is explicitly registered.")
        ttk.Label(process_tab, textvariable=self.windows_recovery_status, foreground="#1d4ed8", wraplength=1050).pack(anchor="w", pady=(0, 6))
        process_split = ttk.Panedwindow(process_tab, orient="horizontal")
        process_split.pack(fill="both", expand=True)
        catalog_frame = ttk.LabelFrame(process_split, text="Running processes", padding=6)
        detail_frame = ttk.LabelFrame(process_split, text="Selected process details", padding=10)
        process_split.add(catalog_frame, weight=3)
        process_split.add(detail_frame, weight=2)
        cols = ("pid", "name", "status", "ram", "user")
        self.external_process_table = ttk.Treeview(catalog_frame, columns=cols, show="headings", height=22)
        for col, heading, width in [("pid", "PID", 75), ("name", "Application", 210), ("status", "Status", 100), ("ram", "RAM (MB)", 90), ("user", "User", 130)]:
            self.external_process_table.heading(col, text=heading)
            self.external_process_table.column(col, width=width, anchor="w")
        process_scroll = ttk.Scrollbar(catalog_frame, orient="vertical", command=self.external_process_table.yview)
        self.external_process_table.configure(yscrollcommand=process_scroll.set)
        self.external_process_table.pack(side="left", fill="both", expand=True)
        process_scroll.pack(side="right", fill="y")
        self.external_detail_vars = {key: tk.StringVar(value="—") for key in ("name", "pid", "status", "cpu", "rss", "vms", "threads", "user", "command", "hang")}
        detail_labels = [("Application", "name"), ("Process ID", "pid"), ("Status", "status"), ("CPU", "cpu"), ("Physical memory", "rss"), ("Virtual memory", "vms"), ("Threads", "threads"), ("User", "user"), ("GUI responsiveness", "hang"), ("Command", "command")]
        for label, key in detail_labels:
            row = ttk.Frame(detail_frame)
            row.pack(fill="x", pady=4)
            ttk.Label(row, text=label, width=19).pack(side="left", anchor="nw")
            ttk.Label(row, textvariable=self.external_detail_vars[key], wraplength=380, justify="left").pack(side="left", fill="x", expand=True)
        self.refresh_process_catalog()
        self.root.after(2500, self._external_monitor_tick)

        # Failure Laboratory contains two data-recovery use cases plus a bounded
        # resource-limit demonstration restored from the original project backend.
        lab_tab = ttk.Frame(notebook, padding=18)
        notebook.add(lab_tab, text="4. Failure Laboratory")
        ttk.Label(lab_tab, text="Real-World Recovery Scenarios", font=("Segoe UI", 20, "bold")).pack(anchor="w")
        ttk.Label(lab_tab, text="Each scenario runs as a separate child application supervised by the same AutoRecover engine. Choose one scenario at a time.", wraplength=1000).pack(anchor="w", pady=(4, 16))
        lab_cards = ttk.Frame(lab_tab)
        lab_cards.pack(fill="x")
        transaction_card = ttk.LabelFrame(lab_cards, text="Scenario 1 — Transaction Processing & Recovery", padding=12)
        file_card = ttk.LabelFrame(lab_cards, text="Scenario 2 — Resumable File Processing", padding=12)
        memory_card = ttk.LabelFrame(lab_cards, text="Scenario 3 — Memory Pressure & Resource-Limit Recovery", padding=12)
        for card in (transaction_card, file_card, memory_card):
            card.pack(side="left", fill="both", expand=True, padx=5)
        ttk.Label(transaction_card, text="A mock payment workflow with a durable journal and idempotent ledger. Pre-authorization work is rolled back; authorized work is committed exactly once after restart.", wraplength=310, justify="left").pack(anchor="w", pady=(0, 12))
        ttk.Button(transaction_card, text="Launch transaction application", command=lambda: self.start_scenario_demo("transaction"), style="Accent.TButton").pack(anchor="w")
        ttk.Label(file_card, text="A chunk-based file processor saves progress after each 1 MiB chunk. After interruption, it resumes from the last committed checkpoint if the source file is unchanged.", wraplength=310, justify="left").pack(anchor="w", pady=(0, 12))
        ttk.Button(file_card, text="Launch file-processing application", command=lambda: self.start_scenario_demo("file"), style="Accent.TButton").pack(anchor="w")
        ttk.Label(memory_card, text="A safe, bounded memory-load test gradually allocates memory in the demo process. AutoRecover warns when additional RSS reaches 35 MB above the worker's startup baseline and triggers recovery only if the limit remains exceeded. It never attempts to exhaust system memory.", wraplength=310, justify="left").pack(anchor="w", pady=(0, 12))
        ttk.Button(memory_card, text="Launch memory-pressure application", command=lambda: self.start_scenario_demo("memory"), style="Accent.TButton").pack(anchor="w")
        ttk.Label(lab_tab, text="For transaction and file scenarios, start the job and use the application's controlled crash or hang buttons. For the memory scenario, launch it and click Start controlled memory test. AutoRecover uses the same process supervisor, diagnostics, event history and bounded restart policy for all three.", foreground="#166534", wraplength=1000).pack(anchor="w", pady=18)

    def start_scenario_demo(self, scenario):
        if scenario not in ("transaction", "file", "memory"):
            messagebox.showerror("Invalid scenario", "Choose Transaction Processing, File Processing or Memory Pressure Recovery.")
            return
        if self.supervisor.process and self.supervisor.process.poll() is None:
            messagebox.showwarning("Already running", "Stop the currently supervised application before launching another scenario.")
            return
        if self.monitor_thread and self.monitor_thread.is_alive():
            messagebox.showwarning("Please wait", "The previous monitoring thread is still stopping.")
            return
        self.mode.set(scenario)
        self.dashboard_notebook.select(0)
        self.launch()

    def refresh_process_catalog(self):
        if not hasattr(self, "external_process_table"):
            return
        selected = self.external_process_table.selection()
        selected_pid = None
        if selected:
            values = self.external_process_table.item(selected[0], "values")
            if values:
                selected_pid = str(values[0])
        self.external_process_table.delete(*self.external_process_table.get_children())
        try:
            rows = self.process_catalog.list_processes(self.process_search_var.get())
            for item in rows:
                iid = str(item["pid"])
                self.external_process_table.insert("", "end", iid=iid, values=(
                    item["pid"], item["name"], item["status"], f"{item['rss_mb']:.1f}", item["username"]
                ))
            if selected_pid and self.external_process_table.exists(selected_pid):
                self.external_process_table.selection_set(selected_pid)
            self.external_monitor_status.set(f"Found {len(rows)} accessible process entries · read-only mode")
        except Exception as error:
            self.external_monitor_status.set(f"Could not enumerate processes: {error}")

    def monitor_selected_process(self):
        selected = self.external_process_table.selection() if hasattr(self, "external_process_table") else ()
        if not selected:
            messagebox.showinfo("Select a process", "Select a process from the list first.")
            return
        try:
            pid = int(selected[0])
            snapshot = self.process_catalog.snapshot(pid)
            self.external_monitor_pid = pid
            self.external_monitor_created = snapshot.get("create_time")
            self._external_monitored_proc = psutil.Process(pid)
            try:
                self._external_monitored_exe = psutil.Process(pid).exe()
            except (psutil.NoSuchProcess, psutil.AccessDenied, psutil.Error):
                self._external_monitored_exe = None
            self.external_hang_counts[pid] = 0
            self._show_external_process_snapshot(snapshot)
            self.external_monitor_status.set(f"Observing {snapshot['name']} (PID {pid}). Monitoring is read-only.")
        except (psutil.NoSuchProcess, psutil.AccessDenied, ValueError) as error:
            messagebox.showwarning("Process unavailable", str(error))

    def stop_external_monitor(self):
        self.external_monitor_pid = None
        self.external_monitor_created = None
        self._external_monitored_exe = None
        self.external_monitor_status.set("Not monitoring an external process")
        for variable in self.external_detail_vars.values():
            variable.set("—")

    def _selected_windows_process(self):
        selected = self.external_process_table.selection() if hasattr(self, "external_process_table") else ()
        if not selected:
            messagebox.showinfo("Select a process", "Select a process from the list first.")
            return None
        try:
            return self.process_catalog.snapshot(int(selected[0]))
        except (psutil.NoSuchProcess, psutil.AccessDenied, ValueError) as error:
            messagebox.showwarning("Process unavailable", str(error))
            return None

    def register_selected_windows_app(self):
        data = self._selected_windows_process()
        if not data:
            return
        try:
            # Preserve the complete original argv. This is essential for script
            # hosts such as python.exe, where crash_test.py is a launch argument.
            spec = self.windows_recovery.capture_launch_spec(data["pid"])
            executable = spec["executable"]
            if not os.path.isfile(executable):
                messagebox.showerror("Cannot register application", "A valid executable path could not be obtained.")
                return
            if self.windows_recovery.is_protected_executable(executable):
                messagebox.showerror("Protected Windows application", "Executables inside the Windows installation directory cannot be registered for recovery.")
                return
            args_preview = " ".join(spec["arguments"]) or "(none)"
            if not messagebox.askyesno(
                "Authorize recovery",
                "Authorize AutoRecover to relaunch this selected process after a detected failure?\n\n"
                f"Executable: {executable}\nArguments: {args_preview}\n"
                f"Working directory: {spec['working_directory']}\n\n"
                "The original command-line arguments will be preserved. AutoRecover will ask before every restart."
            ):
                return
            config = self.windows_launch_store.register(
                executable, spec["arguments"], spec["working_directory"], authorized=True
            )
            self.windows_recovery_status.set(
                f"Authorized for confirmation-based recovery: {config['executable']} ({len(config['arguments'])} launch argument(s))"
            )
            messagebox.showinfo(
                "Application registered",
                "Launch configuration saved, including the original command-line arguments and working directory. "
                "AutoRecover will ask before every recovery."
            )
        except Exception as error:
            messagebox.showerror("Registration failed", str(error))

    def restart_selected_windows_app(self):
        data = self._selected_windows_process()
        if not data:
            return
        executable = None
        try:
            executable = psutil.Process(data["pid"]).exe()
        except (psutil.NoSuchProcess, psutil.AccessDenied, psutil.Error) as error:
            messagebox.showerror("Cannot restart", str(error))
            return
        config = self.windows_launch_store.get(executable) if executable else None
        if not config:
            messagebox.showwarning("Not registered", "Register and authorize this executable first.")
            return
        if not messagebox.askyesno("Confirm restart", f"Restart {data['name']}?\n\nThe current process will be closed and a new instance launched. Unsaved work may be lost."):
            return
        try:
            # Packaged Windows apps (notably Microsoft Store Notepad) can expose
            # broker/helper processes that do not own the visible application window.
            # Never kill/relaunch such a helper and claim that the visible app restarted.
            windows = self.windows_recovery.visible_windows_for_pid(data["pid"]) if os.name == "nt" else []
            if os.name == "nt" and not windows and "\\windowsapps\\" in executable.casefold():
                messagebox.showwarning(
                    "Select the visible application process",
                    "This Notepad process does not own a visible window. Windows packaged apps can use helper/broker processes.\n\n"
                    "In the process list, select the Notepad.exe entry that owns the visible Notepad window (GUI responsiveness should not say 'no visible GUI window'), then register and restart that process. No process was terminated."
                )
                return

            if windows:
                closed = self.windows_recovery.request_graceful_window_close(
                    data["pid"], data["create_time"], timeout=5.0
                )
                if closed < 1:
                    raise RuntimeError("No application window was closed; restart was cancelled.")
            else:
                # For console/background executables with no GUI, process termination
                # is the only available close operation. Identity is rechecked first.
                self.windows_recovery.terminate_if_same_process(data["pid"], data["create_time"])

            launched = self.windows_recovery.launch(executable)
            self.windows_recovery_status.set(
                f"Restart requested after closing the selected application window. New PID: {launched['pid']}. Verify the new window in Windows."
            )
            self.refresh_process_catalog()
        except Exception as error:
            messagebox.showerror("Restart failed", str(error))

    def _show_external_process_snapshot(self, data):
        values = {
            "name": data["name"], "pid": str(data["pid"]), "status": data["status"],
            "cpu": f"{data['cpu_percent']:.1f}%", "rss": f"{data['rss_mb']:.1f} MB",
            "vms": f"{data['vms_mb']:.1f} MB", "threads": str(data["threads"]),
            "user": data["username"], "command": data["cmdline"] or "(not available)",
        }
        for key, value in values.items():
            self.external_detail_vars[key].set(value)
        hung = self.process_catalog.is_gui_window_hung(data["pid"])
        self.external_detail_vars["hang"].set(
            "Unresponsive GUI window detected" if hung is True else
            "No hung GUI window detected" if hung is False else
            "Not applicable / no visible GUI window"
        )
        if hung is True and self.external_monitor_pid == data["pid"]:
            key = (data["pid"], data.get("create_time"), "hang")
            config = self.windows_launch_store.get(self._external_monitored_exe) if getattr(self, "_external_monitored_exe", None) else None
            if config and config.get("authorized") and key not in self._external_failure_prompted:
                self._external_failure_prompted.add(key)
                if messagebox.askyesno("Unresponsive application detected", f"{data['name']} appears unresponsive. Restart it?\n\nUnsaved work may be lost."):
                    try:
                        windows = self.windows_recovery.visible_windows_for_pid(data["pid"]) if os.name == "nt" else []
                        if windows:
                            self.windows_recovery.request_graceful_window_close(data["pid"], data["create_time"], timeout=2.0)
                        else:
                            self.windows_recovery.terminate_if_same_process(data["pid"], data["create_time"])
                        launched = self.windows_recovery.launch(self._external_monitored_exe)
                        self.windows_recovery_status.set(f"Hang recovery requested after closing the selected window. New PID: {launched['pid']}")
                        self.external_monitor_pid = None
                        self.external_monitor_created = None
                    except Exception as error:
                        messagebox.showerror("Hang recovery failed", str(error))

    def _external_monitor_tick(self):
        pid = self.external_monitor_pid
        if pid is not None:
            try:
                snapshot = self.process_catalog.snapshot(
                    pid, expected_create_time=self.external_monitor_created
                )
                self._show_external_process_snapshot(snapshot)
            except psutil.NoSuchProcess:
                created = self.external_monitor_created
                self.external_monitor_status.set(f"Process {pid} exited or its PID identity changed. Observation stopped.")
                self.external_monitor_pid = None
                self.external_monitor_created = None
                # A vanished process is not automatically assumed to have crashed:
                # ask the user, and only offer relaunch for an authorized executable.
                identity_key = (pid, created)
                if identity_key not in self._external_failure_prompted:
                    self._external_failure_prompted.add(identity_key)
                    try:
                        old_exe = getattr(self, "_external_monitored_exe", None)
                        config = self.windows_launch_store.get(old_exe) if old_exe else None
                        exit_code = None
                        try:
                            exit_code = self._external_monitored_proc.wait(timeout=0) if getattr(self, "_external_monitored_proc", None) else None
                        except (psutil.Error, TypeError):
                            pass
                        if exit_code == 0:
                            self.windows_recovery_status.set("The monitored application exited normally. No recovery was offered.")
                        elif config and config.get("authorized") and messagebox.askyesno(
                            "Monitored process exited", f"The monitored process (PID {pid}) exited (exit code: {exit_code if exit_code is not None else 'unavailable'}). Would you like AutoRecover to relaunch {Path(old_exe).name}?\n\nAn unavailable exit code cannot prove that this was a crash. Unsaved work cannot be restored."):
                            launched = self.windows_recovery.launch(old_exe)
                            self.windows_recovery_status.set(f"Recovery launch requested by user. New PID: {launched['pid']}")
                    except Exception as error:
                        messagebox.showerror("Recovery failed", str(error))
            except psutil.AccessDenied:
                self.external_monitor_status.set(f"Access denied while reading PID {pid}. Try an application you own.")
                self.external_monitor_pid = None
                self.external_monitor_created = None
            except Exception as error:
                self.external_monitor_status.set(f"Monitoring issue: {error}")
                self.external_monitor_pid = None
                self.external_monitor_created = None
        self.root.after(2500, self._external_monitor_tick)

    def _refresh_diagnostics_summary(self):
        try:
            summary = self.supervisor.diagnostic_history.summary()
            categories = summary["by_category"]
            category_text = ", ".join(
                f"{name}: {count}" for name, count in sorted(categories.items())
            ) or "none yet"
            recurring = summary["recurring"]
            recurring_text = (
                "; ".join(f"{item['signature'].split('|', 1)[0]} ×{item['count']}"
                          for item in recurring[:3])
                if recurring else "none detected"
            )
            latest = summary.get("latest") or {}
            latest_text = latest.get("probable_cause", "No failure diagnosis yet.")
            warning_text = summary.get("warning_total", 0)
            self.diagnostic_summary_var.set(
                f"Recorded failures: {summary['total']} | Warnings: {warning_text} | Categories: {category_text}\n"
                f"Recurring patterns: {recurring_text}\n"
                f"Latest probable cause: {latest_text}"
            )
        except Exception as error:
            self.diagnostic_summary_var.set(f"Could not load diagnostic history: {error}")

    def _refresh_optimization_summary(self, telemetry=None):
        try:
            telemetry = telemetry or self.resource_history.summary()
            storage = self.checkpoint_manager.storage_stats()
            cpu_cycle = telemetry.get("average_supervisor_cpu_cycle_pct")
            cpu_text = f"{cpu_cycle:.2f}%" if cpu_cycle is not None else "not sampled yet"
            recovery_events = [event for event in self.supervisor.logger.read_all()
                               if event.get("kind") == "RECOVERY SUCCESS"
                               and event.get("application") == "memory_pressure_app"
                               and event.get("estimated_process_rss_reduction_mb") is not None]
            rss_reduction_values = [float(event["estimated_process_rss_reduction_mb"]) for event in recovery_events]
            average_rss_reduction = (sum(rss_reduction_values) / len(rss_reduction_values)
                                     if rss_reduction_values else None)
            available_deltas = [float(event["system_available_ram_delta_mb"]) for event in recovery_events
                                if event.get("system_available_ram_delta_mb") is not None]
            average_available_delta = (sum(available_deltas) / len(available_deltas)
                                       if available_deltas else None)
            rss_text = (f"{average_rss_reduction:+.1f} MB avg. estimated process RSS difference"
                        if average_rss_reduction is not None else "no recovery RSS samples yet")
            available_text = (f"{average_available_delta:+.1f} MB avg. system available-RAM change"
                              if average_available_delta is not None else "system RAM delta not sampled")
            self.optimization_summary_var.set(
                f"Resource samples: {telemetry['samples']} | "
                f"Avg. monitor cycle: {telemetry['average_cycle_ms']:.2f} ms | "
                f"Estimated cycle share: {telemetry['average_overhead_pct']:.2f}%\n"
                f"Measured supervisor CPU during monitor cycles: {cpu_text} | {rss_text}\n"
                f"{available_text}\n"
                f"Checkpoint history: {storage['history_count']}/"
                f"{storage['retention_limit']} retained | "
                f"Storage: {storage['total_kb']:.1f} KB"
            )
        except Exception as error:
            self.optimization_summary_var.set(f"Optimization metrics unavailable: {error}")

    def _load_recovery_statistics(self):
        """Rebuild dashboard recovery counters from persistent event history."""
        try:
            events = self.supervisor.logger.read_all()
            with self.stats_lock:
                failure_events = [event for event in events
                                  if str(event.get("kind", "")).upper() == "FAILURE"]
                failure_keys = {
                    event.get("incident_id") or
                    f"legacy:{event.get('time')}:{event.get('pid')}:{event.get('message')}"
                    for event in failure_events
                }
                self._counted_failure_incidents = set(failure_keys)
                self.failure_count = len(failure_keys)
                self.recovery_attempts = sum(
                    1 for event in events
                    if (
                        str(event.get("kind", "")).upper() == "RECOVERY ATTEMPT STARTED"
                        or (
                            str(event.get("kind", "")).upper() == "RECOVERY"
                            and "restart attempt" in str(event.get("message", "")).lower()
                            and "launched" in str(event.get("message", "")).lower()
                        )
                    )
                )
                self.successful_recoveries = sum(
                    1 for event in events
                    if str(event.get("kind", "")).upper() == "RECOVERY SUCCESS"
                )
                self.failed_recoveries = sum(
                    1 for event in events
                    if str(event.get("kind", "")).upper() == "RECOVERY FAILED"
                )
                self.recovery_durations = [
                    float(event["recovery_duration_seconds"])
                    for event in events
                    if str(event.get("kind", "")).upper() == "RECOVERY SUCCESS"
                    and event.get("recovery_duration_seconds") is not None
                ]
            self._refresh_recovery_stats()
            self._refresh_recovery_incidents()
        except Exception as error:
            self._event({
                "time": time.strftime("%Y-%m-%d %H:%M:%S"),
                "kind": "WARNING",
                "message": f"Could not restore recovery statistics: {error}"
            })

    def _refresh_recovery_incidents(self):
        """Build a readable incident timeline from persisted recovery events."""
        if not hasattr(self, "incident_table"):
            return
        try:
            grouped = {}
            for event in self.supervisor.logger.read_all():
                incident_id = event.get("incident_id")
                if not incident_id:
                    continue
                incident = grouped.setdefault(incident_id, {
                    "started": event.get("failure_timestamp") or event.get("time", ""),
                    "failure": "Unknown failure",
                    "attempts": [],
                    "failed_attempts": [],
                    "status": "IN PROGRESS",
                    "duration": "—",
                    "latest": event.get("message", "")
                })
                kind = str(event.get("kind", "")).upper()
                message = str(event.get("message", ""))
                incident["latest"] = message
                if kind == "FAILURE":
                    if incident["failure"] == "Unknown failure":
                        incident["failure"] = message.split(":", 1)[0][:32]
                        incident["started"] = event.get("failure_timestamp") or event.get("time", incident["started"])
                elif kind == "RECOVERY ATTEMPT STARTED" or (
                    kind == "RECOVERY" and "restart attempt" in message.lower()
                    and "launched" in message.lower()
                ):
                    attempt = event.get("attempt")
                    if attempt is not None and attempt not in incident["attempts"]:
                        incident["attempts"].append(attempt)
                elif kind == "RECOVERY ATTEMPT FAILED":
                    attempt = event.get("attempt")
                    if attempt is not None and attempt not in incident["failed_attempts"]:
                        incident["failed_attempts"].append(attempt)
                elif kind == "RECOVERY SUCCESS":
                    incident["status"] = "RECOVERED"
                    duration = event.get("recovery_duration_seconds", event.get("duration_seconds"))
                    if duration is not None:
                        incident["duration"] = f"{float(duration):.1f} sec"
                elif kind == "RECOVERY FAILED":
                    incident["status"] = "EXHAUSTED"
                elif kind == "RECOVERY CANCELLED":
                    incident["status"] = "CANCELLED"

            for item in self.incident_table.get_children():
                self.incident_table.delete(item)
            for incident_id, incident in list(grouped.items())[-25:]:
                attempts = len(incident["attempts"])
                failed_attempts = len(incident["failed_attempts"])
                attempt_text = f"{attempts} launched"
                if failed_attempts:
                    attempt_text += f" / {failed_attempts} failed"
                self.incident_table.insert(
                    "", "end",
                    values=(
                        incident["started"], incident_id, incident["failure"],
                        attempt_text, incident["status"], incident["duration"],
                        incident["latest"][:150]
                    )
                )
        except Exception as error:
            # Incident history must not interrupt process monitoring.
            return

    def _failure_report_rows(self):
        """Combine the unified event stream with dedicated crash/diagnosis stores."""
        rows = []
        for event in self.supervisor.logger.read_all():
            rows.append({
                "timestamp": event.get("time") or event.get("timestamp", ""),
                "application": event.get("application", "AutoRecover"),
                "source": "event_log",
                "event_type": event.get("kind", ""),
                "pid": event.get("pid", ""),
                "exit_code": event.get("exit_code", ""),
                "category": event.get("category", ""),
                "cpu_percent": event.get("cpu_percent", ""),
                "ram_mb": event.get("ram_mb", ""),
                "message": event.get("message", ""),
                "recommendation": event.get("advice") or event.get("recovery_action", "")
            })

        for record in self.supervisor.crash_history.list_records():
            rows.append({
                "timestamp": record.get("timestamp", ""),
                "application": record.get("application", "monitored_application"),
                "source": "crash_history",
                "event_type": "CRASH",
                "pid": record.get("pid", ""),
                "exit_code": record.get("exit_code", ""),
                "category": record.get("failure_type", ""),
                "cpu_percent": "",
                "ram_mb": "",
                "message": record.get("reason", ""),
                "recommendation": "Review exit code and application logs."
            })

        for record in self.supervisor.diagnostic_history.list_records():
            rows.append({
                "timestamp": record.get("timestamp", ""),
                "application": record.get("application", "monitored_application"),
                "source": "diagnostic_history",
                "event_type": record.get("failure_type", "DIAGNOSIS"),
                "pid": record.get("pid", ""),
                "exit_code": record.get("exit_code", ""),
                "category": record.get("category", ""),
                "cpu_percent": record.get("cpu_percent", ""),
                "ram_mb": record.get("ram_mb", ""),
                "message": record.get("reason", ""),
                "recommendation": record.get("recovery_action", "")
            })
        return rows

    def export_failure_report_csv(self):
        """Export failure, recovery, crash and resource-diagnosis records."""
        destination = filedialog.asksaveasfilename(
            parent=self.root,
            title="Export AutoRecover Failure Report",
            defaultextension=".csv",
            filetypes=[("CSV report", "*.csv")],
            initialfile="autorecover_failure_report.csv"
        )
        if not destination:
            return
        fields = [
            "timestamp", "application", "source", "event_type", "pid",
            "exit_code", "category", "cpu_percent", "ram_mb",
            "message", "recommendation"
        ]
        try:
            rows = self._failure_report_rows()
            with open(destination, "w", newline="", encoding="utf-8-sig") as handle:
                writer = csv.DictWriter(handle, fieldnames=fields)
                writer.writeheader()
                writer.writerows(rows)
            messagebox.showinfo(
                "Report exported",
                f"Exported {len(rows)} records to:\n{destination}"
            )
        except OSError as error:
            messagebox.showerror("Export failed", str(error))

    def export_event_log_txt(self):
        """Export a readable report including events and persistent histories."""
        destination = filedialog.asksaveasfilename(
            parent=self.root,
            title="Export AutoRecover Event Log",
            defaultextension=".txt",
            filetypes=[("Text report", "*.txt")],
            initialfile="autorecover_event_report.txt"
        )
        if not destination:
            return
        try:
            rows = self._failure_report_rows()
            with open(destination, "w", encoding="utf-8") as handle:
                handle.write("AUTORECOVER — FAILURE AND RECOVERY REPORT\n")
                handle.write("=" * 58 + "\n")
                handle.write(
                    f"Generated: {time.strftime('%Y-%m-%d %H:%M:%S')}\n"
                    f"Records included: {len(rows)}\n"
                    f"Application log directory: {self.data_dir / 'application_logs'}\n\n"
                )
                for row in rows:
                    handle.write(
                        f"[{row['timestamp']}] [{row['source']}] "
                        f"[{row['event_type']}] {row['message']}\n"
                    )
                    details = []
                    for key in ("application", "pid", "exit_code", "category",
                                 "cpu_percent", "ram_mb"):
                        if row.get(key) not in ("", None):
                            details.append(f"{key}={row[key]}")
                    if details:
                        handle.write("  " + " | ".join(details) + "\n")
                    if row.get("recommendation"):
                        handle.write(f"  Recommendation: {row['recommendation']}\n")
            messagebox.showinfo(
                "Report exported", f"Event report saved to:\n{destination}"
            )
        except OSError as error:
            messagebox.showerror("Export failed", str(error))

    def _load_previous_crash_history(self):
        """Show recent crash records from previous AutoRecover sessions."""
        try:
            records = self.supervisor.crash_history.list_records()
            if not records:
                return

            self.log.configure(state="normal")
            self.log.insert(
                "end",
                f"--- PERSISTENT CRASH HISTORY: {len(records)} record(s) ---\n"
            )
            for record in records[-20:]:
                self.log.insert(
                    "end",
                    "[{timestamp}] [CRASH HISTORY] PID {pid} | "
                    "Exit code {exit_code} | {reason}\n".format(
                        timestamp=record.get("timestamp", "unknown time"),
                        pid=record.get("pid", "unknown"),
                        exit_code=record.get("exit_code", "unknown"),
                        reason=record.get("reason", "Process terminated")
                    )
                )
            self.log.insert("end", "--- END PREVIOUS CRASH HISTORY ---\n")
            self.log.see("end")
            self.log.configure(state="disabled")
        except Exception as error:
            # History display is useful but must never prevent startup.
            self.log.configure(state="normal")
            self.log.insert(
                "end", f"[WARNING] Could not load crash history: {error}\n"
            )
            self.log.configure(state="disabled")

    def _event(self, event):
        # UI-originated monitoring events are persisted here. Supervisor events
        # carry _persisted=True because emit() has already written them.
        if not event.get("_persisted"):
            self.supervisor.logger.write(
                event, application=self.supervisor.application_name
            )

        kind = str(event.get("kind", "")).upper()
        message = str(event.get("message", ""))

        with self.stats_lock:
            if kind == "FAILURE":
                incident_key = event.get("incident_id") or (
                    f"legacy:{event.get('time')}:{event.get('pid')}:{event.get('message')}"
                )
                if incident_key not in self._counted_failure_incidents:
                    self._counted_failure_incidents.add(incident_key)
                    self.failure_count += 1
                self.pending_recovery_started = time.monotonic()
            elif kind == "RECOVERY ATTEMPT STARTED":
                self.recovery_attempts += 1
            elif kind == "RECOVERY SUCCESS":
                self.successful_recoveries += 1
                duration = event.get("recovery_duration_seconds", event.get("duration_seconds"))
                if duration is not None:
                    self.recovery_durations.append(float(duration))
                self.pending_recovery_started = None
            elif kind == "RECOVERY FAILED":
                self.failed_recoveries += 1
                self.pending_recovery_started = None

        self.root.after(0, lambda e=event: self._show_event(e))

    def _show_event(self, event):
        kind = str(event.get("kind", "INFO")).upper()
        message = event.get("message", "")

        self.log.configure(state="normal")
        self.log.insert(
            "end",
            f"[{event.get('time', '')}] [{kind}] {message}\n"
        )
        if event.get("advice"):
            self.log.insert("end", f"  Recommendation: {event['advice']}\n")
        self.log.see("end")
        self.log.configure(state="disabled")

        if kind == "CRASH":
            self.notification.set(f"CRASH DETECTED — {message}")
            self.notification_label.configure(bg="#7f1d1d", fg="#fee2e2")
        elif kind == "RESOURCE WARNING":
            self.notification.set(f"RESOURCE WARNING — {message}")
            self.notification_label.configure(bg="#78350f", fg="#fef3c7")
            self._refresh_diagnostics_summary()
        elif kind == "DIAGNOSIS":
            self.notification.set(f"DIAGNOSIS — {message}")
            self.notification_label.configure(bg="#1e3a8a", fg="#dbeafe")
            self._refresh_diagnostics_summary()
        elif kind == "HANG STATUS":
            self.notification.set(f"HANG MONITOR — {message}")
            self.notification_label.configure(bg="#78350f", fg="#fef3c7")
        elif kind in ("FAILURE", "ERROR"):
            self.notification.set(f"ATTENTION — {kind}: {message}")
            self.notification_label.configure(bg="#7f1d1d", fg="#fee2e2")
            # recover() persists a classified diagnosis before emitting FAILURE.
            # Refresh this panel here as well as on DIAGNOSIS events so crash and
            # hang incidents from the demo supervisor appear immediately.
            if kind == "FAILURE":
                self._refresh_diagnostics_summary()
        elif kind.startswith("RECOVERY"):
            self.notification.set(f"{kind} — {message}")
            if kind == "RECOVERY SUCCESS":
                self.notification_label.configure(bg="#14532d", fg="#dcfce7")
                self._refresh_optimization_summary()
            elif kind == "RECOVERY FAILED":
                self.notification_label.configure(bg="#7f1d1d", fg="#fee2e2")
            else:
                self.notification_label.configure(bg="#78350f", fg="#fef3c7")
        elif kind == "PROCESS":
            self.notification.set(f"PROCESS — {message}")
            self.notification_label.configure(bg="#14532d", fg="#dcfce7")

        self.status.set(kind)
        self._refresh_recovery_stats()
        if kind.startswith("RECOVERY") or kind == "FAILURE":
            self._refresh_recovery_incidents()

    def _refresh_recovery_stats(self):
        with self.stats_lock:
            failures = self.failure_count
            attempts = self.recovery_attempts
            successes = self.successful_recoveries
            failed = self.failed_recoveries
            durations = list(self.recovery_durations)

        self.stat_failures.set(str(failures))
        self.stat_attempts.set(str(attempts))
        self.stat_success.set(str(successes))
        self.stat_failed.set(str(failed))
        if durations:
            self.stat_average.set(
                f"{sum(durations) / len(durations):.1f} sec"
            )
        else:
            self.stat_average.set("—")

    def _build_command(self, mode):
        """Build a supervised command for one of the three lab applications."""
        if mode == "transaction":
            app = self.base_dir / "transaction_app.py"
            state = self.data_dir / "transaction_journal.json"
        elif mode == "file":
            app = self.base_dir / "file_processing_app.py"
            state = self.data_dir / "file_processing_checkpoint.json"
        elif mode == "memory":
            app = self.base_dir / "memory_pressure_app.py"
            state = self.data_dir / "memory_pressure_state.json"
        else:
            raise ValueError("Choose Transaction Processing, File Processing or Memory Pressure Recovery.")
        return [
            sys.executable, str(app),
            "--heartbeat", str(self.heartbeat_path),
            "--state", str(state)
        ]

    def launch(self):
        if self.supervisor.process and self.supervisor.process.poll() is None:
            messagebox.showwarning(
                "Already running",
                "Stop the current process before launching another."
            )
            return
        if self.monitor_thread and self.monitor_thread.is_alive():
            messagebox.showwarning(
                "Please wait",
                "The previous monitoring thread is still stopping."
            )
            return
        self.active_scenario = self.mode.get()
        self._start_command(self._build_command(self.mode.get()))

    def _start_command(self, command):
        try:
            self.last_command = list(command)
            self.heartbeat_path.unlink(missing_ok=True)
            self.heartbeat.reset()
            self.monitor_stop.clear()
            self.resource_analyzer = self._make_resource_analyzer()
            self.adaptive_monitor = self._make_adaptive_monitor()
            self.last_interval = self.config.poll_interval
            self.last_priority_recommendation = None
            self.last_hang_stage = None
            self.active_resource_anomalies.clear()

            pid = self.supervisor.launch(command)
            self.pid.set(str(pid))
            self.heartbeat_display.set("Waiting for signal")
            self.interval_display.set(f"{self.config.poll_interval:.1f} sec")
            self.status.set("MONITORING")
            self.notification.set(f"Monitoring process PID {pid}")
            self.notification_label.configure(bg="#14532d", fg="#dcfce7")

            self.monitor_thread = threading.Thread(
                target=self._monitor_loop, daemon=True
            )
            self.monitor_thread.start()
        except Exception as error:
            messagebox.showerror("Launch failed", str(error))

    def _monitor_loop(self):
        while not self.monitor_stop.is_set() and self.supervisor.running:
            cycle_started = time.perf_counter()
            try:
                supervisor_proc = psutil.Process(os.getpid())
                supervisor_cpu_before = supervisor_proc.cpu_times()
            except (psutil.Error, OSError):
                supervisor_proc = None
                supervisor_cpu_before = None
            try:
                heartbeat_data = self.heartbeat.read()
                heartbeat_age = self.heartbeat.age()
                result = self.supervisor.poll_once(heartbeat_data)
                if result is None:
                    break
                if result.get("normal_exit"):
                    self.root.after(0, lambda: self.status.set("STOPPED — application closed normally"))
                    self.root.after(0, lambda: self.notification.set("Application closed normally; no recovery was necessary."))
                    self.root.after(0, lambda: self.heartbeat_display.set("Stopped"))
                    break

                # Multi-stage heartbeat/hang status from FailureDetector.
                hang_stage = result.get("hang_stage")
                stage_changed = result.get("hang_stage_changed", False)
                stage_message = result.get("hang_stage_message")
                if stage_changed and hang_stage and hang_stage != self.last_hang_stage:
                    self.last_hang_stage = hang_stage
                    self._event({
                        "time": time.strftime("%Y-%m-%d %H:%M:%S"),
                        "kind": "HANG STATUS",
                        "message": stage_message or hang_stage
                    })

                failure = result.get("failure")
                if failure:
                    reason = result.get("reason")
                    if not reason:
                        reason = failure if isinstance(failure, str) else str(failure)
                    self.root.after(
                        0, lambda: self.heartbeat_display.set("STALE / TIMEOUT")
                    )
                    self.supervisor.recover(reason)
                    self.heartbeat.reset()
                    self.last_hang_stage = None
                    self.resource_analyzer = self._make_resource_analyzer()
                    self.adaptive_monitor.reset()
                    continue

                stats = result.get("stats", {})
                self.supervisor.confirm_recovery(
                    stats.get("pid"), heartbeat_data, stats=stats
                )
                cpu_value = float(stats.get("cpu", 0.0))
                ram_value = float(stats.get("rss_mb", 0.0))
                heartbeat_matches_pid = bool(
                    heartbeat_data
                    and heartbeat_data.get("pid") == stats.get("pid")
                    and heartbeat_age <= self.config.heartbeat_timeout
                )
                memory_test_active = bool(
                    self.active_scenario == "memory"
                    and heartbeat_data
                    and heartbeat_data.get("resource_test_active")
                )
                if self.active_scenario == "memory":
                    # Do not apply the 35 MB limit to the app's idle startup or
                    # its post-recovery safe mode. Arm it only after the user
                    # explicitly starts the bounded memory-pressure test.
                    self.resource_analyzer.memory_limit_mb = 35.0 if memory_test_active else 0.0
                    self.resource_analyzer.resource_recovery_enabled = memory_test_active
                self.resource_analyzer.add(
                    cpu_value, ram_value,
                    recovery_eligible=(heartbeat_matches_pid and
                                       (self.active_scenario != "memory" or memory_test_active))
                )
                report = self.resource_analyzer.report()

                current_anomalies = set(report.get("anomalies", []))
                current_anomaly_keys = {item.split(":", 1)[0] for item in current_anomalies}
                new_anomaly_keys = current_anomaly_keys - self.active_resource_anomalies
                for anomaly in sorted(current_anomalies):
                    key = anomaly.split(":", 1)[0]
                    if key not in new_anomaly_keys:
                        continue
                    # Hard-limit warnings are persisted by the supervisor so
                    # they share the same event stream and remain distinct from
                    # confirmed failures. Other anomalies are advisory only.
                    if key in ("MEMORY LIMIT", "CPU LIMIT"):
                        self.supervisor.record_resource_violation(anomaly, stats)
                    else:
                        self._event({
                            "time": time.strftime("%Y-%m-%d %H:%M:%S"),
                            "kind": "RESOURCE WARNING",
                            "message": anomaly
                        })
                self.active_resource_anomalies = current_anomaly_keys

                critical_reason = report.get("critical_recovery_reason")
                if critical_reason:
                    self._event({
                        "time": time.strftime("%Y-%m-%d %H:%M:%S"),
                        "kind": "RESOURCE RECOVERY TRIGGERED",
                        "message": critical_reason
                    })
                    self.supervisor.recover(critical_reason)
                    self.heartbeat.reset()
                    self.last_hang_stage = None
                    self.resource_analyzer = self._make_resource_analyzer()
                    self.adaptive_monitor.reset()
                    self.active_resource_anomalies.clear()
                    continue

                next_interval = self.adaptive_monitor.update(
                    report["average_cpu"]
                )
                recommendation = report["priority_recommendation"]

                if recommendation != self.last_priority_recommendation:
                    self.last_priority_recommendation = recommendation
                    self._event({
                        "time": time.strftime("%H:%M:%S"),
                        "kind": "RESOURCE ADVISORY",
                        "message": recommendation
                    })

                if abs(next_interval - self.last_interval) >= 0.01:
                    self.last_interval = next_interval
                    self._event({
                        "time": time.strftime("%H:%M:%S"),
                        "kind": "ADAPTIVE MONITOR",
                        "message": (
                            f"Polling interval changed to {next_interval:.1f}s. "
                            f"{self.adaptive_monitor.last_reason}."
                        )
                    })

                monitor_cycle_elapsed = max(1e-9, time.perf_counter() - cycle_started)
                monitor_cycle_ms = monitor_cycle_elapsed * 1000.0
                supervisor_cpu_pct = None
                if supervisor_proc is not None and supervisor_cpu_before is not None:
                    try:
                        supervisor_cpu_after = supervisor_proc.cpu_times()
                        cpu_delta = ((supervisor_cpu_after.user + supervisor_cpu_after.system) -
                                     (supervisor_cpu_before.user + supervisor_cpu_before.system))
                        supervisor_cpu_pct = max(0.0, cpu_delta / monitor_cycle_elapsed * 100.0)
                    except (psutil.Error, OSError):
                        supervisor_cpu_pct = None
                # This is a wall-time estimate of monitoring work per polling
                # period, not a measurement of operating-system CPU accounting.
                estimated_overhead_pct = min(
                    100.0, monitor_cycle_ms / max(next_interval * 1000.0, 1.0) * 100.0
                )
                now_wall = time.time()
                if now_wall - self.last_resource_history_write >= 5.0:
                    self.resource_history.add({
                        "timestamp": time.strftime("%Y-%m-%d %H:%M:%S"),
                        "pid": stats.get("pid"),
                        "cpu_percent": cpu_value,
                        "ram_mb": ram_value,
                        "poll_interval_sec": next_interval,
                        "monitor_cycle_ms": monitor_cycle_ms,
                        "estimated_overhead_pct": estimated_overhead_pct,
                        "supervisor_cpu_cycle_pct": supervisor_cpu_pct
                    })
                    self.last_resource_history_write = now_wall
                    telemetry_summary = self.resource_history.summary()
                    self.root.after(
                        0, lambda summary=telemetry_summary:
                            self._refresh_optimization_summary(summary)
                    )

                self.root.after(
                    0,
                    lambda s=stats, h=heartbeat_data, age=heartbeat_age,
                           interval=next_interval:
                        self._update_dashboard(s, h, age, interval)
                )
                self.monitor_stop.wait(next_interval)

            except Exception as error:
                self._event({
                    "time": time.strftime("%H:%M:%S"),
                    "kind": "MONITOR ERROR",
                    "message": str(error)
                })
                self.monitor_stop.set()
                break

    def _update_dashboard(self, stats, heartbeat_data, heartbeat_age, interval):
        # Ignore queued UI updates after the user has stopped monitoring.
        if self.monitor_stop.is_set():
            return

        cpu_value = float(stats.get("cpu", 0.0))
        ram_value = float(stats.get("rss_mb", 0.0))
        self.cpu.set(f"{cpu_value:.1f}%")
        self.ram.set(f"{ram_value:.1f} MB")
        self.interval_display.set(f"{interval:.1f} sec")
        self.cpu_chart.add_value(cpu_value)
        self.ram_chart.add_value(ram_value)

        if heartbeat_data and heartbeat_data.get("beat") is not None:
            beat = heartbeat_data["beat"]
            if heartbeat_age <= self.config.heartbeat_timeout:
                self.heartbeat_display.set(f"ALIVE · #{beat}")
            else:
                self.heartbeat_display.set(f"STALE · #{beat}")
        else:
            self.heartbeat_display.set("No signal")

        self.table.delete(*self.table.get_children())
        self.table.insert(
            "", "end",
            values=(
                stats.get("pid", self.pid.get()),
                stats.get("status", "unknown"),
                f"{stats.get('elapsed', 0):.0f}s",
                f"{cpu_value:.1f}%",
                f"{ram_value:.1f} MB"
            )
        )
        self._refresh_recovery_stats()

    def _stop_current_process(self):
        self.monitor_stop.set()
        self.supervisor.stop()
        if self.monitor_thread and self.monitor_thread.is_alive():
            self.monitor_thread.join(timeout=1.5)

    def stop(self):
        # Stop the worker and monitoring thread first.
        self._stop_current_process()

        # Clear live values so the dashboard cannot imply the old worker
        # is still alive after Stop has completed.
        self.pid.set("—")
        self.cpu.set("—")
        self.ram.set("—")
        self.heartbeat_display.set("STOPPED")
        self.interval_display.set("—")

        # Remove the terminated process from the live process table.
        for item in self.table.get_children():
            self.table.delete(item)

        self.status.set("STOPPED")
        self.notification.set("Monitoring stopped by user.")
        self.notification_label.configure(bg="#374151", fg="#f3f4f6")

    def apply_settings(self):
        try:
            values = {
                "poll_interval": float(self.setting_vars["poll_interval"].get()),
                "heartbeat_timeout": float(self.setting_vars["heartbeat_timeout"].get()),
                "memory_limit_mb": float(self.setting_vars["memory_limit_mb"].get()),
                "max_restarts": int(self.setting_vars["max_restarts"].get()),
                "min_poll_interval": float(self.setting_vars["min_poll_interval"].get()),
                "max_poll_interval": float(self.setting_vars["max_poll_interval"].get()),
                "cpu_priority_threshold": float(self.setting_vars["cpu_priority_threshold"].get()),
                "cpu_limit_percent": float(self.setting_vars["cpu_limit_percent"].get()),
                "cpu_spike_threshold_percent": float(self.setting_vars["cpu_spike_threshold_percent"].get()),
                "memory_growth_threshold_mb": float(self.setting_vars["memory_growth_threshold_mb"].get()),
                "checkpoint_interval_seconds": float(self.setting_vars["checkpoint_interval_seconds"].get()),
                "checkpoint_retention": int(self.setting_vars["checkpoint_retention"].get()),
                "resource_recovery_sustain_seconds": float(
                    self.setting_vars["resource_recovery_sustain_seconds"].get()
                ),
                "resource_recovery_enabled": bool(self.resource_recovery_enabled_var.get())
            }
            if values["poll_interval"] <= 0 or values["heartbeat_timeout"] <= 0:
                raise ValueError("Polling interval and heartbeat timeout must be positive.")
            if values["min_poll_interval"] <= 0:
                raise ValueError("Minimum adaptive interval must be positive.")
            if values["max_poll_interval"] < values["min_poll_interval"]:
                raise ValueError("Maximum adaptive interval must be >= minimum interval.")
            if values["memory_limit_mb"] < 0 or values["max_restarts"] < 0:
                raise ValueError("Memory limit and restart count cannot be negative.")
            if not 0 <= values["cpu_priority_threshold"] <= 100:
                raise ValueError("CPU advisory threshold must be between 0 and 100.")
            if not 0 <= values["cpu_limit_percent"] <= 100:
                raise ValueError("CPU resource limit must be between 0 and 100 (0 disables it).")
            if not 1 <= values["cpu_spike_threshold_percent"] <= 100:
                raise ValueError("CPU spike threshold must be between 1 and 100.")
            if values["memory_growth_threshold_mb"] <= 0:
                raise ValueError("Memory growth warning threshold must be positive.")
            if values["checkpoint_interval_seconds"] <= 0:
                raise ValueError("Checkpoint interval must be positive.")
            if values["resource_recovery_sustain_seconds"] <= 0:
                raise ValueError("Resource auto-recovery sustain time must be positive.")
            if values["checkpoint_retention"] < 2:
                raise ValueError("Keep at least 2 checkpoint versions.")

            for key, value in values.items():
                setattr(self.config, key, value)

            self.config.save(str(self.config_path))
            self.adaptive_monitor = self._make_adaptive_monitor()
            self.resource_analyzer = self._make_resource_analyzer()
            self.checkpoint_manager = CheckpointManager(
                self.data_dir / "checkpoint.json",
                retention=self.config.checkpoint_retention
            )
            self._refresh_optimization_summary()
            messagebox.showinfo(
                "Settings saved",
                f"Settings saved to:\n{self.config_path}\n\n"
                "New thresholds are active. Restart the monitored worker "
                "for a clean benchmark."
            )
        except (ValueError, TypeError) as error:
            messagebox.showerror("Invalid setting", str(error))

    def close(self):
        self.stop()
        self.root.destroy()


if __name__ == "__main__":
    root = tk.Tk()
    AutoRecoverApp(root)
    root.mainloop()
