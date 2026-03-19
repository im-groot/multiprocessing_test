# recorder_worker 実装ドキュメント

## 概要

recorder_worker は、録画専用プロセスのメインループです。

この worker は次の責務を持ちます。

- 録画開始、停止、終了コマンドを処理する
- カメラとセンサの保存用 Queue を消費する
- mp4 と csv を session 単位で保存する
- 15 分ごとに part を切り替える
- 停止時に Queue を掃き切ってから安全に close する

実装本体は [mp_demo/recording.py](mp_demo/recording.py) の recorder_worker にあります。

## 入力と出力

recorder_worker は 6 つの Queue と 1 つの Event を使います。

- camera_record_queue
  カメラの全フレームを受け取る保存用 Queue
- sensor_record_queue
  センサの全サンプルを受け取る保存用 Queue
- command_queue
  main process からの start、stop、shutdown を受け取る Queue
- reply_queue
  started、stopped、start_failed を返す Queue
- status_queue
  GUI 表示用の状態メッセージを返す Queue
- stop_event
  アプリケーション全体の終了要求
- config
  保存先、ローテーション時間、codec 候補を含む設定

```mermaid
flowchart LR
    Main[Main process]
    Camera[Camera worker]
    Sensor[Sensor worker]
    Recorder[recorder_worker]
    Files[mp4 and csv files]

    Main -->|command_queue| Recorder
    Recorder -->|reply_queue| Main
    Recorder -->|status_queue| Main
    Camera -->|camera_record_queue| Recorder
    Sensor -->|sensor_record_queue| Recorder
    Recorder --> Files
```

## 内部状態

worker はループ中で次の内部状態を持ちます。

- active_session
  現在録画中の RecordingSession。録画していない時は None
- shutdown_requested
  shutdown コマンドを受けたかどうか
- waiting_for_stop
  stop コマンドを受けたが、まだ保存データを取り切っていない状態かどうか
- finished_sources
  camera と sensor のどちらから session_end を受け取ったかを表す集合

状態遷移の意図は単純です。

- start を受けたら active_session を作る
- stop を受けたら waiting_for_stop を立てる
- camera と sensor の両方から session_end を受けたら close する
- shutdown を受けても active_session がある間はすぐには抜けない

## メインループ

recorder_worker は polling ベースの二重ループです。

1. command_queue を空になるまで読み取る
2. active_session があれば record Queue を drain する
3. ローテーション条件を確認する
4. 停止完了条件を満たしたら close する
5. 終了条件を確認する
6. 10ms sleep して次の周回へ進む

この構造により、別スレッドを使わずに command 処理と保存処理を 1 つの状態機械にまとめています。

## start コマンドの処理

action が start の場合、worker は新しい RecordingSession を作成します。

処理の流れ:

1. 既存 session があれば close する
2. RecordingSession.create を呼ぶ
3. session directory を作成する
4. part001 用の mp4 と csv を open する
5. waiting_for_stop を false に戻す
6. finished_sources を空に戻す
7. reply_queue に started を返す
8. status_queue に開始メッセージを送る

開始処理で例外が出た場合は start_failed を reply_queue に返します。main process はこの応答を見て録画状態を切り替えます。

```mermaid
sequenceDiagram
    participant Main as Main process
    participant RW as recorder_worker
    participant Session as RecordingSession
    participant FS as File system

    Main->>RW: start command
    RW->>Session: create(command, config, cv2)
    Session->>FS: create session directory
    Session->>FS: open mp4 and csv for part001
    RW-->>Main: started reply
    RW-->>Main: status info
```

## stop コマンドの処理

action が stop の場合、worker はその場では close しません。

行っているのは次の 2 つだけです。

- waiting_for_stop を true にする
- status_queue に stopping メッセージを送る

これは、stop を受けた直後にも camera_record_queue と sensor_record_queue に未処理データが残っているためです。ここで即 close すると取りこぼしが発生します。

## session_end を使った停止完了判定

camera worker と sensor worker は、録画中 session が終わる時に session_end を record Queue へ送ります。

recorder_worker は drain 中にこれを検出し、finished_sources に記録します。

- camera_record_queue の session_end を受けたら camera を追加
- sensor_record_queue の session_end を受けたら sensor を追加

