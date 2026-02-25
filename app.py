"""
app.py — Tkinter desktop launcher for the Twitter Agent.

Double-click to launch:
  - Windows: run.bat
  - Linux/WSL: run.sh

UI layout:
  ┌─────────────────────────────────────────┐
  │  🐦 Twitter Agent Control Panel          │
  ├─────────────────────────────────────────┤
  │  ● Running  │  Next: 5h 23m             │
  ├──────────────────────┬──────────────────┤
  │  [Start]  [Stop]     │  [▶ Run Now]     │
  │  [🌐 Open Dashboard] │                  │
  ├─────────────────────────────────────────┤
  │  Live Log:                              │
  │  ┌───────────────────────────────────┐  │
  │  │ 02:33 [INFO] Tweet generated...   │  │
  │  └───────────────────────────────────┘  │
  └─────────────────────────────────────────┘
"""

import os
import subprocess
import sys
import threading
import time
import tkinter as tk
import webbrowser
from datetime import datetime
from tkinter import scrolledtext

# Determine port (default 8642) — read same default as Config
WEBHOOK_PORT = int(os.getenv("WEBHOOK_PORT", "8642"))
DASHBOARD_URL = f"http://localhost:{WEBHOOK_PORT}"
RUN_NOW_URL = f"{DASHBOARD_URL}/api/run-now"

# Colors
BG_DARK = "#1e293b"
BG_LIGHT = "#f1f5f9"
ACCENT = "#3b82f6"
SUCCESS = "#16a34a"
DANGER = "#dc2626"
TEXT_LIGHT = "#f8fafc"
TEXT_MUTED = "#94a3b8"


