# 實驗 1a：真實誤差 vs 流量偏斜度 α（純 Python）

對應 README「實驗設計」第 1 項的離線部分。問題：Theorem 1 的最壞情況寬度 w = ⌈e/ε⌉，在不同偏斜度的流量上實際有多寬鬆？
這是實驗 2（adaptive sizing）能省多少 SRAM 的上限依據。1b（Mininet + iPerf + BMv2）尚未實作。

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
- 偏斜度再往上（α ≥ 1.5）slack 才大幅下降，這部分只有合成資料支持，真實 trace 是否也如此尚未驗證。
- 偏斜度低（α ≤ 0.5）時 slack 約 0.4，這是 sketch 實際用到的上限；沒有可省的空間。
- Heavy Hitter（φ = 0.01，每窗約 9 到 10 個真實 HH）：ε = 0.1、0.05 時 precision = 0（誤差大到所有 key 都被判成 HH）；
  ε = 0.01 約 0.74 到 0.79；ε = 0.005 約 0.9 到 0.95。recall 恆為 1。
- 想把 HH precision 維持在高水準，在真實流量上需要 ε ≤ 0.005，而不是只看 slack 有多寬鬆。

## 限制

- 真實資料只有一個 trace（MAWI samplepoint-F，2024-01-15，前 200 萬個封包，約 2 分鐘的流量），沒有 CAIDA；窗與窗之間不獨立。
- MAWI 位址已匿名化，且是跨太平洋骨幹線的單一方向混合流量，不代表資料中心或一般校園網路。
- 相同 ε 下 d 固定為 4，沒有掃 d。
- α 的 Zipf 假設對真實 trace 未必成立；解讀時搭配 `top10_share`。
