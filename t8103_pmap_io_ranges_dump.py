#!/usr/bin/env python3
"""Dump /defaults/pmap-io-ranges — the ADT allow-list of MMIO regions
with their memory-attribute flags. Per m1n1's memory.c:

  ranges[0..1] = addr (u64)
  ranges[2..3] = size (u64)
  ranges[4]    = flags (u32, top nibble matters)
  ranges[5]    = tag/name? (u32, unknown)

Expected:
  (flags >> 28) == 8    -> Device-nGnRE
  flags == 0x60004016   -> Normal-NC
  other                 -> NOT mapped by m1n1

Hypothesis: dashboard 0x23b850000 may sit in a range whose flags are
*neither* of the above, so m1n1 doesn't remap it with the attributes
macOS uses. A wrong memory-type mapping may cause the fabric to silently
drop writes.
"""
import sys
import struct
sys.path.insert(0, "/home/wilfredor/m1n1/proxyclient")
from m1n1.setup import u


def main():
    try:
        defs = u.adt["/defaults"]
    except Exception as e:
        print(f"/defaults not found: {e}")
        return
    raw = getattr(defs, "pmap-io-ranges", None)
    if raw is None:
        # attr names can be dashed → underscored
        raw = getattr(defs, "pmap_io_ranges", None)
    if raw is None:
        print("pmap-io-ranges property not found on /defaults")
        print("attrs:", [k for k in dir(defs) if not k.startswith("_")])
        return
    print(f"pmap-io-ranges: {len(raw)} entries")
    print()

    def classify(flags):
        top = flags >> 28
        if flags == 0x60004016:
            return "Normal-NC"
        if top == 8:
            return "Device-nGnRE"
        if top == 4:
            return "Device-GRE?"
        if top == 1:
            return "Normal-WB?"
        return f"unknown(top={top:x})"

    TARGET_ADDRS = {
        0x23b850000: "PMP dashboard",
        0x23b71c000: "pwrgate pg1",
        0x23b71c300: "pwrgate pg2",
        0x23b71c600: "pwrgate pg3",
        0x23d29c000: "pwrgate pg0",
        0x23b700000: "PMGR main",
        0x23bc00000: "PMP mailbox",
        0x23b500000: "PMP SRAM",
    }

    print(f"{'addr':>12s}  {'size':>9s}  {'flags':>10s}  {'name':>10s}  class            target")
    for entry in raw:
        addr = entry.addr
        size = entry.size
        flags = entry.flags
        name = entry.name
        cls = classify(flags)
        note = ""
        for tgt_addr, tgt_name in TARGET_ADDRS.items():
            if addr <= tgt_addr < addr + size:
                note = f"  <-- contains {tgt_name} ({tgt_addr:#x})"
                break
        print(f"  {addr:#012x}  {size:#9x}  {flags:#010x}  {name!r:>10s}  {cls:<16s}{note}")


if __name__ == "__main__":
    main()
