# Count-Min Sketch 在 P4 交換器上的重現，以及依流量偏斜度動態配置 sketch 寬度

> 草稿。由 `docs/` 下各份設計文件與 `results/` 的結果整理而成。標 **【待補】** 的地方還沒有資料，或需要組員確認。

## 摘要

我們重現 Cormode & Muthukrishnan (2005) Count-Min Sketch (CMS) 的 Theorem 1：先用純 Python 模擬，再用 P4 在 BMv2 軟體交換器上實作，讓封包真的經過資料平面的 sketch。
pairwise hash 下，五個主張（不低估、單列期望、單列失敗率、整體失敗率 ≤ e^−d、列間獨立）在兩個環境都沒有發現違反。
salted CRC32 雖然整體失敗率仍在 bound 內，但列間不獨立，失敗率最高是獨立預測的 24 倍。這是論文的前提（pairwise independence）不成立造成的。

改進的部分，我們發現實際誤差（99% 分位）只用到 Theorem 1 bound 的不到 1% 到約 45%，而且流量越偏斜越寬鬆。
因此我們讓 controller 定期估計偏斜度 α，依此調整 sketch 寬度 w。
在 Mininet/BMv2 的閉環實驗中，有效寬度平均省下 44% 到 47%，20 個 epoch 中有 1 個超出 εN。
代價是 heavy hitter (HH) precision 下降：ε = 0.01 時從 0.97 降到 0.77。
超標都發生在「高偏斜轉低偏斜」的交界。原因是 control plane 只能在 epoch 邊界改 w，反應一定晚一個 epoch。

---

## 1. 背景與問題

CMS 用 d 列、每列 w 個計數器記錄資料流，查詢時取 d 列的最小值。Theorem 1 保證：

- 取 w = ⌈e/ε⌉、d = ⌈ln(1/δ)⌉，hash 來自 pairwise-independent family，
- 則估計值 â_i ≥ a_i，且 Pr[â_i − a_i > ε‖a‖₁] ≤ δ。

這是**最壞情況**的保證，和流量分布無關。SDN controller 若一律用這個公式配置交換器的 register，在高度偏斜的真實流量上可能浪費 SRAM。

我們的問題有兩個：

1. **重現**：在交換器的資料平面上，Theorem 1 的各項主張是否成立？hash 的前提不成立時會怎樣？
2. **改進**：bound 在不同偏斜度下有多寬鬆？controller 依偏斜度調整 w，能省多少記憶體？代價是什麼？

原論文是理論文章，**沒有實驗圖**。所以我們重現的是 Theorem 1 的結論（拆成 C1–C5 五個可量測的主張），不是某一張圖。

## 2. 環境與實作

| 項目 | 內容 |
|---|---|
| 機器 | MSI Raider 16 Max HX，原生 Ubuntu 26.04，Docker 回報 24 個 CPU |
| 容器 | Ubuntu 24.04、Mininet 2.3.0、p4c 1.2.5、BMv2 1.15.8（simple_switch）、Python 3.12、iperf3 |
| 拓樸 | 1 台 BMv2 switch s1 與 4 台 host：h1 送 Elephant 到 h3，h2 送 Mice 到 h4 |
| 資料平面 | `p4/cms.p4`：key 為 IPv4 srcAddr，最多 8 列、每列最多 8192 個計數器；w、d、hash 參數都是 register，執行期可改，不必重新編譯 |
| 控制平面 | 純 Python（`src/sdn/bmv2.py`、`src/sdn/controller.py`），經 thrift 讀寫 register |
| 真實資料 | MAWI samplepoint-F，2024-01-15 的前 200 萬個封包 |

**和原始規劃的差異**：README 原本規劃用 Ryu（OpenFlow）當 controller。但 OpenFlow 管不到 P4 的 register，所以改成以 thrift 控制 BMv2 的純 Python controller。

**正確性檢查**：交換器上的每一次送包都檢查三件事，任一項不通過就作廢重送。

