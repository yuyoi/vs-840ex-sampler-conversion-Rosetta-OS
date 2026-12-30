"""Rosetta updater for the VS-840EX: new firmware over MIDI (or a Wi-Fi board on the MIDI lines), no card, no keys.

Two parts, both FROZEN (build scripts assert the bytes against GOLDEN once the block is proven on hardware):
  flash block at BLOCK: boot hook (rescue window, then Rosetta), launcher, the Setup ERROR filter
  RAM program at RAM_CODE: runs with interrupts off, only mask-ROM calls and polled SCI0, so every flash page can go
Rescue window: WINDOW ms at each boot, before any other Rosetta code. The updater starts on F0 7D 56 7E F7 or a press
of EXIT (one key). A build that crashes later is therefore replaceable. Roland's own disk and MIDI updates run before
all of this and stay as they were.

RAM program protocol (PC -> VS, numbers as 4-bit nibbles, high first; every reply is F0 7D 56 cmd|40 status.. F7):
  01                      ping                     -> 41 'UPD1'
  02 a*6 n*2              read n (<= 64) bytes     -> 42 nibbles
  20 p                    staging = flash page p (64 KB at 0x100000 + p * 0x10000)  -> 60 0
  21 off*4 sum*2 (d*2)..  staging[off..] = data; sum = low byte of the data sum     -> 61 0 (1 = bad sum / length)
  22 p a*8 b*8            check staging (Fletcher: a += byte, b += a, 32 bit), then ROM 0x6FD0 erases, writes and
                          verifies the page        -> 62 0 (1 = check failed, 2 = page refused, 3 = flash error)
  23                      reset by the watchdog    -> 63 0
Page 0 (user area) is refused. NEVER LOSE POWER WHILE A PAGE IS WRITTEN (1-3 s): page 15 also holds Roland's start-up
data, and a unit with that page half written does not reach any update menu. Roland's own update has the same weak spot.
"""
import os, sys
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from h8asm import Asm

BLOCK, BLOCK_END = 0x1F8100, 0x1F9000
RAM_CODE, RAM_VARS, STAGE = 0x594000, 0x595000, 0x420000     # in the area Roland's own updater uses
ROM_DELAY, GETB, GETEV, TICK = 0x4C4E, 0x7258, 0x11D3F8, 0xFFF962
WINDOW = 300
SMR_SCR, TDR, SSR, RDR = 0xFFFF7A, 0xFFFF7B, 0xFFFF7C, 0xFFFF7D
ROM_CLR, ROM_PRINT, ROM_FLUSH, ROM_FLASHW, ROM_FLASHINIT, ROM_SAFEVEC = 0x268A, 0x2E36, 0x49E2, 0x6FD0, 0x71FC, 0x7976
K_EXIT = 0x24
BUFMAX = 0xA0
ERRBOX = 0x12346E
SETUP_MSGS = (0x1260, 0x1ABA5A)


def cmp_w_abs(a, addr, v): a.mov_w_from_abs(addr, 0); a.cmp_w_imm(v, 0)


