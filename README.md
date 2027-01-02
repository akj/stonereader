# StoneReader - AN Accessible Hearthstone Replay Viewer

## Purpose

StoneReader offers an accessible way to view cards, deckstrings, and Hearthstone replays in a simple WX GUI.

## Key Features

- Search for cards by name or card id, or by reviewing cards grouped by set.
- Given a deckstring, return an accessible view of the deck's contents.
- Given a Hearthstone replay log or file, return an accessible view of the game including cards played, a view of each player's hand after each turn, and other relevant information.

## Prototype: games, decks and cards

A small test of a simpler StoneReader, separate from the main app. It has a tab
for your games, one for your decks and one for looking up cards, all in ordinary
Windows controls that your screen reader handles itself. Control+Tab moves
between the tabs.

```powershell
uv run python -m stonereader.prototype
```

- In the games and decks lists, Enter opens one and F5 looks for new ones.
- In a game, Up and Down move by play, and Page Up and Page Down move by turn.
  In Battlegrounds they move by round and fight.
- Tab moves to the details of the selected play: card text, both boards and
  your hand. A Battlegrounds fight has every attack there, and a round has the
  leaderboard. Escape goes back to the list.
- Control+O opens replay files from other programs: HSReplay (`.hsreplay` and
  `.xml`) and Hearthstone Deck Tracker (`.hdtreplay`). StoneReader keeps a copy, so
  the game stays in your games list, marked as from a file. Delete removes it from
  the list, and leaves the file you opened where it is. Games you saved in the old
  StoneReader are in the list too.
- A game from a file doesn't count in your record unless you say it's yours.
  Control+Y counts a Ranked or Casual game you won or lost, and pressing it again
  takes that back. It only goes into the record for all decks, because a file
  doesn't say which of your decks you played.
- Decks come from Hearthstone, which lists them each time you log in. The one you
  played last is first. A deck reads by mana cost, and Page Up and Page Down move
  from one cost to the next.
- Each deck says how many games you won and lost with it, and what percentage you
  won. Opening one gives your record after its cards: the whole of it, your last 20
  games once you've played more, and each class you met. The first row in the list
  is all your decks together, including any you've deleted. Ranked and Casual games
  count, once StoneReader has saved them. Ties don't.
- On a record, such as your games against Mage, Enter lists the games it counts,
  newest first. Enter opens one of them, and Escape goes back.
- Control+C copies the code of the deck you're on, to paste into Hearthstone or
  send to someone. Control+V keeps the deck whose code you copied, with or without
  the text Hearthstone puts around it. Kept decks come last in the list, and
  Delete removes one. The Edit menu has all three. Decks you saved in the old
  StoneReader are kept too.
- While you're in Hearthstone, Control+Shift+L tells you the cards left in your
  deck. Control+Shift+P opens a list of the cards your opponent holds: how long
  they've had each one, which card created it, and its name if you've seen it.
  Escape goes back to Hearthstone.
- Those keys cover games with a deck, not Battlegrounds. StoneReader has to be
  open, and other programs keep the keys whenever Hearthstone isn't in front. If
  one of them has a key, StoneReader says so. The Help menu lists the keys too.
- Control+Alt+Shift+H works in every program while StoneReader is open, even
  minimized. Copy a card's name first, and it opens the card search with that card
  found. The name is selected, so Enter goes to the card and typing looks up another.
  It has to be the whole name, but capitals, accents and punctuation don't matter.
- Copy a deck's code first, and the same key opens the deck in a window. It says
  whether you've kept the deck already. If you haven't, Alt+K keeps it. Escape closes
  the window and keeps nothing.
- With anything else copied, that key opens an empty search. Escape always goes back
  to the program you were in. StoneReader only reads what you copied when you press
  the key or paste, and looking something up never changes it.
- In the cards tab, type part of a name or any words from the card, such as
  "discover dragon", and press Enter. It finds cards you can put in a deck and
  minions and spells from the Battlegrounds tavern.
- Tab from there to the class and mana cost lists to narrow what you find. With
  nothing typed, they list every card that fits, cheapest first. Battlegrounds
  cards have neither, so choosing one leaves them out.
- The details box reads a card one fact to a line, in the order Hearthstone Access
  does: its name, its cost, its runes, and so on. A card you looked up also has its
  class there.
- On a card found there, a card in a deck or a play in a game, Control+L opens a
  list of the card's sounds and voice lines, such as Play, Attack and Death. Enter
  plays one. Escape stops it and goes back to the card.

Card names come from [HearthstoneJSON](https://hearthstonejson.com) and are
downloaded once a day at most. Battlegrounds Duos games are listed but can't be
read yet.

### Hearthstone's logs

Hearthstone only logs your games if a file called `log.config` tells it to, so
StoneReader turns that on when you open it. It changes nothing else in the file,
which other trackers use too. Hearthstone reads the file when it starts. If it was
open at the time, close it and start it again. The first line of your games list says
when StoneReader turned the logs on, or why it couldn't.

### Updates

Once StoneReader is installed, it looks for a newer version on GitHub each time you
open it. If there is one, the title of StoneReader's window says so, and your screen
reader says the title each time you come to the window. Otherwise it says nothing.
"Check for updates" in the Help menu always gives you an answer, and is where you
install a new version. StoneReader downloads nothing until you say yes.
Then it closes, and opens again once the new version is installed. If the settings or
a question is open by then, it waits until you're done with it.

If you run StoneReader from its source code, it doesn't look for updates.

### Settings

Settings in the File menu has three things you can change:

- **Hotkeys:** the keys to hold and the key to press for each of the three hotkeys
  above. New ones work as soon as you press OK. If another program has the keys you
  chose, or another of your hotkeys uses them, StoneReader says so and keeps the old
  ones.
- **Hearthstone's folder:** leave it empty if Hearthstone is in Program Files.
  Otherwise choose the folder that has `Hearthstone.exe` in it.
- **Volume of card sounds:** how loud StoneReader plays them. Windows, your screen
  reader and Hearthstone stay as loud as they are.

"Put everything back to normal" undoes all three. If another program has a hotkey's
usual keys by now, StoneReader says so, and that hotkey stays as it is. What you chose
is kept in `.stonereader\preferences.json` in your user folder.

### Card sounds

The sounds come from the Hearthstone installed on your computer. StoneReader
doesn't include, download or save any. Finding them takes about ten seconds the
first time, and again after each Hearthstone update. After that the list opens
straight away.

Nearly all minions and hero cards you can put in a deck have sounds. StoneReader
goes by the names of the sound files, which for some cards say nothing about whose
they are. That's so for most spells, weapons, and Battlegrounds heroes and minions,
and for about 190 minions you can put in a deck. For those it says it found none.

### Saved games

Hearthstone deletes its logs after a few sessions. StoneReader keeps its own
compressed copy in `.stonereader\games` in your user folder, and lists your
games from there. A Ranked game takes about 50 KB.

Games you watched someone else play are marked as watched, and don't count in your
record.

It saves whatever Hearthstone still has when you open StoneReader or press F5,
so open it every few sessions. A game you save partway through is completed the
next time. The copies hold your opponents' BattleTags, as Hearthstone's own logs
do, so look before you share one.

## Audio integration smoke test

The real-install audio extraction smoke test is excluded from the default test
run. On a Windows machine with Hearthstone installed, run it explicitly with:

```powershell
uv run pytest -q -m slow_audio tests/test_services/test_audio_integration.py
# The prototype's own
uv run pytest -q -m slow_audio tests/test_prototype_sounds.py
```