1. `total` register 等於送出（或 tcpdump 擷取到）的封包數，也就是沒有掉包。
2. register 內容與 Python golden model 逐位元相同。
3. （1b、2b）tcpdump 擷取沒有遺失。

所以掉包只會拉長實驗時間，不會污染統計。另外，同參數下的 P4 版與 Python 版 CSV 逐位元組相同（R = 4 的配對測試）。

## 3. 重現：Theorem 1

### 3.1 要驗證的主張

令 X_{i,j} = count[j, h_j(i)] − a_i 為第 j 列對 item i 的高估量，N = ‖a‖₁。

| 編號 | 主張 | 判定 |
|---|---|---|
| C1 | â_i ≥ a_i | 低估次數 = 0 |
| C2 | E[X_{i,j}] ≤ ‖a_{−i}‖₁ / w | 比值的 CI 包含或低於 1 |
| C3 | Pr[X_{i,j} > εN] ≤ 1/e | 單列失敗率 |
| C4 | Pr[â_i − a_i > εN] ≤ e^−d | 整體失敗率 |
| C5 | d 列獨立：d 列失敗率 = 單列失敗率^d | 實測對預測 |

機率是對 **hash 的隨機選擇** 而言，所以固定資料流，重抽 R 次 hash。
每組設定的 R 是 1000 或 2000 次獨立重複，以 95% CI 呈現；多組設定同時檢定時用 Bonferroni 校正。

資料分布包括 Uniform、Zipf（s = 0.5 到 2.0），以及刻意構造的 **Adversarial**：
m = ⌈1/ε⌉ − 1 個重項目加上輕項目，讓單列失敗率接近 1/e。這組用來確認 bound 是貼近的，不是空的。

### 3.2 純 Python（R = 2000，N = 10⁶，ε 五種，d = 1..5）

- **pairwise：C1–C5 全部成立。**
  - C2：比值在 1.000 ± 0.003，和理論的等號一致。
  - Adversarial 的單列失敗率約 0.28–0.31，接近 1/e。整體失敗率約 0.31^d，在所有 d 都略低於 e^−d。
  - Zipf 的失敗率比 δ 小好幾個數量級。
- **對照組**：
  - salted CRC32：C4 仍在 bound 內，但 C5 不成立，多列失敗率比單列^d 高。
    C2 在 30 組設定中有 6 組的 CI 下界高於 1（Bonferroni 校正後），最大是 zipf2.0、ε = 0.005 的 1.031，與 BMv2 上 zipf2.0 的 1.007 同方向。
  - x mod w：沒有隨機性，d 列完全相同，C4 在 57/150 組設定違反。

<img src="../results/figures/theorem1_F1_failure_vs_d_eps0.01.png" alt="F1 failure vs d (ε = 0.01)" width="340">

（其餘 ε 的版本見 `results/figures/theorem1_F1_failure_vs_d.png`。）
![F3 error CDF](../results/figures/theorem1_F3_error_cdf.png)

### 3.3 BMv2 交換器（ε = 0.01，w = 272，d ≤ 4）

三次執行：A 是 adversarial，N = 3980，R = 1000；B 是 adversarial，N ≈ 20000，R = 2000；C 是 uniform、Zipf 1.0、Zipf 2.0，N ≈ 20000，R = 2000。
送包速率全程 8000 pps，**0 次重試**。

d = 4（δ = 0.0183）的結果：

| 分布 | hash | C2 比值 | C3 單列 | C4 整體 | C5 預測 p^d | C4／預測 |
|---|---|---|---|---|---|---|
| adversarial | pairwise | 1.000 | 0.305 | 0.00866 | 0.00869 | 1.00 |
| adversarial | crc32 | 1.000 | 0.305 | 0.0140 | 0.00867 | 1.62 |
| zipf1.0 | pairwise | 0.999 | 0.054 | 8.3e-6 | 8.6e-6 | 0.96 |
| zipf1.0 | crc32 | 0.989 | 0.053 | 1.9e-4 | 8.0e-6 | **23.9** |
| zipf2.0 | pairwise | 1.000 | 0.026 | 5.0e-7 | 4.5e-7 | 1.11 |
| zipf2.0 | crc32 | **1.007** | 0.027 | 4.2e-6 | 5.2e-7 | **7.95** |

