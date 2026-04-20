#!/usr/bin/env python3
# SPDX-License-Identifier: MIT
"""
T8103 (M1) Full System Deep Sleep
==================================
Puts ALL cores into deep sleep with SMC wake via power button.
Adapted from chaos_princess's T600x scripts for T8103.

Key fixes vs. original:
  1. T8103 MMIO addresses (UART, PMGR, SMC) via ADT
  2. Trampoline sets up VBAR with SError handler BEFORE any MMIO
  3. UART ungate uses correct PS register hierarchy from device tree
  4. Trampoline uses infinite loop, not ret (LR undefined after reset)
  5. Diagnostic breadcrumbs in verified always-on scratch register
  6. WKTP write before MBSE sequence (from 2026-04-19 kernelcache
     analysis — macOS uses SMC's WKTP key for wake-source filtering;
     T8103 PMGR has no wake-mask registers)

Technical notes:
  - Writes to powered-down MMIO on Apple Silicon cause SError (async
    external abort), NOT bus hang. After cold reset, PSTATE.A=1 masks
    SError until explicitly unmasked. The trampoline exploits this:
    set up VBAR first, then unmask, so any SError is caught.
  - WFI does NOT gate peripheral clocks. PMGR manages power domains
    via explicit PS register writes. The SMC MBSE sequence may instruct
    PMGR to gate domains during system sleep, but peripheral restore
    during wake is PMGR firmware behavior, not WFI side-effect.

IMPORTANT: Run t8103_single_core_test.py first to verify basic wake works.
           Run t8103_wake_discovery.py to find scratch register and verify
           wake event mask addresses.

Run from m1n1 proxy: python3 t8103_system_sleep.py
"""
import sys, pathlib, time
sys.path.append(str(pathlib.Path(__file__).resolve().parents[1]))

from m1n1.setup import *
from m1n1 import asm
from m1n1.fw.smc import SMCClient
import struct

# ============================================================
# T8103 Constants
# ============================================================
CPU_START_OFF = 0x54000

# Diagnostic magic values written by trampoline stages
MAGIC_STAGE1 = 0xDEAD0001  # Core reached trampoline, scratch write OK
MAGIC_STAGE2 = 0xDEAD0002  # UART ungate PS writes done
MAGIC_STAGE3 = 0xDEAD0003  # UART write completed
MAGIC_SERROR = 0xDEAD000E  # SError caught (MMIO to powered-down device)

# ============================================================
# Address Discovery from ADT
# ============================================================
print("=== T8103 Full System Deep Sleep ===\n")

pmgr_base = u.adt["/arm-io/pmgr"].get_reg(0)[0]
print(f"PMGR base:       {pmgr_base:#x}")

try:
    uart_base = u.adt["/arm-io/uart0"].get_reg(0)[0]
except:
    uart_base = 0x235200000
print(f"UART base:       {uart_base:#x}")

smc_addr = u.adt["/arm-io/smc"].get_reg(0)[0]
print(f"SMC base:        {smc_addr:#x}")

try:
    mini_pmgr_base = u.adt["/arm-io/minipmgr"].get_reg(0)[0]
except:
    mini_pmgr_base = 0x23d280000
print(f"Mini-PMGR base:  {mini_pmgr_base:#x}")

# ============================================================
# UART0 Power Domain Hierarchy (from T8103 device tree)
#
# uart0 (PS offset 0x270) → uart_p (0x220) → sio (0x1c8) → sio_busif (0x1c0)
#
# Each PS register: write 0xF to bits [3:0] for ACTIVE state.
# Must enable parents BEFORE children (dependency order).
# ============================================================
UART_PS_HIERARCHY = [
    ("sio_busif", 0x1c0),
    ("sio",       0x1c8),
    ("uart_p",    0x220),
    ("uart0",     0x270),
]

