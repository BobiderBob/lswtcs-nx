#!/usr/bin/env python3
"""Register-local copies of hot generated functions (log150).

XenonRecomp keeps the argument registers (r3-r10, f1-f13, v0-v13) and the stack pointer r1 in the shared PPCContext. GCC
must then load and store them around every guest memory access it cannot separate from ctx, and it does not promote
mixed-width union accesses of a memory object to registers: in the console build a copy loop stores ctx.r5 and ctx.r10
and reloads ctx.r5 on every pass. renut_nx_ultimate_base's machine copies ("localize_native") keep them in C++ locals
instead (LOTR on the console: main thread -15.9 %). This is the same idea for XenonRecomp's output, per function, without
inlining callees:

- every `ctx.<reg>` of a GPR, FPR or vector register in the function becomes a local `l_<reg>`, loaded from ctx at entry;
- before every statement that hands ctx to other code (a call `sub_X(ctx, base)`, `PPC_CALL_INDIRECT_FUNC`, any use of
  `ctx` as a whole) the locals that may differ from ctx are stored back, and after it every local is reloaded from ctx
  (GCC drops the reloads nobody reads);
- before every `return` the locals that may differ from ctx are stored back.
"May differ" is a forward data flow over the function's statements (labels, gotos, if/else blocks, switch tables):
written since the last store along some path. Everything else in the function is unchanged, so the copy does what the
generated function does; only when ctx's fields are written changes, and nothing outside the function reads them in
between (each guest thread has its own context, and the turn scheduler switches threads inside calls only).

The original stays beside each copy as `__imp__sub_X__o` and runs instead when `lsw_loc_on` is 0, so one build can
compare both forms in one session (A/B letter `l`, kernel_stubs.cpp). With --no-ab the originals are left out.

Functions are refused (left as generated) when the parser meets a form it does not know: unmatched braces, a block close
that shares its line with a statement inside a conditional block, setjmp/longjmp, or the address of a register taken.

Usage:
  localize_guest_regs.py OUTPUT_DIR --list HOT.txt [--no-ab] [--all] [--dry]   apply (originals of changed files are kept in
                                                                         OUTPUT_DIR/localize_orig/, once)
  localize_guest_regs.py OUTPUT_DIR --revert                             put the kept originals back
  localize_guest_regs.py --selftest                                       transform a sample and check the output
HOT.txt: `sub_XXXXXXXX ...` per line (workspace-tools/hot_guest_functions.py), '#' comments.
"""
import pathlib
import re
import shutil
import sys

TAG = "// LSW_LOCALIZED (workspace-tools/localize_guest_regs.py)"
REG = r"(?:r(?:[0-9]|[12][0-9]|3[01])|f(?:[0-9]|[12][0-9]|3[01])|v(?:[0-9]|[1-9][0-9]|1[01][0-9]|12[0-7]))"
CTX_REG = re.compile(r"\bctx\.(" + REG + r")\b")
FUNC_START = re.compile(r"^PPC_FUNC_IMPL\(__imp__(sub_[0-9A-F]{8})\) \{\s*$")
LABEL = re.compile(r"^(loc_[0-9A-F]+):\s*$")
GOTO = re.compile(r"^goto (loc_[0-9A-F]+);$")
IF_GOTO = re.compile(r"^if \(.*\) goto (loc_[0-9A-F]+);$")
IF_RETURN = re.compile(r"^if \((.*)\) return;$")
IF_BLOCK = re.compile(r"^if \(.*\) \{$")
SWITCH = re.compile(r"^switch \(.*\) \{$")
CASE = re.compile(r"^(case [^:]+|default):$")
ASSIGN_OPS = r"(?:=(?!=)|\+=|-=|\*=|/=|%=|\|=|&=|\^=|<<=|>>=)"
LOOPS_ONLY = True
CALL_MACROS = re.compile(r"\b(PPC_CALL_INDIRECT_FUNC|PPC_CALL_FUNC)\s*\(")
UNKNOWN_FORMS = re.compile(r"\b(setjmp|longjmp|__builtin_setjmp|__builtin_longjmp|lswtcs_compile_abort)\b")


def strip_comment(s):
    i = s.find("//")
    return (s[:i] if i >= 0 else s).strip()


