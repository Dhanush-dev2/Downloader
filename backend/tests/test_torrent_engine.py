"""Phase 2 tests for the libtorrent engine layer.

These tests never touch the network and never create a real libtorrent
session. They inject a fake ``libtorrent`` module through
``TorrentEngine(libtorrent=...)`` so the engine's own logic - validation,
limits, path safety, metadata polling, progress mapping and cleanup - is what
gets exercised.
"""

from __future__ import annotations

import logging
import re

import pytest

from app.config import Settings
from app.services.torrent_engine import (
    FILE_PRIORITY_DEFAULT,
    FILE_PRIORITY_SKIP,
    TorrentEngine,
)
from app.utils.errors import ErrorCode, MediaFetchError
from app.utils.security import validate_magnet_uri

INFO_HASH = "a" * 40
TORRENT_INFO_HASH = "b" * 40


def make_settings(**overrides) -> Settings:
    values: dict = {
        "torrent_enabled": True,
        "torrent_seeding_enabled": False,
        "torrent_metadata_timeout": 5,
        "torrent_max_torrent_file_size": 2 * 1024 * 1024,
        "torrent_max_selected_size": 20 * 1024**3,
        "torrent_max_selected_files": 200,
        "torrent_max_concurrent": 1,
    }
    values.update(overrides)
    return Settings(_env_file=None, **values)


def magnet() -> object:
    return validate_magnet_uri(f"magnet:?xt=urn:btih:{INFO_HASH}&tr=udp%3A%2F%2Ft.example%3A80")


# --------------------------------------------------------------------------- #
# Fake libtorrent boundary
# --------------------------------------------------------------------------- #
class FakeFile:
    def __init__(self, path: str, size: int) -> None:
        self.path = path
        self.size = size


class FakeFileStorage:
    def __init__(self, files: list[FakeFile]) -> None:
        self._files = files

    def num_files(self) -> int:
        return len(self._files)

    def file_path(self, index: int) -> str:
        return self._files[index].path

    def file_size(self, index: int) -> int:
        return self._files[index].size


class FakeTorrentInfo:
    def __init__(
        self,
        *,
        name: str = "Fake Torrent",
        files: list[FakeFile] | None = None,
        private: bool = False,
        info_hash: str = TORRENT_INFO_HASH,
        valid: bool = True,
    ) -> None:
        self._name = name
        self._files = files if files is not None else [FakeFile("a.mkv", 1000)]
        self._private = private
        self._info_hash = info_hash
        self._valid = valid

    def is_valid(self) -> bool:
        return self._valid

    def info_hash(self) -> str:
        return self._info_hash

    def name(self) -> str:
        return self._name

    def num_files(self) -> int:
        return len(self._files)

    def files(self) -> FakeFileStorage:
        return FakeFileStorage(self._files)

    def total_size(self) -> int:
        return sum(entry.size for entry in self._files)

    def priv(self) -> bool:
        return self._private


class FakeStatus:
    # libtorrent 2.1 exposes a truthy ``finished`` state constant on
    # ``torrent_status`` while ``is_finished`` is the real boolean. Mirror both so
    # the fake cannot mask a truthiness mix-up in ``progress()``.
    finished = "finished"

    def __init__(
        self,
        *,
        total_done: int = 0,
        total_wanted: int = 0,
        progress: float = 0.0,
        download_rate: int = 0,
        upload_rate: int = 0,
        num_peers: int = 0,
        num_seeds: int = 0,
        is_finished: bool = False,
        is_seeding: bool = False,
        paused: bool = False,
        state: str = "downloading",
    ) -> None:
        self.total_done = total_done
        self.total_wanted = total_wanted
        self.progress = progress
        self.download_rate = download_rate
        self.upload_rate = upload_rate
        self.num_peers = num_peers
        self.num_seeds = num_seeds
        self.is_finished = is_finished
        self.is_seeding = is_seeding
        self.paused = paused
        self.state = state


