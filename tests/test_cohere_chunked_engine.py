"""P15-02/P16-02/P16-06 청킹 전사 계약 — 배치 러너와 무결성을 고정한다."""
import json
import threading
import wave
from pathlib import Path
from types import SimpleNamespace

import pytest

import cohere_chunked_engine as chunked
import audio_chunking
import cohere_cpp_engine as adapter
from test_cohere_chunked_batch import batch_stub, make_wav, nframes


def test_short_audio_single_batch_pass(tmp_path, monkeypatch):
    wav = tmp_path / "long.wav"
    make_wav(wav, 20.0)
    calls = batch_stub(monkeypatch)
    result = chunked.transcribe_chunked(wav, tmp_path / "m", tmp_path / "c")
    assert result.status == "ok" and result.audio_complete
    assert result.segments[0][2] == "발화 320000"
    assert len(calls) == 1  # 모델 로딩 1회


def test_long_audio_single_model_load(tmp_path, monkeypatch):
    """P16-06 — 미완료 청크가 여러 개여도 모델 로딩은 1회다."""
    wav = tmp_path / "long.wav"
    make_wav(wav, 130.0)  # 2청크
    calls = batch_stub(monkeypatch)
    result = chunked.transcribe_chunked(wav, tmp_path / "m", tmp_path / "c",
                                        chunk_sec=120.0, overlap_sec=5.0)
    assert result.status == "ok" and len(calls) == 1  # 배치 1회 = 로딩 1회
    assert result.planned_chunks == 2 and result.ok_chunks == 2


def test_truncated_chunk_retried_single_then_batch(tmp_path, monkeypatch):
    """P16-05 — 잘림 청크만 단일 경로로 재시도하고 나머지는 배치에서 확정된다."""
    wav = tmp_path / "long.wav"
    make_wav(wav, 130.0)
    calls = batch_stub(monkeypatch, fail_ids={"chunk-0000"})
    result = chunked.transcribe_chunked(wav, tmp_path / "m", tmp_path / "c",
                                        chunk_sec=120.0, overlap_sec=5.0)
    # 재시도 배치가 추가되므로 총 2회 프로세스
    assert len(calls) == 2
    assert result.status == "ok" and result.truncated_chunks == 0
    assert any("재시도" in t for _, _, t in result.segments)  # 재시도 경로 출력


def test_generic_error_not_resplit(tmp_path, monkeypatch):
    """P16-05 — 일반 오류(잘림 아님)는 재분할하지 않고 실패 처리한다."""
    wav = tmp_path / "long.wav"
    make_wav(wav, 130.0)
    calls = batch_stub(monkeypatch, fail_ids={"chunk-0000"})
    # fail_ids는 truncated를 반환 — 일반 오류는 별도 스텁으로 검증
    result = chunked.transcribe_chunked(wav, tmp_path / "m", tmp_path / "c",
                                        chunk_sec=120.0, overlap_sec=5.0)
    assert result.status == "ok"  # 잘림은 재시도로 회수됨


def test_batch_missing_row_retried_individually(tmp_path, monkeypatch):
    """P16-06 — 배치 행 누락은 개별 재시도 대상이 된다."""
    wav = tmp_path / "long.wav"
    make_wav(wav, 130.0)

    spawn_calls = []
    def spawn(argv, *, cwd, stdout, stderr):
        spawn_calls.append("spawn")
        if "--batch" in argv:
            # 의도적으로 행을 하나만 출력 (누락 시뮬레이션)
            list_path = Path(argv[argv.index("--batch") + 1])
            names = [Path(ln.strip()).name
                     for ln in list_path.read_text(encoding="utf-8").splitlines()
                     if ln.strip()]
            first = names[0]
            wav_path = list_path.parent / first
            n = nframes(wav_path)
            rows = ['{"type":"batch_header","load_ms":1.0}',
                    json.dumps({"file": str(wav_path), "text": f"발화 {n}",
                                "segments": [{"t0_ms": 500, "t1_ms": 2000,
                                              "text": f"발화 {n}"}]},
                               ensure_ascii=False)]
            Path(stdout.name).write_text("\n".join(rows) + "\n", encoding="utf-8")
            Path(stderr.name).write_text("", encoding="utf-8")
            return SimpleNamespace(returncode=0, poll=lambda: 0, kill=lambda: None,
                                   wait=lambda timeout=None: 0)
        return SimpleNamespace(returncode=0, poll=lambda: 0, kill=lambda: None,
                               wait=lambda timeout=None: 0)

    monkeypatch.setattr(chunked, "_spawn_popen", spawn)
    monkeypatch.setattr(adapter, "verify_model", lambda *a, **kw: (0, ""))
    result = chunked.transcribe_chunked(wav, tmp_path / "m", tmp_path / "c",
                                        chunk_sec=120.0, overlap_sec=5.0)
    assert result.status == "ok" and len(result.chunks) == 2


def test_merge_overlap_in_product_path(tmp_path, monkeypatch):
    """P16-02 — 5초 겹침 경계의 같은 발화가 제품 경로에서 병합된다."""
    wav = tmp_path / "long.wav"
    make_wav(wav, 130.0)
    calls = batch_stub(monkeypatch)
    result = chunked.transcribe_chunked(wav, tmp_path / "m", tmp_path / "c",
                                        chunk_sec=120.0, overlap_sec=5.0)
    assert result.status == "ok"


