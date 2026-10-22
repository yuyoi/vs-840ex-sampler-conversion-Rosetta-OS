"""ERAM address-wrap probe: core 1 delay line write @0, read @K; a 1 kHz burst in, find when it comes back out.
usage: python -I work/eramwrap.py K [secs]"""
import os, sys, time
sys.path.insert(0, 'tools')
import numpy as np, wave
import vssamp, vsdsp, winmidi as wm
from vssamp import E, SH6, SH7
from vsremote import VS, ROOT
K = int(sys.argv[1], 0); secs = float(sys.argv[2]) if len(sys.argv) > 2 else 3
S = vssamp.START
prog = [0] * (vssamp.END - S)
def put(i, w): prog[i] = w
put(0, E(0x24, 0x17, 3, 64))                       # B = g[17]
put(3, E(0x34, 0xEB, SH7, 0))                      # eramwr = sat(B)
put(4, 0x10 << 23)                                 # WRITE start, imm 0
put(10, 0x08 << 23)                                # READ start, imm K
for k, f in enumerate(vssamp.imm_fields(K)): prog[11 + k] |= f << 23
put(22, E(0x34, 0xCC, SH7, 0))                     # i[FC] = eramrd
put(23, E(0x04, 0xFC, SH6, 64))                    # A = i[FC]
put(26, E(0x38, vssamp.OUT_G, SH7, 0))             # g[B6] = sat(A)
live1 = open('work/live_core1.bin', 'rb').read(); live0 = open('work/live_core0.bin', 'rb').read()
vs = VS()
try:
    vs.dspw(1, 0x1D, vssamp.to_bytes(0))
    for i, w in enumerate(prog): vs.dspw(1, S + i, vssamp.to_bytes(w))
    blk = vsdsp.to_bytes(vsdsp.block(*vsdsp.MODES['SAMP']))
    for k in range(vsdsp.TEST_LEN): vs.dspw(0, vsdsp.TEST_AT + k, blk[4 * k:4 * k + 4])
    time.sleep(0.3)
    r = wm.Rec('focusrite', 48000); p = wm.Play('focusrite', 48000)
    t0 = time.time(); p.tone(1000, int(float(os.environ.get("TONE_MS", "300"))), level=0.2)
    while time.time() < t0 + secs: r.poll(); time.sleep(0.01)
    path = os.path.join(ROOT, 'work', 'cap_wrap.wav'); r.stop(path); p.close()
    w = wave.open(path); fs = w.getframerate(); ch = w.getnchannels()
    x = np.frombuffer(w.readframes(w.getnframes()), '<i2').astype(float).reshape(-1, ch)[:, 0] / 32768
    hop = fs // 100; env = np.array([np.sqrt((x[i:i + hop] ** 2).mean()) for i in range(0, len(x) - hop, hop)])
    db = 20 * np.log10(env + 1e-9); on = np.where(db > db.min() + 20)[0]
    print('K=0x%X: floor %.1f dB, peak %.1f dB, burst at %s s' % (K, db.min(), db.max(), (on[0] / 100, on[-1] / 100) if len(on) else None))
finally:
    for i in [0x1D] + list(range(vssamp.START, vssamp.END)): vs.dspw(1, i, live1[4 * i:4 * i + 4])
    for k in range(vsdsp.TEST_LEN):
        i = vsdsp.TEST_AT + k; vs.dspw(0, i, live0[4 * i:4 * i + 4])
    vs.close()