class FakeHandle:
    def __init__(self, *, params: dict, session: "FakeSession") -> None:
        self.params = params
        self.session = session
        self.ti = params.get("ti")
        self.save_path = params.get("save_path")
        self.url = params.get("url")
        self.priorities: list[int] | None = None
        self.paused = False
        self.status_calls = 0
        self._polls = 0
        self._has_metadata = self.ti is not None
        self._file_progress: list[int] = []
        self._status = FakeStatus()

    def is_valid(self) -> bool:
        return True

    def has_metadata(self) -> bool:
        if self._has_metadata:
            return True
        self._polls += 1
        after = self.session.metadata_after
        if after is not None and self._polls >= after:
            self.ti = self.session.magnet_torrent_info
            self._has_metadata = self.ti is not None
        return self._has_metadata

    def torrent_file(self):
        return self.ti

    def prioritize_files(self, priorities) -> None:
        self.priorities = list(priorities)

    def pause(self) -> None:
        self.paused = True

    def resume(self) -> None:
        self.paused = False

    def file_progress(self):
        return list(self._file_progress)

    def status(self) -> FakeStatus:
        self.status_calls += 1
        return self._status


# Real libtorrent 2.1.1 exposes ``session.delete_files`` (a plain int) and has
# NO ``torrent_flags.delete_files`` member; the fake mirrors that exactly so the
# production API mismatch cannot be masked here again.
_MAGNET_INFO_HASH = re.compile(r"xt=urn:btih:([0-9a-fA-F]{40})", re.IGNORECASE)


def _torrent_key(params: dict):
    """The same info-hash key libtorrent uses to deduplicate a session."""
    ti = params.get("ti")
    if ti is not None:
        return str(ti.info_hash()).lower()
    match = _MAGNET_INFO_HASH.search(str(params.get("url") or ""))
    return match.group(1).lower() if match else None


class FakeTorrentFlags:
    upload_mode = 2
    paused = 16


class FakeSession:
    def __init__(self) -> None:
        self.applied_settings: dict = {}
        self.dht_started = False
        self.lsd_started = False
        self.dht_stopped = False
        self.lsd_stopped = False
        self.paused = False
        self.added_params: list[dict] = []
        self.removed: list[tuple] = []
        # Torrents currently held by the session, keyed by info-hash.
        self.torrents: dict[str, FakeHandle] = {}
        # Magnet metadata behaviour: ``metadata_after`` is the number of
        # polls before metadata appears. ``None`` means "never".
        self.metadata_after: int | None = None
        self.magnet_torrent_info: FakeTorrentInfo | None = None

    def apply_settings(self, values: dict) -> None:
        self.applied_settings.update(values)

    def start_dht(self) -> None:
        self.dht_started = True

    def start_lsd(self) -> None:
        self.lsd_started = True

    def stop_dht(self) -> None:
        self.dht_stopped = True

    def stop_lsd(self) -> None:
        self.lsd_stopped = True

    def pause(self) -> None:
        self.paused = True

    def add_torrent(self, params):
        self.added_params.append(params)
        key = _torrent_key(params)
        if key is not None:
            existing = self.torrents.get(key)
            if existing is not None:
                # Real libtorrent returns the handle already present for this
                # info-hash and ignores the new metadata, which is exactly how a
                # stale metadata-less magnet can be handed back to a .torrent add.
                return existing
        handle = FakeHandle(params=params, session=self)
        if key is not None:
            self.torrents[key] = handle
        return handle

    def remove_torrent(self, handle, flags: int = 0) -> None:
        self.removed.append((handle, flags))
        for key, stored in list(self.torrents.items()):
            if stored is handle:
                del self.torrents[key]

    def get_torrents(self) -> list[FakeHandle]:
        return list(self.torrents.values())


class FakeSessionFactory:
    """Callable stand-in for the ``libtorrent.session`` class.

    libtorrent's ``session`` is both callable (``session()`` creates a session)
    and the namespace that carries ``delete_files``; this mirrors both.
    """

    delete_files = 1

    def __init__(self, libtorrent: "FakeLibtorrent") -> None:
        self._libtorrent = libtorrent

    def __call__(self) -> FakeSession:
        session = FakeSession()
        self._libtorrent.sessions.append(session)
        return session