所有設定的 C1 都是 0 次低估。

![F6 independence](../results/figures_p4_all/theorem1_F6_independence.png)

**趨勢與 Python 版一致**：

- pairwise 在 C1–C5 都沒有發現違反。
- crc32 的整體失敗率在 bound 內，但列間正相關：Zipf 上最明顯，adversarial 上有個別項目失敗率達 bound 的 3 到 4 倍；zipf2.0 的 C2 也略為違反。
- N 從 3980 提高到 19900，adversarial 的數字幾乎不變，符合「失敗主要由輕項目與不存在的鍵決定」的推論。

### 3.4 規模換算

| 參數 | Python 版 | BMv2 版 | 換算與理由 |
|---|---|---|---|
| distinct key n | 10⁴ | 2000 | 降低送包時間 |
| 總封包數 N | 10⁶ | 3980 至約 20000 | 誤差以 N 正規化（εN），比例不變；A 對 B 證實 N 的影響很小 |
| ε / w | 0.1 到 0.001 / 28 到 2719 | 0.01 / 272 | 只跑一組，以 Python 版為主 |
| d | 1 到 5 | 1 到 4（一次送包用滿 8 列，可得 2 個 trial） | |
| R | 2000 | 1000 或 2000 | |
| 封包大小、速率 | 無 | 100 bytes、8000 pps | BMv2 吞吐量實測：12000 pps 仍 3/3 不掉包，不限速時 3/3 掉包 |
| 鏈路頻寬、BDP、buffer | 無 | 不適用 | 見下 |

**為什麼 BDP 與 buffer 和結論無關**：

- sketch 的誤差只取決於「哪些封包進了 sketch」（N、key 分布）以及 w、d、hash，和封包到達的時間、速率、佇列都無關。
- 唯一的耦合是掉包：掉包會改變進入 sketch 的資料流。
- 我們用 `total` register 等於送出數、register 等於 golden model 這兩項檢查排除了這點。
- 因此縮小速率只會拉長實驗時間，不改變被量測的量。

**CPU 是否成為瓶頸**：在主機上以 `pidstat -u -h -C <行程名稱> 1` 每秒記錄一次（原始紀錄在 `results/cpu/`）。
%CPU 以單一核心為 100%；平均只計入該行程有使用 CPU 的秒數，所以送包之間的閒置時間不會拉低平均。

| 情境 | 封包 | 速率 | simple_switch 平均 / 最大 | 送包端 python3 平均 | iperf3 平均 / 最大 | 結果 |
|---|---|---|---|---|---|---|
| smoke（每個速率 4 × 40000 個封包） | 100 bytes | 3000 pps | 35% / 43% | 7% | — | 不掉包 |
| | | 8000 pps | 66% / 90% | 15% | — | 不掉包 |
| | | 12000 pps | 78% / 105% | 21% | — | 不掉包 |
| 1b 的 3 個 seed（`exp1-mn-seeds`） | Mice 100 bytes、Elephant 1000 bytes | 3000 pps | 38% / 56% | 9% | 62% / 102% | 全部完成 |
| 2b 的 3 個 seed × 2 種取樣率（`exp2-mn-seeds`） | 同上 | 3000 pps | 39% / 57% | 9% | 60% / 102% | 全部完成 |

tcpdump 約 1%、`simple_switch_CLI` 約 2%。python3 包含送包端、controller 與實驗主程式；它的瞬間最大值（200% 到 440%，多執行緒）只出現在少數幾秒，平均只有 7% 到 21%。
推測是建封包或離線重播的計算，沒有逐一對照時間點確認。

- **BMv2 的 CPU 隨速率上升**：3000 pps 約 1/3 個核心，8000 pps 約 2/3 個核心，12000 pps 時瞬間達到一個核心（105%）。
  所以 12000 pps 附近就是這台機器上 BMv2 的上限，不限速時掉包是因為超過了這個上限。實驗用的 8000 pps 還有約 1/3 的餘裕。
