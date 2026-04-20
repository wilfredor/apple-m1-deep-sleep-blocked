#!/usr/bin/env python3
"""E13: Test whether dashboard/pwrgate writes pass with alternate memory
attributes.

m1n1 creates shadow mappings for the whole phys-0 region with different
MAIR indices (per src/memory.c:486-489):

  0xc000000000 + phys -> Device-GRE
  0xd000000000 + phys -> Device-nGRE
  0xe000000000 + phys -> Device-nGnRnE (same as arm-io default)
  0xf000000000 + phys -> Device-nGnRE

Hypothesis: macOS kernel might map dashboard as Device-nGnRE or Normal-NC
and the fabric may accept writes only with specific memory types.
"""
import sys
sys.path.insert(0, "/home/wilfredor/m1n1/proxyclient")
from m1n1.setup import u, p


ATTR_ALIASES = [
    ("default (nGnRnE via arm-io)", 0x0000000000),
    ("Device-GRE    (+0xc00..)",    0xc000000000),
    ("Device-nGRE   (+0xd00..)",    0xd000000000),
    ("Device-nGnRnE (+0xe00..)",    0xe000000000),
    ("Device-nGnRE  (+0xf00..)",    0xf000000000),
]


def probe_addr(label, phys):
    print(f"\n== {label} @ phys {phys:#x} ==")
    old_via_default = p.read64(phys)
    print(f"  phys read: {old_via_default:#018x}")
    for attr_label, offset in ATTR_ALIASES:
        addr = phys + offset if offset else phys
        marker = 0xA5A5AAAAC0DEBEEF ^ (offset >> 4)
        try:
            pre = p.read64(addr)
        except Exception as e:
            print(f"  {attr_label:32s} read err: {e}")
            continue
        try:
            p.write64(addr, marker)
        except Exception as e:
            print(f"  {attr_label:32s} write err: {e}")
            continue
        post = p.read64(addr)
        phys_readback = p.read64(phys)
        status = "STUCK" if post == marker else "dropped"
        print(f"  {attr_label:32s} wrote={marker:#018x} rb_alias={post:#018x} rb_phys={phys_readback:#018x} -> {status}")
        if post == marker:
            # restore via same alias
            p.write64(addr, old_via_default)


def main():
    print("=== E13: memory-attribute alternate-alias write test ===\n")
    targets = [
        ("PMP_SRAM +0x70000 (writable ctrl)", 0x23b570000),
        ("pwrgate pg1 slot0",                 0x23b71c010),
        ("pwrgate pg0 slot0",                 0x23d29c010),
        ("dashboard base",                    0x23b850000),
        ("dashboard +0x10000 PTD",            0x23b860000),
        ("dashboard +0x10080",                0x23b860080),
    ]
    for label, addr in targets:
        probe_addr(label, addr)


if __name__ == "__main__":
    main()
