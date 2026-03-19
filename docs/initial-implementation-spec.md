# 初回実装仕様書

## 概要

このドキュメントでは、このリポジトリに含まれる multiprocessing デモアプリケーションの、最初に動作する実装仕様を定義します。

初回実装の目的は、次の責務を互いにブロックせず同時に動かせることを確認することです。

- カメラフレームの取得
- センサデータの取得
- matplotlib によるリアルタイム可視化

この実装では macOS 上での安定性を優先します。そのため、matplotlib の描画はメインプロセスに残し、データ生成側のみを子プロセスへ分離します。

## スコープ

### 対象に含めるもの

- 1 つのカメラ取得 worker プロセス
- 1 つのセンサ生成 worker プロセス
- 描画とライフサイクル制御を担う 1 つのメインプロセス
- 独立したデータチャネルごとの複数の multiprocessing Queue
- 共有 stop event を使った正常終了
- 実カメラから疑似カメラフレームへのフォールバック

### 対象に含めないもの

- 実センサハードウェアとの接続
- フレームやセンサ値の永続保存
- リサイズと色変換を超える画像処理パイプライン
- shared memory を使った最適化
- ソケットやシリアルポートを使ったリモート通信

## 実行時アーキテクチャ

初回実装では、3 つの実行単位を使います。

- メインプロセス
  GUI、matplotlib のイベントループ、Queue の消費、終了処理を担います
- カメラ worker プロセス
  OpenCV からフレームを読み取り、最新フレームを camera queue に投入します
- センサ worker プロセス
  疑似センサ値を生成し、時系列サンプルを sensor queue に投入します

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

## プロセスごとの責務

### メインプロセス

matplotlib を操作できるのはメインプロセスだけです。

責務:

- Queue と共有 stop event を生成する
- spawn コンテキストで子プロセスを起動する
- matplotlib の Figure と animation ループを保持する
- 各 Queue から最新の利用可能データを読み取る
- 画像パネルとセンサ履歴プロットを更新する
- ウィンドウクローズやシグナル受信時に子プロセスを終了する

この構成にした理由:

- macOS では GUI フレームワークや matplotlib バックエンドはメインプロセスに置いた方が安定しやすい
- データ生成側だけを子プロセスへ分離しても、multiprocessing と複数 Queue の利用は十分に実証できる

### カメラ worker

責務:

- OpenCV で実カメラを開けるか試す
- フレームを設定済みの幅と高さにリサイズする
- matplotlib 用に BGR から RGB へ変換する
- 最新フレームを camera queue に書き込む
- 起動結果や失敗状態を status queue へ通知する
- 実カメラが使えない場合は、疑似アニメーションフレームへフォールバックする

動作ルール:

- フレームレートは設定値で制限する
- camera queue が満杯なら最古の要素を捨て、最新フレームを保持する
- フレーム取得に失敗した場合は、短い待機のあと再試行する

### センサ worker

責務:

- 一定周期で疑似センサ値を生成する
- タイムスタンプ付きの値を sensor queue に送る
- worker の起動状態を status queue に通知する

初回実装では次の 2 系列を出力します。

- temperature
- vibration

値は、決定的な波形に小さなランダムノイズを重ねて生成します。これにより、プロットは十分に動きが見えつつ、挙動を理解しやすく保てます。

## プロセス間通信

このアプリケーションでは、1 本の混在 Queue ではなく、複数 Queue を意図的に使います。こうすることで各データストリームを独立に扱え、バックプレッシャーも整理しやすくなります。

### Queue

- camera_queue
  カメラフレームを運ぶ
- sensor_queue
  センササンプルを運ぶ
- status_queue
  表示用の worker ステータスメッセージを運ぶ

### Queue の運用方針

この実装では、最新値優先の戦略を採用します。

- camera_queue は、リアルタイムビューアでは古いフレームの価値が低いため小さく保つ
- Queue が満杯なら、最古の要素を捨ててから最新要素を入れる
- 描画側では各 Queue を drain し、カメラは最新フレームのみ、センサは直近サンプル群を反映する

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

## データ契約

