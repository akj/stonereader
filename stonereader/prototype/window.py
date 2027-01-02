"""The prototype's windows: tabs of games, decks and cards, and what each opens.

Any of them can open the sounds of the card you've selected.

Everything here is a stock Windows control that takes focus the normal way, so
the screen reader does its own reading, spelling and braille.
"""

from __future__ import annotations

import ctypes
import logging
import threading
from bisect import bisect
from collections.abc import Callable, Iterable
from ctypes import wintypes
from dataclasses import dataclass
from datetime import datetime
from math import inf
from pathlib import Path

import wx

from stonereader.prototype import sounds
from stonereader.prototype.cards import CLASSES, COSTS, Cards
from stonereader.prototype.decks import DeckPage, kept_page
from stonereader.prototype.games import GamePage
from stonereader.prototype.kept import Kept
from stonereader.prototype.pages import Card, Page, Row, notice
from stonereader.prototype.replays import KINDS, Replays

logger = logging.getLogger(__name__)

_user32 = ctypes.WinDLL("user32")
_TITLE = "StoneReader"
_MARGIN = 8
_BUSY = "Another program is using the clipboard. Try again."
_SOUNDS = "Card &sounds\tCtrl+L"
# Finding sounds is over sooner than this, except after Hearthstone changes.
_SOON_MS = 300
_SW_RESTORE = 9
_LB_GETCARETINDEX = 0x19F


@dataclass(frozen=True)
class Library:
    """Everything the main window shows. Games take a while, so they stream."""

    decks: list[Page]
    kept: Kept
    replays: Replays
    cards: Cards
    games: Iterable[Page]


class _List(wx.ListBox):
    """A list box that never animates its scrolling.

    Windows animates the first scroll in each list, which holds back the next
    line, and so the screen reader, for almost half a second.
    """

    def __init__(self, parent: wx.Window, rows: list[str]) -> None:
        super().__init__(parent, choices=rows, style=wx.LB_SINGLE)
        self.Bind(wx.EVT_KEY_DOWN, self._on_key)
        self.Bind(wx.EVT_SET_FOCUS, self._on_focus)

    def show(self, rows: list[str]) -> None:
        """Replace the rows and start at the first.

        Selecting a row tells the screen reader that the focus went there. If you
        are somewhere else, that waits until you come here.
        """
        # Otherwise it draws again for each row, and 2,000 take half a second.
        self.Freeze()
        self.Set(rows)
        if rows and self.HasFocus():
            self.SetSelection(0)
        self.Thaw()

    def select(self, row: int) -> None:
        self.Freeze()
        self.SetSelection(row)
        self.Thaw()

    def _on_focus(self, event: wx.FocusEvent) -> None:
        if self.GetSelection() == wx.NOT_FOUND and self.GetCount():
            self.select(0)
        self._catch_up()
        event.Skip()

    def _on_key(self, event: wx.KeyEvent) -> None:
        self.Freeze()
        # Control by itself silences the screen reader, so it can't have a say.
        if event.GetKeyCode() not in (wx.WXK_CONTROL, wx.WXK_SHIFT, wx.WXK_ALT):
            self._catch_up()
        wx.CallAfter(self._thaw)
        event.Skip()

    def _catch_up(self) -> None:
        """Have Windows count from the selected row, and say that one has the focus.

        When a row is put in above yours, Windows moves the selection along, but
        still counts from where it was. Doing this right then would read your row
        out again for each game that loads.
        """
        row = self.GetSelection()
        handle = wintypes.HWND(self.GetHandle())
        if row not in (
            wx.NOT_FOUND,
            _user32.SendMessageW(handle, _LB_GETCARETINDEX, 0, 0),
        ):
            self.select(row)

    def _thaw(self) -> None:
        if self:
            self.Thaw()


