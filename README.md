# M1 (T8103) Deep Sleep — Closed (2026-04-20)

Research repo for reproducing macOS-style sleep-to-RAM on Apple M1/T8103
from m1n1 stage1 proxy. **Result: not achievable.**

## Why

A fabric-level firewall below L2, programmed by iBoot/SecureROM before
m1n1 runs, silently rejects AP-origin writes to PMP MMIO. Every dropped
write produces:

```
L2C_ERR_STS = 0x11000ffc00000080
L2C_ERR_ADR = 0x281…             ; AP CPU cluster → PMP range
```

| Test | Probe script | Result |
|------|--------------|--------|
| Plain EL2 store to dashboard / pwrgate / PMGR main | `t8103_pmp_mmio_gate_probe.py`, `t8103_gate_compare.py` | dropped |
| GL2 / GL1 / EL1 stores | `t8103_gl2_dashboard_write.py` | GL2 dropped, GL1 crashes proxy |
| All 4 memory attributes (Device-GRE/nGRE/nGnRnE/nGnRE) | `t8103_memattr_write.py` | dropped (or SError on nGnRE) |
| `SPR_LOCKDOWN_EL2` / `SPRR_CONFIG_EL1` / `GXF_*` | `t8103_sprlock_probe.py` | all `0` — not the gate |
| AMCC RORGNLOCK | `t8103_amcc_probe.py` | reads `0` — not the gate |
| `/defaults/pmap-io-ranges` allow-list | `t8103_pmap_io_ranges_dump.py` | no PMP entry — not the gate |
| DAPF-PMP @ `0x23b304000` | `t8103_dapf_pmp_inspect.py` | unprogrammed — not the gate |

PMP firmware `__DATA` at `0x23b570000` *is* writable, so the filter is
range-specific, not blanket "all PMP MMIO".

## The decisive evidence

`kc_disasm.py` against the macOS 13.5 kernelcache shows the dashboard
write chain:

```
ApplePMGR::_pmpWriteDashBoardSetDeviceState
  → ApplePTD::_writePTD
       lsl w8, w2, #3                       ; idx*8
       add w2, w8, #0x10, lsl #12           ; 0x10000 + idx*8
       tail-call regmap_write_u64
  → str x21, [mmio_base, w19, uxtw]         ; plain 64-bit store
```

Zero MSR/MRS instructions across `_initPMPv2` (150 stores, all to struct
fields), `AppleA7IOP::start`, `AppleA7IOPV4PMP::{initialize,_runCPU}`,
`AppleASCWrapV4::initialize`, `ApplePMPv2::*`. The kernel issues the same
`str` we do — its writes succeed only because they carry an iBoot-assigned
source tag the fabric admits. **No software unlock exists.**

## What does work

| Script | What it proves |
|--------|----------------|
| `t8103_single_core_test.py` | Single-core deep sleep + PMGR CPU restart (verified with DRAM flag `0xCAFEDEADBEEF`) |
| `t8103_system_sleep.py` | SMC `WKTP`/`NTAP`/`MBSE` accepted; CPUs enter WFI; clean wake never reached because depth=3 path is fabric-gated |

## Key MMIO addresses

| Region | Base | Size |
|--------|------|------|
| PMGR main | `0x23b700000` | `0x8c000` |
| Mini-PMGR / always-on | `0x23d280000` | `0x74000` |
| pwrgate-regs | `0x23b71c010` / `.310` / `.610` / `0x23d29c010` | — |
| WDT scratch (R/W) | `0x23d2b0004` / `…0008` | 8 B |
| SMC | `0x23e400000` | — |
| PMP ASC mailbox | `0x23bc00000` | — |
| PMP dashboard (RegMap 8) | `0x23b850000` | `0x200000` |
| PMP firmware SRAM | `0x23b500000` | — |

## Out-of-scope future paths

- Signed custom XNU in Permissive Security mode (writes carry trusted tag).
- iBoot re-programmed to open PMP ranges (needs Apple-signed manifest).
- macOS under m1n1 HV with a real rootfs (m1n1 lacks virtio-block + APFS).

Asahi Linux upstream has not solved T8103 deep sleep either — consistent
with an architectural block, not a missing driver.

## License

MIT
