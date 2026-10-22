"""Rosetta sampler for the VS-840EX core 1 (the ESP2 core with the external delay RAM), checked in esp.py.

Port of the SP-808 KEYS voice (sp808/tools/keysdsp.py, proven on hw) without the oscillators / filter.
Core 1 after a Rosetta boot (no song load) runs Roland's routing at 0x00-0x75 and an ERAM clear loop at
0x76-0x290; the sampler replaces the clear loop. Core 1 executes ~0x291 words per sample like core 0.

Model (phases 16.8 fixed point in 24-bit IRAM words, raw stores so they wrap):
  AGE   += 256 per sample (host: coef 'age_g' 0 for a moment = reset at the take's start)
  record: g[17] (INPUT 1) is written to ERAM at pos + 0, 0x10000, 0x20000, 0x30000 every sample while the host
          has the 4 write starts on (4 copies: ERAM is 2^17 or 2^18 words; the copies keep the 16-bit wrap of
          AGE - PHI pointing at the take, so a take is up to 65536 samples = 1.48 s)
  voice v: PHI_v += DELTA_v (256 * pitch ratio, 3 coefficient fields), reset by 'v_g' 0 for a moment;
           X = AGE - PHI_v -> two ERAM reads (+0 / +1) interpolated with the fraction; LVL_v one-pole to t * 2^15.
  out:  the voices' sum -> g[B6]; core 0 reads it at g[B7] (vsdsp.block, 'samp' level) and mixes it to the outputs.
Host writes whole words (ROM 0x5A3A: 4 bytes = 3-byte ROM-order word + E byte = DSP bits 27-24).
"""
import os, sys
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import esp

E = esp.encode
SH7, SH6, SH5, SH3 = 0, 1, 2, 3
START, END = 0x76, 0x291                       # our region in core 1 (Roland's ERAM clear loop)
NVOICES = 4
IN_G = 0x17                                    # INPUT 1
OUT_G = 0xB6                                   # voice sum; core 0 reads g[B7] (write m, read m + 1: Roland's pattern)
AGE, REC = 0x60, 0x62
FC, FD = 0xFC, 0xFD                            # eramrd landing cells (0x34 mem 0xCC / 0xCD)
def vslot(v, k): return 0x68 + 12 * v + 2 * k
PHI, LVL, NX, SMP, OUT = range(5)
G = START
V0, VSTRIDE = G + 32, 50
BIAS = (127, 127, 2)                           # A += 0x400000 * c >> 3 each: sum 256 -> 2^27 = +32768 samples in eramvar
LOOP = 0x10000                                 # ERAM loop length in samples (= the 16.8 phase wrap)
# Roland's head writes 0 to ERAM pos + 0 every sample (word 0x1D: WRITE start, 0x21 eramwr = B = 0): with the clear
# loop gone that still sweeps the whole ERAM every 2^18 samples (5.9 s) and wiped the takes on hw. Off for Rosetta.
HEAD_PATCH = {0x1D: 0}


def op30(mck, acc_b=False, clear=True, flip=False, mem=0):
    coef = (mck << 5) | (0x10 if flip else 0) | (0x02 if acc_b else 0) | (0 if clear else 1)
    return E(0x30, mem, SH7, coef)


def dmac(acc_b=False):
    return E(0x34, 0xC6 | (0x20 if acc_b else 0), SH7, 0)


def imm_fields(imm):
    return [imm & 0x1F, (imm >> 5) & 0x1F, (imm >> 10) & 0x1F, (imm >> 15) & 0x1F]


