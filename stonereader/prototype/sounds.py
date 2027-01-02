"""A card's sounds and voice lines, from the Hearthstone that's installed.

None are shipped or downloaded, and what's decoded to play is never saved. Which
card a sound belongs to is in its name, such as "VO_EX1_116_Play_01".
"""

from __future__ import annotations

import ctypes
import gc
import hashlib
import json
import logging
import re
import threading
import wave
from array import array
from collections import Counter, defaultdict
from collections.abc import Callable, Iterable
from dataclasses import dataclass
from functools import cache
from io import BytesIO
from pathlib import Path
from typing import Any

from stonereader.prototype import settings
from stonereader.prototype.files import write
from stonereader.prototype.misnamed import MISNAMED
from stonereader.prototype.pages import Card
from stonereader.services._hs_install import detect_install

logger = logging.getLogger(__name__)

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
_MISNAMED = {start.casefold(): card.casefold() for start, card in MISNAMED.items()}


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
    try:
        install = _install(settings.read())
    except FileNotFoundError as exc:
        return [Sound(str(exc))]
    clips = _clips(install, stopped)
    filed = _file(clips, cards)
    found = []
    for card in cards:
        # The first of its ids with any sounds has them all.
        each = (filed.get(card_id.casefold()) for card_id in card.ids)
        named = next(filter(None, each), [])
        if not named:
            found.append(Sound(f"No sounds found for {card.name}"))
        whose = f"{card.name}: " if len(cards) > 1 else ""
        for label, clip in _numbered(named):
            found.append(Sound(f"{whose}{label}", clips[clip], clip))
    return found


def _install(chosen: settings.Settings) -> Path:
    install = chosen.install()
    if install is None or not (install / _VERSION).is_file():
        where = f"which isn't in {chosen.place}"
        raise FileNotFoundError(f"Sounds come from Hearthstone, {where}")
    return install


def _file(
    clips: Iterable[str], cards: tuple[Card, ...]
) -> dict[str, list[tuple[str, str]]]:
    """File what these cards' clips are called, and the clips, under their card's id."""
    sought = {each.casefold() for card in cards for each in card.ids}
    every_id = sought | {each.casefold() for each in cards[0].every_id}
    # Few of the 70,000 clips have one of these ids, or a wrong one, in their names.
    wrong = {start for start, card_id in _MISNAMED.items() if card_id in sought}
    has_one = re.compile("|".join(map(re.escape, sought | wrong))).search
    filed: dict[str, list[tuple[str, str]]] = defaultdict(list)
    for clip in clips:
        if has_one(clip.casefold()):
            card_id, rest = _named(clip, every_id)
            # A skin that's newer than the card data has an id nobody knows yet.
            if not rest.upper().startswith("SKIN_"):
                filed[card_id].append((_label(rest), clip))
    return filed


def _named(clip: str, every_id: set[str]) -> tuple[str, str]:
    """Return the card a clip is for, and what comes after the id in its name.

    That's the longest id: "VO_CORE_EDR_001_Male_Bookcase_Play_01" has EDR_001 in it
    too, which is another card. A space can stand beside or in place of the underscore
    after it, as in "TRL_542 _Oondasta_Play" and "SC_764 Sentry_Play".
    """
    name = re.sub(r" *_ *", "_", clip.strip())
    words = [*re.finditer(r"[^_ ]+", name)]
    for size in range(len(words), 0, -1):
        for start in range(len(words) - size + 1):
            last = start + size
            card_id = "_".join(word[0] for word in words[start:last]).casefold()
            if card_id in every_id:
                rest = name[words[last - 1].end() :].lstrip("_ ")
                return _really(card_id, rest), rest
    return "", ""


def _really(card_id: str, rest: str) -> str:
    """Return the card a clip is for, if its name has another's id."""
    words = [card_id, *rest.casefold().split("_")]
    starts = ("_".join(words[:size]) for size in range(len(words), 0, -1))
    return next((_MISNAMED[start] for start in starts if start in _MISNAMED), card_id)


def _numbered(named: list[tuple[str, str]]) -> list[tuple[str, str]]:
    """Put the usual sounds first, and number those that are called the same."""
    usual = {label: number for number, label in enumerate(_FIRST)}
    told: Counter[str] = Counter()
    numbered = []
    for label, clip in sorted(named, key=lambda s: (usual.get(s[0], len(usual)), s)):
        told[label] += 1
        text = f"{label} {told[label]}" if told[label] > 1 else label
        numbered.append((text, clip))
    return numbered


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
    name = f"audio_index_{version}"
    if install != detect_install():
        # Two of the same version can differ, such as when one is half installed.
        name += f"_{hashlib.sha256(str(install).lower().encode()).hexdigest()[:16]}"
    index = INDEX_DIR / f"{name}.json"
    with _scanning:
        try:
            clips = json.loads(index.read_bytes())["clips"]
            if clips:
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
        if not found:
            return {}  # Hearthstone may still be installing, so look again next time.
        clips = [{"bundle": bundle, "name": name} for name, bundle in found.items()]
        contents = {"schema": 1, "build": version, "clips": clips}
        try:
            write(index, json.dumps(contents, separators=(",", ":")).encode())
        except OSError:
            logger.exception("could not save %s", index)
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
    """Return a sound as a WAV file, as loud as you chose, without playing it."""
    chosen = settings.read()
    return _quieter(_decoded(sound, _install(chosen)), chosen.volume)


def _decoded(sound: Sound, install: Path) -> bytes:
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


def _quieter(wav: bytes, volume: int) -> bytes:
    """Scale a sound's samples, which leaves every volume in Windows as it is.

    Music can take half a second, which the window mustn't.
    """
    if volume == 100:
        return wav
    with wave.open(BytesIO(wav)) as sound:
        about = sound.getparams()
        frames = sound.readframes(about.nframes)
    if volume:
        # Samples half the size still sound nearly as loud, so it goes by the square.
        loudness = (volume / 100) ** 2
        samples = array("h", frames)  # All of Hearthstone's are 16-bit.
        frames = array("h", [int(each * loudness) for each in samples]).tobytes()
    else:
        frames = bytes(len(frames))
    quieter = BytesIO()
    with wave.open(quieter, "wb") as sound:
        sound.setparams(about)
        sound.writeframes(frames)
    return quieter.getvalue()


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
