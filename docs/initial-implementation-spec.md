# 実装仕様書

## 概要

このドキュメントでは、このリポジトリに含まれる multiprocessing デモアプリケーションの実装仕様を定義します。

この実装の目的は、次の責務を互いにブロックさせすぎず同時に動かしながら、保存完全性も満たすことです。

- カメラフレームの取得
- センサデータの取得
- DearPyGui によるリアルタイム可視化
- カメラ動画の保存
- センサ値の csv 保存

この実装では macOS 上での安定性を優先します。そのため、DearPyGui の描画はメインプロセスに残し、データ生成側と保存側を子プロセスへ分離します。

## スコープ

### 対象に含めるもの

- 1 つのカメラ取得 worker プロセス
- 1 つのセンサ生成 worker プロセス
- 1 つの recorder worker プロセス
- 描画とライフサイクル制御を担う 1 つのメインプロセス
- 表示系と保存系を分けた複数の multiprocessing Queue
- GUI からの録画開始停止
- 共有 stop event を使った正常終了
- 実カメラから疑似カメラフレームへのフォールバック
- mp4 動画保存
- センサ種別ごとの csv 保存
- 15 分ごとのファイルローテーション

### 対象に含めないもの

- 実センサハードウェアとの接続
- リサイズと色変換を超える画像処理パイプライン
- shared memory を使った最適化
- ソケットやシリアルポートを使ったリモート通信

## 実行時アーキテクチャ

この実装では、4 つの実行単位を使います。

- メインプロセス
  GUI、DearPyGui のレンダーループ、Queue の消費、録画開始停止制御、終了処理を担います
- カメラ worker プロセス
  OpenCV からフレームを読み取り、表示用と保存用の両 Queue に投入します
- センサ worker プロセス
  疑似センサ値を生成し、表示用と保存用の両 Queue に投入します
- recorder worker プロセス
  保存用 Queue を消費し、動画ファイルと csv を書き込みます

```mermaid
flowchart LR
    subgraph MainProcess[Main Process]
        App[App bootstrap]
        Plotter[LivePlotter]
        Control[Recording controller]
        Shutdown[Signal and shutdown handling]
    end

    subgraph CameraProcess[Camera Worker Process]
        Camera[OpenCV capture or synthetic camera]
    end

    subgraph SensorProcess[Sensor Worker Process]
        Sensor[Synthetic sensor generator]
    end

    subgraph RecorderProcess[Recorder Worker Process]
        Recorder[Video and CSV writer]
    end

    Camera -->|camera_queue preview| Plotter
    Sensor -->|sensor_queue preview| Plotter
    Camera -->|camera_record_queue| Recorder
    Sensor -->|sensor_record_queue| Recorder
    Camera -->|status_queue| Plotter
    Sensor -->|status_queue| Plotter
    Recorder -->|status_queue| Plotter
    App --> Camera
    App --> Sensor
    Control --> Recorder
    Shutdown --> Camera
    Shutdown --> Sensor
    Shutdown --> Recorder
```

## プロセスごとの責務

### メインプロセス

DearPyGui を操作できるのはメインプロセスだけです。

責務:

- Queue と共有 stop event を生成する
- spawn コンテキストで子プロセスを起動する
- DearPyGui の window、texture、plot 更新ループを保持する
- 表示用 Queue から最新の利用可能データを読み取る
- 画像パネルとセンサ履歴プロットを更新する
- 録画開始停止を recorder worker へ通知する
- ウィンドウクローズやシグナル受信時に子プロセスを終了する

この構成にした理由:

- macOS では GUI フレームワークはメインプロセスに置いた方が安定しやすい
- データ生成と保存を子プロセスへ分離することで、GUI の責務を軽く保てる

### カメラ worker

責務:

- OpenCV で実カメラを開けるか試す
- フレームを設定済みの幅と高さにリサイズする
- DearPyGui のテクスチャ表示用に BGR から RGB へ変換する
- 最新フレームを表示用 camera queue に書き込む
- 全フレームを保存用 camera_record_queue に書き込む
- 起動結果や失敗状態を status queue へ通知する
- 実カメラが使えない場合は、疑似アニメーションフレームへフォールバックする

動作ルール:

- フレームレートは設定値で制限する
- 表示用 queue が満杯なら最古の要素を捨て、最新フレームを保持する
- 保存用 queue は drop せず、必要なら writer 側が追いつくまで待つ
- フレーム取得に失敗した場合は、短い待機のあと再試行する

### センサ worker

責務:

- 一定周期で疑似センサ値を生成する
- タイムスタンプ付きの値を表示用 sensor queue に送る
- タイムスタンプ付きの値を保存用 sensor_record_queue に送る
- worker の起動状態を status queue に通知する

実装では次の 2 系列を出力します。

- temperature
- vibration

値は、決定的な波形に小さなランダムノイズを重ねて生成します。これにより、プロットは十分に動きが見えつつ、挙動を理解しやすく保てます。

### recorder worker

