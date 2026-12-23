"""SyncFreeze windows: status, settings, pause, about, and updates."""
import logging
import threading
import tkinter as tk
import webbrowser
from tkinter import ttk

from syncfreeze.config import get_enabled_service_ids, save_config, set_enabled_services
from syncfreeze.process_mgr import running_process_names
from syncfreeze.services import SERVICES
from syncfreeze.ui import (
    BG,
    BG_RAISED,
    BG_SUNKEN,
    BORDER,
    FONT,
    FONT_MONO,
    FROST,
    FROST_SOFT,
    GREEN,
    GREEN_SOFT,
    MUTED,
    RED,
    TEXT,
    CheckRow,
    DurationPicker,
    FrostButton,
    FrostShell,
    ProgressBar,
    Switch,
    _TkThread,
    body_text,
    present_window,
    section_label,
)
from syncfreeze.runtime import is_msix_packaged
from syncfreeze.updater import (
    UpdateError,
    apply_staged_update,
    can_self_update,
    open_info,
    release_label,
    stage_update,
    version_label,
)

log = logging.getLogger("syncfreeze.dialog")

_REPO_URL = "https://github.com/krypdoh/SyncFreeze"
_scroll_style_ready = False


def _notes_text(release):
    notes = release.get("notes") or ""
    if isinstance(notes, list):
        notes = "\n".join(str(item) for item in notes)
    notes = str(notes).strip()
    if len(notes) > 700:
        notes = notes[:700].rstrip() + "…"
    return notes


def _install_scroll_style(root):
    global _scroll_style_ready
    if _scroll_style_ready:
        return
    style = ttk.Style(root)
    try:
        style.theme_use("clam")
    except tk.TclError:
        pass
    style.configure(
        "Frost.Vertical.TScrollbar",
        gripcount=0,
        background=BORDER,
        darkcolor=BORDER,
        lightcolor=BORDER,
        troughcolor=BG,
        bordercolor=BG,
        arrowcolor=MUTED,
        relief="flat",
        width=8,
        arrowsize=10,
    )
    style.map("Frost.Vertical.TScrollbar", background=[("active", FROST)])
    _scroll_style_ready = True


def _clear(frame):
    for child in frame.winfo_children():
        child.destroy()


