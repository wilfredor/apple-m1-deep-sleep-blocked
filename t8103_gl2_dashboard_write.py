#!/usr/bin/env python3
"""E6: Test whether dashboard writes pass from GL2 (Guarded EL2) context.

Hypothesis: macOS kernel issues PMP dashboard writes from GL2 (where SPTM
runs trusted operations). Writes from regular EL2 (m1n1 proxy's normal
context) are silently dropped by the AID/SPRR/bus filter.

Approach: use m1n1 proxyclient's `u.exec(..., call=p.gl2_call)` to run a
tiny `str x1, [x0]` payload inside GL2. Compare readback against the
same write issued from plain `p.write64`.
"""
import sys
sys.path.insert(0, "/home/wilfredor/m1n1/proxyclient")

from m1n1.setup import u, p


DASHBOARD = 0x23b850000
PTD_ENTRY = DASHBOARD + 0x10000
PWR_SLOT  = 0x23b71c010
PMP_SRAM_DATA = 0x23b570000  # known writable even from EL2


def do_test(label, addr):
    old = p.read64(addr)
    marker = (0xBEEF0000_DEAD0000 ^ (addr & 0xFFFFFFFF)) & 0xFFFFFFFFFFFFFFFF
    print(f"\n-- {label} @ {addr:#012x} --")
    print(f"  initial read:   {old:#018x}")

    # 1) baseline: plain EL2 write
    p.write64(addr, marker)
    rb_el2 = p.read64(addr)
    print(f"  EL2 write {marker:#018x} -> readback {rb_el2:#018x}  "
          f"{'STUCK' if rb_el2 == marker else 'dropped'}")
    if rb_el2 == marker:
        p.write64(addr, old)

    # 2) GL2 write via u.exec
    try:
        u.exec("str x1, [x0]", r0=addr, r1=marker, call=p.gl2_call,
               ignore_exceptions=True)
    except Exception as e:
        print(f"  GL2 exec raised: {e!r}")
        return
    rb_gl2 = p.read64(addr)
    print(f"  GL2 write {marker:#018x} -> readback {rb_gl2:#018x}  "
          f"{'STUCK' if rb_gl2 == marker else 'dropped'}")
    if rb_gl2 == marker:
        p.write64(addr, old)
        return

    # 3) GL1 write via u.exec
    try:
        u.exec("str x1, [x0]", r0=addr, r1=marker, call=p.gl1_call,
               ignore_exceptions=True)
    except Exception as e:
        print(f"  GL1 exec raised: {e!r}")
        return
    rb_gl1 = p.read64(addr)
    print(f"  GL1 write {marker:#018x} -> readback {rb_gl1:#018x}  "
          f"{'STUCK' if rb_gl1 == marker else 'dropped'}")
    if rb_gl1 == marker:
        p.write64(addr, old)
        return

    # 4) EL1 (non-guarded) write via u.exec
    try:
        u.exec("str x1, [x0]", r0=addr, r1=marker, call=p.el1_call,
               ignore_exceptions=True)
    except Exception as e:
        print(f"  EL1 exec raised: {e!r}")
        return
    rb_el1 = p.read64(addr)
    print(f"  EL1 write {marker:#018x} -> readback {rb_el1:#018x}  "
          f"{'STUCK' if rb_el1 == marker else 'dropped'}")
    if rb_el1 == marker:
        p.write64(addr, old)


def main():
    print("=== E6: dashboard write from GL2 / GL1 / EL1 ===\n")
    for label, addr in [
        ("PMP_SRAM +0x70000 (known writable)", PMP_SRAM_DATA),
        ("pwrgate pg1 slot0 (RO from EL2)",    PWR_SLOT),
        ("dashboard base (RO from EL2)",       DASHBOARD),
        ("dashboard +0x10000 PTD entry",       PTD_ENTRY),
    ]:
        do_test(label, addr)


if __name__ == "__main__":
    main()