def ram_program():
    a = Asm(RAM_CODE)
    LEN, BUF = RAM_VARS, RAM_VARS + 0x10
    a.label('u_start')
    a.jsr(ROM_FLASHINIT)
    a.mov_b_imm(0x30, 'r0l'); a.mov_b_to_abs('r0l', SMR_SCR)            # polled: TE + RE, no interrupts
    a.mov_l_imm('t_ready', 6); a.bsr16('u_show')

    a.label('u_main')
    a.bsr16('u_frame')
    a.mov_b_from_abs(BUF, 'r0l'); a.cmp_b_imm(0x7D, 'r0l'); a.bne16('u_main')
    a.mov_b_from_abs(BUF + 1, 'r0l'); a.cmp_b_imm(0x56, 'r0l'); a.bne16('u_main')
    a.mov_b_from_abs(BUF + 2, 'r0l')
    for c in (0x01, 0x02, 0x20, 0x21, 0x22, 0x23):
        a.cmp_b_imm(c, 'r0l'); a.beq16('c_%02x' % c)
    a.bra16('u_main')

    # ---- one SysEx frame into BUF (without F0 / F7), LEN = bytes; too long or broken by a status byte: start over
    a.label('u_frame')
    a.bsr16('u_rx'); a.cmp_b_imm(0xF0, 'r0l'); a.bne('u_frame')
    a.label('uf_new')
    a.mov_l_imm(BUF, 6); a.mov_w_imm(0, 5)
    a.label('uf_lp')
    a.bsr16('u_rx')
    a.cmp_b_imm(0xF7, 'r0l'); a.beq('uf_end')
    a.cmp_b_imm(0xF0, 'r0l'); a.beq('uf_new')
    a.btst_imm(7, 'r0l'); a.bne('u_frame')
    a.cmp_w_imm(BUFMAX, 5); a.bcc('u_frame')
    a.mov_b_st('r0l', 6); a.adds1(6); a.add_w_imm(1, 5); a.bra('uf_lp')
    a.label('uf_end')
    a.mov_w_to_abs(5, LEN)
    a.cmp_w_imm(3, 5); a.bcs('u_frame')
    a.rts()

    a.label('u_rx')                                                     # -> r0l; real-time bytes skipped
    a.mov_b_from_abs(SSR, 'r0h')
    a.mov_b_rr('r0h', 'r1l'); a.and_b_imm(0x38, 'r1l'); a.beq('ur_ok')  # overrun / framing / parity: clear
    a.and_b_imm(0xC7, 'r0h'); a.mov_b_to_abs('r0h', SSR); a.bra('u_rx')
    a.label('ur_ok')
    a.btst_imm(6, 'r0h'); a.beq('u_rx')
    a.mov_b_from_abs(RDR, 'r0l'); a.bclr_abs(6, SSR)
    a.cmp_b_imm(0xF8, 'r0l'); a.bcc('u_rx')
    a.rts()

    a.label('u_tx')                                                     # r1l
    a.btst_abs(7, SSR); a.beq('u_tx')
    a.mov_b_to_abs('r1l', TDR); a.bclr_abs(7, SSR)
    a.rts()

    a.label('u_head')                                                   # r2l = reply command
    for v in (0xF0, 0x7D, 0x56): a.mov_b_imm(v, 'r1l'); a.bsr16('u_tx')
    a.mov_b_rr('r2l', 'r1l'); a.bra16('u_tx')

    a.label('u_reply')                                                  # r2l = command, r2h = status
    a.bsr16('u_head'); a.mov_b_rr('r2h', 'r1l'); a.bsr16('u_tx')
    a.mov_b_imm(0xF7, 'r1l'); a.bra16('u_tx')

    a.label('u_num')                                                    # er6 -> nibbles, r5l = count -> er0, er6 moves on
    a.sub_l(0, 0)
    a.label('un_lp')
    a.shl32(0, 4); a.mov_b_ldinc(6, 'r1l'); a.and_b_imm(0x0F, 'r1l'); a.or_b_rr('r1l', 'r0l')
    a.add_b_imm(0xFF, 'r5l'); a.bne('un_lp')
    a.rts()

    a.label('u_show')                                                   # er6 = second line
    a.push_l(6); a.jsr(ROM_CLR)
    a.mov_w_imm(0, 0); a.mov_w_imm(0, 8); a.mov_l_imm('t_head', 1); a.jsr(ROM_PRINT)
    a.pop_l(6)
    a.mov_w_imm(0, 0); a.mov_w_imm(2, 8); a.mov_l_rr(6, 1); a.jsr(ROM_PRINT)
    a.jsr(ROM_FLUSH)
    a.rts()

    def answer(cmd, status):
        a.mov_b_imm(cmd | 0x40, 'r2l'); a.mov_b_imm(status, 'r2h'); a.bsr16('u_reply'); a.bra16('u_main')

    def need(n, cmd):                                                   # frame length must be exactly n
        a.mov_w_from_abs(LEN, 0); a.cmp_w_imm(n, 0); a.bne16('bad_%02x' % cmd)

    a.label('c_01')
    a.mov_b_imm(0x41, 'r2l'); a.bsr16('u_head')
    for ch in b'UPD1\xF7': a.mov_b_imm(ch, 'r1l'); a.bsr16('u_tx')
    a.bra16('u_main')

    a.label('c_02')
    need(11, 0x02)
    a.mov_l_imm(BUF + 3, 6); a.mov_b_imm(6, 'r5l'); a.bsr16('u_num'); a.mov_l_rr(0, 4)
    a.mov_b_imm(2, 'r5l'); a.bsr16('u_num'); a.mov_w_rr(0, 5)
    a.cmp_w_imm(65, 5); a.bcc16('bad_02'); a.cmp_w_imm(0, 5); a.beq16('bad_02')
    a.mov_b_imm(0x42, 'r2l'); a.bsr16('u_head')
    a.label('c2_lp')
    a.mov_b_ldinc(4, 'r3l')
    a.mov_b_rr('r3l', 'r1l')
    for _ in range(4): a.shlr_b('r1l')
    a.bsr16('u_tx')
    a.mov_b_rr('r3l', 'r1l'); a.and_b_imm(0x0F, 'r1l'); a.bsr16('u_tx')
    a.dec_w1(5); a.bne('c2_lp')
    a.mov_b_imm(0xF7, 'r1l'); a.bsr16('u_tx'); a.bra16('u_main')
    a.label('bad_02'); answer(0x02, 0x7F)

    a.label('u_page')                                                   # er0 = page number -> er4 = flash address
    a.and_w_imm(0x0F, 0); a.extu_l(0); a.mov_w_rr(0, 8); a.mov_w_imm(0, 0)   # er0 = p << 16
    a.mov_l_rr(0, 4); a.add_l_imm(0x100000, 4)
    a.rts()

    a.label('c_20')
    need(4, 0x20)
    a.mov_b_from_abs(BUF + 3, 'r0l'); a.extu_w(0); a.bsr16('u_page')
    a.mov_l_imm(STAGE, 6); a.mov_w_imm(0x4000, 5)
    a.label('c20_lp')
    a.mov_l_ind(4, 0); a.mov_l_st(0, 6); a.adds4(4); a.adds4(6); a.dec_w1(5); a.bne('c20_lp')
    answer(0x20, 0)
    a.label('bad_20'); answer(0x20, 1)

    a.label('c_21')
    a.mov_w_from_abs(LEN, 5); a.cmp_w_imm(11, 5); a.bcs16('bad_21')     # 7D 56 21 off*4 sum*2 + at least one byte
    a.btst_imm(0, 'r5l'); a.beq16('bad_21')
    a.add_w_imm(-9 & 0xFFFF, 5); a.shlr_w(5); a.mov_w_rr(5, 3)          # r3 = bytes
    a.mov_l_imm(BUF + 3, 6); a.mov_b_imm(4, 'r5l'); a.bsr16('u_num'); a.mov_l_rr(0, 4)
    a.mov_l_rr(4, 0); a.mov_w_rr(3, 1); a.extu_l(1); a.add_l_rr(1, 0)   # off + bytes <= 0x10000
    a.cmp_l_imm(0x10001, 0); a.bcc16('bad_21')
    a.add_l_imm(STAGE, 4)
    a.mov_b_imm(2, 'r5l'); a.bsr16('u_num'); a.mov_b_rr('r0l', 'r2l')   # r2l = wanted sum
    a.push_l(6); a.push_w(3)                                            # first pass: only the sum
    a.mov_b_imm(0, 'r2h')
    a.label('c21_sum')
    a.mov_b_imm(2, 'r5l'); a.bsr16('u_num'); a.add_b_rr('r0l', 'r2h'); a.dec_w1(3); a.bne('c21_sum')
    a.pop_w(3); a.pop_l(6)
    a.cmp_b_rr('r2l', 'r2h'); a.bne16('bad_21')
    a.label('c21_wr')
    a.mov_b_imm(2, 'r5l'); a.bsr16('u_num'); a.mov_b_st('r0l', 4); a.adds1(4); a.dec_w1(3); a.bne('c21_wr')
    answer(0x21, 0)
    a.label('bad_21'); answer(0x21, 1)

    a.label('c_22')
    need(20, 0x22)
    a.mov_b_from_abs(BUF + 3, 'r0l'); a.and_b_imm(0x0F, 'r0l'); a.beq16('ref_22')
    a.mov_l_imm(STAGE, 6); a.sub_l(1, 1); a.sub_l(2, 2); a.sub_l(3, 3); a.mov_w_imm(0, 5)   # 65536 rounds
    a.label('c22_ck')
    a.mov_b_ldinc(6, 'r3l'); a.add_l_rr(3, 1); a.add_l_rr(1, 2); a.dec_w1(5); a.bne('c22_ck')
    a.push_l(2); a.push_l(1)
    a.mov_l_imm(BUF + 4, 6)
    a.mov_b_imm(8, 'r5l'); a.bsr16('u_num'); a.mov_l_rr(0, 3)           # u_num uses r1l
    a.mov_b_imm(8, 'r5l'); a.bsr16('u_num'); a.mov_l_rr(0, 4)
    a.pop_l(1); a.pop_l(2)
    a.cmp_l_rr(3, 1); a.bne16('bad_22')
    a.cmp_l_rr(4, 2); a.bne16('bad_22')
    a.mov_l_imm('t_write', 6); a.bsr16('u_show')
    a.mov_b_from_abs(BUF + 3, 'r1l'); a.and_b_imm(0x0F, 'r1l'); a.mov_l_imm(STAGE, 0); a.jsr(ROM_FLASHW)
    a.push_w(0)
    a.mov_l_imm('t_ready', 6); a.bsr16('u_show')
    a.pop_w(0)
    a.cmp_w_imm(1, 0); a.bne16('err_22')
    answer(0x22, 0)
    a.label('bad_22'); answer(0x22, 1)
    a.label('ref_22'); answer(0x22, 2)
    a.label('err_22'); answer(0x22, 3)

    a.label('c_23')
    a.mov_b_imm(0x63, 'r2l'); a.mov_b_imm(0, 'r2h'); a.bsr16('u_reply')
    a.mov_l_imm('t_boot', 6); a.bsr16('u_show')
    a.mov_l_imm(400000, 0)                                              # let the reply leave
    a.label('c23_w'); a.subs1(0); a.cmp_l_imm(0, 0); a.bne('c23_w')
    for val, reg in ((0x5A5F, 0xFFFFBE), (0x5A00, 0xFFFFBC), (0xA578, 0xFFFFBC)):  # RSTCSR: power-on reset; TCNT; TCSR: on
        a.mov_w_imm(val, 0); a.mov_w_to_abs(0, reg)
    a.mov_l_imm(2000000, 0)
    a.label('c23_x'); a.subs1(0); a.cmp_l_imm(0, 0); a.bne('c23_x')
    a.mov_l_imm('t_power', 6); a.bsr16('u_show')                        # no reset: ask for the switch
    a.label('c23_h'); a.bra('c23_h')

    a.label('t_head'); a.string('ROSETTA UPDATER')
    a.label('t_ready'); a.string('READY')
    a.label('t_write'); a.string('WRITING, KEEP POWER ON')
    a.label('t_boot'); a.string('RESTARTING')
    a.label('t_power'); a.string('DONE. POWER OFF/ON')
    a.align2()
    code = a.assemble()
    assert len(code) % 2 == 0 and RAM_CODE + len(code) < RAM_VARS
    return code, a.labels