class _Rows:
    """Rows above, and the selected row's details below.

    They go straight in your panel. In one of their own, the access keys of
    anything outside it wouldn't work from here.
    """

    def __init__(self, panel: wx.Panel, label: str) -> None:
        self._rows: list[Row] = []
        rows_label = wx.StaticText(panel, label=label)
        self.list = _List(panel, [])
        details_label = wx.StaticText(panel, label="&Details")
        # Unwrapped, so each line reads whole.
        self.details = wx.TextCtrl(
            panel, style=wx.TE_MULTILINE | wx.TE_READONLY | wx.TE_DONTWRAP
        )
        self.sizer = wx.BoxSizer(wx.VERTICAL)
        for text, control in ((rows_label, self.list), (details_label, self.details)):
            self.sizer.Add(text, 0, wx.LEFT | wx.TOP, _MARGIN)
            self.sizer.Add(control, 1, wx.EXPAND | wx.ALL, _MARGIN)
        self.list.Bind(wx.EVT_LISTBOX, lambda _event: self._show_details())
        self.list.Bind(wx.EVT_KEY_DOWN, self._on_key)

    def show(self, rows: list[Row]) -> None:
        self._rows = rows
        self.list.show([row.text for row in rows])
        self._show_details()

    @property
    def cards(self) -> tuple[Card, ...]:
        """Return the cards the selected row is about."""
        row = max(0, self.list.GetSelection())  # None yet means the first.
        return self._rows[row].cards if self._rows else ()

    def step_heading(self, step: int) -> None:
        """Move to the next or previous heading, such as a turn."""
        row = self.list.GetSelection() + step
        while 0 <= row < len(self._rows):
            if self._rows[row].heading:
                self.list.select(row)
                self._show_details()
                return
            row += step

    def _show_details(self) -> None:
        row = max(0, self.list.GetSelection())  # None yet means the first.
        self.details.ChangeValue(self._rows[row].details if self._rows else "")

    def _on_key(self, event: wx.KeyEvent) -> None:
        steps: dict[int, int] = {wx.WXK_PAGEDOWN: 1, wx.WXK_PAGEUP: -1}
        step = steps.get(event.GetKeyCode())
        # A list without headings keeps the usual Page Up and Page Down.
        headed = any(row.heading for row in self._rows)
        if step is None or event.HasAnyModifiers() or not headed:
            event.Skip()
        else:
            self.step_heading(step)


class _Choices(wx.Panel):
    """A list, and a button for the selected row, which Enter presses."""

    def __init__(
        self, parent: wx.Window, label: str, does: str, act: Callable[[], None]
    ) -> None:
        super().__init__(parent)
        text = wx.StaticText(self, label=label)
        self.list = _List(self, [])
        self.button = wx.Button(self, label=does)
        sizer = wx.BoxSizer(wx.VERTICAL)
        sizer.Add(text, 0, wx.ALL, _MARGIN)
        sizer.Add(self.list, 1, wx.EXPAND | wx.LEFT | wx.RIGHT, _MARGIN)
        sizer.Add(self.button, 0, wx.ALL, _MARGIN)
        self.SetSizer(sizer)
        self.button.Bind(wx.EVT_BUTTON, lambda _event: act())
        self.list.Bind(wx.EVT_LISTBOX_DCLICK, lambda _event: act())


class _Pages(_Choices):
    """A list of pages. Enter opens one in its own window.

    They're in the order they come, unless ``order`` gives each a number.
    """

    def __init__(
        self,
        tabs: wx.Notebook,
        label: str,
        rows_label: str,
        order: Callable[[Page], float] = lambda _page: 0,
    ) -> None:
        super().__init__(tabs, label, "&Open", self.open_selected)
        self._tabs = tabs
        self._order = order
        self._pages: list[Page] = []
        self.is_waiting = False
        self._rows_label = rows_label

    def wait(self, meanwhile: str) -> None:
        """Say something until there are pages, or a reason why not."""
        self.say(meanwhile)
        self.is_waiting = True

    def say(self, only_row: str) -> None:
        """Show one line in place of any pages."""
        self._pages = []
        self.is_waiting = False
        self.list.show([only_row])

    def add(self, *pages: Page) -> None:
        for page in pages:
            self.is_waiting = False
            at = bisect(self._pages, self._order(page), key=self._order)
            self._pages.insert(at, page)
            if len(self._pages) == 1:
                self.list.show([page.title])
            else:
                self.list.Insert(page.title, at)

    @property
    def selected(self) -> Page | None:
        row = max(0, self.list.GetSelection())  # None yet means the first.
        return self._pages[row] if row < len(self._pages) else None

    def go_to(self, page: Page) -> None:
        """Show this tab with one page selected, adding it if it's new."""
        if page not in self._pages:
            self.add(page)
        # First, or the focus would pass through another row on the way.
        self.list.select(self._pages.index(page))
        self._tabs.SetSelection(self._tabs.FindPage(self))
        self.list.SetFocus()

    def of_same_file(self, page: Page) -> list[Page]:
        """Return the rows of the file a game is from. There's one at most."""
        if not isinstance(page, GamePage) or page.file is None:
            return []
        games = (each for each in self._pages if isinstance(each, GamePage))
        return [each for each in games if each.file == page.file]

    def remove(self, page: Page) -> None:
        row = self._pages.index(page)
        del self._pages[row]
        self.list.Delete(row)
        if self._pages:
            self.list.select(min(row, len(self._pages) - 1))
        else:
            self.say("None left")

    def open_selected(self) -> None:
        if page := self.selected:
            _open(PageFrame(self._tabs, page, self._rows_label), self._tabs)


