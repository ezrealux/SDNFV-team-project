# 實驗 1a：真實誤差 vs 流量偏斜度 α（純 Python）

對應 README「實驗設計」第 1 項的離線部分。問題：Theorem 1 的最壞情況寬度 w = ⌈e/ε⌉，在不同偏斜度的流量上實際有多寬鬆？
這是實驗 2（adaptive sizing）能省多少 SRAM 的上限依據。1b（Mininet + iPerf + BMv2）與 1c（彙整）見最後兩節：1b 已在 Mininet / BMv2 上實際執行（6 個情境、ε = 0.01），1c 的交叉驗證 6/6 一致。

## 做法

- 資料來源：合成 Zipf（s 即真值 α），以及真實 pcap（CAIDA / MAWI）依固定封包數切窗，每窗一個資料點。
  key = IPv4 srcAddr，和 `p4/cms.p4` 一致。每窗 N 相同，所以誤差/N 可直接比較。
- 對每個 (資料點, ε)：d = 4 固定，w = ⌈e/ε⌉，重複抽 R 次 pairwise hash（各 trial 用互不重疊的列），重用 `metrics.row_errors`。
- α 估計：前 100 名在 log-log rank-frequency 圖上的最小平方斜率（`metrics/skew.py`）；另輸出 top-10 佔比作交叉檢查。
- query 集合 = 資料流內全部 key + 1000 個不在資料流內的 key（量誤報）。

## 輸出（`results/csv_exp1/exp1.csv`，每列一個 資料點 × ε）

| 欄位 | 意義 |
|---|---|
| `alpha`, `top10_share` | 該資料點的偏斜度 |
| `err_mean/q50/q90/q99/max` | (â−a)/N，只看資料流內的 key；分位數由直方圖取 bin 上界（約 6% 解析度） |
| `slack_q99` | err_q99 /ε。< 1 表示實際 99% 分位誤差小於 εN，w 有浪費空間 |
| `hh_prec_φ`, `hh_rec_φ`, `hh_n_φ` | Heavy Hitter（a ≥ φN）的 precision、recall、真實 HH 數 |
| `c1_violations` | 低估次數，必須為 0 |

圖（`just plot-exp1`）：F1 slack vs α（y = 1 為 bound）、F2 HH precision vs α、F3 α 的分布。

## 執行

```sh
just fetch-mawi 20240115 -n 2000000                                 # 主機執行；只下載前 200 萬個封包 -> data/mawi_F_20240115.pcap
just exp1 --quick --zipf 0.0 0.5 1.0 1.5 2.0                       # 合成資料，R = 20
just exp1 --pcap data/mawi_F_20240115.pcap --window-packets 100000 --zipf 0.5 1.0 1.5 2.0   # 加上真實 trace
just plot-exp1
```

`--pcap` 支援 Ethernet（含 802.1Q）、raw IP（MAWI 常見）、Linux cooked；解析結果快取在 pcap 旁的 `.srcip.*.npy`。
大 trace 用 `--max-packets` / `--max-windows` 限制。`--n-total` 建議等於 `--window-packets`，合成與真實才在同一個 N 比較。

## 結果（R = 200、d = 4、窗 = 10⁵ 封包）

資料：5 組合成 Zipf（s = 0、0.5、1.0、1.5、2.0，n = 10⁴）＋ MAWI samplepoint-F 2024-01-15 14:00 的前 200 萬個封包
（181 萬個為 IPv4，切成 18 窗；平均每窗約 8750 個 distinct srcIP）。共 92 個資料點 × ε，C1 無違反。

**MAWI 的 α 範圍很窄：0.79 到 1.02**，top-10 佔比平均 0.27。偏斜度的兩端（α < 0.75、α > 1.05）完全沒有真實資料，
下面 α = 0 / 0.5 / 1.5 / 2.0 的點都是合成的。

99% 分位誤差 / (εN)（`slack_q99`），< 1 表示實際誤差小於 Theorem 1 的 bound：

| ε | MAWI（18 窗） | Zipf α=0 | α=0.5 | α=1.0 | α=1.5 | α=2.0 |
|---|---|---|---|---|---|---|
| 0.1 | 0.355–0.376 | 0.376 | 0.376 | 0.355 | 0.188 | 0.071 |
| 0.05 | 0.335–0.376 | 0.398 | 0.398 | 0.335 | 0.141 | 0.038 |
| 0.01 | 0.266–0.335 | 0.398 | 0.398 | 0.282 | 0.063 | 0.008 |
| 0.005 | 0.224–0.299 | 0.422 | 0.422 | 0.251 | 0.045 | 0.004 |

