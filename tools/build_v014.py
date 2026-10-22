"""Rosetta OS 0.14 = 0.13 + the SAMPLER page (sampfw.py + vssamp.py, proven live on hw: 24/24 triggers):
home > SAMPLER loads the core-1 sampler and a core-0 mix block (input monitor + sampler), rows REC (toggle, take
<= 1.4 s), PLAY (C4 = original pitch), PLAY -12, PLAY +7, STOP ALL. MIDI notes on channels 1-15 play the 4 voices
(round robin, pitch from C4) while the page is open. EXIT: voices off, REC off, core 0 back to Roland's words.

0.13 = 0.12 + the boot ROM's own drive setup (0x1A84C, called by the OS) silenced too: it shows its
"Setup ERROR" (string ROM 0x1260) through the same RAM vector 0xFFF856 as the OS copy. The OS sets that vector at
0x115A90 (mov.l #0x12346E = Roland's error box); 0.13 points it at `errbox`, which drops the two Setup ERROR
messages (er0 = 0x1260 or 0x1ABA5A: logs the IDE regs, returns 0 like a key press) and jumps to Roland's box for
everything else. hw 0.12: "ROSETTA OS 0.12" + the popup still there, IDE log empty (the OS check never ran).

0.12 = 0.11 with a quiet boot: Roland's "Setup ERROR" popup (IDE reset-signature check at 0x126DF4,
error 0x8016 = -32746, shown through the RAM vector 0xFFF856 at 0x127022) is skipped, so the boot goes splash ->
animation -> Rosetta without a key press. The check's result and the drive's signature registers are logged at
IDELOG (read them over MIDI: vsremote.py read 0xFFEFC0 12) to fix the CF's signature properly later.

0.11 = 0.10 with the real analog inputs in SOUND TEST THRU (g[17] g[19] g[41] g[43], hw scan),
at unity gain. 0.10 = 0.09 with the SOUND TEST block moved into the executed range (0x26E, core 0 runs
only ~0x291 words per sample) and no more Roland "Now Loading..." / song load after Rosetta (the boot branch at
0x11B4DA always skips the load block).

0.09: MIDI remote (midirem.py): keys, dial, ping, memory read/write and
DSP word writes over MIDI, so the PC can drive and test it (with a MIDI loop and an audio loop).

0.08 notes:

Home (folder tab): SOUND TEST, SAMPLER, SYNTH, FX, STOCK VS. Pages entered from home have no tab bar (4 rows).
SOUND TEST: TONE 440 HZ / INPUT THRU / TONE + THRU / OFF. ENTER switches live, the active row shows ON,
EXIT (or OFF) puts Roland's own DSP words back. The DSP block (vsdsp.py, simulated) sits after the stock core-0
mixer at word 0x2C0 and writes every output candidate, so whatever is plugged in (master, phones) should sound.

Generic list page (data in flash, 24 bytes): .b tab, .b count, .w thumb_h, .l items, .l cur_addr, .l top_addr,
.l on_addr (0 = none; row r shows ON when @on == r + 1), .l thumb_table. Item = .l label, .l right text, .w right x,
.w pad. list_run(er5 = page) -> r0 = chosen row, 0xFF = EXIT.

usage: python -I tools/build_v008.py [--test]   -> work/v008/ (+ emulator run with a write guard)
"""
import os, shutil, struct, sys
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from h8asm import Asm
import rui, vsdsp, midirem, sampfw, vssamp
from make_smf import build
from decode_upd import decode
from build_v001 import flash_sum, SUM_AT
import build_v004, build_v007

ROOT = build_v004.ROOT
BASE = 0x110000
CODE = 0x1F9000
VERSION = b'ROSETTA OS 0.14'

ROM_CLR, ROM_DELAY, GETEV = 0x268A, 0x4C4E, 0x11D3F8
DSP_WORD, DSP_LATCH, LATCH_SHADOW = 0x5A3A, 0x4DCA, 0x5B5801
CORE0_IMAGE, CORE1_IMAGE = 0x5B3FFA, 0x5B4BFA
LCD, STRIDE, STRIPS = rui.LCD, rui.STRIDE, rui.STRIPS
K_UP, K_DOWN, K_ENTER, K_EXIT = 0x1F, 0x21, 0x23, 0x24

RAM = 0xFFEC00                           # on-chip RAM 0xFFEC00-0xFFFBFF, bottom of the stack area
HCUR, HTOP, SCUR, STOP_, SMODE, SAVED = RAM, RAM + 1, RAM + 2, RAM + 3, RAM + 4, RAM + 5
T_Y0, T_N, T_IDX = RAM + 6, RAM + 8, RAM + 9          # draw temps
EV = RAM + 0x10
UIRAM = RAM + 0x30                                    # rui params (10 bytes)
SAVE = RAM + 0x40                                     # LCD backup, 0x242 bytes
DSPSAVE = RAM + 0x290                                 # stock words at TEST_AT, 32 x 4 bytes
MR = RAM + 0x320                                      # MIDI remote state + SysEx buffer
RAM_END = MR + 0x10 + midirem.SX_MAX
IDELOG = RAM_END                                      # 8 regs, .w result, .w calls
SPRAM = IDELOG + 12                                   # sampfw state
SPCUR, SPTOP = SPRAM + sampfw.ram_size(), SPRAM + sampfw.ram_size() + 1
RAM_TOP = SPTOP + 2
SAMPLER = ['REC', 'PLAY', 'PLAY -12', 'PLAY +7', 'STOP ALL']
SAMP_NOTES = {1: 60, 2: 48, 3: 67}
SPAGE_BLOCK = (0, 64, 440.0, 64)                       # core 0: input monitor + the sampler
IDE_REGS = (0x600004, 0x600006, 0x600008, 0x60000A, 0x60000C, 0x60000E, 0x60001C, 0x600002)   # seccnt secnum cyl_lo cyl_hi head status altst error
IDE_CHECK, IDE_CHECK_CALL, SETUP_ERR_CALL = 0x126DF4, 0x12700E, 0x127022
ERRBOX, ERRVEC_SET = 0x12346E, 0x115A90
SETUP_MSGS = (0x1260, 0x1ABA5A)                       # ROM / OS 'Setup ERROR' strings
LCD_LEN = 0x242

