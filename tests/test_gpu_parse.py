"""whisper_cpp_engine JSON 파싱·GPU 헤더 테스트 — 스파이크 out_dialog.json의 실제 구조 축소판."""

from whisper_cpp_engine import build_header_gpu, parse_transcription_json

SAMPLE_JSON = """
{
  "result": {"language": "ko"},
  "transcription": [
    {"timestamps": {"from": "00:00:00,000", "to": "00:00:02,200"},
     "offsets": {"from": 0, "to": 2200}, "text": " 아 추위감으로 어떻게 봤냐고"},
    {"timestamps": {"from": "00:00:02,200", "to": "00:00:03,880"},
     "offsets": {"from": 2200, "to": 3880}, "text": " 어?"},
    {"timestamps": {"from": "00:00:04,220", "to": "00:00:05,780"},
     "offsets": {"from": 4220, "to": 5780}, "text": "   "}
  ]
}
"""


def test_parses_offsets_ms_to_seconds_and_strips_text():
    segs = parse_transcription_json(SAMPLE_JSON)
    assert segs == [(0.0, 2.2, "아 추위감으로 어떻게 봤냐고"), (2.2, 3.88, "어?")]


def test_empty_text_segments_are_skipped():
    segs = parse_transcription_json(SAMPLE_JSON)
    assert all(text.strip() for _, _end, text in segs)


def test_gpu_header_keeps_lines_1_2_contract():
    header = build_header_gpu("clip.mp4", "large-v3", "ko")
    lines = header.splitlines()
    assert lines[0] == "# 대화 스크립트"
    assert "clip.mp4" in lines[1]
    assert lines[2] == "# 모델: large-v3 (whisper.cpp Vulkan) / 언어: ko"
