"""Turn campus packet captures into a GreenMANA traffic trace (5-minute OD matrices).

Two input modes:
  A) one or more packet CSVs already exported with tshark  (--packets a.csv b.csv ...)
  B) a folder of .pcap/.pcapng files; tshark is called on each file (--pcap-dir DIR)

Only aggregates leave this script: (5-min step, source node, destination node,
class, Gb/s). IP addresses are mapped to topology nodes with a longest-prefix
match and are never written out.

prefix map (CSV):           DSCP -> class
  prefix,node                 EF 46, CS5 40, AF41-43 (34,36,38)  -> 0 critical
  10.10.0.0/16,Engineering    AF21-33 (18..30), CS3 24, CS4 32  -> 1 interactive
  10.20.0.0/16,Dorms          everything else                   -> 2 best effort
  0.0.0.0/0,Border            (catch-all: the Internet / everything off campus)

Examples (PowerShell, project root, venv active):
  python tools\\pcap_to_trace.py --pcap-dir D:\\captures --map data\\prefix_map.csv --out data\\campus_trace.csv
  python tools\\pcap_to_trace.py --packets data\\packets.csv --map data\\prefix_map.csv --out data\\campus_trace.csv

Options: --scale multiplies all rates (state the value in the paper);
         --class-from-port uses well-known ports when DSCP is not set (see PORT_CLASS).
"""
import argparse
import ipaddress
import subprocess
import sys
from pathlib import Path

import numpy as np
import pandas as pd

CRIT_DSCP = {46, 40, 34, 36, 38}
INTER_DSCP = {18, 20, 22, 26, 28, 30, 24, 32}
# fallback when DSCP is 0 everywhere (common on campus networks)
PORT_CLASS = {  # port -> class
    3478: 0, 3479: 0, 3480: 0, 3481: 0, 8801: 0, 8802: 0,   # STUN/TURN, Zoom media (telehealth/teaching)
    5060: 0, 5061: 0,                                       # SIP voice
    22: 1, 53: 1, 443: 1, 80: 1, 3389: 1,                   # interactive / web
}
FIELDS = ["frame.time_epoch", "ip.src", "ip.dst", "frame.len", "ip.dsfield.dscp",
          "tcp.srcport", "tcp.dstport", "udp.srcport", "udp.dstport"]
STEP_S = 300


class PrefixMap:
    def __init__(self, path, default=None):
        pm = pd.read_csv(path)
        self.nets = sorted(((ipaddress.ip_network(p.strip(), strict=False), n.strip())
                            for p, n in zip(pm.prefix, pm.node)),
                           key=lambda x: -x[0].prefixlen)          # longest prefix first
        self.default = default
        self.cache = {}

    def __call__(self, ip):
        if ip in self.cache:
            return self.cache[ip]
        node = self.default
        try:
            addr = ipaddress.ip_address(str(ip).split(",")[0])
            for net, n in self.nets:
                if addr.version == net.version and addr in net:
                    node = n
                    break
        except ValueError:
            node = None
        self.cache[ip] = node
        return node


def classify(chunk, use_ports):
    raw = chunk["ip.dsfield.dscp"] if "ip.dsfield.dscp" in chunk else pd.Series(0, index=chunk.index)
    dscp = pd.to_numeric(raw, errors="coerce").fillna(0).astype(int)
    cls = np.where(dscp.isin(CRIT_DSCP), 0, np.where(dscp.isin(INTER_DSCP), 1, 2))
    if use_ports:
        ports = [c for c in ["tcp.srcport", "tcp.dstport", "udp.srcport", "udp.dstport"] if c in chunk]
        pc = np.full(len(chunk), 2)
        for c in ports:
            p = pd.to_numeric(chunk[c], errors="coerce").fillna(-1).astype(int).map(PORT_CLASS)
            pc = np.minimum(pc, p.fillna(2).to_numpy().astype(int))
        cls = np.where(dscp.to_numpy() > 0, cls, pc)
    return cls


