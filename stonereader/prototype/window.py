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
from functools import partial
from math import inf
from pathlib import Path

import wx

from stonereader import __version__
from stonereader.prototype import sounds, updates
from stonereader.prototype.cards import CLASSES, COSTS, Cards, Search
from stonereader.prototype.decks import DeckPage, copied_page, kept_page
from stonereader.prototype.games import GamePage, Result
from stonereader.prototype.kept import Kept, find_deck
from stonereader.prototype.logs import Deck
from stonereader.prototype.pages import Card, Page, Row, notice
from stonereader.prototype.records import Records
from stonereader.prototype.replays import KINDS, Replays
from stonereader.prototype.updates import Update

logger = logging.getLogger(__name__)

_user32, _kernel32 = ctypes.WinDLL("user32"), ctypes.WinDLL("kernel32")
_TITLE = "StoneReader"
# What the main window is known by, as its title can change.
_MARK = "StoneReader's main window"
NOT_READY = "StoneReader isn't ready yet"
_MARGIN = 8
_BUSY = "Another program is using the clipboard. Try again."
_SOUNDS = "Card &sounds\tCtrl+L"
_UPDATES = "Check for &updates"
# Finding sounds is over sooner than this, except after Hearthstone changes.
_SOON_MS = 300
_SW_RESTORE = 9
_LB_GETCARETINDEX = 0x19F


