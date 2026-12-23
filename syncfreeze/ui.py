"""Shared window chrome for SyncFreeze dialogs.

Colors follow the site: a dark navy field with a frost-blue accent.
"""
import sys
import threading
import tkinter as tk

from syncfreeze.timer_mgr import validate_minutes

BG = "#0E141C"
BG_HEADER = "#121A24"
BG_RAISED = "#17222F"
BG_SUNKEN = "#0A1016"
BG_HOVER = "#1E2C3C"
BORDER = "#2A3A4A"
TEXT = "#E8F2FA"
MUTED = "#8EA3B5"
FROST = "#4FB0E6"
FROST_DARK = "#2E86C1"
FROST_SOFT = "#163044"
GREEN = "#3DDC97"
GREEN_SOFT = "#143528"
RED = "#F0A8A0"
WHITE = "#FFFFFF"

FONT = "Segoe UI"
FONT_MONO = "Consolas"


def enable_dpi():
    """Make Tk draw sharply. Must run before the first window is created."""
    if sys.platform != "win32":
        return
    try:
        ctypes_windll().shcore.SetProcessDpiAwareness(2)
    except Exception:
        try:
            ctypes_windll().user32.SetProcessDPIAware()
        except Exception:
            pass


def ctypes_windll():
    import ctypes
    return ctypes.windll


def apply_dark_titlebar(window):
    """Ask Windows 10/11 to paint this window's title bar dark."""
    if sys.platform != "win32":
        return
    try:
        import ctypes
        window.update_idletasks()
        hwnd = ctypes.windll.user32.GetAncestor(window.winfo_id(), 2)
        if not hwnd:
            hwnd = ctypes.windll.user32.GetParent(window.winfo_id()) or window.winfo_id()
        value = ctypes.c_int(1)
        for attr in (20, 19):
            ctypes.windll.dwmapi.DwmSetWindowAttribute(
                hwnd, attr, ctypes.byref(value), ctypes.sizeof(value)
            )
    except Exception:
        pass


def present_window(window):
    """Bring a dialog forward, then let it behave like a normal window."""
    window.lift()
    window.focus_force()
    window.attributes("-topmost", True)
    window.after(250, lambda: _drop_topmost(window))


def _drop_topmost(window):
    try:
        window.attributes("-topmost", False)
        window.lift()
    except tk.TclError:
        pass


def load_logo(master, size=28):
    """Load the app icon as a Tk photo, or None if it can't be read."""
    try:
        from PIL import Image, ImageTk
        from syncfreeze.icon import icon_file_path
        image = Image.open(icon_file_path()).convert("RGBA")
        image = image.resize((size, size), Image.LANCZOS)
        return ImageTk.PhotoImage(image, master=master)
    except Exception:
        return None


class _TkThread:
    """Singleton that owns a persistent hidden Tk root in a dedicated thread.

    All Tkinter widgets must be created on this thread. Use call_soon() to
    dispatch callables to it from any other thread.
    """

    _instance = None
    _lock = threading.Lock()

    @classmethod
    def get(cls):
        with cls._lock:
            if cls._instance is None:
                cls._instance = cls()
        return cls._instance

    def __init__(self):
        self._ready = threading.Event()
        self._root = None
        thread = threading.Thread(target=self._run, daemon=True, name="TkThread")
        thread.start()
        self._ready.wait()

    def _run(self):
        enable_dpi()
        self._root = tk.Tk()
        self._root.withdraw()
        self._ready.set()
        self._root.mainloop()

    def call_soon(self, fn):
        """Schedule fn() to run on the Tk thread (thread-safe)."""
        self._root.after(0, fn)

    @property
    def root(self):
        return self._root


def apply_window_icon(window):
    try:
        from syncfreeze.icon import icon_file_path
        window.iconbitmap(icon_file_path())
    except Exception:
        pass


