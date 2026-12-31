#!/usr/bin/env python3
"""Emulator test for fix-uart-overflow (uart1_isr keeps two bytes and ignores the update port).

  * the image differs from stock only in the handler's body (0x5605..0x5622) and the version
    pointer, and nothing is appended but the version string;
  * the handler on its own (uart1_isr, 0x55F2), all of RAM filled with a pattern:
      - from the XMOS pins, messages of up to 300 bytes change nothing but the buffer
        (0x76, 0x77), the valid flag (0x78) and the index (0x7A), and keep the first two bytes;
      - messages of up to two bytes leave RAM as in stock after every byte, for every class and
        every rate; with a third and a fourth byte the finished message is the one stock keeps;
      - on the update port's pins no byte changes anything;
      - registers, SP and the interrupt flags are as after the stock handler, and a call takes
        under 2% of a byte's time on the wire;
      - the base image writes outside its buffer, so the checks above can fail;
  * all 256 NEC commands through the IR translate hook (0x5D10) behave as in stock,
    in standby and on every page;
  * whole firmware from reset, on models of the EEPROM and the I2C bus, base and fix side by side:
      - six bytes on the update port in standby switch the base on, and not the fix;
      - the check for a real amp (README.md): eight bytes in standby set the base's volume to 5
        and change no other setting, and nothing on the fix;
      - a finished DSD message there (02 02 FF, no overflow) makes the base set the DAC up for
        DSD at the next power-on, and not the fix;
      - LED strip data (60 random colours, 30 times a second) in standby and during a cold
        power-up: the fix ends up as if nothing had been sent (settings, EEPROM, audio chips,
        screen), the base does not;
      - with the amp on, the XMOS messages give the same format, DAC setup and screen on both.
  * --in <image> (run_tests.py, "fix-uart-overflow in <image>"): the handler's checks and the
    standby and cold power-up scenarios on that image alone.
"""
import os
import random
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.dirname(os.path.dirname(HERE))
sys.path.insert(0, os.path.join(ROOT, "tools", "emu"))
sys.path.insert(0, HERE)
from emu8051 import Emu8051  # noqa: E402
from ao300 import Amp, CLOCK_HZ, T3_TICK, NEC_POWER  # noqa: E402
from i2c import I2CBus, DAC  # noqa: E402
import build_patch as bp     # noqa: E402
import features              # noqa: E402  (tools/patch, on the path through build_patch)

INTEGRATION = True           # `emu_test.py --in <feature>`: the fix's promises in that image

TEST_IMG = bp.OUT_IMAGE
BASE_IMG = bp.BASE_IMAGE
UART1_ISR = 0x55F2
BODY = range(0x5605, 0x5623)         # the handler between `mov R7,SBUF` and `pop PSW`
APPLY_TAIL = 0x5640                  # input_apply, needs real hardware
SP, SCON, SBUF, P_SW1, IE = 0x81, 0x98, 0x99, 0xA2, 0xA8
UPDATE_PORT, XMOS = 0x00, 0x40       # P_SW1 bits 7:6: UART1 on P3.0/P3.1, or on P3.6/P3.7
CLASS, RATE, VALID, INDEX_HI, INDEX = 0x76, 0x77, 0x78, 0x79, 0x7A
END = 0xFF                           # the byte that ends a message
POWER, FORMAT_CODE = 0x4F, 0x4E      # power state; what format_poll last set the DAC up for
VOLUME = 0x31                        # speaker volume
STACK = 0x88                         # SP as set by the firmware
# what a handler call may touch besides its buffer: R0 and R7 of bank 1, and the stack
SCRATCH = {0x08, 0x0F} | set(range(STACK + 1, STACK + 5))
EEPROM_READ_DATA = 0x5970            # eeprom_read: mov R7,IAP_DATA
EEPROM_WRITE = 0x58AF                # R6:R7 address, R5 byte
EEPROM_ERASE = 0x59D0                # R6:R7 address
# a used amp: magic and power-on flag (sector 0), a settings record away from every default (sector
# 0x0200): volume 25, USB, speakers, -, EQ 2, bass and treble, blue, headphone volume 18, -, dimmer, filter 3
EEPROM = {0x0001: 0x45, 0x0002: 1, 0x0201: 25, 0x0202: 1, 0x0203: 1, 0x0204: 0, 0x0205: 2, 0x0206: 12,
          0x0207: 11, 0x0208: 4, 0x0209: 18, 0x020A: 0, 0x020B: 1, 0x020C: 3}