print(f"\nUART PS register hierarchy:")
for name, off in UART_PS_HIERARCHY:
    addr = pmgr_base + off
    val = p.read32(addr)
    target = val & 0xF
    actual = (val >> 4) & 0xF
    print(f"  {name:12s} @ {addr:#x} = {val:#010x} (target={target:#x} actual={actual:#x})")

# ============================================================
# Find and verify always-on scratch register
#
# Must be within mini-PMGR mapped range (size 0x4000).
# Probe offsets before power controllers (which start at 0x58).
# ============================================================
print(f"\nProbing mini-PMGR for scratch register...")

scratch_addr = None
# WDT area scratch regs discovered 2026-04-15: 0x23d2b0004 and 0x23d2b0008
# Mini-PMGR (0x23d280000) has NO writable regs — all read-only zeros.
WDT_BASE = 0x23d2b0000
SCRATCH_CANDIDATES_WDT = [0x4, 0x8]  # WDT area (always-on, verified)
SCRATCH_CANDIDATES_MINI = [0x4, 0x8, 0xC, 0x10, 0x14, 0x18, 0x1C, 0x20]

# Try WDT area first (known good), then mini-PMGR as fallback
all_candidates = [(WDT_BASE, off) for off in SCRATCH_CANDIDATES_WDT] + \
                 [(mini_pmgr_base, off) for off in SCRATCH_CANDIDATES_MINI]

for base, off in all_candidates:
    addr = base + off
    try:
        orig = p.read32(addr)
        p.write32(addr, 0xA5A5A5A5)
        readback = p.read32(addr)
        p.write32(addr, orig)  # restore

        if readback == 0xA5A5A5A5:
            scratch_addr = addr
            print(f"  Found writable scratch: mini-PMGR + {off:#x} = {addr:#x}")
            print(f"  (original value: {orig:#010x}, verified round-trip)")
            break
        else:
            print(f"  mini-PMGR + {off:#x}: not writable (wrote 0xA5A5A5A5, read {readback:#010x})")
    except Exception as e:
        print(f"  mini-PMGR + {off:#x}: access error ({e})")

if scratch_addr is None:
    print("  WARNING: No writable scratch register found in mini-PMGR!")
    print("  Run t8103_wake_discovery.py to find candidates.")
    print("  Falling back to mini-PMGR + 0x4 (unverified)")
    scratch_addr = mini_pmgr_base + 0x4

print(f"Scratch addr:    {scratch_addr:#x}")

# ============================================================
# Read current scratch value and clear
# ============================================================
old_scratch = p.read32(scratch_addr)
print(f"Current scratch: {old_scratch:#x}")
p.write32(scratch_addr, 0)

# ============================================================
# Initialize
# ============================================================
p.smp_start_secondaries()
p.smp_stop_secondaries(True)  # Put all secondaries into deep sleep

# ============================================================
# Build trampoline for primary core wake
#
# ARCHITECTURE:
#   After cold reset: MMU off, caches cold, all GPRs undefined,
#   EL2, PSTATE.DAIF = 0b1111 (all exceptions masked including SError).
#
#   Strategy:
#     1. Branch over exception vector table to real code
#     2. Set VBAR_EL2 = base of trampoline (= vector table)
#     3. Write scratch breadcrumb (SError still masked — safe)
#     4. Unmask SError — any pending SError from step 3 fires here
#        and is caught by our handler (writes 0xDEAD000E to scratch)
#     5. Ungate UART power domain hierarchy via PMGR PS registers
#     6. Write to UART
#     7. Loop
#
#   Writes to powered-down MMIO cause SError, not bus hang.
#   VBAR handler catches these and writes diagnostic to scratch.
# ============================================================
rvbar_mmio = u.adt["/cpus/cpu0"].cpu_impl_reg[0]
print(f"\nBoot CPU RVBAR MMIO: {rvbar_mmio:#x}")