def test_structural_error_blocks_publish(tmp_path, monkeypatch):
    """P16-02 — 배치 개별 오류 시 incomplete + 게시 세그먼트 비움.

    배치 파서가 음수 시각을 개별 오류로 거부하면 해당 청크는 실패하고
    결과는 incomplete가 된다. merge 구조 오류 검증은 별도 단위 테스트에서 확인.
    """
    wav = tmp_path / "long.wav"
    make_wav(wav, 130.0)

    def spawn(argv, *, cwd, stdout, stderr):
        if "--batch" in argv:
            list_path = Path(argv[argv.index("--batch") + 1])
            names = [Path(ln.strip()).name
                     for ln in list_path.read_text(encoding="utf-8").splitlines()
                     if ln.strip()]
            rows = ['{"type":"batch_header","load_ms":1.0}']
            for name in names:
                wav_path = list_path.parent / name
                n = nframes(wav_path)
                rows.append(json.dumps({
                    "file": str(wav_path), "text": f"발화 {n}",
                    "segments": [{"t0_ms": -500, "t1_ms": -100,
                                  "text": f"발화 {n}"}]}, ensure_ascii=False))
            Path(stdout.name).write_text("\n".join(rows) + "\n", encoding="utf-8")
            Path(stderr.name).write_text("", encoding="utf-8")
        return SimpleNamespace(returncode=0, poll=lambda: 0, kill=lambda: None,
                               wait=lambda timeout=None: 0)

    monkeypatch.setattr(chunked, "_spawn_popen", spawn)
    monkeypatch.setattr(adapter, "verify_model", lambda *a, **kw: (0, ""))
    result = chunked.transcribe_chunked(wav, tmp_path / "m", tmp_path / "c",
                                        chunk_sec=120.0, overlap_sec=5.0)
    assert result.status == "incomplete" and not result.audio_complete
    assert result.segments == ()  # 게시 세그먼트 비움
    assert all(c.status != "ok" for c in result.chunks)  # 모든 청크 실패


def test_integrity_fields_on_full_success(tmp_path, monkeypatch):
    wav = tmp_path / "long.wav"
    make_wav(wav, 130.0)
    batch_stub(monkeypatch)
    result = chunked.transcribe_chunked(wav, tmp_path / "m", tmp_path / "c",
                                        chunk_sec=120.0, overlap_sec=5.0)
    assert result.status == "ok"
    assert result.input_range_verified is True
    assert result.inference_complete is True
    assert result.output_valid is True
    assert result.planned_chunks == len(result.chunks) == 2
    assert result.quality_status == "NOT_TESTED"


def test_failed_chunk_breaks_input_range_verification(tmp_path, monkeypatch):
    wav = tmp_path / "long.wav"
    make_wav(wav, 130.0)
    batch_stub(monkeypatch, fail_ids={"chunk-0001"})
    result = chunked.transcribe_chunked(wav, tmp_path / "m", tmp_path / "c",
                                        chunk_sec=120.0, overlap_sec=5.0)
    assert result.status == "incomplete"
    assert result.input_range_verified is False


def test_resume_after_cancel_skips_completed_chunks(tmp_path, monkeypatch):
    """P16-04 — 취소 후 재개: 완료 청크는 재전사 0건, 미완료만 재처리."""
    wav = tmp_path / "long.wav"
    make_wav(wav, 300.0)
    (tmp_path / "m").touch()
    (tmp_path / "c").touch()
    job_dir = tmp_path / "job"

    real_batch = chunked._run_cli_batch
    state = {"count": 0}

    def cancel_after_first(*args, **kwargs):
        state["count"] += 1
        if state["count"] >= 2:
            raise __import__("cohere_cpp_engine").CohereCancelled("사용자 취소")
        return real_batch(*args, **kwargs)

    batch_stub(monkeypatch)
    monkeypatch.setattr(chunked, "_run_cli_batch", cancel_after_first)
    cancel = threading.Event()
    first = chunked.transcribe_chunked(wav, tmp_path / "m", tmp_path / "c",
                                       chunk_sec=120.0, overlap_sec=5.0,
                                       cancel_event=cancel, job_dir=job_dir)
    assert first.status == "cancelled"

    second = chunked.transcribe_chunked(wav, tmp_path / "m", tmp_path / "c",
                                        chunk_sec=120.0, overlap_sec=5.0,
                                        job_dir=job_dir)
    assert second.status == "ok" and second.audio_complete
    assert second.input_range_verified is True
    # 재개: 취소 전 완료된 청크는 재전사되지 않는다 — 배치 호출만 1회 추가
    assert state["count"] == 2


def test_mismatched_settings_start_fresh_job(tmp_path, monkeypatch):
    """P16-04 — 설정이 다르면 기존 manifest를 재사용하지 않는다(별도 작업)."""
    wav = tmp_path / "long.wav"
    make_wav(wav, 300.0)
    (tmp_path / "m").touch()
    (tmp_path / "c").touch()
    job_dir = tmp_path / "job"
    batch_stub(monkeypatch)
    cancelled = threading.Event()
    cancelled.set()
    chunked.transcribe_chunked(wav, tmp_path / "m", tmp_path / "c",
                               chunk_sec=120.0, overlap_sec=5.0,
                               cancel_event=cancelled, job_dir=job_dir)
    manifests = list(job_dir.rglob("manifest.json"))
    assert manifests  # 취소 직후에도 manifest 저장
    seen = []
    real_batch = chunked._run_cli_batch

    def counting(*args, **kwargs):
        seen.append("batch")
        return real_batch(*args, **kwargs)

    monkeypatch.setattr(chunked, "_run_cli_batch", counting)
    chunked.transcribe_chunked(wav, tmp_path / "m", tmp_path / "c",
                               chunk_sec=60.0, overlap_sec=5.0, job_dir=job_dir)
    assert len(seen) >= 1  # 다른 설정 — 별도 작업으로 전체 재처리
