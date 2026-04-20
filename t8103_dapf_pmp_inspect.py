#!/usr/bin/env python3
"""Inspect the DAPF instance at 0x23b304000 — candidate gate for AP
writes to PMP dashboard/pwrgate.

m1n1's src/dapf.c writes 32-bit entries at base+0 (r0), +4 (r4),
+8 (start_lo), +c (start_hi), +10 (end_lo), +14 (end_hi), stride 0x40.

Each entry defines a range with enable/disable. If the dashboard range
0x23b850000..+0x200000 is NOT covered, writes may be dropped.
"""
import sys
sys.path.insert(0, "/home/wilfredor/m1n1/proxyclient")
from m1n1.setup import u, p

DAPF_BASES = [
    ("dapf-pmp (from pmap-io-ranges)", 0x23b304000),
]


def dump_slots(base):
    print(f"\n-- DAPF @ {base:#x} --")
    any_active = False
    for slot in range(16):
        off = base + slot * 0x40
        try:
            r0 = p.read32(off + 0x00)
            r4 = p.read32(off + 0x04)
            s_lo = p.read32(off + 0x08)
            s_hi = p.read32(off + 0x0c)
            e_lo = p.read32(off + 0x10)
            e_hi = p.read32(off + 0x14)
        except Exception as e:
            print(f"  slot {slot}: read err: {e}")
            break
        start = (s_hi << 32) | s_lo
        end = (e_hi << 32) | e_lo
        if r0 == 0 and start == 0 and end == 0 and r4 == 0:
            continue
        any_active = True
        print(f"  slot {slot:2d}: r0={r0:#010x} r4={r4:#010x} range={start:#014x}..{end:#014x} size={end-start:#x}")
    if not any_active:
        print("  (all slots zero)")


def main():
    print("=== DAPF-PMP inspect ===")
    for label, base in DAPF_BASES:
        print(f"\n{label}:")
        dump_slots(base)

    # Also peek at raw bytes 0x0..0x100 of the DAPF base
    base = DAPF_BASES[0][1]
    print(f"\n-- raw dump {base:#x}..+0x100 --")
    for row in range(0x20):
        off = row * 8
        try:
            lo = p.read32(base + off)
            hi = p.read32(base + off + 4)
        except Exception as e:
            print(f"  +{off:#x}: read err: {e}")
            break
        print(f"  +{off:#04x}: {lo:#010x} {hi:#010x}")

    # Check config from ADT
    print("\n-- ADT /arm-io/dart-pmp dapf-related properties --")
    try:
        n = u.adt["/arm-io/dart-pmp"]
        for attr in dir(n):
            if "filter" in attr.lower() or "dapf" in attr.lower():
                v = getattr(n, attr, None)
                if v is None:
                    continue
                if isinstance(v, (bytes, bytearray)):
                    print(f"  {attr}: {len(v)} bytes, first 64 hex: {v[:64].hex()}")
                else:
                    print(f"  {attr}: {v!r}")
    except Exception as e:
        print(f"  dart-pmp lookup err: {e}")


if __name__ == "__main__":
    main()
