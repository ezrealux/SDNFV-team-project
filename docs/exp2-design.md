# 實驗 2：Adaptive Sketch Sizing（controller 依偏斜度 α 動態調整 w）

問題：在相同 ε 下，controller 依估計的 α̂ 動態選 sketch 寬度 w，相較靜態 w = ⌈e/ε⌉ 能省多少 SRAM？Heavy Hitter（HH）準確率掉多少？
依據是實驗 1a：實際 99% 分位誤差只用到 bound 的 22%–40%（`slack_q99`），α 越大越寬鬆。

**狀態：2a、2c 已在真實 slack 表上跑完（純 Python）；2b 已在 Mininet / BMv2 上執行（ε = 0.01、0.005，取樣率 0.01 與 0.1）**，
離線部分另由 `tests/test_exp2.py` 以 FakeBench 驗證。第一次執行時發現並修正了 2b 的一個 hash 抽樣錯誤（見 2b 結果）。

## 設計

| 模組 | 內容 |
|---|---|
| `src/adaptive/policy.py` | `SlackTable`：由 1a 的 `exp1.csv`（α、ε、slack_q99）建表，α 箱內取**最大值**（包絡線），並涵蓋 ±`alpha_margin`。`WidthPolicy`：`w = ⌈w_static × slack × safety⌉`，取整到 quantum 的倍數，限制在 [w_min, w_static]；遲滯：放大立刻，縮小需連續 `hold` 個 epoch 同意（縮到那幾次建議的最大值） |
| `src/adaptive/alpha.py` | `SampledAlpha`：每個封包以機率 `rate` 被取樣（Binomial 稀釋 ground truth），取樣計數套 `estimate_alpha`；取樣數不足（< 10 個 key）回傳 nan，策略退回靜態 w。`TrueAlpha` 為上限 |
| `src/adaptive/streams.py` | 偏斜度隨階段變化的 epoch 序列：`zipf_schedule`（s: 0.5→1.5→2.0→1.0→0.5，每階段 6 個 epoch，N = 10⁵）、`mixed_schedule`（1b 的情境 flat→e50_k2→e90_k4→mice_zipf1→e30_k1，N = 3×10⁴）、`pcap_epochs` |
| `src/sdn/controller.py` | `AdaptiveController.observe(keys, counts)`：epoch 結束時估 α̂、決定**下一個** epoch 的 w（永遠晚一個 epoch 反應）。2a 與 2b 共用這份邏輯 |
| `src/metrics/epoch.py` | `eval_epoch`：給定 ground truth 與 w 的誤差 / HH 統計（沿用 `ErrorHHAccumulator`），另輸出 `exceed_frac`（誤差 > εN 的 key 比例） |

- **w 只能在 epoch 邊界改**：`p4/cms.p4` 以 hash mod w 當 index，改 w 會讓舊計數失效，所以每個 epoch 先 reset 再 configure。
- **README 的 Ryu 對不上**：Ryu 是 OpenFlow controller，管不到 BMv2 的 register；controller 是純 Python，經 thrift 的 `SketchController` 控制。
- **縮 w 不再有 Theorem 1 保證**，只剩經驗規則（誤差大致 ∝ 1/w）；**節省是邏輯上的**：BMv2 的 register 編譯時固定 W_MAX = 8192，省下的是有效寬度。
- 違反（violation）定義：該 epoch 的 `slack_q99` > 1，即 99% 分位誤差 > εN。靜態 w 在 Theorem 1 下理論上每個 key 至多 δ = e⁻ᵈ ≈ 1.8% 超標，實測為 0 個 epoch。

## 2a：離線閉環（`just exp2`）

策略：`static`、`adaptive_oracle`（lag 0、真 α）、`adaptive_lag`（lag 1、真 α）、`adaptive`（lag 1、取樣 α̂，rate = 0.01）、
`oracle_fixed`（事後挑整段序列的單一最小 w，違反率不超過 static）、`oracle_epoch`（事後逐 epoch 最小的 w，節省率上限）。後兩者由 w = f·w_static 的網格掃描得到。

```sh
just exp2 --sequence zipf mixed --eps 0.01 0.005 -R 50     # -> results/csv_exp2/{epochs,summary}.csv，約 80 秒（2 核）
just plot-exp2                                             # -> results/figures_exp2/
```

