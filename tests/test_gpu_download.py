"""whisper_cpp_engine 다운로더·CLI 탐색 테스트 — fetcher 주입으로 네트워크 무관 검증."""

import threading

import pytest

from whisper_cpp_engine import ModelDownloadError, download_model, find_whisper_cli


def fake_fetcher(url, part, on_progress, cancel_event):
    part.write_bytes(b"x" * 10)
    if on_progress is not None:
        on_progress(10, 10)


def test_download_renames_part_to_dest(tmp_path):
    dest = tmp_path / "ggml-model.bin"
    download_model("https://example/m", dest, expected_size=10, fetcher=fake_fetcher)
    assert dest.read_bytes() == b"x" * 10
    assert not dest.with_suffix(".bin.part").exists()


def test_size_mismatch_deletes_part_and_raises(tmp_path):
    dest = tmp_path / "ggml-model.bin"

    def short_fetcher(url, part, on_progress, cancel_event):
        part.write_bytes(b"x" * 5)

    with pytest.raises(ModelDownloadError):
        download_model("https://example/m", dest, expected_size=10, fetcher=short_fetcher)
    assert not dest.exists()
    assert list(tmp_path.iterdir()) == []  # .part 잔존 없음


def test_existing_dest_skips_download(tmp_path):
    dest = tmp_path / "ggml-model.bin"
    dest.write_bytes(b"x" * 10)
    download_model("https://example/m", dest, expected_size=10, fetcher=fake_fetcher)
    assert dest.read_bytes() == b"x" * 10


def test_cancel_stops_download(tmp_path):
    dest = tmp_path / "ggml-model.bin"
    cancel = threading.Event()
    cancel.set()

    def cancelling_fetcher(url, part, on_progress, cancel_event):
        assert cancel_event is not None and cancel_event.is_set()
        raise KeyboardInterrupt

    with pytest.raises(ModelDownloadError):
        download_model(
            "https://example/m", dest, expected_size=10,
            cancel_event=cancel, fetcher=cancelling_fetcher,
        )
    assert not dest.exists()


def test_fetcher_oserror_is_wrapped(tmp_path):
    dest = tmp_path / "ggml-model.bin"

    def failing_fetcher(url, part, on_progress, cancel_event):
        raise OSError("network unreachable")

    with pytest.raises(ModelDownloadError, match="network unreachable"):
        download_model("https://example/m", dest, expected_size=10, fetcher=failing_fetcher)
    assert list(tmp_path.iterdir()) == []


def test_find_whisper_cli_dev_path_discovery(tmp_path, monkeypatch):
    import whisper_cpp_engine as eng

    monkeypatch.setattr(eng, "__file__", str(tmp_path / "whisper_cpp_engine.py"))
    assert eng.find_whisper_cli() is None  # 후보 없음
    native = tmp_path / "native" / "whisper-vulkan-x64"
    native.mkdir(parents=True)
    (native / "whisper-cli.exe").write_bytes(b"MZ")
    assert eng.find_whisper_cli() == native / "whisper-cli.exe"