# RVBAR MMIO for CPU0 is read-only while CPU is running.
# Writes inside sleep code (with SError masked) are rejected by the bus.
# Solution: write trampoline at m1n1 base (where RVBAR already points).
# m1n1 base is 2KB-aligned and RVBAR points there from boot.
# Must disable MMU write protection to overwrite m1n1 code pages.
m1n1_base = u.base
rvbar_value = m1n1_base
print(f"m1n1 base (RVBAR target): {rvbar_value:#x}")
assert (rvbar_value & 0x7FF) == 0, f"m1n1 base not 2KB-aligned: {rvbar_value:#x}"

# Build address load helper
def movk_seq(reg, addr):
    lines = []
    lines.append(f"    mov {reg}, #0x{addr & 0xFFFF:04x}")
    if (addr >> 16) & 0xFFFF:
        lines.append(f"    movk {reg}, #0x{(addr >> 16) & 0xFFFF:04x}, lsl #16")
    if (addr >> 32) & 0xFFFF:
        lines.append(f"    movk {reg}, #0x{(addr >> 32) & 0xFFFF:04x}, lsl #32")
    return '\n'.join(lines)

# Generate NOP padding for vector table entries
def vec_pad(used_insns):
    """Pad a vector entry to 0x80 bytes (32 instructions)."""
    remaining = 32 - used_insns
    return "\n".join(["    nop"] * remaining)

# Build UART PS ungate sequence (parent-first order)
ungate_asm = ""
for name, off in UART_PS_HIERARCHY:
    addr = pmgr_base + off
    ungate_asm += f"""
    // Ungate {name} @ PMGR+{off:#x}
{movk_seq('x4', addr)}
    mov w5, #0xF    // PMGR_PS_ACTIVE
    str w5, [x4]
"""

# Build SError handler (writes MAGIC_SERROR to scratch)
serr_handler_asm = f"""
serr_handler:
    // SError caught! Write diagnostic to scratch
{movk_seq('x10', scratch_addr)}
    mov w11, #0x{MAGIC_SERROR & 0xFFFF:04x}
    movk w11, #0x{(MAGIC_SERROR >> 16) & 0xFFFF:04x}, lsl #16
    str w11, [x10]
    dsb sy
exc_dead_loop:
    wfe
    b exc_dead_loop
"""

# Build the complete trampoline with exception vector table
# Vector table: 16 entries × 0x80 bytes = 0x800 bytes
# Layout: https://developer.arm.com/documentation/100933/0100/AArch64-exception-vector-table
vector_entries = []
for i in range(16):
    if i == 0:
        # Entry 0x000: Sync, current EL, SP0 — where CPU starts after reset
        entry = "    b trampoline_start\n" + vec_pad(1)
    elif i in (3, 7):
        # SError entries (current EL with SP0 at 0x180, current EL with SPx at 0x380)
        entry = "    b serr_handler\n" + vec_pad(1)
    else:
        # All other exceptions: dead loop
        entry = "    b exc_dead_loop\n" + vec_pad(1)
    vector_entries.append(entry)

vector_table_asm = "\n".join(vector_entries)

