#!/usr/bin/env python3
"""Probe AMCC (Apple Memory Cache Controller) on T8103.

Key registers per XNU AMCC.h:
  rMCCGEN        = 0x780
  rRORGNBASEADDR = 0x7e4
  rRORGNENDADDR  = 0x7e8
  rRORGNLOCK     = 0x7ec

T8103 has 4 planes stride 0x40000. Look per-plane and for the global
instance.
"""
import sys
sys.path.insert(0, "/home/wilfredor/m1n1/proxyclient")
from m1n1.setup import u, p


def main():
    try:
        n = u.adt["/arm-io/mcc"]
    except Exception as e:
        print(f"/arm-io/mcc not found: {e}")
        return

    try:
        compat = list(n.compatible)
        print(f"compatible: {compat}")
    except Exception:
        pass

    try:
        for i, r in enumerate(n.reg):
            addr = r.addr
            if addr and addr < 0x100000000:
                addr |= 0x200000000
            print(f"  reg[{i}] = {addr:#x} size {r.size:#x}")
    except Exception as e:
        print(f"reg parse err: {e}")

    # Try reading AMCC registers from each reg[i] as plane base
    REGS = [
        ("MCCGEN",          0x780),
        ("RORGNBASEADDR",   0x7e4),
        ("RORGNENDADDR",    0x7e8),
        ("RORGNLOCK",       0x7ec),
        # TrustZone (from m1n1 mcc.c)
        ("TZ0_START",       0x6a0),
        ("TZ0_END",         0x6a4),
        ("TZ0_ENABLE",      0x6a8),
        ("TZ1_START",       0x6b0),
        ("TZ1_END",         0x6b4),
        ("TZ1_ENABLE",      0x6b8),
    ]

    print("\n=== Probe AMCC regs at each reg[] base + plane offset ===")
    for i, r in enumerate(n.reg):
        base = r.addr
        if base and base < 0x100000000:
            base |= 0x200000000
        if r.size == 0:
            continue
        # for each T8103 plane at stride 0x40000
        for plane in range(4):
            pbase = base + plane * 0x40000
            if pbase + 0x800 >= base + r.size:
                break
            print(f"\n-- reg[{i}] plane{plane} base {pbase:#x} --")
            for name, off in REGS:
                try:
                    v = p.read32(pbase + off)
                    print(f"   +{off:#05x}  {name:15s} = {v:#010x}")
                except Exception as e:
                    print(f"   +{off:#05x}  {name:15s} read err: {e}")
                    break


if __name__ == "__main__":
    main()
