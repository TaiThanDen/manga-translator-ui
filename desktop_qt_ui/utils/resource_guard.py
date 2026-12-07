"""Resource protection for one desktop translation task."""

import asyncio
import logging
import threading
from contextlib import ExitStack, contextmanager
from dataclasses import dataclass

import psutil


logger = logging.getLogger(__name__)
MIB = 1024**2
MIN_CUDA_HEADROOM = 512 * MIB
CUDA_SAFETY_MARGIN = 128 * MIB
# DBNet FP32 on padded inputs. The local 2048 pilot used about 352 bytes per pixel
# for activations and temporary tensors on the common 1536 × 2048 input.
DBNET_BYTES_PER_PIXEL = 368
DBNET_COLD_WEIGHTS = 320 * MIB
DETECTION_AUXILIARY_HEADROOM = 80 * MIB
VRAM_RECOVERY_MARGIN = 10  # Percentage points below the CPU fallback threshold.
MAX_CPU_PAGES_BEFORE_GPU_RETRY = 8


@dataclass(frozen=True)
class ResourcePressure:
    resource: str
    value: int
    limit: int


class ResourceGuard:
    def __init__(self, cli):
        self.cpu_limit = cli.get('resource_cpu_percent', 85)
        self.ram_limit = cli.get('resource_ram_percent', 85)
        self.vram_limit = cli.get('resource_vram_percent', 80)
        self._cpu_pressure = None
        self._cpu_samples = 0
        self._stopped = threading.Event()
        self._thread = None
        self._restore = ExitStack()
        self._thread_settings = []
        self._cuda = None
        self._using_cuda = False
        self._cpu_retry_delay = 0
        self._cpu_pages_remaining = 0
        self._detection_peaks = {}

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
            logger.info('Resource protection started on CPU because a CUDA budget was unavailable.')

    def _configure_cuda(self, torch):
        cuda = torch.cuda
        if not cuda.is_available() or torch.backends.mps.is_available():
            return False
        try:
            device = cuda.current_device()
            previous_fraction = cuda.get_per_process_memory_fraction(device)
        except (AttributeError, RuntimeError) as exc:
            logger.warning('Could not initialize the CUDA allocator limit: %s', exc)
            return False

        self._cuda = cuda, device, previous_fraction
        self._restore.callback(cuda.set_per_process_memory_fraction, previous_fraction, device)
        self._restore.callback(cuda.empty_cache)
        return self._apply_cuda_budget() is not None

    def _apply_cuda_budget(self, *, resume_limit=None, stage_headroom=None):
        cuda, device, previous_fraction = self._cuda
        try:
            if stage_headroom is None:
                cuda.empty_cache()
            free, total = cuda.mem_get_info(device)
            usage = (total - free) * 100 / total
            if resume_limit is not None and usage > resume_limit:
                return None
            reserved = cuda.memory_reserved(device)
            other_usage = max(0, total - free - reserved)
            budget = min(int(total * previous_fraction),
                         total * self.vram_limit // 100 - other_usage - CUDA_SAFETY_MARGIN)
            used = reserved if stage_headroom is None else cuda.memory_allocated(device)
            needed = MIN_CUDA_HEADROOM if stage_headroom is None else stage_headroom
            if budget - used < needed:
                return None
            cuda.set_per_process_memory_fraction(budget / total, device)
        except (AttributeError, RuntimeError) as exc:
            logger.warning('Could not apply the CUDA allocator limit: %s', exc)
            return None

        self._using_cuda = True
        logger.info('Resource protection set a PyTorch CUDA allocation budget of %d MiB.', budget // MIB)
        return usage

    @staticmethod
    def detection_work_pixels(shape, size):
        short, long = sorted(shape[:2])
        if long > 2.5 * size and long > 3 * short:
            # Long-image rearrangement can run four square tiles in one forward call.
            return 4 * size**2
        padded_long = (size + 255) // 256 * 256
        padded_short = (max(1, round(short * size / long)) + 255) // 256 * 256
        return padded_long * padded_short

    def can_run_detection(self, work_pixels, *, cold, auxiliary):
        key = work_pixels, cold, auxiliary
        needed = work_pixels * DBNET_BYTES_PER_PIXEL
        if cold:
            needed += DBNET_COLD_WEIGHTS
        if auxiliary:
            needed += DETECTION_AUXILIARY_HEADROOM
        needed = max(needed, self._detection_peaks.get(key, 0))
        return self._using_cuda and self._apply_cuda_budget(stage_headroom=needed) is not None

    @contextmanager
    def measure_detection(self, work_pixels, *, cold, auxiliary):
        cuda, device, _ = self._cuda
        before = cuda.memory_allocated(device)
        cuda.reset_peak_memory_stats(device)
        yield
        peak = cuda.max_memory_allocated(device) - before
        key = work_pixels, cold, auxiliary
        self._detection_peaks[key] = max(self._detection_peaks.get(key, 0), peak)

    @contextmanager
    def protect_detection(self, shape, size, *, cold, auxiliary, notify, reclaim, use_cpu):
        work_pixels = self.detection_work_pixels(shape, size)
        if self._using_cuda:
            fits = self.can_run_detection(work_pixels, cold=cold, auxiliary=auxiliary)
            if not fits:
                reclaim()
                fits = self.can_run_detection(work_pixels, cold=cold, auxiliary=auxiliary)
            if fits:
                with self.measure_detection(work_pixels, cold=cold, auxiliary=auxiliary):
                    yield
                return
            logger.info('CUDA preflight moved text detection at size %s to CPU before inference.', size)
            self.fallback_to_cpu(notify, use_cpu, preflight=True)
        yield

    def resume_cuda_for_next_page(self, notify, use_gpu):
        if self._cuda is None or self._using_cuda:
            return
        if self._cpu_pages_remaining:
            self._cpu_pages_remaining -= 1
            return
        if self._read_pressure() is not None:
            return

        resume_limit = max(0, self.vram_limit - VRAM_RECOVERY_MARGIN)
        usage = self._apply_cuda_budget(resume_limit=resume_limit)
        if usage is not None:
            use_gpu()
            notify('gpu_resumed', ResourcePressure('VRAM', round(usage), resume_limit))

    def _read_pressure(self):
        ram = psutil.virtual_memory().percent
        if ram >= self.ram_limit:
            return ResourcePressure('RAM', round(ram), self.ram_limit)
        if self._using_cuda:
            cuda, device, _ = self._cuda
            try:
                free, total = cuda.mem_get_info(device)
            except RuntimeError as exc:
                logger.warning('Could not read CUDA memory usage: %s', exc)
            else:
                usage = (total - free) * 100 / total
                if usage >= self.vram_limit:
                    return ResourcePressure('VRAM', round(usage), self.vram_limit)
        return self._cpu_pressure

    def reader_batch_limit(self, maximum):
        """Size the next Reader batch and leave room for at most one prefetched page."""
        memory = psutil.virtual_memory()
        if self._read_pressure() is not None or memory.percent >= self.ram_limit - 5:
            return 1
        budget = max(0, memory.total * (self.ram_limit - 5) // 100 - (memory.total - memory.available))
        # A working page keeps several RGB arrays, masks and request data alive.
        capacity = max(1, budget // (256 * MIB))
        return min(maximum, capacity)

    def fallback_to_cpu(self, notify, use_cpu, pressure=None, *, preflight=False):
        use_cpu()
        self._using_cuda = False
        self._cpu_retry_delay = min(max(1, self._cpu_retry_delay * 2), MAX_CPU_PAGES_BEFORE_GPU_RETRY)
        self._cpu_pages_remaining = self._cpu_retry_delay
        action = 'cpu_fallback_preflight' if preflight else ('cpu_fallback_oom' if pressure is None else 'cpu_fallback')
        notify(action, pressure)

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
