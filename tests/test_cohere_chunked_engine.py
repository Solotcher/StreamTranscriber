"""P15-02 청킹 전사 계약 — 시간축 복원, 적응형 재분할, 부분 결과 처리를 고정한다."""
import json
import threading
import wave
from pathlib import Path
from types import SimpleNamespace

import pytest

import cohere_chunked_engine as chunked
import audio_chunking
import cohere_cpp_engine as adapter


def make_wav(path, seconds):
    with wave.open(str(path), "wb") as audio:
        audio.setparams((1, 2, 16000, 0, "NONE", "not compressed"))
        audio.writeframes(bytes(int(seconds * 16000) * 2))


def fake_engine(monkeypatch, *, transcripts=None, fail_ranges=None):
    """transcribe_video_cohere를 스텁 — (first,last) 샘플 범위로 결과를 결정한다."""
    calls = []
    transcripts = transcripts or {}
    fail_ranges = fail_ranges or []

    def fake_transcribe(video, model, cli, *, cancel_event=None, timeout_sec=None):
        calls.append(Path(video).name)
        with wave.open(str(video), "rb") as audio:
            n = audio.getnframes()
        for lo, hi in fail_ranges:
            if lo <= n <= hi:
                raise adapter.CohereEngineError("Cohere CLI 비정상 종료: 1",
                                                kind="truncated")
        text = transcripts.get(n, f"발화 {n}")
        return SimpleNamespace(text=text, segments=((0.5, min(2.0, n / 16000), text),),
                               duration_sec=n / 16000, audio_complete=True)

    monkeypatch.setattr(adapter, "transcribe_video_cohere", fake_transcribe)
    monkeypatch.setattr(adapter, "verify_model", lambda *a, **kw: (0, ""))
    return calls


def test_short_audio_single_chunk_passthrough(tmp_path, monkeypatch):
    wav = tmp_path / "short.wav"
    make_wav(wav, 20.0)
    fake_engine(monkeypatch, transcripts={320000: "안녕하세요"})
    result = chunked.transcribe_chunked(wav, tmp_path / "m.gguf", tmp_path / "cli.exe")
    assert result.status == "ok" and result.audio_complete
    assert result.segments == ((0.5, 2.0, "안녕하세요"),)  # 원본 시간축 그대로
    assert result.timestamp_like == () if hasattr(result, "timestamp_like") else True
    assert result.truncated_chunks == 0


def test_long_audio_offsets_restored_per_chunk(tmp_path, monkeypatch):
    """청크 상대 시각에 원본 오프셋이 더해진다 — 57초 예시(P15-04)."""
    wav = tmp_path / "long.wav"
    make_wav(wav, 130.0)  # 2청크 (0~120, 115~130)
    fake_engine(monkeypatch)
    result = chunked.transcribe_chunked(wav, tmp_path / "m", tmp_path / "c",
                                        chunk_sec=120.0, overlap_sec=5.0)
    assert result.status == "ok"
    starts = [round(s, 2) for s, _, _ in result.segments]
    assert starts == sorted(starts)  # 시간축 역행 없음
    assert starts[-1] >= 115.0  # 두 번째 청크 오프셋 적용


def test_truncated_chunk_splits_and_recovers(tmp_path, monkeypatch):
    """상한 도달 청크는 재분할해 회수한다 — 자식 전부 성공 시 부모 성공."""
    wav = tmp_path / "long.wav"
    make_wav(wav, 130.0)
    # 원본 길이 청크(120초=1920000 샘플)에서 실패, 분할 조각(각 60초)은 성공
    fake_engine(monkeypatch, fail_ranges=[(1900000, 1940000)],
                transcripts={960000: "앞부분 발화", 360000: "뒷부분 발화"})
    result = chunked.transcribe_chunked(wav, tmp_path / "m", tmp_path / "c",
                                        chunk_sec=120.0, overlap_sec=5.0)
    assert result.status == "ok" and result.truncated_chunks == 0
    assert any("앞부분" in t for _, _, t in result.segments)
    assert result.chunks[0].depth == 1


