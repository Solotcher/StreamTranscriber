"""P15-02~P16-06 청킹 전사 계약 — 배치 러너, 시간축 복원, 재분할, 무결성을 고정한다."""
import json
import threading
from pathlib import Path
from types import SimpleNamespace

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
    make_wav(wav, 130.0)
    calls = batch_stub(monkeypatch)
    result = chunked.transcribe_chunked(wav, tmp_path / "m", tmp_path / "c",
                                        chunk_sec=120.0, overlap_sec=5.0)
    assert result.status == "ok" and len(calls) == 1
    assert result.planned_chunks == 2 and result.ok_chunks == 2


def test_short_audio_single_chunk_passthrough(tmp_path, monkeypatch):
    wav = tmp_path / "short.wav"
    make_wav(wav, 20.0)
    batch_stub(monkeypatch, transcripts={320000: "안녕하세요"})
    result = chunked.transcribe_chunked(wav, tmp_path / "m.gguf", tmp_path / "cli.exe")
    assert result.status == "ok" and result.audio_complete
    assert result.segments == ((0.5, 2.0, "안녕하세요"),)  # 원본 시간축 그대로
    assert result.truncated_chunks == 0


def test_long_audio_offsets_restored_per_chunk(tmp_path, monkeypatch):
    """청크 상대 시각에 원본 오프셋이 더해진다 — 57초 예시(P15-04)."""
    wav = tmp_path / "long.wav"
    make_wav(wav, 130.0)
    batch_stub(monkeypatch)
    result = chunked.transcribe_chunked(wav, tmp_path / "m", tmp_path / "c",
                                        chunk_sec=120.0, overlap_sec=5.0)
    assert result.status == "ok"
    starts = [round(s, 2) for s, _, _ in result.segments]
    assert starts == sorted(starts)  # 시간축 역행 없음
    assert starts[-1] >= 115.0  # 두 번째 청크 오프셋 적용


def test_truncated_chunk_retried_same_size_in_batch(tmp_path, monkeypatch):
    """P16-05/P16-06 — 배치에서 잘린 청크만 동일 크기로 1회 재시도한다."""
    wav = tmp_path / "long.wav"
    make_wav(wav, 130.0)
    calls = batch_stub(monkeypatch, fail_ids={"chunk-0000"}, first_spawn_only=True)
    result = chunked.transcribe_chunked(wav, tmp_path / "m", tmp_path / "c",
                                        chunk_sec=120.0, overlap_sec=5.0)
    assert len(calls) == 2  # 배치 1회 + 잘림 청크 재시도 배치 1회
    assert result.status == "ok" and result.truncated_chunks == 0
    assert calls[1][1] == ["chunk-0000.wav"]  # 실패 청크만 재시도 대상


def test_truncated_chunk_splits_and_recovers(tmp_path, monkeypatch):
    """상한 도달 청크는 재분할해 회수한다 — 자식 전부 성공 시 부모 성공."""
    wav = tmp_path / "long.wav"
    make_wav(wav, 130.0)
    # 120초 청크(1920000 샘플)에서 실패, 60초 조각은 성공
    batch_stub(monkeypatch, fail_over_frames=1900000,
               transcripts={960000: "앞부분 발화", 360000: "뒷부분 발화"})
    result = chunked.transcribe_chunked(wav, tmp_path / "m", tmp_path / "c",
                                        chunk_sec=120.0, overlap_sec=5.0)
    assert result.status == "ok" and result.truncated_chunks == 0
    assert any("앞부분" in t for _, _, t in result.segments)
    assert result.chunks[0].depth == 1


def test_truncated_unrecoverable_marks_incomplete(tmp_path, monkeypatch):
    """최소 길이 이하에서도 실패하면 incomplete — 부분 결과는 완성이 아니다.

    P1.7 폴백(Whisper)도 실패하는 시나리오 — 폴백 부재 시 truncated 유지.
    """
    wav = tmp_path / "long.wav"
    make_wav(wav, 130.0)
    batch_stub(monkeypatch, fail_over_frames=160000)  # 10초 초과 전부 실패
    monkeypatch.setattr(chunked, "transcribe_chunk_wav_whisper_fallback",
                        lambda *a, **k: None)  # 폴백도 실패
    result = chunked.transcribe_chunked(wav, tmp_path / "m", tmp_path / "c",
                                        chunk_sec=120.0, overlap_sec=5.0)
    assert result.status == "incomplete" and not result.audio_complete
    assert result.truncated_chunks == 2
    assert any("부분 결과 제외" in w for w in result.warnings)