@dataclass(frozen=True)
class Library:
    """Everything the main window shows. Games take a while, so they stream."""

    records: Records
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
    def selected(self) -> Row | None:
        row = max(0, self.list.GetSelection())  # None yet means the first.
        return self._rows[row] if self._rows else None

    @property
    def cards(self) -> tuple[Card, ...]:
        """Return the cards the selected row is about."""
        return self.selected.cards if self.selected else ()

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
        self.details.ChangeValue(self.selected.details if self.selected else "")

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
        parent: wx.Window,
        label: str,
        rows_label: str,
        order: Callable[[Page], float] = lambda _page: 0,
    ) -> None:
        super().__init__(parent, label, "&Open", self.open_selected)
        # You may be on another tab by the time a page closes.
        self._back = parent if isinstance(parent, wx.Notebook) else self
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

    def fill(
        self,
        read: Callable[[], Iterable[Page]],
        is_wanted: Callable[[], bool],
        none: str,
        check: Callable[[Page], Page] = lambda page: page,
    ) -> None:
        """List pages as they're read, which another thread does until they aren't wanted.

        ``none`` is what to say if there weren't any. ``check`` can change a page on
        the window's own thread, just before it's listed.
        """

        def add(page: Page) -> None:
            # What was read before can still be on its way here. And a file you've
            # opened since has a newer row.
            if is_wanted() and not _is_removed(page) and not self.of_same_file(page):
                self.add(check(page))

        def finish() -> None:
            if is_wanted() and self.is_waiting:
                self.say(none)

        try:
            for page in read():
                if not is_wanted():
                    return
                wx.CallAfter(add, page)
        except Exception as exc:
            logger.exception("could not load everything")
            wx.CallAfter(add, notice(f"Could not load everything: {exc}"))
        wx.CallAfter(finish)

    @property
    def selected(self) -> Page | None:
        row = max(0, self.list.GetSelection())  # None yet means the first.
        return self._pages[row] if row < len(self._pages) else None

    def go_to(self, page: Page) -> None:
        """Show this tab with one of its pages selected."""
        # First, or the focus would pass through another row on the way.
        self.list.select(self._pages.index(page))
        if isinstance(self._back, wx.Notebook):
            self._back.SetSelection(self._back.FindPage(self))
        self.list.SetFocus()

    def of_same_file(self, page: Page) -> list[Page]:
        """Return the rows of the file a game is from. There's one at most."""
        if not isinstance(page, GamePage) or page.file is None:
            return []
        games = (each for each in self._pages if isinstance(each, GamePage))
        return [each for each in games if each.file == page.file]

    def has(self, page: Page) -> bool:
        return page in self._pages

    def has_another(self, page: DeckPage) -> bool:
        """Return whether the same deck is listed twice, whatever it's called."""
        decks = (each.deck for each in self._pages if isinstance(each, DeckPage))
        return sum(deck.code == page.deck.code for deck in decks) > 1

    def replace(self, page: Page, new: Page) -> None:
        """Put a page where another is."""
        row = self._pages.index(page)
        self._pages[row] = new
        # If you're on it, you stay there and hear it. A list that's showing would
        # say so even without the focus.
        if new.title != page.title:
            self.list.SetString(row, new.title)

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
            _open(PageFrame(self._back, page, self._rows_label), self._back)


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

    def start(self, search: Search) -> None:
        """Search for some words, and select them so that typing replaces them."""
        self._cards = search.cards
        self.words.ChangeValue(search.words)
        self.words.SelectAll()
        self._look_up()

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
        _user32.SetPropW(self.GetHandle(), _MARK, 1)
        # How often it looked for an update, and which of those the title is from.
        self._looked = self._found = 0
        # What the last load found, for the keys that work in other programs.
        self.library: Library | None = None
        self._load = load
        self._loading = 0
        self._one_load = threading.Lock()
        # What a hotkey opened last, and the window you were in before.
        self._in_front: wx.Frame | None = None
        self._came_from = 0
        # As it's in the Decks tab, where it goes when your record changes.
        self._all_decks = Page("All decks", [])
        self._tabs = wx.Notebook(self)
        self.games = _Pages(self._tabs, "&Games", "&Plays", _newest_first)
        self.decks = _Pages(self._tabs, "&Decks", "&Contents", _all_decks_first)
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
        self._count_item = menu.AppendCheckItem(wx.ID_ANY, "Count as &yours\tCtrl+Y")
        self.Bind(wx.EVT_MENU, lambda _event: self._count(), self._count_item)
        self.Bind(wx.EVT_MENU_OPEN, self._on_menu)
        self._enable_items()
        self.games.button.SetDefault()
        self.games.list.SetFocus()
        self.refresh()

    def add_help(self, title: str, page: Callable[[], Page]) -> None:
        """Offer a page in the Help menu, made fresh each time it's opened.

        Updates are there too.
        """

        def show() -> None:
            _open(PageFrame(self._tabs, page(), "&Keys"), self._tabs)

        menu = _add_menu(
            self, "&Help", (title, show), (_UPDATES, self._check_for_updates)
        )
        self._update_item = menu.MenuItems[-1]

    def look_for_update(self, is_asked: bool = False) -> None:
        """Have the title say so if there's a newer version.

        Only if you asked does anything else say what came of it.
        """
        self._looked += 1
        args = self._looked, is_asked
        threading.Thread(target=self._find_update, args=args, daemon=True).start()

    def _check_for_updates(self) -> None:
        """Look for a newer version, and say what came of it."""
        if updates.is_installed():
            self._show_busy("Checking for updates")
            self.look_for_update(is_asked=True)
        else:
            _say(
                "This StoneReader runs from its source code, so it can't update itself. "
                "Only an installed one can."
            )

    def _show_busy(self, doing: str = "") -> None:
        """Have the menu say what's going on, in place of offering to check."""
        self._update_item.SetItemLabel(doing or _UPDATES)
        self._update_item.Enable(not doing)

    def _find_update(self, number: int, is_asked: bool) -> None:
        try:
            update = updates.find()
        except Exception as exc:  # A dropped connection has many names.
            logger.warning("could not check for updates: %r", exc)
            if is_asked:
                text = f"StoneReader couldn't check for updates: {exc}"
                wx.CallAfter(self._answer, text)
        else:
            wx.CallAfter(self._show_update, update, number, is_asked)

    def _show_update(self, update: Update | None, number: int, is_asked: bool) -> None:
        """Say what was found in the title. If you asked, offer it or answer too.

        A screen reader says the title each time you come to the window, but not when
        it changes.
        """
        if not self:
            return
        if number > self._found:  # A slow one takes nothing back.
            self._found = number
            news = f", version {update.version} is available" if update else ""
            self.SetTitle(_TITLE + news)
        if is_asked and update:
            self._when_free(partial(self._offer, update))
        elif is_asked:
            self._answer(f"You have the newest StoneReader, {__version__}.")

    def _offer(self, update: Update) -> None:
        question = (
            f"StoneReader {update.version} is available. You have {__version__}. "
            "Download and install it? That can take a few minutes. StoneReader then "
            "closes, and opens again once the new version is installed."
        )
        self._show_busy()
        if _asks(question) and self:
            self._show_busy(f"Downloading StoneReader {update.version}")
            args = (update,)
            threading.Thread(target=self._download, args=args, daemon=True).start()

    def _download(self, update: Update) -> None:
        try:
            installer = updates.download(update)
        except Exception as exc:
            logger.exception("could not download an update")
            wx.CallAfter(self._answer, f"StoneReader couldn't update itself: {exc}")
        else:
            wx.CallAfter(self._when_free, partial(self._install, installer))

    def _install(self, installer: Path) -> None:
        """Make way for the new version."""
        try:
            updates.install(installer)
        except OSError as exc:
            logger.exception("could not start an installer")
            self._answer(f"StoneReader couldn't update itself: {exc}")
        else:
            self.Close(force=True)

    def _answer(self, text: str) -> None:
        """Say how it ended, and offer to check again."""

        def answer() -> None:
            self._show_busy()
            _say(text)

        self._when_free(answer)

    def _when_free(self, act: Callable[[], None]) -> None:
        """Do something about an update once you have no dialog open.

        It could take the focus from one, or close it. Nothing happens if you close
        StoneReader first.
        """
        if not self:
            return
        # The settings disable this window. Windows' own only disable the one they're from.
        if self.IsEnabled() and not _has_dialog(self):
            act()
        else:
            wx.CallLater(_SOON_MS, self._when_free, act)

    def look_up(self) -> str | Page | Search:
        """Return the card or deck you copied, or an empty search for anything else."""
        if self.library is None:
            return NOT_READY
        text = _copied()
        if text is None:
            return _BUSY
        if deck := find_deck(text):
            return copied_page(deck, self.library.kept, self.library.cards)
        return Search(self.library.cards, self.library.cards.named(text))

    def show_in_front(self, what: Page | Search) -> str:
        """Open something in front of where you are, which closing it goes back to.

        It replaces what this opened before. Return what's in the way, if anything is.
        """
        if _has_dialog(self):
            return "StoneReader has a message or a dialog open. Close that first"
        before, now = self._in_front, _user32.GetForegroundWindow()
        # From what it opened before, you still go back to the same place.
        if not _is_from(before, now):
            self._came_from = now
        frame = self._in_front = self._frame_for(what)

        def on_close(event: wx.CloseEvent) -> None:
            event.Skip()
            if frame.IsActive():
                _go_to(self._came_from)

        frame.Bind(wx.EVT_CLOSE, on_close)
        frame.Show()
        is_in_front = _go_to(frame.GetHandle())
        if before:
            before.Destroy()
        return "" if is_in_front else "Windows kept StoneReader in the background"

    def _frame_for(self, what: Page | Search) -> wx.Frame:
        match what:
            case Search():
                return _SearchFrame(self, what)
            case DeckPage(deck=deck, is_kept=False):
                return PageFrame(self, what, "&Cards", partial(self._keep, deck))
            case _:
                return PageFrame(self, what, "&Cards")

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
        self._count_item.Enable(tab is self.games)

    def _on_menu(self, event: wx.MenuEvent) -> None:
        event.Skip()
        page = self.games.selected if self._count_item.IsEnabled() else None
        self._count_item.Check(isinstance(page, GamePage) and page.is_counted)

    def _copy_code(self) -> None:
        page = self.decks.selected
        if not isinstance(page, DeckPage):
            _say("Choose a deck to copy its code.")
        # Hearthstone names the deck it makes from this.
        elif not _copy(f"### {page.deck.name}\n{page.deck.code}"):
            _say(_BUSY)

    def _paste_code(self) -> None:
        text = _copied()
        if text is None:
            _say(_BUSY)
        elif deck := find_deck(text):
            if page := self._keep(deck, self):
                self.decks.go_to(page)
        else:
            _say("There's no deck code on the clipboard.")

    def _keep(self, deck: Deck, window: wx.Window) -> DeckPage | None:
        """Keep a deck and list it, or say why not in the window you're in."""
        if self.library is None or self.decks.is_waiting:
            _say("Your decks are still loading.", window)
            return None
        try:
            page = kept_page(self.library.kept.add(deck), self.library.cards)
        except Exception as exc:
            logger.exception("could not keep a deck")
            _say(f"StoneReader could not keep this deck: {exc}", window)
            return None
        if not self.decks.has(page):
            self.decks.add(page)
        return page

    def _remove(self) -> None:
        tab = self.decks if self._tabs.GetCurrentPage() is self.decks else self.games
        match tab.selected:
            case DeckPage(is_kept=True) as page:
                question = f"Remove {page.deck.name}?"
                if not self.decks.has_another(page):
                    question += " StoneReader has no other copy."
            case GamePage(file=Path()) as page:
                question = "Remove this game? StoneReader deletes its copy of the file."
            case _:
                _say("You can remove decks you kept and games you opened from a file.")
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
            tab.list.SetFocus()  # So you're on the row you hear, even from the button.
            if tab is self.games:
                self._update_record()

    def _count(self) -> None:
        """Count a game from a file as yours, or stop counting it."""
        match self.games.selected:
            case GamePage(file=Path() as file, is_counted=True) as page:
                result = None  # Even if it was damaged since.
            case GamePage(file=Path() as file, result=Result() as result) as page:
                pass
            case _:
                _say(
                    "You can count Ranked and Casual games you opened from a file, if "
                    "they were won or lost and you didn't just watch. Your own games "
                    "count by themselves."
                )
                return
        if self.library is None:
            return
        try:
            self.library.replays.count(file, result)
        except Exception as exc:
            logger.exception("could not count %s", page.title)
            _say(f"StoneReader could not save this: {exc}")
        else:
            # So you hear what it says now, even from the button.
            self.games.list.SetFocus()
            self.games.replace(page, self.library.records.check(page))
            self._update_record()

    def _update_record(self) -> None:
        """Show your record with all decks as it is now."""
        if self.library is None or self.decks.is_waiting:
            return
        before, self._all_decks = self._all_decks, self.library.records.all_decks()
        if self.decks.has(before):
            self.decks.replace(before, self._all_decks)
        elif self._all_decks.rows[0].games:
            self.decks.add(self._all_decks)

    def _check(self, page: Page) -> Page:
        """Say whether a game counts that was read in the background."""
        if self.library and isinstance(page, GamePage):
            return self.library.records.check(page)
        return page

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
        if not self or self.library is None:
            return
        # You may have removed or counted one while the rest were being read.
        check = self.library.records.check
        opened = [check(page) for page in opened if not _is_removed(page)]
        for page in opened:
            # It may have a row already, or one that says it couldn't be read.
            rows = self.games.of_same_file(page)
            if rows != [page]:
                for old in rows:
                    self.games.remove(old)
                self.games.add(page)
        if opened:
            self.games.go_to(opened[0])
            self._update_record()  # One you counted may have been gone.
        if problems:
            _say("\n".join(problems))
        elif len(opened) == 1:
            self.games.open_selected()

    def _work(self, loading: int) -> None:
        # Loading saves games too, which two loads mustn't do at once.
        with self._one_load:
            self.games.fill(
                partial(self._read, loading),
                lambda: bool(self) and loading == self._loading,  # Until a refresh.
                "No games found. Hearthstone hasn't kept a log of any",
                self._check,
            )
        wx.CallAfter(self._finish, loading)

    def _read(self, loading: int) -> Iterable[Page]:
        library = self._load()
        wx.CallAfter(self._show, loading, library)
        return library.games

    def _show(self, loading: int, library: Library) -> None:
        # What was read before a refresh can still be on its way here.
        if self and loading == self._loading:
            self.library = library
            self.cards.use(library.cards)
            self._all_decks = library.records.all_decks()
            if library.decks or self._all_decks.rows[0].games:
                self.decks.add(self._all_decks, *library.decks)
            else:
                self.decks.say("No decks found. Hearthstone lists them as you log in")

    def _finish(self, loading: int) -> None:
        """Correct your record, and say so when the other tabs never got anything."""
        if self and loading == self._loading:
            self._update_record()
            if self.decks.is_waiting:
                self.decks.say("The decks couldn't be loaded")
            self.cards.give_up()