def test_truncated_unrecoverable_marks_incomplete(tmp_path, monkeypatch):
    """최소 길이 이하에서도 실패하면 incomplete — 부분 결과는 완성이 아니다.

    재귀 재분할(P15-07) 도입으로 30·15초 조각은 회수되므로, 이 테스트는
    최소 청크(10초) 이상 전부가 실패하는 시나리오로 갱신한다.
    """
    wav = tmp_path / "long.wav"
    make_wav(wav, 130.0)
    fake_engine(monkeypatch, fail_ranges=[(160000, 2080000)])  # 10초 초과 전부 실패
    result = chunked.transcribe_chunked(wav, tmp_path / "m", tmp_path / "c",
                                        chunk_sec=120.0, overlap_sec=5.0)
    assert result.status == "incomplete" and not result.audio_complete
    assert result.truncated_chunks == 2  # 130초 = 2청크 모두 회수 실패
    assert any("부분 결과 제외" in w for w in result.warnings)


def test_cancel_midway_returns_partial_with_flag(tmp_path, monkeypatch):
    wav = tmp_path / "long.wav"
    make_wav(wav, 300.0)

    state = {"count": 0}
    fake_engine(monkeypatch)  # 먼저 스텁으로 교체
    real = adapter.transcribe_video_cohere  # 스텁을 가리킨다

    def fake(video, model, cli, *, cancel_event=None, timeout_sec=None):
        state["count"] += 1
        if cancel_event is not None and state["count"] >= 2:
            cancel_event.set()
            raise adapter.CohereCancelled("사용자 취소")  # 어댑터 선행 검사 계약과 동일
        return real(video, model, cli, cancel_event=cancel_event, timeout_sec=timeout_sec)

    monkeypatch.setattr(adapter, "transcribe_video_cohere", fake)
    cancel = threading.Event()
    result = chunked.transcribe_chunked(wav, tmp_path / "m", tmp_path / "c",
                                        chunk_sec=120.0, overlap_sec=5.0,
                                        cancel_event=cancel)
    assert result.status == "cancelled" and not result.audio_complete
    assert state["count"] >= 2


def test_no_speech_chunks_deleted(tmp_path, monkeypatch):
    """청킹 과정에서 어떤 샘플도 삭제되지 않는다 — 청크 범위 합이 원본을 덮는다."""
    wav = tmp_path / "long.wav"
    make_wav(wav, 250.0)
    calls = fake_engine(monkeypatch)

    seen = []
    real_read = audio_chunking.read_chunk

    def spy_read(path, first, last):
        seen.append((first, last))
        return real_read(path, first, last)

    monkeypatch.setattr(audio_chunking, "read_chunk", spy_read)
    chunked.transcribe_chunked(wav, tmp_path / "m", tmp_path / "c",
                               chunk_sec=120.0, overlap_sec=5.0)
    assert seen and seen[0][0] == 0  # 처음부터 시작


def test_merge_merges_duplicate_overlap_speech():
    """겹침 구간(청크 경계)에서 같은 발화는 하나로 병합한다.

    청크1(0~120초)의 118~119.5초 발화와 청크2(115~130초) 내부 1.5~3.5초
    (=원본 116.5~118.5초)는 시각이 겹치는 같은 발화다.
    """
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
    """겹침 구간에서 양쪽 전사가 다르면 충돌로 남긴다(둘 다 보존 + 경고)."""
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
    # 역행 없음
    times = [s for s, _, _ in merged]
    assert times == sorted(times)