class FakeLibtorrent:
    def __init__(self) -> None:
        self.torrent_flags = FakeTorrentFlags()
        self.sessions: list[FakeSession] = []
        self.session = FakeSessionFactory(self)
        self.next_torrent_info: FakeTorrentInfo | None = None
        self.torrent_info_error: Exception | None = None

    def bdecode(self, data: bytes):
        if self.torrent_info_error is not None:
            raise self.torrent_info_error
        return data

    def torrent_info(self, data):
        if self.torrent_info_error is not None:
            raise self.torrent_info_error
        if self.next_torrent_info is None:
            raise ValueError("no torrent info configured")
        return self.next_torrent_info


# --------------------------------------------------------------------------- #
# Fixtures
# --------------------------------------------------------------------------- #
@pytest.fixture()
def fake() -> FakeLibtorrent:
    return FakeLibtorrent()


@pytest.fixture()
def engine(fake: FakeLibtorrent) -> TorrentEngine:
    instance = TorrentEngine(
        settings=make_settings(), libtorrent=fake, poll_interval=0.001
    )
    yield instance
    instance.close()


def two_file_torrent(private: bool = False) -> FakeTorrentInfo:
    return FakeTorrentInfo(
        name="Public Domain Collection",
        files=[FakeFile("video.mkv", 1000), FakeFile("extras/notes.txt", 500)],
        private=private,
    )


# --------------------------------------------------------------------------- #
# 1. Session initialization
# --------------------------------------------------------------------------- #
def test_engine_reports_unavailable_without_libtorrent(monkeypatch) -> None:
    import app.services.torrent_engine as module

    monkeypatch.setattr(module, "_libtorrent", None)
    instance = TorrentEngine(settings=make_settings(), libtorrent=None)

    assert instance.available is False
    with pytest.raises(MediaFetchError) as excinfo:
        instance.open()
    assert excinfo.value.code is ErrorCode.UNSUPPORTED_SOURCE


def test_open_creates_one_session_and_applies_settings(engine, fake) -> None:
    assert engine.available is True
    assert engine.session is None

    session = engine.open()
    assert session is fake.sessions[0]
    assert session.applied_settings.get("user_agent")
    assert session.dht_started is True
    assert session.lsd_started is True

    # Idempotent: opening again must not create a second session.
    assert engine.open() is session
    assert len(fake.sessions) == 1


# --------------------------------------------------------------------------- #
# 2/3. Adding magnets and .torrent files
# --------------------------------------------------------------------------- #
def test_add_magnet_tracks_handle_and_uses_destination(engine, fake, tmp_path) -> None:
    destination = tmp_path / "job-1"
    handle = engine.add_magnet(magnet(), destination=destination)

    assert destination.is_dir()
    assert handle.info_hash == INFO_HASH
    assert engine.get_handle(INFO_HASH) is handle
    assert len(engine.handles) == 1

    params = fake.sessions[0].added_params[0]
    assert params["url"].startswith("magnet:?")
    assert params["save_path"] == str(destination)


def test_add_magnet_requires_a_validated_magnet(engine, tmp_path) -> None:
    with pytest.raises(TypeError):
        engine.add_magnet(f"magnet:?xt=urn:btih:{INFO_HASH}", destination=tmp_path)


def test_add_torrent_file_loads_inline_metadata(engine, fake, tmp_path) -> None:
    fake.next_torrent_info = two_file_torrent()

    handle = engine.add_torrent_file(b"d4:infod...", destination=tmp_path / "job")

    assert handle.metadata is not None
    assert handle.metadata.file_count == 2
    assert handle.info_hash == TORRENT_INFO_HASH


def test_add_torrent_file_replaces_metadata_less_handle_for_same_info_hash(
    engine, fake, tmp_path
) -> None:
    """A .torrent must use its inline metadata even when the session already
    holds a metadata-less torrent for the same info-hash (a leaked magnet)."""
    fake.next_torrent_info = FakeTorrentInfo(
        info_hash=INFO_HASH, files=[FakeFile("video.mkv", 1000)]
    )

    magnet_handle = engine.add_magnet(magnet(), destination=tmp_path / "magnet")
    assert engine.metadata(magnet_handle) is None
    session = engine.open()
    assert len(session.get_torrents()) == 1

    handle = engine.add_torrent_file(b"data", destination=tmp_path / "torrent")

    assert handle.metadata is not None
    assert handle.metadata.info_hash == INFO_HASH
    assert handle.raw.has_metadata() is True
    assert handle.raw is not magnet_handle.raw
    # The stale metadata-less handle was replaced, not left behind.
    assert len(session.get_torrents()) == 1


