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

## 初步結果（僅合成 Zipf，R = 20、N = 10⁵、n = 10⁴，尚無真實 trace）

- C1 無違反；α 估計與真值相符（0.05、0.48、1.00、1.50、2.04）。
- slack_q99 隨 α 上升而下降：ε = 0.01 時，α ≈ 0 約 0.40、α = 1 約 0.28、α = 1.5 約 0.06、α = 2 約 0.008。
  也就是高偏斜流量下，同樣的 ε 只需要小很多的 w。
- 低偏斜（α ≤ 0.5）在 ε ≤ 0.01 時沒有任何 HH（a ≥ 0.01N），precision / recall 無定義（nan）；在 ε = 0.1 時所有 key 都被判成 HH，precision = 0。
- recall 恆為 1，因為 sketch 不低估（C1）；HH 的品質只由 precision 決定。

## 限制

- R = 20 的結果只是 smoke test；正式結果用預設 R = 200 以上。
- 目前沒有真實 trace 的結果，上面的趨勢只在合成資料上觀察到。
- 相同 ε 下 d 固定為 4，沒有掃 d。
- α 的 Zipf 假設對真實 trace 未必成立；解讀時搭配 `top10_share`。