HOOK_AT, HOOK_WAS = build_v007.HOOK_AT, build_v007.HOOK_WAS
STATUS = 'VS-840EX'
TAB_W = 4 + 6 * 10 + 1 + 4
HOME = ['SOUND TEST', 'SAMPLER', 'SYNTH', 'FX', 'STOCK VS']
SOUND = ['TONE 440 HZ', 'INPUT THRU', 'TONE + THRU', 'OFF']
SOUND_MODES = ['TONE', 'THRU', 'BOTH']


def thumb(count, rows, area):
    """scroll thumb (height, y offsets per TOP) for a list of count items, rows visible, area px tall"""
    if count <= rows: return 0, [0]
    th = max(4, area * rows // count)
    return th, [(area - th) * t // (count - rows) for t in range(count - rows + 1)]


def assemble():
    a = Asm(CODE)
    regs = None

    # ---------------- hook (replaces the once-per-boot jsr 0x12ED24) ----------------
    a.label('hook')
    a.jsr(0x12ED24)
    for r in range(7): a.push_l(r)
    a.bsr16('anim')
    a.bsr16('home')
    for r in reversed(range(7)): a.pop_l(r)
    a.rts()

    # ---------------- IDE signature log (replaces the final bsr IDE_CHECK in Roland's drive setup) ----------------
    a.label('idediag')
    for k, r in enumerate(IDE_REGS):
        a.mov_b_from_abs(r, 'r0l'); a.mov_b_to_abs('r0l', IDELOG + k)
    a.jsr(IDE_CHECK)
    a.mov_w_to_abs(0, IDELOG + 8)
    a.push_w(0)
    a.mov_w_from_abs(IDELOG + 10, 0); a.add_w_imm(1, 0); a.mov_w_to_abs(0, IDELOG + 10)
    a.pop_w(0)
    a.rts()

    # ---------------- error box filter (RAM vector 0xFFF856): Setup ERROR -> log + quiet ----------------
    a.label('errbox')
    for m in SETUP_MSGS:
        a.cmp_l_imm(m, 0); a.beq16('eb_quiet')
    a.jmp(ERRBOX)
    a.label('eb_quiet')
    for k, r in enumerate(IDE_REGS):
        a.mov_b_from_abs(r, 'r0l'); a.mov_b_to_abs('r0l', IDELOG + k)
    a.mov_w_to_abs(1, IDELOG + 8)                                   # r1 = the error code (0x8016)
    a.mov_w_from_abs(IDELOG + 10, 0); a.add_w_imm(0x100, 0); a.mov_w_to_abs(0, IDELOG + 10)   # high byte: box count
    a.sub_w_rr(0, 0)
    a.rts()

    # ---------------- boot animation (same as 0.07) ----------------
    a.label('anim')
    a.push_l(4); a.push_l(5); a.push_l(6)
    a.jsr(ROM_CLR)
    a.mov_l_imm('anim_data', 6)
    a.label('an_fr')
    a.mov_b_ldinc(6, 'r5l'); a.cmp_b_imm(0, 'r5l'); a.beq16('an_end')
    a.mov_b_ldinc(6, 'r4h'); a.mov_b_ldinc(6, 'r4l')
    a.label('an_run')
    a.cmp_w_imm(0, 4); a.beq16('an_wait')
    a.mov_b_ldinc(6, 'r0l'); a.extu_w(0); a.extu_l(0)
    a.mov_b_imm(STRIDE, 'r1l'); a.mulxu_b('r1l', 0); a.extu_l(0)
    a.mov_b_ldinc(6, 'r1l'); a.extu_w(1); a.extu_l(1); a.add_l_rr(1, 0)
    a.add_l_imm(LCD + 2, 0)
    a.mov_b_ldinc(6, 'r3l')
    a.label('an_cp')
    a.mov_b_ldinc(6, 'r1l'); a.mov_b_st('r1l', 0); a.adds1(0)
    a.add_b_imm(0xFF, 'r3l'); a.bne('an_cp')
    a.dec_w1(4); a.bra16('an_run')
    a.label('an_wait')
    a.mov_w_imm(build_v007.ANIM_TICK, 0); a.jsr(ROM_DELAY)
    a.mov_l_imm(EV, 0); a.push_l(0); a.jsr(GETEV); a.adds4(7)
    a.mov_w_from_abs(EV, 0); a.cmp_w_imm(1, 0); a.beq16('an_end')
    a.add_b_imm(0xFF, 'r5l'); a.bne16('an_wait')
    a.bra16('an_fr')
    a.label('an_end')
    a.pop_l(6); a.pop_l(5); a.pop_l(4)
    a.rts()

    # ---------------- home ----------------
    a.label('home')
    a.mov_l_imm(LCD, 1); a.mov_l_imm(SAVE, 2); a.bsr16('copy_lcd')
    a.mov_b_imm(0, 'r0l')
    for v in (HCUR, HTOP, SCUR, STOP_, SMODE, SAVED, SPCUR, SPTOP, SPRAM, SPRAM + 1): a.mov_b_to_abs('r0l', v)
    a.label('h_loop')
    a.mov_l_imm('pg_home', 5); a.bsr16('list_run')
    a.cmp_b_imm(0, 'r0l'); a.beq16('h_sound')
    a.cmp_b_imm(1, 'r0l'); a.beq16('h_samp')
    a.cmp_b_imm(4, 'r0l'); a.beq16('h_stock')
    a.cmp_b_imm(0xFF, 'r0l'); a.beq16('h_loop')                  # EXIT on home: stay
    a.extu_w(0); a.extu_l(0); a.mov_l_rr(0, 1); a.add_l_rr(1, 1); a.add_l_rr(1, 0); a.shll_l2(0)   # r * 12
    a.mov_l_imm('it_home', 1); a.add_l_rr(0, 1); a.mov_l_ind(1, 6)                                  # label
    a.bsr16('soon'); a.mov_w_imm(900, 0); a.jsr(ROM_DELAY)
    a.bra16('h_loop')
    a.label('h_sound')
    a.bsr16('sound'); a.bra16('h_loop')
    a.label('h_samp')
    a.bsr16('sampler'); a.bra16('h_loop')
    a.label('h_stock')
    a.bsr16('dsp_off')
    a.mov_l_imm(SAVE, 1); a.mov_l_imm(LCD, 2); a.bsr16('copy_lcd')
    a.rts()

    # ---------------- SOUND TEST ----------------
    a.label('sound')
    a.label('s_loop')
    a.mov_l_imm('pg_sound', 5); a.bsr16('list_run')
    a.cmp_b_imm(0xFF, 'r0l'); a.beq16('s_exit')
    a.cmp_b_imm(3, 'r0l'); a.beq16('s_off')
    a.push_w(0); a.bsr16('dsp_save')
    a.pop_w(0); a.mov_b_rr('r0l', 'r1l'); a.add_b_imm(1, 'r1l'); a.mov_b_to_abs('r1l', SMODE)
    a.extu_w(0); a.extu_l(0); a.shll_l2(0)
    a.mov_l_imm('blocks', 1); a.add_l_rr(0, 1); a.mov_l_ind(1, 6)                # er6 = block bytes
    a.bsr16('dsp_load'); a.bra16('s_loop')
    a.label('s_off')
    a.bsr16('dsp_off'); a.bra16('s_loop')
    a.label('s_exit')
    a.bsr16('dsp_off')
    a.rts()

    # ---------------- SAMPLER ----------------
    a.label('sampler')
    a.bsr16('sp_load')
    a.bsr16('dsp_save'); a.mov_l_imm('blk_SPAGE', 6); a.bsr16('dsp_load')
    a.label('sp_loop')
    a.mov_l_imm('pg_samp', 5); a.bsr16('list_run')
    a.cmp_b_imm(0xFF, 'r0l'); a.beq16('sp_exit')
    a.cmp_b_imm(0, 'r0l'); a.beq16('sp_rec')
    for row, note in SAMP_NOTES.items():
        a.cmp_b_imm(row, 'r0l'); a.bne16('sp_n%d' % row)
        a.mov_b_imm(note, 'r0l'); a.mov_b_imm(sampfw.LEVEL, 'r0h'); a.bsr16('sp_note'); a.bra16('sp_loop')
        a.label('sp_n%d' % row)
    a.bsr16('sp_all_off'); a.bra16('sp_loop')                       # STOP ALL
    a.label('sp_rec')
    a.mov_b_from_abs(SPRAM + 1, 'r0l'); a.cmp_b_imm(0, 'r0l'); a.bne('sp_rec_stop')
    a.bsr16('sp_rec_on'); a.bra16('sp_loop')
    a.label('sp_rec_stop')
    a.bsr16('sp_rec_off'); a.bra16('sp_loop')
    a.label('sp_exit')
    a.bsr16('sp_all_off'); a.bsr16('sp_rec_off')
    a.mov_b_imm(0, 'r0l'); a.mov_b_to_abs('r0l', SPRAM)            # SPLOADED = 0: notes ignored off the page
    a.bsr16('dsp_off')
    a.rts()

    # dsp_save: first time only, copy the stock words at TEST_AT from the core-0 RAM image
    a.label('dsp_save')
    a.mov_b_from_abs(SAVED, 'r0l'); a.cmp_b_imm(0, 'r0l'); a.bne16('ds_done')
    a.mov_l_imm(CORE0_IMAGE + vsdsp.TEST_AT * 4, 1); a.mov_l_imm(DSPSAVE, 2); a.mov_w_imm(vsdsp.TEST_LEN * 4, 3)
    a.label('ds_cp')
    a.mov_b_ldinc(1, 'r0l'); a.mov_b_st('r0l', 2); a.adds1(2); a.dec_w1(3); a.bne('ds_cp')
    a.mov_b_imm(1, 'r0l'); a.mov_b_to_abs('r0l', SAVED)
    a.label('ds_done')
    a.rts()

    # dsp_off: put the saved stock words back (if we changed anything)
    a.label('dsp_off')
    a.mov_b_from_abs(SAVED, 'r0l'); a.cmp_b_imm(0, 'r0l'); a.beq16('do_done')
    a.mov_l_imm(DSPSAVE, 6); a.bsr16('dsp_load')
    a.label('do_done')
    a.mov_b_imm(0, 'r0l'); a.mov_b_to_abs('r0l', SMODE)
    a.rts()

    # dsp_load: er6 -> TEST_LEN 4-byte words, written to core 0 at TEST_AT (raw mode), two passes
    a.label('dsp_load')
    a.push_l(4); a.push_l(5); a.push_l(6)
    a.mov_b_from_abs(LATCH_SHADOW, 'r0l'); a.and_b_imm(0xFE, 'r0l'); a.mov_b_to_abs('r0l', LATCH_SHADOW)
    a.mov_w_imm(3, 0); a.jsr(DSP_LATCH)                        # latch bit 0 = 0: raw word writes
    a.mov_w_imm(2, 13)                                          # e5 = passes
    a.label('dl_pass')
    a.mov_l_ld_disp(0, 7, 6)                                    # er6 = block (saved on the stack)
    a.mov_w_imm(vsdsp.TEST_AT * 4, 4); a.mov_w_imm(vsdsp.TEST_LEN, 5)
    a.label('dl_w')
    a.mov_w_rr(4, 0); a.mov_l_rr(6, 1); a.jsr(DSP_WORD)
    a.add_w_imm(4, 4); a.adds4(6); a.dec_w1(5); a.bne('dl_w')
    a.dec_w1(13); a.bne('dl_pass')
    a.pop_l(6); a.pop_l(5); a.pop_l(4)
    a.rts()

    # copy_lcd: er1 src -> er2 dst, LCD_LEN bytes
    a.label('copy_lcd')
    a.mov_w_imm(LCD_LEN, 3)
    a.label('cl_lp')
    a.mov_b_ldinc(1, 'r0l'); a.mov_b_st('r0l', 2); a.adds1(2); a.dec_w1(3); a.bne('cl_lp')
    a.rts()

    # ---------------- UI ----------------
    regs = rui.emit(a, UIRAM)
    assert midirem.emit(a, MR, VERSION, note_hook='sp_note') <= RAM_END
    sampfw.emit(a, SPRAM)
    RX, RY, RW, RH, RM = regs

    a.label('chrome')                                   # home only: tab, status, rule
    rui.put_text(a, regs, 4, 0, 's_title', bold=True)
    rui.set_rect(a, regs, 0, 0, TAB_W, 8, 1)
    rui.put_text(a, regs, 135 - 6 * len(STATUS), 0, 's_status')
    rui.set_rect(a, regs, TAB_W, 7, 136 - TAB_W, 1, 0)
    a.rts()

    a.label('soon')                                     # er6 = name; page without tab bar
    a.push_l(6); a.jsr(ROM_CLR); a.pop_l(6)
    a.mov_w_imm(4, 0); a.mov_w_to_abs(0, RX); a.mov_w_to_abs(0, RY); a.bsr16('bold')
    rui.put_text(a, regs, 4, 18, 's_soon')
    a.rts()

    def reg16(r):
        """'r4' -> 4, 'e6' -> 14 (16-bit register numbers for h8asm)"""
        return int(r[1]) + (8 if r[0] == 'e' else 0)

    def rect_xywh(x, y, w, h, mode):
        """filled rect; y and h are numbers or 16-bit register names ('r1', 'e6'): never a bare int for a register"""
        a.mov_w_imm(x, 0); a.mov_w_to_abs(0, RX)
        if isinstance(y, str): a.mov_w_to_abs(reg16(y), RY)
        else: a.mov_w_imm(y, 0); a.mov_w_to_abs(0, RY)
        a.mov_w_imm(w, 0); a.mov_w_to_abs(0, RW)
        if isinstance(h, str): a.mov_w_to_abs(reg16(h), RH)
        else: a.mov_w_imm(h, 0); a.mov_w_to_abs(0, RH)
        a.mov_b_imm(mode, 'r0l'); a.mov_b_to_abs('r0l', RM); a.bsr16('rect')

    # draw_list(er5 = page)
    a.label('draw_list')
    a.push_l(4); a.push_l(6)
    # rows / y0 / window: tab -> 3 rows from y 8, else 4 rows from y 0
    a.mov_b_ld(5, 'r0l'); a.cmp_b_imm(0, 'r0l'); a.beq('dl_notab')
    a.mov_w_imm(8, 0); a.mov_w_to_abs(0, T_Y0); a.mov_b_imm(3, 'r0l'); a.mov_b_to_abs('r0l', T_N); a.bra('dl_clamp')
    a.label('dl_notab')
    a.mov_w_imm(0, 0); a.mov_w_to_abs(0, T_Y0); a.mov_b_imm(4, 'r0l'); a.mov_b_to_abs('r0l', T_N)
    a.label('dl_clamp')                                 # keep CUR inside [TOP, TOP + N - 1]
    a.mov_l_ld_disp(8, 5, 0); a.mov_b_ld(0, 'r1l')      # r1l = CUR
    a.mov_l_ld_disp(12, 5, 2); a.mov_b_ld(2, 'r1h')     # r1h = TOP, er2 = &TOP
    a.cmp_b_rr('r1h', 'r1l'); a.bcc('dl_c1')
    a.mov_b_st('r1l', 2); a.bra('dl_c2')                # CUR < TOP: TOP = CUR
    a.label('dl_c1')
    a.mov_b_rr('r1l', 'r0l'); a.sub_b_rr('r1h', 'r0l')  # r0l = CUR - TOP
    a.mov_b_from_abs(T_N, 'r0h'); a.add_b_imm(0xFF, 'r0h')
    a.cmp_b_rr('r0h', 'r0l'); a.bls('dl_c2')            # CUR - TOP <= N - 1
    a.mov_b_rr('r1l', 'r0l'); a.sub_b_rr('r0h', 'r0l'); a.mov_b_st('r0l', 2)
    a.label('dl_c2')
    a.push_l(5); a.jsr(ROM_CLR); a.pop_l(5)
    a.mov_b_ld(5, 'r0l'); a.cmp_b_imm(0, 'r0l'); a.beq('dl_nochrome')
    a.push_l(5); a.bsr16('chrome'); a.pop_l(5)
    a.label('dl_nochrome')
    # frame line x 0 and scroll frame x 130/135 over the rows area
    a.mov_w_from_abs(T_Y0, 4); a.mov_w_imm(32, 0); a.sub_w_rr(4, 0); a.mov_w_rr(0, 14)   # e6 = area height
    rect_xywh(0, 'r4', 1, 'e6', 0); rect_xywh(130, 'r4', 1, 'e6', 0); rect_xywh(135, 'r4', 1, 'e6', 0)
    # rows: T_IDX = TOP, y = Y0
    a.mov_l_ld_disp(12, 5, 0); a.mov_b_ld(0, 'r0l'); a.mov_b_to_abs('r0l', T_IDX)
    a.mov_b_from_abs(T_N, 'r6l')                        # r6l = rows left
    a.label('dl_row')
    a.mov_b_from_abs(T_IDX, 'r0l'); a.mov_b_ld_disp(1, 5, 'r0h')     # r0h = count
    a.cmp_b_rr('r0h', 'r0l'); a.bcc16('dl_rows_done')
    a.extu_w(0); a.mov_b_imm(0, 'r0h'); a.extu_l(0)
    a.mov_l_rr(0, 1); a.add_l_rr(1, 1); a.add_l_rr(1, 0); a.shll_l2(0)              # er0 = idx * 12
    a.mov_l_ld_disp(4, 5, 1); a.add_l_rr(0, 1); a.push_l(1)                          # item ptr
    a.mov_l_ind(1, 6); a.mov_w_imm(4, 0); a.mov_w_to_abs(0, RX); a.mov_w_to_abs(4, RY)
    a.push_l(6); a.bsr16('text'); a.pop_l(6)
    a.pop_l(1)
    # right text: ON when @on == idx + 1, else the item's
    a.mov_l_ld_disp(16, 5, 0); a.cmp_l_imm(0, 0); a.beq('dl_right')
    a.mov_b_ld(0, 'r0l'); a.mov_b_from_abs(T_IDX, 'r0h'); a.add_b_imm(1, 'r0h')
    a.cmp_b_rr('r0h', 'r0l'); a.bne('dl_right')
    a.mov_l_imm('s_on', 6); a.mov_w_imm(128 - 6 * 2, 0); a.bra('dl_put')
    a.label('dl_right')
    a.mov_l_ld_disp(4, 1, 6); a.mov_w_disp(8, 1, 0)
    a.label('dl_put')
    a.mov_w_to_abs(0, RX); a.mov_w_to_abs(4, RY)
    a.push_l(6); a.bsr16('text'); a.pop_l(6)
    a.mov_b_from_abs(T_IDX, 'r0l'); a.add_b_imm(1, 'r0l'); a.mov_b_to_abs('r0l', T_IDX)
    a.add_w_imm(8, 4); a.add_b_imm(0xFF, 'r6l'); a.bne16('dl_row')
    a.label('dl_rows_done')
    # thumb (if the page has one): x 132, w 2, y = Y0 + table[TOP], h = thumb_h
    a.mov_w_disp(2, 5, 0); a.cmp_w_imm(0, 0); a.beq16('dl_bar')
    a.mov_w_to_abs(0, RH)
    a.mov_l_ld_disp(12, 5, 0); a.mov_b_ld(0, 'r0l'); a.extu_w(0); a.extu_l(0)
    a.mov_l_ld_disp(20, 5, 1); a.add_l_rr(0, 1); a.mov_b_ld(1, 'r0l'); a.extu_w(0)
    a.mov_w_from_abs(T_Y0, 1); a.add_w_rr(1, 0); a.mov_w_to_abs(0, RY)
    a.mov_w_imm(132, 0); a.mov_w_to_abs(0, RX); a.mov_w_imm(2, 0); a.mov_w_to_abs(0, RW)
    a.mov_b_imm(0, 'r0l'); a.mov_b_to_abs('r0l', RM); a.bsr16('rect')
    # selection bar: k = CUR - TOP; y = Y0 + 8k (k > 0: one px higher, 9 tall)
    a.label('dl_bar')
    a.mov_l_ld_disp(8, 5, 0); a.mov_b_ld(0, 'r0l')
    a.mov_l_ld_disp(12, 5, 1); a.mov_b_ld(1, 'r0h'); a.sub_b_rr('r0h', 'r0l')      # r0l = k
    a.mov_b_rr('r0l', 'r1l'); a.extu_w(1); a.shll_w(1); a.shll_w(1); a.shll_w(1)     # r1 = 8k
    a.mov_w_from_abs(T_Y0, 0); a.add_w_rr(0, 1)                                     # r1 = Y0 + 8k
    a.mov_w_imm(8, 4)                                                               # r4 = h
    a.cmp_w_imm(0, 1); a.beq('dl_bar_go')
    a.mov_w_from_abs(T_Y0, 0); a.cmp_w_rr(1, 0); a.beq('dl_bar_go')                 # first row: no lift
    a.add_w_imm(0xFFFF, 1); a.mov_w_imm(9, 4)
    a.label('dl_bar_go')
    rect_xywh(1, 'r1', 129, 'r4', 1)
    a.pop_l(6); a.pop_l(4)
    a.rts()

    # list_run(er5 = page) -> r0l = row or 0xFF (EXIT)
    a.label('list_run')
    a.push_l(5); a.bsr16('draw_list'); a.pop_l(5)
    a.label('lr_ev')
    a.push_l(5); a.bsr16('midi_poll'); a.pop_l(5)
    a.push_l(5); a.mov_l_imm(EV, 0); a.push_l(0); a.jsr(GETEV); a.adds4(7); a.pop_l(5)
    a.mov_w_from_abs(EV, 0)
    a.cmp_w_imm(1, 0); a.beq('lr_key')
    a.cmp_w_imm(2, 0); a.beq16('lr_dial')
    a.bra('lr_ev')
    a.label('lr_key')
    a.mov_w_from_abs(EV + 2, 0); a.cmp_w_imm(1, 0); a.bne('lr_ev')
    a.mov_w_from_abs(EV + 4, 0)
    a.cmp_w_imm(K_UP, 0); a.beq16('lr_up')
    a.cmp_w_imm(K_DOWN, 0); a.beq16('lr_down')
    a.cmp_w_imm(K_ENTER, 0); a.beq16('lr_enter')
    a.cmp_w_imm(K_EXIT, 0); a.beq16('lr_exit')
    a.bra('lr_ev')
    a.label('lr_dial')
    a.mov_w_from_abs(EV + 2, 0); a.cmp_w_imm(0, 0)
    a.beq('lr_ev'); a.bmi16('lr_up'); a.bra16('lr_down')
    a.label('lr_up')
    a.mov_l_ld_disp(8, 5, 1); a.mov_b_ld(1, 'r0l'); a.cmp_b_imm(0, 'r0l'); a.beq16('lr_ev')
    a.add_b_imm(0xFF, 'r0l'); a.mov_b_st('r0l', 1); a.bra16('list_run')
    a.label('lr_down')
    a.mov_l_ld_disp(8, 5, 1); a.mov_b_ld(1, 'r0l'); a.mov_b_ld_disp(1, 5, 'r0h'); a.add_b_imm(0xFF, 'r0h')
    a.cmp_b_rr('r0h', 'r0l'); a.bcc16('lr_ev')
    a.add_b_imm(1, 'r0l'); a.mov_b_st('r0l', 1); a.bra16('list_run')
    a.label('lr_enter')
    a.mov_l_ld_disp(8, 5, 1); a.mov_b_ld(1, 'r0l'); a.rts()
    a.label('lr_exit')
    a.mov_b_imm(0xFF, 'r0l'); a.rts()

    # ---------------- data ----------------
    a.label('s_title'); a.string('ROSETTA OS')
    a.label('s_status'); a.string(STATUS)
    a.label('s_soon'); a.string('COMING SOON')
    a.label('s_on'); a.string('ON')
    a.label('s_more'); a.string('>')
    a.label('s_none'); a.string('')
    for i, s in enumerate(HOME): a.label('h%d' % i); a.string(s)
    for i, s in enumerate(SOUND): a.label('so%d' % i); a.string(s)
    for i, s in enumerate(SAMPLER): a.label('sa%d' % i); a.string(s)
    a.label('s_recmax'); a.string('1.4S')
    th_p, th_py = thumb(len(SAMPLER), 4, 32)
    a.label('th_samp'); a.raw(bytes(th_py))
    th_h, th_y = thumb(len(HOME), 3, 24)
    a.label('th_home'); a.raw(bytes(th_y))
    th_s, th_sy = thumb(len(SOUND), 4, 32)
    a.label('th_sound'); a.raw(bytes(th_sy))
    a.align2()
    # DSP blocks (4-byte words), one per sound mode
    for m in SOUND_MODES:
        a.label('blk_' + m); a.raw(vsdsp.to_bytes(vsdsp.block(*vsdsp.MODES[m])))
    a.label('blk_SPAGE'); a.raw(vsdsp.to_bytes(vsdsp.block(*SPAGE_BLOCK)))
    a.label('blocks')
    for m in SOUND_MODES: a.dc_l('blk_' + m)
    # items: label, right, right x, pad
    a.label('it_home')
    for i in range(len(HOME)):
        a.dc_l('h%d' % i); a.dc_l('s_more' if i < 4 else 's_none'); a.raw(struct.pack('>HH', 123, 0))
    a.label('it_sound')
    for i in range(len(SOUND)):
        a.dc_l('so%d' % i); a.dc_l('s_none'); a.raw(struct.pack('>HH', 123, 0))
    a.label('it_samp')
    for i in range(len(SAMPLER)):
        a.dc_l('sa%d' % i); a.dc_l('s_recmax' if i == 0 else 's_none'); a.raw(struct.pack('>HH', 128 - 6 * 4, 0))
    a.label('pg_samp')
    a.raw(bytes([0, len(SAMPLER)]) + struct.pack('>H', th_p)); a.dc_l('it_samp')
    a.dc_l(SPCUR); a.dc_l(SPTOP); a.dc_l(SPRAM + 1); a.dc_l('th_samp')        # ON = SPREC == 1 (row 0)
    a.label('pg_home')
    a.raw(bytes([1, len(HOME)]) + struct.pack('>H', th_h)); a.dc_l('it_home')
    a.dc_l(HCUR); a.dc_l(HTOP); a.dc_l(0); a.dc_l('th_home')
    a.label('pg_sound')
    a.raw(bytes([0, len(SOUND)]) + struct.pack('>H', th_s)); a.dc_l('it_sound')
    a.dc_l(SCUR); a.dc_l(STOP_); a.dc_l(SMODE); a.dc_l('th_sound')
    a.label('anim_data'); a.raw(build_v007.anim_pack())
    sampfw.emit_data(a)
    code = a.assemble()
    return code, a.labels


def build_image():
    img = bytearray(open(os.path.join(ROOT, 'vs840ex_v205_os.bin'), 'rb').read())
    assert struct.unpack('>I', img[SUM_AT:SUM_AT + 4])[0] == flash_sum(img), 'stock sum'
    code, labels = assemble()
    assert CODE + len(code) < 0x1FFF00 and RAM_TOP <= 0xFFF000
    for p in ('pg_home', 'pg_sound', 'pg_samp', 'it_home', 'it_sound', 'it_samp', 'blocks', 'blk_TONE', 'blk_SPAGE', 'sp_words'): assert labels[p] % 2 == 0, p
    bits, _ = build_v004.splash_bits()
    S = build_v004.SPLASH - BASE
    hook = bytes([0x5E]) + labels['hook'].to_bytes(3, 'big')
    patches = [
        (0x624, b'VS-840 Ver 2.05', VERSION),
        (S, bytes(img[S:S + len(bits)]), bits),
        (HOOK_AT - BASE, HOOK_WAS, hook),
        (0x11B4DA - BASE, bytes.fromhex('586000aa'), bytes.fromhex('580000aa')),   # bne -> bra 0x11B588: no song load
        (IDE_CHECK_CALL - BASE, bytes.fromhex('5c00fde2'), bytes([0x5E]) + labels['idediag'].to_bytes(3, 'big')),
        (SETUP_ERR_CALL - BASE, bytes.fromhex('5efff856'), bytes.fromhex('19000000')),   # no Setup ERROR popup: r0 = 0
        (ERRVEC_SET - BASE, bytes.fromhex('7a000012346e'), bytes.fromhex('7a00') + labels['errbox'].to_bytes(4, 'big')),
        (CODE - BASE, bytes([0xFF]) * len(code), code),
    ]
    for off, old, new in patches:
        assert len(old) == len(new) and img[off:off + len(old)] == old, hex(off)
        img[off:off + len(new)] = new
    img[SUM_AT:SUM_AT + 4] = struct.pack('>I', flash_sum(img))
    return img, code, labels


def nib(v, n):
    return [(v >> (4 * (n - 1 - k))) & 0xF for k in range(n)]


def test(img, labels, code_len):
    """everything through MIDI: remote keys / dial, ping, read, write, DSP word. Write guard + DSP image checks."""
    from vsemu import VSEmu
    e = VSEmu(bytes(img))
    e.stubs[ROM_DELAY] = lambda e: None
    e.stubs[0x12ED24] = lambda e: None
    rx, tx = [], []
    e.stubs[midirem.GETB] = lambda e: e.s16(0, rx.pop(0) if rx else 0xFFFF)
    e.stubs[midirem.PUTB] = lambda e: tx.append(e.er[1] & 0xFF)
    SP0 = 0xFFF600
    bad = []; ow, orb = e.wb, e.rb
    def wb(a, v):
        a &= 0xFFFFFF
        if CODE <= e.pc < CODE + code_len and not (LCD <= a < LCD + LCD_LEN or RAM <= a < RAM_TOP
                                                    or e.er[7] - 64 <= a < SP0 or a == LATCH_SHADOW
                                                    or 0x430000 <= a < 0x430010):
            bad.append((e.pc, a))
        ow(a, v)
    e.wb = wb
    key = lambda c: [0x9F, c, 0x40]
    dial = lambda d: [0xBF, 0x01, 64 + d]
    sx = lambda *body: [0xF0, 0x7D, 0x56] + list(body) + [0xF7]
    dspw = vsdsp.to_bytes([vsdsp.block(*vsdsp.MODES['TONE'])[5]])
    steps = [
        ('ping', sx(1)),
        ('read version', sx(2, *nib(0x110624, 6), *nib(15, 2))),
        ('write ram', sx(3, *nib(0x430000, 6), *sum((nib(b, 2) for b in (0x12, 0x34, 0xAB)), []))),
        ('read back', sx(2, *nib(0x430000, 6), *nib(3, 2))),
        ('dsp word core0 0x2C5', sx(4, 0, *nib(0x2C5, 3), *sum((nib(b, 2) for b in dspw), []))),
        ('key ENTER', key(K_ENTER)),            # home -> SOUND TEST
        ('key ENTER', key(K_ENTER)),            # TONE on
        ('dial +2', dial(2)),                   # -> TONE + THRU row
        ('key EXIT', key(K_EXIT)),              # back home (OFF)
        ('dial +1', dial(1)),                   # -> SAMPLER
        ('samp ENTER', key(K_ENTER)),           # page: sampler loaded
        ('rec on', key(K_ENTER)), ('rec off', key(K_ENTER)),
        ('dial +1', dial(1)), ('play C4', key(K_ENTER)),
        ('note on 67', [0x90, 67, 100]), ('note off 67', [0x80, 67, 0]),
        ('samp EXIT', key(K_EXIT)),
        ('dial +1', dial(1)), ('dial +1', dial(1)), ('dial +1', dial(1)),   # -> STOCK VS (one row per turn)
        ('key ENTER', key(K_ENTER)),
    ]
    e.er[7] = SP0 - 0x40; e.push32(0xDEAD00); e.pc = labels['hook']
    wait = labels['lr_ev']; i = 0; log = []; shots = []; imgs = {}
    core0_stock = bytes(orb(CORE0_IMAGE + 4 * vsdsp.TEST_AT + k) for k in range(4 * vsdsp.TEST_LEN))
    while e.pc != 0xDEAD00:
        if e.pc == wait and not rx and orb(0x5B8034) == orb(0x5B8035):
            if i:
                log.append((steps[i - 1][0], list(tx))); shots.append((steps[i - 1][0], e.screen()))
                imgs[steps[i - 1][0]] = (bytes(orb(CORE1_IMAGE + 4 * vssamp.START + k) for k in range(4 * (vssamp.END - vssamp.START))),
                                         bytes(orb(CORE1_IMAGE + 4 * 0x1D + k) for k in range(4)),
                                         bytes(orb(CORE0_IMAGE + 4 * vsdsp.TEST_AT + k) for k in range(4 * vsdsp.TEST_LEN)))
            tx.clear()
            if i < len(steps): rx.extend(steps[i][1]); i += 1
        e.step()
        if e.steps > 30_000_000: raise RuntimeError('stuck at %06X' % e.pc)
        e.steps += 1
    for name, t_ in log: print('%-22s -> %s' % (name, ' '.join('%02X' % b for b in t_)))
    # IDE log: Roland's check through idediag, a good ATA signature and a bad one (CF-like: no 0x50 in alt status)
    ide = []
    for regs, want in (({0x600004: 1, 0x600006: 1, 0x600008: 0, 0x60000A: 0, 0x60000E: 0x50, 0x60001C: 0x50}, 1),
                       ({0x600004: 1, 0x600006: 1, 0x600008: 0, 0x60000A: 0, 0x60000E: 0x50, 0x60001C: 0x00}, 0)):
        e.io_reads.update(regs); e.er[0] = 0x5555
        e.er[7] = SP0 - 0x40; e.push32(0xDEAD00); e.pc = labels['idediag']
        while e.pc != 0xDEAD00: e.step()
        lg = bytes(orb(IDELOG + k) for k in range(12))
        ide.append((e.er[0] & 0xFFFF == want, lg[8:10] == bytes([0, want]), lg[:6] == bytes([1, 1, 0, 0, orb(IDELOG + 4), 0x50])))
    print('idediag:', ide, 'log at %06X' % IDELOG)
    # error box filter: both Setup ERROR strings return quietly (r0 = 0, log, count), anything else reaches Roland's box
    eb = []
    for msg in SETUP_MSGS + (0x1AB2B3,):
        e.er[0] = msg; e.er[1] = 0x8016; e.er[7] = SP0 - 0x40; e.push32(0xDEAD00); e.pc = labels['errbox']; n = 0
        while e.pc not in (0xDEAD00, ERRBOX) and n < 1000: e.step(); n += 1
        eb.append(e.pc == (ERRBOX if msg == 0x1AB2B3 else 0xDEAD00) and (msg == 0x1AB2B3 or e.er[0] & 0xFFFF == 0))
    cnt = (orb(IDELOG + 10) << 8) | orb(IDELOG + 11)
    eb.append(cnt == 0x0202 and orb(IDELOG + 8) == 0x80 and orb(IDELOG + 9) == 0x16)
    print('errbox:', eb, 'count %04X' % cnt)
    img0 = bytes(orb(CORE0_IMAGE + 0x2C5 * 4 + k) for k in range(4))
    ver = bytes(log[0][1][4:-1])
    rd = log[1][1]; rd_bytes = bytes((rd[4 + 2 * k] << 4) | rd[5 + 2 * k] for k in range((len(rd) - 5) // 2))
    rb = log[3][1]; rb_bytes = bytes((rb[4 + 2 * k] << 4) | rb[5 + 2 * k] for k in range((len(rb) - 5) // 2))
    checks = [('ping version', ver == VERSION), ('read', rd_bytes == VERSION), ('write+read', rb_bytes == bytes([0x12, 0x34, 0xAB])),
              ('dsp word in image', img0 == dspw), ('idediag', all(all(x) for x in ide)), ('errbox', all(eb)), ('acks', log[2][1][:4] == [0xF0, 0x7D, 0x56, 0x43] and log[4][1][:4] == [0xF0, 0x7D, 0x56, 0x44])]
    # sampler: the core-1 image after each step against the model
    _, prm, _ = vssamp.build(sampfw.NV)
    def model(**coefs):
        w = sampfw.region_words()
        for n, c in coefs.items(): w[prm[n] - vssamp.START] = vssamp.set_coef(w[prm[n] - vssamp.START], c)
        return b''.join(vssamp.to_bytes(x) for x in w)
    f60, f67 = sampfw.note_fields(60), sampfw.note_fields(67)
    v0 = dict(v0_d2=f60[0], v0_d1=f60[1], v0_d0=f60[2]); v1 = dict(v1_d2=f67[0], v1_d1=f67[1], v1_d0=f67[2])
    spage = vsdsp.to_bytes(vsdsp.block(*SPAGE_BLOCK))
    sp = [('load', imgs['samp ENTER'][0] == model() and imgs['samp ENTER'][1] == bytes(4) and imgs['samp ENTER'][2] == spage),
          ('rec on', imgs['rec on'][0] == model(age_g=64, rec_fb=0, rec_in=64)),
          ('rec off', imgs['rec off'][0] == model()),
          ('play C4', imgs['play C4'][0] == model(v0_t=100, **v0)),
          ('note on', imgs['note on 67'][0] == model(v0_t=100, v1_t=100, **v0, **v1)),
          ('note off', imgs['note off 67'][0] == model(v0_t=100, **v0, **v1)),
          ('exit', imgs['samp EXIT'][0] == model(**v0, **v1) and imgs['samp EXIT'][2] == core0_stock)]
    print('sampler:', sp)
    checks.append(('sampler', all(ok for _, ok in sp)))
    print('checks:', checks)
    print('guard violations: %d %s' % (len(bad), ['%06X->%06X' % x for x in bad[:5]]))
    assert not bad and all(ok for _, ok in checks)
    return shots


def main():
    img, code, labels = build_image()
    out = os.path.join(ROOT, 'work', 'v014')
    os.makedirs(out, exist_ok=True)
    open(os.path.join(out, 'os.bin'), 'wb').write(img)
    shutil.copyfile(os.path.join(out, 'os.bin'), os.path.join(out, '$SYSPRO2.VS1'))
    build(os.path.join(ROOT, 'upd', 'x_VS840EXv205'), bytes(img), out, 'rosetta')
    back, _, _ = decode(out)
    assert back[0x10000:0x100000] == img, 'decode mismatch'
    print('ok: code %d bytes at %06X, flash sum %08X' % (len(code), CODE, flash_sum(img)))
    if '--test' in sys.argv: return test(img, labels, len(code))


if __name__ == '__main__':
    main()