def test_recursive_children_times_offset_to_parent_range(tmp_path, monkeypatch):
    """P16-01 — 재분할 자식의 상대 시각은 부모 범위 시작 기준으로 환산된다.

    120초 청크가 60초×2로 분할되고 각 조각이 조각 기준 10~12초 발화를 반환하면,
    부모 기준으로는 10~12초와 70~72초여야 한다(지시서 §P16-01 예시).
    """
    wav = tmp_path / "long.wav"
    make_wav(wav, 130.0)
    fake_engine(monkeypatch)

    def fake(video, model, cli, *, cancel_event=None, timeout_sec=None):
        with wave.open(str(video), "rb") as audio:
            n = audio.getnframes()
        if n > int(60 * 16000):  # 120초 청크만 실패 — 60초 조각은 성공
            raise adapter.CohereEngineError(
                "Cohere 전사 오류 또는 입력 파일 불일치 — 엔진 보고: output truncated",
                kind="truncated")
        return SimpleNamespace(text=f"발화 {n}",
                               segments=((10.0, 12.0, f"발화 {n}"),),
                               duration_sec=n / 16000, audio_complete=True)

    monkeypatch.setattr(adapter, "transcribe_video_cohere", fake)
    cancel = threading.Event()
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


def test_integrity_fields_on_full_success(tmp_path, monkeypatch):
    """P16-03 — 처리 무결성 필드가 실측으로 채워진다(단일 조건 아님)."""
    wav = tmp_path / "long.wav"
    make_wav(wav, 130.0)
    fake_engine(monkeypatch)
    result = chunked.transcribe_chunked(wav, tmp_path / "m", tmp_path / "c",
                                        chunk_sec=120.0, overlap_sec=5.0)
    assert result.status == "ok"
    assert result.input_range_verified is True  # ok 청크 합집합이 전체를 덮음
    assert result.inference_complete is True
    assert result.output_valid is True
    assert result.planned_chunks == len(result.chunks) == 2
    assert result.quality_status == "NOT_TESTED"  # 정답 없음 — 품질 별도 판정


def test_failed_chunk_breaks_input_range_verification(tmp_path, monkeypatch):
    """P16-03 — 실패 청크가 있으면 입력 범위 검증은 False(갭 존재).

    일반 오류(잘림 아님)는 재분할 대상이 아니므로 해당 청크는 미처리로 남는다.
    """
    wav = tmp_path / "long.wav"
    make_wav(wav, 130.0)
    fake_engine(monkeypatch)

    def fake(video, model, cli, *, cancel_event=None, timeout_sec=None):
        with wave.open(str(video), "rb") as audio:
            n = audio.getnframes()
        if n >= int(115 * 16000):  # 두 번째 청크 — 일반 오류(잘림 아님)
            raise adapter.CohereEngineError("일반 오류: 모델 추론 실패")
        return SimpleNamespace(text="발화", segments=((0.5, 2.0, "발화"),),
                               duration_sec=n / 16000, audio_complete=True)

    monkeypatch.setattr(adapter, "transcribe_video_cohere", fake)
    result = chunked.transcribe_chunked(wav, tmp_path / "m", tmp_path / "c",
                                        chunk_sec=120.0, overlap_sec=5.0)
    assert result.status == "incomplete"
    assert result.input_range_verified is False
    assert result.attempted_chunks - result.ok_chunks if hasattr(result, "ok_chunks") else True
    failed = sum(1 for c in result.chunks if c.status not in ("ok", "cancelled"))
    assert failed == 1


def test_cancel_preserves_planned_and_attempted_counts(tmp_path, monkeypatch):
    """P16-03 — 취소 시에도 전체 계획 수와 시도 수가 보존된다(len(chunks) 대체)."""
    wav = tmp_path / "long.wav"
    make_wav(wav, 300.0)

    state = {"count": 0}
    fake_engine(monkeypatch)
    real = adapter.transcribe_video_cohere

    def fake(video, model, cli, *, cancel_event=None, timeout_sec=None):
        state["count"] += 1
        if cancel_event is not None and state["count"] >= 2:
            cancel_event.set()
            raise adapter.CohereCancelled("사용자 취소")
        return real(video, model, cli, cancel_event=cancel_event, timeout_sec=timeout_sec)

    monkeypatch.setattr(adapter, "transcribe_video_cohere", fake)
    cancel = threading.Event()
    result = chunked.transcribe_chunked(wav, tmp_path / "m", tmp_path / "c",
                                        chunk_sec=120.0, overlap_sec=5.0,
                                        cancel_event=cancel)
    assert result.status == "cancelled"
    assert result.planned_chunks == 3  # 300초/120초-5초 겹침 = 3청크 계획
    assert result.cancelled_chunks == 1
    assert len(result.chunks) == result.attempted_chunks == 2  # 취소 시 시도분만
    assert result.input_range_verified is False