def writes_of(code, regs):
    """Registers a statement may write: assignment targets, ++/--, pointers taken by a cast or an array decay."""
    out = set()
    for r in regs:
        lr = "l_" + r
        if lr not in code:
            continue
        pat = r"\b" + lr + r"\b"
        if re.search(pat + r"(?:\.\w+)?(?:\[[^\]]*\])?\s*" + ASSIGN_OPS, code) or \
           re.search(pat + r"(?:\.\w+)?(?:\[[^\]]*\])?\s*(?:\+\+|--)", code) or \
           re.search(r"(?:\+\+|--)\s*" + pat, code) or \
           pointer_write(code, lr):
            out.add(r)
    return out


POINTER_USE = r"(\w+)\(\s*(?:\([^()]*\*\)\s*)?{lr}\b(?:\.\w+)?(?!\s*\[)"


def pointer_write(code, lr):
    """A register handed over as a pointer (a cast or an array decay): a write unless the callee is a load."""
    pat = r"\b" + lr + r"\b"
    seen = False
    for m in re.finditer(POINTER_USE.replace("{lr}", lr), code):
        seen = True
        if "load" not in m.group(1).lower():
            return True
    # Any other pointer form (a cast not as a call's first argument, a decayed array elsewhere) counts as a write.
    for m in re.finditer(r"\*\)\s*" + pat, code):
        pre = code[: m.start()]
        if not re.search(r"\w*load\w*\(\s*\([^()]*$", pre, re.I):
            return True
    if lr.startswith("l_v"):
        for m in re.finditer(pat + r"\.(?:u8|u16|u32|u64|s8|s16|s32|s64|f32|f64)\b(?!\s*\[)", code):
            pre = code[: m.start()]
            if not re.search(r"\w*load\w*\(\s*(?:\([^()]*\*\)\s*)?$", pre, re.I):
                return True
    return False


def match_braces(codes):
    """Index of the line closing each line that ends with '{' (only lines whose net brace count opens one block)."""
    close = {}
    stack = []
    for i, c in enumerate(codes):
        opens, closes = c.count("{"), c.count("}")
        if c.startswith("}") and closes == 1 and opens <= 1:
            if not stack:
                return None
            j = stack.pop()
            close[j] = i
            if opens == 1:
                stack.append(i)   # '} else {'
            continue
        net = opens - closes
        if net == 1 and c.endswith("{"):
            stack.append(i)
        elif net == 0:
            continue
        elif net > 0:
            stack.extend([i] * net)   # scope blocks: '{ PPCVRegister t_; // fill'
        else:
            for _ in range(-net):
                if not stack:
                    return None
                close[stack.pop()] = i
    if stack:
        return None
    return close


