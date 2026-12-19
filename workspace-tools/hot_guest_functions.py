#!/usr/bin/env python3
"""Hot generated guest functions from console sampling profiles (hwprof.txt) and the ELF of the build that wrote each.

For every run folder given, finds hwprof.txt files and the run's lsw*.elf, maps each sample's leaf frame (offset in the
NRO's code) to the symbol that holds it, and counts leaf samples per generated function (__imp__sub_X / sub_X). Prints
the list hottest first, or writes it (--write FILE: one `sub_XXXXXXXX samples` line per function, '#' comments).

Usage: hot_guest_functions.py RUN_DIR... [--min N] [--write FILE] [--nm PATH]
"""
import bisect
import collections
import pathlib
import re
import subprocess
import sys

NM = "C:/devkitPro/msys2/opt/devkitpro/devkitA64/bin/aarch64-none-elf-nm.exe"


def symbols(elf, nm):
    out = subprocess.run([nm, "-n", "--defined-only", str(elf)], capture_output=True, text=True).stdout
    addrs, names = [], []
    for line in out.splitlines():
        p = line.split()
        if len(p) == 3 and p[1] in "tTwW" and not p[2].startswith(("$", ".L")):
            addrs.append(int(p[0], 16))
            names.append(p[2])
    return addrs, names


def guest_name(sym):
    m = re.match(r"^(?:__imp__|_Z\d+)?(sub_[0-9A-F]{8})(?:\.|$|R10PPCContextPh)", sym)
    return m.group(1) if m else None


def main(argv):
    nm = argv[argv.index("--nm") + 1] if "--nm" in argv else NM
    min_n = int(argv[argv.index("--min") + 1]) if "--min" in argv else 1
    out = argv[argv.index("--write") + 1] if "--write" in argv else None
    skip = {i + 1 for i, a in enumerate(argv) if a in ("--nm", "--min", "--write")}
    runs = [pathlib.Path(a) for i, a in enumerate(argv) if not a.startswith("--") and i not in skip]
    counts = collections.Counter()
    total = 0
    used = []
    for run in runs:
        elfs = sorted(run.glob("*.elf"))
        profs = sorted(run.rglob("hwprof.txt"))
        if len(elfs) != 1 or not profs:
            print(f"# skipped {run}: {len(elfs)} ELF, {len(profs)} hwprof", file=sys.stderr)
            continue
        addrs, names = symbols(elfs[0], nm)
        used.append(run.name)
        for prof in profs:
            for line in open(prof, errors="replace"):
                p = line.split()
                if len(p) < 6 or p[0] != "s":
                    continue
                leaf = int(p[5], 16)
                i = bisect.bisect_right(addrs, leaf) - 1
                total += 1
                if i < 0:
                    continue
                g = guest_name(names[i])
                if g:
                    counts[g] += 1
    rows = [(n, f) for f, n in counts.items() if n >= min_n]
    rows.sort(reverse=True)
    guest = sum(counts.values())
    head = [f"# {len(rows)} generated functions with >= {min_n} leaf samples; {guest} of {total} samples in generated code",
            f"# runs: {' '.join(used)}"]
    text = "\n".join(head + [f"{f} {n}" for n, f in rows]) + "\n"
    if out:
        pathlib.Path(out).write_bytes(text.encode())
        print("\n".join(head))
    else:
        sys.stdout.write(text)


if __name__ == "__main__":
    main(sys.argv[1:])