class StatusDialog:
    """Live per-service pause timers with temporary Pause/Resume checkboxes."""

    def __init__(self, app):
        self.app = app
        self._shell = None
        self._job = None
        self._service_rows = {}  # id -> row widgets/state
        self._service_ids = []
        self._check_vars = {}  # id -> BooleanVar (session-only)
        self._empty_label = None
        self._layout_key = None

    def show(self):
        _TkThread.get().call_soon(self._show)

    def _show(self):
        if self._shell is not None:
            try:
                if self._shell.window.winfo_exists():
                    present_window(self._shell.window)
                    return
            except tk.TclError:
                pass
            self._shell = None
        self._build()

    def _build(self):
        shell = FrostShell("SyncFreeze", self._on_close, width=520)
        self._shell = shell
        shell.set_heading("SyncFreeze", "File sync pause", version_label())
        content = shell.content

        status = tk.Frame(content, bg=BG)
        status.pack(fill=tk.X)
        self._pill = tk.Frame(status, bg=GREEN_SOFT)
        self._pill.pack(side=tk.LEFT)
        self._pill_label = tk.Label(
            self._pill, text="Running", bg=GREEN_SOFT, fg=GREEN,
            font=(FONT, 9, "bold"), padx=10, pady=3,
        )
        self._pill_label.pack()
        self._summary = tk.Label(
            status, text="", bg=BG, fg=MUTED, font=(FONT, 10),
            anchor="w", justify="left", wraplength=340,
        )
        self._summary.pack(side=tk.LEFT, padx=(12, 0), fill=tk.X, expand=True)

        tk.Frame(content, bg=BG, height=14).pack(fill=tk.X)
        section_label(content, "Services")
        hint = tk.Label(
            content,
            text="Check which services Pause and Resume should affect. Settings chooses the list.",
            bg=BG, fg=MUTED, font=(FONT, 8), anchor="w", justify="left", wraplength=460,
        )
        hint.pack(anchor="w", pady=(0, 8))
        self._services = tk.Frame(content, bg=BG)
        self._services.pack(fill=tk.X)

        self._pause_block = tk.Frame(content, bg=BG)
        self._pause_block.pack(fill=tk.X)
        tk.Frame(self._pause_block, bg=BG, height=12).pack(fill=tk.X)
        section_label(self._pause_block, "Pause checked for")
        self._picker = DurationPicker(self._pause_block, self._on_pause)
        self._picker.pack(fill=tk.X)

        actions = shell.actions
        FrostButton(actions, "Settings", self._on_settings, kind="ghost").pack(side=tk.LEFT)
        self._resume_btn = FrostButton(actions, "Resume", self._on_resume, kind="primary")
        self._resume_btn.pack(side=tk.RIGHT)
        self._close_btn = FrostButton(actions, "Close", self._on_close, kind="secondary")
        self._close_btn.pack(side=tk.RIGHT, padx=(0, 8))

        self._update_display()
        shell.relayout(center=True)

    def _checked_ids(self):
        return [sid for sid, var in self._check_vars.items() if var.get()]

    def _update_display(self):
        if self._shell is None:
            return
        try:
            if not self._shell.window.winfo_exists():
                self._shell = None
                return
            services = self.app._service_status()
            paused_count = sum(1 for row in services if row["timer_state"] == "paused")
            total = len(services)
            stopping = sum(
                1 for row in services
                if row["timer_state"] == "paused" and row["running"]
            )
            if total == 0:
                self._set_pill("Idle", FROST_SOFT, FROST)
                self._summary.configure(text="No services enabled in Settings.")
            elif stopping:
                self._set_pill("Stopping", FROST_SOFT, FROST)
                self._summary.configure(
                    text=f"Stopping {stopping} service{'s' if stopping != 1 else ''}…"
                )
            elif paused_count == 0:
                self._set_pill("Running", GREEN_SOFT, GREEN)
                self._summary.configure(text="All listed services can sync.")
            elif paused_count == total:
                self._set_pill("Paused", FROST_SOFT, FROST)
                self._summary.configure(text=f"All {total} services are paused.")
            else:
                self._set_pill("Partial", FROST_SOFT, FROST)
                self._summary.configure(text=f"{paused_count} of {total} services paused.")

            self._render_services(services)
            self._sync_action_buttons(services)
            self._job = self._shell.window.after(1000, self._update_display)
        except tk.TclError:
            self._shell = None

    def _set_pill(self, text, bg, fg):
        self._pill.configure(bg=bg)
        self._pill_label.configure(text=text, bg=bg, fg=fg)

    def _sync_action_buttons(self, services):
        by_id = {row["id"]: row for row in services}
        checked = [sid for sid in self._checked_ids() if sid in by_id]
        can_pause = bool(checked)
        can_resume = any(by_id[sid]["timer_state"] == "paused" for sid in checked)
        self._picker.set_enabled(can_pause)
        self._resume_btn.set_enabled(can_resume)

    def _render_services(self, services):
        ids = [row["id"] for row in services]
        if ids != self._service_ids:
            previous = {sid: var.get() for sid, var in self._check_vars.items()}
            _clear(self._services)
            self._service_rows = {}
            self._check_vars = {}
            self._service_ids = ids
            self._empty_label = None
            if not services:
                self._empty_label = tk.Label(
                    self._services,
                    text="No services selected. Choose them in Settings.",
                    bg=BG, fg=MUTED, font=(FONT, 10), anchor="w", justify="left", wraplength=460,
                )
                self._empty_label.pack(anchor="w")
            for row in services:
                sid = row["id"]
                var = tk.BooleanVar(value=previous.get(sid, True))
                self._check_vars[sid] = var
                var.trace_add("write", lambda *_a: self._on_check_change())
                self._service_rows[sid] = self._make_row(row, var)
            if self._shell is not None and self._shell._shown:
                self._shell.relayout()

        for row in services:
            widgets = self._service_rows.get(row["id"])
            if not widgets:
                continue
            running = row["running"]
            paused = row["timer_state"] == "paused"
            if paused and running:
                label, color = "Stopping…", FROST
            elif running:
                label, color = "Running", GREEN
            else:
                label, color = "Stopped", RED
            widgets["state"].configure(text=label, fg=color)
            widgets["dot"].delete("all")
            widgets["dot"].create_oval(2, 2, 10, 10, fill=color, outline=color)
            timer_text = _service_timer_text(row)
            widgets["timer"].configure(
                text=timer_text,
                fg=FROST if paused else MUTED,
            )
            widgets["draw_toggle"]()

    def _make_row(self, row, var):
        # Single horizontal row: [toggle] [dot] name ........ timer  state
        card = tk.Frame(
            self._services, bg=BG_RAISED, highlightthickness=1, highlightbackground=BORDER,
        )
        card.pack(fill=tk.X, pady=(0, 6))
        inner = tk.Frame(card, bg=BG_RAISED, height=36)
        inner.pack(fill=tk.X, padx=12, pady=0)
        inner.pack_propagate(False)

        def _toggle(_event=None):
            var.set(not var.get())

        toggle = tk.Canvas(
            inner, width=16, height=16, bg=BG_RAISED, highlightthickness=0, cursor="hand2",
        )
        toggle.place(x=0, y=10)

        def _draw_toggle():
            toggle.delete("all")
            if var.get():
                toggle.create_rectangle(0, 0, 15, 15, fill=FROST, outline=FROST)
            else:
                toggle.create_rectangle(0, 0, 15, 15, fill=BG_SUNKEN, outline=BORDER)

        toggle.bind("<Button-1>", _toggle)
        _draw_toggle()

        dot = tk.Canvas(inner, width=12, height=12, bg=BG_RAISED, highlightthickness=0)
        dot.place(x=28, y=12)

        name_lbl = tk.Label(
            inner, text=row["name"], bg=BG_RAISED, fg=TEXT, font=(FONT, 10, "bold"),
            anchor="w", cursor="hand2",
        )
        name_lbl.place(x=48, y=8)
        name_lbl.bind("<Button-1>", _toggle)

        state_lbl = tk.Label(inner, text="", bg=BG_RAISED, font=(FONT, 9, "bold"), anchor="e")
        state_lbl.place(relx=1.0, x=-4, y=8, anchor="ne")

        timer_lbl = tk.Label(
            inner, text="", bg=BG_RAISED, fg=MUTED, font=(FONT_MONO, 9), anchor="e",
        )
        timer_lbl.place(relx=1.0, x=-88, y=8, anchor="ne")

        for widget in (inner, card):
            widget.bind("<Button-1>", _toggle)

        return {
            "dot": dot,
            "state": state_lbl,
            "timer": timer_lbl,
            "draw_toggle": _draw_toggle,
            "var": var,
        }

    def _on_check_change(self):
        if self._shell is None:
            return
        try:
            for widgets in self._service_rows.values():
                widgets["draw_toggle"]()
            self._sync_action_buttons(self._timer_rows())
        except Exception:
            pass

    def _timer_rows(self):
        """Pause state for listed services without scanning processes."""
        states = self.app.timer_mgr.get_states(self._service_ids)
        return [
            {"id": sid, "timer_state": states[sid]["status"]}
            for sid in self._service_ids
        ]

    def _on_pause(self, minutes):
        ids = self._checked_ids()
        if not ids:
            return
        # Timer state updates immediately; process stop runs in the background.
        self.app.do_pause(
            minutes,
            ids,
            on_done=lambda: _TkThread.get().call_soon(self._kick),
        )
        self._kick()

    def _on_resume(self):
        ids = self._checked_ids()
        if not ids:
            return
        targets = self.app.timer_mgr.paused_ids(ids)
        if not targets:
            return
        self.app.do_resume(
            targets,
            on_done=lambda: _TkThread.get().call_soon(self._kick),
        )
        self._kick()

    def _kick(self):
        if self._job and self._shell is not None:
            try:
                self._shell.window.after_cancel(self._job)
            except tk.TclError:
                pass
            self._job = None
        self._update_display()

    def _on_settings(self):
        self.app.show_settings_dialog()

    def _on_close(self):
        if self._job and self._shell is not None:
            try:
                self._shell.window.after_cancel(self._job)
            except tk.TclError:
                pass
        self._job = None
        if self._shell is not None:
            self._shell.close()
            self._shell = None
        self._service_rows = {}
        self._service_ids = []
        self._check_vars = {}
        self._empty_label = None
        self._layout_key = None