結果（R = 50，30 個 epoch，safety = 1.5、hold = 2、rate = 0.01；HH 為 φ = 0.01）：

| 序列 | ε | 策略 | SRAM 節省 | 違反率 | HH precision | HH recall |
|---|---|---|---|---|---|---|
| mixed | 0.01 | static | 0 | 0 | 0.96 | 1.0 |
| | | adaptive | 0.45 | 0.03 | 0.79 | 1.0 |
| | | oracle_fixed / oracle_epoch | 0.50 / 0.68 | 0 / 0 | 0.64 / 0.42 | 1.0 |
| mixed | 0.005 | static → adaptive | 0 → 0.45 | 0 → 0.03 | 0.99 → 0.92 | 1.0 |
| zipf | 0.01 | static | 0 | 0 | 0.95 | 1.0 |
| | | adaptive | 0.53 | 0.10 | 0.40 | 1.0 |
| | | oracle_fixed / oracle_epoch | 0.60 / 0.70 | 0 / 0 | 0.45 / 0.26 | 1.0 |
| zipf | 0.005 | static → adaptive | 0 → 0.55 | 0 → 0.10 | 0.99 → 0.75 | 1.0 |

觀察：
- **約省一半 SRAM**（0.45–0.55），上限（oracle_epoch）0.68–0.73。ε 較小時 HH 損失較小，因為絕對誤差的餘裕還在。
- **「滿足 ε」與「HH 準確」是兩件事**：oracle_epoch 保證 slack ≤ 1，HH precision 卻掉到 0.26（zipf、ε = 0.01）。把 w 縮到剛好符合 εN，誤差就貼近 εN，
  接近門檻 φN 的 key 全被誤判。HH 是主要用途時，safety 要拉高（見 2c）。
- **違反集中在高偏斜 → 低偏斜的交界**（F2 的 epoch 18）：controller 看到的是上一個 epoch 的高 α，w 已縮到很小，流量突然變平，誤差超標一個 epoch（zipf 為 q99 ≈ 6εN）。這是晚一個 epoch 反應的固有代價。
- `adaptive_oracle`（lag 0）違反率反而最高（zipf 0.33）：α ≥ 1.5 時 slack 只有 0.01 左右，w 縮到 w_min = 16，誤差不再 ∝ 1/w（重 key 互撞），經驗規則失效。這是 slack 表外推的限制，不是 α̂ 的問題。
- 取樣 α̂ 偏低（F2：mixed 約低 0.4），所以查表得到較大的 slack、較保守，這個偏誤方向剛好安全。

## 2c：敏感度（`just exp2-sweep`）

一次改一個因素（R = 30，其餘用預設），輸出 `results/csv_exp2/sweep.csv`，圖 F3（HH precision vs 節省）、F4。

| 因素 | 值 | 結論 |
|---|---|---|
| safety | 1 → 4 | 節省 0.61–0.68 → 0.12–0.23；HH precision（zipf ε = 0.01）0.25 → 0.87（static 0.95）；safety ≥ 3 時違反率降到 0.03（1 個 epoch） |
| rate | 1 → 0.001 | rate ≥ 0.1 結果相同；0.01 略保守；0.001 時取樣太少（N = 3×10⁴ 時只收到 30 個封包）α̂ 常為 nan → 退回靜態 w，節省掉到 0.26–0.46，違反率降低是因為沒有縮小，不是估得更準 |
| hold | 1 → 4 | hold 越大越保守：zipf 違反率 0.20 → 0.03，節省 0.60 → 0.47（zipf ε = 0.005） |
| alpha_margin | 0 → 0.5 | 與 hold 類似的保守旋鈕：節省 −0.1，違反率 0.10 → 0.03 |
| n（epoch 長度 0.5×/1×/2×） | | 影響小於上面幾項；N 小時估計較雜（mixed ε = 0.005 違反率 0.07）。注意不同 n 的序列總封包數不同 |

反應延遲：`viol_boundary`（階段交界後前 2 個 epoch）與 `viol_steady` 分列在 summary.csv；adaptive 在 zipf 的 viol_boundary = 0.12。

## 2b：Mininet + BMv2 閉環（`just exp2-mn`）