class PageFrame(wx.Frame):
    """One page, such as a game: its rows above, and details below.

    With ``keep``, a button does that, and then closes this if it returns anything.
    """

    def __init__(
        self,
        parent: wx.Window | None,
        page: Page,
        label: str,
        keep: Callable[[wx.Window], object] | None = None,
    ) -> None:
        super().__init__(parent, title=page.title, size=wx.Size(1000, 700))
        self._panel = wx.Panel(self)
        self.rows = _Rows(self._panel, label)
        if keep:
            button = wx.Button(self._panel, label="&Keep this deck")
            button.Bind(wx.EVT_BUTTON, lambda _event: keep(self) and self.Close())
            self.rows.sizer.Add(button, 0, wx.ALL, _MARGIN)
        self._panel.SetSizer(self.rows.sizer)
        # Page Up and Page Down stay out of the shortcuts, which would take
        # them from the details box too.
        menu = _add_menu(
            self,
            "&Go",
            ("&Next heading (Page Down)", lambda: self.rows.step_heading(1)),
            ("&Previous heading (Page Up)", lambda: self.rows.step_heading(-1)),
            (_SOUNDS, self._open_sounds),
            ("&Close\tEsc", self.Close),
        )
        if any(row.games for row in page.rows):
            self._games_item = menu.Prepend(
                wx.ID_ANY, "&Open the games in this record\tEnter"
            )
            self.Bind(wx.EVT_MENU, lambda _event: self._open_games(), self._games_item)
            # Windows asks for this before a shortcut too, so Enter does nothing on
            # a row that isn't a record.
            self.Bind(wx.EVT_MENU_OPEN, self._on_menu)
            self.rows.list.Bind(
                wx.EVT_LISTBOX_DCLICK, lambda _event: self._open_games()
            )
        self.rows.show(page.rows)
        self.rows.list.SetFocus()

    def _on_menu(self, event: wx.MenuEvent) -> None:
        event.Skip()
        row = self.rows.selected
        self._games_item.Enable(row is not None and row.games is not None)

    def _open_games(self) -> None:
        row = self.rows.selected
        if row and row.games:
            _open(_RecordFrame(self, row.text, row.games), self._panel)

    def _open_sounds(self) -> None:
        _open(_SoundsFrame(self, self.rows.cards), self._panel)


