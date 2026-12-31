"""The prototype's windows: a list of games, and one game's plays and details.

Everything here is a stock Windows control that takes focus the normal way, so
the screen reader does its own reading, spelling and braille.
"""

from __future__ import annotations

import ctypes
import logging
import threading
from collections.abc import Callable, Iterable

import wx

from stonereader.prototype.games import Game
from stonereader.prototype.story import Row

logger = logging.getLogger(__name__)

_TITLE = "StoneReader games"
_MARGIN = 8
_SW_RESTORE = 9


class _List(wx.ListBox):
    """A list box that never animates its scrolling.

    Windows animates the first scroll in each list, which holds back the next
    line, and so the screen reader, for almost half a second.
    """

    def __init__(self, parent: wx.Window, rows: list[str]) -> None:
        super().__init__(parent, choices=rows, style=wx.LB_SINGLE)
        self.Bind(wx.EVT_KEY_DOWN, self._on_key)

    def _on_key(self, event: wx.KeyEvent) -> None:
        self.Freeze()
        wx.CallAfter(self._thaw)
        event.Skip()

    def _thaw(self) -> None:
        if self:
            self.Thaw()


class GamesFrame(wx.Frame):
    """Lists the games ``load`` yields. Enter opens one in its own window."""

    def __init__(self, load: Callable[[], Iterable[Game]]) -> None:
        super().__init__(None, title=_TITLE, size=wx.Size(900, 600))
        self._load = load
        self._games: list[Game] = []
        self._loading = 0
        self._one_load = threading.Lock()
        self._waiting = False
        panel = wx.Panel(self)
        label = wx.StaticText(panel, label="&Games")
        self.list = _List(panel, [])
        open_button = wx.Button(panel, label="&Open")
        open_button.SetDefault()
        sizer = wx.BoxSizer(wx.VERTICAL)
        sizer.Add(label, 0, wx.ALL, _MARGIN)
        sizer.Add(self.list, 1, wx.EXPAND | wx.LEFT | wx.RIGHT, _MARGIN)
        sizer.Add(open_button, 0, wx.ALL, _MARGIN)
        panel.SetSizer(sizer)

        _add_menu(
            self,
            "&File",
            ("&Refresh\tF5", self.refresh),
            ("E&xit\tAlt+F4", self.Close),
        )
        open_button.Bind(wx.EVT_BUTTON, lambda _event: self.open_selected())
        self.list.Bind(wx.EVT_LISTBOX_DCLICK, lambda _event: self.open_selected())
        self.list.SetFocus()
        self.refresh()

    def refresh(self) -> None:
        """Read the logs again in the background, listing games as they come."""
        if self._waiting:
            return  # The first game isn't here yet, so nothing is out of date.
        self._waiting = True
        self._games = []
        self._loading += 1
        self._say("Loading games")
        threading.Thread(target=self._work, args=(self._loading,), daemon=True).start()

    def open_selected(self) -> None:
        row = self.list.GetSelection()
        if 0 <= row < len(self._games):
            game = GameFrame(self, self._games[row])
            game.Bind(wx.EVT_CLOSE, self._on_game_closed)
            game.Show()

    def _on_game_closed(self, event: wx.CloseEvent) -> None:
        # Windows gives focus back to this window, but not to the list in it.
        event.Skip()
        wx.CallAfter(lambda: self and self.list.SetFocus())

    def _work(self, loading: int) -> None:
        # Loading saves games too, which two loads mustn't do at once.
        with self._one_load:
            try:
                for game in self._load():
                    if loading != self._loading:
                        return  # A refresh started over.
                    wx.CallAfter(self._add, loading, game)
            except Exception as exc:
                logger.exception("could not load games")
                text = f"Could not load every game: {exc}"
                wx.CallAfter(self._add, loading, Game(text, [Row(text, text)]))
        wx.CallAfter(self._finish, loading)

    def _add(self, loading: int, game: Game) -> None:
        # A game from before a refresh can still be on its way here.
        if not self or loading != self._loading:
            return
        self._waiting = False
        self._games.append(game)
        if len(self._games) == 1:
            self._say(game.title)
        else:
            self.list.Append(game.title)

    def _finish(self, loading: int) -> None:
        if self and loading == self._loading and not self._games:
            self._waiting = False
            self._say("No games found. Hearthstone hasn't kept a log of any")

    def _say(self, only_row: str) -> None:
        self.list.Set([only_row])
        self.list.SetSelection(0)