責務:

- 録画開始時にセッションディレクトリを作成する
- カメラフレームを mp4 へ書き込む
- センサ値を種別ごとの csv へ書き込む
- 15 分ごとに part 単位でファイルをローテーションする
- 停止要求時に Queue を掃き切り、flush と close を完了させる

## プロセス間通信

このアプリケーションでは、1 本の混在 Queue ではなく、複数 Queue を意図的に使います。表示と保存で要求が違うため、経路を分離しています。

### Queue

- camera_queue
  表示用のカメラフレームを運ぶ
- sensor_queue
  表示用のセンササンプルを運ぶ
- camera_record_queue
  保存用のカメラフレームを運ぶ
- sensor_record_queue
  保存用のセンササンプルを運ぶ
- status_queue
  表示用の状態メッセージを運ぶ
- recorder_command_queue
  録画開始停止コマンドを運ぶ
- recorder_reply_queue
  recorder の開始停止完了通知を運ぶ

### Queue の運用方針

この実装では、表示系と保存系で異なる戦略を採用します。

- 表示用 Queue は最新値優先
- 保存用 Queue は drop しない
- 描画側では preview Queue を drain し、カメラは最新フレームのみ、センサは直近サンプル群を反映する
- recorder 側では record Queue を消費し、全データをファイルへ書く

```mermaid
sequenceDiagram
    participant CW as Camera Worker
    participant CQ as Camera Preview Queue
    participant CRQ as Camera Record Queue
    participant SW as Sensor Worker
    participant SQ as Sensor Preview Queue
    participant SRQ as Sensor Record Queue
    participant MP as Main Process
    participant RW as Recorder Worker

    loop Each camera cycle
        CW->>CQ: put latest frame
        alt Preview queue full
            CW->>CQ: discard oldest frame
            CW->>CQ: put newest frame
        end
        CW->>CRQ: put every frame
    end

    loop Each sensor cycle
        SW->>SQ: put latest sample
        SW->>SRQ: put every sensor sample
    end

    loop Each plot update
        MP->>CQ: drain queued frames
        MP->>SQ: drain queued samples
        MP->>MP: update image and line plots
    end

    loop Each record cycle
        RW->>CRQ: read queued camera frames
        RW->>SRQ: read queued sensor samples
        RW->>RW: write mp4 and csv files
    end
```

## データ契約

### Camera preview queue の payload

カメラ worker は次の構造の辞書を送ります。

```python
{
    "timestamp": float,
    "frame": numpy.ndarray,
    "source": "camera" | "synthetic",
}
```

意味:

- timestamp は time.time による wall-clock time
- frame は DearPyGui のテクスチャへ変換しやすいサイズの 3 チャネル RGB 画像
- source は、実カメラ由来かフォールバックの疑似生成かを示す

### Sensor preview queue の payload

センサ worker は次の構造の辞書を送ります。

```python
{
    "timestamp": float,
    "values": {
        "temperature": float,
        "vibration": float,
    },
}
```

### Record queue の payload

保存用 queue には recording session id を含む payload を送ります。

カメラフレーム:

```python
{
    "kind": "frame",
    "session_id": int,
    "timestamp": float,
    "frame": numpy.ndarray,
}
```

センササンプル:

```python
{
    "kind": "sample",
    "session_id": int,
    "timestamp": float,
    "values": {
        "temperature": float,
        "vibration": float,
    },
}
```

終了通知:

```python
{
    "kind": "session_end",
    "session_id": int,
    "source": "camera" | "sensor",
}
```

### Status queue の payload

status queue は、GUI 上の状態表示に簡潔に反映するための状態情報を運びます。

```python
{
    "timestamp": float,
    "level": str,
    "source": str,
    "message": str,
}
```

## 保存ファイル

- カメラは mp4 で保存する
- センサ値は sensor 種別ごとに csv で保存する
- ファイル名には録画開始時刻をミリ秒まで含める
- 15 分ごとに part 単位でローテーションする

例:

- camera_20260319_142530_123_part001.mp4
- temperature_20260319_142530_123_part001.csv
- vibration_20260319_142530_123_part001.csv

csv の列:

- timestamp_unix
- value

## 描画レイアウト

GUI は録画制御を加えた 3 つの主要領域で構成します。

- 上段制御領域
  録画開始停止ボタンと録画状態表示
- 中段パネル
  最新のカメラフレーム
- 下段パネル
  temperature と vibration のローリング時系列プロット

センサパネルでは、設定で定義された履歴ウィンドウのみを保持します。新しいサンプルが追加されるたびに、古いサンプルは削除されます。

```mermaid
flowchart TD
    Figure[DearPyGui Window]
    Figure --> RecordingPanel[Top controls: start and stop recording]
    Figure --> CameraPanel[Middle panel: latest RGB frame]
    Figure --> SensorPanel[Bottom panel: time-series lines]
    SensorPanel --> TempLine[temperature line]
    SensorPanel --> VibLine[vibration line]
    SensorPanel --> HistoryWindow[rolling history window]
```