class TwitterAgentApp(tk.Tk):
    def __init__(self) -> None:
        super().__init__()
        self.title("Twitter Agent")
        self.configure(bg=BG_DARK)
        self.geometry("700x520")
        self.minsize(560, 400)
        self.resizable(True, True)

        self._process: subprocess.Popen | None = None
        self._reader_thread: threading.Thread | None = None

        self._build_ui()
        self._set_status("stopped")

        # Auto-start the agent on launch
        self.after(300, self._start)

    # ------------------------------------------------------------------
    # UI
    # ------------------------------------------------------------------

    def _build_ui(self) -> None:
        # Header bar
        header = tk.Frame(self, bg=BG_DARK, pady=14)
        header.pack(fill=tk.X, padx=0)
        tk.Label(
            header,
            text="🐦  Twitter Agent Control Panel",
            font=("Segoe UI", 14, "bold"),
            bg=BG_DARK,
            fg=TEXT_LIGHT,
        ).pack(side=tk.LEFT, padx=20)

        # Status bar
        status_frame = tk.Frame(self, bg="#0f172a", pady=8)
        status_frame.pack(fill=tk.X)

        self._status_dot = tk.Label(
            status_frame, text="●", font=("Segoe UI", 12), bg="#0f172a", fg=TEXT_MUTED
        )
        self._status_dot.pack(side=tk.LEFT, padx=(16, 4))

        self._status_label = tk.Label(
            status_frame,
            text="Stopped",
            font=("Segoe UI", 11, "bold"),
            bg="#0f172a",
            fg=TEXT_MUTED,
        )
        self._status_label.pack(side=tk.LEFT)

        self._next_run_label = tk.Label(
            status_frame,
            text="",
            font=("Segoe UI", 10),
            bg="#0f172a",
            fg=TEXT_MUTED,
        )
        self._next_run_label.pack(side=tk.RIGHT, padx=16)

        # Button row
        btn_frame = tk.Frame(self, bg=BG_DARK, pady=12)
        btn_frame.pack(fill=tk.X, padx=16)

        self._btn_start = self._make_button(
            btn_frame, "▶ Start", SUCCESS, self._start, width=10
        )
        self._btn_start.pack(side=tk.LEFT, padx=(0, 8))

        self._btn_stop = self._make_button(
            btn_frame, "■ Stop", DANGER, self._stop, width=10
        )
        self._btn_stop.pack(side=tk.LEFT, padx=(0, 16))

        self._btn_run_now = self._make_button(
            btn_frame, "▶▶ Run Now", ACCENT, self._run_now, width=12
        )
        self._btn_run_now.pack(side=tk.LEFT, padx=(0, 8))

        self._btn_dashboard = self._make_button(
            btn_frame, "🌐 Open Dashboard", "#334155", self._open_dashboard, width=18
        )
        self._btn_dashboard.pack(side=tk.LEFT)

        # Log area
        log_header = tk.Frame(self, bg=BG_DARK)
        log_header.pack(fill=tk.X, padx=16, pady=(4, 4))
        tk.Label(
            log_header,
            text="Live Log",
            font=("Segoe UI", 10, "bold"),
            bg=BG_DARK,
            fg=TEXT_MUTED,
        ).pack(side=tk.LEFT)

        self._btn_clear = tk.Button(
            log_header,
            text="Clear",
            font=("Segoe UI", 9),
            bg="#334155",
            fg=TEXT_MUTED,
            relief=tk.FLAT,
            padx=8,
            cursor="hand2",
            command=self._clear_log,
        )
        self._btn_clear.pack(side=tk.RIGHT)

        log_frame = tk.Frame(self, bg=BG_DARK, padx=16, pady=(0, 16))
        log_frame.pack(fill=tk.BOTH, expand=True)

        self._log = scrolledtext.ScrolledText(
            log_frame,
            wrap=tk.WORD,
            font=("Consolas", 9),
            bg="#0f172a",
            fg="#94a3b8",
            insertbackground=TEXT_LIGHT,
            relief=tk.FLAT,
            borderwidth=0,
            state=tk.DISABLED,
        )
        self._log.pack(fill=tk.BOTH, expand=True)

        # Tag colors for log levels
        self._log.tag_config("INFO",    foreground="#60a5fa")
        self._log.tag_config("WARNING", foreground="#fbbf24")
        self._log.tag_config("ERROR",   foreground="#f87171")
        self._log.tag_config("CRITICAL",foreground="#ef4444")
        self._log.tag_config("DEBUG",   foreground="#6b7280")
        self._log.tag_config("time",    foreground="#475569")

    def _make_button(self, parent, text, color, command, width=10) -> tk.Button:
        return tk.Button(
            parent,
            text=text,
            font=("Segoe UI", 10, "bold"),
            bg=color,
            fg=TEXT_LIGHT,
            activebackground=color,
            activeforeground=TEXT_LIGHT,
            relief=tk.FLAT,
            padx=12,
            pady=6,
            width=width,
            cursor="hand2",
            command=command,
            bd=0,
        )

    # ------------------------------------------------------------------
    # Status helpers
    # ------------------------------------------------------------------

    def _set_status(self, state: str) -> None:
        if state == "running":
            self._status_dot.config(fg=SUCCESS)
            self._status_label.config(text="Running", fg=SUCCESS)
            self.title("● Twitter Agent — Running")
            self._btn_start.config(state=tk.DISABLED)
            self._btn_stop.config(state=tk.NORMAL)
        else:
            self._status_dot.config(fg=TEXT_MUTED)
            self._status_label.config(text="Stopped", fg=TEXT_MUTED)
            self._next_run_label.config(text="")
            self.title("○ Twitter Agent — Stopped")
            self._btn_start.config(state=tk.NORMAL)
            self._btn_stop.config(state=tk.DISABLED)

    # ------------------------------------------------------------------
    # Logging
    # ------------------------------------------------------------------

    def _log_line(self, line: str) -> None:
        """Append a line to the log widget (thread-safe via after())."""
        self.after(0, self._append_log, line)

    def _append_log(self, line: str) -> None:
        self._log.config(state=tk.NORMAL)
        now = datetime.now().strftime("%H:%M:%S")
        self._log.insert(tk.END, f"{now} ", "time")

        # Pick tag from log level keyword
        tag = "INFO"
        for level in ("CRITICAL", "ERROR", "WARNING", "DEBUG", "INFO"):
            if level in line:
                tag = level
                break
        self._log.insert(tk.END, line.rstrip() + "\n", tag)
        self._log.see(tk.END)
        self._log.config(state=tk.DISABLED)

    def _clear_log(self) -> None:
        self._log.config(state=tk.NORMAL)
        self._log.delete("1.0", tk.END)
        self._log.config(state=tk.DISABLED)

    # ------------------------------------------------------------------
    # Agent process management
    # ------------------------------------------------------------------

    def _start(self) -> None:
        if self._process and self._process.poll() is None:
            self._log_line("[INFO] Agent is already running.")
            return

        self._log_line("[INFO] Starting Twitter Agent...")

        try:
            python = sys.executable
            env = os.environ.copy()

            self._process = subprocess.Popen(
                [python, "main.py"],
                stdout=subprocess.PIPE,
                stderr=subprocess.STDOUT,
                text=True,
                bufsize=1,
                cwd=os.path.dirname(os.path.abspath(__file__)),
                env=env,
            )
        except FileNotFoundError as exc:
            self._log_line(f"[ERROR] Failed to start: {exc}")
            return

        self._set_status("running")

        # Stream output in background thread
        self._reader_thread = threading.Thread(
            target=self._stream_output, daemon=True, name="log-reader"
        )
        self._reader_thread.start()

    def _stream_output(self) -> None:
        assert self._process and self._process.stdout
        for line in iter(self._process.stdout.readline, ""):
            if line:
                self._log_line(line)
        # Process ended
        self._process.stdout.close()
        retcode = self._process.wait()
        self._log_line(f"[INFO] Agent process exited (code={retcode}).")
        self.after(0, self._set_status, "stopped")

    def _stop(self) -> None:
        if self._process and self._process.poll() is None:
            self._log_line("[INFO] Stopping agent...")
            self._process.terminate()
        else:
            self._log_line("[INFO] Agent is not running.")
        self._set_status("stopped")

    # ------------------------------------------------------------------
    # Run Now
    # ------------------------------------------------------------------

    def _run_now(self) -> None:
        self._log_line("[INFO] Triggering immediate run cycle via HTTP...")
        threading.Thread(target=self._post_run_now, daemon=True).start()

    def _post_run_now(self) -> None:
        try:
            import urllib.request
            req = urllib.request.Request(RUN_NOW_URL, data=b"", method="POST")
            with urllib.request.urlopen(req, timeout=5) as resp:
                self._log_line(f"[INFO] Run-now response: {resp.status}")
        except Exception as exc:
            self._log_line(f"[WARNING] Run-now request failed: {exc}")

    # ------------------------------------------------------------------
    # Open Dashboard
    # ------------------------------------------------------------------

    def _open_dashboard(self) -> None:
        self._log_line(f"[INFO] Opening dashboard: {DASHBOARD_URL}")
        webbrowser.open(DASHBOARD_URL)

    # ------------------------------------------------------------------
    # Cleanup on close
    # ------------------------------------------------------------------

    def on_close(self) -> None:
        self._stop()
        self.after(500, self.destroy)


def main() -> None:
    app = TwitterAgentApp()
    app.protocol("WM_DELETE_WINDOW", app.on_close)
    app.mainloop()


if __name__ == "__main__":
    main()