async def test_torrent_file_metadata_resolves_without_peer_wait(
    engine, fake, tmp_path
) -> None:
    """A .torrent resolves from local metadata immediately, never via the peer wait."""
    fake.next_torrent_info = FakeTorrentInfo(
        info_hash=INFO_HASH, files=[FakeFile("video.mkv", 1000)]
    )
    # A stale metadata-less magnet for the same info-hash must not force a wait.
    engine.add_magnet(magnet(), destination=tmp_path / "magnet")

    handle = engine.add_torrent_file(b"data", destination=tmp_path / "torrent")

    metadata = await engine.resolve_metadata(handle, timeout=0.01)
    assert metadata.info_hash == INFO_HASH
    assert metadata.name == "Fake Torrent"


def test_add_torrent_file_rejects_invalid_payload(engine, fake, tmp_path) -> None:
    fake.torrent_info_error = ValueError("bad bencode")

    with pytest.raises(MediaFetchError) as excinfo:
        engine.add_torrent_file(b"not a torrent", destination=tmp_path / "job")
    assert excinfo.value.code is ErrorCode.INVALID_URL


def test_add_torrent_file_enforces_upload_size_limit(tmp_path) -> None:
    fake = FakeLibtorrent()
    fake.next_torrent_info = two_file_torrent()
    engine = TorrentEngine(
        settings=make_settings(torrent_max_torrent_file_size=1024),
        libtorrent=fake,
    )

    with pytest.raises(MediaFetchError) as excinfo:
        engine.add_torrent_file(b"x" * 4096, destination=tmp_path / "job")
    assert excinfo.value.code is ErrorCode.TOO_LARGE


# --------------------------------------------------------------------------- #
# 4/6. Metadata extraction and file enumeration
# --------------------------------------------------------------------------- #
def test_metadata_extraction_maps_every_field(engine, fake, tmp_path) -> None:
    fake.next_torrent_info = two_file_torrent(private=True)

    handle = engine.add_torrent_file(b"data", destination=tmp_path / "job")
    metadata = handle.metadata

    assert metadata is not None
    assert metadata.name == "Public Domain Collection"
    assert metadata.total_size == 1500
    assert metadata.is_private is True
    assert [entry.index for entry in metadata.files] == [0, 1]
    assert [entry.path for entry in metadata.files] == ["video.mkv", "extras/notes.txt"]
    assert [entry.size for entry in metadata.files] == [1000, 500]
    assert metadata.size_of([1]) == 500


def test_metadata_returns_none_before_magnet_metadata(engine, tmp_path) -> None:
    handle = engine.add_magnet(magnet(), destination=tmp_path / "job")
    assert engine.metadata(handle) is None
    assert handle.file_count == 0


# --------------------------------------------------------------------------- #
# 5. Metadata timeout
# --------------------------------------------------------------------------- #
async def test_magnet_metadata_times_out(engine, tmp_path) -> None:
    handle = engine.add_magnet(magnet(), destination=tmp_path / "job")

    with pytest.raises(MediaFetchError) as excinfo:
        await engine.resolve_metadata(handle, timeout=0.02)
    assert excinfo.value.code is ErrorCode.MEDIA_UNAVAILABLE


async def test_magnet_metadata_resolves_when_available(engine, fake, tmp_path) -> None:
    session = engine.open()
    session.metadata_after = 2
    session.magnet_torrent_info = two_file_torrent()

    handle = engine.add_magnet(magnet(), destination=tmp_path / "job")
    metadata = await engine.resolve_metadata(handle, timeout=2)

    assert metadata.name == "Public Domain Collection"
    assert handle.metadata is metadata


async def test_resolve_metadata_returns_cached_metadata(engine, fake, tmp_path) -> None:
    fake.next_torrent_info = two_file_torrent()
    handle = engine.add_torrent_file(b"data", destination=tmp_path / "job")

    metadata = await engine.resolve_metadata(handle, timeout=5)
    assert metadata is handle.metadata