每個 epoch：controller 決定 w → `run_pass`（reset + configure + 送 1b 情境的 Elephant/Mice + 讀 register）→ controller 以 ground truth 取樣估 α̂ → 下一個 w。
交換器一次只能跑一種 w，所以每個 epoch 只送一次包（adaptive 的 w），同一份 ground truth 離線重播兩次：adaptive 的 w（與交換器實測交叉驗證）與靜態 w（對照組）。
輸出三種策略：`mn_adaptive_sw`（交換器實測，只有 8 // d = 2 個 trial）、`mn_adaptive`、`mn_static`。守門檢查、重試降速、續跑（並檢查 controller 重算出的 w 與當初相同）都與 1b 相同。

```sh
just exp2-mn --dry-run                                        # 列出階段與預估時間
just exp2-mn --phases flat:1 e90_k4:1 --eps 0.01 --out results/csv_exp2_mn_try   # 第一次：短序列
just exp2-mn                                                  # 5 階段 × 4 epoch，約 8 分鐘 / ε
just plot-exp2 --mn-dir results/csv_exp2_mn                   # F2 疊上交換器實測的 w
```

原本預期 N = 3×10⁴ 且 rate = 0.01 時（每個 epoch 只取樣約 300 個封包）α̂ 常為 nan；實際執行沒有發生（見下方結果）。

### 2b 結果

設定：預設階段序列 flat → e50_k2 → e90_k4 → mice_zipf1 → e30_k1，每階段 4 個 epoch，共 20 個；每個 epoch N ≈ 3×10⁴、3000 pps；
d = 4、safety = 1.5、hold = 2、alpha_margin = 0.1；離線重播 R = 100。兩組取樣率各跑一次（`results/csv_exp2_mn`、`results/csv_exp2_mn_rate0.1`），每組每個 ε 約 5 分鐘，速率全程 3000 pps。

| 取樣率 | ε | 策略 | SRAM 節省 | 違反率 | HH precision | C1 |
|---|---|---|---|---|---|---|
| 0.01 | 0.01 | mn_static | 0 | 0 | 0.97 | 0 |
| | | mn_adaptive（離線重播） | 0.44 | 0.05 | 0.77 | 0 |
| | | mn_adaptive_sw（交換器實測） | 0.44 | 0.05 | 0.76 | 0 |
| 0.01 | 0.005 | static / adaptive / adaptive_sw | 0 / 0.44 / 0.44 | 0 / 0.05 / 0.05 | 0.99 / 0.91 / 0.91 | 0 |
| 0.1 | 0.01 | static / adaptive / adaptive_sw | 0 / 0.45 / 0.45 | 0 / 0.05 / 0.05 | 0.97 / 0.77 / 0.76 | 0 |
| 0.1 | 0.005 | static / adaptive / adaptive_sw | 0 / 0.47 / 0.47 | 0 / 0.05 / 0.05 | 0.99 / 0.91 / 0.91 | 0 |

違反率 0.05 = 20 個 epoch 中 1 個。取樣率 0.01 時該 epoch 為第 13 個（`epoch` 欄位 = 12），也就是 e90_k4 → mice_zipf1 的第一個 epoch：
w 仍是為高偏斜選的 32（ε = 0.01）或 40（ε = 0.005），slack_q99 = 3.16 / 2.99（交換器 / 重播，ε = 0.01）、5.01 / 4.73（ε = 0.005）。
下一個 epoch controller 立刻放大到 144 / 248。取樣率 0.1 的違反 epoch 沒有逐一列出，w 序列在該處相同。

w 的變化（ε = 0.01；括號為取樣率 0.1 不同之處）：flat 在 hold 2 個 epoch 後 272 → 168；e50_k2 維持 168（0.1：第 8 個 epoch 縮到 144）；
e90_k4 在第 11 個 epoch 縮到 32；mice_zipf1 第 13 個 epoch 違反後放大到 144；e30_k1 放大到 168。ε = 0.005 的模式相同（544 → 352 → 40 → 248 → 352）。

α̂（controller 用取樣估計）與事後的真 α：

| 情境（真 α） | 取樣率 0.01 | 取樣率 0.1 |
|---|---|---|
| flat（0.07） | 0.23–0.27 | 0.13–0.15 |
| e50_k2（0.83） | 0.50–0.52 | 0.70–0.77 |
| e90_k4（1.56–1.62） | 1.39–1.60 | 1.35–1.40 |
| mice_zipf1（0.98–1.01） | 0.75–0.77 | 0.94–0.98 |
| e30_k1（0.66–0.68） | 0.37–0.48 | 0.58–0.59 |