def transform(name, lines):
    """lines: the function's lines (first is PPC_FUNC_IMPL..., last is '}'). Returns (new_lines, reason) or (None, reason)."""
    body = lines[1:-1]
    text = "".join(body)
    if TAG in text:
        return None, "already localized"
    if UNKNOWN_FORMS.search(text):
        return None, "setjmp/longjmp"
    # The address of a register only as a load's argument (simde_mm_load_sd(&ctx.f1.f64)) reads it; any other is refused.
    probe = re.sub(r"\w*load\w*\(\s*&\s*ctx\.", "LOAD(ctx.", text, flags=re.I)
    if re.search(r"(?:^|[(,=!?:{;]|\breturn)\s*&(?!&)\s*ctx\.(" + REG + r")\b", probe, re.M):
        return None, "register address taken"
    regs = sorted(set(CTX_REG.findall(text)), key=lambda r: (r[0], int(r[1:])))
    if not regs:
        return None, "no context register"
    # The prologue line stays first; declarations follow it in the generated code.
    first = next((i for i, l in enumerate(body) if l.strip()), None)
    if first is None or body[first].strip() != "PPC_FUNC_PROLOGUE();":
        return None, "no prologue"
    # Only registers used inside a loop (between a label and a jump back to it): there the context traffic repeats every
    # pass. In straight-line code each register goes through ctx about once either way, and more locals only add spills
    # (log150's unit comparison: with every register of the function local, the largest leaf, sub_8231D470, had +9 %
    # memory operations, while the copy loop of sub_8231ED30 lost its two stores and a load a pass).
    ocodes = [strip_comment(l) for l in body]
    olabels = {m.group(1): i for i, c in enumerate(ocodes) if (m := LABEL.match(c))}
    loops = [(olabels[m.group(1)], i) for i, c in enumerate(ocodes)
             if (m := re.search(r"goto (loc_[0-9A-F]+);", c)) and olabels.get(m.group(1), len(ocodes)) <= i]
    if LOOPS_ONLY:
        if not loops:
            return None, "no loop"
        inside = set()
        for a, b in loops:
            for c in ocodes[a:b + 1]:
                inside.update(CTX_REG.findall(c))
        regs = [r for r in regs if r in inside]
        if not regs:
            return None, "no context register in a loop"
    chosen = set(regs)
    rbody = [CTX_REG.sub(lambda m: "l_" + m.group(1) if m.group(1) in chosen else m.group(0), l) for l in body]
    codes = [strip_comment(l) for l in rbody]
    close = match_braces(codes)
    if close is None:
        return None, "braces"
    labels = {}
    for i, c in enumerate(codes):
        m = LABEL.match(c)
        if m:
            labels[m.group(1)] = i
    n = len(codes)
    owner = {}   # index of a block's last line -> the if/else line it closes, for conditional blocks
    succ = [[] for _ in range(n)]
    nxt = lambda i: i + 1 if i + 1 < n else n   # n = the function's end
    sync = [False] * n
    is_ret = [False] * n
    for i, c in enumerate(codes):
        if not c:
            succ[i] = [nxt(i)]
            continue
        m = GOTO.match(c)
        if m:
            if m.group(1) not in labels:
                return None, "goto outside"
            succ[i] = [labels[m.group(1)]]
            continue
        m = IF_GOTO.match(c)
        if m:
            if m.group(1) not in labels:
                return None, "goto outside"
            succ[i] = [labels[m.group(1)], nxt(i)]
            continue
        if c == "return;":
            is_ret[i] = True
            succ[i] = []
            continue
        if IF_RETURN.match(c):
            is_ret[i] = True
            succ[i] = [nxt(i)]
            continue
        if c.startswith("__builtin_unreachable"):
            succ[i] = []
            continue
        if SWITCH.match(c):
            j = close.get(i)
            if j is None:
                return None, "switch"
            succ[i] = [k for k in range(i + 1, j) if CASE.match(codes[k])]
            if not any(codes[k].startswith("default") for k in succ[i]):
                succ[i].append(j)
            continue
        if IF_BLOCK.match(c) or c == "} else {":
            j = close.get(i)
            if j is None:
                return None, "if block"
            if codes[j] not in ("}", "} else {"):
                return None, "if block close"
            if c == "} else {":
                succ[i] = [nxt(i)]   # entered only as the else branch (the then-branch's end jumps past it, below)
            else:
                succ[i] = [nxt(i), nxt(j)]   # false: past the close (into the else body when the close is '} else {')
            owner[j] = i
            continue
        if c == "}" or c == "} else {":
            succ[i] = [nxt(i)]
            continue
        if re.search(r"\bctx\b(?!\s*\.)", c) or CALL_MACROS.search(c):
            sync[i] = True
        succ[i] = [nxt(i)]
    # The then-body's end ('} else {' reached by falling through) continues past the else block.
    for i, c in enumerate(codes):
        if c == "} else {":
            j = close.get(i)
            # predecessors falling into '} else {' from the then-body: redirect them past the else block
            for p in range(n):
                if succ[p] and i in succ[p] and not IF_BLOCK.match(codes[p]):
                    succ[p] = [nxt(j) if s == i else s for s in succ[p]]
    # Forward data flow: registers that may differ from ctx on entry to each statement.
    regset = set(regs)
    wr = [writes_of(codes[i], regset) if codes[i] else set() for i in range(n)]
    din = [None] * (n + 1)
    din[0] = frozenset()
    work = [0]
    while work:
        i = work.pop()
        if i >= n:
            continue
        d = din[i]
        out = frozenset(wr[i]) if sync[i] else d | wr[i]
        for s in succ[i]:
            if s <= n and (din[s] is None or not out <= din[s]):
                din[s] = out if din[s] is None else din[s] | out
                work.append(s)
    end_dirty = din[n] or frozenset()

    def stores(d, ind):
        return [f"{ind}ctx.{r} = l_{r};\n" for r in regs if r in d]

    def reloads(skip, ind):
        return [f"{ind}l_{r} = ctx.{r};\n" for r in regs if r not in skip]

    out = [lines[0]]
    done_decl = False
    for i, l in enumerate(rbody):
        c = codes[i]
        ind = l[: len(l) - len(l.lstrip())] or "\t"
        if not done_decl and c == "PPC_FUNC_PROLOGUE();":
            out.append(l)
            out.append(f"\t{TAG}\n")
            for r in regs:
                kind = "PPCVRegister" if r[0] == "v" else "PPCRegister"
                out.append(f"\t{kind} l_{r} = ctx.{r};\n")
            done_decl = True
            continue
        d = din[i] if din[i] is not None else frozenset()
        if is_ret[i] and c != "return;":
            m = IF_RETURN.match(c)
            st = stores(d, ind + "\t")
            if st:
                out.append(f"{ind}if ({m.group(1)}) {{\n")
                out.extend(st)
                out.append(f"{ind}\treturn;\n{ind}}}\n")
            else:
                out.append(l)
            continue
        if is_ret[i]:
            out.extend(stores(d, ind))
            out.append(l)
            continue
        if sync[i]:
            st, rl = stores(d, ind), reloads(wr[i], ind)
            m = re.match(r"^if \((.*)\) (.+;)$", c)
            if m and not c.endswith("{"):
                out.append(f"{ind}if ({m.group(1)}) {{\n")
                out.extend(stores(d, ind + "\t"))
                out.append(f"{ind}\t{m.group(2)}\n")
                out.extend(reloads(wr[i], ind + "\t"))
                out.append(f"{ind}}}\n")
                continue
            out.extend(st)
            out.append(l)
            out.extend(rl)
            continue
        out.append(l)
    if din[n] is not None:
        out.extend(stores(end_dirty, "\t"))
    out.append(lines[-1])
    return out, f"{len(regs)} registers"


