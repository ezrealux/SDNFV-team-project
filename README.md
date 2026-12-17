# SDNFV-team-project

1. 方案：controller 動態配置

    - OVS/P4 Switch 的記憶體有限
    - 不同時段（日常網頁瀏覽 vs. 資料中心）的網路流量偏斜度 α 會劇烈變化。
    - 若 SDN controller 一律依據 CM Sketch 論文的最壞情況公式 $w = \lceil e/\epsilon \rceil$ 靜態分配 Switch 的暫存器記憶體，在高度偏斜的實際網路中很浪費 SRAM 空間。
    - 實驗設計：
        1. 除了合成 Zipf 分布，加入公開的真實網路封包資料集 (CAIDA, MAWI backbone traces)
            - 用 Mininet + iPerf 產生真實 Elephant/Mice 混流，量測不同偏斜度下的真實誤差
        2. 控制器動態記憶體縮放（Adaptive Sketch Sizing）：
            - controller 定期採樣 α
            - 滿足相同（ϵ）下，根據偏斜度動態下發配置，增減 switch 裡 sketch 的寬度 w
            - 量化節省的 SRAM 比例與維持的 Heavy Hitter 偵測準確率。

2. topo

    - node:
        - 1 台 SDN controller（c0）： 執行 Ryu（Python 撰寫）。
        - 1 台 switch（s1）：作為 Data Plane 測量點，所有流量必經此處。
        - 多組 sender/receiver host（h1 ~ h4 或更多）：分別模擬不同流量特徵的 src/dst（Elephant flows 與 Mice flows）。
            - sender（h1, h2）
                - h1 for Elephant Flows（ex: iperf3 持續發送大封包串流）。
                - h2 for Mice Flows（ex: Scapy 或 hping3 隨機變換 src/dst Port 發送大量低頻封包）。
            - receviver（h3, h4）
    - link:
        - Control Plane: c0 ── OpenFlow / P4Runtime ── s1
            - 定期向 s1 採樣（Sampling）或讀取計數器狀態。
            - 估算當前流量分布的偏斜度（Skewness α）。
            - 動態計算並下發新的 Sketch 寬度參數 w（模擬調整 SRAM 配置）。
            - 實作備註：資料平面是 P4/BMv2，register 只能經 thrift 控制，Ryu（OpenFlow）管不到，所以 controller 是純 Python（`src/sdn/controller.py`），設計與結果見 [docs/exp2-design.md](docs/exp2-design.md)。
        - Data Plane：
            - sender（h1, h2）── s1 Ingress Ports（eth1, eth2）。
            - receviver（h3, h4）── s1 Egress Ports（eth3, eth4）

        ```
                                        c0 (估算 α 動態調整 w)
                                        │
                                        │ OpenFlow / P4Runtime
                                        │ (控制通道：採樣計數器 / 下發 SRAM 寬度 w)
                                        ▼
        [ h1: Elephant Flows ] ──┐                 ┌──> [ h3: Receiver ]
                               │                 │
                               ├────> [ s1 ] ────┤
        [ h2: Mice Flows ] ──────┘ [CM Sketch w×d] └──> [ h4: Receiver ]
        ```
3. project architecture

    ```
    SDNFV-team-project/
    ├── README.md
    ├── requirements.txt
    ├── configs/
    │   ...
    ├── src/ 
    │   ├── sketches/
    │   │   ...
    │   ├── traffic/                # flow generation
    │   │   ├── __init__.py
    │   │   ├── synthetic.py        # generate Uniform / Zipf / Pareto / Bimodal 5-tuple packet traffic flow
    │   │   └── pcap_loader.py      # transfer real internet packet dataset PCAP trace (CAIDA / MAWI) traffic flow
    │   ├── sdn/
    │   │   ├── __init__.py
    │   │   ├── topo.py             # Mininet topo (c0 + s1 + h1~h4)
    │   │   ├── controller.py       # Ryu controller (sample traffic flow, evaluate α, dynamically adjust w)
    │   │   └── switch_agent.py     # data plane agent ???
    │   └── metrics/                # calculate metrics
    │       ...
    ├── experiments/
    │   ...
    ├── visualization/
    │   ...
    ├── results/                    # (recommend add it to .gitignore)
    │   ├── csv/                    # raw record data
    │   └── figures/                # PNG / PDF for report
    └── tests/                      # unit test (確保基礎邏輯無誤)
        └── test_cm_sketch.py       # 測試雜湊均勻性、單邊不低估保證 (a_hat >= a)
    ```

4. 開發環境

    只需要 Docker 與 [just](https://github.com/casey/just)，Mininet / p4c / BMv2 / Python 套件都在容器內：

    ```sh
    just build    # 建立 image
    just test     # 單元測試
    just smoke    # BMv2 上的 CM Sketch 與 Python golden model 對照
    just mn 4     # Mininet CLI（1 台 BMv2 switch + 4 台 host）
    just shell    # 進入容器
    ```

    詳細說明見 [docs/dev-env.md](docs/dev-env.md)。