### Camera queue の payload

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
- frame は matplotlib にそのまま渡せるサイズの 3 チャネル RGB 画像
- source は、実カメラ由来かフォールバックの疑似生成かを示す

### Sensor queue の payload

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

### Status queue の payload

status queue は、プロットタイトルに簡潔に表示するための worker 状態情報を運びます。

```python
{
    "timestamp": float,
    "level": str,
    "source": str,
    "message": str,
}
```

## 描画レイアウト

Figure は縦に 2 つのパネルで構成します。

- 上段パネル
  最新のカメラフレーム
- 下段パネル
  temperature と vibration のローリング時系列プロット

センサパネルでは、設定で定義された履歴ウィンドウのみを保持します。新しいサンプルが追加されるたびに、古いサンプルは削除されます。

```mermaid
flowchart TD
    Figure[Matplotlib Figure]
    Figure --> CameraPanel[Top panel: latest RGB frame]
    Figure --> SensorPanel[Bottom panel: time-series lines]
    SensorPanel --> TempLine[temperature line]
    SensorPanel --> VibLine[vibration line]
    SensorPanel --> HistoryWindow[rolling history window]
```

## 設定

初回実装では、静的な設定オブジェクトを使います。

現在のデフォルト値:

- camera queue size: 2
- sensor queue size: 32
- status queue size: 32
- camera resolution: 320 x 240
- camera fps: 8.0
- sensor rate: 10.0 Hz
- plot update interval: 100 ms
- sensor history window: 20 seconds

これらの値は、CPU 負荷を抑えつつ、非同期動作が十分に見えるように選定しています。

## 終了動作

アプリケーションは、協調的な終了のために共有 stop event を使います。

終了トリガーは次のいずれかです。

- matplotlib ウィンドウを閉じる
- SIGINT または SIGTERM を受信する

終了シーケンス:

1. 共有 stop event を立てる
2. worker がループを抜けるのを待つ
3. 各プロセスをタイムアウト付きで join する
4. まだ動作中のプロセスがあれば terminate する
5. Queue を閉じ、Queue thread を join する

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

## 設計上の判断理由

### なぜ描画を子プロセスにしていないのか

元の問題設定では描画責務の分離にも触れていますが、初回実装では描画をメインプロセスに残しています。理由は次の通りです。

- macOS では matplotlib の GUI バックエンドはメインプロセスに置いた方が安定しやすい
- データ生成側を分離するだけでも multiprocessing の効果は十分に確認できる
- 初回実装の複雑さを抑え、デバッグしやすくできる

これは、最初に動く版を成立させるための意図的なトレードオフであり、長期的なアーキテクチャ上の制約を意味するものではありません。

### なぜ疑似データを含めているのか

初回実装の目的は再現性の確保です。

- 物理ハードウェアがなくてもデモを動かせるようにするため
- 疑似センサデータでプロットが継続的に動作することを確認するため
- OpenCV でデバイスを開けない場合でも、疑似カメラフレームでフォールバック経路を保証するため

## 既知の制約

- カメラフレームは multiprocessing Queue 経由でコピーされるため、高解像度かつ高 fps の用途には向かない
- センサ入力は初回版では疑似データのみ
- status message は最新値のみで、永続化しない
- まだコマンドライン設定には対応していない

## 検証状況

現在の実装は、次のコマンドで実行し、正常に終了することを確認しています。

```bash
uv run main.py
```

確認できたこと:

- アプリケーションは正常に起動する
- matplotlib のウィンドウが開いて動作する
- 非 ASCII の status message によるフォント警告が出たため、現在は plot title 用の status message を ASCII に統一している

## ソースファイルとの対応

- [main.py](main.py)
  薄いエントリポイント
- [mp_demo/app.py](mp_demo/app.py)
  プロセス生成、Queue 生成、シグナル処理、終了フロー
- [mp_demo/workers.py](mp_demo/workers.py)
  camera worker、sensor worker、Queue への投入方針、フォールバック用疑似カメラ生成
- [mp_demo/plotter.py](mp_demo/plotter.py)
  Queue の drain、ローリング履歴管理、Figure 更新ロジック
- [mp_demo/config.py](mp_demo/config.py)
  実行時デフォルト設定