"""What StoneReader makes of GitHub's answers, which come from this computer here."""

from __future__ import annotations

import json
import tempfile
from collections.abc import Iterator
from pathlib import Path
from socketserver import BaseRequestHandler, TCPServer
from threading import Thread
from typing import Any

import pytest

from stonereader.prototype import updates
from stonereader.prototype.updates import Update

SETUP: dict[str, Any] = {
    "name": "StoneReader-0.10.0-Setup.exe",
    "browser_download_url": "the setup",
}
SETUP |= {"size": 7}
NOTES = {"name": "notes.txt", "browser_download_url": "the notes", "size": 5}


class _GitHub(TCPServer):
    """Gives everyone who asks the same answer, and hangs up."""

    answer = b""

    def __init__(self) -> None:
        super().__init__(("127.0.0.1", 0), _Answer)
        self.url = f"http://127.0.0.1:{self.server_address[1]}/latest"


class _Answer(BaseRequestHandler):
    def handle(self) -> None:
        self.request.recv(65536)
        assert isinstance(self.server, _GitHub)
        self.request.sendall(self.server.answer)


@pytest.fixture
def github(monkeypatch: pytest.MonkeyPatch) -> Iterator[_GitHub]:
    monkeypatch.setattr(updates, "__version__", "0.9.0")
    with _GitHub() as server:
        monkeypatch.setattr(updates, "_LATEST", server.url)
        Thread(target=server.serve_forever, args=(0.01,), daemon=True).start()
        yield server
        server.shutdown()


def _http(body: bytes, status: str = "200 OK", size: int | None = None) -> bytes:
    length = len(body) if size is None else size
    return f"HTTP/1.1 {status}\r\nContent-Length: {length}\r\n\r\n".encode() + body


def _release(tag: str, *assets: dict[str, Any]) -> bytes:
    return _http(json.dumps({"tag_name": tag, "assets": assets}).encode())


def test_a_newer_release_is_an_update_with_its_installer(github: _GitHub) -> None:
    github.answer = _release("v0.10.0", NOTES, SETUP)

    assert updates.find() == Update("0.10.0", "the setup", 7)


@pytest.mark.parametrize("tag", ["v0.9.0", "v0.8.11"])
def test_a_release_you_have_or_an_older_one_is_no_update(
    github: _GitHub, tag: str
) -> None:
    github.answer = _release(tag)

    assert updates.find() is None


@pytest.mark.parametrize(
    ("answer", "why"),
    [
        (_http(b"{}", "404 Not Found"), "GitHub has no releases of it"),
        (_http(b"{}", "403 rate limit exceeded"), "403: rate limit exceeded"),
        (_release("v0.10.0", NOTES), "version 0.10.0 has no installer yet"),
        (_release("nightly", SETUP), "nightly"),
        (_http(b"<html>Log in to this Wi-Fi"), "Expecting value"),
        (_http(b'{"message": "Hello"}'), "tag_name"),
        (_http(b'{"tag_name": "v0.10', size=500), "IncompleteRead"),
        (b"", "closed connection"),
    ],
)
def test_any_other_answer_is_an_error_that_says_why(
    github: _GitHub, answer: bytes, why: str
) -> None:
    github.answer = answer

    with pytest.raises(Exception, match=why):
        updates.find()


def test_without_a_connection_it_says_so_first(monkeypatch: pytest.MonkeyPatch) -> None:
    nowhere = "http://nowhere.invalid/"
    monkeypatch.setattr(updates, "_LATEST", nowhere)

    for ask in (updates.find, lambda: updates.download(Update("0.10.0", nowhere, 7))):
        with pytest.raises(OSError, match=r"^GitHub can't be reached \("):
            ask()


def test_only_a_whole_installer_is_kept(
    github: _GitHub, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(tempfile, "tempdir", str(tmp_path))
    update = Update("0.10.0", github.url, size=7)
    for part, why in (
        (_http(b"half", size=8), "IncompleteRead"),
        (_http(b"half", "206 Partial Content"), "GitHub's answer was 206"),
        # It doesn't say how long it is, so only GitHub's own number tells.
        (b"HTTP/1.1 200 OK\r\n\r\nhalf", "4 of 7 bytes arrived"),
    ):
        github.answer = part
        with pytest.raises(Exception, match=why):
            updates.download(update)
    assert [*tmp_path.iterdir()] == []

    github.answer = _http(b"a setup")
    installer = updates.download(update)
    assert installer == tmp_path / "StoneReader update" / "StoneReader-Setup.exe"
    assert installer.read_bytes() == b"a setup"
