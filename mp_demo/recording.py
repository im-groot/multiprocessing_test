from __future__ import annotations

import csv
import queue
import re
import time
from dataclasses import dataclass, field
from datetime import datetime
from pathlib import Path
from typing import Any

from mp_demo.config import AppConfig


def format_session_label(timestamp: float) -> str:
    return datetime.fromtimestamp(timestamp).strftime("%Y%m%d_%H%M%S_%f")[:-3]


def recorder_worker(
    camera_record_queue: Any,
    sensor_record_queue: Any,
    command_queue: Any,
    reply_queue: Any,
    status_queue: Any,
    stop_event: Any,
    config: AppConfig,
) -> None:
    try:
        import cv2
    except ImportError:
        cv2 = None

    active_session: RecordingSession | None = None
    shutdown_requested = False
    waiting_for_stop = False
    finished_sources: set[str] = set()

    while True:
        while True:
            try:
                command = command_queue.get_nowait()
            except queue.Empty:
                break

            action = command["action"]
            if action == "start":
                try:
                    if active_session is not None:
                        active_session.close()
                    active_session = RecordingSession.create(command, config, cv2)
                    waiting_for_stop = False
                    finished_sources.clear()
                    reply_queue.put(
                        {
                            "type": "started",
                            "session_id": active_session.session_id,
                            "session_label": active_session.session_label,
                            "session_directory": str(active_session.session_directory),
                        }
                    )
                    _put_status(status_queue, "info", "recorder", f"Recording started: {active_session.session_label}")
                except Exception as exc:
                    reply_queue.put(
                        {
                            "type": "start_failed",
                            "session_id": command["session_id"],
                            "message": str(exc),
                        }
                    )
                    _put_status(status_queue, "error", "recorder", f"Recording start failed: {exc}")
            elif action == "stop":
                if active_session is not None and command["session_id"] == active_session.session_id:
                    waiting_for_stop = True
                    _put_status(status_queue, "info", "recorder", f"Stopping recording: {active_session.session_label}")
            elif action == "shutdown":
                shutdown_requested = True

        if active_session is not None:
            _drain_camera_record_queue(camera_record_queue, active_session, finished_sources)
            _drain_sensor_record_queue(sensor_record_queue, active_session, finished_sources)

            if active_session.should_rotate():
                active_session.rotate()
                _put_status(
                    status_queue,
                    "info",
                    "recorder",
                    f"Rotated recording files: {active_session.session_label} part {active_session.part_index:03d}",
                )

            if waiting_for_stop and finished_sources == {"camera", "sensor"}:
                session_id = active_session.session_id
                session_label = active_session.session_label
                active_session.close()
                active_session = None
                waiting_for_stop = False
                finished_sources.clear()
                reply_queue.put({"type": "stopped", "session_id": session_id, "session_label": session_label})
                _put_status(status_queue, "info", "recorder", f"Recording stopped: {session_label}")

        if shutdown_requested and active_session is None:
            break

        if stop_event.is_set() and active_session is None and shutdown_requested:
            break

        time.sleep(0.01)


class RecordingController:
    def __init__(self, command_queue: Any, reply_queue: Any, recording_state: Any, config: AppConfig) -> None:
        self.command_queue = command_queue
        self.reply_queue = reply_queue
        self.recording_state = recording_state
        self.config = config
        self.active_session_id = 0
        self.active_session_label = ""
        self.status_text = "Recording idle"

    @property
    def is_recording(self) -> bool:
        return self.active_session_id != 0

    def start_recording(self) -> tuple[bool, str]:
        if self.is_recording:
            return False, f"Already recording: {self.active_session_label}"

        started_at = time.time()
        session_id = time.time_ns()
        session_label = format_session_label(started_at)
        session_directory = str(Path(self.config.records_directory) / session_label)
        self.command_queue.put(
            {
                "action": "start",
                "session_id": session_id,
                "session_label": session_label,
                "started_at": started_at,
                "session_directory": session_directory,
            }
        )
        reply = self._wait_for_reply({"started", "start_failed"}, session_id)
        if reply["type"] == "start_failed":
            self.status_text = reply["message"]
            return False, reply["message"]

        self.recording_state.recording_session_id = session_id
        self.active_session_id = session_id
        self.active_session_label = reply["session_label"]
        self.status_text = f"Recording: {self.active_session_label}"
        return True, self.status_text

    def stop_recording(self) -> tuple[bool, str]:
        if not self.is_recording:
            return False, "Recording is not active"

        session_id = self.active_session_id
        session_label = self.active_session_label
        self.recording_state.recording_session_id = 0
        self.command_queue.put({"action": "stop", "session_id": session_id})
        self.status_text = f"Stopping: {session_label}"
        self._wait_for_reply({"stopped"}, session_id)
        self.active_session_id = 0
        self.active_session_label = ""
        self.status_text = "Recording idle"
        return True, f"Recording stopped: {session_label}"

    def shutdown(self) -> None:
        if self.is_recording:
            self.stop_recording()
        self.recording_state.recording_session_id = 0
        self.command_queue.put({"action": "shutdown"})

    def _wait_for_reply(self, expected_types: set[str], session_id: int, timeout: float = 30.0) -> dict[str, Any]:
        deadline = time.time() + timeout
        while time.time() < deadline:
            try:
                reply = self.reply_queue.get(timeout=0.1)
            except queue.Empty:
                continue

            if reply.get("session_id") == session_id and reply.get("type") in expected_types:
                return reply

        raise TimeoutError(f"Timed out waiting for recorder reply for session {session_id}")


