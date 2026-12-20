"""Step 38: what the machine was doing during an eval run (memory, swap, models loaded)."""

import io
import json

from rca.telemetry import system


def test_readings_are_parsed_from_the_tools_output() -> None:
    assert (
        system.parse_swap_used_mb("total = 9216.00M  used = 7588.38M  free = 1627.62M") == 7588.38
    )
    assert system.parse_swap_used_mb("total = 2.00G  used = 1.50G  free = 0.50G") == 1536.0
    assert system.parse_swap_used_mb("nonsense") is None
    assert system.parse_free_percent("System-wide memory free percentage: 73%") == 73
    assert system.parse_free_percent("") is None
    assert system.PRESSURE_LEVELS["4"] == "critical"


def test_a_snapshot_records_the_machine_memory_and_loaded_models(monkeypatch) -> None:
    outputs = {
        ("sysctl", "-n", "hw.model"): "Mac15,7",
        ("sysctl", "-n", "machdep.cpu.brand_string"): "Apple M3 Pro",
        ("sysctl", "-n", "hw.memsize"): "19327352832",
        ("sysctl", "-n", "vm.swapusage"): "total = 9216.00M  used = 512.00M  free = 8704.00M",
        ("sysctl", "-n", "kern.memorystatus_vm_pressure_level"): "2",
        ("memory_pressure", "-Q"): "System-wide memory free percentage: 41%",
        ("ps", "-o", "rss=", "-p"): "204800",
    }
    monkeypatch.setattr(
        system, "_run", lambda *args: outputs.get(args if args[0] != "ps" else args[:4])
    )
    ps = {
        "models": [
            {"name": "qwen3.5:4b", "size": 4_000_000_000, "size_vram": 3_000_000_000},
            {"x": 1},
        ]
    }
    monkeypatch.setattr(
        system.urllib.request, "urlopen", lambda url, timeout: io.BytesIO(json.dumps(ps).encode())
    )

    snap = system.system_snapshot("http://user:secret@localhost:11434/")

    assert snap["machine"] == {"model": "Mac15,7", "cpu": "Apple M3 Pro", "ram_gb": 18.0}
    assert snap["swap_used_mb"] == 512.0 and snap["memory_pressure"] == "warn"
    assert snap["memory_free_percent"] == 41 and snap["process_rss_mb"] == 200.0
    assert snap["process_peak_rss_mb"] > 0
    assert snap["ollama"] == {
        "url": "http://localhost:11434",  # never the credentials
        "loaded": [{"name": "qwen3.5:4b", "size_mb": 3814.7, "vram_mb": 2861.0}],
    }


def test_a_snapshot_never_fails_where_the_tools_are_missing(monkeypatch) -> None:
    monkeypatch.setattr(system, "_run", lambda *args: None)

    def refused(url, timeout):
        raise ConnectionRefusedError(61, "Connection refused")

    monkeypatch.setattr(system.urllib.request, "urlopen", refused)
    snap = system.system_snapshot("http://localhost:11434")
    assert snap["machine"] == {"model": None, "cpu": None, "ram_gb": None}
    assert snap["swap_used_mb"] is None and snap["memory_pressure"] is None
    assert "ConnectionRefusedError" in snap["ollama"]["error"]
    assert system.system_snapshot(None)["ollama"] is None


def test_odd_ollama_answers_and_addresses_never_fail_a_run(monkeypatch) -> None:
    # Review of step 38: a null size raised outside the guard, so an eval died after its work.
    monkeypatch.setattr(system, "_run", lambda *args: None)
    seen = []

    def answer(url, timeout):
        seen.append(url)
        body = {"models": [{"name": "m", "size": None, "size_vram": "5"}]}
        return io.BytesIO(json.dumps(body).encode())

    monkeypatch.setattr(system.urllib.request, "urlopen", answer)
    snap = system.system_snapshot("http://localhost:11434")
    assert snap["ollama"]["loaded"] == [{"name": "m", "size_mb": None, "vram_mb": None}]

    for url, root in (
        ("http://[::1]:11434", "http://[::1]:11434"),
        ("localhost:11434", "http://localhost:11434"),
        ("https://user:pw@gpu.lan/ollama/", "https://gpu.lan/ollama"),
        ("http://localhost:abc", "http://localhost:abc"),
    ):
        assert system.system_snapshot(url)["ollama"]["url"] == root, url
    assert seen[-1] == "http://localhost:abc/api/ps"
