# multiprocessing camera + sensor demo

Python の multiprocessing を使って、カメラ入力とセンサ入力を別プロセスで処理し、matplotlib でリアルタイム描画する最小デモです。

## 構成

- camera worker
  OpenCV で実カメラを読み取ります。カメラが使えない環境では疑似カメラへフォールバックします。
- sensor worker
  疑似センサ値を一定周期で生成します。
- main process
  複数 Queue を受け取り、matplotlib で画像と時系列を同時に描画します。

使用する Queue は次の 3 本です。

- camera_queue
- sensor_queue
- status_queue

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

## ファイル構成

- [main.py](main.py)
  アプリの起動点です。
- [mp_demo/app.py](mp_demo/app.py)
  Queue と Process の生成、シグナル処理、終了処理を持ちます。
- [mp_demo/workers.py](mp_demo/workers.py)
  カメラ worker とセンサ worker を持ちます。
- [mp_demo/plotter.py](mp_demo/plotter.py)
  matplotlib で画像とセンサ値を描画します。
- [mp_demo/config.py](mp_demo/config.py)
  デモ用の設定値をまとめています。

## 実装方針

- macOS での安定性を優先して、matplotlib 描画はメインプロセスに置いています。
- Queue が詰まった場合は古いデータを捨てて最新値を優先します。
- 実センサ接続や保存機能はまだ含めていません。将来の拡張ポイントとして worker を追加しやすい構成にしています。

## 詳細仕様

- 初回実装の詳細仕様は [docs/initial-implementation-spec.md](docs/initial-implementation-spec.md) を参照してください。