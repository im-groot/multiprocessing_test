from __future__ import annotations

import math
import queue
import time
from typing import Any

import numpy as np

from mp_demo.config import AppConfig


def put_latest(message_queue: Any, item: dict[str, Any]) -> None:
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


def camera_worker(camera_queue: Any, status_queue: Any, stop_event: Any, config: AppConfig) -> None:
    try:
        import cv2
    except ImportError:
        put_latest(
            status_queue,
            {
                "timestamp": time.time(),
                "level": "warning",
                "source": "camera",
                "message": "OpenCV was not found. Falling back to synthetic camera.",
            },
        )
        _synthetic_camera_loop(camera_queue, stop_event, config)
        return

    capture = _open_camera_capture(cv2, config)
    if capture is None:
        put_latest(
            status_queue,
            {
                "timestamp": time.time(),
                "level": "warning",
                "source": "camera",
                "message": "Physical camera could not be opened. Falling back to synthetic camera.",
            },
        )
        _synthetic_camera_loop(camera_queue, stop_event, config)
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
            _sleep_remaining(started_at, frame_interval)
    finally:
        capture.release()


def sensor_worker(sensor_queue: Any, status_queue: Any, stop_event: Any, config: AppConfig) -> None:
    period = 1.0 / max(config.sensor_hz, 0.1)
    start_time = time.perf_counter()

    put_latest(
        status_queue,
        {
            "timestamp": time.time(),
            "level": "info",
            "source": "sensor",
            "message": "Synthetic sensor stream started.",
        },
    )

    while not stop_event.is_set():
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
        _sleep_remaining(loop_started_at, period)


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


def _synthetic_camera_loop(camera_queue: Any, stop_event: Any, config: AppConfig) -> None:
    frame_interval = 1.0 / max(config.synthetic_camera_fps, 0.1)
    start_time = time.perf_counter()
    x_axis = np.linspace(0.0, 1.0, config.camera_width, dtype=np.float32)
    y_axis = np.linspace(0.0, 1.0, config.camera_height, dtype=np.float32)
    xv, yv = np.meshgrid(x_axis, y_axis)

    while not stop_event.is_set():
        loop_started_at = time.perf_counter()
        elapsed = loop_started_at - start_time
        red = (np.sin((xv * 8.0) + elapsed * 1.2) * 127.0 + 128.0).astype(np.uint8)
        green = (np.cos((yv * 10.0) - elapsed * 1.6) * 127.0 + 128.0).astype(np.uint8)
        blue = (np.sin(((xv + yv) * 12.0) + elapsed * 0.8) * 127.0 + 128.0).astype(np.uint8)
        frame = np.dstack((red, green, blue))

        put_latest(
            camera_queue,
            {
                "timestamp": time.time(),
                "frame": frame,
                "source": "synthetic",
            },
        )
        _sleep_remaining(loop_started_at, frame_interval)


def _sleep_remaining(loop_started_at: float, interval: float) -> None:
    remaining = interval - (time.perf_counter() - loop_started_at)
    if remaining > 0:
        time.sleep(remaining)