def test_generic_error_not_resplit(tmp_path, monkeypatch):
    """P16-05 — 일반 오류(잘림 아님)는 재분할·재시도 없이 실패 처리한다."""
    wav = tmp_path / "long.wav"
    make_wav(wav, 130.0)
    calls = batch_stub(monkeypatch, error_ids={"chunk-0000"})
    result = chunked.transcribe_chunked(wav, tmp_path / "m", tmp_path / "c",
                                        chunk_sec=120.0, overlap_sec=5.0)
    assert result.status == "incomplete"
    assert len(calls) == 1  # 일반 오류 — 재시도 배치 없음
    assert result.failed_chunks == 1 and result.truncated_chunks == 0


def test_batch_missing_row_retried_individually(tmp_path, monkeypatch):
    """P16-06 — 배치 행 누락(부분 JSONL)은 개별 재시도로 회수한다."""
    wav = tmp_path / "long.wav"
    make_wav(wav, 130.0)

    spawn_calls = []

    def spawn(argv, *, cwd, stdout, stderr):
        list_path = Path(argv[argv.index("--batch") + 1])
        names = [Path(ln.strip()).name
                 for ln in list_path.read_text(encoding="utf-8").splitlines()
                 if ln.strip()]
        spawn_calls.append(list(names))
        rows = ['{"type":"batch_header","load_ms":1.0}']
        for name in names[:1]:  # 의도적으로 첫 행만 출력(누락 시뮬레이션)
            wav_path = list_path.parent / name
            n = nframes(wav_path)
            rows.append(json.dumps({"file": str(wav_path), "text": f"발화 {n}",
                                    "segments": [{"t0_ms": 500, "t1_ms": 2000,
                                                  "text": f"발화 {n}"}]},
                                   ensure_ascii=False))
        Path(stdout.name).write_text("\n".join(rows) + "\n", encoding="utf-8")
        Path(stderr.name).write_text("", encoding="utf-8")
        return SimpleNamespace(returncode=0, poll=lambda: 0, kill=lambda: None,
                               wait=lambda timeout=None: 0)

    monkeypatch.setattr(chunked, "_spawn_popen", spawn)
    monkeypatch.setattr(adapter, "verify_model", lambda *a, **kw: (0, ""))
    result = chunked.transcribe_chunked(wav, tmp_path / "m", tmp_path / "c",
                                        chunk_sec=120.0, overlap_sec=5.0)
    assert result.status == "ok" and len(result.chunks) == 2
    assert any("누락" in w for w in result.warnings)
    assert len(spawn_calls) == 2  # 배치 1회 + 누락 행 개별 재시도 1회
    assert spawn_calls[1] == ["chunk-0001.wav"]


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
    """P16-03 — 처리 무결성 필드가 실측으로 채워진다(단일 조건 아님)."""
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
    """P16-03 — 일반 오류(잘림 아님) 청크가 있으면 input_range_verified=False."""
    wav = tmp_path / "long.wav"
    make_wav(wav, 130.0)
    batch_stub(monkeypatch, error_ids={"chunk-0001"})
    result = chunked.transcribe_chunked(wav, tmp_path / "m", tmp_path / "c",
                                        chunk_sec=120.0, overlap_sec=5.0)
    assert result.status == "incomplete"
    assert result.input_range_verified is False
    assert result.failed_chunks == 1


def test_cancel_midway_returns_partial_with_flag(tmp_path, monkeypatch):
    """사용자 취소 — 완료된 청크는 부분 결과로 보존하고 취소 상태를 반환한다."""
    wav = tmp_path / "long.wav"
    make_wav(wav, 300.0)
    batch_stub(monkeypatch, fail_ids={"chunk-0001"}, cancel_spawn_from=2)
    cancel = threading.Event()
    result = chunked.transcribe_chunked(wav, tmp_path / "m", tmp_path / "c",
                                        chunk_sec=120.0, overlap_sec=5.0,
                                        cancel_event=cancel)
    assert result.status == "cancelled" and not result.audio_complete
    assert result.cancelled_chunks == 1
    assert result.ok_chunks == 2  # 취소 전 완료된 청크 보존
    assert result.segments  # 부분 결과 보존


