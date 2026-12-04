# 實驗設計：在 Python 中重現 CM Sketch Theorem 1

目標：只用純 Python 模擬（`src/sketches/`），不做任何改進，從實驗數據驗證
Cormode & Muthukrishnan (2005) Theorem 1 的每一個主張，並觀察 bound 有多鬆或多緊。

## 1. 要驗證的主張

設 w = ⌈e/ε⌉、d = ⌈ln(1/δ)⌉，h_1..h_d 取自 pairwise-independent family，N = ‖a‖₁。
令 X_{i,j} = count[j, h_j(i)] − a_i 為第 j 列對 item i 的高估量。

| 編號 | 主張 | 來源 | 判定方式 |
|---|---|---|---|
| C1 | â_i ≥ a_i（確定性） | Theorem 1 | 所有 trial、所有 query 的違反次數 = 0 |
| C2 | E[X_{i,j}] ≤ ‖a_{−i}‖₁ / w ≤ (ε/e)·N | 證明中的期望值（pairwise ⇒ 碰撞機率 ≤ 1/w） | 比值 mean(X) / (‖a_{−i}‖₁/w) 的 95% CI 包含或低於 1 |
| C3 | Pr[X_{i,j} > εN] ≤ 1/e（單列） | Markov 不等式 | 單列失敗率的 95% CI 下界 ≤ 1/e |
| C4 | Pr[â_i − a_i > εN] ≤ e^{−d} ≤ δ | Theorem 1 主結論 | 整體失敗率的 95% CI 下界 ≤ δ |
| C5 | d 列彼此獨立：Pr[d 列都失敗] = Pr[單列失敗]^d | 證明中的獨立性 | 實測 d 列失敗率 vs 單列失敗率^d |

注意：機率是對 **hash function 的隨機選擇** 而言，資料流與 query item 固定。
所以實驗方式是固定資料流，重複抽 R 次 hash，計算每個 query 的失敗頻率。

## 2. 變因

| 變因 | 取值 |
|---|---|
| ε | 0.1, 0.05, 0.01, 0.005, 0.001（w = 28, 55, 272, 544, 2719） |
| d | 1..5，對應 δ = e^{−d}（0.368, 0.135, 0.050, 0.018, 0.0067），讓 C4 可直接與 e^{−d} 比較 |
| 資料分布 | Uniform、Zipf s ∈ {0.5, 1.0, 1.5, 2.0}、Adversarial（見下） |
| hash family | **pairwise（主實驗）**；crc32_salted、modulo 只作為「前提不成立」的對照組 |

固定參數：n = 10⁴ 個 distinct key（`random_keys`，10.0.0.0/8 內的隨機 IPv4），N = 10⁶，
R = 2000 次獨立 hash 抽樣（`--quick` 時 R = 200），master seed 固定，用 `SeedSequence.spawn` 分給每組設定。

### Adversarial 分布（讓 Markov bound 幾乎貼緊）

m = ⌈1/ε⌉ − 1 個 heavy item，每個權重 h；另有 1000 個權重 1 的 light item（L = 1000）。
取 h 使 h > εN（例如 ε = 0.01 時 h = 10⁴），則 light item 在某列失敗 ⇔ 至少和一個 heavy item 碰撞，

  Pr[單列失敗] ≈ m / w ≈ (1/ε)·(ε/e) = 1/e

也就是 C3 的 Markov bound 幾乎是等號，C4 的實測值應該接近 e^{−d}。
這組資料用來說明 bound 不是空的，Zipf 下失敗率遠低於 δ 則是因為 Markov 很鬆。

### Query 集合

- 資料流中的全部 n 個 item
- 另外 1000 個不在資料流中的 key（a_i = 0；之後做 heavy-hitter 誤報時會用到）

## 3. 計算方式（重複利用 row）

各列 hash 互相獨立且同分布，所以每組 (分布, ε, family) 只需要一次抽 5R 列：

1. 每列：抽 h、`bincount` 算出該列 count、對所有 query 算 X_{i,j}，存成矩陣 X[5R, Q]（per-row 統計直接得到 C2、C3）
2. 第 r 個深度 d 的 sketch 用第 5r..5r+d−1 列，估計值為 â − a = min 這 d 列的 X。R 個 sketch 用到的列互不重疊，彼此獨立。

資料流直接用 (key, count) 彙總後 update；`test_streaming_equals_aggregated_update` 已證明這和逐封包 update 結果相同。

成本：每組設定 5R 次「hash n 個 key + bincount」，全部 3 family × 6 分布 × 5 ε，約數分鐘。

## 4. 輸出

`results/csv/theorem1.csv`，每列為一組 (family, dist, ε, d)：

```
family, dist, eps, w, d, delta=e^-d, R, Q, N,
c1_violations,
c2_mean_ratio, c2_ci_lo, c2_ci_hi,           # mean(X_ij) / (‖a_-i‖₁/w)
c3_row_fail, c3_ci_lo, c3_ci_hi,             # 單列失敗率
c4_fail, c4_ci_lo, c4_ci_hi, c4_worst_item,  # 整體失敗率（pooled）、最差單一 item
c5_pred,                                     # c3_row_fail ** d
err_q50, err_q90, err_q99, err_max           # (â−a)/N 的分位數
```