def split_functions(text_lines):
    """Yields (start, end) line index pairs of each generated function (end = its closing '}' line)."""
    i, n = 0, len(text_lines)
    while i < n:
        m = FUNC_START.match(text_lines[i])
        if not m:
            i += 1
            continue
        j = i + 1
        while j < n and text_lines[j].rstrip("\r\n") != "}":
            j += 1
        yield m.group(1), i, j
        i = j + 1


def apply_file(path, hot, ab, dry):
    lines = path.read_bytes().decode("utf-8", errors="surrogateescape").splitlines(keepends=True)
    out, stats = [], {}
    pos = 0
    changed = 0
    for name, s, e in split_functions(lines):
        if name not in hot:
            continue
        new, why = transform(name, lines[s:e + 1])
        stats[name] = why
        if new is None:
            continue
        out.extend(lines[pos:s])
        if ab:
            orig = lines[s:e + 1]
            out.append(f"// original of the register-local copy below ({TAG[3:]})\n")
            out.append(f"static PPC_FUNC(__imp__{name}__o) {{\n")
            out.extend(orig[1:])
            new = list(new)
            new.insert(1, f"\tif (__builtin_expect(!lsw_loc_on, 0)) {{ __imp__{name}__o(ctx, base); return; }}\n")
        out.extend(new)
        pos = e + 1
        changed += 1
    if not changed:
        return 0, stats
    out.extend(lines[pos:])
    text = "".join(out)
    if ab and "lsw_loc_on;" not in text.split("PPC_FUNC_IMPL", 1)[0]:
        decl = 'extern "C" unsigned char lsw_loc_on;   // log150: 0 = the originals (A/B letter l, kernel_stubs.cpp)\n'
        k = text.find("PPC_FUNC_IMPL")
        k = text.rfind("\n", 0, k) + 1
        # before the first function definition or original
        k2 = text.find("// original of the register-local copy")
        if 0 <= k2 < k:
            k = k2
        text = text[:k] + decl + text[k:]
    if not dry:
        path.write_bytes(text.encode("utf-8", errors="surrogateescape"))
    return changed, stats