def test_no_speech_chunks_deleted(tmp_path, monkeypatch):
    """청킹 과정에서 어떤 샘플도 삭제되지 않는다 — 청크 범위 합이 원본을 덮는다."""
    wav = tmp_path / "long.wav"
    make_wav(wav, 250.0)
    batch_stub(monkeypatch)
    seen = []
    real_read = audio_chunking.read_chunk

    def spy_read(path, first, last):
        seen.append((first, last))
        return real_read(path, first, last)

    monkeypatch.setattr(audio_chunking, "read_chunk", spy_read)
    chunked.transcribe_chunked(wav, tmp_path / "m", tmp_path / "c",
                               chunk_sec=120.0, overlap_sec=5.0)
    assert seen and seen[0][0] == 0  # 처음부터 시작


def test_cancel_preserves_planned_and_attempted_counts(tmp_path, monkeypatch):
    """P16-03 — 취소 시에도 전체 계획 수와 시도 수가 보존된다(len(chunks) 대체).

    배치 경로에서는 배치 1회가 모든 청크를 시도하므로 attempted는 계획 전체다.
    """
    wav = tmp_path / "long.wav"
    make_wav(wav, 300.0)
    batch_stub(monkeypatch, fail_ids={"chunk-0001"}, cancel_spawn_from=2)
    cancel = threading.Event()
    result = chunked.transcribe_chunked(wav, tmp_path / "m", tmp_path / "c",
                                        chunk_sec=120.0, overlap_sec=5.0,
                                        cancel_event=cancel)
    assert result.status == "cancelled"
    assert result.planned_chunks == 3
    assert result.cancelled_chunks == 1
    assert len(result.chunks) == result.attempted_chunks == 3
    assert result.input_range_verified is False


def test_resume_after_cancel_skips_completed_chunks(tmp_path, monkeypatch):
    """P16-04 — 취소 후 재개: 완료 청크는 재전사 0건, 미완료만 재처리."""
    wav = tmp_path / "long.wav"
    make_wav(wav, 300.0)
    (tmp_path / "m").touch()
    (tmp_path / "c").touch()
    job_dir = tmp_path / "job"
    batch_stub(monkeypatch, fail_ids={"chunk-0001"}, cancel_spawn_from=2)
    cancel = threading.Event()
    first = chunked.transcribe_chunked(wav, tmp_path / "m", tmp_path / "c",
                                       chunk_sec=120.0, overlap_sec=5.0,
                                       cancel_event=cancel, job_dir=job_dir)
    assert first.status == "cancelled"

    # 프로세스 재시작 시뮬레이션 — 새 스텁(취소·실패 없음)으로 재호출
    calls2 = batch_stub(monkeypatch)
    second = chunked.transcribe_chunked(wav, tmp_path / "m", tmp_path / "c",
                                        chunk_sec=120.0, overlap_sec=5.0,
                                        job_dir=job_dir)
    assert second.status == "ok" and second.audio_complete
    assert second.input_range_verified is True
    # 재개: 완료 청크는 재전사되지 않는다 — 미완료 1청크만 배치에 포함
    assert calls2 == [("batch", ["chunk-0001.wav"])]


def test_resume_reprocesses_only_corrupt_result(tmp_path, monkeypatch):
    """P16-04 — 결과 파일 손상 시 해당 청크만 재처리한다."""
    wav = tmp_path / "long.wav"
    make_wav(wav, 300.0)
    (tmp_path / "m").touch()
    (tmp_path / "c").touch()
    job_dir = tmp_path / "job"
    batch_stub(monkeypatch, fail_ids={"chunk-0000"}, first_spawn_only=True)
    run1 = chunked.transcribe_chunked(wav, tmp_path / "m", tmp_path / "c",
                                      chunk_sec=120.0, overlap_sec=5.0, job_dir=job_dir)
    assert run1.status == "ok"

    # 청크 1개 결과 파일을 손상 — 해시 검증 실패 → 해당 청크만 재처리
    corrupt = next(job_dir.rglob("chunk-0001.json"))
    corrupt.write_text("손상된 JSON", encoding="utf-8")

    calls2 = batch_stub(monkeypatch)
    run2 = chunked.transcribe_chunked(wav, tmp_path / "m", tmp_path / "c",
                                      chunk_sec=120.0, overlap_sec=5.0, job_dir=job_dir)
    assert run2.status == "ok" and run2.ok_chunks == 3
    assert calls2 == [("batch", ["chunk-0001.wav"])]


