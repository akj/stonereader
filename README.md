# StoneReader - AN Accessible Hearthstone Replay Viewer

## Purpose

StoneReader offers an accessible way to view cards, deckstrings, and Hearthstone replays in a simple WX GUI.

## Key Features

- Search for cards by name or card id, or by reviewing cards grouped by set.
- Given a deckstring, return an accessible view of the deck's contents.
- Given a Hearthstone replay log or file, return an accessible view of the game including cards played, a view of each player's hand after each turn, and other relevant information.

## Prototype: games as plays

A small test of a simpler StoneReader, separate from the main app. It lists
every game Hearthstone still has a log for and opens each one as a list of
plays, in ordinary Windows controls that your screen reader handles itself.

```powershell
uv run python -m stonereader.prototype
```

- In the games list, Enter opens a game and F5 reads the logs again.
- In a game, Up and Down move by play, and Page Up and Page Down move by turn.
  In Battlegrounds they move by round and fight.
- Tab moves to the details of the selected play: card text, both boards and
  your hand. A Battlegrounds fight has every attack there, and a round has the
  leaderboard. Escape goes back to the games list.

Card names come from [HearthstoneJSON](https://hearthstonejson.com) and are
downloaded once a day at most. Battlegrounds Duos games are listed but can't be
read yet. Nothing is saved, so a game disappears when Hearthstone deletes its log.

## Audio integration smoke test

The real-install audio extraction smoke test is excluded from the default test
run. On a Windows machine with Hearthstone installed, run it explicitly with:

```powershell
uv run pytest -q -m slow_audio tests/test_services/test_audio_integration.py
```