def build(nvoices=NVOICES):
    """-> (words for START..END-1 as a dict {index: DSP word}, params {name: index}, eram {name: (index, mode, imm)})"""
    prog = {}; params = {}; eram = {}
    def put(w, word, name=None):
        assert START <= w < END and w not in prog, 'word %03X' % w
        prog[w] = word
        if name: params[name] = w
    def eram_at(w, mode, imm, name):
        """an ERAM transaction starting at word w: mode in the start word, imm in the next 4 words' E fields"""
        eram[name] = (w, mode, imm)
    g = G
    # ERAM = a loop of exactly 65536 samples: every sample writes pos + 0 with either the input (record) or what it
    # wrote 65536 samples ago (read at pos + 0x10000, hold). The take repeats every 1.48 s, so AGE - PHI (16.8, wraps
    # at 65536) always points at it; nothing reaches past offset bit 16 (bit 17 misbehaves on the VS, hw probes).
    put(g + 0, E(0x04, AGE + 1, SH6, 64), 'age_g')           # A = AGE_old * 1        (0 = reset)
    put(g + 1, E(0x00, 2, SH7, 32))                           # A += 0x400 * 32 >> 7 = 256
    put(g + 2, 0); eram_at(g + 2, 0x08, LOOP, 'loop_rd')      # READ pos + 0x10000, commits at g+12
    put(g + 4, E(0x40, AGE, SH7, 0))                          # i[AGE] = raw(A(+1))
    put(g + 14, E(0x34, 0xCC, SH7, 0))                        # i[FC] = eramrd (65536 samples ago)
    put(g + 15, E(0x14, FC, SH6, 64), 'rec_fb')               # B = old * fb >> 6     (hold: 64, record: 0)
    put(g + 16, E(0x20, IN_G, 3, 0), 'rec_in')                # B += g[17] * in >> 6  (hold: 0, record: 64)
    put(g + 19, E(0x34, 0xEB, SH7, 0))                        # eramwr = sat(B(+16))
    put(g + 20, 0); eram_at(g + 20, 0x10, 0, 'loop_wr')       # WRITE pos + 0, commits at g+30
    sm_end = None
    for v in range(nvoices):
        b = V0 + VSTRIDE * v
        phi, lvl, nx, smp, out = (vslot(v, k) for k in (PHI, LVL, NX, SMP, OUT))
        put(b + 0, E(0x14, lvl + 1, SH6, 63), 'v%d_lvlk' % v)  # B = L_old * 63/64
        put(b + 1, E(0x10, 3, SH7, 0), 'v%d_t' % v)            # B += t * 512
        put(b + 2, E(0x04, phi + 1, SH6, 64), 'v%d_g' % v)     # A = PHI_old * 1       (0 = reset)
        put(b + 3, E(0x00, 3, SH7, 0), 'v%d_d2' % v)           # A += c2 * 512
        put(b + 4, E(0x5C, lvl, SH7, 0))                       # i[LVL] = sat(B(+1))
        put(b + 5, E(0x00, 2, SH7, 0), 'v%d_d1' % v)           # A += c1 * 8
        put(b + 6, E(0x00, 1, SH7, 0), 'v%d_d0' % v)           # A += c0 / 8
        put(b + 7, E(0x34, 0xA5, SH7, 0))                      # mc2 = sat(B(+4)) = L_new
        put(b + 9, E(0x44, phi, SH6, 64))                      # i[PHI] = raw(A(+6)); A = PHI_new
        put(b + 10, E(0x00, AGE, SH6, -64 & 0xFF))             # A -= AGE              -> -X
        put(b + 11, E(0x00, 4, SH6, -128 & 0xFF))              # A -= 0x800000         -> -X' = -(X + half the loop)
        put(b + 14, E(0x44, nx, SH3, -128 & 0xFF))             # i[NX] = raw(A(+11)) (wraps); A = 16 X' (signed)
        # + half the loop back: offset = X mod 65536 in 0..65535 (never negative = never bit 17, always the latest pass)
        for k, c in enumerate(BIAS): put(b + 15 + k, E(0x00, 4, SH3, c))
        o = 4
        put(b + 16 + o, E(0x34, 0xC7, SH7, 0), 'v%d_rdA' % v)  # eramvar = A(+17) = 16 (X' + 2^23) = 16 (X mod 2^24)
        eram_at(b + 16 + o, 0x18, 0, 'v%d_rdA' % v)            # READvar +0, commits at +10
        put(b + 22 + o, 0)
        eram_at(b + 22 + o, 0x18, 2, 'v%d_rdB' % v)            # READvar +1 sample
        put(b + 30 + o, E(0x34, 0xCC, SH7, 0))                 # i[FC] = eramrd (read A)
        put(b + 33 + o, op30(6, acc_b=True, flip=True, mem=FC))   # B = i[FC] * (1 - frac)
        put(b + 34 + o, dmac(acc_b=True))
        put(b + 35 + o, E(0x34, 0xCD, SH7, 0))                 # i[FD] = eramrd (read B)
        put(b + 36 + o, op30(6, acc_b=True, clear=False, mem=FD))  # B += i[FD] * frac
        put(b + 37 + o, dmac(acc_b=True))
        put(b + 40 + o, E(0x1C, smp, SH7, 0))                  # i[SMP] = sat(B); B = 0
        put(b + 41 + o, op30(2, acc_b=True, mem=smp))          # B = SMP * L
        put(b + 42 + o, dmac(acc_b=True))
        put(b + 45 + o, E(0x1C, out, SH7, 0))                  # i[OUT] = sat(B); B = 0
    m = V0 + VSTRIDE * nvoices
    for v in range(nvoices):
        put(m + v, E(0x04 if v == 0 else 0x00, vslot(v, OUT), SH6, 64))
    put(m + nvoices + 2, E(0x38, OUT_G, SH7, 0))               # g[B6] = sat(A(+n-1))
    assert m + nvoices + 2 < END, 'program too long: %03X' % (m + nvoices + 2)
    return prog, params, eram


