"""Runs the real app on a desktop nobody sees, and drives it with the keyboard.

On your own desktop a window test takes focus, and your screen reader reads it
aloud. Here the app is an ordinary process of its own, and the test hears each
focus change that a screen reader would.
"""

from __future__ import annotations

import ctypes
import subprocess
import sys
import time
from collections.abc import Callable
from concurrent.futures import ProcessPoolExecutor
from ctypes import wintypes
from multiprocessing import get_context
from uuid import uuid4

_user32 = ctypes.WinDLL("user32", use_last_error=True)
_kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)

# Windows' own numbers for keys. wx has others.
TAB, ENTER, SHIFT, CTRL, ESCAPE, DOWN, F5 = 0x09, 0x0D, 0x10, 0x11, 0x1B, 0x28, 0x74
UP, DELETE, PAGE_DOWN = 0x26, 0x2E, 0x22
# Page Up to Down, Insert and Delete, which the number pad has too.
_EXTENDED = {*range(0x21, 0x29), 0x2D, 0x2E}

_GENERIC_ALL = 0x10000000
_CREATE_UNICODE_ENVIRONMENT = 0x400
_EVENT_OBJECT_FOCUS = 0x8005
_WM_CLOSE, _WM_KEYDOWN, _WM_KEYUP, _WM_CHAR = 0x10, 0x100, 0x101, 0x102
_WM_GETTEXT, _WM_SYSCHAR, _WM_HOTKEY = 0x0D, 0x106, 0x312
_LB_GETTEXT, _LB_GETTEXTLEN, _LB_GETCOUNT = 0x189, 0x18A, 0x18B
_TBM_GETPOS = 0x400
_QS_ALLINPUT, _PM_REMOVE = 0x4FF, 1
_GA_ROOT, _GW_HWNDPREV, _SW_MINIMIZE = 2, 3, 6
_SW_RESTORE = 9
_WM_INITMENUPOPUP, _MF_BYPOSITION, _MF_CHECKED = 0x117, 0x400, 8

_WinEvent = ctypes.WINFUNCTYPE(
    None,
    wintypes.HANDLE,
    wintypes.DWORD,
    wintypes.HWND,
    wintypes.LONG,
    wintypes.LONG,
    wintypes.DWORD,
    wintypes.DWORD,
)
_EnumWindows = ctypes.WINFUNCTYPE(wintypes.BOOL, wintypes.HWND, wintypes.LPARAM)


class _StartupInfo(ctypes.Structure):
    _fields_ = [
        ("cb", wintypes.DWORD),
        ("lpReserved", wintypes.LPWSTR),
        ("lpDesktop", wintypes.LPWSTR),
        ("lpTitle", wintypes.LPWSTR),
        ("numbers", wintypes.DWORD * 8),
        ("wShowWindow", wintypes.WORD),
        ("cbReserved2", wintypes.WORD),
        ("handles", wintypes.HANDLE * 4),
    ]


class _ThreadInfo(ctypes.Structure):
    _fields_ = [
        ("cbSize", wintypes.DWORD),
        ("flags", wintypes.DWORD),
        ("hwndActive", wintypes.HWND),
        ("hwndFocus", wintypes.HWND),
        ("others", wintypes.HWND * 4),
        ("rcCaret", wintypes.RECT),
    ]


class _ProcessInfo(ctypes.Structure):
    _fields_ = [
        ("hProcess", wintypes.HANDLE),
        ("hThread", wintypes.HANDLE),
        ("dwProcessId", wintypes.DWORD),
        ("dwThreadId", wintypes.DWORD),
    ]


_user32.CreateDesktopW.restype = wintypes.HANDLE
_user32.SetThreadDesktop.argtypes = [wintypes.HANDLE]
_user32.EnumDesktopWindows.argtypes = [wintypes.HANDLE, _EnumWindows, wintypes.LPARAM]
_user32.SetWinEventHook.argtypes = [
    wintypes.DWORD,
    wintypes.DWORD,
    wintypes.HMODULE,
    _WinEvent,
    wintypes.DWORD,
    wintypes.DWORD,
    wintypes.DWORD,
]
_user32.SetWinEventHook.restype = wintypes.HANDLE
_user32.GetWindow.argtypes = [wintypes.HWND, wintypes.UINT]
_user32.GetWindow.restype = wintypes.HWND
_user32.GetMenu.argtypes = [wintypes.HWND]
_user32.GetMenu.restype = _user32.GetSubMenu.restype = wintypes.HMENU
_user32.GetSubMenu.argtypes = [wintypes.HMENU, ctypes.c_int]
_user32.GetMenuState.argtypes = [wintypes.HMENU, wintypes.UINT, wintypes.UINT]
_user32.UnhookWinEvent.argtypes = [wintypes.HANDLE]
_user32.SendMessageW.argtypes = [
    wintypes.HWND,
    wintypes.UINT,
    wintypes.WPARAM,
    wintypes.LPVOID,
]
_user32.SendMessageW.restype = ctypes.c_ssize_t
_user32.PostMessageW.argtypes = [
    wintypes.HWND,
    wintypes.UINT,
    wintypes.WPARAM,
    wintypes.LPARAM,
]
_kernel32.WaitForSingleObject.argtypes = [wintypes.HANDLE, wintypes.DWORD]
_kernel32.TerminateProcess.argtypes = [wintypes.HANDLE, wintypes.UINT]
_kernel32.CloseHandle.argtypes = [wintypes.HANDLE]


