"""Conservative settings for a new desktop configuration."""

import logging
from dataclasses import dataclass

import psutil


GIB = 1024**3
logger = logging.getLogger(__name__)


@dataclass(frozen=True)
class DeviceCapacity:
    cpu_threads: int
    ram_bytes: int
    gpu_bytes: int


def detect_device_capacity() -> DeviceCapacity:
    try:
        threads = len(psutil.Process().cpu_affinity())
    except (AttributeError, NotImplementedError, psutil.Error):
        threads = psutil.cpu_count() or 1

    gpu_bytes = 0
    try:
        import torch

        if torch.cuda.is_available():
            gpu_bytes = torch.cuda.get_device_properties(torch.cuda.current_device()).total_memory
    except (ImportError, OSError, RuntimeError) as exc:
        logger.info("Could not inspect the PyTorch GPU for desktop defaults: %s", exc)

    return DeviceCapacity(threads, psutil.virtual_memory().total, gpu_bytes)


def apply_device_defaults(config, capacity: DeviceCapacity) -> None:
    use_gpu = capacity.gpu_bytes >= 3 * GIB
    limited = (
        capacity.cpu_threads <= 4 or capacity.ram_bytes < 12 * GIB
        or capacity.gpu_bytes < 5 * GIB
    )
    config.cli.use_gpu = use_gpu
    config.cli.batch_size = 1 if limited else 3
    config.cli.batch_concurrent = False
    config.cli.resource_protection = True
    config.detector.detection_size = 1536 if limited else 2048
    config.inpainter.inpainting_size = 1280
    config.upscale.tile_size = 256 if limited else 400
    config.colorizer.colorization_size = 1280 if limited else 2048