@dataclass
class RecordingSession:
    session_id: int
    session_label: str
    session_directory: Path
    config: AppConfig
    cv2: Any
    started_at: float
    part_index: int = 1
    part_started_at: float = field(default_factory=time.time)
    video_writer: Any | None = None
    sensor_files: dict[str, Any] = field(default_factory=dict)
    sensor_writers: dict[str, csv.writer] = field(default_factory=dict)
    sensor_names: set[str] = field(default_factory=set)

    @classmethod
    def create(cls, command: dict[str, Any], config: AppConfig, cv2: Any) -> RecordingSession:
        session = cls(
            session_id=command["session_id"],
            session_label=command["session_label"],
            session_directory=Path(command["session_directory"]),
            config=config,
            cv2=cv2,
            started_at=command["started_at"],
        )
        session.session_directory.mkdir(parents=True, exist_ok=True)
        session._open_part()
        return session

    def should_rotate(self) -> bool:
        return (time.time() - self.part_started_at) >= self.config.record_rotation_seconds

    def rotate(self) -> None:
        self._close_part()
        self.part_index += 1
        self._open_part()

    def write_frame(self, frame: Any) -> None:
        if self.video_writer is None:
            return
        bgr_frame = frame[:, :, ::-1]
        self.video_writer.write(bgr_frame)

    def write_sensor_values(self, timestamp: float, values: dict[str, float]) -> None:
        for sensor_name, sensor_value in values.items():
            if sensor_name not in self.sensor_writers:
                self.sensor_names.add(sensor_name)
                self._open_sensor_file(sensor_name)
            self.sensor_writers[sensor_name].writerow([f"{timestamp:.6f}", f"{sensor_value:.6f}"])

    def close(self) -> None:
        self._close_part()

    def _open_part(self) -> None:
        self.part_started_at = time.time()
        self.video_writer = self._open_video_writer()
        for sensor_name in sorted(self.sensor_names):
            self._open_sensor_file(sensor_name)

    def _close_part(self) -> None:
        if self.video_writer is not None:
            self.video_writer.release()
            self.video_writer = None

        for file_handle in self.sensor_files.values():
            file_handle.flush()
            file_handle.close()

        self.sensor_files = {}
        self.sensor_writers = {}

    def _open_video_writer(self) -> Any:
        if self.cv2 is None:
            raise RuntimeError("OpenCV is required for video recording")

        output_path = self.session_directory / f"camera_{self.session_label}_part{self.part_index:03d}.mp4"
        for codec in self.config.video_codec_candidates:
            writer = self.cv2.VideoWriter(
                str(output_path),
                self.cv2.VideoWriter_fourcc(*codec),
                self.config.camera_fps,
                (self.config.camera_width, self.config.camera_height),
            )
            if writer.isOpened():
                return writer
            writer.release()

        raise RuntimeError("No supported video codec was available for mp4 recording")

    def _open_sensor_file(self, sensor_name: str) -> None:
        output_path = self.session_directory / f"{_sanitize_name(sensor_name)}_{self.session_label}_part{self.part_index:03d}.csv"
        file_handle = open(output_path, "w", newline="", buffering=1, encoding="utf-8")
        writer = csv.writer(file_handle)
        writer.writerow(["timestamp_unix", "value"])
        self.sensor_files[sensor_name] = file_handle
        self.sensor_writers[sensor_name] = writer


def _drain_camera_record_queue(camera_record_queue: Any, active_session: RecordingSession, finished_sources: set[str]) -> None:
    while True:
        try:
            item = camera_record_queue.get_nowait()
        except queue.Empty:
            break

        if item["kind"] == "session_end":
            if item["session_id"] == active_session.session_id:
                finished_sources.add("camera")
            continue

        if item["session_id"] != active_session.session_id:
            continue

        active_session.write_frame(item["frame"])


def _drain_sensor_record_queue(sensor_record_queue: Any, active_session: RecordingSession, finished_sources: set[str]) -> None:
    while True:
        try:
            item = sensor_record_queue.get_nowait()
        except queue.Empty:
            break

        if item["kind"] == "session_end":
            if item["session_id"] == active_session.session_id:
                finished_sources.add("sensor")
            continue

        if item["session_id"] != active_session.session_id:
            continue

        active_session.write_sensor_values(item["timestamp"], item["values"])


def _put_status(status_queue: Any, level: str, source: str, message: str) -> None:
    status_queue.put(
        {
            "timestamp": time.time(),
            "level": level,
            "source": source,
            "message": message,
        }
    )


def _sanitize_name(value: str) -> str:
    return re.sub(r"[^A-Za-z0-9_-]+", "_", value)