trampoline_asm = f"""
// ================================================================
// Exception vector table (16 entries × 0x80 = 0x800 bytes)
// RVBAR points here. CPU starts at offset 0x000 after reset.
// VBAR will be set to this address for SError handling.
// ================================================================
{vector_table_asm}

// ================================================================
// Trampoline code (at offset 0x800 from RVBAR)
// ================================================================
trampoline_start:
    // ---- Set up VBAR for SError handling ----
    // VBAR_EL2 = RVBAR = base of vector table above
    adr x0, trampoline_start
    sub x0, x0, #0x800
    msr VBAR_EL2, x0
    isb

    // ===== STAGE 1: Write to always-on scratch (SError still masked) =====
{movk_seq('x10', scratch_addr)}
    mov w11, #0x{MAGIC_STAGE1 & 0xFFFF:04x}
    movk w11, #0x{(MAGIC_STAGE1 >> 16) & 0xFFFF:04x}, lsl #16
    str w11, [x10]
    dsb sy

    // Unmask SError — if scratch write hit powered-down MMIO,
    // pending SError fires NOW and jumps to serr_handler
    msr daifclr, #4
    isb

    // If we reach here, scratch write succeeded

    // ===== STAGE 2: Ungate UART power domain hierarchy =====
{movk_seq('x10', scratch_addr)}
    mov w11, #0x{MAGIC_STAGE2 & 0xFFFF:04x}
    movk w11, #0x{(MAGIC_STAGE2 >> 16) & 0xFFFF:04x}, lsl #16
    str w11, [x10]
    dsb sy

{ungate_asm}

    // Wait for power state transitions
    dsb sy
    mov x6, #0x10000
1:
    sub x6, x6, #1
    cbnz x6, 1b

    // ===== STAGE 3: Write to UART =====
{movk_seq('x1', uart_base)}

    mov w0, #0x57   // 'W'
    str w0, [x1, #0x20]
    mov w0, #0x41   // 'A'
    str w0, [x1, #0x20]
    mov w0, #0x4B   // 'K'
    str w0, [x1, #0x20]
    mov w0, #0x45   // 'E'
    str w0, [x1, #0x20]
    mov w0, #0x0A   // newline
    str w0, [x1, #0x20]

    // Update scratch to stage 3 (complete)
{movk_seq('x10', scratch_addr)}
    mov w11, #0x{MAGIC_STAGE3 & 0xFFFF:04x}
    movk w11, #0x{(MAGIC_STAGE3 >> 16) & 0xFFFF:04x}, lsl #16
    str w11, [x10]
    dsb sy

    // ===== STAGE 4: Write to framebuffer (visible on M1 screen) =====
    // Paint top-left corner bright green (0x00FF00) as visual confirmation.
    // Framebuffer at 0xbe262c000, stride=0x2800 (10240 bytes), 30bpp
    // Write 32-bit pixels: each pixel = 0x00FF00XX (green in XRGB)
{movk_seq('x7', 0xbe262c000)}
    mov w8, #0x00FF
    movk w8, #0x00FF, lsl #16   // 0x00FF00FF = green+alpha
    mov x9, #0                  // row counter
4:
    mov x6, #0                  // col counter
    mov x12, x7                 // row base
3:
    str w8, [x12], #4           // write pixel, advance
    add x6, x6, #1
    cmp x6, #200                // 200 pixels wide
    b.lt 3b
    mov x13, #0x2800            // stride
    add x7, x7, x13            // next row
    add x9, x9, #1
    cmp x9, #200                // 200 pixels tall
    b.lt 4b

    // ===== Infinite loop — NEVER ret =====
2:
    wfe
    b 2b

// ================================================================
// Exception handlers (placed after trampoline code)
// ================================================================
{serr_handler_asm}
"""

trampoline = asm.ARMAsm(trampoline_asm, rvbar_value)
print(f"Trampoline: {len(trampoline.data)} bytes (vector table + code)")

# ============================================================
# Write trampoline to RVBAR
# ============================================================
print("Trampoline ready. Will write to m1n1 base just before sleep.")
# Trampoline write + sleep entry happen together at the end,
# after all proxy operations (SMC config etc.) are done.
# This is because writing to m1n1 base overwrites the proxy code.

# ============================================================
# Configure PMGR wake event masks
# ============================================================
# TODO: These addresses must be discovered for T8103.
# Run t8103_wake_discovery.py to find them.
# The T600x addresses (0x292004xxx) are WRONG for T8103.
#
# Probable T8103 location: within PMGR extended space.
# The mask values enable wake sources (power button, etc).