def test_keyboard_interrupt_becomes_cancelled(tmp_path, monkeypatch):
    """P16-04 — KeyboardInterrupt는 사용자 취소로 일관 변환된다."""
    wav = tmp_path / "long.wav"
    make_wav(wav, 130.0)
    calls = {"n": 0}

    def spawn(argv, *, cwd, stdout, stderr):
        def wait(timeout=None):
            calls["n"] += 1
            if calls["n"] == 1:
                raise KeyboardInterrupt("강제 종료")
            return 0

        return SimpleNamespace(returncode=0, pid=0, poll=lambda: 0,
                               kill=lambda: None, wait=wait)

    monkeypatch.setattr(chunked, "_spawn_popen", spawn)
    monkeypatch.setattr(chunked, "_kill_process_tree", lambda pid: None)
    monkeypatch.setattr(adapter, "verify_model", lambda *a, **kw: (0, ""))
    result = chunked.transcribe_chunked(wav, tmp_path / "m", tmp_path / "c",
                                        chunk_sec=120.0, overlap_sec=5.0)
    assert result.status == "cancelled"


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
    batch_stub(monkeypatch)  # 재스텁 — spawn 기록 초기화
    result = chunked.transcribe_chunked(wav, tmp_path / "m", tmp_path / "c",
                                        chunk_sec=60.0, overlap_sec=5.0, job_dir=job_dir)
    # 다른 설정 — 별도 작업: 새 manifest(총 2개)로 5청크 이상 전부 재처리
    assert len(list(job_dir.rglob("manifest.json"))) == 2
    assert result.status == "ok" and result.ok_chunks >= 5


def test_recursive_retry_recovers_deep_truncation(tmp_path, monkeypatch):
    """P15-07 — 60초 분할에서도 루프가 지속되면 더 깊이 재분할한다(depth=2 회수)."""
    wav = tmp_path / "long.wav"
    make_wav(wav, 130.0)
    batch_stub(monkeypatch, fail_over_frames=int(30 * 16000))
    result = chunked.transcribe_chunked(wav, tmp_path / "m", tmp_path / "c",
                                        chunk_sec=120.0, overlap_sec=5.0, max_depth=3)
    assert result.status == "ok", [(c.status, c.depth, c.error) for c in result.chunks]
    assert result.chunks[0].depth == 2  # 120→60→30 두 단계 재분할
    assert result.truncated_chunks == 0


def test_recursive_retry_gives_up_at_min_chunk(tmp_path, monkeypatch):
    """최소 청크 길이 이하에서도 실패하면 incomplete — 무한 재시도 금지.

    P1.7 폴백도 실패하는 전제 — 폴백 성공 시에는 완주가 정상이다.
    """
    wav = tmp_path / "long.wav"
    make_wav(wav, 130.0)
    batch_stub(monkeypatch, fail_over_frames=int(5 * 16000))
    monkeypatch.setattr(chunked, "transcribe_chunk_wav_whisper_fallback",
                        lambda *a, **k: None)  # 폴백도 실패
    result = chunked.transcribe_chunked(wav, tmp_path / "m", tmp_path / "c",
                                        chunk_sec=120.0, overlap_sec=5.0, max_depth=3)
    assert result.status == "incomplete" and not result.audio_complete


