"""Optional Linux desktop front end. GTK stays on the main thread."""
import os
import queue
import re
import threading
from pathlib import Path

import gi

gi.require_version("Gdk", "3.0")
gi.require_version("Gtk", "3.0")
gi.require_version("Vte", "2.91")
from gi.repository import Gdk, GLib, Gtk, Pango, Vte


NAV = [
    ("home", "Applications", "view-grid-symbolic"),
    ("Grafana", "Grafana", "web-browser-symbolic"),
    ("jumphost", "Jump hosts", "utilities-terminal-symbolic"),
    ("jumphost DB", "Database hosts", "drive-harddisk-symbolic"),
    ("jumphost status", "VM status", "computer-symbolic"),
    ("jumphost jit", "JIT access", "changes-prevent-symbolic"),
    ("az login", "Sign in", "avatar-default-symbolic"),
    ("az account list", "Subscriptions", "view-list-symbolic"),
]
LABELS = {key: title for key, title, _ in NAV}
ICONS = {
    "Health dashboard": "utilities-system-monitor-symbolic", "Pods": "view-grid-symbolic",
    "Deployments": "system-software-install-symbolic", "Networking": "network-wired-symbolic",
    "Configuration": "preferences-system-symbolic", "Storage": "drive-harddisk-symbolic",
    "Jobs & CronJobs": "alarm-symbolic", "Events": "dialog-information-symbolic",
    "resource usage": "utilities-system-monitor-symbolic", "Compare environments": "view-dual-symbolic",
    "kubernetes": "network-workgroup-symbolic", "databases": "drive-harddisk-symbolic",
    "GUI": "web-browser-symbolic",
    "shared GUI": "web-browser-symbolic",
    "Confluence": "system-search-symbolic",
}
REFRESH = object()


class Navigate(Exception):
    """Unwind nested menus when a sidebar destination is selected."""


def style(widget, classes):
    for name in classes.split():
        widget.get_style_context().add_class(name)
    return widget


def box(vertical=False, spacing=10, css=""):
    direction = Gtk.Orientation.VERTICAL if vertical else Gtk.Orientation.HORIZONTAL
    return style(Gtk.Box(orientation=direction, spacing=spacing), css)


def add(parent, widget, expand=False):
    parent.pack_start(widget, expand, True, 0)
    return widget


def label(text, css="", wrap=False):
    item = style(Gtk.Label(label=text, xalign=0), css)
    if wrap:
        item.set_line_wrap(True)
        item.set_line_wrap_mode(Pango.WrapMode.WORD_CHAR)
        item.set_max_width_chars(55)
    else:
        item.set_ellipsize(Pango.EllipsizeMode.END)
        item.set_tooltip_text(text)
    return item


def icon(name, css=""):
    return style(Gtk.Image.new_from_icon_name(name, Gtk.IconSize.LARGE_TOOLBAR), css)


def button(text, callback, css="", symbol=None):
    item = style(Gtk.Button(), css)
    content = box()
    if symbol:
        add(content, icon(symbol))
    add(content, Gtk.Label(label=text, xalign=0), True)
    item.add(content)
    item.connect("clicked", lambda *_: callback())
    return item


def scroll(parent, widget):
    area = add(parent, Gtk.ScrolledWindow(), True)
    area.set_policy(Gtk.PolicyType.NEVER, Gtk.PolicyType.AUTOMATIC)
    area.add(widget)
    return area


def clear(parent):
    for widget in parent.get_children():
        widget.destroy()


def run(core):
    if not Gtk.init_check()[0]:
        raise SystemExit("Cannot open a graphical display. Run in a desktop session or omit -gui.")
    provider = Gtk.CssProvider()
    provider.load_from_path(str(Path(__file__).with_suffix(".css")))
    Gtk.StyleContext.add_provider_for_screen(Gdk.Screen.get_default(), provider,
                                             Gtk.STYLE_PROVIDER_PRIORITY_APPLICATION)

    class Port(Desktop, core.DesktopPort):
        pass

    ui = Port(core)
    threading.Thread(target=ui.controller, daemon=True).start()
    Gtk.main()