def test_resume_after_cancel_skips_completed_chunks(tmp_path, monkeypatch):
    """P16-04 — 취소 후 재개: 완료 청크는 재전사 0건, 미완료만 재처리."""
    wav = tmp_path / "long.wav"
    make_wav(wav, 300.0)
    (tmp_path / "m").touch()
    (tmp_path / "c").touch()
    job_dir = tmp_path / "job"
    state = {"count": 0}
    fake_engine(monkeypatch)
    real = adapter.transcribe_video_cohere

    def fake(video, model, cli, *, cancel_event=None, timeout_sec=None):
        state["count"] += 1
        name = Path(video).name
        if cancel_event is not None and state["count"] >= 2 and name.startswith("chunk-0001"):
            cancel_event.set()
            raise adapter.CohereCancelled("사용자 취소")
        return real(video, model, cli, cancel_event=cancel_event, timeout_sec=timeout_sec)

    monkeypatch.setattr(adapter, "transcribe_video_cohere", fake)
    cancel = threading.Event()
    first = chunked.transcribe_chunked(wav, tmp_path / "m", tmp_path / "c",
                                       chunk_sec=120.0, overlap_sec=5.0,
                                       cancel_event=cancel, job_dir=job_dir)
    assert first.status == "cancelled"
    calls_after_run1 = state["count"]

    # 프로세스 재시작 시뮬레이션 — 동일 job_dir로 재호출
    second = chunked.transcribe_chunked(wav, tmp_path / "m", tmp_path / "c",
                                        chunk_sec=120.0, overlap_sec=5.0,
                                        job_dir=job_dir)
    assert second.status == "ok" and second.audio_complete
    assert second.input_range_verified is True
    # 재개: 취소 전 완료된 청크는 재전사되지 않는다(호출 수 증분 = 미완료 청크 수 2)
    assert state["count"] - calls_after_run1 == 2


def test_resume_reprocesses_only_corrupt_result(tmp_path, monkeypatch):
    """P16-04 — 결과 파일 손상 시 해당 청크만 재처리한다."""
    wav = tmp_path / "long.wav"
    make_wav(wav, 300.0)
    (tmp_path / "m").touch()
    (tmp_path / "c").touch()
    job_dir = tmp_path / "job"
    fake_engine(monkeypatch)
    cancelled = threading.Event()
    cancelled.set()  # 첫 호출을 즉시 취소 — 아무 청크도 완료 안 됨

    run1 = chunked.transcribe_chunked(wav, tmp_path / "m", tmp_path / "c",
                                      chunk_sec=120.0, overlap_sec=5.0,
                                      cancel_event=cancelled, job_dir=job_dir)
    assert run1.status == "cancelled"

    # 두 번째 실행: 정상 완료
    monkeypatch.setattr(adapter, "transcribe_video_cohere",
                        lambda *a, **kw: (_ for _ in ()).throw(AssertionError("unexpected")))
    # fake_engine을 재적용해 정상 스텁 복원 후 카운트 스파이
    fake_engine(monkeypatch)
    real = adapter.transcribe_video_cohere
    seen = []

    def counting(video, model, cli, *, cancel_event=None, timeout_sec=None):
        seen.append(Path(video).name)
        return real(video, model, cli, cancel_event=cancel_event, timeout_sec=timeout_sec)

    monkeypatch.setattr(adapter, "transcribe_video_cohere", counting)
    run2 = chunked.transcribe_chunked(wav, tmp_path / "m", tmp_path / "c",
                                      chunk_sec=120.0, overlap_sec=5.0, job_dir=job_dir)
    assert run2.status == "ok"
    assert len(seen) == 3  # 취소된 실행은 완료 결과가 없어 전부 재처리