- **1b、2b 的 3000 pps 下 BMv2 最多用到 57%**，不是瓶頸。
- **iperf3 最高用滿一個核心**，但 UDP 模式的 iperf3 以忙碌迴圈控制送包節奏，這個 CPU 使用率反映的是節奏控制，不是它跟不上；
  所有送包都通過了守門檢查（擷取的封包數 == `total`、register == golden model），所以沒有影響結果。
- 機器有 24 個核心，以上行程加起來不到 3 個核心，沒有互相搶 CPU。

### 3.5 和原文不同之處的來源

| 現象 | 來源 | 說明 |
|---|---|---|
| crc32 的 C5 不成立、個別項目超標、C2 略為違反 | **論文本身的條件** | Theorem 1 要求 pairwise independent hash。CRC 是 GF(2) 上的仿射函數，一對 key 是否碰撞幾乎和 seed 無關。w 為 2 的次方時，d 列甚至退化成 1 列（有單元測試記錄） |
| x mod w 違反 C4 | **論文本身的條件** | 沒有隨機性，d 列相同 |
| BMv2 只跑 ε = 0.01、N 縮小 | **環境限制** | BMv2 為單一軟體行程，每次送包約 1.2 到 3.2 秒；完整掃描需要數十小時 |
| 不限速時掉包 | **環境限制** | BMv2 輸入端緩衝不足；以限速、不補送的節奏、守門檢查處理 |
| 2b 初次執行違反率 0.8 到 0.9 | **實作錯誤**（已修正） | 8 列用同一個 seed 建 RNG，d 列實際上等於 1 列。golden model 用同樣的錯誤 hash，所以逐位元比對沒有抓到。修正後重跑，結果與離線模擬一致 |

## 4. 改進：依偏斜度動態調整 sketch 寬度

### 4.1 假設、變因、對照組

- **假設**：流量越偏斜（Zipf 指數 α 越大），相同 w 下的實際誤差越小。所以在相同 ε 下，可以用比 ⌈e/ε⌉ 更小的 w。
- **指標**：
  - SRAM 節省 = 1 − 平均 w / w_static。
  - 違反率：99% 分位誤差 > εN 的 epoch 比例。
  - HH precision 與 recall（φ = 0.01）。
- **對照組**：
  - `static`：w = ⌈e/ε⌉。
  - `oracle_fixed`：事後挑整段序列的單一最小 w。
  - `oracle_epoch`：事後逐 epoch 挑最小 w，作為節省的上限。
  - `adaptive_oracle` / `adaptive_lag`：用真 α，分別隔離「估計誤差」與「反應延遲」。
- **變因**（2c）：safety 係數、α 取樣率、hold（縮小前需連續同意的 epoch 數）、α margin、epoch 長度。

策略（`src/adaptive/policy.py`）的步驟：

1. 由實驗 1 的資料建 slack 表（α → 99% 分位誤差 / εN），每個 α 區間取最大值。
2. 設 w = ⌈w_static × slack × safety⌉。
3. 放大立刻生效；縮小需要連續 hold 個 epoch 同意。

### 4.2 實驗 1：bound 有多寬鬆

**1a，純 Python，R = 200，d = 4，每窗 10⁵ 個封包。** 表中為 slack_q99 = 99% 分位誤差 / εN：

| ε | MAWI（18 窗，α 0.79 到 1.02） | Zipf α=0 | 0.5 | 1.0 | 1.5 | 2.0 |
|---|---|---|---|---|---|---|
| 0.01 | 0.27–0.34 | 0.40 | 0.40 | 0.28 | 0.063 | 0.008 |
| 0.005 | 0.22–0.30 | 0.42 | 0.42 | 0.25 | 0.045 | 0.004 |

表中是 seed 20051 的值。另外以 seed 20052、20053 重跑（Zipf 的計數、key 與 hash 都換；MAWI 只換 hash），3 個 seed 的 95% CI 半寬：

