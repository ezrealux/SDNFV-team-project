# 開發環境

重現並驗證 Cormode & Muthukrishnan (2005) Count-Min Sketch 的 Theorem 1（[doi:10.1016/j.jalgor.2003.12.001](https://doi.org/10.1016/j.jalgor.2003.12.001)），
並在 Mininet + BMv2 上以 P4 實作 sketch。

## 需求

- Docker
- [just](https://github.com/casey/just)（Arch: `pacman -S just`；Ubuntu: `apt install just`）
- host kernel 需支援 `veth`（Mininet 用）。Arch 升級 kernel 後若未重開機，會因模組版本不符而失敗。

其餘工具都在容器內：Ubuntu 24.04、Mininet 2.3.0、p4c 1.2.5、BMv2 1.15.8（p4lang 在 openSUSE Build Service 發布的預編譯套件）、Python 3.12。

## 使用

```sh
just build                 # 建立 image
just test                  # Python 單元測試
just smoke                 # P4 smoke test（Mininet + BMv2 實際送封包）
just smoke --pps 5000      # 調整送封包速率（預設 2000，見「BMv2 吞吐量」）
just p4c                   # 只編譯 p4/cms.p4 -> build/cms.json
just mn 4                  # Mininet CLI（1 台 BMv2 switch + 4 台 host）
just exp-theorem1 -R 500   # 重現 Theorem 1（純 Python 模擬）
just exp-theorem1-p4 -R 500  # 讓資料流經過 BMv2 的 sketch 重現 Theorem 1（耗時見下節）
just shell                 # 容器內互動 shell
```

沒有 just 時，可直接執行 justfile 中對應的 `docker build` / `docker run` 指令（`just --dry-run <recipe>` 會印出來）。

## 在交換器上重現 Theorem 1

`experiments/theorem1_p4.py` 和純 Python 版（`experiments/theorem1.py`）用同一份資料集、同樣的 seed 與取樣順序、同一個統計程式；
差別只在計數來自 BMv2 暫存器。每次送包都會檢查 `total` 暫存器等於送出數、暫存器與 Python golden model 逐位元相同，不符就降速重跑。
因此相同參數下，兩邊的 `theorem1.csv` 應該完全相同：

```sh
just exp-theorem1-p4 -R 4 --eps 0.1 --pps 300 --out results/csv_p4_test
just run python3 experiments/theorem1.py -R 4 --d-max 4 --families pairwise crc32_salted --dists adversarial \
    --eps 0.1 --n-items 2000 --n-total 20000 --adv-light 100 --out results/csv_py_test
diff results/csv_py_test/theorem1.csv results/csv_p4_test/theorem1.csv
```

- 預設：pairwise 與 crc32_salted × adversarial × ε = 0.01，n = 2000、N ≈ 2×10⁴、d = 4（一次送包用滿 8 列，得到 2 個 trial）、R = 500 個 trial。
  實際報告（`docs/theorem-p4-design.md`）的執行 A 用 `--adv-light 20`（N = 3980）、R = 1000、`--pps 8000`、輸出 `results/csv_p4_n4000`；執行 B、C 見該文件。
- 速率：見下方「BMv2 吞吐量」。`--pps` 是起始速率（預設 500，保守值），失敗會重試、必要時降速。8000 pps 時，每次送包的送包時間為 N / 8000 秒（N = 3980 約 0.5 秒），另有約 0.7 秒的設定與讀取開銷，實測 N = 3980 約 1.2 秒、N ≈ 20000 約 3.2 秒。
- 輸出在 `results/csv_p4/`（格式同 Python 版，可用 `visualization/theorem1.py --csv results/csv_p4` 讀取），原始 X 存在 `raw/`，中斷後以同樣的指令重跑會從中斷處續跑。
- 規模縮小後統計力較弱：C1–C3 仍可檢驗，C4、C5 只能說「沒有發現違反」；主要的統計結論仍由 R = 2000 的 Python 版承擔。

## 結構

| 路徑 | 內容 |
|---|---|
| `p4/cms.p4` | BMv2 (v1model) 上的 Count-Min Sketch：d ≤ 8 列、w ≤ 8192，參數於執行期設定 |
| `src/sketches/hashes.py` | hash family：pairwise `((ax+b) mod p) mod w`、salted CRC32、反例 `x mod w` |
| `src/sketches/cm_sketch.py` | `CountMinSketch`、`dims_from_eps_delta`（Python golden model） |
| `src/traffic/synthetic.py` | 資料流產生器（Zipf、隨機/連續 IP） |
| `src/traffic/send_packets.py` | 在 Mininet host 內以 scapy 送 UDP 封包（固定 frame 長度、可限速） |
| `src/sdn/bmv2.py` | `BMv2Switch`（Mininet）、`ThriftCLI`、`SketchController`（設定參數 / 讀 register / 歸零） |
| `src/sdn/topo.py` | 單一 BMv2 switch + N 台 host 的拓樸與 CLI |
| `tests/test_cm_sketch.py` | 單元測試（pytest） |
| `tests/p4_smoke.py` | BMv2 與 Python golden model 對照 |
| `docker/` | Dockerfile 與 entrypoint |

## P4 sketch（`p4/cms.p4`）

- key：IPv4 `srcAddr`；每個 IPv4 封包對前 d 列各做 `row_j[h_j(key)] += c`，`c` 為 1（packets）或 `packet_length`（bytes）。
- 執行期參數全部是 register，由 `SketchController.configure()` 以 thrift `register_write` 設定，**改 w、d、hash 不需重新編譯**：

  | register | 意義 |
  |---|---|
  | `cfg[0]` | w（1..8192） |
  | `cfg[1]` | d（0..8，0 = 停用） |
  | `cfg[2]` | hash_mode：0 = pairwise，1 = salted CRC32 |
  | `cfg[3]` | count_mode：0 = packets，1 = bytes |
  | `hash_a[j]`, `hash_b[j]` | pairwise 參數 |
  | `hash_seed[j]` | CRC32 salt |
  | `total[0]` | ‖a‖₁ |
  | `row0..row7` | count 陣列 |

- pairwise hash 以 v1model `hash(HashAlgorithm.identity, ..., max)` 實作 `mod p` 與 `mod w`（BMv2 接受執行期的 `max`），
  `a·x` 拆成兩個 16-bit 相乘以免 64-bit 溢位；Python 版本採用相同拆法。
- 轉送：`fwd` 表依 IPv4 dstAddr 決定 egress port，非 IPv4 封包丟棄（host 用 static ARP）。

## 已驗證事項（`just smoke`）

- 兩種 hash、bytes 計數、執行期改變 (w, d) = (272, 5) → (1000, 3) → (64, 8)：BMv2 register 與 Python golden model **逐 bit 一致**，point query 不低估。
- BMv2 `HashAlgorithm.crc32` 與 zlib CRC-32 相同（對 `seed ‖ srcAddr` 的 8 bytes big-endian）。
- **BMv2 吞吐量**：BMv2 是單一軟體行程，能承受的速率依機器而定：
  - 原作者的機器（量測方法與次數未記錄）：送端 ≤ 5000 pps 不掉包；10000 pps 開始掉；不限速時 switch 只收到 3–6%。
  - 實驗用的機器（原生 Ubuntu，Docker 回報 24 個 CPU，`just smoke --packets 4000`）：500 至 5000 pps 各 5/5 通過，5000、8000、12000 pps 各 3/3 通過，不限速（`--pps 0`）3/3 失敗。細節見 `docs/theorem-p4-design.md` §3.3。
  - 換機器時先用較低的 `--pps` 試，再往上加。
  - 實驗流量（含 iperf3）務必限速，ground truth 以 switch 的 `total` register 為準。送包端預設在被卡住後不補送（`src/traffic/send_packets.py` 的 `pacing`），避免突發。

## 注意：salted CRC32 不是 pairwise independent

CRC 是 GF(2) 上的仿射函數，`crc(seed‖x) ⊕ crc(seed‖y)` 與 seed 無關。因此：

- **w 為 2 的次方時**，`mod w` 只取低位元，任一對 key 若在某一列碰撞就會在**所有列**碰撞，d 列退化成 1 列，Theorem 1 的 δ 保證失效。
- w 非 2 的次方時情況較輕，但同一對 key 的碰撞率是固定值（不隨 seed 變），而非 1/w。

`tests/test_cm_sketch.py::test_salted_crc32_is_not_pairwise_independent` 記錄這個現象；實驗時請以 pairwise 為主，CRC32 作為對照組。