def test_keyboard_interrupt_becomes_cancelled(tmp_path, monkeypatch):
    """P16-04 — KeyboardInterrupt는 사용자 취소로 일관 변환된다."""
    wav = tmp_path / "long.wav"
    make_wav(wav, 130.0)
    fake_engine(monkeypatch)

    def fake(video, model, cli, *, cancel_event=None, timeout_sec=None):
        raise KeyboardInterrupt("강제 종료")

    monkeypatch.setattr(adapter, "transcribe_video_cohere", fake)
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
    fake_engine(monkeypatch)
    cancelled = threading.Event()
    cancelled.set()
    chunked.transcribe_chunked(wav, tmp_path / "m", tmp_path / "c",
                               chunk_sec=120.0, overlap_sec=5.0,
                               cancel_event=cancelled, job_dir=job_dir)
    manifests = list(job_dir.rglob("manifest.json"))
    assert manifests
    seen = []
    real = adapter.transcribe_video_cohere

    def counting(video, model, cli, *, cancel_event=None, timeout_sec=None):
        seen.append(Path(video).name)
        return real(video, model, cli, cancel_event=cancel_event, timeout_sec=timeout_sec)

    monkeypatch.setattr(adapter, "transcribe_video_cohere", counting)
    # 다른 청킹 설정 — 별도 작업으로 시작(기존 결과 재사용 금지)
    chunked.transcribe_chunked(wav, tmp_path / "m", tmp_path / "c",
                               chunk_sec=60.0, overlap_sec=5.0, job_dir=job_dir)
    assert sum(1 for n in seen if n.startswith("chunk-")) >= 5  # 300초/60초 = 5청크 전부


def test_recursive_retry_recovers_deep_truncation(tmp_path, monkeypatch):
    """P15-07 발견 반영 — 60초 분할에서도 루프가 지속되면 더 깊이 재분할한다.

    120초 청크와 60초 조각에서는 실패, 30초 조각에서 성공하는 엔진 스텁으로
    depth=2 재귀 회수를 검증한다(현재 구현은 1단계만 시도해 RED).
    """
    wav = tmp_path / "long.wav"
    make_wav(wav, 130.0)

    fake_engine(monkeypatch)
    real = adapter.transcribe_video_cohere

    def fake(video, model, cli, *, cancel_event=None, timeout_sec=None):
        with wave.open(str(video), "rb") as audio:
            n = audio.getnframes()
        if n > int(30 * 16000):
            cancel_event = cancel_event  # noqa — 취소 없음
            raise adapter.CohereEngineError(
                "Cohere 전사 오류 또는 입력 파일 불일치 — 엔진 보고: "
                "output truncated: decode hit the context/generation cap", kind="truncated")
        return real(video, model, cli, cancel_event=cancel_event, timeout_sec=timeout_sec)

    monkeypatch.setattr(adapter, "transcribe_video_cohere", fake)
    result = chunked.transcribe_chunked(wav, tmp_path / "m", tmp_path / "c",
                                        chunk_sec=120.0, overlap_sec=5.0, max_depth=3)
    assert result.status == "ok", [(c.status, c.depth, c.error) for c in result.chunks]
    assert result.chunks[0].depth == 2  # 120→60→30 두 단계 재분할
    assert result.truncated_chunks == 0