- Zipf：α = 2.0 時 ε = 0.1 為 0.069 ± 0.006、ε = 0.05 為 0.038 ± 0.003，其餘 Zipf 的 slack 在 3 個 seed 間沒有差異。
- MAWI：每一窗的 CI 半寬 ≤ 0.028。
- 注意：slack_q99 由約 6% 寬的直方圖 bin 取上界，CI = 0 代表 3 個 seed 落在同一個 bin，不是完全沒有變異。

**1b，Mininet + iperf3 + BMv2。**

- 6 種 Elephant/Mice 混流，α 由 0.07 到 1.57。
- 每個情境送包 10 次，每次 2 個 trial；seed 20051 的 60 次送包都是 0 次重試。
- 重複 3 次（seed 20051–20053，流量規劃與 hash 都換），數值為平均 ± 95% CI 半寬（n = 3）：

| 情境 | α | slack_q99 | HH precision（φ = 0.01） | 真實 HH 數 |
|---|---|---|---|---|
| flat | 0.070 ± 0.003 | 0.447 ± 0 | —（沒有 HH） | 0 |
| e30_k1 | 0.691 ± 0.005 | 0.299 ± 0 | 0.93 ± 0.27 | 1 |
| e50_k2 | 0.830 ± 0.023 | 0.216 ± 0.018 | 1.00 ± 0 | 2 |
| mice_zipf1 | 0.994 ± 0.014 | 0.266 ± 0 | 0.91 ± 0.25 | 12 ± 2.5 |
| e70_k4 | 1.131 ± 0.039 | 0.133 ± 0 | 1.00 ± 0 | 4 |
| e90_k4 | 1.572 ± 0.036 | 0.028 ± 0.007 | 1.00 ± 0 | 5 |

- slack 隨 α 單調下降：0.447 降到 0.028，3 個 seed 之間幾乎沒有差異（CI = 0 表示落在同一個直方圖 bin）。
- HH precision 的 CI 很寬：真實 HH 只有 1 到 12 個，多一個誤判就差很多（例如只有 1 個 HH 時，誤判 1 個就是 0.5）。
- 所有 seed 的 C1（低估）都是 0。

**1c，交叉驗證。** 1b 的 ground truth 在離線模擬重播 200 次，6/6 一致，平均誤差差距 ≤ 0.5%。

![exp1 F1](../results/figures_exp1/exp1_F1_slack_vs_alpha.png)

觀察：

- 真實 MAWI 流量的 slack 是 0.22 到 0.38，表示約六成以上的寬度沒有用到。
- 同 α 下，混流比合成 Zipf 更寬鬆：α = 1.57 時 0.027，對照 Zipf α = 1.5 的 0.063。因此只用 α 查表，在混流上是偏保守的。
- 「誤差 ≤ εN」與「HH 準確」是兩件事。在 MAWI 上，ε = 0.01 時 HH precision 只有 0.74 到 0.79；要到 ε = 0.005，precision 才達到 0.9 以上。

### 4.3 實驗 2：閉環結果

**2a，離線閉環。** 30 個 epoch、R = 50、safety 1.5、hold 2、取樣率 0.01。
重複 5 次（seed 20051–20055，流量序列、controller 取樣與 hash 都換），數值為平均 ± 95% CI 半寬（t 分布，n = 5）：

| 序列 | ε | static：HH prec | adaptive：節省 | adaptive：違反率 | adaptive：HH prec | 上限 oracle_epoch：節省 |
|---|---|---|---|---|---|---|
| mixed | 0.01 | 0.95 ± 0.02 | 0.45 ± 0.01 | 0.03 ± 0.00 | 0.78 ± 0.03 | 0.68 ± 0.00 |
| mixed | 0.005 | 0.99 ± 0.00 | 0.45 ± 0.01 | 0.03 ± 0.00 | 0.92 ± 0.01 | 0.70 ± 0.00 |
| zipf | 0.01 | 0.95 ± 0.02 | 0.53 ± 0.02 | 0.10 ± 0.05 | 0.41 ± 0.05 | 0.70 ± 0.00 |
| zipf | 0.005 | 0.98 ± 0.00 | 0.55 ± 0.02 | 0.10 ± 0.05 | 0.76 ± 0.08 | 0.73 ± 0.00 |

