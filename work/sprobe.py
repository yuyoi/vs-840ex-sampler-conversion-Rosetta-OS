"""live probes on the loaded sampler (after samplive --keep): route voice internals to g[B6]"""
import os, sys, time
sys.path.insert(0, 'tools')
import vssamp, winmidi as wm
from vssamp import E, SH6, SH7, vslot
from vsremote import VS, analyse, ROOT
NV = 4
_, params, _ = vssamp.build(NV)
vs = VS(); cur = {}
d = b''.join(vs.read(0x5B4BFA + 4 * vssamp.START + k, 64) for k in range(0, 4 * (vssamp.END - vssamp.START), 64))
for i in range(vssamp.END - vssamp.START): cur[vssamp.START + i] = vssamp.from_bytes(d[4 * i:4 * i + 4])
def state(on, coefs, over={}):
    ws = vssamp.words(NV, False, on)
    for n, c in coefs.items(): ws[params[n] - vssamp.START] = vssamp.set_coef(ws[params[n] - vssamp.START], c)
    for i, w in over.items(): ws[i - vssamp.START] = w
    for k, w in enumerate(ws):
        i = vssamp.START + k
        if cur.get(i) != w: vs.dspw(1, i, vssamp.to_bytes(w)); cur[i] = w
def cap(secs=0.4):
    r = wm.Rec('focusrite', 48000); end = time.time() + secs
    while time.time() < end: r.poll(); time.sleep(0.01)
    p = os.path.join(ROOT, 'work', 'cap.wav'); r.stop(p); c, f, db = analyse(p)[0]; return '%.1f Hz %.1f dBFS' % (f, db)
m = vssamp.V0 + vssamp.VSTRIDE * NV
base = {'age_g': 64}
for v in range(NV): base.update({'v%d_g' % v: 64, 'v%d_t' % v: 0, 'v%d_d1' % v: 32})
try:
    for v in (0, 1):
        on = dict(base); on['v%d_t' % v] = 100
        smp, out = vslot(v, 3), vslot(v, 4)
        probes = [('out (normal mix)', {}),
                  ('i[SMP] pre-level', {m: E(0x04, smp, SH6, 64)}),
                  ('i[FC] last eramrd', {m: E(0x04, 0xFC, SH6, 64)}),
                  ('mix only this OUT', {m: E(0x04, out, SH6, 64), m + 1: 0, m + 2: 0, m + 3: 0})]
        for name, over in probes:
            rs = dict(on); rs['v%d_g' % v] = 0; state((v,), rs, over); time.sleep(0.02)
            state((v,), on, over); time.sleep(0.02)
            print('voice %d %-20s %s' % (v, name, cap()))
        state((), base)
finally:
    state((), base); vs.close()
