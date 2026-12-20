# Count-Min Sketch × SDN：在 P4 交換器上重現 Theorem 1，並依流量偏斜度動態配置 sketch 寬度

本專案做兩件事：

1. **重現**：驗證 Cormode & Muthukrishnan (2005) Count-Min Sketch 的 Theorem 1。先用純 Python 模擬，再用 P4 實作於 BMv2，讓封包真的經過資料平面的 sketch。
2. **改進**：controller 定期估計流量偏斜度 α，依此調整 sketch 寬度 w，量測能省多少 SRAM，以及 heavy hitter 準確率掉多少。

書面報告：[docs/report.md](docs/report.md)。各實驗的設計與完整結果見 `docs/`（[§ 文件](#文件)）。

> **⚠️ 待更新（組員量測後刪除這段註記）**
>
> 下面「重現每張圖」表格中的耗時，標 **【待量測】** 的項目（1c）還沒有實測數字。
> 純 Python 的項目已在 2 核 VM 上實測（`results/offline_timing.log`）；BMv2 / Mininet 實驗（Theorem 1 P4 版、1b、2b）的數字來自 `docs/` 的紀錄。
> 所有 BMv2 / Mininet 實驗都是在組員的機器上執行（見[執行環境](#執行環境)），不是在開發用的 VM 上，
> 1c 需要 1b 的原始 ground truth（只在該機器上），所以耗時請由實際執行的組員量測、填入表格。填完後刪除這段註記，以及表格中的「【待量測】」字樣。

## 執行環境

| 項目 | 內容 |
|---|---|
| BMv2 / Mininet 實驗的機器 | MSI Raider 16 Max HX，原生 Ubuntu 26.04，Docker 回報 24 個 CPU |
| 容器（`docker/Dockerfile`） | Ubuntu 24.04、Mininet 2.3.0、p4c 1.2.5、BMv2 1.15.8、Python 3.12、iperf3 |
| 主機需求 | Docker、[just](https://github.com/casey/just)、kernel 支援 `veth`（Mininet 需要）；Mininet 實驗以 `--privileged` 執行 |

BMv2 是單一軟體行程，能承受的送包速率取決於機器。我們的實驗在上表的機器上以 8000 pps（Theorem 1）與 3000 pps（1b、2b）執行，都是 0 次重試。
**換機器（尤其是 VM）時，請先用 `just smoke --pps <速率>` 確認不掉包，再降低實驗的 `--pps`**。掉包時程式會自動重試、降速，結果不受影響，只是耗時變長。

## 快速開始

```sh
just build    # 建立 image（第一次約數分鐘；之後每個 recipe 都會先跑 build，有快取時很快）
just test     # 單元測試
just smoke    # BMv2 上的 CM Sketch 與 Python golden model 逐位元比對（需要 Mininet）
```

沒有 just 時，`just --dry-run <recipe>` 會印出對應的 `docker` 指令，可直接執行。

## 重現每張圖

所有 CSV 與圖都已經 commit 在 `results/`。重跑時建議用新的 `--out`，避免覆蓋已 commit 的結果（實驗 2 會讀 `results/csv_exp1/exp1.csv` 當 slack 表）。

| 圖（`results/`） | 內容 | 指令 | 耗時 | 需要 BMv2 |
|---|---|---|---|---|
| `figures/theorem1_F*.png` | Theorem 1，純 Python，R = 2000 | `just exp-theorem1`<br>`just plot-theorem1` | 約 1 分鐘（16 核）；約 10 分鐘（2 核 VM） | 否 |
| `figures_p4_n4000/` | Theorem 1 P4 執行 A：adversarial，N = 3980 | 見下方「Theorem 1 P4 版」 | 約 20 分鐘（2 組 × 10 分鐘） | 是 |
| `figures_p4_all/` | Theorem 1 P4 執行 B + C：N ≈ 20000，4 種分布 | 見下方「Theorem 1 P4 版」 | 約 8 小時（B：2 × 54 分鐘；C：6 × 54–63 分鐘） | 是 |
| `figures_exp1/` | 1a：slack 與 HH precision vs α（合成 Zipf + MAWI） | 見下方「實驗 1」 | 約 20 秒（2 核 VM，MAWI 已解析並快取；第一次解析 pcap 另計） | 否 |
| （同上，三角形點） | 1b：Mininet + iperf3 混流；1c：交叉驗證 | 見下方「實驗 1」 | 1b 約 0.4 小時；1c 【待量測】 | 1b 是 |
| `figures_exp2/` F1、F2 | 2a：離線閉環 | `just exp2 --sequence zipf mixed --eps 0.01 0.005 -R 50` | 約 1 分鐘（2 核 VM） | 否 |
| `figures_exp2/` F3、F4 | 2c：敏感度掃描 | `just exp2-sweep --sequence zipf mixed --eps 0.01 0.005 -R 30` | 約 75 秒（2 核 VM） | 否 |
| `figures_exp2/` F2 疊加 | 2b：Mininet + BMv2 閉環 | 見下方「實驗 2」 | 每個取樣率 × ε 約 5 分鐘（共 4 組約 20 分鐘） | 是 |

### Theorem 1 P4 版

```sh
# 執行 A
just exp-theorem1-p4 -R 1000 --adv-light 20 --pps 8000 --out results/csv_p4_n4000
just plot-theorem1 --csv results/csv_p4_n4000 --out results/figures_p4_n4000 -d 4

# 執行 B、C，合併後畫圖
just exp-theorem1-p4 -R 2000 --adv-light 100 --pps 8000 --out results/csv_p4_n20000
just exp-theorem1-p4 -R 2000 --dists uniform zipf1.0 zipf2.0 --pps 8000 --out results/csv_p4_zipf
just run python3 experiments/merge_results.py results/csv_p4_n20000 results/csv_p4_zipf \
    --out results/csv_p4_all > results/p4_all_summary.md
just plot-theorem1 --csv results/csv_p4_all --out results/figures_p4_all -d 4 --eps 0.01
```

中斷後以同樣的指令重跑會續跑（原始資料存在 `<out>/raw/`，不進 git）。

**時間不夠時**（趨勢相同，CI 較寬）：把 `-R` 降到 100，一次送包得到 2 個 trial，所以約需 50 次送包，每次 1 到 3 秒。

```sh
just exp-theorem1-p4 -R 100 --adv-light 20 --pps 8000 --out results/quick/csv_p4
just plot-theorem1 --csv results/quick/csv_p4 --out results/quick/figures_p4 -d 4
```

### 實驗 1：誤差 vs 偏斜度 α

```sh
# 1a（純 Python）。MAWI trace 在主機下載（需要網路，約 2 百萬個封包），存到 data/，不進 git
just fetch-mawi 20240115 -n 2000000
just exp1 --pcap data/mawi_F_20240115.pcap --window-packets 100000 --zipf 0.0 0.5 1.0 1.5 2.0

# 1b（Mininet + iperf3 + BMv2）：先 --dry-run 看規劃，再跑 6 個情境 × 10 次送包
just exp1-mn --dry-run
just exp1-mn --passes 10

# 1c：交叉驗證並合併 1a、1b，然後畫圖
just exp1-compare
just plot-exp1
```

不下載 MAWI 時，可只跑合成資料：`just exp1 --quick --zipf 0.0 0.5 1.0 1.5 2.0 --out results/quick/csv_exp1`。

### 實驗 2：Adaptive Sketch Sizing

```sh
# 2a、2c（純 Python）
just exp2 --sequence zipf mixed --eps 0.01 0.005 -R 50
just exp2-sweep --sequence zipf mixed --eps 0.01 0.005 -R 30

# 2b（Mininet + BMv2），兩種取樣率
just exp2-mn --dry-run
just exp2-mn --eps 0.01 0.005 --rate 0.01 --out results/csv_exp2_mn
just exp2-mn --eps 0.01 0.005 --rate 0.1  --out results/csv_exp2_mn_rate0.1

just plot-exp2 --mn-dir results/csv_exp2_mn
```

### seed 規格

所有實驗的 seed 由 [`src/seeds.py`](src/seeds.py) 統一定義，**不要在指令裡自己指定 `--seed` 或 `--out`**，改用 `just seeds`：

| 實驗 | seed | 基準目錄（seed 20051） | 其他 seed | 每個 seed 換掉什麼 |
|---|---|---|---|---|
| Theorem 1（Python、P4） | 只用 20051 | `results/csv`、`results/csv_p4_*` | — | 重複由 R 次 hash 抽樣承擔 |
| 1a | 20051–20053 | `results/csv_exp1` | `results/csv_exp1_seeds/seed<N>/` | Zipf：資料與 hash；MAWI：只有 hash |
| 1b | 20051–20053 | `results/csv_exp1_mn` | `results/csv_exp1_mn_seeds/seed<N>/` | 流量規劃與 hash（每個 seed 內另有 10 次送包） |
| 2a | 20051–20055 | `results/csv_exp2` | `results/csv_exp2_seeds/seed<N>/` | 流量序列、controller 取樣、hash |
| 2c | 20051–20053 | `results/csv_exp2` | `results/csv_exp2_seeds/seed<N>/` | 同 2a |
| 2b（取樣率 0.01 / 0.1） | 20051–20053 | `results/csv_exp2_mn`、`results/csv_exp2_mn_rate0.1` | `<基準目錄>_seeds/seed<N>/` | 同 2a |

```sh
just seeds exp2              # 2a：跑完規格中的全部 seed，彙整並檢查 -> results/csv_exp2_seeds/summary_agg.csv
just seeds exp2-sweep        # 2c -> results/csv_exp2_seeds/sweep_agg.csv
just seeds exp1              # 1a -> results/csv_exp1_seeds/exp1_agg.csv
just exp1-mn-seeds           # 1b（Mininet + BMv2）-> results/csv_exp1_mn_seeds/exp1_mininet_agg.csv
just exp2-mn-seeds           # 2b（Mininet + BMv2），兩種取樣率 -> results/csv_exp2_mn{,_rate0.1}_seeds/summary_agg.csv
just seeds exp2 --dry-run    # 只列出 seed 與輸出目錄
```

- 已完成的 seed 會跳過（`--force` 重跑）；交換器實驗的目錄裡有 `raw/` 時從 `raw/` 續跑，不必再送包。
- 其餘參數原樣傳給實驗程式，例如換機器時降速：`just exp2-mn-seeds --pps 2000`。
- 每次執行會在輸出目錄寫 `run_<實驗>.json`（seed 與全部參數），CSV 也有 `seed` 欄位。
- 彙整（`experiments/aggregate_seeds.py`）前會檢查：每個目錄都有 seed 紀錄、沒有重複的 seed、包含規格中的全部 seed、除了速率等執行細節之外參數都相同。任何一項不符就停止，不寫出結果。
- 舊版程式產生的交換器結果（`results/csv_exp1_mn`、`results/csv_exp2_mn*`）沒有 seed 紀錄，彙整會拒絕。在原來那台機器上執行 `just exp1-mn-seeds`、`just exp2-mn-seeds`：seed 20051 會從 `raw/` 續跑補上紀錄（`raw/params.json` 記錄了當時的 seed，不符時會拒絕續跑），20052、20053 才真的送包。

畫誤差棒：

```sh
just plot-exp2 --agg-dir results/csv_exp2_seeds --mn-dir results/csv_exp2_mn
just plot-exp1 --agg-csv results/csv_exp1_seeds/exp1_agg.csv
```

`results/figures_exp1/`、`results/figures_exp2/` 目前的圖就是用這兩行產生的。在 2 核 VM 上，2a、2c、1a 的全部 seed 加上 Theorem 1 約 17 分鐘。

## 拓樸與架構

```
                    controller（Python，src/sdn/controller.py）
                    每個 epoch：讀 register、估 α̂、決定下一個 w
                                   │ thrift（register_read / register_write）
                                   ▼
[ h1: Elephant（iperf3） ] ──┐               ┌──> [ h3 ]
                            ├──> [ s1 ] ────┤
[ h2: Mice（scapy） ] ──────┘  BMv2, cms.p4  └──> [ h4 ]
                              CM Sketch d×w
```

- **Data plane**（`p4/cms.p4`）：key 為 IPv4 srcAddr；每個封包更新 d 列 register，最多 8 列、每列最多 8192 個計數器。
  w、d、hash 參數都是 register，執行期可改，不必重新編譯。
- **Control plane**：純 Python，經 thrift 控制 BMv2。原本規劃的 Ryu 是 OpenFlow controller，管不到 P4 的 register，所以沒有採用。

## 目錄

| 路徑 | 內容 |
|---|---|
| `p4/cms.p4` | BMv2 (v1model) 上的 Count-Min Sketch |
| `src/sketches/` | CMS 參考實作（golden model）與 hash family（pairwise、salted CRC32、x mod w） |
| `src/traffic/` | 合成流量（Zipf 等）、pcap 讀取、Elephant/Mice 混流、送包 |
| `src/sdn/` | Mininet 拓樸、BMv2 thrift 控制、adaptive controller |
| `src/adaptive/` | slack 表、寬度策略、α 取樣估計、時變流量序列 |
| `src/metrics/` | Theorem 1 統計、誤差與 HH 指標、α 估計 |
| `experiments/` | 各實驗的主程式 |
| `visualization/` | 畫圖 |
| `tests/` | 單元測試（`just test`）與 BMv2 smoke test（`just smoke`） |
| `results/` | 已 commit 的 CSV 與圖；`raw/` 與暫存輸出不進 git（見 `.gitignore`） |
| `scripts/fetch_mawi.py` | 下載 MAWI trace |
| `docker/`、`justfile` | 實驗環境 |

## 文件

| 文件 | 內容 |
|---|---|
| [docs/report.md](docs/report.md) | 書面報告（含分工） |
| [docs/dev-env.md](docs/dev-env.md) | 開發環境、P4 實作細節、BMv2 吞吐量 |
| [docs/theorem1-design.md](docs/theorem1-design.md) | Theorem 1 純 Python 重現 |
| [docs/theorem-p4-design.md](docs/theorem-p4-design.md) | Theorem 1 在 BMv2 上的重現 |
| [docs/exp1-design.md](docs/exp1-design.md) | 實驗 1：誤差 vs 偏斜度 |
| [docs/exp2-design.md](docs/exp2-design.md) | 實驗 2：adaptive sketch sizing |

repo 不含論文 PDF 與資料集。論文：G. Cormode and S. Muthukrishnan, "An improved data stream summary: the count-min sketch and its applications," *J. Algorithms* 55(1), 2005（[doi:10.1016/j.jalgor.2003.12.001](https://doi.org/10.1016/j.jalgor.2003.12.001)）。