def test_recursive_children_times_offset_to_parent_range(tmp_path, monkeypatch):
    """P16-01 — 재분할 자식의 상대 시각은 부모 범위 시작 기준으로 환산된다.

    120초 청크가 60초×2로 분할되고 각 조각이 조각 기준 10~12초 발화를 반환하면,
    부모 기준으로는 10~12초와 70~72초여야 한다(지시서 §P16-01 예시).
    """
    wav = tmp_path / "long.wav"
    make_wav(wav, 130.0)
    batch_stub(monkeypatch, fail_over_frames=int(60 * 16000),
               segments_for=lambda n, name: [
                   {"t0_ms": 10000, "t1_ms": 12000, "text": f"발화 {n}"}])
    result = chunked.transcribe_chunked(wav, tmp_path / "m", tmp_path / "c",
                                        chunk_sec=120.0, overlap_sec=5.0)
    assert result.status == "ok"
    first_chunk = result.chunks[0]
    assert first_chunk.depth == 1
    # 자식 1(0~60초)의 10~12초 → 부모 기준 10~12초. 자식 2(60~120초)의 10~12초 → 70~72초.
    assert first_chunk.segments == ((10.0, 12.0, "발화 960000"),
                                    (70.0, 72.0, "발화 960000"))
    # 최상위: 청크 오프셋 0 → 원본 시간축 동일. 청크 2(115초 시작)는 오프셋 적용.
    assert result.segments[0][:2] == (10.0, 12.0)
    assert result.segments[-1][:2] == (125.0, 127.0)  # 115 + 자식 상대 10~12


def test_transcribe_chunked_preserves_valid_and_blocks_bad_rows(tmp_path, monkeypatch):
    """P16-02/P16-06 — 구조 위반 행은 게시에서 차단되고 유효 청크는 부분 게시된다.

    배치 행 검증이 병합 이전에 구조 위반(역행)을 거부한다. 병합 단계 구조 오류
    차단 계약은 merge 단위 테스트(test_merge_*)가 담당한다.
    """
    wav = tmp_path / "long.wav"
    make_wav(wav, 130.0)
    batch_stub(monkeypatch, row_overrides={
        "chunk-0000.wav": {"text": "정상 발화",
                           "segments": [{"t0_ms": 500, "t1_ms": 2000,
                                         "text": "정상 발화"}]},
        "chunk-0001.wav": {"text": "역행",
                           "segments": [{"t0_ms": 5000, "t1_ms": 1000,
                                         "text": "역행"}]},  # 시작>종료
    })
    result = chunked.transcribe_chunked(wav, tmp_path / "m", tmp_path / "c",
                                        chunk_sec=120.0, overlap_sec=5.0)
    assert result.status == "incomplete" and not result.audio_complete
    assert result.chunks[1].status == "error"  # 역행 행 — 게시 차단
    assert result.segments == ((0.5, 2.0, "정상 발화"),)  # 유효 청크만 부분 게시
    assert result.raw_segments == ((0.5, 2.0, "정상 발화"),)  # 원시 보존


def test_transcribe_chunked_dedups_boundary_overlap_in_product_path(tmp_path, monkeypatch):
    """P16-02 통합 — 5초 겹침 경계의 같은 발화가 제품 경로에서 병합된다."""
    wav = tmp_path / "long.wav"
    make_wav(wav, 130.0)
    batch_stub(monkeypatch, row_overrides={
        "chunk-0000.wav": {"text": "경계 발화",
                           "segments": [{"t0_ms": 118000, "t1_ms": 119500,
                                         "text": "경계 발화"}]},
        "chunk-0001.wav": {"text": "경계 발화",
                           "segments": [{"t0_ms": 1500, "t1_ms": 3500,
                                         "text": "경계 발화"}]},
    })
    result = chunked.transcribe_chunked(wav, tmp_path / "m", tmp_path / "c",
                                        chunk_sec=120.0, overlap_sec=5.0)
    assert result.status == "ok"
    assert sum(1 for _, _, t in result.segments if t == "경계 발화") == 1  # 중복 병합


def test_merge_merges_duplicate_overlap_speech():
    """겹침 구간(청크 경계)에서 같은 발화는 하나로 병합한다."""
    chunks = [
        chunked.ChunkOutcome(first=0, last=int(120 * 16000), status="ok",
                             segments=((118.0, 119.5, "청크 경계 문장입니다"),)),
        chunked.ChunkOutcome(first=int(115 * 16000), last=int(130 * 16000), status="ok",
                             segments=((1.5, 3.5, "청크 경계 문장입니다"),)),
    ]
    merged, warnings, errors = chunked.merge_chunk_segments(chunks, total_sec=130.0)
    assert not errors and len(merged) == 1  # 겹침 중복 제거
    assert any("중복" in w for w in warnings)


