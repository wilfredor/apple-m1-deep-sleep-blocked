#!/usr/bin/env python3
"""Probe Apple-specific lockdown / security-relevant sysregs to see if
any control the MMIO write gate on PMP regions.

Key suspects:
  SYS_IMP_APL_SPR_LOCKDOWN_EL2 = s3_4_c15_c0_5
  SYS_IMP_APL_SPR_LOCKDOWN_EL1 = s3_4_c15_c0_6
  SYS_IMP_APL_SPRR_CONFIG_EL1  = s3_6_c15_c1_0 (has LOCK_CONFIG/PERM bits)
  SYS_IMP_APL_ACC_OVRD         = s3_5_c15_c6_0 (ACC_OVRD_*)
  SYS_IMP_APL_LSU_ERR_STS      = s3_3_c15_c0_0
  SYS_IMP_APL_MMU_ERR_STS      = s3_6_c15_c0_0
  SYS_IMP_APL_ACTLR_EL1        = s3_0_c15_c2_4  (Apple actlr bits)
  SYS_IMP_APL_GXF_CONFIG_EL1   = s3_6_c15_c1_1
  SYS_IMP_APL_GXF_STATUS_EL1   = s3_6_c15_c1_2
"""
import sys
sys.path.insert(0, "/home/wilfredor/m1n1/proxyclient")
from m1n1.setup import u, p

REGS = [
    ("SPR_LOCKDOWN_EL2",  "s3_4_c15_c0_5"),
    ("SPR_LOCKDOWN_EL1",  "s3_4_c15_c0_6"),
    ("SPRR_CONFIG_EL1",   "s3_6_c15_c1_0"),
    ("SPRR_PERM_EL0",     "s3_6_c15_c1_5"),
    ("SPRR_PERM_EL1",     "s3_6_c15_c1_6"),
    ("SPRR_PPERM_EL1",    "s3_6_c15_c1_5"),
    ("GXF_CONFIG_EL1",    "s3_6_c15_c1_1"),
    ("GXF_STATUS_EL1",    "s3_6_c15_c1_2"),
    ("GXF_ENTRY_EL1",     "s3_6_c15_c1_3"),
    ("GXF_ABORT_EL1",     "s3_6_c15_c1_4"),
    ("LSU_ERR_STS",       "s3_3_c15_c0_0"),
    ("MMU_ERR_STS",       "s3_6_c15_c0_0"),
    ("ACC_OVRD",          "s3_5_c15_c6_0"),
    ("ACTLR_EL1_apple",   "s3_0_c15_c2_4"),
    ("HID0",              "s3_0_c15_c0_0"),
    ("HID4",              "s3_0_c15_c4_0"),
    # Lesser-known ones
    ("s3_4_c15_c1_0",     "s3_4_c15_c1_0"),
    ("s3_4_c15_c1_1",     "s3_4_c15_c1_1"),
    ("s3_4_c15_c10_5",    "s3_4_c15_c10_5"),
    ("s3_4_c15_c10_6",    "s3_4_c15_c10_6"),
    ("s3_4_c15_c11_0",    "s3_4_c15_c11_0"),
    ("s3_4_c15_c11_1",    "s3_4_c15_c11_1"),
    ("s3_6_c15_c0_4",     "s3_6_c15_c0_4"),
]


def read_reg(name, enc):
    try:
        v = u.mrs(enc)
        return v
    except Exception as e:
        return f"ERR: {e}"


def main():
    print("=== SPR lockdown + security sysreg probe ===\n")
    for name, enc in REGS:
        v = read_reg(name, enc)
        if isinstance(v, int):
            print(f"  {name:24s} ({enc})  = {v:#018x}")
        else:
            print(f"  {name:24s} ({enc})  = {v}")


if __name__ == "__main__":
    main()