SETTINGS = (0x31, 0x47, 0x2B, 0x4A, 0x39, 0x35, 0x2A, 0x4D, 0x52, 0x33, 0x29, 0x2C)   # the same in RAM
BYTE_CLOCKS = CLOCK_HZ * 10 // 115200    # one byte on the wire: 8N1 at 115200 baud
LEDS, FPS = 60, 30
# the fifth byte lands on the index; +1, and the sixth goes to 0x76 + that: the power state
SWITCH_ON = bytes([1, 2, 3, 4, (POWER - CLASS - 1) & 0xFF, 1])
# the same with a harmless target, to check a real amp: speaker volume 5. The first end byte closes
# whatever came before, the last one sets the index back. 01 00 is what the XMOS sends when idle
VOLUME_5 = bytes([END, 1, 0, 3, 4, (VOLUME - CLASS - 1) & 0xFF, 5, END])

fails = []


def check(name, ok, detail=""):
    print("  %-72s %s %s" % (name, "OK  " if ok else "FAIL", detail))
    if not ok:
        fails.append(name)


def image_diff():
    print("\nImage diff vs stock")
    a = open(BASE_IMG, "rb").read()
    b = open(TEST_IMG, "rb").read()
    changed = {i for i in range(len(a)) if a[i] != b[i]}
    body = changed & set(BODY)
    check("only the handler's body (0x%04X..0x%04X) and the version pointer changed" % (BODY[0], BODY[-1]),
          bool(body) and changed - body <= {0x22CB, 0x22CD}, str(sorted("%04X" % i for i in changed - body)))
    check("nothing appended but the version string", b[len(a):bp.CODE_ADDR] == b"\xFF" * (bp.CODE_ADDR - len(a))
          and b[bp.CODE_ADDR:] == bp.VERSION_TEXT.encode() + b"\0")


# ---- the handler on its own ----------------------------------------------------------------------

def cpu(img_path, seed=1):
    """A CPU between two instructions of the main loop, every RAM byte a pattern, the buffer empty."""
    e = Emu8051(open(img_path, "rb").read())
    rnd = random.Random(seed)
    for i in range(256):
        e.iram[i] = rnd.randrange(256)
    for i in (CLASS, RATE, VALID, INDEX_HI, INDEX):
        e.iram[i] = 0
    e.sfr[SP] = STACK
    return e


def receive(e, data, port=XMOS):
    """The bytes arrive one after the other, each with its interrupt; clocks of the slowest call."""
    slowest = 0
    for b in data:
        e.sfr[P_SW1] = port
        e.sfr[SBUF] = b
        e.sfr[SCON] = 0x51                   # receiver on, RI
        t = e.cycles
        e.call(UART1_ISR, max_steps=1000)
        slowest = max(slowest, e.cycles - t)
    return slowest


def ram(e, ignore=SCRATCH):
    return {i: e.iram[i] for i in range(256) if i not in ignore}


def differences(a, b):
    return sorted("%02X" % i for i in a if a[i] != b[i])