class PauseDialog:
    """Compact duration picker opened from the tray menu."""

    def __init__(self, app):
        self.app = app
        self._shell = None

    def show(self):
        _TkThread.get().call_soon(self._show)

    def _show(self):
        if self._shell is not None:
            try:
                if self._shell.window.winfo_exists():
                    present_window(self._shell.window)
                    return
            except tk.TclError:
                pass
            self._shell = None
        shell = FrostShell("Pause SyncFreeze", self._on_close, width=460)
        self._shell = shell
        shell.set_heading("Pause", "How long should the selected services stay paused?")
        DurationPicker(shell.content, self._on_pick).pack(fill=tk.X)
        FrostButton(shell.actions, "Cancel", self._on_close, kind="secondary").pack(side=tk.RIGHT)
        shell.relayout(center=True)

    def _on_pick(self, minutes):
        self.app.do_pause(minutes)
        self._on_close()

    def _on_close(self):
        if self._shell is not None:
            self._shell.close()
            self._shell = None


class SettingsDialog:
    """Choose sync clients and preferences."""

    def __init__(self, app):
        self.app = app
        self._shell = None
        self._vars = {}

    def show(self):
        _TkThread.get().call_soon(self._show)

    def _show(self):
        if self._shell is not None:
            try:
                if self._shell.window.winfo_exists():
                    present_window(self._shell.window)
                    return
            except tk.TclError:
                pass
            self._shell = None
        self._build()

    def _build(self):
        shell = FrostShell("SyncFreeze Settings", self._on_close, width=520)
        self._shell = shell
        shell.set_heading("Settings", "Choose what SyncFreeze pauses, and how it behaves.")
        content = shell.content
        section_label(content, "Services")

        _install_scroll_style(shell.window)
        wrap = tk.Frame(content, bg=BG)
        wrap.pack(fill=tk.X)
        canvas = tk.Canvas(wrap, bg=BG, width=460, height=280, highlightthickness=0, bd=0)
        scroll = ttk.Scrollbar(wrap, orient="vertical", style="Frost.Vertical.TScrollbar")
        canvas.configure(yscrollcommand=scroll.set)
        scroll.configure(command=canvas.yview)
        scroll.pack(side=tk.RIGHT, fill=tk.Y)
        canvas.pack(side=tk.LEFT, fill=tk.BOTH, expand=True)
        inner = tk.Frame(canvas, bg=BG)
        window_id = canvas.create_window((0, 0), window=inner, anchor="nw")

        def _fit(event):
            canvas.itemconfigure(window_id, width=event.width)

        def _region(_event):
            canvas.configure(scrollregion=canvas.bbox("all"))

        canvas.bind("<Configure>", _fit)
        inner.bind("<Configure>", _region)

        def _wheel(event):
            canvas.yview_scroll(int(-event.delta / 120), "units")

        active = running_process_names()
        enabled = set(get_enabled_service_ids(self.app.config))
        self._vars = {}
        for svc in SERVICES:
            var = tk.BooleanVar(value=svc.id in enabled)
            self._vars[svc.id] = var
            running = any(name.lower() in active for name in svc.status_exes)
            row = CheckRow(
                inner,
                svc.name,
                svc.exe,
                var,
                badge="Running" if running else "",
            )
            row.pack(fill=tk.X, pady=(0, 6))

        def _bind_wheel(widget):
            widget.bind("<MouseWheel>", _wheel)
            for child in widget.winfo_children():
                _bind_wheel(child)

        _bind_wheel(canvas)
        _bind_wheel(inner)

        tk.Frame(content, bg=BG, height=14).pack(fill=tk.X)
        section_label(content, "Preferences")
        self._notify = tk.BooleanVar(value=bool(self.app.config.get("notifications_enabled", True)))
        self._startup = tk.BooleanVar(value=bool(self.app.config.get("check_updates_on_startup", True)))
        Switch(
            content,
            "Notifications",
            "Balloon tips when services pause and resume.",
            self._notify,
        ).pack(fill=tk.X, pady=(0, 10))
        Switch(
            content,
            "Check for updates on startup",
            "Look for a new release.json on GitHub when SyncFreeze starts.",
            self._startup,
        ).pack(fill=tk.X)

        FrostButton(shell.actions, "Save", self._on_save, kind="primary").pack(side=tk.RIGHT)
        FrostButton(shell.actions, "Cancel", self._on_close, kind="secondary").pack(side=tk.RIGHT, padx=(0, 8))
        shell.relayout(center=True)

    def _on_save(self):
        self.app.config["notifications_enabled"] = bool(self._notify.get())
        self.app.config["check_updates_on_startup"] = bool(self._startup.get())
        set_enabled_services(self.app.config, [sid for sid, var in self._vars.items() if var.get()])
        self._on_close()

    def _on_close(self):
        if self._shell is not None:
            self._shell.close()
            self._shell = None