class Desktop:
    def __init__(self, core):
        self.core = core
        self.environments = {}
        self.pending = None
        self.destination = "home"
        self.reply = self.back = self.timer = self.session = None
        self.win = Gtk.Window(title="ideTUI")
        self.win.set_default_size(1100, 710)
        self.win.set_size_request(780, 520)
        self.win.connect("delete-event", self.close)
        self.win.connect("destroy", lambda *_: Gtk.main_quit() if Gtk.main_level() else None)
        self.win.connect("key-press-event", self.keypress)
        shell = box(spacing=0)
        self.win.add(shell)
        self.rail = add(shell, box(True, 5, "rail"))
        self.rail.set_size_request(198, -1)
        logo = add(self.rail, box())
        add(logo, label(">_", "brandmark"))
        add(logo, label("ideTUI", "brand"), True)
        self.links = {}
        for key, text, glyph in NAV:
            if key in ("home", "jumphost", "az login"):
                add(self.rail, label({"home": "WORKSPACE", "jumphost": "ACCESS",
                                      "az login": "AZURE"}[key], "railcaption"))
            self.links[key] = add(self.rail, button(text, lambda k=key: self.navigate(k), "nav", glyph))
        add(self.rail, box(), True)
        add(self.rail, label("Linux   /   Desktop", "railnote"))
        right = add(shell, box(True, 0), True)
        self.top = add(right, box(css="top"))
        self.body = add(right, box(True, 15, "body"), True)
        self.win.show_all()

    def controller(self):
        while True:
            try:
                self.core.main(self)
                GLib.idle_add(self.win.destroy)
                return
            except Navigate as nav:
                self.destination = nav.args[0]
                self.pending = None if self.destination == "home" else self.destination
            except Exception as exc:
                try:
                    self.request(self.error, str(exc))
                except Navigate:
                    pass
                self.destination = "home"
                self.pending = None

    def request(self, render, *args):
        # The controller blocks here. Only the GTK main thread touches widgets.
        answers = queue.Queue(maxsize=1)

        def present():
            self.reply = answers
            self.rail.set_sensitive(True)
            try:
                render(*args)
            except Exception as exc:
                self.error(str(exc))
            self.win.show_all()
            return False

        GLib.idle_add(present)
        answer = answers.get()
        if isinstance(answer, Navigate):
            raise answer
        return answer

    def finish(self, value=None):
        if self.reply is None:
            return
        if self.timer:
            GLib.source_remove(self.timer)
            self.timer = None
        answers, self.reply = self.reply, None
        self.back = None
        self.rail.set_sensitive(False)
        if value is REFRESH:
            self.body.set_sensitive(False)
            self.top.set_sensitive(False)
        else:
            self.busy("Working…")
        answers.put(value)

    def navigate(self, key):
        self.finish(Navigate(key))

    def close(self, *_):
        if self.session or not self.reply:
            if not self.confirm("Close ideTUI?", "A session or operation is active. Closing the window may interrupt it.", "Close window"):
                return True
        return False

    def keypress(self, window, event):
        if self.session:
            if event.state & Gdk.ModifierType.CONTROL_MASK and event.state & Gdk.ModifierType.SHIFT_MASK:
                if event.keyval in (Gdk.KEY_C, Gdk.KEY_V):
                    if event.keyval == Gdk.KEY_C:
                        self.session.copy_clipboard_format(Vte.Format.TEXT)
                    else:
                        self.session.paste_clipboard()
                    return True
            return False
        if event.keyval == Gdk.KEY_Escape and self.back:
            self.back()
            return True
        return False

    def page(self, title, back=None, section=None):
        self.back = back
        self.body.set_sensitive(True)
        self.top.set_sensitive(True)
        clear(self.top)
        clear(self.body)
        for key, item in self.links.items():
            ctx = item.get_style_context()
            (ctx.add_class if key == self.destination else ctx.remove_class)("active")
        if back:
            add(self.top, button("Back", back, symbol="go-previous-symbolic"))
        scope = self.core.ACTIVE_SCOPE
        if scope:
            app, kind, namespace, context = scope
            add(self.top, label(kind.upper(), "pill prod" if kind.lower() in ("prod", "production") else "pill"))
            add(self.top, label(f"{app}    /    {namespace}    /    {context or 'Current context'}", "section"), True)
        else:
            add(self.top, label("Workspace    /    " + LABELS[self.destination], "muted"), True)
        if section:
            add(self.body, label(section.upper(), "kicker"))
        self.heading = add(self.body, box())
        add(self.heading, label(title, "headline"), True)

    def busy(self, message):
        self.page(message)
        spin = add(self.body, Gtk.Spinner(), True)
        spin.start()
        self.win.show_all()

    def progress(self, message):
        GLib.idle_add(self.busy, message)

    def error(self, detail):
        self.session = None
        self.rail.set_sensitive(True)
        self.page("Operation failed", lambda: self.finish(), "Error")
        scroll(self.body, label(detail, "warning", True))
        add(self.body, button("Return to applications", self.finish, "primary"))

    def confirm(self, title, detail, action):
        dialog = Gtk.MessageDialog(transient_for=self.win, modal=True, message_type=Gtk.MessageType.WARNING,
                                   buttons=Gtk.ButtonsType.NONE, text=title)
        dialog.format_secondary_text(detail)
        dialog.add_button("Cancel", Gtk.ResponseType.CANCEL)
        style(dialog.add_button(action, Gtk.ResponseType.OK), "danger")
        dialog.set_default_response(Gtk.ResponseType.CANCEL)
        result = dialog.run()
        dialog.destroy()
        return result == Gtk.ResponseType.OK

    def select(self, title, options, get_label, include_back, include_exit, skip, initial):
        if include_exit:
            if self.pending in options:
                target, self.pending = self.pending, None
                return target
            self.destination = "home"
            return self.request(self.home)
        rows = [(item, str(get_label(item))) for item in options if item not in (skip or [])]
        return self.request(self.menu, title, rows, include_back, initial)

    def home(self):
        self.page("Applications", section="Environment browser")
        add(self.heading, button("Reload", lambda: self.navigate("home"), symbol="view-refresh-symbolic"))
        metrics = add(self.body, box())
        metrics.set_homogeneous(True)
        entries = [item for group in self.environments.values() for item in group]
        for name, count, glyph, theme in [
            ("Applications", len(self.environments), "view-grid-symbolic", ""),
            ("Environments", len(entries), "network-workgroup-symbolic", "green"),
            ("Jump host targets", len({item[2] for item in entries}), "computer-symbolic", "purple"),
        ]:
            tile = add(metrics, box(css="panel"), True)
            add(tile, icon(glyph, "glyph " + theme))
            stats = add(tile, box(True, 1), True)
            add(stats, label(str(count), "headline"))
            add(stats, label(name, "muted"))
        if not entries:
            add(self.body, label("No applications configured. Copy config.example.ini to config.ini, "
                                 "edit [environments] and select Reload.", "muted", True))
            return
        rows = [(app, app) for app in self.environments]
        self.listing(rows, self.finish, None, home=True)

    def menu(self, title, rows, include_back, initial):
        cancel = rows and rows[0][0] == "Cancel"
        back = (lambda: self.finish("Go Back")) if include_back else None
        if cancel:
            self.page("Review change", lambda: self.finish("Cancel"))
            add(self.body, label(title, "section", True))
            add(self.body, label(rows[-1][1], "warning", True))
            buttons = add(self.body, box())
            add(buttons, button("Cancel", self.back)).grab_focus()
            add(buttons, button("Confirm change", lambda: self.finish(rows[-1][0]), "danger"))
            return
        title_text = LABELS.get(title, title[:1].upper() + title[1:])
        self.page(title_text, back)
        if title == "select environment type":
            app = next((name for name, values in self.environments.items() if values == [x[0] for x in rows]), "")
            add(self.body, label(app, "section"))
        if title == "jumphost jit":
            add(self.body, label("Request one hour of SSH access from your public IP.", "muted"))
        if not rows:
            add(self.body, label("No entries available.", "muted"))
            return

        def choose(item):
            if title == "jumphost jit" and not self.confirm("Request JIT access?", str(item), "Request access"):
                return
            self.finish(item)

        if title in ("select an option", "Kubernetes"):
            grid = Gtk.Grid(column_spacing=12, row_spacing=12, column_homogeneous=True)
            scroll(self.body, grid)
            for i, (item, text) in enumerate(rows):
                tile = style(Gtk.Button(), "tile")
                content = box()
                tile.add(content)
                add(content, icon(ICONS[text], "glyph green" if i % 2 else "glyph"))
                add(content, label(text[:1].upper() + text[1:], "section"), True)
                add(content, icon("go-next-symbolic", "arrow"))
                tile.connect("clicked", lambda _, value=item: choose(value))
                grid.attach(tile, i % 2, i // 2, 2 if title == "select an option" and i == len(rows) - 1 and i % 2 == 0 else 1, 1)
            return
        self.listing(rows, choose, initial)

    def listing(self, rows, choose, initial, home=False):
        search = add(self.body, Gtk.SearchEntry())
        search.set_placeholder_text("Find an application or environment" if home else "Filter this list")
        listing = style(Gtk.ListBox(), "list")
        listing.set_activate_on_single_click(True)
        scroll(self.body, listing)
        selected = None
        for item, text in rows:
            row = Gtk.ListBoxRow()
            row.value = item
            row.words = text.casefold()
            content = box(spacing=12)
            row.add(content)
            if home:
                add(content, icon("folder-symbolic", "glyph"))
                add(content, label(text, "section"), True)
                kinds = [entry[0] for entry in self.environments[item]]
                row.words += " " + " ".join(kinds).casefold()
                for kind in kinds[:3]:
                    add(content, label(kind, "pill prod" if kind.lower() in ("prod", "production") else "pill"))
                if len(kinds) > 3:
                    add(content, label("+" + str(len(kinds)-3), "muted"))
            else:
                add(content, label(text, wrap=True), True)
            add(content, icon("go-next-symbolic", "arrow"))
            listing.add(row)
            if initial == item:
                selected = row
        listing.connect("row-activated", lambda _, row: choose(row.value))
        listing.set_filter_func(lambda row: search.get_text().casefold() in row.words)

        def filter_rows(*_):
            listing.invalidate_filter()
            visible = next((row for row in listing if row.get_child_visible()), None)
            listing.select_row(visible)

        def activate(*_):
            row = listing.get_selected_row()
            if row and row.get_child_visible():
                choose(row.value)

        search.connect("changed", filter_rows)
        search.connect("activate", activate)
        self.win.show_all()
        listing.select_row(selected or listing.get_row_at_index(0))
        if selected:
            selected.grab_focus()
        else:
            search.grab_focus()

    def prompt(self, prompt):
        def render():
            self.page("Scale deployment", lambda: self.finish(None))
            add(self.body, label(prompt, "section"))
            entry = add(self.body, Gtk.Entry())
            entry.set_input_purpose(Gtk.InputPurpose.DIGITS)
            entry.connect("activate", lambda *_: self.finish(entry.get_text()))
            add(self.body, button("Review change", lambda: self.finish(entry.get_text()), "primary"))
            self.win.show_all()
            entry.grab_focus()
        return self.request(render)

    def view(self, title, text, reload_view, dashboard, interval):
        state = {"seconds": interval, "query": "", "position": 0.0}
        while True:
            result = self.request(self.output, title, text, bool(reload_view), dashboard, state)
            if result is not REFRESH:
                return result
            text = reload_view()

    def health_cards(self, text):
        summary = text.split("PROBLEMS", 1)[0]
        metrics = add(self.body, box())
        metrics.set_homogeneous(True)
        for name, pattern, glyph, theme in (
            ("Ready pods", r"^Pods\s+(\d+/\d+)", "view-grid-symbolic", "green"),
            ("CPU", r"^Usage\s+CPU (\S+)", "utilities-system-monitor-symbolic", ""),
            ("Memory", r"^Usage.*Memory (\S+ MiB)", "drive-harddisk-symbolic", "purple"),
            ("Warnings", r"^Warnings\s+(\d+)", "dialog-warning-symbolic", "amber"),
        ):
            match = re.search(pattern, summary, re.MULTILINE)
            card = add(metrics, box(css="panel"), True)
            add(card, icon(glyph, "glyph " + theme))
            info = add(card, box(True, 2), True)
            add(info, label(name, "muted"))
            add(info, label(match[1] if match else "—", "section"))

    def output(self, title, text, refreshable, dashboard, state):
        self.page(title, self.finish)
        if dashboard:
            add(self.heading, button("Logs", lambda: self.finish("l")))
            add(self.heading, button("Describe", lambda: self.finish("d")))
            self.health_cards(text)
        bar = add(self.body, box())
        search = add(bar, Gtk.SearchEntry(), True)
        search.set_placeholder_text("Find in output   ·   Enter for next match")
        search.set_text(state["query"])
        viewer = style(Gtk.TextView(), "output")
        viewer.set_editable(False)
        viewer.set_cursor_visible(False)
        viewer.set_wrap_mode(Gtk.WrapMode.WORD_CHAR)
        viewer.set_left_margin(18)
        viewer.set_right_margin(18)
        viewer.set_top_margin(16)
        viewer.set_bottom_margin(16)
        viewer.set_pixels_below_lines(3)
        area = scroll(self.body, viewer)
        buf = viewer.get_buffer()
        buf.set_text(text)
        for tag, color in zip(("error", "warning", "success"), ("#ff8b93", "#ffd080", "#62e2bc")):
            buf.create_tag(tag, foreground=color, weight=Pango.Weight.BOLD)
        for match in self.core.STATUS_COLORS.finditer(text):
            buf.apply_tag_by_name(match.lastgroup, buf.get_iter_at_offset(match.start()),
                                  buf.get_iter_at_offset(match.end()))
        buf.place_cursor(buf.get_start_iter())

        def find(*_):
            word = search.get_text()
            if not word:
                return
            flags = Gtk.TextSearchFlags.CASE_INSENSITIVE
            start = buf.get_iter_at_mark(buf.get_insert())
            match = start.forward_search(word, flags, None) or buf.get_start_iter().forward_search(word, flags, None)
            if match:
                buf.select_range(match[1], match[0])
                viewer.scroll_to_iter(match[0], 0.1, False, 0, 0)

        search.connect("activate", find)
        if refreshable:
            def refresh():
                state["position"] = area.get_vadjustment().get_value()
                state["query"] = search.get_text()
                self.finish(REFRESH)

            def schedule(combo):
                if self.timer:
                    GLib.source_remove(self.timer)
                    self.timer = None
                state["seconds"] = int(combo.get_active_id())
                if state["seconds"]:
                    self.timer = GLib.timeout_add_seconds(state["seconds"], refresh)

            combo = add(bar, Gtk.ComboBoxText())
            for seconds in (0, 5, 10):
                combo.append(str(seconds), f"Every {seconds}s" if seconds else "Auto off")
            combo.connect("changed", schedule)
            combo.set_active_id(str(state["seconds"]))
            add(bar, button("Refresh", refresh, "primary", "view-refresh-symbolic"))
        self.win.show_all()
        if state["position"]:
            GLib.idle_add(area.get_vadjustment().set_value, state["position"])

    def terminal(self, command, database):
        return self.request(self.open_terminal, command, database)

    def open_terminal(self, command, database):
        self.page("Database session" if database else "Terminal")
        self.rail.set_sensitive(False)
        term = self.session = Vte.Terminal()
        term.set_scrollback_lines(10000)
        background = Gdk.RGBA()
        background.parse("#102238")
        term.set_color_background(background)
        term.set_font(Pango.FontDescription("DejaVu Sans Mono 11"))
        terminal_box = add(self.body, box(css="terminal"), True)
        add(terminal_box, term, True)
        add(terminal_box, Gtk.Scrollbar(orientation=Gtk.Orientation.VERTICAL, adjustment=term.get_vadjustment()))
        status = add(self.body, label("Ctrl+Shift+C / V   Copy / paste      ·      Type exit to leave a shell", "muted"))

        def close_session():
            if self.session and not self.confirm("Disconnect session?", "The remote process may still be running.", "Disconnect"):
                return
            self.session = None
            self.finish()

        close = add(self.heading, Gtk.Button(label="Disconnect"))
        close.connect("clicked", lambda *_: close_session())

        def ended(message):
            if self.session is not term:
                return
            self.session = None
            self.rail.set_sensitive(True)
            status.set_text(message)
            self.back = self.finish
            close.set_label("Return")
            close.grab_focus()

        def spawned(widget, pid, error, *args):
            if error:
                ended("Could not start the command. Check Azure CLI and PATH.")

        term.connect("child-exited", lambda _, code: ended(f"Session ended   ·   Exit code {os.waitstatus_to_exitcode(code)}"))
        self.win.show_all()
        term.grab_focus()
        term.spawn_async(Vte.PtyFlags.DEFAULT, None, command, None, GLib.SpawnFlags.SEARCH_PATH,
                         None, None, -1, None, spawned, None)
