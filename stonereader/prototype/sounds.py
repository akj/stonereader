"""A card's sounds and voice lines, from the Hearthstone that's installed.

None are shipped or downloaded, and what's decoded to play is never saved. Which
card a sound belongs to is in its name, such as "VO_EX1_116_Play_01".
"""

from __future__ import annotations

import ctypes
import gc
import hashlib
import json
import re
import threading
from collections import Counter, defaultdict
from collections.abc import Callable
from dataclasses import dataclass
from functools import cache
from pathlib import Path
from typing import Any

from stonereader.prototype.files import write
from stonereader.prototype.pages import Card
from stonereader.services._hs_install import detect_install

INDEX_DIR = Path.home() / ".stonereader"

_winmm = ctypes.WinDLL("winmm")
# Carry on while it plays, stay quiet if it can't, and take it from memory.
_HOW_TO_PLAY = 0x1 | 0x2 | 0x4
# This file changes with every version of Hearthstone.
_VERSION = Path("Hearthstone_Data", "globalgamemanagers")
# The rest of Hearthstone's 13 GB has no sounds of cards.
_HAS_SOUNDS = re.compile(r"sound|audio|_[a-z]{4}-content")
_SPEAKER = re.compile(
    r"^(?:.*_)?(?:(?:Male|Female|Neutral|Nonbinary|Unknown|X)_[^_]+|Emote(?=_[a-z]))"
    r"(?:_|$)",
    re.I,
)
_EVENT = re.compile(
    r"(?:^|_)((?:Play|EnterPlay|Attack|Death|Trigger|Error|Stinger)\d*(?:_.*)?)$", re.I
)
_FIRST = ("Play", "Attack", "Death", "Trigger")


@dataclass(frozen=True)
class Sound:
    """A line to list, and the clip it plays unless it only says something."""

    text: str
    bundle: str = ""
    clip: str = ""


def find(cards: tuple[Card, ...], stopped: threading.Event) -> list[Sound]:
    """List each card's sounds, or say why there are none.

    This takes a while the first time after Hearthstone changes.
    """
    if not cards:
        return [Sound("Select a card first")]
    install = detect_install()
    if install is None or not (install / _VERSION).is_file():
        return [Sound("Sounds come from Hearthstone, which isn't in Program Files")]
    clips = _clips(install, stopped)
    return [
        Sound(f"{card.name}: {sound.text}", sound.bundle, sound.clip)
        if sound.clip and len(cards) > 1
        else sound
        for card in cards
        for sound in _sounds(card, clips)
    ]


def _sounds(card: Card, clips: dict[str, str]) -> list[Sound]:
    """Return the sounds under the first of a card's ids that has any."""
    ids = "|".join(map(re.escape, card.ids))
    # Some have the card's name before its id. A skin has sounds of its own.
    belongs = re.compile(
        rf"(?:(?:VO|SFX)_)*(?:[a-z ]+_)?({ids})(?:_(?!SKIN_)(.*))?$", re.I
    )
    found: dict[str, list[tuple[str, str]]] = defaultdict(list)
    for clip in clips:
        if match := belongs.match(clip):
            found[match[1].casefold()].append((_label(match[2] or ""), clip))
    for card_id in card.ids:
        if here := found.get(card_id.casefold()):
            break
    else:
        return [Sound(f"No sounds found for {card.name}")]
    usual = {label: number for number, label in enumerate(_FIRST)}
    here.sort(key=lambda each: (usual.get(each[0], len(usual)), each))
    told: Counter[str] = Counter()
    sounds = []
    for label, clip in here:
        told[label] += 1
        text = f"{label} {told[label]}" if told[label] > 1 else label
        sounds.append(Sound(text, clips[clip], clip))
    return sounds


def _label(rest: str) -> str:
    """Say what comes after the card's id in a clip's name, such as "Well Played".

    Who speaks comes first there, or the card's name again.
    """
    rest = _SPEAKER.sub("", rest)
    if event := _EVENT.search(rest):
        rest = event[1]
    words = re.sub(r"(?<=[a-z])(?=[A-Z\d])|(?<=\d)(?=[A-Za-z])|[_-]", " ", rest)
    # A legendary card's stinger is the music it enters to.
    words = re.sub(r"\b(?:Sound|Enter)\b", "", words.title())
    words = words.replace("Stinger", "Music")
    return " ".join(words.split()).rstrip("0123456789 ") or "Sound"