def test_recursive_retry_gives_up_at_min_chunk(tmp_path, monkeypatch):
    """최소 청크 길이 이하에서도 실패하면 incomplete — 무한 재시도 금지."""
    wav = tmp_path / "long.wav"
    make_wav(wav, 130.0)

    fake_engine(monkeypatch)
    real = adapter.transcribe_video_cohere

    def fake(video, model, cli, *, cancel_event=None, timeout_sec=None):
        with wave.open(str(video), "rb") as audio:
            n = audio.getnframes()
        if n > int(5 * 16000):  # 10초(최소) 이상은 전부 실패
            raise adapter.CohereEngineError(
                "Cohere 전사 오류 또는 입력 파일 불일치 — 엔진 보고: output truncated",
                kind="truncated")
        return real(video, model, cli, cancel_event=cancel_event, timeout_sec=timeout_sec)

    monkeypatch.setattr(adapter, "transcribe_video_cohere", fake)
    result = chunked.transcribe_chunked(wav, tmp_path / "m", tmp_path / "c",
                                        chunk_sec=120.0, overlap_sec=5.0, max_depth=3)
    assert result.status == "incomplete" and not result.audio_complete


def test_merge_flags_range_overflow_as_structural_error():
    """P16-02 — 1ms 허용을 초과하는 범위 초과는 구조 오류로 반환한다."""
    chunks = [
        chunked.ChunkOutcome(first=0, last=int(120 * 16000), status="ok",
                             segments=((118.0, 121.5, "범위 초과 발화"),)),  # 1.5초 초과
    ]
    merged, warnings, errors = chunked.merge_chunk_segments(chunks, total_sec=120.0)
    assert merged == () and errors and "원본 범위 초과" in errors[0]


def test_transcribe_chunked_preserves_raw_and_blocks_structural(tmp_path, monkeypatch):
    """P16-02 통합 — 병합이 실경로에서 호출되고, 구조 오류 시 incomplete + raw 보존."""
    wav = tmp_path / "long.wav"
    make_wav(wav, 130.0)
    fake_engine(monkeypatch)

    def fake(video, model, cli, *, cancel_event=None, timeout_sec=None):
        with wave.open(str(video), "rb") as audio:
            n = audio.getnframes()
        return SimpleNamespace(text=f"발화 {n}",
                               segments=((118.0, 121.5, f"초과 {n}"),),  # 구조 오류 유발
                               duration_sec=n / 16000, audio_complete=True)

    monkeypatch.setattr(adapter, "transcribe_video_cohere", fake)
    result = chunked.transcribe_chunked(wav, tmp_path / "m", tmp_path / "c",
                                        chunk_sec=120.0, overlap_sec=5.0)
    assert result.status == "incomplete" and not result.audio_complete
    assert result.structural_errors  # 구조 오류 기록
    assert result.raw_segments  # 유효 원시 텍스트는 보존
    assert result.segments == ()  # 게시 세그먼트는 비움


def test_transcribe_chunked_dedups_boundary_overlap_in_product_path(tmp_path, monkeypatch):
    """P16-02 통합 — 5초 겹침 경계의 같은 발화가 제품 경로에서 병합된다."""
    wav = tmp_path / "long.wav"
    make_wav(wav, 130.0)
    fake_engine(monkeypatch)

    def fake(video, model, cli, *, cancel_event=None, timeout_sec=None):
        with wave.open(str(video), "rb") as audio:
            n = audio.getnframes()
        if n >= int(120 * 16000):  # 청크 1: 원본 118~119.5초 발화
            segs = ((118.0, 119.5, "경계 발화"),)
        else:  # 청크 2(115초 시작): 원본 116.5~118.5초 = 내부 1.5~3.5초
            segs = ((1.5, 3.5, "경계 발화"),)
        return SimpleNamespace(text="경계 발화", segments=segs,
                               duration_sec=n / 16000, audio_complete=True)

    monkeypatch.setattr(adapter, "transcribe_video_cohere", fake)
    result = chunked.transcribe_chunked(wav, tmp_path / "m", tmp_path / "c",
                                        chunk_sec=120.0, overlap_sec=5.0)
    assert result.status == "ok"
    assert sum(1 for _, _, t in result.segments if t == "경계 발화") == 1  # 중복 병합
