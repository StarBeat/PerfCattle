"""Tests for Adreno perfcounter helper integration."""
from perfcattle.collector.gpu_counters import GpuBandwidth
from perfcattle.collector.gpu_stats import GpuStats


def test_parse_snapdragon_metrics_json():
    output = (
        "some warning\n"
        '{"gpu_bw_read": 12.5, "shaders_stalled_pct": 3.25, '
        '"texture_mem_read_mbps": 8, "bad": "ignored", "flag": true}\n'
    )
    data = GpuBandwidth._parse_metrics_output(output)
    assert data == {
        "gpu_bw_read": 12.5,
        "shaders_stalled_pct": 3.25,
        "texture_mem_read_mbps": 8,
    }


def test_gpu_bandwidth_uses_metrics_command(monkeypatch):
    sampler = GpuBandwidth("device-1")
    monkeypatch.setattr(sampler, "prepare", lambda: True)
    commands = []

    def shell(cmd, timeout=10):
        commands.append(cmd)
        return 0, '{"gpu_util_pct": 42.0, "gpu_bw_read": 10.0}', ""

    monkeypatch.setattr(sampler, "_shell", shell)
    assert sampler.sample() == {"gpu_util_pct": 42.0, "gpu_bw_read": 10.0}
    assert any("--metrics" in cmd for cmd in commands)


def test_gpu_bandwidth_falls_back_to_legacy_csv(monkeypatch):
    sampler = GpuBandwidth("device-1")
    monkeypatch.setattr(sampler, "prepare", lambda: True)
    outputs = iter([
        (0, "{}", ""),
        (0, "t_ms,read_MBps,write_MBps\n1000,12.5,8.0\n", ""),
    ])

    def shell(cmd, timeout=10):
        return next(outputs)

    monkeypatch.setattr(sampler, "_shell", shell)
    assert sampler.sample() == {"gpu_bw_read": 12.5, "gpu_bw_write": 8.0}


def test_gpu_stats_merges_helper_metrics(monkeypatch):
    class FakeBandwidth(object):
        def sample(self):
            return {"gpu_util_pct": 42.0, "sp_mem_read_mbps": 10.0}

    stats = GpuStats("device-1")
    monkeypatch.setattr(stats, "probe", lambda: {})
    monkeypatch.setattr(stats, "_gpu_memory", lambda: {"gpu_mem_total": 2.0})
    monkeypatch.setattr(stats, "_bandwidth", FakeBandwidth())

    data = stats.sample()
    assert data["gpu_util_pct"]["value"] == 42.0
    assert data["gpu_util_pct"]["unit"] == "percent"
    assert data["sp_mem_read_mbps"]["value"] == 10.0
    assert data["sp_mem_read_mbps"]["unit"] == "MB/s"
    assert data["gpu_mem_total"]["value"] == 2.0
