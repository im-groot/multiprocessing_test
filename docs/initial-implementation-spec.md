# Initial Implementation Specification

## Overview

This document defines the first runnable implementation of the multiprocessing demo application in this repository.

The objective of the first implementation is to prove that the following responsibilities can run at the same time without blocking each other:

- camera frame acquisition
- sensor data acquisition
- real-time visualization with matplotlib

The implementation prioritizes stability on macOS. For that reason, matplotlib rendering stays in the main process, and only the data producers are moved to child processes.

## Scope

### Included

- one camera acquisition worker process
- one sensor generation worker process
- one main process for plotting and lifecycle control
- multiple multiprocessing queues for independent data channels
- graceful shutdown using a shared stop event
- fallback from physical camera to synthetic camera frames

### Excluded

- real sensor hardware integration
- persistent storage of frames or sensor values
- image processing pipelines beyond resize and color conversion
- shared memory optimization
- remote communication over sockets or serial ports

## Runtime Architecture

The initial implementation uses three active execution units.

- main process
  owns the GUI, matplotlib event loop, queue draining, and shutdown handling
- camera worker process
  reads frames from OpenCV and pushes the latest frame to the camera queue
- sensor worker process
  generates synthetic sensor values and pushes time-series samples to the sensor queue

```mermaid
flowchart LR
    subgraph MainProcess[Main Process]
        App[App bootstrap]
        Plotter[LivePlotter]
        Shutdown[Signal and shutdown handling]
    end

    subgraph CameraProcess[Camera Worker Process]
        Camera[OpenCV capture or synthetic camera]
    end

    subgraph SensorProcess[Sensor Worker Process]
        Sensor[Synthetic sensor generator]
    end

    Camera -->|camera_queue| Plotter
    Sensor -->|sensor_queue| Plotter
    Camera -->|status_queue| Plotter
    Sensor -->|status_queue| Plotter
    App --> Camera
    App --> Sensor
    Shutdown --> Camera
    Shutdown --> Sensor
```

## Process Responsibilities

### Main process

The main process is the only process allowed to interact with matplotlib.

Responsibilities:

- create queues and the shared stop event
- start child processes with the spawn context
- own the matplotlib figure and animation loop
- read the latest available data from each queue
- update the image panel and sensor history plot
- terminate child processes on window close or signal reception

Reasoning:

- on macOS, GUI frameworks and matplotlib backends are more reliable when they remain in the main process
- isolating producers in child processes still demonstrates multiprocessing and multiple queue usage

### Camera worker

Responsibilities:

- try to open a physical camera with OpenCV
- resize the frame to the configured width and height
- convert the frame from BGR to RGB for matplotlib
- write the latest frame to the camera queue
- report startup or failure status through the status queue
- fall back to a synthetic animated frame source if the physical camera is unavailable

Behavioral rules:

- frame rate is limited by configuration
- if the camera queue is full, the oldest item is discarded and the newest frame is kept
- on frame capture failure, the worker retries after a short wait

### Sensor worker

Responsibilities:

- generate synthetic sensor values at a fixed sampling rate
- publish timestamped values to the sensor queue
- report worker startup through the status queue

The first implementation emits two series:

- temperature
- vibration

The values are generated from deterministic waveforms plus small random noise so that the plot has visible motion but remains easy to understand.

## Inter-Process Communication

The application intentionally uses multiple queues instead of a single mixed queue. This keeps each data stream independent and makes backpressure easier to reason about.

### Queues

- camera_queue
  carries camera frames
- sensor_queue
  carries sensor samples
- status_queue
  carries worker status messages for display

### Queue policy

The implementation uses a latest-value strategy.

- camera_queue is small because old frames lose value quickly in a real-time viewer
- when a queue is full, the oldest item is dropped before the newest item is inserted
- the plotting side drains each queue and uses only the most recent camera frame and all recent sensor samples

```mermaid
sequenceDiagram
    participant CW as Camera Worker
    participant SQ as Sensor Queue
    participant CQ as Camera Queue
    participant SW as Sensor Worker
    participant MP as Main Process

    loop Each camera cycle
        CW->>CQ: put latest frame
        alt Queue full
            CW->>CQ: discard oldest frame
            CW->>CQ: put newest frame
        end
    end

    loop Each sensor cycle
        SW->>SQ: put timestamped sensor values
    end

    loop Each plot update
        MP->>CQ: drain queued frames
        MP->>SQ: drain queued samples
        MP->>MP: update image and line plots
    end
```