class FrostButton(tk.Frame):
    """Flat button whose colors Tk on Windows will actually honor."""

    _KINDS = {
        "primary": (FROST_DARK, WHITE, "#3A9AD4", "#1A2836", "#5C7080"),
        "secondary": (BG_RAISED, TEXT, BG_HOVER, "#141C26", "#5C7080"),
        "ghost": (BG, TEXT, BG_HOVER, BG, "#5C7080"),
        "chip": (BG_RAISED, TEXT, "#243648", "#141C26", "#5C7080"),
    }

    def __init__(self, parent, text, command, kind="secondary", compact=False):
        parent_bg = parent.cget("bg")
        super().__init__(parent, bg=parent_bg)
        bg, fg, hover, disabled_bg, disabled_fg = self._KINDS[kind]
        self._command = command
        self._enabled = True
        self._inside = False
        self._bg = bg
        self._fg = fg
        self._hover = hover
        self._disabled_bg = disabled_bg
        self._disabled_fg = disabled_fg
        border = FROST_DARK if kind == "primary" else BORDER
        padx = 12 if compact else 16
        pady = 6 if compact else 8
        self.label = tk.Label(
            self,
            text=text,
            bg=bg,
            fg=fg,
            font=(FONT, 10, "bold"),
            padx=padx,
            pady=pady,
            cursor="hand2",
            anchor="center",
            highlightthickness=1,
            highlightbackground=border,
            highlightcolor=FROST,
            takefocus=1,
        )
        self.label.pack(fill=tk.X)
        self.label.bind("<Enter>", self._enter)
        self.label.bind("<Leave>", self._leave)
        self.label.bind("<ButtonRelease-1>", self._click)
        self.label.bind("<Return>", self._key)
        self.label.bind("<space>", self._key)

    def _colors(self, bg, fg, border=None):
        self.label.configure(bg=bg, fg=fg, cursor="hand2" if self._enabled else "arrow")
        if border is not None:
            self.label.configure(highlightbackground=border)

    def _enter(self, _event=None):
        self._inside = True
        if self._enabled:
            self._colors(self._hover, self._fg, FROST if self._bg != FROST_DARK else self._hover)

    def _leave(self, _event=None):
        self._inside = False
        if self._enabled:
            border = FROST_DARK if self._bg == FROST_DARK else BORDER
            self._colors(self._bg, self._fg, border)

    def _click(self, event=None):
        if not (self._enabled and self._command):
            return
        if event is not None:
            width = self.label.winfo_width()
            height = self.label.winfo_height()
            if not (0 <= event.x < width and 0 <= event.y < height):
                return
        self._command()

    def _key(self, _event=None):
        if self._enabled and self._command:
            self._command()
        return "break"

    def set_enabled(self, enabled):
        enabled = bool(enabled)
        if enabled == self._enabled:
            return
        self._enabled = enabled
        if not enabled:
            self._colors(self._disabled_bg, self._disabled_fg, "#1A2836")
        elif self._inside:
            self._colors(self._hover, self._fg, FROST if self._bg != FROST_DARK else self._hover)
        else:
            border = FROST_DARK if self._bg == FROST_DARK else BORDER
            self._colors(self._bg, self._fg, border)