static 的節省與違反率都是 0。單一 seed（20051）的結果都落在 CI 內。

![exp2 F1](../results/figures_exp2/exp2_F1_saving_vs_violation.png)

**2b，Mininet + BMv2 閉環。**

- 序列：flat → e50_k2 → e90_k4 → mice_zipf1 → e30_k1，每個階段 4 個 epoch。
- 每個 epoch 只送一次包（交換器一次只能用一種 w），同一份 ground truth 再離線重播 adaptive 與 static 兩種 w。

- 重複 3 次（seed 20051–20053，流量序列、controller 取樣與 hash 都換），數值為平均 ± 95% CI 半寬（n = 3）。

| 取樣率 | ε | adaptive 節省 | 違反率 | HH precision：static | HH precision：adaptive（離線重播） | HH precision：adaptive（交換器實測） |
|---|---|---|---|---|---|---|
| 0.01 | 0.01 | 0.43 ± 0.01 | 0.05 ± 0 | 0.95 ± 0.04 | 0.77 ± 0.01 | 0.77 ± 0.05 |
| 0.01 | 0.005 | 0.44 ± 0.03 | 0.05 ± 0 | 0.99 ± 0.01 | 0.90 ± 0.03 | 0.90 ± 0.03 |
| 0.1 | 0.01 | 0.45 ± 0.01 | 0.05 ± 0 | 0.95 ± 0.04 | 0.77 ± 0.00 | 0.77 ± 0.04 |
| 0.1 | 0.005 | 0.48 ± 0.01 | 0.05 ± 0 | 0.99 ± 0.01 | 0.89 ± 0.04 | 0.90 ± 0.03 |

- static 的節省與違反率都是 0；adaptive 的節省與違反率在離線重播與交換器實測完全相同（w 由 controller 決定，與用哪種方式量誤差無關）。
- **3 個 seed 都恰好有 1 個違反的 epoch**，而且都在高偏斜轉低偏斜的交界（交界 epoch 的違反率 0.125 = 1/8，穩定期 0）。
- 該 epoch 的 slack_q99：交換器 3.04 ± 0.25（ε = 0.01）、4.83 ± 0.78（ε = 0.005），離線重播 2.99、4.73。
- α̂ 的平均絕對誤差：取樣率 0.01 為 0.30 ± 0.04，0.1 為 0.19 ± 0.01。估得更準，節省多 0.02 到 0.04，違反率不變。
- 只跑 seed 20051 時的結果（節省 0.44 到 0.47、HH precision 0.76 到 0.77 / 0.91）都落在 CI 內。

![exp2 F2](../results/figures_exp2/exp2_F2_timeseries.png)

**2c，敏感度。** 一次改一個因素，R = 30，重複 3 次（seed 20051–20053），數值為平均 ± 95% CI 半寬：

- safety 從 1 到 4：節省從 0.61–0.68 降到 0.12–0.22，HH precision（zipf，ε = 0.01）從 0.25 ± 0.06 升到 0.87 ± 0.01；
  zipf 的違反率從 0.16 ± 0.05（ε = 0.01）降到 0.03。
- 取樣率 ≥ 0.1 時結果相同；0.001 時取樣太少，α̂ 常為 nan，策略退回 static（節省降到 0.26–0.46）。
- hold 與 α margin 都是「保守程度」的旋鈕：越大，違反越少，節省也越少。

![exp2 F3](../results/figures_exp2/exp2_F3_hh_precision_vs_saving.png)

### 4.4 結果判讀

- **假設成立，但節省有代價。** 約省一半有效寬度，違反率 3% 到 10%。HH precision 的下降比違反率明顯。
  原因是策略以「誤差 ≤ εN」為目標，w 縮到剛好達標時誤差貼近 εN，接近門檻 φN 的 key 就被誤判。
  例如 oracle_epoch 完全不違反，HH precision 卻掉到 0.26。