class AboutDialog:
    def __init__(self, app=None):
        self.app = app
        self._shell = None

    def show(self):
        _TkThread.get().call_soon(self._show)

    def _show(self):
        if self._shell is not None:
            try:
                if self._shell.window.winfo_exists():
                    present_window(self._shell.window)
                    return
            except tk.TclError:
                pass
            self._shell = None
        shell = FrostShell("About SyncFreeze", self._on_close, width=440)
        self._shell = shell
        shell.set_heading("About", "File sync pause utility")
        content = shell.content
        tk.Label(
            content, text=version_label(), bg=BG, fg=FROST, font=(FONT, 18, "bold"), anchor="w",
        ).pack(anchor="w")
        body_text(
            content,
            "Temporarily pause file-sync services for a set amount of time. "
            "When the timer ends, SyncFreeze starts them again.",
            pady=(8, 10),
        )
        body_text(content, "© 2026  ·  AGPL-3.0", size=9)
        link = tk.Label(
            content, text="github.com/krypdoh/SyncFreeze", bg=BG, fg=FROST,
            font=(FONT, 9), cursor="hand2", anchor="w",
        )
        link.pack(anchor="w", pady=(6, 0))
        link.bind("<Button-1>", lambda _e: webbrowser.open(_REPO_URL))

        if self.app is not None:
            FrostButton(
                shell.actions, "Check for updates", self._on_updates, kind="primary",
            ).pack(side=tk.RIGHT)
        FrostButton(shell.actions, "Close", self._on_close, kind="secondary").pack(side=tk.RIGHT, padx=(0, 8))
        shell.relayout(center=True)

    def _on_updates(self):
        self.app.check_for_updates(manual=True)

    def _on_close(self):
        if self._shell is not None:
            self._shell.close()
            self._shell = None