print("\n--- WAKE EVENT MASK CONFIGURATION ---")
# FINDING (2026-04-15): T8103 does NOT have discrete wake event mask
# registers like T600x (0x292004008-0x292004020).
#
# Deep probe results:
#   - PMGR extended space (0x4000-0x8c000): no writable mask-like regs
#   - reg[2] (0x23b000000): clock config / bandwidth tunables, not masks
#   - mini-PMGR extended (0x23d280000+0x4000): PS regs and power gates
#   - AIC mask area (0x23b104100-0x41ec): IRQ masks, all 0xFFFFFFFF
#
# Wake path on T8103: Power button → SMC (NTAP) → PMGR wake controller
# → core start register → RVBAR. No separate mask register needed;
# SMC handles wake source filtering internally.
#
# The AIC IRQ masks at 0x23b104100 may need to be configured to allow
# SMC interrupts through. For now, they're all-ones (all enabled).
print("T8103 wake: SMC-driven (no separate wake event mask registers).")
print("AIC IRQ masks already all-ones (all interrupts enabled).")

# ============================================================
# Configure SMC for wake
# ============================================================
print("\nConfiguring SMC...")

smc = SMCClient(u, smc_addr)
smc.start()
smc.start_ep(0x20)
smcep = smc.epmap[0x20]

# WKTP = wake-type bitmap. macOS writes this BEFORE MBSE to tell SMC which
# wake sources should bring the system back. Discovered via static analysis
# of the 13.5 kernelcache (AppleSMCEmbedded::"going to sleep -> writing
# WKTP=%d" log string). T8103 PMGR has no wake-mask registers — all wake
# filtering is SMC-side via WKTP. See FINDINGS.md.
#
# Value 1 = power button only (minimum). Other bits likely map to lid,
# RTC, USB, network, etc.; full bitmap enumeration is TODO.
# Try WKTP=0 first (all sources allowed, no filtering). Previous test
# with WKTP=1 left M1 unresponsive to power button — the bit layout is
# unknown, possibly 1=idle-sleep-only-wake which excludes power button.
WKTP_VAL = 0
smcep.write8("WKTP", WKTP_VAL)
smc.work_for(1)
print(f"  WKTP={WKTP_VAL} (all wake sources allowed)")

# NTAP — also set by macOS before sleep, purpose less clear from static
# analysis ("AppleSMCEmbedded::...: NTAP result  (%x)"). Keep at 1 since
# single-core test already proved NTAP=1 produces working wake.
smcep.write8("NTAP", 1)
smc.work_for(1)
print("  NTAP=1 (power button wake enabled)")

# MBSE sleep sequence. wpls = "will power loss stage", apls = "actually
# power loss stage". Both confirmed in kernelcache via
# AppleSMCEmbedded::notifyMBSEMessage log strings. SMC coprocessor
# drives PMGR domains down and eventually fires WFI on the boot CPU.
smcep.write("MBSE", b'wpls')
smc.work_for(1)
print("  MBSE='wpls' (will sleep)")

smcep.write("MBSE", b'apls')
smc.work_for(1)
print("  MBSE='apls' (actually sleep)")
# NOTE: 'apls' may cause DRAM power-down. Sleep code uses lighter mode
# (no DEEP_SLEEP bit) to try to keep DRAM alive.

# ============================================================
# Enter deep sleep on primary core
# ============================================================
print("\n*** ENTERING DEEP SLEEP ***")
print("*** Press power button to wake ***")
print("*** If wake fails: reboot into m1n1 and run t8103_check_scratch.py ***")
print(f"***   Scratch addr:  {scratch_addr:#x}")
print(f"***   0xDEAD0001 = core woke, scratch OK, SError not fired ***")
print(f"***   0xDEAD0002 = core woke, UART ungate PS writes done ***")
print(f"***   0xDEAD0003 = core woke, UART write completed ***")
print(f"***   0xDEAD000E = SError caught (MMIO to powered-down device) ***")
print(f"***   0x00000000 = core never reached trampoline ***")
print()