- 在 α ≈ 0.8 到 1.0 的真實流量上，同樣的 w 只用到 bound 的約 22% 到 38%；MAWI 與 α = 1.0 的合成 Zipf 在同一個水準，沒有明顯差異。
- 偏斜度再往上（α ≥ 1.5）slack 才大幅下降。真實 trace 沒有這個範圍；1b 在交換器上以 iperf3 + scapy 產生的混流（α = 1.15、1.57）也看到同樣的趨勢（見 1b 結果），但那仍是產生的流量，不是真實 trace。
- 偏斜度低（α ≤ 0.5）時 slack 約 0.4，這是 sketch 實際用到的上限；沒有可省的空間。
- Heavy Hitter（φ = 0.01，每窗約 9 到 10 個真實 HH）：ε = 0.1、0.05 時 precision = 0（誤差大到所有 key 都被判成 HH）；
  ε = 0.01 約 0.74 到 0.79；ε = 0.005 約 0.9 到 0.95。recall 恆為 1。
- 想把 HH precision 維持在高水準，在真實流量上需要 ε ≤ 0.005，而不是只看 slack 有多寬鬆。

## 限制

- 真實資料只有一個 trace（MAWI samplepoint-F，2024-01-15，前 200 萬個封包，約 2 分鐘的流量），沒有 CAIDA；窗與窗之間不獨立。
- MAWI 位址已匿名化，且是跨太平洋骨幹線的單一方向混合流量，不代表資料中心或一般校園網路。
- 相同 ε 下 d 固定為 4，沒有掃 d。
- α 的 Zipf 假設對真實 trace 未必成立；解讀時搭配 `top10_share`。

## 1b：Mininet + iperf3 + BMv2

**已在真實的 Mininet / BMv2 / iperf3 上執行**（結果見本節最後）。離線可測的部分（流量規劃、統計、重試、續跑、1c 比對）
另由 `tests/test_exp1_mininet.py` 用 FakeBench（以 Python golden model 充當交換器）驗證。換機器第一次執行請先 `--passes 1`、單一情境。

**拓樸與流量：** h1 → s1(cms.p4) → h3 放 Elephant，h2 → s1 → h4 放 Mice。因為 sketch 的 key 是 srcIP，
一條 iperf3 流只會是一個 key，所以 h1 加 k 個別名位址 `10.0.1.1..k`，每個別名各跑一條 `iperf3 -u -B <別名>` 的限速 UDP 流（1000 bytes 大封包）；
Mice 由 h2 用 scapy 偽造約 2000 個 srcIP、依 Zipf 分配封包數。偏斜度由「Elephant 佔比、Elephant 數、Mice 的 Zipf 指數」控制
（`traffic/mixed.py` 的 `SCENARIOS`，從全 Mice uniform 到 90% 由 4 條 Elephant 主導共 6 種）；α 是事後由 ground truth 估計，不是設定值。

**ground truth：** 在 s1 的四個 ingress 介面各開一個 `tcpdump -Q in`，合併後按 srcIP 計數（含 iperf3 控制連線與回程封包，它們也會進 sketch）。
不信任送端計數。守門檢查，任一不過該次送包作廢並重試：擷取無遺失、擷取封包數 == `total` register、register == Python golden model 逐位元相同。
連續失敗 2 次降速 20%（N 不變、時間拉長）；實際速率保證不高於要求的速率（時間無條件進位）。

**統計：** 與 1a 共用 `metrics.ErrorHHAccumulator`，輸出欄位相同（`source` 以 `mn_` 開頭，另有 `passes`、`retries`、`final_pps` 等）。
每次送包同時啟用 8 列，d = 4 時得 2 個獨立 trial；每次送包重抽 hash。一次送包只能用一個 w，所以一個 (情境, ε) 要各自送包；
其他 ε 可由 1c 在同一份 ground truth 上離線重播，不必再送包。

```sh
just exp1-mn --dry-run                          # 列出流量規劃與預估時間，不需要 Mininet
just exp1-mn --passes 1 --scenarios e50_k2      # 第一次：單一情境、單次送包
just exp1-mn --passes 10                        # 6 情境 × ε=0.01 × 10 次，約 0.4 小時（預設 3000 pps、N = 30000）
```

注意事項：
- **Docker image 要重新建置**：`docker/Dockerfile` 新增了 iperf3（原本沒有），執行 `just build`。
  iperf3 獨立成一個 `RUN`、放在 p4lang 套件之後，這樣加裝工具時不必重新從 openSUSE Build Service 下載 p4c / BMv2（該來源偶爾會暫時無法下載）。
- 速率上限 `--max-pps 8000` 是 Theorem 1 的 P4 實驗以 100 bytes 封包量到的 BMv2 吞吐量（見 `docs/dev-env.md`）；iperf3 用 1000 bytes 封包，所以起始預設 3000 pps 較保守，實際執行也用 3000 pps。
- iperf3 UDP 的送出節奏可能有突發，BMv2 可能因此丟包；守門檢查會發現並重試，但若 `retries` 很高要降低 `--pps`。
- 中斷後以同一個 `--out` 重跑即續跑：已完成的送包由 `raw/` 的 ground truth 重播，不再送包；參數不同時拒絕續跑。

## 1c：彙整與交叉驗證

