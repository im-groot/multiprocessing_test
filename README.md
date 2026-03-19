# multiprocessing camera + sensor demo

Python の multiprocessing を使って、カメラ入力とセンサ入力を別プロセスで処理し、DearPyGui でリアルタイム描画しながら、録画と CSV 保存も行うデモです。

## 構成

- camera worker
  OpenCV で実カメラを読み取ります。カメラが使えない環境では疑似カメラへフォールバックします。
- sensor worker
  疑似センサ値を一定周期で生成します。
- recorder worker
  動画ファイルとセンサ CSV を保存します。15 分ごとにファイルをローテーションします。
- main process
  DearPyGui で画像と時系列を表示し、録画開始停止を制御します。

使用する Queue は次の 7 本です。

- camera_queue
  表示用の最新カメラフレーム
- sensor_queue
  表示用の最新センサ値
- camera_record_queue
  保存用の全カメラフレーム
- sensor_record_queue
  保存用の全センササンプル
- status_queue
  状態表示用メッセージ
- recorder_command_queue
  録画開始停止コマンド
- recorder_reply_queue
  recorder からの応答

## セットアップ

```bash
python -m venv .venv
source .venv/bin/activate
pip install -r requirements.txt
```

## 実行

```bash
python main.py
```

## 録画保存

- GUI の Start recording ボタンで録画を開始します。
- GUI の Stop recording ボタンで録画を停止します。
- 保存先は records/ 配下です。
- 録画セッションごとにディレクトリを作成します。
- カメラは mp4 で保存します。
- センサは種別ごとに csv で保存します。
- ファイルは 15 分ごとに part 単位でローテーションします。

出力例:

- records/20260319_142530_123/camera_20260319_142530_123_part001.mp4
- records/20260319_142530_123/temperature_20260319_142530_123_part001.csv
- records/20260319_142530_123/vibration_20260319_142530_123_part001.csv

## ファイル構成

- [main.py](main.py)
  アプリの起動点です。
- [mp_demo/app.py](mp_demo/app.py)
  Queue と Process の生成、録画制御、シグナル処理、終了処理を持ちます。
- [mp_demo/workers.py](mp_demo/workers.py)
  カメラ worker とセンサ worker を持ちます。
- [mp_demo/recording.py](mp_demo/recording.py)
  recorder worker と録画制御を持ちます。
- [mp_demo/plotter.py](mp_demo/plotter.py)
  DearPyGui で画像とセンサ値を描画し、録画ボタンを表示します。
- [mp_demo/config.py](mp_demo/config.py)
  デモ用の設定値をまとめています。

## 実装方針

- macOS での安定性を優先して、DearPyGui 描画はメインプロセスに置いています。
- 表示用 Queue は最新値優先です。
- 保存用 Queue は取りこぼし防止のため drop しません。
- 保存処理は recorder worker に分離し、GUI とは独立に動かしています。
- センサ CSV は sensor 種別ごとに分け、録画セッション開始時刻をファイル名に使います。

## 詳細仕様

- 初回実装の詳細仕様は [docs/initial-implementation-spec.md](docs/initial-implementation-spec.md) を参照してください。
- recorder_worker の詳細は [docs/recorder-worker.md](docs/recorder-worker.md) を参照してください。