class App:
    """The running app, as its keyboard and its focus changes."""

    def __init__(self) -> None:
        self.heard: list[str] = []
        self._thread = 0
        self._main = wintypes.HWND()

    def type(self, text: str) -> None:
        focus = self._focus()
        for character in text:
            _user32.PostMessageW(focus, _WM_CHAR, ord(character), 1)

    def press(self, key: int, *held: int) -> None:
        """Press a key where the focus is. ``heard`` starts over."""
        self.heard.clear()
        # The app would otherwise see whatever is held down on the real keyboard,
        # and would again if this let go of its input.
        driver = _kernel32.GetCurrentThreadId()
        _check(_user32.AttachThreadInput(driver, self._thread, True))
        keys = (ctypes.c_ubyte * 256)()
        for each in held:
            keys[each] = 0x80
        _check(_user32.SetKeyboardState(keys))
        focus, pressed = self._focus(), 1 | (key in _EXTENDED) << 24
        _user32.PostMessageW(focus, _WM_KEYDOWN, key, pressed)
        _user32.PostMessageW(focus, _WM_KEYUP, key, pressed | 0xC0000000)

    def press_alt(self, letter: str) -> None:
        """Press Alt and a letter where the focus is. ``heard`` starts over."""
        self.heard.clear()
        _user32.PostMessageW(self._focus(), _WM_SYSCHAR, ord(letter), 1 | 1 << 29)

    def hotkey(self, number: int) -> None:
        """Answer a hotkey the way Windows would. ``heard`` starts over."""
        self.heard.clear()
        _user32.PostMessageW(self._main, _WM_HOTKEY, number, 0)

    def wait_for(self, start: str, seconds: float = 60) -> str:
        """Return the first thing heard that starts this way, once it's heard."""
        until = time.monotonic() + seconds
        while time.monotonic() < until:
            self._pump()
            for text in self.heard:
                if text.startswith(start):
                    return text
        raise AssertionError(f"never heard {start!r}, only {self.heard}")

    def go_to_main_window(self) -> None:
        """Go to the first window there was, past any opened since, as a click would.

        ``heard`` starts over.
        """
        self.heard.clear()
        _user32.SetActiveWindow(self._main)

    def minimize_main_window(self) -> None:
        _user32.ShowWindow(self._main, _SW_MINIMIZE)

    def restore_main_window(self) -> None:
        """Bring it back from being minimized. ``heard`` starts over."""
        self.heard.clear()
        _user32.ShowWindow(self._main, _SW_RESTORE)

    def main_window_is_minimized(self) -> bool:
        return bool(_user32.IsIconic(self._main))

    def title(self) -> str:
        """Return the title of the first window there was."""
        return _text(self._main, 0)

    def rows(self) -> int:
        """Return how many rows the list with the focus has."""
        return _user32.SendMessageW(self._focus(), _LB_GETCOUNT, 0, None)

    def is_checked(self, menu: int, item: int) -> bool:
        """Return whether a menu item of the first window has a check when it opens."""
        opened = _user32.GetSubMenu(_user32.GetMenu(self._main), menu)
        _user32.SendMessageW(self._main, _WM_INITMENUPOPUP, opened, menu)
        return bool(_user32.GetMenuState(opened, item, _MF_BYPOSITION) & _MF_CHECKED)

    def stays_quiet(self, seconds: float = 0.5) -> None:
        """Check that nothing says it has the focus now."""
        until = time.monotonic() + seconds
        while time.monotonic() < until:
            self._pump()
        assert self.heard == []

    def _focus(self) -> int:
        """Return the window that has the focus, which not every event is from."""
        thread = _ThreadInfo(cbSize=ctypes.sizeof(_ThreadInfo))
        _check(_user32.GetGUIThreadInfo(self._thread, ctypes.byref(thread)))
        return thread.hwndFocus

    def _pump(self) -> None:
        message = wintypes.MSG()
        _user32.MsgWaitForMultipleObjects(0, None, False, 100, _QS_ALLINPUT)
        while _user32.PeekMessageW(ctypes.byref(message), None, 0, 0, _PM_REMOVE):
            _user32.DispatchMessageW(ctypes.byref(message))

    def _focused(
        self,
        _hook: int,
        _event: int,
        window: int,
        _object: int,
        child: int,
        thread: int,
        _time: int,
    ) -> None:
        self._thread = thread
        if not self._main:
            self._main = wintypes.HWND(_user32.GetAncestor(window, _GA_ROOT))
        self.heard.append(_text(wintypes.HWND(window), child))


