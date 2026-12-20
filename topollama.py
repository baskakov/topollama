import argparse
import asyncio
import os
import time
from typing import ClassVar
from urllib.parse import urlsplit

from rich.console import Console
from rich.table import Table
from rich.text import Text
from textual.app import App, ComposeResult
from textual.widgets import DataTable, Static

import topollama_metrics as metrics

CYAN, GREEN, GOLD, RED = "#55dafa", "#77e69a", "#ffcb68", "#ff746e"
DIM = "#90a6bb"
GIB = 1024**3


def meter(label, percent, width, color):
    n = min(width, max(0, round((percent or 0) * width / 100)))
    value = f"{percent:3.0f}%" if percent is not None else "   —"
    return Text.assemble(
        (label + " [", color),
        ("|" * n, color),
        ("·" * (width - n), "#384d61"),
        (value + "]", color),
    )


def dashboard(samples, history, width, height=0):
    out = Text(no_wrap=True, overflow="crop")
    for i, (name, load, used, total, a, b) in enumerate(samples):
        cpu = i == len(samples) - 1
        key = "CPU" if cpu else f"GPU {i}"
        if cpu:
            extra = f"NET ↓{a / 1e6:.2f} ↑{b / 1e6:.2f} MB/s"
        else:
            extra = (f"{a / 1000:.0f}°C  " if a is not None else "") + (
                f"{b / 1e6:.0f} W" if b is not None else ""
            )
        out.append(f" {key}  ", "bold " + CYAN)
        out.append(name + "   ", "bold")
        out.append(extra, GOLD)
        out.append("\n ")
        size = min(45, max(2, (width - 44) // 2))
        out.append(meter("CPU" if cpu else "GPU", load, size, GREEN))
        out.append("  ")
        valid = total and used is not None
        out.append(
            meter(
                "RAM " if cpu else "VRAM",
                used * 100 / total if valid else None,
                size,
                CYAN,
            )
        )
        if valid:
            out.append(f" {used / GIB:.1f}/{total / GIB:.1f} GiB")
        out.append("\n")
    for index, key, color in [(0, "GPU 0", GREEN), (-1, "CPU  ", CYAN)]:
        if index == 0 and len(samples) == 1:
            continue
        levels = min(6, max(1, (height - 21 - 2 * len(samples)) // 2))
        w = min(240, max(1, width - 9))
        loads = [s[index][1] for s in history[-w:]]
        for level in reversed(range(levels)):
            label = (
                key
                if level == levels - 1
                else f"{round(100 * (level + 1) / levels):4}%"
            )
            out.append(f" {label} ", color if level == levels - 1 else DIM)
            line = ""
            for load in loads:
                units = max(0, min(8, round((load or 0) * 0.08 * levels) - 8 * level))
                line += " ▁▂▃▄▅▆▇█"[units] if units else "·" if level == 0 else " "
            out.append(line.rjust(w, "·" if level == 0 else " "), color)
            out.append("\n")
    out.rstrip()
    return out


def models(items, installed):
    headers = (
        ("MODEL", "SIZE", "PARAMS", "QUANT")
        if installed
        else ("MODEL", "MEMORY", "VRAM", "PROCESSOR", "CTX", "QUANT")
    )
    rows = []
    for item in items:
        size = item.get("size") or 0
        vram = item.get("size_vram")
        detail = item.get("details") or {}
        row = [item.get("name", "—"), f"{size / GIB:.2f} GiB"]
        if installed:
            row.append(detail.get("parameter_size", "—"))
        else:
            row.append("—" if vram is None else f"{vram / GIB:.2f} GiB")
            pct = round(vram * 100 / size) if size and vram is not None else None
            row.extend(
                [
                    "—" if pct is None else "CPU" if not vram else f"{pct}% GPU",
                    str(item.get("context_length", "—")),
                ]
            )
        rows.append(row + [detail.get("quantization_level", "—")])
    return headers, rows


def journal(entries, height):
    if not entries:
        return Text(" No matching requests or journal unavailable", DIM)
    avg = sum(r[3] for r in entries) / len(entries)
    errors = sum(r[2] >= 400 for r in entries)
    out = Text(f" Last {len(entries)}   Avg {avg:.0f} ms   Errors {errors}", style=GOLD)
    for stamp, route, code, ms in entries[: max(0, height - 1)]:
        out.append(f"\n {stamp}  ", DIM)
        out.append(f"{route:<22} ", "white")
        out.append(str(code), RED if code >= 400 else GREEN)
        out.append(f" {ms:9.1f} ms", "white")
    return out


class Monitor(App):
    CSS = """
    Screen { background: #0c131d; color: #dce8f2; }
    #head, #keys { background: #183044; height: 1; }
    #hardware { height: auto; margin: 1 0; }
    DataTable, #log { border: round #44677d; border-title-color: #55dafa; background: #0c131d; }
    DataTable { height: 1fr; min-height: 4; }
    DataTable > .datatable--header { background: #214456; color: #b7eef9; text-style: bold; }
    DataTable > .datatable--cursor { background: #25415a; color: #ffffff; }
    #log { height: 1fr; max-height: 12; }
    """
    BINDINGS: ClassVar = [
        ("q", "quit"),
        ("m", "toggle_models"),
        ("r", "refresh_now"),
        ("space", "pause"),
        ("l", "toggle_log"),
    ]

    def __init__(self, host, interval):
        super().__init__()
        self.host = host
        self.interval = interval
        self.local = (
            urlsplit(host).hostname in ("localhost", "127.0.0.1", "0.0.0.0", "::1")
            and urlsplit(host).port == 11434
        )
        self.machine = metrics.Machine()
        self.history = []
        self.entries = []
        self.installed = self.paused = self.busy = False
        self.show_log = self.local
        self.version = self.age = ""
        self.last_meta = self.last_log = -100
        self.last_table = None

    def compose(self) -> ComposeResult:
        yield Static(id="head")
        yield Static(id="hardware")
        yield DataTable(cursor_type="row")
        yield Static(id="log")
        yield Static(id="keys")

    def on_mount(self):
        self.query_one("#log").border_title = "REQUESTS · ollama.service"
        self.layout_panels()
        self.set_interval(self.interval, self.poll)
        self.poll()

    def on_resize(self):
        if self.is_mounted and self.query("#log"):
            self.layout_panels()

    def layout_panels(self):
        log = self.query_one("#log")
        log.display = self.show_log and self.size.height >= 17 + 2 * len(
            self.machine.cards
        )
        self.query_one("#hardware").styles.margin = (
            1 if self.size.height >= 25 else 0,
            0,
        )
        if self.history:
            self.paint_stats()
        self.keys()

    def keys(self):
        label = "Loaded" if self.installed else "Installed"
        keys = f" m {label}   r Refresh   Space {'Resume' if self.paused else 'Pause'}   q Quit"
        if self.local:
            keys += "   l Logs"
        self.query_one("#keys").update(Text(keys, "bold " + CYAN, no_wrap=True))

    def paint_stats(self):
        self.query_one("#hardware").update(
            dashboard(self.history[-1], self.history, self.size.width, self.size.height)
        )
        log = self.query_one("#log")
        log.update(journal(self.entries, log.content_size.height))

    def poll(self):
        if not self.busy and not self.paused:
            self.busy = True
            self.run_worker(self.update_data())

    def collect(self, installed):
        samples = self.machine.sample()
        now = time.monotonic()
        if self.local and now - self.last_log >= 3:
            self.entries = metrics.requests()
            self.last_log = now
        try:
            items = metrics.fetch(self.host, "tags" if installed else "ps")
        except (OSError, ValueError, TypeError, KeyError) as exc:
            return samples, [], str(exc)
        if now - self.last_meta >= 30:
            try:
                self.version = metrics.fetch(self.host, "version")
            except (OSError, ValueError, TypeError, KeyError):
                self.version = ""
            self.age = metrics.uptime() if self.local else ""
            self.last_meta = now
        return samples, items, ""

    async def update_data(self):
        mode = self.installed
        try:
            samples, items, error = await asyncio.to_thread(self.collect, mode)
            if self.paused or mode != self.installed:
                return
            self.history = self.history[-239:] + [samples]
            head = Text(" topollama  ", "bold white", no_wrap=True)
            head.append(
                "OFFLINE" if error else "ONLINE", "bold " + (RED if error else GREEN)
            )
            host = urlsplit(self.host)
            head.append(f"  {host.hostname}:{host.port or 443}  ")
            if not error:
                head.append(
                    self.version + ("  Up " + self.age if self.age else ""), CYAN
                )
            head.append("  " + time.strftime("%H:%M:%S"))
            if not self.local:
                head.append("  HW: local", GOLD)
            self.query_one("#head").update(head)
            self.paint_stats()
            table = self.query_one(DataTable)
            table.border_title = (
                "INSTALLED" if mode else "LOADED"
            ) + f" MODELS · {len(items)}"
            headers, rows = models(items, mode)
            if (headers, rows, error) != self.last_table:
                cursor = table.cursor_row
                table.clear(columns=True)
                table.add_columns(*headers)
                for row in rows:
                    table.add_row(*(Text(str(cell)) for cell in row))
                if not rows:
                    table.add_row(Text(error or "No models", RED if error else DIM))
                table.move_cursor(row=min(cursor, max(0, len(rows) - 1)))
                self.last_table = headers, rows, error
        finally:
            self.busy = False
            if mode != self.installed:
                self.poll()

    def action_toggle_models(self):
        self.installed = not self.installed
        self.action_refresh_now()

    def action_refresh_now(self):
        self.paused = False
        self.keys()
        self.poll()

    def action_pause(self):
        self.paused = not self.paused
        self.keys()
        self.poll()

    def action_toggle_log(self):
        if self.local:
            self.show_log = not self.show_log
            self.layout_panels()


def main():
    parser = argparse.ArgumentParser(
        prog="topollama", description="Live Ollama models and local Linux hardware"
    )
    parser.add_argument("--host", default=os.getenv("OLLAMA_HOST") or "127.0.0.1:11434")
    parser.add_argument(
        "-i", "--interval", type=float, default=1, help="seconds (default 1)"
    )
    parser.add_argument("--once", action="store_true", help="print a single snapshot")
    parser.add_argument(
        "--installed", action="store_true", help="show installed models"
    )
    args = parser.parse_args()
    if not 0.25 <= args.interval <= 3600:
        parser.error("interval must be 0.25–3600")
    try:
        host = metrics.server(args.host)
    except ValueError as exc:
        parser.error(str(exc))
    app = Monitor(host, args.interval)
    app.installed = args.installed
    if not args.once:
        app.run()
        return
    time.sleep(0.15)
    samples, items, error = app.collect(args.installed)
    console = Console()
    console.print(
        Text(
            "topollama  "
            + (
                "OFFLINE  " + error
                if error
                else "ONLINE  " + app.version + "  " + app.age
            )
        )
    )
    console.print(dashboard(samples, [samples], console.width))
    headers, rows = models(items, args.installed)
    table = Table(
        *headers, title="Installed models" if args.installed else "Loaded models"
    )
    for row in rows:
        table.add_row(*(Text(str(cell)) for cell in row))
    console.print(table)
    if app.local:
        console.print(journal(app.entries, 6))
    if error:
        raise SystemExit(1)


if __name__ == "__main__":
    main()