class _SearchFrame(wx.Frame):
    """The card search in a window of its own, so the main one stays as it is."""

    def __init__(self, parent: wx.Window, search: Search) -> None:
        super().__init__(parent, title="Look up cards", size=wx.Size(900, 600))
        self._search = _Search(self)
        sounds_item = _SOUNDS, self._open_sounds
        _add_menu(self, "&Go", sounds_item, ("&Close\tEsc", self.Close))
        self._search.start(search)
        self._search.words.SetFocus()

    def _open_sounds(self) -> None:
        _open(_SoundsFrame(self, self._search.selected), self._search)


class _RecordFrame(wx.Frame):
    """The games a record counts, listed as they're read from what's saved."""

    def __init__(
        self, parent: wx.Window, title: str, read: Callable[[], Iterable[Page]]
    ) -> None:
        super().__init__(parent, title=title, size=wx.Size(900, 600))
        # Alt+G is the menu.
        games = _Pages(self, "Ga&mes", "&Plays", _newest_first)
        _add_menu(self, "&Go", ("&Close\tEsc", self.Close))
        games.button.SetDefault()
        games.wait("Loading games")
        games.list.SetFocus()
        none = "StoneReader can't find these games any more"
        args = read, lambda: bool(self), none  # Until you close it.
        threading.Thread(target=games.fill, args=args, daemon=True).start()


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