def aggregate(chunk, pmap, use_ports):
    chunk = chunk.dropna(subset=["ip.src", "ip.dst"])
    if chunk.empty:
        return None
    s = chunk["ip.src"].map(pmap)
    d = chunk["ip.dst"].map(pmap)
    out = pd.DataFrame({
        "bin": (pd.to_numeric(chunk["frame.time_epoch"], errors="coerce") // STEP_S),
        "src": s, "dst": d,
        "cls": classify(chunk, use_ports),
        "bytes": pd.to_numeric(chunk["frame.len"], errors="coerce"),
    }).dropna()
    out = out[out.src != out.dst]
    return out.groupby(["bin", "src", "dst", "cls"])["bytes"].sum()


def iter_csv(paths):
    for p in paths:
        for ch in pd.read_csv(p, chunksize=1_000_000, dtype=str, on_bad_lines="skip"):
            yield p, ch


def iter_pcaps(folder, tshark):
    files = sorted([*Path(folder).glob("*.pcap"), *Path(folder).glob("*.pcapng")])
    if not files:
        sys.exit(f"no .pcap/.pcapng files in {folder}")
    for f in files:
        cmd = [tshark, "-r", str(f), "-Y", "ip", "-T", "fields", "-E", "header=y",
               "-E", "separator=,", "-E", "occurrence=f"]
        for fld in FIELDS:
            cmd += ["-e", fld]
        proc = subprocess.Popen(cmd, stdout=subprocess.PIPE, stderr=subprocess.DEVNULL, text=True)
        for ch in pd.read_csv(proc.stdout, chunksize=1_000_000, dtype=str, on_bad_lines="skip"):
            yield f, ch
        proc.wait()


def main():
    ap = argparse.ArgumentParser()
    g = ap.add_mutually_exclusive_group(required=True)
    g.add_argument("--packets", nargs="+", help="tshark CSV export(s)")
    g.add_argument("--pcap-dir", help="folder with .pcap/.pcapng files")
    ap.add_argument("--tshark", default=r"C:\Program Files\Wireshark\tshark.exe")
    ap.add_argument("--map", required=True, help="prefix,node CSV")
    ap.add_argument("--default-node", default=None,
                    help="node for addresses matching no prefix (default: drop them)")
    ap.add_argument("--class-from-port", action="store_true")
    ap.add_argument("--scale", type=float, default=1.0)
    ap.add_argument("--utc-offset", type=float, default=-7.0,
                    help="local time zone offset (h); step 0 is aligned to local midnight (UNM: -7, or -6 in summer)")
    ap.add_argument("--out", required=True)
    a = ap.parse_args()

    pmap = PrefixMap(a.map, a.default_node)
    src = iter_csv(a.packets) if a.packets else iter_pcaps(a.pcap_dir, a.tshark)
    total = None
    last = None
    for name, ch in src:
        if name != last:
            print("processing", name, flush=True)
            last = name
        part = aggregate(ch, pmap, a.class_from_port)
        if part is not None:
            total = part if total is None else total.add(part, fill_value=0)
    if total is None:
        sys.exit("no IP packets matched the prefix map")
    df = total.reset_index()
    day = 86400 // STEP_S
    off = int(round(a.utc_offset * 3600 / STEP_S))
    b0 = ((df["bin"].min() + off) // day) * day - off   # local midnight before the first packet
    df["step"] = (df["bin"] - b0).astype(int)
    df["gbps"] = df["bytes"] * 8 / STEP_S / 1e9 * a.scale
    df["cls"] = df["cls"].astype(int)
    df[["step", "src", "dst", "cls", "gbps"]].sort_values("step").to_csv(a.out, index=False)
    days = (df.step.max() + 1) / 288
    start = pd.to_datetime((b0 + off) * STEP_S, unit="s")
    print(f"wrote {a.out}: {days:.1f} days starting {start} local time, "
          f"{df[['src', 'dst']].drop_duplicates().shape[0]} node pairs, scale={a.scale}")
    share = df.groupby("cls").gbps.sum() / df.gbps.sum()
    print("class shares (0=critical,1=interactive,2=best effort):", share.round(3).to_dict())
    if days < 11:
        print(f"WARNING: {days:.1f} days < 11 days needed for --train-days 7 --test-days 3 "
              f"(minimum possible: 5 days with --train-days 3 --test-days 1)")


if __name__ == "__main__":
    main()