def show_about(app=None):
    """Show the About dialog (thread-safe)."""
    AboutDialog(app).show()


class UpdateDialog:
    """Check GitHub for release.json and offer to install a newer build."""

    def __init__(self, app):
        self.app = app
        self._shell = None
        self._host = None
        self._buttons = None
        self._startup = None
        self._release = None
        self._kind = None
        self._bar = None
        self._progress_label = None
        self._cancel = False
        self._busy = False

    def show_checking(self):
        _TkThread.get().call_soon(lambda: self._render("checking"))

    def show_available(self, release):
        _TkThread.get().call_soon(lambda: self._render("available", release=release))

    def show_current(self, release):
        _TkThread.get().call_soon(lambda: self._render("current", release=release))

    def show_ahead(self, release):
        _TkThread.get().call_soon(lambda: self._render("ahead", release=release))

    def show_error(self, message, offer_page=False):
        _TkThread.get().call_soon(
            lambda: self._render("error", message=message, offer_page=offer_page)
        )

    def _ensure(self):
        alive = False
        if self._shell is not None:
            try:
                alive = bool(self._shell.window.winfo_exists())
            except tk.TclError:
                alive = False
        if alive:
            return
        shell = FrostShell("SyncFreeze Updates", self._on_close, width=480)
        self._shell = shell
        shell.set_heading("Updates", "Published releases from the SyncFreeze repository")
        self._host = tk.Frame(shell.content, bg=BG)
        self._host.pack(fill=tk.X)
        self._startup = tk.BooleanVar(
            value=bool(self.app.config.get("check_updates_on_startup", True))
        )
        tk.Frame(shell.content, bg=BG, height=14).pack(fill=tk.X)
        Switch(
            shell.content,
            "Check for updates on startup",
            "Look for a new release.json on GitHub when SyncFreeze starts.",
            self._startup,
            command=self._save_startup,
        ).pack(fill=tk.X)
        self._buttons = tk.Frame(shell.actions, bg=BG)
        self._buttons.pack(side=tk.RIGHT)

    def _save_startup(self):
        self.app.config["check_updates_on_startup"] = bool(self._startup.get())
        save_config(self.app.config)

    def _render(self, kind, release=None, message="", offer_page=False, label="", frac=None):
        try:
            self._ensure()
        except tk.TclError:
            return
        if self._shell is None:
            return
        if (
            kind == "downloading"
            and self._kind == "downloading"
            and self._progress_label is not None
        ):
            try:
                self._progress_label.configure(text=label or "Downloading update…")
                if self._bar is not None and frac is not None:
                    self._shell.window.update_idletasks()
                    self._bar.set(frac)
            except tk.TclError:
                pass
            return

        self._kind = kind
        self._bar = None
        self._progress_label = None
        if release is not None:
            self._release = release
        try:
            self._startup.set(bool(self.app.config.get("check_updates_on_startup", True)))
            _clear(self._host)
            _clear(self._buttons)
        except tk.TclError:
            self._shell = None
            return

        local = version_label()
        remote = release_label(self._release) if self._release else ""

        if kind == "checking":
            self._heading("Checking for updates")
            body_text(self._host, "Looking at release.json on GitHub…", pady=(6, 0))
            self._button("Close", self._on_close, "secondary")
        elif kind == "current":
            self._heading("You're up to date")
            body_text(
                self._host,
                f"SyncFreeze {local} is the newest published release.",
                color=TEXT, pady=(6, 0),
            )
            self._button("Close", self._on_close, "secondary")
        elif kind == "ahead":
            self._heading("This build is newer")
            body_text(
                self._host,
                f"You're running {local}. The published release is {remote}.",
                color=TEXT, pady=(6, 0),
            )
            self._button("Close", self._on_close, "secondary")
        elif kind == "available":
            self._heading("Update available")
            body_text(
                self._host,
                f"{remote} is ready. You're running {local}.",
                color=TEXT, pady=(6, 0),
            )
            notes = _notes_text(self._release or {})
            if notes:
                box = tk.Frame(
                    self._host, bg=BG_RAISED, highlightthickness=1, highlightbackground=BORDER,
                )
                box.pack(fill=tk.X, pady=(12, 0))
                tk.Label(
                    box, text=notes, bg=BG_RAISED, fg=TEXT, font=(FONT, 9),
                    justify="left", anchor="w", wraplength=400, padx=12, pady=10,
                ).pack(anchor="w")
            if is_msix_packaged():
                body_text(
                    self._host,
                    "This copy was installed as an MSIX package, so Windows "
                    "installs updates for it.",
                    pady=(10, 0),
                )
                self._button("View release", self._on_view, "primary")
            elif can_self_update() and (self._release or {}).get("download_url"):
                self._button("Install update", self._on_install, "primary")
            else:
                self._button("View release", self._on_view, "primary")
            self._button("Not now", self._on_close, "secondary")
        elif kind == "downloading":
            self._heading("Installing update")
            self._progress_label = body_text(self._host, label or "Downloading update…", color=TEXT, pady=(6, 0))
            if frac is not None:
                self._bar = ProgressBar(self._host)
                self._bar.pack(fill=tk.X, pady=(12, 0))
            self._button("Cancel", self._on_cancel_download, "secondary")
        elif kind == "canceled":
            self._heading("Download canceled")
            body_text(self._host, "No files were changed.", pady=(6, 0))
            self._button("Close", self._on_close, "secondary")
        else:
            self._heading("Couldn't check for updates")
            body_text(self._host, message or "Try again in a moment.", color=TEXT, pady=(6, 0))
            self._button("Try again", self._on_retry, "primary")
            if offer_page and self._release:
                self._button("View release", self._on_view, "secondary")
            self._button("Close", self._on_close, "secondary")

        try:
            self._shell.relayout(center=not self._shell._shown)
            if self._bar is not None and frac is not None:
                self._shell.window.update_idletasks()
                self._bar.set(frac)
        except tk.TclError:
            self._shell = None

    def _heading(self, text):
        tk.Label(self._host, text=text, bg=BG, fg=TEXT, font=(FONT, 14, "bold"), anchor="w").pack(anchor="w")

    def _button(self, text, command, kind):
        # Pack right-to-left so the first button sits on the outer edge.
        FrostButton(self._buttons, text, command, kind=kind).pack(side=tk.RIGHT, padx=(8, 0))

    def _on_retry(self):
        self.app.check_for_updates(manual=True)

    def _on_view(self):
        if not self._release:
            return
        try:
            open_info(self._release)
        except UpdateError as exc:
            self._render("error", message=str(exc))

    def _on_install(self):
        if self._busy or not self._release:
            return
        self._cancel = False
        self._busy = True
        release = self._release
        self._render("downloading", label="Downloading update…", frac=0)
        threading.Thread(target=self._install, args=(release,), daemon=True).start()

    def _install(self, release):
        def progress(frac, label):
            if self._cancel:
                raise UpdateError("canceled")
            _TkThread.get().call_soon(lambda: self._paint_progress(label, frac))

        try:
            payload = stage_update(release, progress)
            if self._cancel:
                return
            _TkThread.get().call_soon(
                lambda: self._paint_progress("Restarting to finish the update…", 1)
            )
            apply_staged_update(payload)
            self.app.shutdown()
        except UpdateError as exc:
            if str(exc) == "canceled" or self._cancel:
                _TkThread.get().call_soon(lambda: self._render("canceled"))
            else:
                log.warning("Update install failed: %s", exc)
                _TkThread.get().call_soon(
                    lambda: self._render("error", message=str(exc), offer_page=True)
                )
        except Exception:
            log.exception("Update install failed")
            _TkThread.get().call_soon(
                lambda: self._render(
                    "error",
                    message="The update couldn't be downloaded.",
                    offer_page=True,
                )
            )
        finally:
            self._busy = False

    def _paint_progress(self, label, frac):
        if self._shell is None or self._cancel:
            return
        self._render("downloading", label=label, frac=frac)

    def _on_cancel_download(self):
        self._cancel = True
        self._render("canceled")

    def _on_close(self):
        self._cancel = True
        if self._shell is not None:
            self._shell.close()
            self._shell = None
        self._kind = None
        self._bar = None
        self._progress_label = None


def _clock(seconds):
    seconds = max(0, int(seconds))
    hours, rem = divmod(seconds, 3600)
    minutes, secs = divmod(rem, 60)
    if hours:
        return f"{hours}:{minutes:02d}:{secs:02d}"
    return f"{minutes:02d}:{secs:02d}"


def _service_timer_text(row):
    """Per-row timer label for a service status dict (blank when not paused)."""
    if row.get("timer_state") != "paused":
        return ""
    if row.get("indefinite"):
        return "Until resume"
    if row.get("remaining") is not None:
        return _clock(row["remaining"])
    return "Paused"