def words(nvoices=NVOICES, rec=False, voices_on=()):
    """full region START..END-1 as DSP words with the ERAM fields applied (rec: the loop takes the input instead of its
    own past; voices_on = the voices whose two reads are on)"""
    prog, params, eram = build(nvoices)
    w = [prog.get(i, 0) for i in range(START, END)]
    w[params['rec_fb'] - START] = set_coef(w[params['rec_fb'] - START], 0 if rec else 64)
    w[params['rec_in'] - START] = set_coef(w[params['rec_in'] - START], 64 if rec else 0)
    for name, (at, mode, imm) in eram.items():
        on = name.startswith('loop') or int(name[1:name.index('_')]) in voices_on
        if not on: continue
        w[at - START] |= mode << 23
        for k, f in enumerate(imm_fields(imm)): w[at + 1 + k - START] |= f << 23
    return w


def to_bytes(w):
    """DSP word (with E bits 27-23) -> the 4 bytes ROM 0x5A3A takes"""
    return esp.dsp_to_rom(w & 0xFFFFFF).to_bytes(3, 'big') + bytes([(w >> 24) & 0xF])


def from_bytes(b):
    return esp.rom_to_dsp(int.from_bytes(b[:3], 'big')) | ((b[3] & 0xF) << 24)


FS = 44100
def delta_fields(ratio):
    """DELTA = round(ratio * 256) = 512 c2 + 8 c1 + c0 / 8 (c0 a multiple of 8)"""
    d = int(round(ratio * 256)); c2, r = divmod(d, 512); c1, r = divmod(r, 8)
    return c2, c1, r * 8


def set_coef(w, c): return (w & ~0xFF) | (c & 0xFF)


# ---------------------------------------------------------------- simulation (live Roland head 0x00-0x75 + ours)
def live_head():
    root = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
    l = open(os.path.join(root, 'work', 'live_core1.bin'), 'rb').read()
    return [from_bytes(l[4 * i:4 * i + 4]) for i in range(START)]


def simulate(f_in=1000.0, rec_s=0.3, ratios=(1.0, 1.5, 0.5, 2 ** (7 / 12)), lg2=17, wait=3000):
    import math
    nv = len(ratios)
    prog = live_head() + words(nv) + [0] * (768 - END)
    for i, w in HEAD_PATCH.items(): prog[i] = w
    _, params, eram_t = build(nv)
    gram = [0] * 256; eram = esp.Eram(lg2)
    core = esp.Core(prog, gram, eram, name='core1')
    def region(rec, on):
        prog[START:END] = words(nv, rec, on)
        for v in range(nv):                                    # keep the host's coefficient writes
            for n in ('t', 'g', 'd2', 'd1', 'd0'): prog[params['v%d_%s' % (v, n)]] = set_coef(prog[params['v%d_%s' % (v, n)]], coefs.get((v, n), 0))
        prog[params['age_g']] = set_coef(prog[params['age_g']], coefs.get('age_g', 64))
        core.prog = prog
    coefs = {}
    def tick(s=0):
        core.wg(IN_G, s); core.run_sample(); eram.tick_sample()
        return core.rg(OUT_G + 1)
    region(False, ())
    for _ in range(300): tick()
    # record: writes on, AGE reset for one pass at the sine's start
    coefs['age_g'] = 0; region(True, ())
    n_rec = int(rec_s * FS)
    for n in range(n_rec):
        if n == 1: coefs['age_g'] = 64; region(True, ())
        tick(int(0.4 * 0x7FFFFF * math.sin(2 * math.pi * f_in * n / FS)))
    region(False, ())
    for _ in range(wait): tick()                                # time passes after the take
    res = []
    for v, r in enumerate(ratios):
        c2, c1, c0 = delta_fields(r)
        coefs.update({(v, 'd2'): c2, (v, 'd1'): c1, (v, 'd0'): c0, (v, 'g'): 0}); region(False, (v,))
        for _ in range(40): tick()
        coefs.update({(v, 'g'): 64, (v, 't'): 100}); region(False, (v,))
        ys = [tick() for _ in range(int(0.8 * rec_s / r * FS))][1500:]
        coefs[(v, 't')] = 0; region(False, ())
        for _ in range(800): tick()
        zc = sum(1 for a, b in zip(ys, ys[1:]) if a < 0 <= b)
        f = zc * FS / len(ys); pk = max(abs(y) for y in ys) / 0x7FFFFF
        res.append((v, r, f, f_in * r, pk))
        print('voice %d ratio %.4f: %.1f Hz (expect %.1f), peak %.3f' % res[-1])
    return res


if __name__ == '__main__':
    prog, params, eram = build()
    print('region %03X-%03X, last word %03X, %d words used' % (START, END - 1, max(prog), len(prog)))
    for lg2, wait in ((18, 200), (18, 30000), (18, 150000), (17, 100000)):
        print('ERAM 2^%d, playback %d samples after the take:' % (lg2, wait)); simulate(lg2=lg2, wait=wait)
