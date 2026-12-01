import importlib.util
from pathlib import Path

spec = importlib.util.spec_from_file_location("latency_report", Path(__file__).resolve().parents[1] / "scripts" / "diagnostics" / "latency_report.py")
report = importlib.util.module_from_spec(spec)
spec.loader.exec_module(report)

LOG = [
    "2026-12-01 10:00:00 | src.speech.stt | INFO | stt:x:1 | [TIMING] STT: 200 ms",
    "2026-12-02 10:00:01 | src.speech.stt | INFO | stt:x:1 | [TIMING] STT: 1200.5 ms",
    "2026-12-02 10:00:02 | src.speech.tts | INFO | tts:x:1 | [TIMING] TTS generation: 900 ms | provider=edge",
    "2026-12-02 10:00:03 | src.core.assistant | INFO | a:x:1 | not a timing line",
]


def test_groups_stage_and_provider_and_applies_since():
    stages = report.parse(LOG, since="2026-12-02")
    assert stages == {"STT": [1200.5], "TTS generation [edge]": [900.0]}


def test_percentiles_and_budget_flagging():
    stages = {"STT": [100.0] * 4 + [5000.0] * 6}
    rows = report.summarise(stages)
    assert rows[0]["p50"] == 5000 and rows[0]["count"] == 10
    assert [row["stage"] for row in report.over_budget(rows)] == ["STT"]


def test_too_few_samples_never_fail_the_check():
    rows = report.summarise({"STT": [9999.0, 9999.0]})
    assert report.over_budget(rows) == []


def test_check_exit_code(tmp_path):
    log = tmp_path / "aiden.log"
    log.write_text("\n".join(f"2026-12-02 10:00:0{i} | x | INFO | y | [TIMING] STT: 5000 ms" for i in range(6)), encoding="utf-8")
    assert report.main(["--log", str(log), "--check"]) == 1
    assert report.main(["--log", str(log)]) == 0
