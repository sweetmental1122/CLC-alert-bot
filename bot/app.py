"""Windows background app: tray icon + the watcher running in a background thread.

This is what the .exe runs. No console window; logs go to data\\bot.log.
"""
from __future__ import annotations

import asyncio
import ctypes
import logging
import os
import sys
import threading
import winreg

import pystray
from PIL import Image, ImageDraw

from .config import ROOT, data_path
from .main import amain, parse_args, setup_logging

APP_NAME = "CLC-alert-bot"
RUN_KEY = r"Software\Microsoft\Windows\CurrentVersion\Run"
log = logging.getLogger("bot")


def message_box(text: str, title: str = APP_NAME, error: bool = False) -> None:
    ctypes.windll.user32.MessageBoxW(None, text, title, 0x10 if error else 0x40)


def single_instance() -> object | None:
    """Named mutex: returns None if another copy is already running."""
    handle = ctypes.windll.kernel32.CreateMutexW(None, False, "Global\\CLC-alert-bot-single-instance")
    if ctypes.windll.kernel32.GetLastError() == 183:  # ERROR_ALREADY_EXISTS
        return None
    return handle


def _exe_command() -> str:
    if getattr(sys, "frozen", False):
        return f'"{sys.executable}"'
    return f'"{sys.executable.replace("python.exe", "pythonw.exe")}" -m bot.app'


def autostart_enabled() -> bool:
    try:
        with winreg.OpenKey(winreg.HKEY_CURRENT_USER, RUN_KEY) as k:
            winreg.QueryValueEx(k, APP_NAME)
            return True
    except OSError:
        return False


def set_autostart(on: bool) -> None:
    with winreg.OpenKey(winreg.HKEY_CURRENT_USER, RUN_KEY, 0, winreg.KEY_SET_VALUE) as k:
        if on:
            winreg.SetValueEx(k, APP_NAME, 0, winreg.REG_SZ, _exe_command())
        else:
            try:
                winreg.DeleteValue(k, APP_NAME)
            except OSError:
                pass


def make_icon(color: str) -> Image.Image:
    img = Image.new("RGBA", (64, 64), (0, 0, 0, 0))
    d = ImageDraw.Draw(img)
    d.ellipse((4, 4, 60, 60), fill=color)
    d.rectangle((20, 26, 44, 30), fill="white")
    d.rectangle((20, 34, 44, 38), fill="white")
    return img


class BotThread(threading.Thread):
    def __init__(self, on_exit):
        super().__init__(daemon=True)
        self.loop = asyncio.new_event_loop()
        self.stop_event: asyncio.Event | None = None
        self.on_exit = on_exit
        self.error: BaseException | None = None

    def run(self) -> None:
        asyncio.set_event_loop(self.loop)

        async def runner():
            self.stop_event = asyncio.Event()
            await amain(parse_args([]), self.stop_event)

        try:
            self.loop.run_until_complete(runner())
        except BaseException as e:  # noqa: BLE001 - report anything to the user
            self.error = e
            log.exception("bot stopped with an error")
        finally:
            self.on_exit(self)

    def stop(self, timeout: float = 20) -> None:
        if self.stop_event is not None:
            self.loop.call_soon_threadsafe(self.stop_event.set)
        self.join(timeout)


def main() -> None:
    os.chdir(ROOT)
    setup_logging(to_console=False)
    mutex = single_instance()
    if mutex is None:
        message_box("CLC alert bot is already running (see the icon in the taskbar tray).")
        return
    if not (ROOT / ".env").exists():
        message_box(f"No .env file found next to the program:\n{ROOT}\n\nCopy .env.example to .env and fill it in.", error=True)
        return

    icon = pystray.Icon(APP_NAME, make_icon("#2e9e5b"), "CLC alert bot — running")
    quitting = threading.Event()

    def bot_exited(t: BotThread) -> None:
        if quitting.is_set():
            return
        icon.icon = make_icon("#c0392b")
        icon.title = "CLC alert bot — STOPPED (error)"
        try:
            icon.notify(f"The bot stopped: {t.error!r}. See data\\bot.log.", APP_NAME)
        except Exception:
            pass

    bot = BotThread(bot_exited)

    def open_log(_icon=None, _item=None):
        os.startfile(data_path("bot.log"))

    def open_folder(_icon=None, _item=None):
        os.startfile(ROOT)

    def toggle_autostart(_icon, _item):
        set_autostart(not autostart_enabled())

    def quit_app(_icon, _item):
        quitting.set()
        icon.title = "CLC alert bot — stopping…"
        bot.stop()
        icon.stop()

    icon.menu = pystray.Menu(
        pystray.MenuItem("CLC alert bot", None, enabled=False),
        pystray.MenuItem("Open log", open_log, default=True),
        pystray.MenuItem("Open folder", open_folder),
        pystray.MenuItem("Start with Windows", toggle_autostart, checked=lambda _i: autostart_enabled()),
        pystray.Menu.SEPARATOR,
        pystray.MenuItem("Quit (stop the bot)", quit_app),
    )
    bot.start()
    log.info("tray app started from %s", ROOT)
    icon.run()
    log.info("tray app exited")


if __name__ == "__main__":
    main()
