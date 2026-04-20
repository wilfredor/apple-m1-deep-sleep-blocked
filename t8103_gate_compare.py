#!/usr/bin/env python3
"""E4: compare pwrgate-reg writes vs dashboard writes from proxy.
Also scan ADT for any dapf nodes and dump small PMP reg blocks."""
import sys
import struct

sys.path.insert(0, "/home/wilfredor/m1n1/proxyclient")

from m1n1.setup import u, p


def write_probe(label, addr):
    try:
        old = p.read64(addr)
    except Exception as e:
        print(f"  {label:35s} @ {addr:#012x}  read FAIL: {e}")
        return "read_err"
    marker = 0xA5A5_1111_BEEF_DEAD ^ (addr & 0xFFFFFFFF)
    try:
        p.write64(addr, marker)
    except Exception as e:
        print(f"  {label:35s} @ {addr:#012x}  write exception: {e}")
        return "write_err"
    try:
        new = p.read64(addr)
    except Exception as e:
        print(f"  {label:35s} @ {addr:#012x}  rb FAIL: {e}")
        return "rb_err"
    status = "WRITABLE" if new == marker else ("PARTIAL" if new != old else "RO")
    print(f"  {label:35s} @ {addr:#012x} old={old:#018x} new={new:#018x} -> {status}")
    if status in ("WRITABLE", "PARTIAL"):
        try:
            p.write64(addr, old)
        except Exception:
            pass
    return status


def write_probe32(label, addr):
    try:
        old = p.read32(addr)
    except Exception as e:
        print(f"  {label:35s} @ {addr:#012x}  read FAIL: {e}")
        return "read_err"
    marker = 0xBEEFC0DE ^ (addr & 0xFFFF)
    try:
        p.write32(addr, marker)
    except Exception as e:
        print(f"  {label:35s} @ {addr:#012x}  write exception: {e}")
        return "write_err"
    try:
        new = p.read32(addr)
    except Exception as e:
        print(f"  {label:35s} @ {addr:#012x}  rb FAIL: {e}")
        return "rb_err"
    status = "WRITABLE" if new == marker else ("PARTIAL" if new != old else "RO")
    print(f"  {label:35s} @ {addr:#012x} old={old:#010x} new={new:#010x} -> {status}")
    if status in ("WRITABLE", "PARTIAL"):
        try:
            p.write32(addr, old)
        except Exception:
            pass
    return status


def main():
    print("== E4: write tests ==")

    print("\n-- pwrgate-regs (4 groups, u0 at each group base, 24B stride) --")
    pwrgate_groups = [
        ("mini-PMGR pg0 slot0", 0x23d29c010),
        ("main-PMGR pg1 slot0", 0x23b71c010),
        ("main-PMGR pg2 slot0", 0x23b71c310),
        ("main-PMGR pg3 slot0", 0x23b71c610),
        ("mini-PMGR pg0 slot5", 0x23d29c010 + 5 * 0x18),
        ("main-PMGR pg1 slot16", 0x23b71c010 + 16 * 0x18),
    ]
    for label, addr in pwrgate_groups:
        write_probe32(label, addr)

    print("\n-- pwrgate 64-bit writes (u0+u1 pair) --")
    for label, addr in pwrgate_groups[:3]:
        write_probe(label + " 64b", addr)

    print("\n-- PMP dashboard (reference — should all be RO) --")
    db = 0x23b850000
    write_probe32("dash +0x10000 (32b)", db + 0x10000)
    write_probe("dash +0x10000 (64b)", db + 0x10000)
    write_probe("dash +0x10080 (64b)", db + 0x10080)

    print("\n-- PMGR main MMIO scratch regions --")
    write_probe32("pmgr+0x8c000 (main base)", 0x23b78c000)
    write_probe32("pmgr+0xbc000", 0x23b7bc000)
    write_probe32("pmgr mini-base+0x74000", 0x23d2f4000)
    write_probe32("WDT scratch4 (known writable)", 0x23d2b0004)

    print("\n== Scan ADT for DAPF / filter / iommu-filter nodes ==")
    seen = set()
    for path in (
        "/arm-io", "/arm-io/dapf-instance-0", "/arm-io/dapf-instance-1",
        "/arm-io/dapf-instance-2", "/arm-io/dapf-instance-3",
        "/arm-io/dapf-instance-4", "/arm-io/pmp/iop-pmp-nub",
        "/arm-io/pmgr", "/arm-io/ddr-proxy-amap",
    ):
        try:
            n = u.adt[path]
            if id(n) in seen:
                continue
            seen.add(id(n))
            print(f"{path}: OK")
            filt = [k for k in dir(n)
                    if ("filter" in k.lower() or "dapf" in k.lower() or "policy" in k.lower())
                    and not k.startswith("_")]
            for k in filt:
                v = getattr(n, k, None)
                if isinstance(v, (bytes, bytearray)):
                    print(f"  {k}: {len(v)} bytes hex={v[:64].hex()}...")
                elif v is not None:
                    print(f"  {k}: {v!r}")
        except Exception as e:
            pass

    print("\n== dump /arm-io children matching dapf pattern ==")
    try:
        arm_io = u.adt["/arm-io"]
        children = [c for c in dir(arm_io) if "dapf" in c.lower() or "filter" in c.lower()]
        print(f"  matches via attr: {children}")
        for name in list(arm_io._children) if hasattr(arm_io, "_children") else []:
            if "dapf" in name.lower() or "filter" in name.lower():
                print(f"  adt-child: {name}")
    except Exception as e:
        print(f"  arm-io introspect err: {e}")

    print("\n== dump PMP reg[3..11] small regions (first 0x40 bytes each) ==")
    pmp = u.adt["/arm-io/pmp"]
    for i in range(3, 12):
        try:
            r = pmp.reg[i]
            addr = r.addr
            if 0 < addr < 0x100000000:
                addr |= 0x200000000
            if r.size == 0:
                continue
            print(f"  pmp reg[{i}] @ {addr:#x} size {r.size:#x}")
            hexbuf = []
            for off in range(0, min(0x40, r.size), 4):
                try:
                    v = p.read32(addr + off)
                    hexbuf.append(f"{v:08x}")
                except Exception as e:
                    hexbuf.append(f"ERR({e})")
                    break
            print("    " + " ".join(hexbuf[:16]))
        except Exception as e:
            print(f"  pmp reg[{i}] err: {e}")


if __name__ == "__main__":
    main()