class _Search(wx.Panel):
    """A box and two filters to look cards up with, and the cards found."""

    def __init__(self, parent: wx.Window) -> None:
        super().__init__(parent)
        self._cards: Cards | None = None
        # What to look for once there are cards to look in.
        self._waiting = "", "", ""
        words_label = wx.StaticText(
            self, label="&Look up cards by name or text, then Enter"
        )
        self.words = wx.TextCtrl(self, style=wx.TE_PROCESS_ENTER)
        class_label = wx.StaticText(self, label="&Class")
        self._class = wx.Choice(self, choices=["Any class", *CLASSES])
        cost_label = wx.StaticText(self, label="&Mana cost")
        self._cost = wx.Choice(self, choices=["Any cost", *COSTS])
        self._found = _Rows(self, "Cards f&ound")
        above = wx.FlexGridSizer(3, _MARGIN, _MARGIN)
        above.AddGrowableCol(0)
        for label in (words_label, class_label, cost_label):
            above.Add(label)
        above.Add(self.words, 0, wx.EXPAND)
        for choice in (self._class, self._cost):
            choice.SetSelection(0)
            above.Add(choice)
        sizer = wx.BoxSizer(wx.VERTICAL)
        sizer.Add(above, 0, wx.EXPAND | wx.ALL, _MARGIN)
        sizer.Add(self._found.sizer, 1, wx.EXPAND)
        self.SetSizer(sizer)
        self.words.Bind(wx.EVT_TEXT_ENTER, lambda _event: self._search())
        self.Bind(wx.EVT_CHOICE, lambda _event: self._look_up())

    @property
    def selected(self) -> tuple[Card, ...]:
        return self._found.cards

    def use(self, cards: Cards) -> None:
        """Search these cards from now on, starting with any search in waiting."""
        if self._cards and not cards:
            return  # The old ones are better than none.
        self._cards = cards
        if any(self._waiting):
            # You may have gone to another tab since, so leave the focus be.
            self._found.show(self._find(*self._waiting))
        if cards:
            self._waiting = "", "", ""

    def give_up(self) -> None:
        """Stop waiting for cards that couldn't be loaded."""
        if self._cards is None:
            self.use(Cards([]))

    def _search(self) -> None:
        """Look cards up and go to them, if there's anything to look for."""
        if any(self._sought()):
            # Going there first keeps the first card from being read twice.
            self._found.list.Clear()
            self._found.list.SetFocus()
            self._look_up()

    def _look_up(self) -> None:
        sought = self._sought()
        if not self._cards:
            self._waiting = sought
        self._found.show(self._find(*sought))

    def _sought(self) -> tuple[str, str, str]:
        """Return the words, class and cost to look for, each "" if it's any."""
        card_class, cost = (
            choice.GetStringSelection() if choice.GetSelection() > 0 else ""
            for choice in (self._class, self._cost)
        )
        return self.words.GetValue().strip(), card_class, cost

    def _find(self, words: str, card_class: str, cost: str) -> list[Row]:
        if not (words or card_class or cost):
            return []
        if self._cards is None:
            return notice("Loading cards").rows
        if not self._cards:
            return notice("StoneReader couldn't download the card data").rows
        found = self._cards.search(words, *filter(None, (card_class, cost)))
        # Such as "No Mage cards that cost 3 mana match dragon".
        costing = cost and f"that cost {cost}"
        matching = words and f"match {words}"
        none = " ".join(filter(None, ("No", card_class, "cards", costing, matching)))
        return found or notice(none).rows