def drive[T](args: list[str], env: dict[str, str], script: Callable[[App], T]) -> T:
    """Run Python with ``args`` on its own desktop while ``script`` drives it."""
    # Only a thread that never had a window can move to another desktop, and wx
    # gives every thread one. So the script must be importable by a new process.
    with ProcessPoolExecutor(1, get_context("spawn")) as driver:
        return driver.submit(_drive, args, env, script).result()


def _drive[T](args: list[str], env: dict[str, str], script: Callable[[App], T]) -> T:
    name = f"stonereader-{uuid4()}"
    desktop = wintypes.HANDLE(
        _user32.CreateDesktopW(name, None, None, 0, _GENERIC_ALL, None)
    )
    _check(desktop)
    _check(_user32.SetThreadDesktop(desktop))
    app = App()
    # Windows calls this for as long as the hook is set, so it needs a name.
    heard = _WinEvent(app._focused)
    hook = _user32.SetWinEventHook(
        _EVENT_OBJECT_FOCUS, _EVENT_OBJECT_FOCUS, None, heard, 0, 0, 0
    )
    _check(hook)
    process = _start(name, args, env)
    try:
        return script(app)
    finally:
        close = _EnumWindows(
            lambda window, _: _user32.PostMessageW(window, _WM_CLOSE, 0, 0) or 1
        )
        _user32.EnumDesktopWindows(desktop, close, 0)
        if _kernel32.WaitForSingleObject(process.hProcess, 5000):
            _kernel32.TerminateProcess(process.hProcess, 1)
        _user32.UnhookWinEvent(hook)
        _kernel32.CloseHandle(process.hProcess)
        _kernel32.CloseHandle(process.hThread)


def _start(desktop: str, args: list[str], env: dict[str, str]) -> _ProcessInfo:
    startup = _StartupInfo(cb=ctypes.sizeof(_StartupInfo), lpDesktop=desktop)
    process = _ProcessInfo()
    # Windows wants each name once, whatever its case. The last one counts.
    env = {name.upper(): value for name, value in env.items()}
    block = "".join(f"{name}={value}\0" for name, value in sorted(env.items())) + "\0"
    _check(
        _kernel32.CreateProcessW(
            None,
            ctypes.create_unicode_buffer(
                subprocess.list2cmdline([sys.executable, *args])
            ),
            None,
            None,
            False,
            _CREATE_UNICODE_ENVIRONMENT,
            ctypes.create_unicode_buffer(block),
            None,
            ctypes.byref(startup),
            ctypes.byref(process),
        )
    )
    return process


def _text(window: wintypes.HWND, child: int) -> str:
    """Return a list's item, a control's label and value, or a window's title."""
    kind, text = (ctypes.create_unicode_buffer(1000) for _ in range(2))
    _user32.GetClassNameW(window, kind, len(kind))
    if child > 0 and kind.value == "ListBox":
        length = _user32.SendMessageW(window, _LB_GETTEXTLEN, child - 1, None)
        # The row can change before it's copied, and nothing limits the copy.
        text = ctypes.create_unicode_buffer(max(length, 0) + 10_000)
        _user32.SendMessageW(window, _LB_GETTEXT, child - 1, text)
    elif kind.value in ("ComboBox", "Edit", "msctls_trackbar32"):
        # Windows names it after the text before it.
        label = wintypes.HWND(_user32.GetWindow(window, _GW_HWNDPREV))
        _user32.GetWindowTextW(label, text, len(text))
        value = ctypes.create_unicode_buffer(1000)
        _user32.SendMessageW(window, _WM_GETTEXT, len(value), value)
        if kind.value == "msctls_trackbar32":
            value.value = str(_user32.SendMessageW(window, _TBM_GETPOS, 0, None))
        return f"{text.value}: {value.value}"
    else:
        _user32.GetWindowTextW(window, text, len(text))
    return text.value


def _check(result: object) -> None:
    if not result:
        raise ctypes.WinError(ctypes.get_last_error())
