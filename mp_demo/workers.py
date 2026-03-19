from __future__ import annotations

import math
import queue
import time
from typing import Any

import numpy as np

from mp_demo.config import AppConfig


def put_latest(message_queue: Any, item: dict[str, Any]) -> None:
    # Attempt to put the item without blocking. If the queue is full, remove one item and try again.
    try:
        message_queue.put_nowait(item)
        return
    except queue.Full:
        pass

    try:
        message_queue.get_nowait()
    except queue.Empty:
        pass

    try:
        message_queue.put_nowait(item)
    except queue.Full:
        pass


def put_blocking(message_queue: Any, item: dict[str, Any]) -> None:
    while True:
        try:
            message_queue.put(item, timeout=0.1)
            return
        except queue.Full:
            continue


def camera_worker(
    camera_queue: Any,
    camera_record_queue: Any,
    status_queue: Any,
    stop_event: Any,
    recording_state: Any,
    config: AppConfig,
) -> None:
    active_recording_session_id = 0
    try:
        import cv2
    except ImportError:
        # OpenCV is not available. Emit a warning and fall back to synthetic camera.
        put_latest(
            status_queue,
            {
                "timestamp": time.time(),
                "level": "warning",
                "source": "camera",
                "message": "OpenCV was not found. Falling back to synthetic camera.",
            },
        )
        _synthetic_camera_loop(camera_queue, camera_record_queue, stop_event, recording_state, config)
        return

    capture = _open_camera_capture(cv2, config)
    if capture is None:
        # Physical camera could not be opened. Emit a warning and fall back to synthetic camera.
        put_latest(
            status_queue,
            {
                "timestamp": time.time(),
                "level": "warning",
                "source": "camera",
                "message": "Physical camera could not be opened. Falling back to synthetic camera.",
            },
        )
        _synthetic_camera_loop(camera_queue, camera_record_queue, stop_event, recording_state, config)
        return

    frame_interval = 1.0 / max(config.camera_fps, 0.1)
    put_latest(
        status_queue,
        {
            "timestamp": time.time(),
            "level": "info",
            "source": "camera",
            "message": "Physical camera stream started.",
        },
    )

    try:
        while not stop_event.is_set():
            current_session_id = _current_recording_session_id(recording_state)
            if active_recording_session_id and current_session_id != active_recording_session_id:
                _emit_session_end(camera_record_queue, active_recording_session_id, "camera")
                active_recording_session_id = 0

            started_at = time.perf_counter()
            ok, frame = capture.read()
            if not ok:
                put_latest(
                    status_queue,
                    {
                        "timestamp": time.time(),
                        "level": "warning",
                        "source": "camera",
                        "message": "Frame capture failed. Retrying in 0.5 seconds.",
                    },
                )
                time.sleep(0.5)
                continue

            rgb_frame = cv2.cvtColor(frame, cv2.COLOR_BGR2RGB)
            resized_frame = cv2.resize(
                rgb_frame,
                (config.camera_width, config.camera_height),
                interpolation=cv2.INTER_AREA,
            )

            put_latest(
                camera_queue,
                {
                    "timestamp": time.time(),
                    "frame": resized_frame,
                    "source": "camera",
                },
            )
            if current_session_id:
                put_blocking(
                    camera_record_queue,
                    {
                        "kind": "frame",
                        "session_id": current_session_id,
                        "timestamp": time.time(),
                        "frame": resized_frame,
                    },
                )
                active_recording_session_id = current_session_id
            _sleep_remaining(started_at, frame_interval)
    finally:
        if active_recording_session_id:
            _emit_session_end(camera_record_queue, active_recording_session_id, "camera")
        capture.release()


