"""Emulator test of updater.py with the real build: every way in, a full page update, and every refused message.
Real code runs: launcher, RAM program, mask-ROM text calls. Modelled: SCI0 (polled), ROM 0x6FD0 (page write), watchdog.
usage: python -I tools/test_updater.py"""
import os, sys
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import build_v015 as B, updater as U
from vsemu import VSEmu

nib = B.nib
def sx(*b): return [0xF0, 0x7D, 0x56, *b, 0xF7]
def data_msg(off, d): return sx(0x21, *nib(off, 4), *nib(sum(d) & 0xFF, 2), *(n for x in d for n in nib(x, 2)))


class Unit(VSEmu):
    """SCI0 polled + watchdog + flash pages"""
    def __init__(self, img):
        super().__init__(bytes(img)); self.rx = []; self.tx = []; self.wdt = []; self.flash_calls = []; self.flash_ok = 1
        self.code_hi = 0x600000; self.polled = False
        self.stubs[U.ROM_FLASHW] = self.flashw
    def flashw(self, e):
        p = self.er[1] & 0xFF; src = self.er[0] & 0xFFFFFF
        self.flash_calls.append(p)
        if self.flash_ok: self.over[p] = bytes(super(Unit, self).rb(src + k) for k in range(0x10000))
        self.er[0] = self.flash_ok
    over = {}
    def rb(self, a):
        a &= 0xFFFFFF
        if a == U.SSR: return 0x80 | (0x40 if self.rx else 0)
        if a == U.RDR: return self.rx.pop(0)
        if 0x100000 <= a < 0x200000 and (a >> 16) & 15 in self.over: return self.over[(a >> 16) & 15][a & 0xFFFF]
        return super().rb(a)
    def wb(self, a, v):
        a &= 0xFFFFFF
        if a == U.TDR: self.tx.append(v & 0xFF)
        if a in (0xFFFFBC, 0xFFFFBD, 0xFFFFBE, 0xFFFFBF): self.wdt.append((a, v & 0xFF))
        return super().wb(a, v)


def enter(img, labels, way):
    u = Unit(img); u.over = {}; t = [1000]; ring = []
    if way == 'sysex': ring = [0xF8, 0xF0, 0xF0, 0x7D, 0x56, 0x7E, 0xF7]
    u.stubs[U.GETB] = lambda e: e.s16(0, ring.pop(0) if ring else 0xFFFF)
    u.stubs[0x12ED24] = lambda e: None
    u.stubs[0x11B912] = lambda e: None
    ev = [(1, 1, 0x1F), (1, 1, 0x24)] if way == 'exit key' else [(1, 1, 0x1F), (2, 1, 0)]
    def getev(e):
        dst = e.rl(e.er[7]); x = ev.pop(0) if ev else (0, 0, 0)          # the argument is on the stack
        for k, v in enumerate(x): e.ww(dst + 2 * k, v)
    u.stubs[U.GETEV] = getev
    [VSEmu.wb(u, U.TICK + k, b) for k, b in enumerate((1000).to_bytes(4, 'big'))]
    u.er[7] = 0xFFF5C0; u.push32(0xDEAD00); u.pc = labels['launch'] if way == 'remote' else labels['b_hook']
    n = 0
    while u.pc != U.RAM_CODE:
        if u.pc == labels['bw_time']: t[0] += 1; [VSEmu.wb(u, U.TICK + k, b) for k, b in enumerate(t[0].to_bytes(4, 'big'))]
        if u.pc == B.CODE: return u, 'rosetta', t[0] - 1000
        u.step(); n += 1
        assert n < 3_000_000, hex(u.pc)
    return u, 'updater', t[0] - 1000


def talk(u, msg, limit=60_000_000):
    """send one frame, run until the program waits for the next byte with nothing left to read"""
    u.tx.clear(); u.rx += msg; idle = 0; n = 0; lab = U.ram_program()[1]
    while idle < 3:
        if u.pc == lab['u_rx'] and not u.rx: idle += 1
        if u.pc == lab['c23_h']: break
        if u.pc in (lab['c23_w'], lab['c23_x']): u.er[0] = 1
        u.step(); n += 1; assert n < limit
    return list(u.tx)