def long_messages(img_path):
    stray, kept, resync = set(), True, True
    for seed in range(8):
        rnd = random.Random(seed)
        data = bytes(rnd.randrange(END) for _ in range(300))
        e = cpu(img_path, seed)
        before = ram(e)
        try:
            for n, b in enumerate(data, 1):
                receive(e, [b])
                stray |= set(differences(before, ram(e))) - {"%02X" % i for i in (CLASS, RATE, VALID, INDEX)}
                kept &= n < 2 or (e.iram[CLASS], e.iram[RATE]) == (data[0], data[1])
            receive(e, [END])
            resync &= (e.iram[VALID], e.iram[INDEX]) == (0xFF, 0)
            receive(e, [1, 5, END])
            resync &= (e.iram[CLASS], e.iram[RATE], e.iram[VALID], e.iram[INDEX]) == (1, 5, 0xFF, 0)
        except RuntimeError as ex:           # the handler's own return address was overwritten
            stray.add("%s after %d bytes" % (ex, n))
    check("messages of 1..300 bytes: nothing outside the buffer changes", not stray, str(sorted(stray)[:12]))
    check("messages of 2..300 bytes: the first two bytes stay", kept)
    check("the end byte is seen after any length, and the next message is read", resync)


def update_port(img_path):
    changed = set()
    for index in (0, 1, 2):
        for valid in (0, 0xFF):
            e = cpu(img_path)
            e.iram[INDEX], e.iram[VALID] = index, valid
            before = ram(e)
            for b in range(256):
                receive(e, [b], UPDATE_PORT)
                changed |= set(differences(before, ram(e)))
                if changed:
                    break
    check("on the update port's pins no byte changes anything, the end byte included", not changed,
          str(sorted(changed)))


def handler_test():
    print("\nThe handler (uart1_isr, 0x55F2), the standalone image")
    long_messages(TEST_IMG)
    update_port(TEST_IMG)

    e = cpu(BASE_IMG)
    receive(e, SWITCH_ON[:5])
    index = e.iram[INDEX]
    receive(e, [0x5A])
    check("base: the fifth byte is the index, the sixth goes where it points (RAM 0x%02X)" % POWER,
          index == SWITCH_ON[4] + 1 and e.iram[POWER] == 0x5A)

    messages = [[c, r, END] for c in range(END) for r in (0, 1, 5, 12, 200)]
    messages += [[c, r, END] for c in (0, 1, 2, 5, 200) for r in range(END)]
    messages += [[END]] + [[c, END] for c in range(END)]
    b, t = cpu(BASE_IMG), cpu(TEST_IMG)
    diffs = 0
    for m in messages:
        for byte in m:
            receive(b, [byte])
            receive(t, [byte])
            diffs += ram(b) != ram(t)
    check("%d messages of up to two bytes: RAM as stock after every byte" % len(messages), diffs == 0,
          "(%d diffs)" % diffs)
    diffs = 0
    for extra in ([7], [7, 9], [0xFE], [0xFE, 0]):
        for c, r in ((1, 5), (2, 2), (5, 12), (0, 0)):
            receive(b, [c, r] + extra + [END])
            receive(t, [c, r] + extra + [END])
            diffs += ram(b) != ram(t) or (t.iram[CLASS], t.iram[RATE]) != (c, r)
    check("with a third and a fourth byte: the same finished message as stock", diffs == 0, "(%d diffs)" % diffs)

    clocks = {}
    diffs = []
    for name, port in (("XMOS", XMOS), ("update port", UPDATE_PORT)):
        for flags in (0x50, 0x51, 0x52, 0x53):      # neither, RI, TI, both
            for index in (0, 1):
                for byte in (0, 5, END):
                    r = []
                    for img in (BASE_IMG, TEST_IMG):
                        e = cpu(img)
                        e.iram[INDEX] = index
                        for a in (0xE0, 0xF0, 0x82, 0x83):  # A, B, DPTR
                            e.sfr[a] = 0xA5
                        e.sfr[0xD0], e.sfr[P_SW1], e.sfr[SBUF], e.sfr[SCON] = 0x95, port, byte, flags
                        t0 = e.cycles
                        e.call(UART1_ISR, max_steps=1000)
                        clocks[img] = max(clocks.get(img, 0), e.cycles - t0)
                        r.append(bytes(e.sfr))
                    if r[0] != r[1]:
                        diffs.append("%s %02X %02X" % (name, flags, byte))
    check("A, B, PSW, DPTR, SP, RI, TI and every other SFR as after the stock handler", not diffs, str(diffs[:6]))
    check("a call takes under 2% of a byte's time on the wire", clocks[TEST_IMG] * 50 < BYTE_CLOCKS,
          "(%d clocks at most, stock %d, of %d)" % (clocks[TEST_IMG], clocks[BASE_IMG], BYTE_CLOCKS))