class MainFrame(wx.Frame):
    """Your games, your decks and every card, a tab each."""

    def __init__(
        self, load: Callable[[], Library], settings: Callable[[], None]
    ) -> None:
        super().__init__(None, title=_TITLE, size=wx.Size(900, 600))
        # What the last load found, for the keys that work during a game.
        self.library: Library | None = None
        self._load = load
        self._loading = 0
        self._one_load = threading.Lock()
        self._over_game: PageFrame | None = None
        self._tabs = wx.Notebook(self)
        self.games = _Pages(self._tabs, "&Games", "&Plays", _newest_first)
        self.decks = _Pages(self._tabs, "&Decks", "&Contents")
        self.cards = _Search(self._tabs)
        self._tabs.AddPage(self.games, "Games")
        self._tabs.AddPage(self.decks, "Decks")
        self._tabs.AddPage(self.cards, "Cards")
        self._tabs.Bind(wx.EVT_NOTEBOOK_PAGE_CHANGED, self._on_tab)
        _add_menu(
            self,
            "&File",
            ("&Open replay files...\tCtrl+O", self._open_files),
            ("&Refresh\tF5", self.refresh),
            (_SOUNDS, self._open_sounds),
            ("Se&ttings...", settings),
            ("E&xit\tAlt+F4", self.Close),
        )
        menu = _add_menu(
            self,
            "&Edit",
            ("&Copy deck code\tCtrl+C", self._copy_code),
            ("&Paste deck code\tCtrl+V", self._paste_code),
            ("&Remove\tDel", self._remove),
        )
        # You can paste a deck from any tab.
        self._copy_item, _paste_item, self._remove_item = menu.MenuItems
        self._enable_items()
        self.games.button.SetDefault()
        self.games.list.SetFocus()
        self.refresh()

    def add_help(self, title: str, page: Callable[[], Page]) -> None:
        """Offer a page in the Help menu, made fresh each time it's opened."""

        def show() -> None:
            _open(PageFrame(self._tabs, page(), "&Keys"), self._tabs)

        _add_menu(self, "&Help", (title, show))

    def show_over_game(self, page: Page) -> bool:
        """Open a page in front of the game, which closing it goes back to.

        Return whether Windows let it come to the front.
        """
        game = _user32.GetForegroundWindow()
        if self._over_game:
            self._over_game.Destroy()  # It's from earlier in the game.
        frame = self._over_game = PageFrame(self, page, "&Cards")

        def on_close(event: wx.CloseEvent) -> None:
            event.Skip()
            if frame.IsActive():
                _go_to(game)

        frame.Bind(wx.EVT_CLOSE, on_close)
        frame.Show()
        return _go_to(frame.GetHandle())

    def refresh(self) -> None:
        """Load again, unless the first game isn't here yet. Then nothing is old."""
        if not self.games.is_waiting:
            self.reload()

    def reload(self) -> None:
        """Read everything again in the background, listing games as they come."""
        self._loading += 1
        self.games.wait("Loading games")
        self.decks.wait("Loading decks")
        threading.Thread(target=self._work, args=(self._loading,), daemon=True).start()

    def _open_sounds(self) -> None:
        tab = self._tabs.GetCurrentPage()
        cards = tab.selected if isinstance(tab, _Search) else ()
        _open(_SoundsFrame(self._tabs, cards), self._tabs)

    def _on_tab(self, event: wx.BookCtrlEvent) -> None:
        event.Skip()
        tab = self._tabs.GetPage(event.GetSelection())
        opens = tab.button if isinstance(tab, _Pages) else None
        self.SetDefaultItem(opens)  # pyright: ignore[reportArgumentType]
        self._enable_items()

    def _enable_items(self) -> None:
        tab = self._tabs.GetCurrentPage()
        self._copy_item.Enable(tab is self.decks)
        self._remove_item.Enable(tab is not self.cards)

    def _copy_code(self) -> None:
        page = self.decks.selected
        if not isinstance(page, DeckPage):
            _say("Choose a deck to copy its code.")
        # Hearthstone names the deck it makes from this.
        elif not _copy(f"### {page.deck.name}\n{page.deck.code}"):
            _say(_BUSY)

    def _paste_code(self) -> None:
        if self.library is None or self.decks.is_waiting:
            _say("Your decks are still loading.")
            return
        text = _copied()
        if text is None:
            _say(_BUSY)
            return
        try:
            deck = self.library.kept.add(text)
        except Exception as exc:
            logger.exception("could not keep a deck")
            _say(f"StoneReader could not keep this deck: {exc}")
            return
        if deck is None:
            _say("There's no deck code on the clipboard.")
        else:
            self.decks.go_to(kept_page(deck, self.library.cards))

    def _remove(self) -> None:
        tab = self.decks if self._tabs.GetCurrentPage() is self.decks else self.games
        match tab.selected:
            case DeckPage(is_kept=True) as page:
                question = f"Remove {page.deck.name}? StoneReader has no other copy."
            case GamePage(file=Path()) as page:
                question = "Remove this game? StoneReader deletes its copy of the file."
            case _:
                _say(
                    "You can remove decks you pasted and games you opened from a file."
                )
                return
        if self.library is None or not _asks(question):
            return
        try:
            if isinstance(page, DeckPage):
                self.library.kept.remove(page.deck)
            elif page.file:
                self.library.replays.remove(page.file)
        except Exception as exc:
            logger.exception("could not remove %s", page.title)
            _say(f"StoneReader could not remove this: {exc}")
        else:
            tab.remove(page)

    def _open_files(self) -> None:
        if self.library is None:
            _say("StoneReader is still loading.")
        elif paths := _choose_files(self):
            args = paths, self.library
            threading.Thread(target=self._read_files, args=args, daemon=True).start()

    def _read_files(self, paths: list[Path], library: Library) -> None:
        opened: list[GamePage] = []
        problems = []
        for path in paths:
            try:
                opened.append(library.replays.open(path, library.cards))
            except ValueError:
                problems.append(
                    f"StoneReader found no game it can read in {path.name}."
                )
            except Exception as exc:
                logger.exception("could not open %s", path)
                problems.append(f"StoneReader could not open {path.name}: {exc}.")
        wx.CallAfter(self._show_opened, opened, problems)

    def _show_opened(self, opened: list[GamePage], problems: list[str]) -> None:
        if not self:
            return
        # You may have removed one while the rest were being read.
        opened = [page for page in opened if not _is_removed(page)]
        for page in opened:
            # It may have a row already, or one that says it couldn't be read.
            rows = self.games.of_same_file(page)
            if rows != [page]:
                for old in rows:
                    self.games.remove(old)
                self.games.add(page)
        if opened:
            self.games.go_to(opened[0])
        if problems:
            _say("\n".join(problems))
        elif len(opened) == 1:
            self.games.open_selected()

    def _work(self, loading: int) -> None:
        # Loading saves games too, which two loads mustn't do at once.
        with self._one_load:
            try:
                library = self._load()
                wx.CallAfter(self._show, loading, library)
                for game in library.games:
                    if loading != self._loading:
                        return  # A refresh started over.
                    wx.CallAfter(self._add, loading, game)
            except Exception as exc:
                logger.exception("could not load everything")
                problem = f"Could not load everything: {exc}"
                wx.CallAfter(self._add, loading, notice(problem))
        wx.CallAfter(self._finish, loading)

    def _show(self, loading: int, library: Library) -> None:
        # What was read before a refresh can still be on its way here.
        if self and loading == self._loading:
            self.library = library
            self.cards.use(library.cards)
            if library.decks:
                self.decks.add(*library.decks)
            else:
                self.decks.say("No decks found. Hearthstone lists them as you log in")

    def _add(self, loading: int, game: Page) -> None:
        if not self or loading != self._loading or _is_removed(game):
            return
        # A file you've opened since has a newer row.
        if not self.games.of_same_file(game):
            self.games.add(game)

    def _finish(self, loading: int) -> None:
        """Say so when a list never got anything."""
        if self and loading == self._loading:
            if self.games.is_waiting:
                self.games.say("No games found. Hearthstone hasn't kept a log of any")
            if self.decks.is_waiting:
                self.decks.say("The decks couldn't be loaded")
            self.cards.give_up()


