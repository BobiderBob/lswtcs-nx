# Pack and check for the uam console test (uamtest.nro).
#   pack <dir of STAGE_HASH.glsl> <in.bin>       every GLSL stage into one file the NRO reads
#   check <out.bin> <dir of STAGE_HASH.dksh>     each DKSH the NRO made against the host uam's, byte for byte, and its times
# The GLSL files are the ones private/session-tools/uam_check.py writes (samplers already numbered per stage), and the
# .dksh beside them are the host uam's.
# in.bin:  "LUAI", u32 count, then per stage: u8 stage (uam order: 0 vert, 3 geom, 4 frag), char[16] hash, u32 len, GLSL.
# out.bin: "LUAO", u32 count, then per stage: u8 stage, char[16] hash, u8 ok, u32 microseconds, u32 len, DKSH.
import os, struct, sys, statistics

STAGE = {'vert': 0, 'geom': 3, 'frag': 4}
NAME = {v: k for k, v in STAGE.items()}

def pack(src, dst):
    items = []
    for n in sorted(os.listdir(src)):
        if not n.endswith('.glsl'):
            continue
        st, h = n[:-5].split('_')
        items.append((STAGE[st], h.encode(), open(os.path.join(src, n), 'rb').read()))
    with open(dst, 'wb') as f:
        f.write(b'LUAI' + struct.pack('<I', len(items)))
        for st, h, g in items:
            f.write(struct.pack('<B16sI', st, h, len(g)) + g)
    print(f'{len(items)} stages, {os.path.getsize(dst)} bytes -> {dst}')

def check(out, ref):
    b = open(out, 'rb').read()
    assert b[:4] == b'LUAO', 'not an out.bin'
    n, = struct.unpack_from('<I', b, 4); o = 8
    same = diff = fail = missing = 0; times = {}
    for _ in range(n):
        st, h, ok, us, ln = struct.unpack_from('<B16sBII', b, o); o += 26
        d = b[o:o + ln]; o += ln
        name = f'{NAME[st]}_{h.decode()}'
        times.setdefault(NAME[st], []).append(us / 1000)
        if not ok:
            fail += 1; print('FAILED on the NRO:', name); continue
        p = os.path.join(ref, name + '.dksh')
        if not os.path.exists(p):
            missing += 1; continue
        if open(p, 'rb').read() == d:
            same += 1
        else:
            diff += 1; print('DIFFERS:', name)
    print(f'{n} stages: {same} identical to the host uam, {diff} differ, {fail} failed, {missing} without a host DKSH')
    for st, v in sorted(times.items()):
        v.sort()
        print(f'{st}: {len(v)} stages, ms median {statistics.median(v):.1f}, p90 {v[int(len(v) * .9)]:.1f}, max {v[-1]:.1f}, '
              f'sum {sum(v) / 1000:.1f} s')

if __name__ == '__main__':
    {'pack': pack, 'check': check}[sys.argv[1]](sys.argv[2], sys.argv[3])