# --------------------------------------------------------------------------- #
# 7. File selection -> priorities
# --------------------------------------------------------------------------- #
def test_selection_sets_file_priorities(engine, fake, tmp_path) -> None:
    fake.next_torrent_info = two_file_torrent()
    handle = engine.add_torrent_file(b"data", destination=tmp_path / "job")

    engine.start(handle, [1])

    assert handle.raw.priorities == [FILE_PRIORITY_SKIP, FILE_PRIORITY_DEFAULT]
    assert handle.selected == (1,)


def test_selection_can_choose_every_file(engine, fake, tmp_path) -> None:
    fake.next_torrent_info = two_file_torrent()
    handle = engine.add_torrent_file(b"data", destination=tmp_path / "job")

    engine.start(handle, [0, 1])

    assert handle.raw.priorities == [FILE_PRIORITY_DEFAULT, FILE_PRIORITY_DEFAULT]
    assert handle.selected == (0, 1)


def test_selection_rejects_empty_selection(engine, fake, tmp_path) -> None:
    fake.next_torrent_info = two_file_torrent()
    handle = engine.add_torrent_file(b"data", destination=tmp_path / "job")

    with pytest.raises(MediaFetchError) as excinfo:
        engine.start(handle, [])
    assert excinfo.value.code is ErrorCode.INVALID_URL


def test_selection_rejects_unknown_index(engine, fake, tmp_path) -> None:
    fake.next_torrent_info = two_file_torrent()
    handle = engine.add_torrent_file(b"data", destination=tmp_path / "job")

    with pytest.raises(MediaFetchError) as excinfo:
        engine.start(handle, [5])
    assert excinfo.value.code is ErrorCode.INVALID_URL


# --------------------------------------------------------------------------- #
# 8. Safe destination handling
# --------------------------------------------------------------------------- #
def test_start_materialises_the_job_directory(engine, fake, tmp_path) -> None:
    fake.next_torrent_info = two_file_torrent()
    destination = tmp_path / "nested" / "job"
    handle = engine.add_torrent_file(b"data", destination=destination)

    engine.start(handle, [0])

    assert destination.is_dir()


# --------------------------------------------------------------------------- #
# 9/10. Progress mapping
# --------------------------------------------------------------------------- #
def test_progress_snapshot_mapping(engine, fake, tmp_path) -> None:
    fake.next_torrent_info = two_file_torrent()
    handle = engine.add_torrent_file(b"data", destination=tmp_path / "job")
    handle.raw._status = FakeStatus(
        total_done=500,
        total_wanted=1500,
        progress=500 / 1500,
        download_rate=1234,
        upload_rate=56,
        num_peers=7,
        num_seeds=3,
        is_finished=False,
        paused=False,
        state="downloading",
    )

    snapshot = engine.progress(handle)

    assert snapshot.total_done == 500
    assert snapshot.total_wanted == 1500
    assert snapshot.download_rate == 1234
    assert snapshot.upload_rate == 56
    assert snapshot.num_peers == 7
    assert snapshot.num_seeds == 3
    assert snapshot.progress == pytest.approx(33.333, rel=1e-3)
    assert snapshot.is_finished is False
    assert snapshot.is_paused is False
    assert snapshot.state == "downloading"


def test_per_file_progress_mapping(engine, fake, tmp_path) -> None:
    fake.next_torrent_info = two_file_torrent()
    handle = engine.add_torrent_file(b"data", destination=tmp_path / "job")
    handle.raw._file_progress = [1000, 250]

    snapshot = engine.progress(handle)

    assert snapshot.file_progress == (1000, 250)


def test_progress_ignores_libtorrent_finished_state_constant(engine, fake, tmp_path) -> None:
    """Only ``is_finished`` means done; the truthy ``finished`` constant does not."""
    fake.next_torrent_info = two_file_torrent()
    handle = engine.add_torrent_file(b"data", destination=tmp_path / "job")

    assert handle.raw.status().finished  # the truthy state constant is present
    assert engine.progress(handle).is_finished is False


