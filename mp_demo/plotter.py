from __future__ import annotations

import queue
import time
from collections import deque
from typing import Any

import matplotlib.pyplot as plt
from matplotlib.animation import FuncAnimation
import numpy as np

from mp_demo.config import AppConfig


class LivePlotter:
    def __init__(self, camera_queue: Any, sensor_queue: Any, status_queue: Any, stop_event: Any, config: AppConfig) -> None:
        self.camera_queue = camera_queue
        self.sensor_queue = sensor_queue
        self.status_queue = status_queue
        self.stop_event = stop_event
        self.config = config

        self.fig, (self.camera_ax, self.sensor_ax) = plt.subplots(2, 1, figsize=(10, 8))
        manager = getattr(self.fig.canvas, "manager", None)
        if manager is not None and hasattr(manager, "set_window_title"):
            manager.set_window_title("Multiprocessing Camera + Sensor Demo")
        self.fig.subplots_adjust(hspace=0.35)

        initial_frame = np.zeros((config.camera_height, config.camera_width, 3), dtype=np.uint8)
        self.image_artist = self.camera_ax.imshow(initial_frame)
        self.camera_ax.set_title("Camera stream")
        self.camera_ax.axis("off")

        self.sensor_ax.set_title("Sensor values")
        self.sensor_ax.set_xlabel("Elapsed seconds")
        self.sensor_ax.set_ylabel("Value")
        self.sensor_ax.grid(True, alpha=0.3)
        self.temperature_line, = self.sensor_ax.plot([], [], label="temperature")
        self.vibration_line, = self.sensor_ax.plot([], [], label="vibration")
        self.sensor_ax.legend(loc="upper right")

        self.start_time = time.time()
        self.time_history: deque[float] = deque()
        self.temperature_history: deque[float] = deque()
        self.vibration_history: deque[float] = deque()

        self.latest_camera_source = "waiting"
        self.latest_status_message = "starting..."
        self.latest_camera_timestamp = 0.0
        self.latest_sensor_timestamp = 0.0
        self.animation: FuncAnimation | None = None

        self.fig.canvas.mpl_connect("close_event", self._on_close)

    def run(self) -> None:
        self.animation = FuncAnimation(
            self.fig,
            self._update,
            interval=self.config.plot_interval_ms,
            cache_frame_data=False,
        )
        plt.show()

    def _update(self, _frame_index: int) -> list[Any]:
        self._drain_status_queue()
        self._drain_camera_queue()
        self._drain_sensor_queue()
        self._refresh_sensor_axes()
        self._refresh_titles()
        return [self.image_artist, self.temperature_line, self.vibration_line]

    def _drain_camera_queue(self) -> None:
        latest_item = None
        while True:
            try:
                latest_item = self.camera_queue.get_nowait()
            except queue.Empty:
                break

        if latest_item is None:
            return

        self.latest_camera_timestamp = latest_item["timestamp"]
        self.latest_camera_source = latest_item.get("source", "unknown")
        self.image_artist.set_data(latest_item["frame"])

    def _drain_sensor_queue(self) -> None:
        while True:
            try:
                item = self.sensor_queue.get_nowait()
            except queue.Empty:
                break

            elapsed = item["timestamp"] - self.start_time
            values = item["values"]
            self.latest_sensor_timestamp = item["timestamp"]
            self.time_history.append(elapsed)
            self.temperature_history.append(values["temperature"])
            self.vibration_history.append(values["vibration"])

        while self.time_history and self.time_history[0] < self.time_history[-1] - self.config.history_seconds:
            self.time_history.popleft()
            self.temperature_history.popleft()
            self.vibration_history.popleft()

        self.temperature_line.set_data(self.time_history, self.temperature_history)
        self.vibration_line.set_data(self.time_history, self.vibration_history)

    def _drain_status_queue(self) -> None:
        latest_status = None
        while True:
            try:
                latest_status = self.status_queue.get_nowait()
            except queue.Empty:
                break

        if latest_status is not None:
            self.latest_status_message = latest_status["message"]

    def _refresh_sensor_axes(self) -> None:
        if self.time_history:
            x_max = self.time_history[-1]
            x_min = max(0.0, x_max - self.config.history_seconds)
            self.sensor_ax.set_xlim(x_min, max(self.config.history_seconds, x_max))

            y_values = list(self.temperature_history) + list(self.vibration_history)
            y_min = min(y_values) - 0.5
            y_max = max(y_values) + 0.5
            if y_min == y_max:
                y_max += 1.0
            self.sensor_ax.set_ylim(y_min, y_max)

    def _refresh_titles(self) -> None:
        self.camera_ax.set_title(
            f"Camera stream ({self.latest_camera_source}) | last frame age: {self._age_seconds(self.latest_camera_timestamp):.2f}s"
        )
        self.sensor_ax.set_title(
            f"Sensor values | last sample age: {self._age_seconds(self.latest_sensor_timestamp):.2f}s | {self.latest_status_message}"
        )

    def _age_seconds(self, timestamp: float) -> float:
        if timestamp <= 0.0:
            return 0.0
        return max(0.0, time.time() - timestamp)

    def _on_close(self, _event: Any) -> None:
        self.stop_event.set()