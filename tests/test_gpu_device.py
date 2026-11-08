"""장치 선택 판정 테스트 — 스펙 §6 정책 행렬(자동 폴백 / GPU 강제 / CPU 고정)."""

import pytest

from whisper_cpp_engine import DEVICE_CHOICES, device_id_for, resolve_device


def test_device_choices_display_and_ids():
    assert DEVICE_CHOICES == (("자동(기본)", "auto"), ("GPU(Vulkan)", "gpu"), ("CPU", "cpu"))
    assert device_id_for("GPU(Vulkan)") == "gpu"


def test_auto_uses_gpu_when_present():
    assert resolve_device("auto", gpu_cli_present=True, gpu_disabled=False) == "gpu"


def test_auto_falls_back_to_cpu_when_cli_missing():
    assert resolve_device("auto", gpu_cli_present=False, gpu_disabled=False) == "cpu"


def test_auto_falls_back_to_cpu_after_session_failure():
    assert resolve_device("auto", gpu_cli_present=True, gpu_disabled=True) == "cpu"


def test_manual_gpu_stays_gpu_even_when_disabled():
    # GPU 강제는 조용한 CPU 폴백 금지 — caller가 사전에 CLI 부재를 차단한다
    assert resolve_device("gpu", gpu_cli_present=True, gpu_disabled=True) == "gpu"


def test_cpu_stays_cpu():
    assert resolve_device("cpu", gpu_cli_present=True, gpu_disabled=False) == "cpu"
