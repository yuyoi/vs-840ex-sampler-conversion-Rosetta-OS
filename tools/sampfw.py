"""Rosetta sampler, host side (H8S code emitted into an h8asm.Asm): loads vssamp's core-1 program, records, plays notes.

All DSP changes are whole-word writes through ROM 0x5A3A (latch in raw mode), each written twice (0x5A3A silently
skips a write while its own lock 0x5B5804 is set). A coefficient change = the word's template from flash with byte 0
(the ROM-order coefficient byte) replaced.
  sp_load            all of vssamp's region (voices' reads on, t = 0, hold) + Roland's ERAM zero-writer 0x1D off
  sp_rec_on / off    age reset + loop takes the input / loop holds its own past (take <= 1.48 s, longer wraps)
  sp_note(r0l note, r0h velocity, 0 = off)   round robin over the voices, pitch 2^((note - 60) / 12) from C4
  sp_all_off         every voice level to 0
RAM: SPLOADED, SPREC, SPRR, VNOTE[n], SCR[4] (ram .. ram + 8 + n).
"""
import os, sys
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import vssamp

DSP_WORD, DSP_LATCH, LATCH_SHADOW = 0x5A3A, 0x4DCA, 0x5B5801
NV = vssamp.NVOICES
LEVEL = 100                                         # note-on level (t): LVL target t * 2^15
ROOT_NOTE = 60


def region_words():
    """the loaded state: hold, all voices' reads on, levels 0, phases running"""
    return vssamp.words(NV, rec=False, voices_on=range(NV))


def note_fields(n):
    return vssamp.delta_fields(2 ** ((n - ROOT_NOTE) / 12))


def ram_size(): return 8 + NV + 4


