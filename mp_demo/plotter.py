from __future__ import annotations

import queue
import time
from collections import deque
from typing import Any

import dearpygui.dearpygui as dpg
import numpy as np

from mp_demo.config import AppConfig
from mp_demo.recording import RecordingController


class LivePlotter:
    def __init__(
        self,
        camera_queue: Any,
        sensor_queue: Any,
        status_queue: Any,
        stop_event: Any,
        recording_controller: RecordingController,
        config: AppConfig,
    ) -> None:
        self.camera_queue = camera_queue
        self.sensor_queue = sensor_queue
        self.status_queue = status_queue
        self.stop_event = stop_event
        self.recording_controller = recording_controller
        self.config = config

        self.start_time = time.time()
        self.time_history: deque[float] = deque()
        self.temperature_history: deque[float] = deque()
        self.vibration_history: deque[float] = deque()

        self.latest_camera_source = "waiting"
        self.latest_status_message = "starting..."
        self.latest_camera_timestamp = 0.0
        self.latest_sensor_timestamp = 0.0

        self.texture_tag = "camera_texture"
        self.camera_status_tag = "camera_status_text"
        self.sensor_status_tag = "sensor_status_text"
        self.temperature_series_tag = "temperature_series"
        self.vibration_series_tag = "vibration_series"
        self.sensor_x_axis_tag = "sensor_x_axis"
        self.sensor_y_axis_tag = "sensor_y_axis"
        self.recording_status_tag = "recording_status_text"
        self.recording_button_tag = "start_recording_button"
        self.stop_recording_button_tag = "stop_recording_button"

        self.initial_texture = self._frame_to_texture(
            np.zeros((config.camera_height, config.camera_width, 3), dtype=np.uint8)
        )

    def run(self) -> None:
        dpg.create_context()
        try:
            self._build_ui()
            dpg.create_viewport(
                title="Multiprocessing Camera + Sensor Demo",
                width=1040,
                height=820,
            )
            dpg.setup_dearpygui()
            dpg.show_viewport()

            while dpg.is_dearpygui_running() and not self.stop_event.is_set():
                self._update()
                dpg.render_dearpygui_frame()
        finally:
            self.stop_event.set()
            dpg.destroy_context()

    def _build_ui(self) -> None:
        with dpg.texture_registry(show=False):
            dpg.add_dynamic_texture(
                width=self.config.camera_width,
                height=self.config.camera_height,
                default_value=self.initial_texture,
                tag=self.texture_tag,
            )

        with dpg.window(
            label="Multiprocessing Camera + Sensor Demo",
            tag="main_window",
            width=1024,
            height=768,
            no_collapse=True,
            on_close=self._on_close,
        ):
            with dpg.group(horizontal=True):
                dpg.add_button(label="Start recording", tag=self.recording_button_tag, callback=self._start_recording)
                dpg.add_button(label="Stop recording", tag=self.stop_recording_button_tag, callback=self._stop_recording)
            dpg.add_text(self.recording_controller.status_text, tag=self.recording_status_tag)
            dpg.add_spacer(height=8)
            dpg.add_text("Camera stream", tag=self.camera_status_tag)
            dpg.add_image(self.texture_tag, width=960, height=540)
            dpg.add_spacer(height=8)
            dpg.add_text("Sensor stream", tag=self.sensor_status_tag)
            with dpg.plot(label="Sensor values", height=220, width=-1):
                dpg.add_plot_legend()
                dpg.add_plot_axis(dpg.mvXAxis, label="Elapsed seconds", tag=self.sensor_x_axis_tag)
                with dpg.plot_axis(dpg.mvYAxis, label="Value", tag=self.sensor_y_axis_tag):
                    dpg.add_line_series([], [], label="temperature", tag=self.temperature_series_tag)
                    dpg.add_line_series([], [], label="vibration", tag=self.vibration_series_tag)

    def _update(self) -> None:
        self._drain_status_queue()
        self._drain_camera_queue()
        self._drain_sensor_queue()
        self._refresh_sensor_plot()
        self._refresh_labels()
        self._refresh_recording_controls()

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
        dpg.set_value(self.texture_tag, self._frame_to_texture(latest_item["frame"]))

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

    def _drain_status_queue(self) -> None:
        latest_status = None
        while True:
            try:
                latest_status = self.status_queue.get_nowait()
            except queue.Empty:
                break

        if latest_status is not None:
            self.latest_status_message = latest_status["message"]

    def _refresh_sensor_plot(self) -> None:
        time_values = list(self.time_history)
        temperature_values = list(self.temperature_history)
        vibration_values = list(self.vibration_history)
        dpg.set_value(self.temperature_series_tag, [time_values, temperature_values])
        dpg.set_value(self.vibration_series_tag, [time_values, vibration_values])

        if self.time_history:
            x_max = self.time_history[-1]
            x_min = max(0.0, x_max - self.config.history_seconds)
            dpg.set_axis_limits(self.sensor_x_axis_tag, x_min, max(self.config.history_seconds, x_max))

            y_values = list(self.temperature_history) + list(self.vibration_history)
            y_min = min(y_values) - 0.5
            y_max = max(y_values) + 0.5
            if y_min == y_max:
                y_max += 1.0
            dpg.set_axis_limits(self.sensor_y_axis_tag, y_min, y_max)

    def _refresh_labels(self) -> None:
        dpg.set_value(
            self.camera_status_tag,
            f"Camera stream ({self.latest_camera_source}) | last frame age: {self._age_seconds(self.latest_camera_timestamp):.2f}s",
        )
        dpg.set_value(
            self.sensor_status_tag,
            f"Sensor values | last sample age: {self._age_seconds(self.latest_sensor_timestamp):.2f}s | {self.latest_status_message}",
        )

    def _refresh_recording_controls(self) -> None:
        dpg.set_value(self.recording_status_tag, self.recording_controller.status_text)
        dpg.configure_item(self.recording_button_tag, enabled=not self.recording_controller.is_recording)
        dpg.configure_item(self.stop_recording_button_tag, enabled=self.recording_controller.is_recording)

    def _age_seconds(self, timestamp: float) -> float:
        if timestamp <= 0.0:
            return 0.0
        return max(0.0, time.time() - timestamp)

    def _frame_to_texture(self, frame: np.ndarray) -> list[float]:
        normalized = np.asarray(frame, dtype=np.float32) / 255.0
        alpha_channel = np.ones((normalized.shape[0], normalized.shape[1], 1), dtype=np.float32)
        rgba_frame = np.concatenate((normalized, alpha_channel), axis=2)
        return rgba_frame.reshape(-1).tolist()

    def _on_close(self, _sender: Any, _app_data: Any = None) -> None:
        self.stop_event.set()

    def _start_recording(self, _sender: Any, _app_data: Any) -> None:
        success, message = self.recording_controller.start_recording()
        self.recording_controller.status_text = message
        if success:
            self._refresh_recording_controls()

    def _stop_recording(self, _sender: Any, _app_data: Any) -> None:
        success, message = self.recording_controller.stop_recording()
        self.recording_controller.status_text = message
        if success:
            self._refresh_recording_controls()