## 設定

この実装では、静的な設定オブジェクトを使います。

現在のデフォルト値:

- camera queue size: 2
- sensor queue size: 32
- camera record queue size: 128
- sensor record queue size: 2048
- status queue size: 32
- control queue size: 32
- camera resolution: 320 x 240
- camera fps: 8.0
- sensor rate: 10.0 Hz
- plot update interval: 100 ms
- sensor history window: 20 seconds
- records directory: records/
- rotation interval: 15 minutes

これらの値は、GUI の追従性を保ちつつ、保存完全性を優先できるように選定しています。

## 録画開始停止フロー

録画開始:

1. GUI の Start recording を押す
2. main process が recorder worker に start command を送る
3. recorder worker が session directory と出力ファイルを開く
4. recorder worker が started reply を返す
5. main process が recording session id を共有状態へ反映する
6. camera worker と sensor worker が保存用 Queue への送信を開始する

録画停止:

1. GUI の Stop recording を押す
2. main process が recording session id を 0 に戻す
3. worker が最後のデータ送信後に session_end marker を record Queue へ送る
4. recorder worker が camera と sensor の両方の終了 marker を受け取る
5. recorder worker が flush と close を完了する
6. recorder worker が stopped reply を返す

## 終了動作

アプリケーションは、協調的な終了のために共有 stop event を使います。

終了トリガーは次のいずれかです。

- DearPyGui ウィンドウを閉じる
- SIGINT または SIGTERM を受信する

終了シーケンス:

1. 共有 stop event を立てる
2. active な録画セッションがあれば recorder worker に停止要求を送る
3. worker がループを抜けるのを待つ
4. recorder worker が Queue を掃き切ってファイルを閉じる
5. 各プロセスをタイムアウト付きで join する
6. まだ動作中のプロセスがあれば terminate する
7. Queue を閉じ、Queue thread を join する

```mermaid
sequenceDiagram
    participant User
    participant Main as Main Process
    participant Camera as Camera Worker
    participant Sensor as Sensor Worker
    participant Recorder as Recorder Worker

    User->>Main: close window or send Ctrl+C
    Main->>Main: set stop event
    Main->>Recorder: stop active recording
    Main->>Camera: request shutdown
    Main->>Sensor: request shutdown
    Camera-->>Recorder: session_end marker
    Sensor-->>Recorder: session_end marker
    Recorder-->>Main: flush and close files
    Main->>Main: join processes
    alt process still alive
        Main->>Camera: terminate
        Main->>Sensor: terminate
        Main->>Recorder: terminate
    end
    Main->>Main: close queues
```

## 設計上の判断理由

### なぜ保存経路を別 Queue と別 process にしたのか

- 表示と保存では求める性質が違うため
- 表示では最新値優先が適切だが、保存では drop を避ける必要があるため
- GUI が一時的に遅くなっても保存完全性を優先できるため

### なぜ描画を子プロセスにしていないのか

- macOS では DearPyGui の GUI ループはメインプロセスに置いた方が安定しやすい
- データ生成側と保存側を分離するだけでも multiprocessing の効果は十分に確認できる
- デバッグしやすく責務も明確になる

### なぜ疑似データを含めているのか

- 物理ハードウェアがなくてもデモを動かせるようにするため
- 疑似センサデータで保存経路も含めた動作確認を行うため
- OpenCV でデバイスを開けない場合でも、疑似カメラフレームでフォールバック経路を保証するため

## 既知の制約

- カメラフレームは multiprocessing Queue 経由でコピーされるため、高解像度かつ高 fps の用途には向かない
- センサ入力はまだ疑似データのみ
- 保存完全性を優先するため、保存先ディスクが遅いと取得側が待たされることがある
- まだコマンドライン設定には対応していない

## 検証状況

現在の実装は、次のコマンドで起動確認を行います。

```bash
uv run main.py
```

確認対象:

- アプリケーションは正常に起動する
- DearPyGui のウィンドウが開いて動作する
- GUI 上でカメラ状態とセンサ状態が継続更新される
- GUI から録画開始停止できる
- records/ 配下に mp4 と csv が出力される

## ソースファイルとの対応

- [main.py](main.py)
  薄いエントリポイント
- [mp_demo/app.py](mp_demo/app.py)
  プロセス生成、Queue 生成、録画制御、シグナル処理、終了フロー
- [mp_demo/workers.py](mp_demo/workers.py)
  camera worker、sensor worker、preview と record の二重送信、フォールバック用疑似カメラ生成
- [mp_demo/recording.py](mp_demo/recording.py)
  recorder worker、動画保存、csv 保存、ローテーション、録画開始停止制御
- [mp_demo/plotter.py](mp_demo/plotter.py)
  Queue の drain、ローリング履歴管理、DearPyGui の画面更新ロジック、録画ボタン
- [mp_demo/config.py](mp_demo/config.py)
  実行時デフォルト設定