def emit(a, ram):
    SPLOADED, SPREC, SPRR, VNOTE, SCR = ram, ram + 1, ram + 2, ram + 3, ram + 3 + NV + 1
    _, params, _ = vssamp.build(NV)
    S = vssamp.START

    def latch_raw():
        a.mov_b_from_abs(LATCH_SHADOW, 'r0l'); a.and_b_imm(0xFE, 'r0l'); a.mov_b_to_abs('r0l', LATCH_SHADOW)
        a.mov_w_imm(3, 0); a.jsr(DSP_LATCH)

    # ---- sp_wr(r4 = word index, er5 = 4 bytes): core 1, twice ----
    a.label('sp_wr')
    for _ in range(2):
        a.mov_w_rr(4, 0); a.shll_w(0); a.shll_w(0); a.raw(bytes([0x79, 0x40, 0x10, 0x00]))   # or.w #0x1000,r0
        a.mov_l_rr(5, 1); a.jsr(DSP_WORD)
    a.rts()

    # ---- sp_coef(r4 = word index, r6l = coefficient) ----
    a.label('sp_coef')
    a.push_l(5)
    a.mov_w_rr(4, 0); a.add_w_imm(-S & 0xFFFF, 0); a.extu_l(0); a.shll_l2(0)
    a.mov_l_imm('sp_words', 5); a.add_l_rr(0, 5)
    for k in range(4):
        a.mov_b_ld_disp(k, 5, 'r0l'); a.mov_b_to_abs('r0l', SCR + k)
    a.mov_b_to_abs('r6l', SCR)
    latch_raw()
    a.mov_l_imm(SCR, 5); a.bsr16('sp_wr')
    a.pop_l(5)
    a.rts()

    def coef(name, c=None):
        """r6l = c (or keep r6l) -> word params[name]"""
        if c is not None: a.mov_b_imm(c, 'r6l')
        a.mov_w_imm(params[name], 4); a.bsr16('sp_coef')

    # ---- sp_load ----
    a.label('sp_load')
    for r in (4, 5, 6): a.push_l(r)
    latch_raw()
    a.mov_w_imm(S, 4); a.mov_l_imm('sp_words', 5)
    a.label('sl_lp')
    a.push_l(5); a.bsr16('sp_wr'); a.pop_l(5)
    a.adds4(5); a.add_w_imm(1, 4); a.cmp_w_imm(vssamp.END, 4); a.bne('sl_lp')
    for i in vssamp.HEAD_PATCH:
        assert vssamp.HEAD_PATCH[i] == 0
        a.mov_w_imm(i, 4); a.mov_l_imm('sp_zero', 5); a.bsr16('sp_wr')
    a.mov_b_imm(0xFF, 'r0l')
    for v in range(NV): a.mov_b_to_abs('r0l', VNOTE + v)
    a.mov_b_imm(0, 'r0l'); a.mov_b_to_abs('r0l', SPREC); a.mov_b_to_abs('r0l', SPRR)
    a.mov_b_imm(1, 'r0l'); a.mov_b_to_abs('r0l', SPLOADED)
    for r in (6, 5, 4): a.pop_l(r)
    a.rts()

    # ---- sp_rec_on / sp_rec_off ----
    a.label('sp_rec_on')
    for r in (4, 6): a.push_l(r)
    coef('age_g', 0); coef('rec_fb', 0); coef('rec_in', 64); coef('age_g', 64)
    a.mov_b_imm(1, 'r0l'); a.mov_b_to_abs('r0l', SPREC)
    for r in (6, 4): a.pop_l(r)
    a.rts()
    a.label('sp_rec_off')
    for r in (4, 6): a.push_l(r)
    coef('rec_in', 0); coef('rec_fb', 64)
    a.mov_b_imm(0, 'r0l'); a.mov_b_to_abs('r0l', SPREC)
    for r in (6, 4): a.pop_l(r)
    a.rts()

    # ---- sp_all_off ----
    a.label('sp_all_off')
    for r in (4, 6): a.push_l(r)
    for v in range(NV):
        coef('v%d_t' % v, 0)
        a.mov_b_imm(0xFF, 'r0l'); a.mov_b_to_abs('r0l', VNOTE + v)
    for r in (6, 4): a.pop_l(r)
    a.rts()

    # ---- sp_note(r0l = note, r0h = velocity) ----
    a.label('sp_note')
    for r in range(1, 7): a.push_l(r)
    a.mov_b_from_abs(SPLOADED, 'r1l'); a.cmp_b_imm(0, 'r1l'); a.beq16('sn_ret')
    a.mov_b_rr('r0l', 'r2l')                                   # r2l = note
    a.cmp_b_imm(0, 'r0h'); a.bne16('sn_on')
    for v in range(NV):                                        # note off: every voice playing this note
        a.mov_b_from_abs(VNOTE + v, 'r1l'); a.cmp_b_rr('r2l', 'r1l'); a.bne16('sn_off%d' % v)
        a.mov_b_imm(0xFF, 'r1l'); a.mov_b_to_abs('r1l', VNOTE + v)
        a.push_w(2); coef('v%d_t' % v, 0); a.pop_w(2)
        a.label('sn_off%d' % v)
    a.bra16('sn_ret')
    a.label('sn_on')
    a.mov_b_from_abs(SPRR, 'r1l')
    for v in range(NV):
        a.cmp_b_imm(v, 'r1l'); a.beq16('sn_v%d' % v)
    a.bra16('sn_ret')
    for v in range(NV):
        a.label('sn_v%d' % v)
        a.mov_b_imm((v + 1) % NV, 'r1l'); a.mov_b_to_abs('r1l', SPRR)
        a.mov_b_to_abs('r2l', VNOTE + v)
        a.mov_b_rr('r2l', 'r3l'); a.extu_w(3); a.extu_l(3)           # er3 = note * 3 + table
        a.mov_l_rr(3, 1); a.add_l_rr(3, 3); a.add_l_rr(1, 3); a.mov_l_imm('sp_ntab', 1); a.add_l_rr(1, 3)
        for k, n in enumerate(('d2', 'd1', 'd0')):
            a.mov_b_ld_disp(k, 3, 'r6l'); a.push_l(3); coef('v%d_%s' % (v, n)); a.pop_l(3)
        coef('v%d_g' % v, 0); coef('v%d_g' % v, 64); coef('v%d_t' % v, LEVEL)
        a.bra16('sn_ret')
    a.label('sn_ret')
    for r in range(6, 0, -1): a.pop_l(r)
    a.rts()
    return params


def emit_data(a):
    a.align2()
    a.label('sp_zero'); a.raw(bytes(4))
    a.label('sp_words'); a.raw(b''.join(vssamp.to_bytes(w) for w in region_words()))
    a.label('sp_ntab'); a.raw(bytes(f for n in range(128) for f in note_fields(n)))
    a.align2()
