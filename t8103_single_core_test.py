#!/usr/bin/env python3
# SPDX-License-Identifier: MIT
"""
T8103 (M1) Single-Core Deep Sleep Wake Test
============================================
Puts ONE secondary core into deep sleep, then wakes it via PMGR.
Primary core stays alive — proves trampoline + PMGR wake mechanism work.

NOTE: This test does NOT validate UART clock-gating theory because:
  - Primary core remains alive, all peripherals stay powered
  - No SMC MBSE sequence, no PMGR domain gating
  - This only proves what m1n1's smp_start_cpu() already does

Run from m1n1 proxy: python3 t8103_single_core_test.py
"""
import sys, pathlib, time, struct
sys.path.append(str(pathlib.Path(__file__).resolve().parents[1]))

from m1n1.setup import *
from m1n1 import asm

# ============================================================
# Configuration
# ============================================================
TARGET_CPU = 1              # CPU index to test (1 = second E-core)
CPU_START_OFF = 0x54000     # T8103 PMGR CPU start offset

# ============================================================
# Discover addresses from ADT
# ============================================================
print("=== T8103 Single-Core Deep Sleep Wake Test ===\n")

pmgr_base = u.adt["/arm-io/pmgr"].get_reg(0)[0]
cpu_start_base = pmgr_base + CPU_START_OFF
print(f"PMGR base:      {pmgr_base:#x}")
print(f"CPU start base:  {cpu_start_base:#x}")

# Find UART from ADT
try:
    uart_base = u.adt["/arm-io/uart0"].get_reg(0)[0]
except:
    uart_base = 0x235200000  # T8103 fallback
print(f"UART base:       {uart_base:#x}")

# Get SMC base
smc_base = u.adt["/arm-io/smc"].get_reg(0)[0]
print(f"SMC base:        {smc_base:#x}")

# ============================================================
# Initialize cores
# ============================================================
print("\nStarting secondaries...")
p.smp_start_secondaries()
time.sleep(0.5)

# Read target CPU info from ADT
cpus = list(u.adt["/cpus"])
target = cpus[TARGET_CPU]
# ADT CPU reg field encodes core/cluster/die
target_reg = target.reg
if hasattr(target, 'cpu_id'):
    target_reg = target.cpu_id

# Extract cluster/core from CPU index
# T8103: cpus 0-3 = cluster 0 (Icestorm), cpus 4-7 = cluster 1 (Firestorm)
if TARGET_CPU < 4:
    cluster = 0
    core = TARGET_CPU
else:
    cluster = 1
    core = TARGET_CPU - 4

print(f"Target: CPU {TARGET_CPU} (cluster {cluster}, core {core})")

# Get RVBAR MMIO register address for target core
rvbar_mmio = target.cpu_impl_reg[0]
print(f"RVBAR MMIO addr: {rvbar_mmio:#x}")
# NOTE: Don't read RVBAR to get trampoline address — it contains control bits.
# Instead, allocate memory and write that address TO RVBAR.

# ============================================================
# Allocate shared memory for wake detection and trampoline
# ============================================================
flag_addr = u.malloc(0x1000)
p.write64(flag_addr, 0)
print(f"Wake flag addr:  {flag_addr:#x}")

# Allocate 2KB-aligned memory for trampoline (RVBAR requires alignment)
trampoline_buf = u.malloc(0x2000)
# Align up to 2KB boundary
rvbar_value = (trampoline_buf + 0x7FF) & ~0x7FF
print(f"Trampoline addr: {rvbar_value:#x} (2KB-aligned)")

# ============================================================
# Build trampoline (runs at RVBAR after deep sleep wake)
#
# State on entry: MMU off, caches cold, all GPRs undefined, EL2
#
# NOTE: In this single-core test, primary stays alive and all
# peripherals are powered. UART writes should work directly.
# No SError expected because nothing is clock-gated.
# ============================================================

# Split addresses into 16-bit chunks for movk
def addr_movk(name, addr):
    """Generate mov/movk sequence for 48-bit address."""
    lines = []
    lines.append(f"    mov {name}, #0x{addr & 0xFFFF:04x}")
    if (addr >> 16) & 0xFFFF:
        lines.append(f"    movk {name}, #0x{(addr >> 16) & 0xFFFF:04x}, lsl #16")
    if (addr >> 32) & 0xFFFF:
        lines.append(f"    movk {name}, #0x{(addr >> 32) & 0xFFFF:04x}, lsl #32")
    return '\n'.join(lines)

trampoline_asm = f"""
trampoline:
    // ---- Write "WAKE" to UART ----
    // Safe here: primary core alive, all peripherals powered.
{addr_movk('x1', uart_base)}

    mov x0, #0x57       // 'W'
    str w0, [x1, #0x20]
    mov x0, #0x41       // 'A'
    str w0, [x1, #0x20]
    mov x0, #0x4B       // 'K'
    str w0, [x1, #0x20]
    mov x0, #0x45       // 'E'
    str w0, [x1, #0x20]
    mov x0, #0x0A       // newline
    str w0, [x1, #0x20]

    // ---- Set magic flag in DRAM ----
{addr_movk('x2', flag_addr)}

    mov x3, #0xBEEF
    movk x3, #0xDEAD, lsl #16
    movk x3, #0xCAFE, lsl #32
    str x3, [x2]

    // Clean flag to DRAM (dc cvac to Point of Coherency)
    dc cvac, x2
    dsb sy

    // ---- Infinite loop (LR is garbage after reset — NEVER ret) ----
1:
    wfe
    b 1b
"""

trampoline = asm.ARMAsm(trampoline_asm, rvbar_value)
print(f"\nTrampoline: {len(trampoline.data)} bytes at {rvbar_value:#x}")