def main(argv):
    if "--selftest" in argv:
        return selftest()
    out_dir = pathlib.Path(argv[0])
    keep = out_dir / "localize_orig"
    if "--revert" in argv:
        n = 0
        for f in sorted(keep.glob("*.cpp")):
            shutil.copyfile(f, out_dir / f.name)
            n += 1
        print(f"[localize] {n} files put back from {keep}")
        return 0
    hot = set()
    for line in open(argv[argv.index("--list") + 1]):
        p = line.split()
        if p and not p[0].startswith("#"):
            hot.add(p[0])
    ab = "--no-ab" not in argv
    global LOOPS_ONLY
    LOOPS_ONLY = "--all" not in argv
    dry = "--dry" in argv
    total, refused = 0, {}
    files = sorted(out_dir.glob("ppc_recomp.*.cpp"), key=lambda p: int(p.suffixes[0][1:]))
    for f in files:
        text = f.read_bytes()
        if b"PPC_FUNC_IMPL" not in text:
            continue
        if not dry and not (keep / f.name).exists():
            names = set(re.findall(rb"PPC_FUNC_IMPL\(__imp__(sub_[0-9A-F]{8})\)", text))
            if not any(n.decode() in hot for n in names):
                continue
            keep.mkdir(exist_ok=True)
            shutil.copyfile(f, keep / f.name)
        changed, stats = apply_file(f, hot, ab, dry)
        total += changed
        for name, why in stats.items():
            if not why.endswith("registers"):
                refused[name] = why
    print(f"[localize] {total} functions made register-local; {len(refused)} refused; {len(hot)} listed")
    reasons = {}
    for why in refused.values():
        reasons[why] = reasons.get(why, 0) + 1
    for why, k in sorted(reasons.items(), key=lambda x: -x[1]):
        print(f"[localize]   refused, {why}: {k}")
    return 0


SAMPLE = """PPC_FUNC_IMPL(__imp__sub_82000000) {
\tPPC_FUNC_PROLOGUE();
\tPPCRegister r11{};
\tPPCRegister ctr{};
\t// li r10,8
\tctx.r10.s64 = 8;
\tctr.u64 = ctx.r10.u64;
loc_82000010:
\tLSW_GUEST_BARRIER();
\tctx.r10.u64 = PPC_LOAD_U64(ctx.r5.u32 + 0);
\tctx.r5.s64 = ctx.r5.s64 + 8;
\t--ctr.u64;
\tif (ctr.u32 != 0) goto loc_82000010;
\tif (cr6.eq) return;
\tctx.r3.s64 = 1;
\tsub_82000100(ctx, base);
\tctx.r4.s64 = ctx.r3.s64;
\tsub_82000100(ctx, base);
\tif (cr6.eq) {
\t\tctx.r6.s64 = 2;
\t} else {
\t\tctx.r7.s64 = 3;
\t}
\treturn;
}
"""


def selftest():
    global LOOPS_ONLY
    LOOPS_ONLY = False   # the sample checks the data flow on every register
    lines = SAMPLE.splitlines(keepends=True)
    new, why = transform("sub_82000000", lines)
    text = "".join(new)
    print(text)
    assert "ctx.r10.s64" not in text and "l_r10.s64 = 8;" in text
    # before the first call: r10 and r5 are dirty from the loop, r3 just written
    first_call = text.index("sub_82000100")
    before = text[:first_call]
    for r in ("r3", "r5", "r10"):
        assert f"ctx.{r} = l_{r};" in before, r
    # the conditional return stores what is dirty there (r5, r10)
    assert "if (cr6.eq) {\n\t\tctx.r5 = l_r5;\n\t\tctx.r10 = l_r10;\n\t\treturn;" in text
    # second call stores only r4 (written since the first call)
    seg = text[first_call + 10:]
    seg = seg[: seg.index("sub_82000100")]
    assert "ctx.r4 = l_r4;" in seg and "ctx.r5 = l_r5;" not in seg, seg
    # final return stores r6 and r7 (either branch)
    tail = text[text.rindex("} else {"):]
    assert "ctx.r6 = l_r6;" in tail[tail.index("}\n", 10):] and "ctx.r7 = l_r7;" in tail[tail.index("}\n", 10):], tail
    print("[localize] selftest passed")
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]) or 0)