class PageFrame(wx.Frame):
    """One page, such as a game: its rows above, and details below."""

    def __init__(self, parent: wx.Window | None, page: Page, label: str) -> None:
        super().__init__(parent, title=page.title, size=wx.Size(1000, 700))
        self._panel = wx.Panel(self)
        self.rows = _Rows(self._panel, label)
        self._panel.SetSizer(self.rows.sizer)
        # Page Up and Page Down stay out of the shortcuts, which would take
        # them from the details box too.
        _add_menu(
            self,
            "&Go",
            ("&Next heading (Page Down)", lambda: self.rows.step_heading(1)),
            ("&Previous heading (Page Up)", lambda: self.rows.step_heading(-1)),
            (_SOUNDS, self._open_sounds),
            ("&Close\tEsc", self.Close),
        )
        self.rows.show(page.rows)
        self.rows.list.SetFocus()

    def _open_sounds(self) -> None:
        _open(_SoundsFrame(self, self.rows.cards), self._panel)


class _SoundsFrame(wx.Frame):
    """The sounds of a row's cards. Enter plays one, and closing this stops it."""

    # Only one sound plays at a time, whichever of these windows it's from.
    _last_asked = 0

    def __init__(self, parent: wx.Window, cards: tuple[Card, ...]) -> None:
        title = f"Sounds of {len(cards)} cards" if len(cards) > 1 else "Sounds"
        if len(cards) == 1:
            title = f"{cards[0].name} sounds"
        super().__init__(parent, title=title, size=wx.Size(600, 400))
        self._sounds: list[sounds.Sound] = []
        self._asked: int | None = None
        self._closed = threading.Event()
        self._choices = _Choices(self, "&Sounds", "&Play", self._play)
        _add_menu(self, "&Go", ("&Close\tEsc", self.Close))
        self.Bind(wx.EVT_CLOSE, self._on_end)
        # A window goes without being closed when the one it's from does.
        self.Bind(wx.EVT_WINDOW_DESTROY, self._on_end)
        self._choices.button.SetDefault()
        self._choices.list.SetFocus()
        threading.Thread(target=self._find, args=(cards,), daemon=True).start()
        wx.CallLater(_SOON_MS, self._say_finding)

    def _find(self, cards: tuple[Card, ...]) -> None:
        try:
            found = sounds.find(cards, self._closed)
        except Exception as exc:
            logger.exception("could not find sounds")
            problem = f"StoneReader couldn't read Hearthstone's sounds: {exc}"
            found = [sounds.Sound(problem)]
        wx.CallAfter(self._show, found)
        if any(sound.clip for sound in found):
            try:
                sounds.warm_up()
            except Exception:  # Playing one will fail too, and say so.
                logger.exception("could not load what decodes sounds")

    def _say_finding(self) -> None:
        if self and not self._sounds:
            self._choices.list.show(["Finding the sounds. This can take a while"])

    def _show(self, found: list[sounds.Sound]) -> None:
        if self:
            self._sounds = found
            self._choices.list.show([sound.text for sound in found])

    def _play(self) -> None:
        row = max(0, self._choices.list.GetSelection())  # None yet means the first.
        if row < len(self._sounds) and self._sounds[row].clip:
            sounds.stop()  # Even if the next one takes a while, or fails.
            self._asked = _SoundsFrame._last_asked = _SoundsFrame._last_asked + 1
            args = self._asked, self._sounds[row]
            threading.Thread(target=self._decode, args=args, daemon=True).start()

    def _decode(self, asked: int, sound: sounds.Sound) -> None:
        try:
            wav = sounds.decode(sound)
        except Exception as exc:
            logger.exception("could not decode %s", sound.clip)
            wx.CallAfter(self._say_silent, asked, exc)
        else:
            wx.CallAfter(self._hear, asked, wav)

    def _is_wanted(self, asked: int) -> bool:
        """Return whether you've neither gone on to another sound nor closed this."""
        return asked == self._last_asked and not self._closed.is_set()

    def _hear(self, asked: int, wav: bytes) -> None:
        if self._is_wanted(asked):
            try:
                sounds.play(wav)
            except OSError as exc:
                self._say_silent(asked, exc)

    def _say_silent(self, asked: int, why: Exception) -> None:
        if self._is_wanted(asked):
            text = f"StoneReader couldn't play this sound: {why}"
            wx.MessageBox(text, _TITLE, parent=self)

    def _on_end(self, event: wx.Event) -> None:
        event.Skip()
        if not self._closed.is_set():
            self._closed.set()
            if self._asked == self._last_asked:
                sounds.stop()


