from unittest.mock import patch
from backend.monitor import HardwareMonitor


def test_nvidia_unsupported_power_does_not_hide_memory_or_temperature():
    original = __import__('subprocess').check_output
    def output(args, **kw):
        if args[0] == 'nvidia-smi':
            query = args[1]
            if 'utilization.gpu' in query:
                return b'17, 1536, 6144, 62, [N/A], [N/A], [N/A], [N/A]\\n'
            if 'name' in query:
                return b'NVIDIA test GPU\\n'
        return original(args, **kw)
    with patch('backend.monitor.subprocess.check_output', side_effect=output):
        stats = HardwareMonitor().get_stats()
    assert stats['vram_total_gb'] == 6.0
    assert stats['vram_used_gb'] == 1.5
    assert stats['gpu_temp'] == 62
    assert stats['gpu_power_w'] is None
