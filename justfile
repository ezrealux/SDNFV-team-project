# Count-Min Sketch × SDN 實驗環境（P4 / BMv2 + Mininet）
# 需求：docker、just。所有工具都在容器內，host 不需要安裝 Mininet / p4c / BMv2 / Python 套件。

image := "cms-sdn:dev"
run := "docker run --rm --privileged --network none -e HOST_UID=$(id -u) -e HOST_GID=$(id -g) -v " + justfile_directory() + ":/work -w /work"

# 列出所有指令
default:
    @just --list

# 建立 docker image
build:
    docker build --network host -t {{image}} -f docker/Dockerfile .

# 進入容器的互動 shell
shell: build
    {{run}} -it {{image}} bash

# 編譯 p4/cms.p4 -> build/cms.json
p4c: build
    {{run}} {{image}} bash -c "mkdir -p build && p4c-bm2-ss --std p4-16 -o build/cms.json p4/cms.p4"

# 執行 Python 單元測試
test *ARGS: build
    {{run}} {{image}} pytest -p no:cacheprovider -q tests {{ARGS}}

# P4 smoke test：BMv2 register 與 Python golden model bit-exact、執行期改 w、兩種 hash
smoke *ARGS: build
    {{run}} {{image}} python3 tests/p4_smoke.py {{ARGS}}

# 重現 Theorem 1（純 Python 模擬）-> results/csv/theorem1*.csv；加 --quick 為 R = 200
exp-theorem1 *ARGS: build
    {{run}} {{image}} python3 experiments/theorem1.py {{ARGS}}

# 在 BMv2 交換器上重現 Theorem 1（耗時：預設約 6 小時）-> results/csv_p4/；-R 為 trial 數，見 docs/dev-env.md
exp-theorem1-p4 *ARGS: build
    {{run}} {{image}} python3 experiments/theorem1_p4.py {{ARGS}}

# 畫 Theorem 1 的圖 -> results/figures/theorem1_F*.png
plot-theorem1 *ARGS: build
    {{run}} {{image}} python3 visualization/theorem1.py {{ARGS}}

# 下載 MAWI 每日 trace 的前 N 個封包 -> data/mawi_F_<日期>.pcap（在主機執行，需要網路）；例：just fetch-mawi 20240115 -n 1000000
fetch-mawi *ARGS:
    python3 scripts/fetch_mawi.py {{ARGS}}

# 實驗 1a：真實誤差 vs 偏斜度 α（--zipf / --pcap）-> results/csv_exp1/exp1.csv；例：just exp1 --quick --zipf 0.5 1.0 2.0
exp1 *ARGS: build
    {{run}} {{image}} python3 experiments/exp1_real_error.py {{ARGS}}

# 實驗 1b：Mininet + iperf3 Elephant/Mice 混流經過 BMv2（需要 root，在容器內執行）；--dry-run 只列出流量規劃
exp1-mn *ARGS: build
    {{run}} {{image}} python3 experiments/exp1_mininet.py {{ARGS}}

# 實驗 1c：交叉驗證 1b 與離線模擬，並合併 1a、1b 的結果 -> results/csv_exp1/exp1_all.csv
exp1-compare *ARGS: build
    {{run}} {{image}} python3 experiments/exp1_compare.py {{ARGS}}

# 畫實驗 1a 的圖 -> results/figures_exp1/
plot-exp1 *ARGS: build
    {{run}} {{image}} python3 visualization/exp1.py {{ARGS}}

# 開 Mininet CLI（1 台 BMv2 switch + N 台 host）
mn HOSTS="2": build
    {{run}} -it {{image}} python3 -m sdn.topo --hosts {{HOSTS}}

# 在容器內執行任意指令，例如：just run python3 -c 'import sketches'
run *CMD: build
    {{run}} {{image}} {{CMD}}

# 刪除 image
clean:
    -docker rmi {{image}}

# 實驗 2a：Adaptive Sketch Sizing 離線閉環模擬 -> results/csv_exp2/；例：just exp2 --sequence zipf mixed --eps 0.01
exp2 *ARGS: build
    {{run}} {{image}} python3 experiments/exp2_offline.py {{ARGS}}

# 實驗 2c：adaptive sizing 的敏感度掃描（safety / 取樣率 / hold / α margin / epoch 長度）-> results/csv_exp2/sweep.csv
exp2-sweep *ARGS: build
    {{run}} {{image}} python3 experiments/exp2_sweep.py {{ARGS}}

# 實驗 2b：adaptive sizing 的 Mininet + BMv2 閉環（需要 root，在容器內執行）；--dry-run 只列出規劃
exp2-mn *ARGS: build
    {{run}} {{image}} python3 experiments/exp2_mininet.py {{ARGS}}

# 畫實驗 2 的圖 -> results/figures_exp2/（--mn-dir results/csv_exp2_mn 可疊上 2b 的實測）
plot-exp2 *ARGS: build
    {{run}} {{image}} python3 visualization/exp2.py {{ARGS}}

# 依 seed 規格（src/seeds.py）跑完一個實驗的全部 seed，並彙整、檢查 -> <基準目錄>_seeds/；KIND：exp1、exp2、exp2-sweep、exp1-mn、exp2-mn
seeds KIND *ARGS: build
    {{run}} {{image}} python3 experiments/run_seeds.py {{KIND}} {{ARGS}}

# 實驗 1b 的全部 seed（Mininet + BMv2；已有 raw/ 的目錄會續跑，不必再送包）
exp1-mn-seeds *ARGS: build
    {{run}} {{image}} python3 experiments/run_seeds.py exp1-mn {{ARGS}}

# 實驗 2b 的全部 seed，取樣率 0.01 與 0.1 兩組（Mininet + BMv2；已有 raw/ 的目錄會續跑，不必再送包）
exp2-mn-seeds *ARGS: build
    {{run}} {{image}} python3 experiments/run_seeds.py exp2-mn {{ARGS}}