- **違反集中在高偏斜轉低偏斜的交界。** 例如 2b 的第 13 個 epoch（e90_k4 → mice_zipf1）：w 仍是為高偏斜選的 32，slack_q99 為 3.16；下一個 epoch 就放大到 144。
- **adaptive_oracle（用真 α、不延遲）反而違反最多**（zipf 0.33）。原因是 α ≥ 1.5 時查表得到 slack 約 0.01，w 被縮到下限 16。此時重 key 互撞，誤差不再和 1/w 成正比，slack 表的外推失效。
  所以問題出在「縮小 w 後沒有理論保證」，不是 α̂ 估得不準。
- **α̂ 的偏差大多不影響決策。** 取樣率 0.01 時 α̂ 在中等偏斜偏低（0.51，真值 0.83），但查表後的 w 序列只在一個階段不同，所以兩種取樣率的節省幾乎相同。
- **交換器實測與離線重播一致**（節省相同、違反的 epoch 相同、HH precision 差 ≤ 0.01），表示模擬可以代表交換器上的行為。

**重複次數**：

- seed 規格統一定義在 `src/seeds.py`：每個需要重複的實驗至少用 20051–20053，2a 另加 20054、20055；
  每份結果都記錄了 seed（CSV 欄位與 `run_<實驗>.json`），彙整前會檢查 seed 是否齊全、不重複、參數一致。
- 2a 重複 5 次、2c 重複 3 次、1a 重複 3 次，誤差棒畫在 exp1 F1、F2 與 exp2 F1、F3、F4（`experiments/aggregate_seeds.py`）。
  每次重複都同時換流量、controller 取樣與 hash；CI 以 seed 為獨立樣本，所以 2a 的 CI 用 t 分布，n = 5。
- 1b 重複 3 次（seed 20051–20053），每次每個情境送包 10 次（20 個 trial）；1c 以 seed 20051 的 ground truth 與 200 次離線重播交叉比對。
- 2b 重複 3 次（seed 20051–20053），每組（取樣率 × ε）各 20 個 epoch。
  seed 20051 是從原本那次執行的 `raw/` 續跑補上 seed 紀錄，沒有重新送包；20052、20053 是新的交換器執行。
  1b、2b 的 CI 都以 seed 為獨立樣本（t 分布，n = 3）。
- 1a 的真實資料只有一個 MAWI trace，換 seed 只能換 hash，無法重複流量本身。

## 5. 從課程角度解釋：封包在哪裡被處理

| 位置 | 做什麼 | 時間尺度 | 對結果的影響 |
|---|---|---|---|
| Data plane（s1 ingress pipeline） | 每個 IPv4 封包算 d 個 hash，各列 register 加 1；依 dstAddr 轉送 | 每個封包 | 誤差的來源全在這裡（碰撞）。hash 的品質決定 C5（crc32 的結果）。w 受 register 陣列大小（W_MAX = 8192）限制 |
| Control plane（Python controller，thrift） | 每個 epoch：reset、寫入 w 與 hash 參數、讀回 register、估 α̂、決定下一個 w | 每個 epoch（約 10 秒） | 只能在 epoch 邊界改 w（改 w 會讓既有計數的 index 失效），所以**反應一定晚一個 epoch**。這直接造成 4.4 節的交界違反 |
| 管理面（實驗腳本、tcpdump） | ground truth、守門檢查 | 離線 | 不屬於部署架構，只用於驗證 |

幾點觀察：

1. **SRAM 節省是邏輯上的。** P4 的 register 陣列大小在編譯時固定，執行期只能改「使用多少格」，不能把 SRAM 還給其他功能。
   真正的節省需要硬體支援執行期的記憶體分割，或在多個 sketch 或多個租戶之間共用同一塊陣列，由 control plane 分配。