# ============================================================
# Write trampoline to allocated memory
# ============================================================
print("Writing trampoline...")
iface.writemem(rvbar_value, trampoline.data)

# Cache maintenance: flush to DRAM and invalidate icache
p.dc_cvau(rvbar_value, len(trampoline.data))
p.ic_ivau(rvbar_value, len(trampoline.data))

# Verify write
verify = iface.readmem(rvbar_value, len(trampoline.data))
if verify == trampoline.data:
    print("Trampoline verified OK")
else:
    print("ERROR: Trampoline verification failed!")
    for i in range(0, len(trampoline.data), 4):
        expected = struct.unpack_from('<I', trampoline.data, i)[0]
        actual = struct.unpack_from('<I', verify, i)[0]
        if expected != actual:
            print(f"  Mismatch at +{i:#x}: expected {expected:#010x}, got {actual:#010x}")
    sys.exit(1)

# Set RVBAR to point to our trampoline
print(f"Setting RVBAR @ {rvbar_mmio:#x} = {rvbar_value:#x}")
p.write64(rvbar_mmio, rvbar_value)

# ============================================================
# Put target core into deep sleep
# Replicates cpu_sleep(true) SLEEP_GLOBAL mode from m1n1
# ============================================================
sleep_code = asm.ARMAsm("""
#define SYS_IMP_APL_ACC_OVRD s3_5_c15_c6_0
#define SYS_IMP_APL_CYC_OVRD s3_5_c15_c5_0

cpu_deep_sleep:
    // Configure ACC_OVRD for deep sleep (SLEEP_GLOBAL mode)
    mrs x1, SYS_IMP_APL_ACC_OVRD

    // PWR_DN_SRM(3): bits [14:13] = 0b11
    orr x1, x1, #(3 << 13)
    // DIS_L2_FLUSH_ACC_SLEEP(2): bits [16:15] = 0b10
    bic x1, x1, #(3 << 15)
    orr x1, x1, #(2 << 15)
    // TRAIN_DOWN_LINK(3): bits [18:17] = 0b11
    orr x1, x1, #(3 << 17)
    // POWER_DOWN_CPM(3): bits [26:25] = 0b11
    orr x1, x1, #(3 << 25)
    // DISABLE_PIO_ON_WFI_CPU: bit 32
    orr x1, x1, #(1 << 32)
    // DEEP_SLEEP: bit 34
    orr x1, x1, #(1 << 34)

    msr SYS_IMP_APL_ACC_OVRD, x1

    // Configure CYC_OVRD
    mrs x1, SYS_IMP_APL_CYC_OVRD
    // WFI_MODE(3): bits [25:24] = 0b11
    orr x1, x1, #(3 << 24)
    // DISABLE_WFI_RET: bit 0
    orr x1, x1, #1
    msr SYS_IMP_APL_CYC_OVRD, x1

    // Enter deep WFI (will not return — core powers off)
1:
    isb
    wfi
    b 1b
""", 0)

sleep_addr = u.malloc(0x1000)
iface.writemem(sleep_addr, sleep_code.data)
p.dc_cvau(sleep_addr, len(sleep_code.data))
p.ic_ivau(sleep_addr, len(sleep_code.data))

print(f"\nPutting CPU {TARGET_CPU} into deep sleep...")

# Execute sleep code on target core via m1n1 SMP call
# smp_call4 sends the function to the target core's spin table
p.smp_call(TARGET_CPU, sleep_addr)
time.sleep(1.0)  # Wait for core to enter deep sleep

print("Core should be in deep sleep now.")

# ============================================================
# Wake the core via PMGR (same as smp_start_cpu)
# ============================================================
print(f"\nWaking core via PMGR...")

# Re-write RVBAR to ensure it points to trampoline
print(f"  Setting RVBAR = {rvbar_value:#x}")
p.write64(rvbar_mmio, rvbar_value)

# Step 1: IRQ enable bit
irq_bit = 1 << (4 * cluster + core)
p.write32(cpu_start_base + 0x4, irq_bit)
print(f"  IRQ enable: {irq_bit:#x} -> {cpu_start_base + 0x4:#x}")

# Step 2: Core start
start_bit = 1 << core
start_addr = cpu_start_base + 0x8 + 4 * cluster
p.write32(start_addr, start_bit)
print(f"  Core start: {start_bit:#x} -> {start_addr:#x}")

# ============================================================
# Check for wake
# ============================================================
print("\nPolling wake flag...")

woke = False
for i in range(50):  # 5 seconds
    time.sleep(0.1)
    # Invalidate cache before reading (core wrote to DRAM, our cache is stale)
    p.dc_ivac(flag_addr, 8)
    flag = p.read64(flag_addr)
    if flag != 0:
        print(f"\n  *** WAKE SUCCESSFUL! ***")
        print(f"  Flag = {flag:#018x}")
        if flag == 0x0000CAFEDEAD_BEEF:
            print(f"  Magic matches — trampoline executed correctly!")
        else:
            print(f"  Unexpected value — partial wake or memory corruption?")
        woke = True
        break

if not woke:
    flag = p.read64(flag_addr)
    print(f"\n  Wake NOT detected after 5s. Flag = {flag:#018x}")
    print(f"  Possible causes:")
    print(f"    1. PMGR didn't restart the core")
    print(f"    2. Core restarted but crashed before reaching flag write")
    print(f"    3. DRAM not accessible after deep sleep")
    print(f"  Try reading RVBAR address to check if trampoline is intact:")
    check = iface.readmem(rvbar_value, 16)
    print(f"    First 16 bytes at RVBAR: {check.hex()}")

print("\n=== Test complete ===")
