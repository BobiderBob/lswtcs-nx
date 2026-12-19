#!/usr/bin/env python3
"""Pick which hot functions keep their register-local copy (log150), by the compiled code of both forms.

localize_guest_regs.py makes the copies; in long loops with 20+ context registers the extra locals spill and the copy
has more memory operations than the generated function. This compiles every candidate twice (the generated function and
its copy, each form in one file, GameCode's flags without PGO), counts each function's instructions and memory
operations, and writes the list of functions whose copy has no more memory operations and at most 2 % more
instructions. Callees are not inlined here as in the unity build; the pick is an estimate of the same kind for both forms.

Usage: localize_pick.py OUTPUT_DIR --list HOT.txt --write PICKED.txt [--work DIR] [--jobs 2]
"""
import pathlib
import re
import subprocess
import sys

sys.path.insert(0, str(pathlib.Path(__file__).parent))
import localize_guest_regs as L   # noqa: E402

ROOT = pathlib.Path(__file__).resolve().parents[1] / "source"
DKP = "C:/devkitPro/msys2/opt/devkitpro"
GXX = DKP + "/devkitA64/bin/aarch64-none-elf-g++.exe"
OBJDUMP = DKP + "/devkitA64/bin/aarch64-none-elf-objdump.exe"
MEM = re.compile(r"\b(ldr|str|ldp|stp|ldur|stur)\w*\b")


def flags(out_dir):
    return ["-DLSW_GUEST_NONVOLATILE=1", f"-I{out_dir}", f"-I{ROOT}/LSWTCSRuntime/include", f"-I{ROOT}/simde/simde",
            f"-I{ROOT}/switch/include", "-isystem", DKP + "/libnx/include", "-include", "lsw_switch_compat.h",
            "-march=armv8-a+crc+crypto", "-mtune=cortex-a57", "-mtp=soft", "-ftls-model=local-exec", "-ffunction-sections",
            "-fdata-sections", "-D__SWITCH__", "-DNDEBUG", "-std=gnu++20", "-fPIC", "-O3", "-w", "-fno-exceptions",
            "-fno-rtti", "-fno-strict-aliasing"]


def counts(obj):
    d, cur = {}, None
    out = subprocess.run([OBJDUMP, "-d", "--no-show-raw-insn", str(obj)], capture_output=True, text=True).stdout
    for line in out.splitlines():
        m = re.match(r"^[0-9a-f]+ <(.*)>:", line)
        if m:
            cur = m.group(1)
            d[cur] = [0, 0]
            continue
        if cur and "\t" in line:
            d[cur][0] += 1
            if MEM.search(line):
                d[cur][1] += 1
    return d


def main(argv):
    out_dir = pathlib.Path(argv[0]).resolve()
    hot = {l.split()[0] for l in open(argv[argv.index("--list") + 1]) if l.strip() and not l.startswith("#")}
    dest = pathlib.Path(argv[argv.index("--write") + 1])
    work = pathlib.Path(argv[argv.index("--work") + 1]) if "--work" in argv else dest.parent / "localize_pick"
    jobs = int(argv[argv.index("--jobs") + 1]) if "--jobs" in argv else 2
    work.mkdir(parents=True, exist_ok=True)
    orig_parts, loc_parts = [], []
    names = []
    pre, pre_seen = [], set()   # each file's lines before its first function (extra declarations some files carry)
    files = sorted(out_dir.glob("ppc_recomp.*.cpp"), key=lambda p: int(p.suffixes[0][1:]))
    for f in files:
        lines = f.read_bytes().decode("utf-8", errors="surrogateescape").splitlines(keepends=True)
        took = False
        for name, s, e in L.split_functions(lines):
            if name not in hot:
                continue
            new, why = L.transform(name, lines[s:e + 1])
            if new is None:
                continue
            if not took:
                took = True
                inside = set()
                for _, a, b in L.split_functions(lines):
                    inside.update(range(a, b + 1))
                for i, l in enumerate(lines):
                    if i not in inside and "alias(" not in l and l not in pre_seen and (l.startswith("#include \"") or (
                            l.startswith("extern") and L.strip_comment(l).endswith(";"))):
                        pre_seen.add(l)
                        pre.append(l)
            names.append(name)
            orig_parts.append("".join(lines[s:e + 1]))
            loc_parts.append("".join(new))
    # Functions with hand-made diagnostics that need their own file's context do not compile alone: left out (they stay as
    # generated) and the rest compiled again.
    dropped = set()
    for attempt in range(8):
        keep = [i for i, nm in enumerate(names) if nm not in dropped]
        for k in range(jobs):
            mine = [i for j, i in enumerate(keep) if j % jobs == k]
            for form, parts in (("orig", orig_parts), ("loc", loc_parts)):
                (work / f"{form}_{k}.cpp").write_bytes(("".join(pre) + "".join(parts[i] for i in mine)).encode(
                    "utf-8", errors="surrogateescape"))
        bad = set()
        for form in ("orig", "loc"):
            procs = [subprocess.Popen([GXX] + flags(out_dir) + ["-c", str(work / f"{form}_{k}.cpp"), "-o",
                                       str(work / f"{form}_{k}.o")], stderr=subprocess.PIPE, text=True) for k in range(jobs)]
            for p in procs:
                err = p.communicate()[1]
                if p.returncode != 0:
                    bad.update(re.findall(r"In function 'void __imp__(sub_[0-9A-F]{8})(?:__o)?\(", err))
                    if not bad:
                        print(err[-2000:], file=sys.stderr)
                        return 1
        if not bad:
            break
        dropped |= bad
        print(f"[pick] {len(bad)} functions do not compile alone, left out: {' '.join(sorted(bad))}")
    names = [nm for nm in names if nm not in dropped]
    o, n = {}, {}
    for k in range(jobs):
        o.update(counts(work / f"orig_{k}.o"))
        n.update(counts(work / f"loc_{k}.o"))
    picked, rows = [], []
    for name in names:
        a, b = o.get("__imp__" + name), n.get("__imp__" + name)
        if not a or not b:
            continue
        ok = b[1] <= a[1] and b[0] <= a[0] * 1.02
        rows.append((name, a, b, ok))
        if ok:
            picked.append(name)
    ta = [sum(r[1][i] for r in rows) for i in (0, 1)]
    tb = [sum(r[2][i] for r in rows) for i in (0, 1)]
    pa = [sum(r[1][i] for r in rows if r[3]) for i in (0, 1)]
    pb = [sum(r[2][i] for r in rows if r[3]) for i in (0, 1)]
    head = [f"# left out (do not compile alone): {len(dropped)}", f"# {len(picked)} of {len(rows)} copies kept (no more memory operations, at most 2 % more instructions)",
            f"# all candidates: instructions {ta[0]} -> {tb[0]}, memory operations {ta[1]} -> {tb[1]}",
            f"# kept: instructions {pa[0]} -> {pb[0]}, memory operations {pa[1]} -> {pb[1]}"]
    body = [f"{r[0]} insns {r[1][0]}->{r[2][0]} mem {r[1][1]}->{r[2][1]}" for r in rows if r[3]]
    dest.write_bytes(("\n".join(head + body) + "\n").encode())
    print("\n".join(head))
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
