"""Stands in for Hearthstone's sounds, and for the Windows call that plays them.

Hearthstone's own can't be in this repository, and no test may be heard.
"""

from __future__ import annotations

import threading
import time
import wave
from array import array
from collections.abc import Callable
from io import BytesIO
from pathlib import Path

from stonereader.prototype import sounds


def write_hearthstone(folder: Path, *clips: str) -> Path:
    """Write as much of an install as has sounds. A bundle here lists its clips."""
    install = folder / "Hearthstone"
    for path, text in {
        "Hearthstone_Data/globalgamemanagers": "version 1",
        "Data/Win/cardtexture_base_global-0.unity3d": "not worth opening",
        "Data/Win/playsound_base_enus-0.unity3d": "\n".join(clips[::2]),
        "Data/Win/soundotherminion_base_enus-0.unity3d": "\n".join(clips[1::2]),
    }.items():
        (install / path).parent.mkdir(parents=True, exist_ok=True)
        (install / path).write_text(text, encoding="utf-8")
    return install


class Clip:
    """What UnityPy finds in a bundle. Its sound is its name."""

    def __init__(self, name: str) -> None:
        self.name = name

    def peek_name(self) -> str:
        return self.name

    def read(self) -> bytes:
        return self.name.encode()


def read_bundles(install: Path) -> Callable[[str], list[Clip]]:
    def load(bundle: str) -> list[Clip]:
        assert "texture" not in bundle
        lines = (install / bundle).read_text(encoding="utf-8").splitlines()
        return [Clip(name) for name in lines]

    return load


class Speakers:
    """Writes down what would play. It refuses to play any "Death"."""

    def __init__(self, heard: Path) -> None:
        self._heard = heard

    def PlaySoundW(self, wav: bytes | None, _module: None, how: int) -> bool:
        heard = "stop" if wav is None else f"{_told(wav)}, {how}"
        with self._heard.open("a", encoding="utf-8") as file:
            print(heard, file=file)
        return "Death" not in heard


_decoded: list[str] = []


def decode(clip: bytes) -> bytes:
    """Return a real WAV file, whose length is its clip's place among those decoded.

    So it can be told from the others however quiet it is.
    """
    assert threading.current_thread() is not threading.main_thread()
    _decoded.append(clip.decode())
    wav = BytesIO()
    with wave.open(wav, "wb") as sound:
        sound.setparams((1, 2, 48_000, 0, "NONE", ""))
        sound.writeframes(array("h", [10_000] * len(_decoded)).tobytes())
    return wav.getvalue()


def _told(wav: bytes) -> str:
    with wave.open(BytesIO(wav)) as sound:
        samples = array("h", sound.readframes(sound.getnframes()))
    # They go by the square of the volume.
    return f"{_decoded[len(samples) - 1]}, {round(samples[0] ** 0.5)}%"


def use(folder: Path) -> None:
    """Have this whole process hear nothing, and find nothing until told to."""

    def once_told(install: Path) -> Callable[[str], list[Clip]]:
        until = time.monotonic() + 10
        while not (folder / "find").exists() and time.monotonic() < until:
            time.sleep(0.01)
        return read_bundles(install)

    sounds.__dict__.update(
        _winmm=Speakers(folder / "heard.txt"),
        _unity=once_told,
        _wav=decode,
        warm_up=lambda: None,
    )
