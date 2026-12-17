#!/usr/bin/env python3
"""下載 MAWI samplepoint-F 的每日 trace（YYYYMMDD1400.pcap.gz）的前 N 個封包，存成乾淨的 pcap。

只用標準庫，在主機上執行（容器以 --network none 啟動，無法連網）。串流解壓，讀滿 N 個封包就中斷連線，
所以不會下載整個 7 GB 的檔案。

    python3 scripts/fetch_mawi.py 20240115                 # data/mawi_20240115.pcap，前 200 萬個封包
    python3 scripts/fetch_mawi.py 20240115 20240116 -n 1000000
"""

from __future__ import annotations

import argparse
import struct
import sys
import urllib.request
import zlib
from pathlib import Path

BASE = "https://mawi.wide.ad.jp/mawi/samplepoint-{point}/{year}/{date}{time}.pcap.gz"
MAGICS = {b"\xd4\xc3\xb2\xa1": "<", b"\xa1\xb2\xc3\xd4": ">", b"\x4d\x3c\xb2\xa1": "<", b"\xa1\xb2\x3c\x4d": ">"}


class GzStream:
    """把 HTTP 回應即時解壓成位元組串流，read(n) 回傳剛好 n 個位元組（不足代表檔案結束）。"""

    def __init__(self, resp):
        self.resp, self.buf = resp, bytearray()
        self.dec = zlib.decompressobj(16 + zlib.MAX_WBITS)

    def read(self, n: int) -> bytes:
        while len(self.buf) < n:
            chunk = self.resp.read(1 << 20)
            if not chunk:
                break
            self.buf += self.dec.decompress(chunk)
        out, self.buf = bytes(self.buf[:n]), self.buf[n:]
        return out


def fetch(date: str, packets: int, out: Path, point: str = "F", time: str = "1400") -> int:
    url = BASE.format(point=point, year=date[:4], date=date, time=time)
    print(f"GET {url}", file=sys.stderr)
    with urllib.request.urlopen(url, timeout=60) as resp:
        src = GzStream(resp)
        hdr = src.read(24)
        endian = MAGICS.get(hdr[:4])
        if len(hdr) < 24 or endian is None:
            raise RuntimeError("不是 pcap 檔（magic 不符）")
        out.parent.mkdir(parents=True, exist_ok=True)
        n = 0
        with open(out, "wb") as f:
            f.write(hdr)
            while n < packets:
                rec = src.read(16)
                if len(rec) < 16:
                    break
                incl = struct.unpack(endian + "IIII", rec)[2]
                body = src.read(incl)
                if len(body) < incl:  # 檔尾被截斷的封包：丟棄
                    break
                f.write(rec + body)
                n += 1
                if n % 500_000 == 0:
                    print(f"  {n} packets", file=sys.stderr)
    return n


def main() -> None:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("dates", nargs="+", help="YYYYMMDD（每日 trace 在 14:00 JST 開始）")
    ap.add_argument("-n", "--packets", type=int, default=2_000_000, help="每個檔案取前幾個封包（含非 IPv4）")
    ap.add_argument("--point", default="F", help="samplepoint（預設 F）")
    ap.add_argument("--out-dir", type=Path, default=Path(__file__).resolve().parents[1] / "data")
    ap.add_argument("--force", action="store_true", help="已存在也重新下載")
    args = ap.parse_args()
    for d in args.dates:
        out = args.out_dir / f"mawi_{args.point}_{d}.pcap"
        if out.exists() and not args.force:
            print(f"skip {out}（已存在）")
            continue
        n = fetch(d, args.packets, out, args.point)
        print(f"wrote {out}: {n} packets, {out.stat().st_size / 1e6:.1f} MB")


if __name__ == "__main__":
    main()