判讀：
- **交換器實測與離線重播一致**（節省相同、違反的 epoch 相同、HH precision 差 ≤ 0.01），交換器上的閉環與模型相符。
- **與 2a 的 mixed 序列一致：** 2a 為節省 0.45、違反率 0.03、HH precision 0.96 → 0.79（ε = 0.01）、0.99 → 0.92（ε = 0.005）；
  2b 為 0.44–0.47、0.05、0.97 → 0.77、0.99 → 0.91。違反同樣集中在高偏斜 → 低偏斜的交界（晚一個 epoch 反應）。
- **取樣率 0.01 時 α̂ 從未是 nan**：Elephant 的封包多，取樣中一定有它們，所以至少有 10 個 key。
  α̂ 在中等偏斜時偏低（e50_k2 0.51 對 0.83），提高到 0.1 後明顯接近（0.73–0.77）；flat 時反而偏高（推測是取樣後計數很小，前 100 名的排序被雜訊主導）。
  但兩種取樣率的節省幾乎相同（0.44 對 0.45–0.47）：兩者的 w 序列只在 e50_k2 階段不同（168 對 144），α̂ 的偏差大多沒有改變查表後的 w。

### 2b 的 hash 抽樣錯誤（已修正）

第一次執行時，`mn_adaptive_sw`（交換器實測）的違反率為 0.80–0.90、HH precision 0.03–0.08，與同一個 w 的離線重播（0.05、0.77）差很多。
原因是 `experiments/exp2_mininet.py` 每一列都以**相同種子**建立新的亂數產生器：

```python
hashes = [fam.sample(w, np.random.default_rng(np.random.SeedSequence((args.seed, ei, k, 7)))) for _ in range(mn1.ROWS)]
```

8 列因此用同一個 hash 函數，d 列取最小值等於只有 1 列（實際上是 d = 1）。register 與 golden model 的比對仍然通過，因為 golden model 也用同樣的 8 個 hash；
FakeBench 的測試也沒有抓到。修正為整個 epoch 共用一個產生器：

```python
rng_h = np.random.default_rng(np.random.SeedSequence((args.seed, ei, k, 7)))
hashes = [fam.sample(w, rng_h) for _ in range(mn1.ROWS)]
```

不受影響的部分：controller 的 α̂ 與 w（由取樣的 ground truth 決定，不讀 register）、`mn_adaptive` 與 `mn_static`（離線重播另外抽 hash）、實驗 1b（`exp1_mininet.py` 一直是共用一個產生器）。
上表是修正後重新在交換器上執行的結果；錯誤版本的輸出另存為 `*_buggy_samehash`，不使用。
注意：續跑會以存下的 ground truth 搭配目前程式的 hash 重播，所以修正後必須換新的 `--out` 重跑，否則等於沒有經過交換器。

## 限制

- slack 表由 1a 的資料（合成 Zipf n = 10⁴ + 一個 MAWI trace）建立，再拿去控制同分布的 zipf 序列：zipf 的結果有訓練/測試重疊；mixed 序列（不同生成器、N 不同）較接近樣本外，但 α 範圍也較窄。
- 真實 trace 的 α 只落在 0.8–1.0，沒有時變性；`--sequence pcap` 可跑 MAWI 窗序列，但那是近乎穩態，看不出 adaptive 的優勢，沒有跑。
- HH precision 是 φ = 0.01 的單一指標；策略沒有直接以 HH 準確率為目標（只以 ε 為目標，safety 是間接旋鈕）。
- 序列只有一種階段順序、30 個 epoch，違反率的解析度是 1/30；R = 30–50，直方圖 q99 解析度約 6%。
- 2b 只有 20 個 epoch（違反率解析度 1/20），交換器每個 epoch 只有 2 個 trial；流量由 iperf3 + scapy 產生，不是真實 trace。
- 2b 的 slack 表來自 1a；1b 顯示同 α 下混流比合成 Zipf 更寬鬆（e90_k4 slack 0.027 對 Zipf α = 1.5 的 0.063），所以在這些情境上策略偏保守，還有可省的空間沒有用到。