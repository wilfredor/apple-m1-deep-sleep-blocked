#!/usr/bin/env python3
"""Probe which regions of PMP SRAM / dashboard accept AP writes.

Runs after t8103_pmp_start.py has brought up PMP endpoint. Tests writes to
PMP SRAM base, dashboard base, dashboard+offsets, PMP sub-ranges. Classifies
each as:
  - read_only:    read ok, write silently dropped
  - writable:     write + readback match
  - read_error:   MMIO read faults

Goal: distinguish region-specific dashboard gating from global PMP-block gate.
"""
import argparse
import sys

sys.path.insert(0, "/home/wilfredor/m1n1/proxyclient")
sys.path.insert(0, "/mnt/c/Users/User/src/m1-deepsleep")

from m1n1.setup import u, p
from t8103_pmp import dashboard_base, init_pmp


def probe(label, addr):
    try:
        old = p.read64(addr)
    except Exception as e:
        print(f"  {label:40s} @ {addr:#012x}  read FAIL: {e}")
        return "read_error"
    marker = 0xA5A5_1111_BEEF_DEAD ^ (addr & 0xFFFFFFFF)
    try:
        p.write64(addr, marker)
    except Exception as e:
        print(f"  {label:40s} @ {addr:#012x}  write FAIL: {e}")
        return "write_error"
    try:
        new = p.read64(addr)
    except Exception as e:
        print(f"  {label:40s} @ {addr:#012x}  rb FAIL: {e}")
        return "rb_error"
    status = "writable" if new == marker else "read_only"
    print(f"  {label:40s} @ {addr:#012x}  old={old:#018x}  wr={marker:#018x}  rb={new:#018x}  -> {status}")
    if status == "writable":
        try:
            p.write64(addr, old)
        except Exception:
            pass
    return status


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--skip-pmp-init", action="store_true",
                    help="do not run init_pmp (assume already done)")
    ap.add_argument("--verbose", type=int, default=2)
    args = ap.parse_args()

    if not args.skip_pmp_init:
        print("Bringing up PMP endpoint...")
        init_pmp(u, p, verbose=args.verbose, dump_shmem=False)

    db_base = dashboard_base(u)
    pmp_sram = 0x23b500000
    pmp_mailbox = 0x23bc00000

    print()
    print(f"Dashboard base: {db_base:#x}")
    print(f"PMP SRAM base:  {pmp_sram:#x}")
    print(f"PMP mailbox:    {pmp_mailbox:#x}")
    print()
    print("=== Gate probe (values restored when writable) ===")

    targets = [
        ("pmp_sram_base",            pmp_sram + 0x00000),
        ("pmp_sram + 0x1000",        pmp_sram + 0x01000),
        ("pmp_sram + 0x10000",       pmp_sram + 0x10000),
        ("pmp_sram + 0x70000",       pmp_sram + 0x70000),
        ("dashboard_base",           db_base + 0x00000),
        ("dashboard + 0x8",          db_base + 0x00008),
        ("dashboard + 0x1000",       db_base + 0x01000),
        ("dashboard + 0xF000",       db_base + 0x0F000),
        ("dashboard + 0x10000 (PTD)", db_base + 0x10000),
        ("dashboard + 0x10008",      db_base + 0x10008),
        ("dashboard + 0x20000",      db_base + 0x20000),
        ("dashboard + 0x100000",     db_base + 0x100000),
        ("dashboard + 0x1F0000",     db_base + 0x1F0000),
        ("pmp_mailbox_base",         pmp_mailbox + 0x0),
        ("pmp_mailbox + 0x4150",     pmp_mailbox + 0x4150),
    ]

    tally = {"writable": 0, "read_only": 0, "read_error": 0, "write_error": 0, "rb_error": 0}
    for label, addr in targets:
        st = probe(label, addr)
        tally[st] = tally.get(st, 0) + 1

    print()
    print("Summary:", tally)


if __name__ == "__main__":
    main()