def _is_from(window: wx.Window | None, handle: int) -> bool:
    """Return whether a handle is this window's, or that of one opened from it."""
    if not window:
        return False
    opened = window.GetChildren()
    return window.GetHandle() == handle or any(_is_from(w, handle) for w in opened)


def _has_dialog(main: wx.Window) -> bool:
    """Return whether a message is open, or a dialog to choose a file or folder.

    Those are Windows' own. Until they close, no other window here hears Tab or Escape.
    """
    thread, dialog = _kernel32.GetCurrentThreadId(), 0
    while dialog := _user32.FindWindowExW(None, dialog or None, "#32770", None):
        is_here = _user32.GetWindowThreadProcessId(dialog, None) == thread
        is_ours = is_here and _is_from(main, dialog)  # Such as the settings.
        if is_here and not is_ours and _user32.IsWindowVisible(dialog):
            return True
    return False


def show_running() -> None:
    """Go to the StoneReader that's already open, or say that there is one."""
    window = 0
    while window := _user32.FindWindowExW(None, window or None, None, None):
        if _user32.GetPropW(window, _MARK):
            break
    if not _go_to(window):
        _say("StoneReader is already open.")


def _all_decks_first(page: Page) -> float:
    return isinstance(page, DeckPage)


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


def _say(text: str, window: wx.Window | None = None) -> None:
    """Show a message, which goes back to this window, or else the one you're in."""
    wx.MessageBox(text, _TITLE, parent=window)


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
