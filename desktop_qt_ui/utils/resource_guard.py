"""Resource protection for one desktop translation task."""

import asyncio
import logging
import threading
from contextlib import ExitStack
from dataclasses import dataclass

import psutil


logger = logging.getLogger(__name__)
MIB = 1024**2


@dataclass(frozen=True)
class ResourcePressure:
    resource: str
    value: int
    limit: int


class ResourceGuard:
    def __init__(self, cli):
        self.cpu_limit = cli.get('resource_cpu_percent', 95)
        self.ram_limit = cli.get('resource_ram_percent', 85)
        self.vram_limit = cli.get('resource_vram_percent', 80)
        self._cpu_pressure = None
        self._cpu_samples = 0
        self._stopped = threading.Event()
        self._thread = None
        self._restore = ExitStack()
        self._thread_settings = []
        self._cuda = None

    def start(self):
        self._thread = threading.Thread(target=self._watch_cpu, name='mangat-resource-monitor', daemon=True)
        self._thread.start()

    def _watch_cpu(self):
        psutil.cpu_percent()  # Prime the per-thread CPU counters.
        while not self._stopped.wait(1):
            self._observe_cpu(psutil.cpu_percent())

    def _observe_cpu(self, usage):
        self._cpu_samples = self._cpu_samples + 1 if usage >= self.cpu_limit else 0
        self._cpu_pressure = (ResourcePressure('CPU', round(usage), self.cpu_limit)
                              if self._cpu_samples >= 5 else None)

    def configure(self, params):
        import cv2
        import torch
        from manga_translator.utils.onnx_runtime import is_onnx_gpu_disabled, set_onnx_gpu_disabled

        params['batch_concurrent'] = False
        self._restore.callback(set_onnx_gpu_disabled, is_onnx_gpu_disabled())
        params['disable_onnx_gpu'] = True

        try:
            cpus = len(psutil.Process().cpu_affinity())
        except (AttributeError, NotImplementedError, psutil.Error):
            cpus = psutil.cpu_count() or 1
        threads = max(1, cpus * self.cpu_limit // 100)
        for get_threads, set_threads in (
            (torch.get_num_threads, torch.set_num_threads),
            (cv2.getNumThreads, cv2.setNumThreads),
        ):
            previous_threads = get_threads()
            self._restore.callback(set_threads, previous_threads)
            if previous_threads > threads:
                set_threads(threads)
            self._thread_settings.append((get_threads, set_threads))

        if params.get('use_gpu') and not self._configure_cuda(torch):
            params['use_gpu'] = False
            logger.info('Resource protection selected CPU for this task because a CUDA budget was unavailable.')

    def _configure_cuda(self, torch):
        cuda = torch.cuda
        if not cuda.is_available() or torch.backends.mps.is_available():
            return False
        try:
            device = cuda.current_device()
            previous_fraction = cuda.get_per_process_memory_fraction(device)
            cuda.empty_cache()
            free, total = cuda.mem_get_info(device)
            reserved = cuda.memory_reserved(device)
            other_usage = max(0, total - free - reserved)
            budget = min(int(total * previous_fraction), total * self.vram_limit // 100 - other_usage)
            if budget - reserved < 512 * MIB:
                return False
            cuda.set_per_process_memory_fraction(budget / total, device)
        except (AttributeError, RuntimeError) as exc:
            logger.warning('Could not apply the CUDA allocator limit: %s', exc)
            return False

        self._restore.callback(cuda.set_per_process_memory_fraction, previous_fraction, device)
        self._restore.callback(cuda.empty_cache)
        self._cuda = cuda, device
        logger.info('Resource protection set a PyTorch CUDA allocation budget of %d MiB.', budget // MIB)
        return True

    def _read_pressure(self):
        ram = psutil.virtual_memory().percent
        if ram >= self.ram_limit:
            return ResourcePressure('RAM', round(ram), self.ram_limit)
        if self._cuda is not None:
            cuda, device = self._cuda
            try:
                free, total = cuda.mem_get_info(device)
            except RuntimeError as exc:
                logger.warning('Could not read CUDA memory usage: %s', exc)
            else:
                usage = (total - free) * 100 / total
                if usage >= self.vram_limit:
                    return ResourcePressure('VRAM', round(usage), self.vram_limit)
        return self._cpu_pressure

    def fallback_to_cpu(self, notify, use_cpu, pressure=None):
        use_cpu()
        self._cuda = None
        notify('cpu_fallback_oom' if pressure is None else 'cpu_fallback', pressure)

    async def wait_for_capacity(self, notify, *, reclaim=None, use_cpu=None):
        waiting_on = None
        reclaimed_ram = False
        while pressure := self._read_pressure():
            if pressure.resource == 'VRAM' and use_cpu is not None:
                self.fallback_to_cpu(notify, use_cpu, pressure)
                continue
            if waiting_on != pressure.resource:
                notify('waiting', pressure)
                waiting_on = pressure.resource
            if pressure.resource == 'RAM' and reclaim is not None and not reclaimed_ram:
                reclaim()
                reclaimed_ram = True
                continue
            if pressure.resource == 'CPU':
                for get_threads, set_threads in self._thread_settings:
                    current_threads = get_threads()
                    if current_threads > 1:
                        set_threads(max(1, current_threads // 2))
            await asyncio.sleep(1)
        if waiting_on is not None:
            notify('resumed', None)

    def stop(self):
        self._stopped.set()
        if self._thread is not None:
            self._thread.join()

    def restore(self):
        try:
            self._restore.close()
        except Exception:
            logger.exception('Could not restore all runtime settings after translation.')