```sh
just exp1-compare      # 讀 results/csv_exp1/exp1.csv（1a）與 results/csv_exp1_mn/（1b）
just plot-exp1         # 自動讀合併後的 exp1_all.csv，1a 圓點／方塊、1b 三角形畫在同一張圖
```

1. **交叉驗證**：把 1b 每次送包的 ground truth 在離線模擬重播（預設每次 R = 200 次 hash 抽樣，遠多於交換器上的 trial 數），
   比較交換器實測與模擬的 `slack_q99`、平均誤差、HH precision；比值落在 0.5–2 視為一致（trial 數有限、直方圖 bin 解析度約 6%）。
   兩者差異只應來自 hash 抽樣的隨機性；若系統性偏離，代表交換器的 sketch 與模型不同（register 已逐位元對過 golden model，所以更可能是 ground truth 或丟包的問題）。
2. **合併**：1a 與 1b 的列合併成 `exp1_all.csv`，輸出 `exp1_compare.csv`；Markdown 摘要表印在終端機（不另存檔）。

## 1b / 1c 結果

設定：6 個情境 × ε = 0.01（w = 272）、d = 4、pairwise，每個情境 10 次送包（每次 2 個 trial，共 20 個），
每次 N ≈ 30000（實測 30000–30124，多出的是 iperf3 控制連線的封包），3000 pps。
60 次送包全部一次通過守門檢查（tcpdump 無遺失、擷取封包數 == `total`、register == golden model），**0 次重試**，速率全程 3000 pps。
輸出在 `results/csv_exp1_mn/`；1c 的輸出為 `results/csv_exp1/exp1_compare.csv`、`exp1_all.csv`。

| 情境 | Elephant | α（事後估計） | top-10 佔比 | slack_q99（交換器 / 模擬） | 平均誤差/N（交換器 / 模擬） | HH precision φ=0.01（交換器 / 模擬）| 真實 HH 數 |
|---|---|---|---|---|---|---|---|
| flat | 無（Mice uniform） | 0.07 | 0.009 | 0.447 / 0.447 | 0.00229 / 0.00229 | —（無 HH） | 0 |
| mice_zipf1 | 無（Mice Zipf 1.0） | 0.99 | 0.358 | 0.266 / 0.266 | 0.000840 / 0.000840 | 1.00 / 0.99 | 13 |
| e30_k1 | 30%，1 條 | 0.69 | 0.339 | 0.299 / 0.299 | 0.00138 / 0.00138 | 0.975 / 0.968 | 1 |
| e50_k2 | 50%，2 條 | 0.84 | 0.526 | 0.211 / 0.211 | 0.000976 / 0.000981 | 1.00 / 1.00 | 2 |
| e70_k4 | 70%，4 條 | 1.15 | 0.714 | 0.133 / 0.133 | 0.000578 / 0.000577 | 1.00 / 1.00 | 4 |
| e90_k4 | 90%，4 條 | 1.57 | 0.928 | 0.027 / 0.027 | 0.0000702 / 0.0000703 | 1.00 / 1.00 | 5 |

模擬 = 同一份 ground truth、每次送包 R = 200 次 hash 抽樣。C1（低估）交換器與模擬皆為 0。

判讀：
- **交叉驗證 6/6 一致。** slack 比值全為 1.00，是因為 q99 由直方圖 bin（約 6% 寬）取上界，兩者落在同一個 bin，意思是「差距在約 6% 以內」，不是逐位相同；
  平均誤差差距 ≤ 0.5%。交換器上的 sketch、ground truth（tcpdump 擷取）與 Python 模型一致，沒有系統性偏離。
- **混流的 α 範圍（0.07–1.57）比 MAWI（0.79–1.02）寬得多**，slack 隨 α 單調下降，與 1a 一致：
  flat 0.447（1a 的 Zipf α=0 為 0.398，差一個 bin）、mice_zipf1 0.266（1a α=1.0 為 0.282）、e30_k1（α=0.69）0.299 落在 1a 的 α=0.5 與 1.0 之間。
- **α 相同時，混流比合成 Zipf 更寬鬆：** e90_k4（α = 1.57）slack 0.027，1a 的 Zipf α = 1.5 為 0.063。
  少數 Elephant 佔 90% 時，top-10 佔比（0.93）比同 α 的 Zipf（0.77）高，Mice 之間的碰撞更少。
  所以只用 α 查 slack 表（實驗 2 的做法）在這類流量上會偏保守，方向是安全的。
- **HH precision 在混流上接近 1**，因為真實 HH 只有 1–13 個且遠高於門檻；MAWI 在 ε = 0.01 時只有約 0.7–0.9，因為接近門檻的 key 較多。

限制：
- 只跑 ε = 0.01；其他 ε 可用 `just exp1-compare` 在同一份 ground truth 上離線重播，但那不是交換器實測。
- 混流由 iperf3 與 scapy 產生，不是真實 trace；Elephant 數只有 1–4 條。
- 每個情境只有 20 個 trial（模擬 200 × 10），q99 的解析度受直方圖 bin 限制。