# ---- the IR path ---------------------------------------------------------------------------------

def make(img_path, cmd, power, page):
    e = Emu8051(open(img_path, "rb").read())
    e.sfr[SP] = STACK
    e.sfr[IE] = 0x80                         # EA on, as in normal running
    e.iram[0x6A] = cmd
    e.iram[POWER] = power
    e.iram[0x45] = page
    e.iram[0x47] = 0x99
    e.iram[0x2B] = 1
    e.iram[0x48], e.iram[0x49] = 0xFF, 0xFF  # theme text colour (white theme)
    e.applied = None

    def apply(em):
        em.applied = em.iram[0x47]
        em.ret()
    e.hooks[APPLY_TAIL] = apply
    return e


def sweep():
    print("\nAll 256 NEC commands vs the stock image")
    diffs = 0
    for power, page in ((1, 1), (0, 1), (1, 0), (1, 2), (1, 3)):
        for cmd in range(256):
            r = []
            for img in (BASE_IMG, TEST_IMG):
                e = make(img, cmd, power, page)
                e.call(0x5D10, max_steps=10_000)
                r.append((e.R(7), e.iram[0x47], e.applied, e.iram[0x6F], e.iram[0x45], e.lcd.pixels))
            if r[0] != r[1]:
                diffs += 1
                print("    cmd 0x%02X power %d page %d: %s vs %s" % (cmd, power, page, r[0], r[1]))
    check("identical results for every command, power and page", diffs == 0, "(%d diffs)" % diffs)


# ---- the whole firmware --------------------------------------------------------------------------

class Run:
    """One amp from a cold power-up on models of the EEPROM and the I2C bus, with bytes arriving at
    UART1: `source` is an iterator over byte slots (a byte, or None for an idle one), `port` the
    pins it is wired to. As on the chip, a byte is only received while P_SW1 has UART1 on them.

    The slots follow each other at 115200 baud, handed over on the harness's 0.5 ms tick, five or
    six at a time. A byte that arrives while interrupts are off is lost."""

    def __init__(self, img_path, source=None, port=UPDATE_PORT):
        self.eeprom = dict(EEPROM)
        self.source, self.port, self.clocks, self.busy, self.crash = source, port, 0, False, None
        self.amp = Amp(open(img_path, "rb").read())
        self.bus = I2CBus(self.amp)
        e = self.e = self.amp.e

        def read(em):
            em.sfr[0xC2] = self.eeprom.get((em.sfr[0xC3] << 8) | em.sfr[0xC4], 0xFF)

        def write(em):
            self.eeprom[(em.R(6) << 8) | em.R(7)] = em.R(5)

        def erase(em):
            sector = ((em.R(6) << 8) | em.R(7)) & ~0x1FF
            for k in [k for k in self.eeprom if k & ~0x1FF == sector]:
                del self.eeprom[k]
        e.hooks[EEPROM_READ_DATA] = read
        e.hooks[EEPROM_WRITE] = write
        e.hooks[EEPROM_ERASE] = erase
        self.amp.set_pin(0xC0, 5, 0)         # P4.5 low: USB audio is active
        self.bus.inputs[(0xB0, 0x01)] = 0x20 # expander P1_5 high, as on the amp: low selects the DSD codes on USB
        harness = e.on_tick

        def tick(em):
            harness(em)
            self.clocks += T3_TICK
            if not self.busy:                # not from within the handler itself
                self.busy = True
                try:
                    self.deliver(em)
                finally:
                    self.busy = False
        e.on_tick = tick
        self.wait(10.0)                      # on by itself, unmuted, settings saved

    def deliver(self, e):
        while self.clocks >= BYTE_CLOCKS:
            self.clocks -= BYTE_CLOCKS
            b = next(self.source, None) if self.source else None
            if b is None or e.sfr[P_SW1] & 0xC0 != self.port or not e.sfr[SCON] & 0x10:
                continue
            e.sfr[SBUF] = b
            e.sfr[SCON] |= 1
            if e.sfr[IE] & 0x90 == 0x90:     # EA and ES
                e.interrupt(0x0023)

    def wait(self, seconds):
        """Run on; firmware that runs into data (stock with an overwritten stack) stops the amp."""
        if self.crash is None:
            try:
                self.amp.wait(seconds)
            except RuntimeError as ex:
                self.crash = str(ex)

    def press(self, cmd, seconds):
        self.amp.press(cmd)
        self.wait(seconds)

    def send(self, data, seconds=0.5, port=UPDATE_PORT):
        self.source, self.port = iter(data), port
        self.wait(seconds)
        self.source = None

    @property
    def on(self):
        return self.crash is None and self.amp.powered

    def result(self):
        """What the owner is left with: settings in RAM and EEPROM, the audio chips, the screen."""
        return {"crash": self.crash, "power": self.e.iram[POWER], "page": self.amp.page,
                "settings": [self.e.iram[a] for a in SETTINGS], "EEPROM": self.eeprom,
                "audio pins and NJW1194": self.amp.state, "I2C registers": self.bus.regs,
                "format": self.e.iram[FORMAT_CODE], "screen": bytes(self.e.lcd.gram)}