class GameFrame(wx.Frame):
    """One game: its plays above, and the selected play's details below."""

    def __init__(self, parent: wx.Window | None, game: Game) -> None:
        super().__init__(parent, title=game.title, size=wx.Size(1000, 700))
        self._rows = game.rows
        panel = wx.Panel(self)
        plays_label = wx.StaticText(panel, label="&Plays")
        self.list = _List(panel, [row.text for row in game.rows])
        details_label = wx.StaticText(panel, label="&Details")
        # Unwrapped, so each line reads whole.
        self.details = wx.TextCtrl(
            panel, style=wx.TE_MULTILINE | wx.TE_READONLY | wx.TE_DONTWRAP
        )
        sizer = wx.BoxSizer(wx.VERTICAL)
        for label, control in (
            (plays_label, self.list),
            (details_label, self.details),
        ):
            sizer.Add(label, 0, wx.LEFT | wx.TOP, _MARGIN)
            sizer.Add(control, 1, wx.EXPAND | wx.ALL, _MARGIN)
        panel.SetSizer(sizer)

        self.list.Bind(wx.EVT_LISTBOX, lambda _event: self._show_details())
        self.list.Bind(wx.EVT_KEY_DOWN, self._on_list_key)
        # Page Up and Page Down stay out of the shortcuts, which would take
        # them from the details box too.
        _add_menu(
            self,
            "&Game",
            ("&Next heading (Page Down)", lambda: self.step_heading(1)),
            ("&Previous heading (Page Up)", lambda: self.step_heading(-1)),
            ("&Close\tEsc", self.Close),
        )
        if self._rows:
            self.select(0)
        self.list.SetFocus()

    def select(self, row: int) -> None:
        self.list.Freeze()
        self.list.SetSelection(row)
        self.list.Thaw()
        self._show_details()

    def step_heading(self, step: int) -> None:
        """Move to the next or previous heading, such as a turn."""
        row = self.list.GetSelection() + step
        while 0 <= row < len(self._rows):
            if self._rows[row].heading:
                self.select(row)
                return
            row += step

    def _show_details(self) -> None:
        row = self.list.GetSelection()
        if row != wx.NOT_FOUND:
            self.details.ChangeValue(self._rows[row].details)

    def _on_list_key(self, event: wx.KeyEvent) -> None:
        steps: dict[int, int] = {wx.WXK_PAGEDOWN: 1, wx.WXK_PAGEUP: -1}
        step = steps.get(event.GetKeyCode())
        if step is None or event.HasAnyModifiers():
            event.Skip()
        else:
            self.step_heading(step)


def show_running() -> None:
    """Go to the StoneReader that's already open, or say that there is one."""
    user32 = ctypes.windll.user32
    window = user32.FindWindowW(None, _TITLE)
    if user32.IsIconic(window):
        user32.ShowWindow(window, _SW_RESTORE)
    if not user32.SetForegroundWindow(window):  # Windows can refuse.
        wx.MessageBox("StoneReader is already open.", _TITLE)


def _add_menu(
    frame: wx.Frame, title: str, *items: tuple[str, Callable[[], object]]
) -> None:
    menu = wx.Menu()
    for label, action in items:
        item = menu.Append(wx.ID_ANY, label)
        frame.Bind(wx.EVT_MENU, lambda _event, act=action: act(), item)
    bar = wx.MenuBar()
    bar.Append(menu, title)
    frame.SetMenuBar(bar)
