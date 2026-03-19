from dataclasses import dataclass


@dataclass(frozen=True)
class AppConfig:
    camera_queue_size: int = 2
    sensor_queue_size: int = 32
    status_queue_size: int = 32
    camera_width: int = 320
    camera_height: int = 240
    camera_fps: float = 8.0
    sensor_hz: float = 10.0
    plot_interval_ms: int = 100
    history_seconds: float = 20.0
    camera_index: int = 0
    camera_backend: int | None = None
    synthetic_camera_fps: float = 8.0


DEFAULT_CONFIG = AppConfig()