def compare(a, b):
    x, y = a.result(), b.result()
    return [k for k in x if x[k] != y[k]]


def strip(seed):
    """LED strip data: 60 random colours, 30 times a second, as byte slots."""
    rnd = random.Random(seed)
    slots = 115200 // 10 // FPS
    while True:
        frame = [rnd.randrange(256) for _ in range(3 * LEDS)]
        yield from frame + [None] * (slots - len(frame))


def standby(img_path):
    r = Run(img_path)
    came_on = r.on
    r.press(NEC_POWER, 4.0)
    return r, came_on and not r.on


def standby_scenarios(img_path, label, base_path=None):
    print("\nWhole firmware, %s: bytes on the update port in standby" % label)
    quiet, ok = standby(img_path)
    quiet.press(NEC_POWER, 10.0)
    check("without data: on after the cold power-up, standby, on again with the settings kept",
          ok and quiet.on and [quiet.e.iram[a] for a in SETTINGS] == [EEPROM[0x0201 + i] for i in range(12)],
          str([quiet.e.iram[a] for a in SETTINGS]))

    def six(path):
        r, _ = standby(path)
        r.send(SWITCH_ON, 3.0)
        return r
    r = six(img_path)
    check("six bytes (%s): still in standby" % SWITCH_ON.hex(" "), r.crash is None and not r.on)
    if base_path:
        check("base: the same six bytes switch it on", six(base_path).on)

    def volume(path):
        r, _ = standby(path)
        r.send(VOLUME_5)
        stayed_off = r.crash is None and not r.on
        r.press(NEC_POWER, 10.0)
        return r, stayed_off and r.on
    r, ok = volume(img_path)
    check("the real amp's check (%s), then Power: as without it" % VOLUME_5.hex(" "), ok and not compare(r, quiet),
          str(compare(r, quiet)))
    if base_path:
        b, ok = volume(base_path)
        now, before = ([x.e.iram[a] for a in SETTINGS] for x in (b, quiet))
        check("base: the same eight bytes set the volume to 5 and change no other setting",
              ok and now == [5] + before[1:] and before[0] != 5, "(volume %d, was %d)" % (now[0], before[0]))

    def dsd(path):
        r, _ = standby(path)
        r.send(b"\x02\x02\xFF" * 3)
        r.press(NEC_POWER, 10.0)
        return r
    r = dsd(img_path)
    check("a DSD message (02 02 FF), then Power: as without it", r.on and not compare(r, quiet), str(compare(r, quiet)))
    if base_path:
        b = dsd(base_path)
        dac = {k[1] for k in set(b.bus.regs) | set(quiet.bus.regs)
               if k[0] == DAC and b.bus.regs.get(k) != quiet.bus.regs.get(k)}
        check("base: the same message sets the DAC up for DSD (code D2)", b.on and b.e.iram[FORMAT_CODE] == 0xD2
              and 0x070002 in dac, "(DAC registers %s)" % " ".join("%06X" % a for a in sorted(dac)))

    def led(path, seed):
        r, _ = standby(path)
        r.send(strip(seed), 5.0)
        stayed_off = r.crash is None and not r.on
        if stayed_off:
            r.press(NEC_POWER, 10.0)
        return r, stayed_off
    for seed in range(3):
        r, stayed_off = led(img_path, seed)
        check("LED data for 5 s (%d): still in standby, and Power brings it back as without it" % seed,
              stayed_off and r.on and not compare(r, quiet), str(compare(r, quiet)))
    if base_path:
        seen = []
        for seed in range(3):
            r, stayed_off = led(base_path, seed)
            seen.append("crashed" if r.crash else "switched itself on" if not stayed_off else
                        "did not wake" if not r.on else "changed" if compare(r, quiet) else "fine")
        check("base: the same data upsets it every time", "fine" not in seen, "(%s)" % ", ".join(seen))