# Build sleep entry code that also writes trampoline and enters WFI.
# This code runs with MMU disabled, so it can write to m1n1 base.
# After this call, m1n1 proxy is destroyed — no more proxy calls possible.
sleep_code = asm.ARMAsm(f"""
#define SYS_IMP_APL_ACC_OVRD s3_5_c15_c6_0
#define SYS_IMP_APL_CYC_OVRD s3_5_c15_c5_0

cpu_deep_sleep:
    // ACC_OVRD: sleep WITHOUT DEEP_SLEEP bit (bit 34).
    // Without DEEP_SLEEP, CPU uses arch_retention — state preserved
    // across WFI, CPU resumes after WFI instruction, DRAM stays alive.
    mrs x1, SYS_IMP_APL_ACC_OVRD
    orr x1, x1, #(3 << 13)     // PWR_DN_SRM(3)
    bic x1, x1, #(3 << 15)     // clear DIS_L2_FLUSH mask
    orr x1, x1, #(2 << 15)     // DIS_L2_FLUSH_ACC_SLEEP(2)
    orr x1, x1, #(3 << 17)     // TRAIN_DOWN_LINK(3)
    orr x1, x1, #(3 << 25)     // POWER_DOWN_CPM(3)
    orr x1, x1, #(1 << 32)     // DISABLE_PIO_ON_WFI_CPU
    // NO bit 34 (DEEP_SLEEP) — arch_retention mode
    msr SYS_IMP_APL_ACC_OVRD, x1

    // CYC_OVRD: deep WFI
    mrs x1, SYS_IMP_APL_CYC_OVRD
    orr x1, x1, #(3 << 24)     // WFI_MODE(3)
    orr x1, x1, #1             // DISABLE_WFI_RET
    msr SYS_IMP_APL_CYC_OVRD, x1

    // Enter WFI — with arch_retention, CPU resumes HERE after wake
    isb
    wfi

    // === CPU WOKE UP ===
    // Write scratch diagnostic
    msr daifset, #4
{movk_seq('x10', scratch_addr)}
    mov w11, #0x0004
    movk w11, #0xDEAD, lsl #16
    str w11, [x10]
    dsb sy

    // Write green square to framebuffer as visual confirmation
{movk_seq('x7', 0xbe262c000)}
    mov w8, #0x00FF
    movk w8, #0x00FF, lsl #16
    mov x9, #0
4:
    mov x6, #0
    mov x12, x7
3:
    str w8, [x12], #4
    add x6, x6, #1
    cmp x6, #200
    b.lt 3b
    mov x13, #0x2800
    add x7, x7, x13
    add x9, x9, #1
    cmp x9, #200
    b.lt 4b

2:
    wfe
    b 2b
""", 0)

code_addr = u.malloc(0x1000)
iface.writemem(code_addr, sleep_code.data)
p.dc_cvau(code_addr, len(sleep_code.data))
p.ic_ivau(code_addr, len(sleep_code.data))

# === POINT OF NO RETURN ===
# Disable MMU and write trampoline at m1n1 base (overwrites proxy code).
# After this, no more proxy calls — go straight to sleep.
print("Disabling MMU and writing trampoline at m1n1 base...")
p.mmu_disable()

# Write trampoline directly (MMU off, physical addresses, no protection)
iface.writemem(rvbar_value, trampoline.data)
# Verify
verify = iface.readmem(rvbar_value, len(trampoline.data))
if verify == trampoline.data:
    print("Trampoline written and verified at m1n1 base!")
else:
    print("WARNING: Trampoline verification failed!")

# Flush caches (call via proxy — sleep_code is in heap, still valid)
p.dc_cvau(rvbar_value, len(trampoline.data))
p.ic_ivau(rvbar_value, len(trampoline.data))

# This call will not return — primary enters deep sleep
p.call(code_addr)

# If we reach here, WFI returned without deep sleep
print("WARNING: WFI returned! Deep sleep may not have engaged.")
