from __future__ import annotations

import multiprocessing as mp
import signal
from typing import Any

from mp_demo.config import DEFAULT_CONFIG, AppConfig
from mp_demo.plotter import LivePlotter
from mp_demo.workers import camera_worker, sensor_worker


def main() -> None:
    config = DEFAULT_CONFIG
    context = mp.get_context("spawn")

    camera_queue = context.Queue(maxsize=config.camera_queue_size)
    sensor_queue = context.Queue(maxsize=config.sensor_queue_size)
    status_queue = context.Queue(maxsize=config.status_queue_size)
    stop_event = context.Event()

    processes = [
        context.Process(
            name="camera-worker",
            target=camera_worker,
            args=(camera_queue, status_queue, stop_event, config),
        ),
        context.Process(
            name="sensor-worker",
            target=sensor_worker,
            args=(sensor_queue, status_queue, stop_event, config),
        ),
    ]

    _install_signal_handlers(stop_event)

    try:
        for process in processes:
            process.start()

        plotter = LivePlotter(camera_queue, sensor_queue, status_queue, stop_event, config)
        plotter.run()
    except KeyboardInterrupt:
        stop_event.set()
    finally:
        _shutdown(processes, stop_event, camera_queue, sensor_queue, status_queue)


def _install_signal_handlers(stop_event: Any) -> None:
    def handle_signal(_signum: int, _frame: Any) -> None:
        stop_event.set()

    signal.signal(signal.SIGINT, handle_signal)
    signal.signal(signal.SIGTERM, handle_signal)


def _shutdown(processes: list[mp.Process], stop_event: Any, *queues: Any) -> None:
    stop_event.set()
    for process in processes:
        process.join(timeout=2.0)
        if process.is_alive():
            process.terminate()
            process.join(timeout=1.0)

    for message_queue in queues:
        message_queue.close()
        message_queue.join_thread()