def cold_scenarios(img_path, label, base_path=None):
    print("\nWhole firmware, %s: a cold power-up with LED data on the update port" % label)
    quiet = Run(img_path)
    for seed in range(3):
        r = Run(img_path, strip(seed))
        check("LED data from the first moment (%d): on, as without it" % seed, r.on and not compare(r, quiet),
              str(compare(r, quiet)))
    if base_path:
        seen = []
        for seed in range(3):
            r = Run(base_path, strip(seed))
            seen.append("crashed" if r.crash else "did not come on" if not r.on else
                        "changed" if compare(r, quiet) else "fine")
        check("base: the same data upsets it at least once", set(seen) != {"fine"}, "(%s)" % ", ".join(seen))


def xmos_scenario():
    print("\nWhole firmware, base and fix: XMOS messages with the amp on, on USB")
    runs = [Run(img) for img in (BASE_IMG, TEST_IMG)]
    codes, diffs = [], []
    messages = [(1, r) for r in range(13)] + [(2, r) for r in range(6)] + [(c, 5) for c in (3, 4, 5, 6, 0)] + [(1, 5)]
    for m in messages:
        for r in runs:
            r.send(bytes(m) + b"\xFF", 1.0, XMOS)
        codes.append(runs[1].e.iram[FORMAT_CODE])
        if compare(*runs):
            diffs.append((m, compare(*runs)))
    check("%d messages: the same format, DAC setup and screen" % len(messages), not diffs, str(diffs[:3]))
    check("the messages do reach the format poll", len(set(codes)) > 10, "(%d different codes)" % len(set(codes)))
    b, f = runs
    f.send(bytes(range(200)) + b"\xFF" + bytes([1, 6]) + b"\xFF", 1.0, XMOS)      # stock would not survive this one
    b.send(bytes([1, 6]) + b"\xFF", 1.0, XMOS)
    check("200 bytes too many, then a message: as the message alone", not compare(b, f), str(compare(b, f)))


def integration(img_path, label):
    """What the fix promises in any image that contains it (run_tests.py: "fix-uart-overflow in <feature>")."""
    print("\nIntegration, %s: the handler (uart1_isr, 0x55F2)" % label)
    long_messages(img_path)
    update_port(img_path)
    standby_scenarios(img_path, label)
    cold_scenarios(img_path, label)


def finish():
    print("\n" + ("ALL PASS" if not fails else "FAILURES: %s" % ", ".join(fails)))
    sys.exit(1 if fails else 0)


def main():
    if len(sys.argv) == 3 and sys.argv[1] == "--in":        # run_tests.py: this fix inside another image
        integration(features.image(sys.argv[2]), sys.argv[2])
        finish()
    image_diff()
    handler_test()
    sweep()
    standby_scenarios(TEST_IMG, "the standalone image", BASE_IMG)
    cold_scenarios(TEST_IMG, "the standalone image", BASE_IMG)
    xmos_scenario()
    finish()


if __name__ == "__main__":
    main()