def _open(frame: wx.Frame, back: wx.Notebook | wx.Panel) -> None:
    """Show a window, and go back to where you were when it closes."""

    def go_back() -> None:
        # Windows gives focus back to the window, but not to anything in it.
        # Another tab may be showing by now.
        if back:
            page = back.GetCurrentPage() if isinstance(back, wx.Notebook) else back
            page.SetFocus()

    def on_close(event: wx.CloseEvent) -> None:
        event.Skip()
        wx.CallAfter(go_back)

    frame.Bind(wx.EVT_CLOSE, on_close)
    frame.Show()


def show_running() -> None:
    """Go to the StoneReader that's already open, or say that there is one."""
    if not _go_to(_user32.FindWindowW(None, _TITLE)):
        _say("StoneReader is already open.")


def _newest_first(page: Page) -> float:
    """Order games by when they were played, after anything that isn't a game."""
    if not isinstance(page, GamePage):
        return -inf
    return -(page.started - datetime.min).total_seconds()


def _is_removed(page: Page) -> bool:
    """Return whether you've removed a game since its file was read."""
    return (
        isinstance(page, GamePage) and page.file is not None and not page.file.exists()
    )


def _choose_files(parent: wx.Window) -> list[Path]:
    kinds = ";".join(KINDS)
    style = wx.FD_OPEN | wx.FD_FILE_MUST_EXIST | wx.FD_MULTIPLE
    with wx.FileDialog(
        parent, "Open replay files", wildcard=f"Replay files|{kinds}", style=style
    ) as dialog:
        chosen = dialog.ShowModal() == wx.ID_OK
        return [Path(path) for path in dialog.GetPaths()] if chosen else []