def test_progress_falls_back_when_progress_field_missing(engine, fake, tmp_path) -> None:
    fake.next_torrent_info = two_file_torrent()
    handle = engine.add_torrent_file(b"data", destination=tmp_path / "job")
    status = FakeStatus(total_done=750, total_wanted=1500)
    status.progress = None  # type: ignore[assignment]
    handle.raw._status = status

    assert engine.progress(handle).progress == pytest.approx(50.0)


# --------------------------------------------------------------------------- #
# 11/12. Pause and resume
# --------------------------------------------------------------------------- #
def test_pause_and_resume(engine, fake, tmp_path) -> None:
    fake.next_torrent_info = two_file_torrent()
    handle = engine.add_torrent_file(b"data", destination=tmp_path / "job")

    engine.pause(handle)
    assert handle.raw.paused is True

    engine.resume(handle)
    assert handle.raw.paused is False


# --------------------------------------------------------------------------- #
# 13/18. Cancel, stop and cleanup
# --------------------------------------------------------------------------- #
def test_stop_pauses_and_removes_handle(engine, fake, tmp_path) -> None:
    fake.next_torrent_info = two_file_torrent()
    handle = engine.add_torrent_file(b"data", destination=tmp_path / "job")

    engine.stop(handle)

    assert handle.raw.paused is True
    assert len(fake.sessions[0].removed) == 1
    assert engine.handles == ()


def test_stop_can_request_file_deletion(engine, fake, tmp_path) -> None:
    fake.next_torrent_info = two_file_torrent()
    handle = engine.add_torrent_file(b"data", destination=tmp_path / "job")

    engine.stop(handle, delete_files=True)

    _, flags = fake.sessions[0].removed[0]
    assert flags == fake.session.delete_files


def test_fake_libtorrent_matches_real_session_api(fake) -> None:
    """The fake must mirror libtorrent 2.1.1 so the API mismatch cannot hide."""
    # libtorrent 2.1.1 exposes session.delete_files and has NO
    # torrent_flags.delete_files; if the fake reintroduces it, remove_torrent()
    # would be silently skipped by the production broad except.
    assert not hasattr(fake.torrent_flags, "delete_files")
    assert fake.session.delete_files == 1


def test_remove_with_delete_files_actually_removes_torrent(engine, fake, tmp_path) -> None:
    """Regression: remove(delete_files=True) must really detach the handle.

    The old code read ``torrent_flags.delete_files`` (nonexistent in libtorrent
    2.1.1); the AttributeError was swallowed, so the torrent stayed in the
    process-wide singleton session.
    """
    handle = engine.add_magnet(magnet(), destination=tmp_path / "job")
    session = engine.open()
    assert session.get_torrents()

    engine.remove(handle, delete_files=True)

    assert session.get_torrents() == []
    _, flags = session.removed[-1]
    assert flags == fake.session.delete_files


def test_remove_without_delete_files_preserves_downloaded_data(
    engine, fake, tmp_path
) -> None:
    fake.next_torrent_info = two_file_torrent()
    destination = tmp_path / "job"
    handle = engine.add_torrent_file(b"data", destination=destination)
    data_file = destination / "video.mkv"
    data_file.write_bytes(b"payload")
    session = engine.open()

    engine.remove(handle, delete_files=False)

    assert data_file.exists()
    assert engine.get_handle(handle.info_hash) is None
    assert session.get_torrents() == []
    _, flags = session.removed[-1]
    assert flags == 0


def test_remove_with_delete_files_requests_libtorrent_cleanup(
    engine, fake, tmp_path
) -> None:
    fake.next_torrent_info = two_file_torrent()
    handle = engine.add_torrent_file(b"data", destination=tmp_path / "job")
    session = engine.open()

    engine.remove(handle, delete_files=True)

    _, flags = session.removed[-1]
    # libtorrent deletes the downloaded data when this flag reaches remove_torrent.
    assert flags == fake.session.delete_files
    assert session.get_torrents() == []