def flash_block(main_entry, errlog):
    """-> (bytes, labels). main_entry = Rosetta's fixed entry address, errlog = 12 RAM bytes for the IDE registers"""
    blob, _ = ram_program()
    a = Asm(BLOCK)
    a.label('b_hook')                                                   # replaces the once-per-boot jsr 0x12ED24
    a.jsr(0x12ED24)
    for r in range(7): a.push_l(r)
    a.mov_l_from_abs(TICK, 4); a.mov_w_imm(0, 5)                        # er4 = start, r5 = match state
    a.sub_l_imm(12, 7)                                                  # room for one event
    a.label('bw_lp')
    a.push_l(4); a.push_l(5)
    a.jsr(GETB)
    a.pop_l(5); a.pop_l(4)
    a.cmp_w_imm(0xFFFF, 0); a.beq('bw_ev')
    a.mov_l_imm('rescue', 1); a.mov_w_rr(5, 2); a.extu_l(2); a.add_l_rr(2, 1); a.mov_b_ld(1, 'r1l')
    a.cmp_b_rr('r0l', 'r1l'); a.beq('bw_hit')
    a.mov_w_imm(0, 5); a.cmp_b_imm(0xF0, 'r0l'); a.bne('bw_lp')
    a.label('bw_hit')
    a.add_w_imm(1, 5); a.cmp_w_imm(5, 5); a.beq16('launch')
    a.bra('bw_lp')
    a.label('bw_ev')
    a.mov_l_rr(7, 0); a.push_l(4); a.push_l(5); a.push_l(0); a.jsr(GETEV); a.adds4(7); a.pop_l(5); a.pop_l(4)
    a.mov_w_ld(7, 0); a.cmp_w_imm(1, 0); a.bne('bw_time')
    a.mov_w_disp(2, 7, 0); a.cmp_w_imm(1, 0); a.bne('bw_time')
    a.mov_w_disp(4, 7, 0); a.cmp_w_imm(K_EXIT, 0); a.beq16('launch')
    a.label('bw_time')
    a.mov_l_from_abs(TICK, 0); a.sub_l(4, 0); a.cmp_l_imm(WINDOW, 0); a.bcs16('bw_lp')
    a.add_l_imm(12, 7)
    a.jsr(main_entry)
    for r in reversed(range(7)): a.pop_l(r)
    a.rts()

    a.label('launch')                                                   # never returns; same shutdown as Roland's updater
    a.raw(bytes([0x04, 0x80]))                                          # orc #0x80,ccr
    a.jsr(0x11B912)
    a.jsr(ROM_SAFEVEC)
    a.mov_w_imm(0, 0); a.jsr(0x11D7BC)
    a.mov_w_imm(0, 0); a.jsr(0x11C62E)
    a.mov_w_imm(0, 0); a.mov_w_to_abs(0, 0xFFF85E)
    a.raw(bytes([0x04, 0x80, 0x01, 0x41, 0x04, 0x07]))                  # I bit and EXR mask 7: nothing but NMI
    a.mov_l_imm('blob', 1); a.mov_l_imm(RAM_CODE, 2); a.mov_w_imm(len(blob) // 2, 3)
    a.label('la_cp')
    a.mov_w_ld(1, 0); a.mov_w_st(0, 2)
    a.raw(bytes([0x0B, 0x81, 0x0B, 0x82]))                              # adds #2,er1 / er2
    a.dec_w1(3); a.bne('la_cp')
    a.mov_l_imm(0xFFF600, 7)
    a.jmp(RAM_CODE)

    # Setup ERROR filter (RAM vector 0xFFF856, runs BEFORE Roland's update check: keep it tiny)
    a.label('errbox')
    for m in SETUP_MSGS: a.cmp_l_imm(m, 0); a.beq('eb_quiet')
    a.jmp(ERRBOX)
    a.label('eb_quiet')
    for k, r in enumerate((0x600004, 0x600006, 0x600008, 0x60000A, 0x60000C, 0x60000E, 0x60001C, 0x600002)):
        a.mov_b_from_abs(r, 'r0l'); a.mov_b_to_abs('r0l', errlog + k)
    a.mov_w_to_abs(1, errlog + 8)
    a.mov_w_from_abs(errlog + 10, 0); a.add_w_imm(0x100, 0); a.mov_w_to_abs(0, errlog + 10)
    a.sub_w_rr(0, 0)
    a.rts()
    a.label('rescue'); a.raw(bytes([0xF0, 0x7D, 0x56, 0x7E, 0xF7]))
    a.align2()
    a.label('blob'); a.raw(blob)
    code = a.assemble()
    assert a.labels['blob'] % 2 == 0 and BLOCK + len(code) <= BLOCK_END, len(code)
    return code, a.labels


def fletcher(data):
    a = b = 0
    for x in data: a = (a + x) & 0xFFFFFFFF; b = (b + a) & 0xFFFFFFFF
    return a, b


if __name__ == '__main__':
    blob, _ = ram_program(); code, lab = flash_block(0x1F9000, 0xFFEFC0)
    print('RAM program %d bytes, flash block %d of %d' % (len(blob), len(code), BLOCK_END - BLOCK))