def _say(text: str) -> None:
    wx.MessageBox(text, _TITLE)


def _asks(question: str) -> bool:
    """Ask before something that can't be undone, so Enter alone means no."""
    return wx.MessageBox(question, _TITLE, wx.YES_NO | wx.NO_DEFAULT) == wx.YES


def _copy(text: str) -> bool:
    """Put a text on the clipboard, unless another program is using it."""
    _quiet = wx.LogNull()  # wx would show an error of its own.
    wx.TheClipboard.Open()
    try:
        return wx.TheClipboard.SetData(wx.TextDataObject(text))
    finally:
        wx.TheClipboard.Flush()  # So it outlives StoneReader.
        wx.TheClipboard.Close()


def _copied() -> str | None:
    """Return the text on the clipboard, or None if another program is using it."""
    _quiet = wx.LogNull()
    text = wx.TextDataObject()
    wx.TheClipboard.Open()
    is_read = wx.TheClipboard.GetData(text)
    wx.TheClipboard.Close()
    has_text = wx.TheClipboard.IsSupported(wx.DataFormat(wx.DF_UNICODETEXT))
    return None if has_text and not is_read else text.GetText()


def _go_to(window: int) -> bool:
    """Bring a window to the front, unless Windows refuses."""
    if _user32.IsIconic(window):
        _user32.ShowWindow(window, _SW_RESTORE)
    return bool(_user32.SetForegroundWindow(window))


def _add_menu(
    frame: wx.Frame, title: str, *items: tuple[str, Callable[[], object]]
) -> wx.Menu:
    menu = wx.Menu()
    for label, action in items:
        item = menu.Append(wx.ID_ANY, label)
        frame.Bind(wx.EVT_MENU, lambda _event, act=action: act(), item)
    if frame.GetMenuBar() is None:
        frame.SetMenuBar(wx.MenuBar())
    frame.GetMenuBar().Append(menu, title)
    return menu
