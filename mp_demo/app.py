from __future__ import annotations

import multiprocessing as mp
import signal
from typing import Any

from mp_demo.config import DEFAULT_CONFIG, AppConfig
from mp_demo.plotter import LivePlotter
from mp_demo.recording import RecordingController, recorder_worker
from mp_demo.workers import camera_worker, sensor_worker


def main() -> None:
    config = DEFAULT_CONFIG
    context = mp.get_context("spawn")
    manager = mp.Manager()

    camera_queue = context.Queue(maxsize=config.camera_queue_size)
    sensor_queue = context.Queue(maxsize=config.sensor_queue_size)
    camera_record_queue = context.Queue(maxsize=config.camera_record_queue_size)
    sensor_record_queue = context.Queue(maxsize=config.sensor_record_queue_size)
    status_queue = context.Queue(maxsize=config.status_queue_size)
    recorder_command_queue = context.Queue(maxsize=config.control_queue_size)
    recorder_reply_queue = context.Queue(maxsize=config.control_queue_size)
    stop_event = context.Event()
    recording_state = manager.Namespace()
    recording_state.recording_session_id = 0
    recording_controller = RecordingController(recorder_command_queue, recorder_reply_queue, recording_state, config)

    processes = [
        context.Process(
            name="camera-worker",
            target=camera_worker,
            args=(camera_queue, camera_record_queue, status_queue, stop_event, recording_state, config),
        ),
        context.Process(
            name="sensor-worker",
            target=sensor_worker,
            args=(sensor_queue, sensor_record_queue, status_queue, stop_event, recording_state, config),
        ),
        context.Process(
            name="recorder-worker",
            target=recorder_worker,
            args=(
                camera_record_queue,
                sensor_record_queue,
                recorder_command_queue,
                recorder_reply_queue,
                status_queue,
                stop_event,
                config,
            ),
        ),
    ]

    _install_signal_handlers(stop_event)

    try:
        for process in processes:
            process.start()

        plotter = LivePlotter(camera_queue, sensor_queue, status_queue, stop_event, recording_controller, config)
        plotter.run()
    except KeyboardInterrupt:
        stop_event.set()
    finally:
        recording_controller.shutdown()
        _shutdown(
            processes,
            stop_event,
            camera_queue,
            sensor_queue,
            camera_record_queue,
            sensor_record_queue,
            status_queue,
            recorder_command_queue,
            recorder_reply_queue,
        )
        manager.shutdown()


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