## Data Contracts

### Camera queue payload

The camera worker sends a dictionary with the following structure.

```python
{
    "timestamp": float,
    "frame": numpy.ndarray,
    "source": "camera" | "synthetic",
}
```

Semantics:

- timestamp is wall-clock time from time.time
- frame is a 3-channel RGB image sized for direct use by matplotlib
- source identifies whether the frame came from a physical camera or the fallback generator

### Sensor queue payload

The sensor worker sends a dictionary with the following structure.

```python
{
    "timestamp": float,
    "values": {
        "temperature": float,
        "vibration": float,
    },
}
```

### Status queue payload

The status queue carries worker state information intended for simple human-readable display in the plot title.

```python
{
    "timestamp": float,
    "level": str,
    "source": str,
    "message": str,
}
```

## Plot Layout

The figure contains two vertically stacked panels.

- upper panel
  latest camera frame
- lower panel
  rolling time-series plot for temperature and vibration

The sensor panel keeps only a bounded history window defined by configuration. Older samples are removed as new samples arrive.

```mermaid
flowchart TD
    Figure[Matplotlib Figure]
    Figure --> CameraPanel[Top panel: latest RGB frame]
    Figure --> SensorPanel[Bottom panel: time-series lines]
    SensorPanel --> TempLine[temperature line]
    SensorPanel --> VibLine[vibration line]
    SensorPanel --> HistoryWindow[rolling history window]
```

## Configuration

The initial implementation uses a static configuration object.

Current defaults:

- camera queue size: 2
- sensor queue size: 32
- status queue size: 32
- camera resolution: 320 x 240
- camera fps: 8.0
- sensor rate: 10.0 Hz
- plot update interval: 100 ms
- sensor history window: 20 seconds

These defaults were selected to keep CPU load modest while still making the asynchronous behavior visible.

## Shutdown Behavior

The application uses a shared stop event for cooperative shutdown.

Shutdown is triggered by either of the following:

- closing the matplotlib window
- receiving SIGINT or SIGTERM

Termination sequence:

1. set the shared stop event
2. let workers exit their loops
3. join each process with a timeout
4. terminate any still-running process
5. close queues and join queue threads

```mermaid
sequenceDiagram
    participant User
    participant Main as Main Process
    participant Camera as Camera Worker
    participant Sensor as Sensor Worker

    User->>Main: close window or send Ctrl+C
    Main->>Main: set stop event
    Main->>Camera: request shutdown
    Main->>Sensor: request shutdown
    Camera-->>Main: exit loop
    Sensor-->>Main: exit loop
    Main->>Main: join processes
    alt process still alive
        Main->>Camera: terminate
        Main->>Sensor: terminate
    end
    Main->>Main: close queues
```

## Design Rationale

### Why plotting is not a child process

Even though the original problem statement mentions separating the plotting role, the first implementation keeps plotting in the main process because:

- matplotlib GUI backends are more stable in the main process on macOS
- the multiprocessing part is still demonstrated by separating the data producers
- this reduces initial complexity and makes debugging simpler

This is a deliberate tradeoff for the first working version, not a limitation of the long-term architecture.

### Why synthetic data is included

The goal of the first implementation is reproducibility.

- the demo should run even without physical hardware
- synthetic sensor data keeps the plot active for verification
- synthetic camera frames provide a deterministic fallback path when OpenCV cannot open a device

## Known Limitations

- camera frames are copied through multiprocessing queues, so this design is not intended for high-resolution high-fps workloads
- sensor input is synthetic only in the first version
- status messages are last-value only and not persisted
- there is no command-line configuration yet

## Validation Status

The current implementation has been run with the command below and exited successfully.

```bash
uv run main.py
```

Observed behavior:

- the application starts successfully
- matplotlib opens and runs
- there were font warnings caused by non-ASCII status messages, so the implementation now uses ASCII status messages for plot titles

## Mapping To Source Files

- [main.py](main.py)
  thin entry point
- [mp_demo/app.py](mp_demo/app.py)
  process creation, queue creation, signal handling, shutdown flow
- [mp_demo/workers.py](mp_demo/workers.py)
  camera worker, sensor worker, queue insertion policy, fallback camera generation
- [mp_demo/plotter.py](mp_demo/plotter.py)
  queue draining, rolling history management, figure update logic
- [mp_demo/config.py](mp_demo/config.py)
  runtime defaults