def sensor_worker(
    sensor_queue: Any,
    sensor_record_queue: Any,
    status_queue: Any,
    stop_event: Any,
    recording_state: Any,
    config: AppConfig,
) -> None:
    period = 1.0 / max(config.sensor_hz, 0.1)
    start_time = time.perf_counter()
    active_recording_session_id = 0

    put_latest(
        status_queue,
        {
            "timestamp": time.time(),
            "level": "info",
            "source": "sensor",
            "message": "Synthetic sensor stream started.",
        },
    )

    try:
        while not stop_event.is_set():
            current_session_id = _current_recording_session_id(recording_state)
            if active_recording_session_id and current_session_id != active_recording_session_id:
                _emit_session_end(sensor_record_queue, active_recording_session_id, "sensor")
                active_recording_session_id = 0

            loop_started_at = time.perf_counter()
            elapsed = loop_started_at - start_time
            sensor_payload = {
                "timestamp": time.time(),
                "values": {
                    "temperature": 24.0 + math.sin(elapsed * 0.8) * 2.0 + np.random.normal(scale=0.2),
                    "vibration": 0.6 + abs(math.sin(elapsed * 2.3)) * 0.35 + np.random.normal(scale=0.03),
                },
            }
            put_latest(sensor_queue, sensor_payload)
            if current_session_id:
                put_blocking(
                    sensor_record_queue,
                    {
                        "kind": "sample",
                        "session_id": current_session_id,
                        "timestamp": sensor_payload["timestamp"],
                        "values": sensor_payload["values"],
                    },
                )
                active_recording_session_id = current_session_id
            _sleep_remaining(loop_started_at, period)
    finally:
        if active_recording_session_id:
            _emit_session_end(sensor_record_queue, active_recording_session_id, "sensor")


def _open_camera_capture(cv2: Any, config: AppConfig) -> Any | None:
    backend = []
    if config.camera_backend is not None:
        backend.append(config.camera_backend)
    backend.append(None)

    for backend_option in backend:
        if backend_option is None:
            capture = cv2.VideoCapture(config.camera_index)
        else:
            capture = cv2.VideoCapture(config.camera_index, backend_option)

        if capture.isOpened():
            capture.set(cv2.CAP_PROP_FRAME_WIDTH, config.camera_width)
            capture.set(cv2.CAP_PROP_FRAME_HEIGHT, config.camera_height)
            capture.set(cv2.CAP_PROP_FPS, config.camera_fps)
            return capture
        capture.release()

    return None


def _synthetic_camera_loop(camera_queue: Any, camera_record_queue: Any, stop_event: Any, recording_state: Any, config: AppConfig) -> None:
    frame_interval = 1.0 / max(config.synthetic_camera_fps, 0.1)
    start_time = time.perf_counter()
    x_axis = np.linspace(0.0, 1.0, config.camera_width, dtype=np.float32)
    y_axis = np.linspace(0.0, 1.0, config.camera_height, dtype=np.float32)
    xv, yv = np.meshgrid(x_axis, y_axis)
    active_recording_session_id = 0

    try:
        while not stop_event.is_set():
            current_session_id = _current_recording_session_id(recording_state)
            if active_recording_session_id and current_session_id != active_recording_session_id:
                _emit_session_end(camera_record_queue, active_recording_session_id, "camera")
                active_recording_session_id = 0

            loop_started_at = time.perf_counter()
            elapsed = loop_started_at - start_time
            red = (np.sin((xv * 8.0) + elapsed * 1.2) * 127.0 + 128.0).astype(np.uint8)
            green = (np.cos((yv * 10.0) - elapsed * 1.6) * 127.0 + 128.0).astype(np.uint8)
            blue = (np.sin(((xv + yv) * 12.0) + elapsed * 0.8) * 127.0 + 128.0).astype(np.uint8)
            frame = np.dstack((red, green, blue))
            timestamp = time.time()

            put_latest(
                camera_queue,
                {
                    "timestamp": timestamp,
                    "frame": frame,
                    "source": "synthetic",
                },
            )
            if current_session_id:
                put_blocking(
                    camera_record_queue,
                    {
                        "kind": "frame",
                        "session_id": current_session_id,
                        "timestamp": timestamp,
                        "frame": frame,
                    },
                )
                active_recording_session_id = current_session_id
            _sleep_remaining(loop_started_at, frame_interval)
    finally:
        if active_recording_session_id:
            _emit_session_end(camera_record_queue, active_recording_session_id, "camera")


def _sleep_remaining(loop_started_at: float, interval: float) -> None:
    remaining = interval - (time.perf_counter() - loop_started_at)
    if remaining > 0:
        time.sleep(remaining)


def _current_recording_session_id(recording_state: Any) -> int:
    return int(getattr(recording_state, "recording_session_id", 0) or 0)


def _emit_session_end(record_queue: Any, session_id: int, source: str) -> None:
    put_blocking(
        record_queue,
        {
            "kind": "session_end",
            "session_id": session_id,
            "source": source,
        },
    )