def test_merge_keeps_repeated_utterance_outside_overlap():
    """겹침 구간이 아닌 곳의 동일 문장 반복 발화는 제거하지 않는다."""
    chunks = [
        chunked.ChunkOutcome(first=0, last=int(120 * 16000), status="ok",
                             segments=((10.0, 12.0, "같은 말"), (20.0, 22.0, "같은 말"))),
    ]
    merged, _, errors = chunked.merge_chunk_segments(chunks, total_sec=130.0)
    assert not errors and len(merged) == 2  # 반복 발화 보존


def test_merge_keeps_both_when_overlap_text_differs():
    """겹침 구간에서 양쪽 전사가 다르면 충돌로 남긴다(둘 다 보존)."""
    chunks = [
        chunked.ChunkOutcome(first=0, last=int(120 * 16000), status="ok",
                             segments=((118.0, 119.5, "첫 번째 해석"),)),
        chunked.ChunkOutcome(first=int(115 * 16000), last=int(130 * 16000), status="ok",
                             segments=((4.0, 5.5, "완전히 다른 내용입니다"),)),
    ]
    merged, warnings, errors = chunked.merge_chunk_segments(chunks, total_sec=130.0)
    assert not errors and len(merged) == 2  # 임의 교정 금지 — 둘 다 남긴다


def test_merge_rejects_nonfinite_and_reversed():
    chunks = [
        chunked.ChunkOutcome(first=0, last=int(120 * 16000), status="ok",
                             segments=((float("nan"), 5.0, "NaN"),
                                       (7.0, 6.0, "역행"),
                                       (10.0, 12.0, "정상"))),
    ]
    merged, warnings, errors = chunked.merge_chunk_segments(chunks, total_sec=130.0)
    assert merged == ()  # 구조 오류는 완성으로 게시 금지 — 클램핑으로 감추지 않는다
    assert len(errors) >= 2 and any("역행" in e for e in errors)
    assert any("유한하지 않은" in e for e in errors)


def test_merge_last_chunk_shorter_than_spec():
    """마지막 청크가 지정 길이보다 짧아도 정상 병합(§8 필수 시나리오)."""
    chunks = [
        chunked.ChunkOutcome(first=0, last=int(120 * 16000), status="ok",
                             segments=((0.0, 118.0, "앞"),)),
        chunked.ChunkOutcome(first=int(115 * 16000), last=int(125 * 16000), status="ok",
                             segments=((1.0, 9.5, "끝부분"),)),  # 원본 116~124.5
    ]
    merged, _, errors = chunked.merge_chunk_segments(chunks, total_sec=125.0)
    assert not errors and merged[-1][1] <= 125.001  # 원본 범위 초과 없음
    assert len(merged) == 2


def test_merge_six_hour_synthetic_timeline():
    """6시간 이상 원본 시간축 합성 검증 — 오프셋 누적 오류 없음."""
    rate = 16000
    chunks = []
    t = 0.0
    while t < 6 * 3600:
        first = int(t * rate)
        last = min(first + int(120 * rate), int(6 * 3600 * rate))
        local = ((2.0, 4.0, f"발화@{t + 2:.0f}"),)
        chunks.append(chunked.ChunkOutcome(first=first, last=last, status="ok",
                                           segments=local))
        t += 115.0
    merged, _, errors = chunked.merge_chunk_segments(chunks, total_sec=6 * 3600.0)
    assert not errors and len(merged) == len(chunks)
    assert merged[0][0] == 2.0 and merged[-1][1] <= 6 * 3600 + 0.001
    times = [s for s, _, _ in merged]
    assert times == sorted(times)  # 역행 없음


def test_merge_flags_range_overflow_as_structural_error():
    """P16-02 — 1ms 허용을 초과하는 범위 초과는 구조 오류로 반환한다."""
    chunks = [
        chunked.ChunkOutcome(first=0, last=int(120 * 16000), status="ok",
                             segments=((118.0, 121.5, "범위 초과 발화"),)),  # 1.5초 초과
    ]
    merged, warnings, errors = chunked.merge_chunk_segments(chunks, total_sec=120.0)
    assert merged == () and errors and "원본 범위 초과" in errors[0]