class Switch(tk.Frame):
    """A settings row with a title, subtitle, and on/off switch."""

    def __init__(self, parent, title, subtitle, variable, command=None):
        super().__init__(parent, bg=BG)
        self.variable = variable
        self._command = command
        text = tk.Frame(self, bg=BG)
        text.pack(side=tk.LEFT, fill=tk.X, expand=True)
        tk.Label(text, text=title, bg=BG, fg=TEXT, font=(FONT, 10, "bold"), anchor="w").pack(anchor="w")
        if subtitle:
            tk.Label(
                text, text=subtitle, bg=BG, fg=MUTED, font=(FONT, 9), anchor="w", justify="left", wraplength=320,
            ).pack(anchor="w", pady=(1, 0))
        self.canvas = tk.Canvas(self, width=44, height=24, bg=BG, highlightthickness=0, cursor="hand2")
        self.canvas.pack(side=tk.RIGHT, padx=(12, 0))
        self.canvas.bind("<Button-1>", lambda _e: self._toggle())
        self.bind("<Button-1>", lambda _e: self._toggle())
        text.bind("<Button-1>", lambda _e: self._toggle())
        for child in text.winfo_children():
            child.bind("<Button-1>", lambda _e: self._toggle())
        variable.trace_add("write", lambda *_a: self._draw())
        self._draw()

    def _toggle(self):
        self.variable.set(not self.variable.get())
        if self._command:
            self._command()

    def _draw(self):
        canvas = self.canvas
        canvas.delete("all")
        on = bool(self.variable.get())
        track = FROST_DARK if on else "#24303D"
        canvas.create_oval(1, 1, 23, 23, fill=track, outline=track)
        canvas.create_oval(21, 1, 43, 23, fill=track, outline=track)
        canvas.create_rectangle(12, 1, 32, 23, fill=track, outline=track)
        knob_x = 22 if on else 2
        canvas.create_oval(knob_x, 2, knob_x + 20, 22, fill=WHITE, outline=WHITE)


class CheckRow(tk.Frame):
    """A service row: checkbox, name, executable, optional running badge."""

    def __init__(self, parent, title, subtitle, variable, badge=""):
        super().__init__(parent, bg=BG_RAISED, highlightthickness=1, highlightbackground=BORDER)
        self.variable = variable
        inner = tk.Frame(self, bg=BG_RAISED)
        inner.pack(fill=tk.X, padx=12, pady=8)
        self.box = tk.Canvas(inner, width=18, height=18, bg=BG_RAISED, highlightthickness=0, cursor="hand2")
        self.box.pack(side=tk.LEFT, padx=(0, 10))
        text = tk.Frame(inner, bg=BG_RAISED)
        text.pack(side=tk.LEFT, fill=tk.X, expand=True)
        tk.Label(text, text=title, bg=BG_RAISED, fg=TEXT, font=(FONT, 10, "bold"), anchor="w").pack(anchor="w")
        tk.Label(text, text=subtitle, bg=BG_RAISED, fg=MUTED, font=(FONT, 8), anchor="w").pack(anchor="w")
        self._badge = None
        if badge:
            self._badge = tk.Label(
                inner, text=badge, bg=BG_RAISED, fg=GREEN, font=(FONT, 8, "bold"),
            )
            self._badge.pack(side=tk.RIGHT, padx=(8, 0))
        for widget in (self, inner, self.box, text):
            widget.bind("<Button-1>", lambda _e: self._toggle())
        for child in text.winfo_children():
            child.bind("<Button-1>", lambda _e: self._toggle())
        if self._badge is not None:
            self._badge.bind("<Button-1>", lambda _e: self._toggle())
        self.configure(cursor="hand2")
        variable.trace_add("write", lambda *_a: self._draw())
        self._draw()

    def _toggle(self):
        self.variable.set(not self.variable.get())

    def _draw(self):
        canvas = self.box
        canvas.delete("all")
        if self.variable.get():
            canvas.create_rectangle(1, 1, 17, 17, fill=FROST_DARK, outline=FROST)
            canvas.create_line(4, 9, 7, 13, 14, 4, fill=WHITE, width=2, capstyle=tk.ROUND, joinstyle=tk.ROUND)
        else:
            canvas.create_rectangle(1, 1, 17, 17, fill=BG_SUNKEN, outline=BORDER)


