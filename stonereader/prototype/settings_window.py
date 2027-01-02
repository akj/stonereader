"""The settings window. Nothing changes until you press OK, and only if it all works."""

from __future__ import annotations

import ctypes
import logging
from collections.abc import Callable, Iterable
from dataclasses import replace
from pathlib import Path

import wx

from stonereader.prototype import settings
from stonereader.prototype.keys import GameKeys, Key
from stonereader.prototype.settings import HOLD, PRESS, Settings

logger = logging.getLogger(__name__)

_user32 = ctypes.WinDLL("user32")
_TITLE = "Settings"
_MARGIN = 8
_GWL_STYLE, _TBS_DOWNISLEFT = -16, 0x400


def open_settings(
    parent: wx.Window, held: GameKeys, reload: Callable[[], None]
) -> None:
    """Show the settings window, unless it can't tell what you chose before."""
    try:
        old = settings.read()
    except OSError as exc:
        logger.exception("could not read the settings")
        wx.MessageBox(str(exc), _TITLE, parent=parent)
        return
    with _SettingsDialog(parent, old, held, reload) as dialog:
        dialog.ShowModal()


class _SettingsDialog(wx.Dialog):
    """The hotkeys, Hearthstone's folder and the volume of card sounds."""

    def __init__(
        self,
        parent: wx.Window,
        old: Settings,
        held: GameKeys,
        reload: Callable[[], None],
    ) -> None:
        super().__init__(parent, title=_TITLE)
        self._old = old
        self._held = held
        self._reload = reload
        self._grid = wx.FlexGridSizer(2, _MARGIN, _MARGIN)
        self._choices: dict[str, tuple[wx.Choice, wx.Choice]] = {}
        for key in held.keys.values():
            hold, _, press = self._old.hotkeys[key.name].rpartition("+")
            self._choices[key.name] = (
                self._add_choice(f"Keys to hold for {key.tells}", HOLD, hold),
                self._add_choice(f"Key to press for {key.tells}", PRESS, press),
            )
        self._add_label("Hearthstone's &folder, or empty to find it automatically")
        self._folder = wx.TextCtrl(self, value=self._old.folder, size=wx.Size(400, -1))
        self._grid.Add(self._folder)
        browse = wx.Button(self, label="&Browse...")
        self._grid.AddStretchSpacer()
        self._grid.Add(browse)
        self._add_label("&Volume of card sounds")
        self._volume = wx.Slider(self, value=self._old.volume, minValue=0, maxValue=100)
        self._grid.Add(self._volume, 0, wx.EXPAND)
        # Otherwise Up and Page Up would turn it down.
        handle = self._volume.GetHandle()
        style = _user32.GetWindowLongW(handle, _GWL_STYLE)
        _user32.SetWindowLongW(handle, _GWL_STYLE, style | _TBS_DOWNISLEFT)
        reset = wx.Button(self, label="&Put everything back to normal")
        # The ones wx makes by itself would have you start at OK.
        ok = wx.Button(self, wx.ID_OK)
        ok.SetDefault()
        buttons = wx.StdDialogButtonSizer()
        buttons.AddButton(ok)
        buttons.AddButton(wx.Button(self, wx.ID_CANCEL))
        buttons.Realize()
        sizer = wx.BoxSizer(wx.VERTICAL)
        sizer.Add(self._grid, 0, wx.ALL, _MARGIN)
        sizer.Add(reset, 0, wx.ALL, _MARGIN)
        sizer.Add(buttons, 0, wx.ALL, _MARGIN)
        self.SetSizerAndFit(sizer)
        browse.Bind(wx.EVT_BUTTON, lambda _event: self._browse())
        reset.Bind(wx.EVT_BUTTON, lambda _event: self._reset())
        ok.Bind(wx.EVT_BUTTON, lambda _event: self._on_ok())

    def _add_label(self, label: str) -> None:
        """Label the control made next, which is where a screen reader looks."""
        self._grid.Add(wx.StaticText(self, label=label))

    def _add_choice(self, label: str, keys: Iterable[str], chosen: str) -> wx.Choice:
        self._add_label(label)
        choice = wx.Choice(self, choices=[*keys])
        choice.SetStringSelection(chosen)
        self._grid.Add(choice)
        return choice

    def _browse(self) -> None:
        if folder := _choose_folder(self, self._folder.GetValue()):
            self._folder.SetValue(folder)

    def _reset(self) -> None:
        question = "Put the hotkeys, the folder and the volume back to normal?"
        style = wx.YES_NO | wx.NO_DEFAULT
        if wx.MessageBox(question, _TITLE, style, parent=self) != wx.YES:
            return
        new, stays = Settings(), []
        while clash := self._clash(new):
            key, why = clash
            old = self._old.hotkeys[key.name]
            new = replace(new, hotkeys=new.hotkeys | {key.name: old})
            stays.append(f"{why} {old} stays for {key.tells}.")
        # Even if nothing is new, this takes the place of a damaged file.
        self._keep(new, save=True, note="\n".join(stays))

    def _on_ok(self) -> None:
        # Explorer puts quotes around a path you copy there.
        folder = self._folder.GetValue().strip(' "')
        new = Settings(
            hotkeys={
                name: "+".join(choice.GetStringSelection() for choice in both)
                for name, both in self._choices.items()
            },
            folder=str(Path(folder).absolute()) if folder else "",
            volume=self._volume.GetValue(),
        )
        if refused := self._refused(new):
            control, why = refused
            control.SetFocus()  # First, so that the message goes back to it.
            wx.MessageBox(why, _TITLE, parent=self)
        else:
            self._keep(new, save=new != self._old)

    def _refused(self, new: Settings) -> tuple[wx.Window, str] | None:
        """Say what won't work, and where it is. A folder you left alone is fine."""
        if clash := self._clash(new):
            key, why = clash
            old = self._old.hotkeys[key.name]
            rest = f"Choose another for {key.tells}, or Cancel to keep {old}."
            return self._choices[key.name][1], f"{why} {rest}"
        if not new.folder or new.folder == self._old.folder:
            return None
        if Path(new.folder, "Hearthstone.exe").is_file():
            return None
        return self._folder, (
            f"Hearthstone isn't in {new.folder}. There's no Hearthstone.exe there. "
            "Choose the folder that has it, or leave this empty."
        )

    def _clash(self, new: Settings) -> tuple[Key, str] | None:
        """Return a hotkey you can't have, and why. One you left alone is fine."""
        for key in self._held.keys.values():
            hotkey = new.hotkeys[key.name]
            if hotkey == self._old.hotkeys[key.name]:
                continue
            for other in self._held.keys.values():
                if other is not key and new.hotkeys[other.name] == hotkey:
                    return key, f"{hotkey} is already for {other.tells}."
            if not self._held.is_free(hotkey):
                return key, f"Another program has {hotkey}."
        return None

    def _keep(self, new: Settings, save: bool, note: str = "") -> None:
        """Save these settings, unless they're the old ones, and use them.

        The note is only shown once that has worked.
        """
        try:
            if save:
                settings.save(new)
        except OSError as exc:
            logger.exception("could not save the settings")
            why = f"StoneReader could not save your settings: {exc}"
            wx.MessageBox(why, _TITLE, parent=self)
            return
        self._held.use(new.hotkeys)
        if new.folder != self._old.folder:
            self._reload()
        if note:
            wx.MessageBox(note, _TITLE, parent=self)
        self.EndModal(wx.ID_OK)


def _choose_folder(parent: wx.Window, start: str) -> str:
    """Return the folder you choose, or "" if you don't."""
    with wx.DirDialog(parent, "Choose Hearthstone's folder", start) as dialog:
        return dialog.GetPath() if dialog.ShowModal() == wx.ID_OK else ""