CI 的計算單位都是彼此獨立的樣本（同一個 trial 裡的 query 共用 hash，不獨立）：

- C2、C3：以「列」為單位（5R 列互相獨立），取每列的平均值，再用常態近似算 95% CI
- C4：以「trial」為單位，取每個 trial 的失敗比例，再用常態近似；全部 trial 都沒失敗時，上界改用 Wilson(0, R)
- `c4_worst_item`：單一 item 在 R 次 trial 中的失敗頻率，用 Wilson 上界
- 誤差分位數由 (â−a)/(εN) 的直方圖取（log 等距 240 bin，取 bin 上界，約 6% 解析度）

`pass_*` 欄位用 **Bonferroni 校正**後的 z 判定（每個 family 30 組設定 × 5 個 d，整體 α = 0.05，z ≈ 3.8）。
原因：pairwise 下 C2 理論上取等號（E[X] = ‖a_{−i}‖₁/w），對 30 組設定各做一次 95% 檢定，必然有 1～2 組的下界略高於 1。

`results/figures/`：

| 圖 | 內容 | 對應主張 |
|---|---|---|
| F1 | 失敗率 vs d（log y），每條線一種分布，疊上 e^{−d}；依 ε 分面 | C4、C5 |
| F2 | mean(X)/(‖a_{−i}‖₁/w) 長條圖，水平線 = 1 | C2 |
| F3 | (â−a)/(εN) 的 CDF，垂直線 = 1，依分布分色 | C4 的分布形狀 |
| F4 | 觀察到的 (1−δ) 分位誤差 /N vs ε（log-log），疊上 y = ε | 誤差與 1/w 的線性關係 |
| F5 | 三種 hash family 的失敗率對照 | 前提（pairwise）的重要性 |
| F6 | 實測 d 列失敗率 vs 單列失敗率^d | C5 |

## 5. 程式結構

```
src/metrics/__init__.py
src/metrics/theorem1.py     # per-row X 矩陣、由 row 組 sketch、Wilson CI、彙總成一列
experiments/theorem1.py     # CLI：--quick、--seed、--out；跑全部設定並寫 CSV
visualization/theorem1.py   # 讀 CSV 畫 F1–F5
tests/test_metrics.py       # Wilson CI、row 重組與直接建 CountMinSketch 結果一致
```

執行：`just exp-theorem1`（完整版約 1 分鐘，16 核）、`just plot-theorem1`。

## 6. 預期結果

- pairwise：C1–C4 全部成立；Zipf 的失敗率遠低於 δ（s 越大越低），Adversarial 貼近 e^{−d}；C5 預測值與實測吻合。
- crc32_salted：w 不是 2 的次方，碰撞機率固定而非 1/w，C5 可能偏離；改用 2 的次方 w 時 d 列退化成 1 列（已在單元測試記錄）。
- modulo：key 為隨機 IP 時表現可能正常，但沒有隨機性，對同一組 key 不是 0 就是 1，失敗率沒有機率意義。

## 7. 實測結果（R = 2000，seed 20051）

**pairwise：C1–C5 全部成立。**

- C1：0 次低估。
- C2：30 組設定的比值都在 1.000 ± 0.003，與理論的等號一致（F2）。
- C3：單列失敗率最高的是 Adversarial，約 0.28–0.31，貼近 1/e = 0.368；Zipf s ≥ 1 約 0.02–0.08，s = 0.5 幾乎為 0；Uniform 為 0。
- C4：Adversarial 的失敗率約 0.31^d，在所有 d 都落在 e^{−d} 之下且很接近（ε = 0.01、d = 5 時為 2.6e-3，δ = 6.7e-3）。
  Zipf 比 δ 小好幾個數量級，Uniform 在 ε ≥ 0.005 時完全沒失敗（F1）。
- C5：實測值落在 y = x 上，d 列確實獨立（F6）。
- 誤差與 ε 成正比：Uniform 的 95% 分位誤差約 0.4·εN（F4）；分布越偏斜誤差越小，這正是之後 adaptive sizing 要利用的空間。

**對照組：**

- salted CRC32（w = 272 不是 2 的次方）：單列行為正常（C2、C3 與 pairwise 相近），C4 也還在 bound 內，
  但 **C5 不成立**：多列失敗率比「單列^d」高，偏離最多達數個數量級（F6），Zipf s=2.0、d=5 時失敗率 3e-5，pairwise 為 0（F5）。
  原因是 CRC 的線性：同一對 key 是否碰撞和 seed 的關聯很強，d 列不獨立。
- x mod w：沒有隨機性，d 列完全相同，失敗率不隨 d 下降，**C4 違反 57 / 150 組**（Adversarial 在 d ≥ 2 全部違反）（F5）；
  C2 也偏離 1，Zipf s=2.0、ε = 0.001 時達 1.69（F2）。