停止完了条件は次の両方です。

- waiting_for_stop が true
- finished_sources が {"camera", "sensor"} である

この条件を満たした時だけ、session の close と stopped reply を行います。

```mermaid
sequenceDiagram
    participant Main as Main process
    participant CW as Camera worker
    participant SW as Sensor worker
    participant RW as recorder_worker

    Main->>RW: stop command
    Main->>CW: recording_session_id = 0
    Main->>SW: recording_session_id = 0
    CW->>RW: remaining frames
    SW->>RW: remaining samples
    CW->>RW: session_end(camera)
    SW->>RW: session_end(sensor)
    RW->>RW: close session files
    RW-->>Main: stopped reply
```

## Queue drain の実装方針

recorder_worker 自身は、実データの書き込み詳細を補助関数と RecordingSession に委譲しています。

### _drain_camera_record_queue

- camera_record_queue を空になるまで get_nowait する
- item.kind が session_end の場合は finished_sources を更新する
- current session 以外のデータは無視する
- current session の frame は write_frame に渡す

### _drain_sensor_record_queue

- sensor_record_queue を空になるまで get_nowait する
- item.kind が session_end の場合は finished_sources を更新する
- current session 以外のデータは無視する
- current session の values は write_sensor_values に渡す

この設計により、recorder_worker 本体は状態制御に集中でき、ファイルフォーマットの詳細は RecordingSession 側へ閉じ込められています。

## RecordingSession の役割

RecordingSession は、1 つの録画 session に属するファイル群を管理します。

主な責務:

- session directory の管理
- 動画 writer の open と release
- sensor ごとの csv open と close
- frame の書き込み
- sensor 値の書き込み
- part ローテーション

### 動画保存

- camera_YYYYMMDD_HHMMSS_mmm_partNNN.mp4 を作成する
- config.video_codec_candidates を順に試し、開けた codec を採用する
- GUI 表示用 frame は RGB なので、保存時に BGR へ戻して書き込む

### センサ保存

- sensor ごとに csv を分ける
- ヘッダは timestamp_unix,value
- 値は writerow で逐次書き込む
- buffering=1 を指定して行単位 flush を行いやすくする

## ローテーション処理

active_session.should_rotate が true の時に rotate を呼びます。

rotate の流れ:

1. 現在 part の mp4 と csv を close する
2. part_index を 1 増やす
3. 新しい part の mp4 と csv を open する
4. status_queue にローテーション通知を送る

これにより長時間運用時でもファイルサイズと区切りを一定に保てます。

## shutdown の処理

shutdown コマンドを受けた時は、shutdown_requested を true にするだけです。

即座に break しない理由:

- active_session が残っているかもしれない
- 未保存データが Queue に残っているかもしれない
- stop と同じく安全な close を通したい

worker は active_session が None になった時点で初めてループを抜けます。

## 設計上のポイント

### 1. stop で即 close しない

最も重要な点です。停止要求と停止完了を分けることで、record Queue に積まれた最後のデータを取りこぼしにくくしています。

### 2. session_end を camera と sensor の両方で待つ

どちらか一方だけを待つと、片方の保存が途中で切れる可能性があります。両 source の終了を見てから close することで、session 境界を明確にしています。

### 3. preview 系と record 系を分離している

GUI は最新値優先、保存は取りこぼし防止という異なる要求があるためです。recorder_worker は record 系だけを担当します。

### 4. 状態機械を 1 プロセス 1 ループに閉じている

別スレッド構成より単純で、録画のライフサイクルを追いやすくなっています。

## 既知の注意点

- command_queue と record Queue は polling で処理しているため、極端な高負荷環境では効率に限界があります
- OpenCV が無い場合は start_failed になります
- 停止完了は worker からの session_end に依存するため、producer 側が異常停止すると stopped reply が返らず timeout になる可能性があります

## 関連ファイル

- [mp_demo/recording.py](mp_demo/recording.py)
  recorder_worker 本体、RecordingController、RecordingSession
- [mp_demo/workers.py](mp_demo/workers.py)
  frame、sample、session_end を record Queue へ送る producer 側実装
- [mp_demo/app.py](mp_demo/app.py)
  recorder process 起動と Queue 配線
- [README.md](README.md)
  全体の利用方法