2. **α̂ 的來源和真實部署不同。** 2b 的 controller 是從 tcpdump 的 ground truth 取樣來估 α̂，不是從交換器取樣。
   真實部署需要 data plane 把取樣的封包送上 control plane（例如 clone 到 CPU port，或用 digest），這會佔用控制通道頻寬。
   取樣率 0.01 就足夠（2c），每個 epoch 約 300 個封包，對控制通道的負擔很小，但我們**沒有實作這條路徑**。
   另一種做法是直接從 sketch 的 register 估偏斜度，完全不需要額外的取樣通道。這是下一步。
3. **為什麼放在 data plane。** sketch 的更新是每個封包都要做的、固定時間的運算，適合在線速的 pipeline 完成。
   偏斜度估計、查表、遲滯判斷需要歷史狀態與浮點運算，放在 control plane。
   這個分工的代價就是上面的一個 epoch 延遲：control loop 越短，延遲越小，但 reset 越頻繁，每個 epoch 的 N 越小。

## 6. 結論與下一步

學到的事：

1. Theorem 1 在 P4 資料平面上可以重現。但「整體失敗率在 bound 內」不足以說明前提成立，要看列間獨立性（C5）與個別項目才看得出 hash 的問題。crc32 就是例子：C4 通過，C5 失敗。
2. 最壞情況的 bound 對真實流量很寬鬆（只用到 22% 到 38%），偏斜越大越寬鬆，確實有動態縮小的空間。
3. 動態縮小的主要代價是 HH 準確率，而不是 ε 的違反率。違反主要來自 control plane 的反應延遲，以及 slack 表在極端偏斜下的外推失效。

不能宣稱的事：

- 縮小 w 後**沒有** Theorem 1 的保證，只有經驗規則。
- 節省的是有效寬度，不是實體 SRAM。
- 真實流量只有一個 MAWI trace（約 2 分鐘），α 只落在 0.8 到 1.0，沒有時變性。adaptive 的時變序列是合成或產生的流量。
- slack 表與 zipf 序列來自同一個生成器，有訓練與測試重疊；mixed 序列較接近樣本外。
- crc32 相關性的成因是推測，沒有逐項目驗證。

下一步：

1. 以 HH 準確率為目標設計策略，例如依 φN 附近的 key 數量決定 w，而不只看 ε。
2. 從 sketch 本身估 α（或用 data plane 取樣），補上 control plane 的取樣路徑，並量測控制通道負擔。
3. 在 slack 表上限制最小 w，或以 heavy key 數量修正外推，處理極端偏斜。
4. 加入更多真實 trace（CAIDA、不同時段的 MAWI），驗證時變流量下的表現。

## 7. 分工

| 組員 | 負責 |
|---|---|
| SimbaFs | CMS 參考實作、P4 資料平面、Docker 環境、Theorem 1 Python 重現 |
| ezrealux | 題目規劃、拓樸與實驗設計、Theorem 1 P4 重現、實驗 1/2 程式碼 |
| sheldon-hung | 在實驗機器上執行 P4 Theorem 1、1b、2b；設定實驗環境參數；修正 Dockerfile 環境建置錯誤、 2b 的 hash 錯誤 |

## 8. 重跑方式

環境與指令見 README 與 `docs/dev-env.md`。每張圖對應的指令：

| 圖 | 指令 |
|---|---|
| `results/figures/theorem1_*.png` | `just exp-theorem1`、`just plot-theorem1` |
| `results/figures_p4_*/` | `docs/theorem-p4-design.md` §2.3 |
| `results/figures_exp1/` | `docs/exp1-design.md`（1a、1b、1c） |
| `results/figures_exp2/` | `docs/exp2-design.md`（2a、2b、2c） |

README 有每張圖的指令與耗時。不需要 BMv2 的部分（Theorem 1 Python 版、1a、2a、2c）在 2 核 VM 上全部跑完約 20 分鐘，耗時記錄在 `results/offline_timing.log`。

## 參考文獻

- G. Cormode and S. Muthukrishnan, "An improved data stream summary: the count-min sketch and its applications," *Journal of Algorithms*, 55(1):58–75, 2005.
- MAWI Working Group Traffic Archive, samplepoint-F, 2024-01-15.