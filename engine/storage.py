"""Conservative preflight for desktop renders; never deletes or moves user files."""
from pathlib import Path
import shutil

MIB = 1024 * 1024
RESERVE = 256 * MIB

class DiskSpaceError(RuntimeError):
    pass

def require_space(directory: Path, estimated: int, operation: str) -> None:
    directory = Path(directory)
    free = shutil.disk_usage(directory).free
    required = max(0, int(estimated)) + RESERVE
    if free < required:
        raise DiskSpaceError(
            f"{operation}：磁盘空间不足（{directory}）。"
            f"当前约 {free/MIB:.0f} MB，可用空间建议至少 {required/MIB:.0f} MB。"
            "请选择空间较充足的安装位置或分批处理，再重试；不会自动删除您的文件。"
        )

def estimate_prepare(source_bytes: int) -> int:
    # Pack size depends on dimensions, motion and transparent codec. This is
    # an early warning estimate, not an output-size guarantee.
    return max(96 * MIB, min(1024 * MIB, max(0, int(source_bytes or 0)) * 2))

def estimate_render(duration: float | None, count: int = 1) -> int:
    # Approximate 16 Mbps and a minimum allowance for each rendered clip.
    try:
        seconds = max(0.0, float(duration or 0))
    except (ValueError, TypeError):
        seconds = 0.0
    return max(8 * MIB, int(seconds * 2 * MIB)) * max(0, int(count))