def test_close_releases_session_and_every_handle(engine, fake, tmp_path) -> None:
    fake.next_torrent_info = two_file_torrent()
    engine.add_torrent_file(b"data", destination=tmp_path / "job")
    session = engine.open()

    engine.close()

    assert engine.session is None
    assert engine.handles == ()
    assert len(session.removed) == 1
    assert session.paused is True
    assert session.dht_stopped is True
    assert session.lsd_stopped is True


def test_close_is_safe_without_a_session(engine) -> None:
    engine.close()  # must not raise
    assert engine.session is None


# --------------------------------------------------------------------------- #
# 14. Seeding disabled by default
# --------------------------------------------------------------------------- #
def test_seeding_is_disabled_by_default(engine, fake, tmp_path) -> None:
    fake.next_torrent_info = two_file_torrent()
    handle = engine.add_torrent_file(b"data", destination=tmp_path / "job")
    handle.raw._status = FakeStatus(is_finished=True, is_seeding=True)

    assert engine.seeding_enabled is False
    assert engine.enforce_seeding_policy(handle) is True
    assert handle.raw.paused is True


def test_enabled_seeding_leaves_the_torrent_running(fake, tmp_path) -> None:
    fake.next_torrent_info = two_file_torrent()
    instance = TorrentEngine(
        settings=make_settings(torrent_seeding_enabled=True), libtorrent=fake
    )
    try:
        handle = instance.add_torrent_file(b"data", destination=tmp_path / "job")
        handle.raw._status = FakeStatus(is_finished=True, is_seeding=True)

        assert instance.enforce_seeding_policy(handle) is False
        assert handle.raw.paused is False
    finally:
        instance.close()


def test_seeding_policy_ignores_unfinished_torrents(engine, fake, tmp_path) -> None:
    fake.next_torrent_info = two_file_torrent()
    handle = engine.add_torrent_file(b"data", destination=tmp_path / "job")
    handle.raw._status = FakeStatus(is_finished=False, is_seeding=False)

    assert engine.enforce_seeding_policy(handle) is False
    assert handle.raw.paused is False


# --------------------------------------------------------------------------- #
# 15. Torrent disabled behaviour
# --------------------------------------------------------------------------- #
def test_torrent_disabled_blocks_added_operations(tmp_path) -> None:
    fake = FakeLibtorrent()
    fake.next_torrent_info = two_file_torrent()
    instance = TorrentEngine(
        settings=make_settings(torrent_enabled=False), libtorrent=fake
    )

    assert instance.enabled is False
    with pytest.raises(MediaFetchError) as excinfo:
        instance.add_magnet(magnet(), destination=tmp_path / "job")
    assert excinfo.value.code is ErrorCode.UNSUPPORTED_SOURCE

    with pytest.raises(MediaFetchError):
        instance.add_torrent_file(b"data", destination=tmp_path / "job")


async def test_torrent_disabled_blocks_metadata_wait(tmp_path) -> None:
    fake = FakeLibtorrent()
    instance = TorrentEngine(
        settings=make_settings(torrent_enabled=False), libtorrent=fake
    )
    # Build a handle by hand: add_* is blocked, but resolve_metadata must be too.
    session = fake.session()
    raw = session.add_torrent({"url": f"magnet:?xt=urn:btih:{INFO_HASH}"})
    from app.services.torrent_engine import TorrentHandle

    handle = TorrentHandle(raw=raw, info_hash=INFO_HASH, destination=tmp_path)
    with pytest.raises(MediaFetchError) as excinfo:
        await instance.resolve_metadata(handle, timeout=1)
    assert excinfo.value.code is ErrorCode.UNSUPPORTED_SOURCE


# --------------------------------------------------------------------------- #
# 16. Selected size / file-count limits
# --------------------------------------------------------------------------- #
def test_metadata_file_count_limit(engine, fake, tmp_path) -> None:
    fake.next_torrent_info = two_file_torrent()
    handle = engine.add_torrent_file(b"data", destination=tmp_path / "job")
    engine.settings.torrent_max_selected_files = 1

    with pytest.raises(MediaFetchError) as excinfo:
        engine.start(handle, [0])
    assert excinfo.value.code is ErrorCode.TOO_LARGE


