"""DSP check of the 0.15 recording states (record -> silence up to the loop's end -> hold) in the esp.py simulator, with
one voice playing the take back. Only the sampler's own words run (the full program was checked with vssamp.py + hw).
usage: python -I tools/test_take.py <take s> <pitch ratio> <hold set too late by, s>     (run several at once)"""
import math, os, sys
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import vssamp as V, esp

FS, FULL = 44100, 0x7FFFFF


def run(take, ratio, late):
    prog = [0] * V.START + V.words(1, voices_on=(0,)) + [0] * (768 - V.END)
    _, P, _ = V.build(1)
    last = max(i for i, w in enumerate(prog) if w) + 14
    eram = esp.Eram(17); core = esp.Core(prog, [0] * 256, eram, name='core1')
    for i in range(len(eram.mem)): eram.mem[i] = esp.crunch(int(0.4 * FULL * math.sin(2 * math.pi * 3000 * i / FS)))   # old audio
    def coef(n, v): prog[P[n]] = V.set_coef(prog[P[n]], v); core.prog = prog
    def tick(x=0):
        core.wg(V.IN_G, x)
        for pc in range(V.START, last): eram.tick(esp.fields(core.prog[pc])[4], pc); core.step(pc)
        core.pos = (core.pos - 1) & 0xFF; eram.tick_sample()
        return core.rg(V.OUT_G + 1) / FULL
    tone = lambda n, f: int(0.4 * FULL * math.sin(2 * math.pi * f * n / FS))
    coef('age_g', 0); coef('rec_fb', 0); coef('rec_in', 64); tick(); coef('age_g', 64)
    n_take = int(take * FS)
    for n in range(n_take): tick(tone(n, 500))
    coef('rec_in', 0)
    for n in range(int((1.487 + late) * FS) - n_take): tick(tone(n, 2000))      # still sounding at the input: must not get in
    coef('rec_fb', 64)
    for _ in range(5000): tick()
    for k, x in zip(('d2', 'd1', 'd0'), V.delta_fields(ratio)): coef('v0_' + k, x)
    coef('v0_g', 0); tick(); coef('v0_g', 64); coef('v0_t', 100)
    end = take / ratio
    y = [tick() for _ in range(int((end + 0.1) * FS))]
    def part(a, b):
        z = y[int(a * FS):int(b * FS)]
        return sum(1 for p, q in zip(z, z[1:]) if p < 0 <= q) / (b - a), max(map(abs, z))
    s, e = part(0.02, 0.12), part(end - 0.12, end - 0.02)
    room = min(end + 0.09, 1.48 / ratio)
    after = part(end + 0.005, room)[1] if room > end + 0.01 else 0.0
    ok = all(abs(f - 500 * ratio) < 12 and pk > 0.1 for f, pk in (s, e)) and after < 0.002
    print('take %.2f s, ratio %.2f, late %2.0f ms: start %.0f Hz %.2f | end %.0f Hz %.2f | after the take %.5f -> %s'
          % (take, ratio, late * 1000, *s, *e, after, 'ok' if ok else 'BAD'))


if __name__ == '__main__': run(*map(float, sys.argv[1:4]))