def main():
    img, code, labels = B.build_image()
    ok = []
    for way, want in (('none', 'rosetta'), ('sysex', 'updater'), ('exit key', 'updater'), ('remote', 'updater')):
        u, got, ms = enter(img, labels, way); ok.append((way, got == want)); print('%-9s -> %s after %d ms' % (way, got, ms))
    lab = U.ram_program()[1]
    rep = lambda c, *s: [0xF0, 0x7D, 0x56, c, *s, 0xF7]
    ok.append(('ping', talk(u, sx(1)) == rep(0x41, *b'UPD1')))
    scr = u.screen(); print('\n'.join(scr))
    ok.append(('read', talk(u, sx(2, *nib(0x110624, 6), *nib(15, 2)))[4:-1] == [n for b in B.HEADER_VERSION for n in nib(b, 2)]))
    page = bytearray(img[0xF0000 - 0:0x100000][:0x10000]) if False else bytearray(img[0xE0000:0xF0000])
    assert len(page) == 0x10000
    ok.append(('load page', talk(u, sx(0x20, 15)) == rep(0x60, 0)))
    new = bytearray(page); new[0x9100:0x9140] = bytes(range(64)); new[0xFFFF] ^= 0x55; new[0] ^= 1
    for off in (0x9100, 0xFFC0, 0): ok.append(('data %04X' % off, talk(u, data_msg(off, new[off:off + 64])) == rep(0x61, 0)))
    m = data_msg(0x100, b'\1\2\3'); m[8] ^= 1
    ok.append(('bad sum refused', talk(u, m) == rep(0x61, 1)))
    ok.append(('over the end refused', talk(u, data_msg(0xFFFF, b'\1\2')) == rep(0x61, 1)))
    ok.append(('half byte refused', talk(u, sx(0x21, 0, 0, 0, 0, 0, 1, 0, 1, 5)) == rep(0x61, 1)))
    ok.append(('too long dropped', talk(u, sx(0x21, *([0] * 300))) == []))
    ok.append(('broken frame dropped', talk(u, [0xF0, 0x7D, 0x56, 0x21, 0x90, 0x40]) == []))
    fl = lambda d: nib(U.fletcher(d)[0], 8) + nib(U.fletcher(d)[1], 8)
    ok.append(('wrong check: no write', talk(u, sx(0x22, 15, *fl(page))) == rep(0x62, 1) and not u.flash_calls))
    ok.append(('page 0 refused', talk(u, sx(0x22, 0, *fl(new))) == rep(0x62, 2) and not u.flash_calls))
    ok.append(('page 15 written', talk(u, sx(0x22, 15, *fl(new))) == rep(0x62, 0) and u.flash_calls == [15] and u.over[15] == bytes(new)))
    ok.append(('read back', talk(u, sx(2, *nib(0x1F9100, 6), *nib(4, 2)))[4:-1] == [0, 0, 0, 1, 0, 2, 0, 3]))
    u.flash_ok = 0
    ok.append(('flash error told', talk(u, sx(0x22, 15, *fl(new))) == rep(0x62, 3)))
    ok.append(('reset', talk(u, sx(0x23)) == rep(0x63, 0) and u.wdt == [(0xFFFFBE, 0x5A), (0xFFFFBF, 0x5F), (0xFFFFBC, 0x5A), (0xFFFFBD, 0), (0xFFFFBC, 0xA5), (0xFFFFBD, 0x78)]))
    # the PC tool against the emulated unit: small change, wrong --from, header page, bad flash sum
    import vsremote
    def flash_sum(b): b[0xEFF00:0xEFF04] = ((sum(b[:0xEFF00]) - sum(b[0x64A:0x64A + 31])) & 0xFFFFFFFF).to_bytes(4, 'big'); return b
    class Link:
        def __init__(self, u): self.u = u; self.started = False
        def ping(self): return 'emulated'
        def sysex(self, body, timeout=0):
            if body[0] == 6: return None                                # already in the updater here
            t = talk(self.u, [0xF0, 0x7D, 0x56, *body, 0xF7]); return bytes(t[4:-1])
    nw = bytearray(img); nw[0xE9200:0xE9264] = bytes(range(100)); flash_sum(nw)
    u, _, _ = enter(img, labels, 'remote')
    vsremote.update(Link(u), bytes(nw), bytes(img))
    ok.append(('PC update', u.flash_calls == [15] and u.over[15] == bytes(nw[0xE0000:]) and len(u.wdt) == 6))
    def refused(new, old, inside=img):
        u, _, _ = enter(inside, labels, 'remote')
        try: vsremote.update(Link(u), bytes(new), bytes(old))
        except (SystemExit, AssertionError) as e: print('refused:', e); return not u.flash_calls
        return False
    other = bytearray(img); other[0xE7000] ^= 1                 # the unit differs from --from where new = old
    ok.append(('unknown build in the unit', refused(nw, img, other)))
    hd = bytearray(img); hd[0x700] ^= 1; flash_sum(hd); ok.append(('header page', refused(hd, img)))
    bs = bytearray(img); bs[0xE9200] ^= 1; ok.append(('bad flash sum', refused(bs, img)))
    print(ok); assert all(x for _, x in ok); print('all', len(ok), 'ok')


if __name__ == '__main__': main()