_scanning = threading.Lock()


def _clips(install: Path, stopped: threading.Event) -> dict[str, str]:
    """Return every clip's name, and the bundle it's in."""
    version = hashlib.sha256((install / _VERSION).read_bytes()).hexdigest()[:16]
    index = INDEX_DIR / f"audio_index_{version}.json"
    with _scanning:
        try:
            clips = json.loads(index.read_bytes())["clips"]
            return {clip["name"]: clip["bundle"] for clip in clips}
        except (OSError, KeyError, TypeError, ValueError):
            pass  # There is none yet, or it was damaged.
        found = {}
        load = _unity(install)
        for path in sorted((install / "Data" / "Win").glob("*.unity3d")):
            if stopped.is_set():
                return {}
            if _HAS_SOUNDS.search(path.name):
                bundle = path.relative_to(install).as_posix()
                names = [clip.peek_name() for clip in load(bundle)]
                found |= {name: bundle for name in names if name}
        clips = [{"bundle": bundle, "name": name} for name, bundle in found.items()]
        contents = {"schema": 1, "build": version, "clips": clips}
        write(index, json.dumps(contents, separators=(",", ":")).encode())
    return found


def _unity(install: Path) -> Callable[[str], list[Any]]:
    """Return a way to get the audio clips out of one of Hearthstone's bundles."""
    # These take a second, which the window mustn't.
    import UnityPy
    from UnityPy import config

    # Bundles leave out which Unity made them.
    version = UnityPy.load(str(install / _VERSION)).assets[0].unity_version
    config.FALLBACK_UNITY_VERSION = version

    def load(bundle: str) -> list[Any]:
        # Python would let the bundles before this one pile up to 2 GB.
        gc.collect(0)
        inside = UnityPy.load(str(install / bundle)).objects
        return [each for each in inside if each.type.name == "AudioClip"]

    return load


_decoding = threading.Lock()


def warm_up() -> None:
    """Load what decodes, which would hold back the first sound by a second."""
    import UnityPy  # noqa: F401

    with _decoding:
        _fmod()


def decode(sound: Sound) -> bytes:
    """Return a sound as a WAV file, without playing it."""
    install = detect_install()
    if install is None:
        raise FileNotFoundError("Hearthstone isn't in Program Files any more")
    with _decoding:
        for clip in _unity(install)(sound.bundle):
            if clip.peek_name() == sound.clip:
                return _wav(clip.read())
    raise FileNotFoundError("Hearthstone doesn't have it any more")


def _wav(clip: Any) -> bytes:
    from fmod_toolkit import sound_to_wav
    from pyfmodex.flags import MODE
    from pyfmodex.structure_declarations import CREATESOUNDEXINFO
    from UnityPy.helpers.ResourceReader import get_resource_data

    data = bytes(clip.m_AudioData or b"")
    if not data:
        place, file = clip.m_Resource, clip.object_reader.assets_file
        data = get_resource_data(place.m_Source, file, place.m_Offset, place.m_Size)
    size = CREATESOUNDEXINFO(length=len(data))
    decoded = _fmod().create_sound(bytes(data), MODE.OPENMEMORY, exinfo=size)
    try:
        return next(iter(sound_to_wav(decoded, "", False).values()))
    finally:
        decoded.release()


@cache
def _fmod() -> Any:
    """Return FMOD, told to decode only.

    UnityPy would have it hold your sound card open until StoneReader closes.
    """
    import fmod_toolkit  # noqa: F401  # It says where pyfmodex finds FMOD.
    import pyfmodex
    from pyfmodex.enums import OUTPUTTYPE

    system = pyfmodex.System()
    system.output = OUTPUTTYPE.NOSOUND_NRT
    system.init(1)
    return system


_playing: bytes | None = None


def play(wav: bytes) -> None:
    """Play a sound in place of the one before it."""
    global _playing
    if not _winmm.PlaySoundW(wav, None, _HOW_TO_PLAY):
        raise OSError("Windows couldn't play it")
    _playing = wav  # Windows reads it from here for as long as it plays.


def stop() -> None:
    global _playing
    _winmm.PlaySoundW(None, None, 0)
    _playing = None
