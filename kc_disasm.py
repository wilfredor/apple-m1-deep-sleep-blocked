"""Disasm specific vaddr range from T8103 kernelcache fileset.

__TEXT_EXEC vmaddr=0xfffffe00083c4000 fileoff=0x13c0000
"""
import sys, struct
from capstone import Cs, CS_ARCH_ARM64, CS_MODE_ARM

KC = "/mnt/c/Users/User/src/m1n1/proxyclient/kernelcache.13.5.macho"
SEG_VMA = 0xfffffe00083c4000
SEG_FOFF = 0x13c0000
SEG_SIZE = 0x9c1b000  # conservative upper bound


def v2f(va):
    if va < SEG_VMA:
        raise SystemExit(f"vaddr {va:#x} below __TEXT_EXEC")
    return SEG_FOFF + (va - SEG_VMA)


def disasm(va, nbytes=0x100):
    fo = v2f(va)
    with open(KC, "rb") as f:
        f.seek(fo)
        buf = f.read(nbytes)
    md = Cs(CS_ARCH_ARM64, CS_MODE_ARM)
    md.detail = False
    for ins in md.disasm(buf, va):
        print(f"  {ins.address:#x}\t{ins.mnemonic}\t{ins.op_str}")
        if ins.mnemonic == "ret":
            break


def main():
    for arg in sys.argv[1:]:
        if ":" in arg:
            va_s, n_s = arg.split(":", 1)
            disasm(int(va_s, 16), int(n_s, 16))
        else:
            disasm(int(arg, 16), 0x300)
        print()


if __name__ == "__main__":
    main()
