"""live sampler test over the MIDI + audio loop (no flash): load vssamp into core 1 + the SAMP mix block into core 0,
record the PC's tone from INPUT 1, play it back pitched, check the frequencies. Restores Roland's words at the end.
usage: python -I work/samplive.py [--hz 1000] [--keep]"""
import os, sys, time
sys.path.insert(0, 'tools')
import vssamp, vsdsp, winmidi as wm
from vsremote import VS, analyse, opt, ROOT

hz = float(opt('--hz', '1000')); keep = '--keep' in sys.argv
plan = [(int(a), float(b)) for a, b in (x.split(':') for x in opt('--plan', '0:1,1:1.5,2:0.5,3:1.4983').split(','))]
C1IMG, C0IMG = 0x5B4BFA, 0x5B3FFA
live1 = open('work/live_core1.bin', 'rb').read(); live0 = open('work/live_core0.bin', 'rb').read()
NV = vssamp.NVOICES
vssamp.V0 = vssamp.G + int(opt('--v0', '30'))
_, params, _ = vssamp.build(NV)
cur = {}                                     # index -> word as loaded


def wr(vs, core, idx, word4):
    vs.dspw(core, idx, word4)


def load_region(vs, rec=False, on=(), coefs=None, only_changed=True):
    ws = vssamp.words(NV, rec, on)
    for name, c in (coefs or {}).items(): ws[params[name] - vssamp.START] = vssamp.set_coef(ws[params[name] - vssamp.START], c)
    for k, w in enumerate(ws):
        i = vssamp.START + k
        if only_changed and cur.get(i) == w: continue
        wr(vs, 1, i, vssamp.to_bytes(w)); cur[i] = w


def verify(vs, core, start, words4):
    base = (C1IMG if core else C0IMG) + 4 * start
    got = b''.join(vs.read(base + k, 64) for k in range(0, len(words4), 64))[:len(words4)]
    bad = [start + k // 4 for k in range(0, len(words4), 4) if got[k:k + 4] != words4[k:k + 4]]
    return bad


def capture(secs, play_hz=0):
    r = wm.Rec('focusrite', 48000)
    p = wm.Play('focusrite', 48000) if play_hz else None
    if p: p.tone(play_hz, int(secs * 1000) + 200, level=0.2)
    end = time.time() + secs
    while time.time() < end: r.poll(); time.sleep(0.01)
    path = os.path.join(ROOT, 'work', 'cap.wav'); r.stop(path)
    if p: p.close()
    return analyse(path)


vs = VS()
coefs = {'age_g': 64}
for v in range(NV): coefs.update({'v%d_t' % v: 0, 'v%d_g' % v: 64})
try:
    print('VS:', vs.ping())
    t0 = time.time()
    load_region(vs, False, (), coefs, only_changed=False)
    for i, w in vssamp.HEAD_PATCH.items(): wr(vs, 1, i, vssamp.to_bytes(w))
    blk = vsdsp.to_bytes(vsdsp.block(*vsdsp.MODES['SAMP']))
    for k in range(vsdsp.TEST_LEN): wr(vs, 0, vsdsp.TEST_AT + k, blk[4 * k:4 * k + 4])
    print('loaded in %.1f s' % (time.time() - t0))
    exp1 = b''.join(vssamp.to_bytes(cur[i]) for i in range(vssamp.START, vssamp.END))
    print('verify core1:', verify(vs, 1, vssamp.START, exp1)[:10], 'core0:', verify(vs, 0, vsdsp.TEST_AT, blk)[:10])
    print('silence (sampler idle):', capture(0.6))
    # record: PC tone into INPUT 1; writes on, AGE reset at the start of the take
    r = wm.Rec('focusrite', 48000); p = wm.Play('focusrite', 48000); p.tone(hz, 2200, level=0.2)
    time.sleep(0.4)
    coefs['age_g'] = 0; load_region(vs, True, (), coefs)
    coefs['age_g'] = 64; load_region(vs, True, (), coefs)
    t_rec = time.time(); time.sleep(1.2)
    load_region(vs, False, (), coefs); print('take %.2f s' % (time.time() - t_rec))
    while p and time.time() < t_rec + 1.8: r.poll(); time.sleep(0.01)
    r.stop(os.path.join(ROOT, 'work', 'cap_rec.wav')); p.close()
    print('monitor while recording (core 0 has no thru in SAMP mode, expect silence):', analyse(os.path.join(ROOT, 'work', 'cap_rec.wav')))
    for v, ratio in plan:
        c2, c1, c0 = vssamp.delta_fields(ratio)
        coefs.update({'v%d_d2' % v: c2, 'v%d_d1' % v: c1, 'v%d_d0' % v: c0, 'v%d_g' % v: 0})
        load_region(vs, False, (v,), coefs)
        coefs.update({'v%d_g' % v: 64, 'v%d_t' % v: 100}); load_region(vs, False, (v,), coefs)
        res = capture(0.5)
        coefs['v%d_t' % v] = 0; load_region(vs, False, (), coefs)
        print('voice %d ratio %.3f: expect %.0f Hz ->' % (v, ratio, hz * ratio), ['ch%d %.1f Hz %.1f dBFS' % (c + 1, f, db) for c, f, db in res])
finally:
    if not keep:
        for i in list(vssamp.HEAD_PATCH) + list(range(vssamp.START, vssamp.END)): wr(vs, 1, i, live1[4 * i:4 * i + 4])
        for k in range(vsdsp.TEST_LEN):
            i = vsdsp.TEST_AT + k; wr(vs, 0, i, live0[4 * i:4 * i + 4])
        print('restored Roland words')
    vs.close()