def test_selected_file_count_limit(engine, fake, tmp_path) -> None:
    bigger = FakeTorrentInfo(files=[FakeFile(f"f{i}.bin", 10) for i in range(5)])
    fake.next_torrent_info = bigger
    handle = engine.add_torrent_file(b"data", destination=tmp_path / "job")
    metadata = handle.metadata
    assert metadata is not None

    # The selection ceiling is checked on the selection itself.
    engine.settings.torrent_max_selected_files = 3
    with pytest.raises(MediaFetchError) as excinfo:
        engine.validate_selection(metadata, [0, 1, 2, 3])
    assert excinfo.value.code is ErrorCode.TOO_LARGE
    assert engine.validate_selection(metadata, [0, 1]) == (0, 1)


def test_selected_size_limit(engine, fake, tmp_path) -> None:
    fake.next_torrent_info = two_file_torrent()
    handle = engine.add_torrent_file(b"data", destination=tmp_path / "job")
    engine.settings.torrent_max_selected_size = 100

    with pytest.raises(MediaFetchError) as excinfo:
        engine.start(handle, [0])
    assert excinfo.value.code is ErrorCode.TOO_LARGE

    # A smaller selection still fits under the limit.
    engine.settings.torrent_max_selected_size = 600
    assert engine.start(handle, [1]).info_hash == TORRENT_INFO_HASH


def test_zero_size_limit_means_unlimited(engine, fake, tmp_path) -> None:
    fake.next_torrent_info = two_file_torrent()
    handle = engine.add_torrent_file(b"data", destination=tmp_path / "job")
    engine.settings.torrent_max_selected_size = 0

    engine.start(handle, [0, 1])
    assert handle.selected == (0, 1)


# --------------------------------------------------------------------------- #
# 17. Unsafe torrent paths are refused
# --------------------------------------------------------------------------- #
@pytest.mark.parametrize(
    "bad_path",
    [
        "../../escape.sh",
        "C:\\Windows\\System32\\evil.dll",
        "\\\\server\\share\\payload.exe",
        "../..",
    ],
)
def test_unsafe_torrent_paths_are_refused(engine, fake, tmp_path, bad_path) -> None:
    fake.next_torrent_info = FakeTorrentInfo(files=[FakeFile(bad_path, 10)])

    with pytest.raises(MediaFetchError) as excinfo:
        engine.add_torrent_file(b"data", destination=tmp_path / "job")
    assert excinfo.value.code is ErrorCode.INVALID_URL


async def test_unsafe_magnet_metadata_is_refused(engine, fake, tmp_path) -> None:
    session = engine.open()
    session.metadata_after = 1
    session.magnet_torrent_info = FakeTorrentInfo(files=[FakeFile("../../evil.sh", 10)])

    handle = engine.add_magnet(magnet(), destination=tmp_path / "job")

    with pytest.raises(MediaFetchError) as excinfo:
        await engine.resolve_metadata(handle, timeout=1)
    assert excinfo.value.code is ErrorCode.INVALID_URL


def test_safe_nested_torrent_paths_are_accepted(engine, fake, tmp_path) -> None:
    fake.next_torrent_info = FakeTorrentInfo(
        files=[FakeFile("Show/Season 1/Episode 1.mkv", 2048)]
    )
    handle = engine.add_torrent_file(b"data", destination=tmp_path / "job")

    assert handle.metadata is not None
    assert handle.metadata.files[0].path == "Show/Season 1/Episode 1.mkv"

    engine.start(handle, [0])
    assert handle.raw.priorities == [FILE_PRIORITY_DEFAULT]


# --------------------------------------------------------------------------- #
# 19. Logging never exposes the full magnet URI
# --------------------------------------------------------------------------- #
def test_full_magnet_uri_is_never_logged(engine, tmp_path, caplog) -> None:
    secret_magnet = validate_magnet_uri(
        f"magnet:?xt=urn:btih:{INFO_HASH}&dn=Secret&tr=udp%3A%2F%2Fprivate.example%3A1337"
    )

    with caplog.at_level(logging.INFO, logger="mediafetch.torrent_engine"):
        engine.add_magnet(secret_magnet, destination=tmp_path / "job")

    text = caplog.text
    assert "magnet:?" not in text
    assert "private.example" not in text
    assert INFO_HASH in text