class DurationPicker(tk.Frame):
    """Preset durations plus a minutes field. Calls ``on_pick(minutes)``."""

    PRESETS = (
        (1, "1 min"),
        (5, "5 min"),
        (10, "10 min"),
        (30, "30 min"),
        (60, "1 hour"),
        (0, "No limit"),
    )

    def __init__(self, parent, on_pick):
        super().__init__(parent, bg=BG)
        self._on_pick = on_pick
        self._chips = []
        grid = tk.Frame(self, bg=BG)
        grid.pack(fill=tk.X)
        for column in range(3):
            grid.columnconfigure(column, weight=1, uniform="chip")
        for index, (minutes, label) in enumerate(self.PRESETS):
            chip = FrostButton(
                grid, label, lambda m=minutes: self._pick(m), kind="chip", compact=True,
            )
            chip.grid(row=index // 3, column=index % 3, padx=4, pady=4, sticky="ew")
            self._chips.append(chip)

        custom = tk.Frame(self, bg=BG)
        custom.pack(fill=tk.X, pady=(10, 0))
        tk.Label(custom, text="Minutes", bg=BG, fg=MUTED, font=(FONT, 9)).pack(side=tk.LEFT)
        self.entry = tk.Entry(
            custom,
            width=8,
            bg=BG_SUNKEN,
            fg=TEXT,
            insertbackground=FROST,
            relief="flat",
            highlightthickness=1,
            highlightbackground=BORDER,
            highlightcolor=FROST,
            font=(FONT, 11),
        )
        self.entry.pack(side=tk.LEFT, padx=8, ipady=4)
        self.entry.bind("<Return>", lambda _e: self._custom())
        self._go = FrostButton(custom, "Pause", self._custom, kind="primary", compact=True)
        self._go.pack(side=tk.LEFT)
        self.error = tk.Label(self, text="", bg=BG, fg=RED, font=(FONT, 9), anchor="w")
        self.error.pack(anchor="w", pady=(6, 0))
        tk.Label(
            self,
            text="Enter 0 to pause until you resume. 0.5 is 30 seconds.",
            bg=BG,
            fg=MUTED,
            font=(FONT, 8),
            anchor="w",
        ).pack(anchor="w")

    def _pick(self, minutes):
        if self._chips and self._chips[0]._enabled:
            self.error.configure(text="")
            self._on_pick(minutes)

    def _custom(self):
        if not self._go._enabled:
            return
        raw = self.entry.get().strip()
        if not raw:
            self.error.configure(text="Enter the number of minutes.")
            return
        try:
            minutes = float(raw)
        except ValueError:
            self.error.configure(text="Enter a number of minutes.")
            return
        if minutes < 0:
            self.error.configure(text="Minutes can't be negative.")
            return
        problem = validate_minutes(minutes)
        if problem:
            self.error.configure(text=problem)
            return
        self.error.configure(text="")
        self._on_pick(minutes)

    def set_enabled(self, enabled):
        enabled = bool(enabled)
        if getattr(self, "_enabled_state", None) == enabled:
            return
        self._enabled_state = enabled
        for chip in self._chips:
            chip.set_enabled(enabled)
        self._go.set_enabled(enabled)
        state = tk.NORMAL if enabled else tk.DISABLED
        self.entry.configure(
            state=state,
            disabledbackground=BG_SUNKEN,
            disabledforeground=MUTED,
        )


class ProgressBar(tk.Canvas):
    def __init__(self, parent, height=8):
        super().__init__(parent, height=height, bg=BG_SUNKEN, highlightthickness=0)
        self._height = height
        self._bar = self.create_rectangle(0, 0, 0, height, fill=FROST, outline=FROST)
        self.set(0)

    def set(self, fraction):
        width = max(self.winfo_width(), 1)
        if width < 20:
            width = 400
        span = max(0.0, min(1.0, fraction or 0)) * width
        self.coords(self._bar, 0, 0, span, self._height)


class FrostShell:
    """A dark dialog with an accent bar, header, body, and footer."""

    def __init__(self, title, on_close, width=480):
        root = _TkThread.get().root
        self.width = width
        self._on_close = on_close
        self._shown = False
        self.window = tk.Toplevel(root)
        self.window.title(title)
        self.window.configure(bg=BG)
        self.window.resizable(False, False)
        self.window.withdraw()
        apply_window_icon(self.window)
        self.window.protocol("WM_DELETE_WINDOW", on_close)
        self.window.bind("<Escape>", lambda _e: on_close())

        self._spacer = tk.Frame(self.window, width=width, height=1, bg=BG)
        self._spacer.pack(fill=tk.X)
        self._accent = tk.Frame(self.window, bg=FROST, height=3)
        self._accent.pack(fill=tk.X)
        self.header = tk.Frame(self.window, bg=BG_HEADER)
        self.header.pack(fill=tk.X)
        self._header_inner = tk.Frame(self.header, bg=BG_HEADER)
        self._header_inner.pack(fill=tk.X, padx=22, pady=16)
        self.body = tk.Frame(self.window, bg=BG)
        self.body.pack(fill=tk.X)
        self._body_inner = tk.Frame(self.body, bg=BG)
        self._body_inner.pack(fill=tk.X, padx=22, pady=16)
        self._sep = tk.Frame(self.window, bg=BORDER, height=1)
        self._sep.pack(fill=tk.X)
        self.footer = tk.Frame(self.window, bg=BG)
        self.footer.pack(fill=tk.X)
        self._footer_inner = tk.Frame(self.footer, bg=BG)
        self._footer_inner.pack(fill=tk.X, padx=22, pady=14)

        self._logo = load_logo(self.window, 28)

    @property
    def content(self):
        return self._body_inner

    @property
    def actions(self):
        return self._footer_inner

    def set_heading(self, title, subtitle="", meta=""):
        for child in self._header_inner.winfo_children():
            child.destroy()
        row = tk.Frame(self._header_inner, bg=BG_HEADER)
        row.pack(fill=tk.X)
        if self._logo is not None:
            tk.Label(row, image=self._logo, bg=BG_HEADER).pack(side=tk.LEFT, padx=(0, 12))
        words = tk.Frame(row, bg=BG_HEADER)
        words.pack(side=tk.LEFT, fill=tk.BOTH, expand=True)
        tk.Label(
            words, text=title, bg=BG_HEADER, fg=TEXT, font=(FONT, 15, "bold"), anchor="w",
        ).pack(anchor="w")
        if subtitle:
            tk.Label(
                words,
                text=subtitle,
                bg=BG_HEADER,
                fg=MUTED,
                font=(FONT, 9),
                anchor="w",
                justify="left",
                wraplength=max(180, self.width - (150 if meta else 90)),
            ).pack(anchor="w", pady=(2, 0))
        if meta:
            tk.Label(
                row, text=meta, bg=BG_HEADER, fg=FROST, font=(FONT, 9, "bold"), anchor="e",
            ).pack(side=tk.RIGHT, anchor="ne", padx=(12, 0))

    def relayout(self, center=False):
        self.window.update_idletasks()
        width = self.width
        stacked = sum(child.winfo_reqheight() for child in self.window.winfo_children())
        height = max(self.window.winfo_reqheight(), stacked)
        if self._shown and not center:
            x, y = self.window.winfo_x(), self.window.winfo_y()
        else:
            x = max(0, (self.window.winfo_screenwidth() - width) // 2)
            y = max(0, (self.window.winfo_screenheight() - height) // 2)
        self.window.geometry(f"{width}x{height}+{x}+{y}")
        apply_dark_titlebar(self.window)
        if not self._shown:
            self._shown = True
            self.window.deiconify()
            present_window(self.window)

    def close(self):
        try:
            self.window.destroy()
        except tk.TclError:
            pass


def section_label(parent, text):
    label = tk.Label(parent, text=text, bg=BG, fg=FROST, font=(FONT, 10, "bold"), anchor="w")
    label.pack(anchor="w", pady=(0, 8))
    return label


def body_text(parent, text, color=MUTED, size=10, pady=(0, 0)):
    label = tk.Label(
        parent,
        text=text,
        bg=BG,
        fg=color,
        font=(FONT, size),
        anchor="w",
        justify="left",
        wraplength=430,
    )
    label.pack(anchor="w", fill=tk.X, pady=pady)
    return label
