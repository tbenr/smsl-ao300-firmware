# Fix: bytes on the update port no longer overwrite the firmware's RAM

In standby and while it starts, the amp listens to its serial update port. Stock stores
every byte that arrives there and never checks how many there have been, so a few of them
overwrite the firmware's own variables. Software on the PC that sends data to any CH340
does this without knowing it: the amp switches itself on, stops answering the remote, comes
up half on, or loses its settings. With this fix the update port has no effect on the
running firmware. The standalone image is stock plus the fix; the RESET page shows
`v1.4 tbenr uo1`.

## Status

On one amp, another owner's, since 2026-12-31 (their report): the check below passes. No theme
includes it yet. See `docs/status.md`.

## Check it on an amp

Eight bytes show the bug and the fix, without any LED software:

1. Set the speaker volume to anything but 5 and put the amp in standby.
2. Send `FF 01 00 03 04 BA 05 FF` to the amp's serial port, at 115200 baud, 8N1.
3. Switch the amp on with the remote.

Stock comes back with volume 5, and with the fix the volume is unchanged. The first FF ends
whatever came before. `BA` sets the index so that `05` lands on RAM 0x31, the speaker volume, and
the last FF sets the index back, so no other setting changes. On that other owner's amp the
volume was 5 with the firmware it had before, and stayed at 11 with `uo1`. Sound over USB is
normal there, and the format and sample rate shown are right, so the XMOS messages still arrive.

## The bug

`uart1_isr` (0x55F2) receives messages from the XMOS: a format class, a rate index and 0xFF
as the end. Its buffer is two bytes, 0x76 and 0x77. Every other byte goes to
`0x76 + index`, and the index (0x7A) goes up by one, with no limit. Only a 0xFF sets it
back.

| Byte in a row | Where it goes |
|---|---|
| 1, 2 | the buffer |
| 3 | 0x78, the valid flag |
| 4 | 0x79, the index's high byte (nothing else reads it) |
| 5 | 0x7A, the index itself |
| 6 | 0x77 + the fifth byte, anywhere in internal RAM |
| 7 on | the addresses after it |

The XMOS is not known to send more than two. But `standby_power_step` (0x55BC) moves UART1 with
the power state: in standby, and from a cold start until the amp is on, it sits on P3.0/P3.1,
where the update port's CH340 is. The bytes then come from the computer.

- **Six bytes are enough.** `01 02 03 04 D8 01`: the fifth sets the index to 0xD8, it goes up
  to 0xD9, and the sixth lands on 0x76 + 0xD9 = 0x4F, the power state. The amp switches
  itself on.
- **A finished message does harm without any overflow.** `format_poll` (0x4638) reads the
  buffer again at the next power-on, and the format code it makes also decides how the DAC is
  set up. After `02 02 FF` in standby the DAC comes up set for DSD, until the XMOS sends its
  next message.

## Who sends bytes there

The CH340's USB ID is 1A86:7523, and LED strip controllers use the same chip. One owner's PC
runs SignalRGB (their report, December 2026). Its log shows it taking the amp for a WhirlwindFX
LED strip with 60 LEDs. In the ten days that amp was connected over USB:

- it came up half on, with only the volume and a format tag on the screen and a garbled menu;
- twice it came back on right after going to standby, and once it did not wake;
- twice it needed a second try at the switch on the back;
- twice it lost settings.

Once its text was a very dark purple that no COLOR setting has. That is what a colour setting
out of range looks like: `settings_load_eeprom` makes it 10, two past the end of the table at
0x9241, where the text "BT CLEAR" holds the bytes 20 43.

SignalRGB's log does not show what it sends, so the link to this bug is inferred from the log
and from the emulator, where data for such a strip gives the same faults. With the fix, the same
amp stayed in standby and woke with its settings while SignalRGB was running, in a couple of
tries on 2026-12-31. A couple of starts at the switch on the back, with USB connected, went as
they should too.

## The fix

In place, 30 bytes for 30 (0x5605..0x5622), the handler between `mov R7,SBUF` and `pop PSW`:

```
mov A,P_SW1 ; anl A,#0xC0 ; jz done      UART1 on P3.0/P3.1: drop the byte
cjne R7,#0xFF,byte
mov 0x7A,#0 ; mov 0x78,#0xFF ; sjmp done   end: index = 0, buffer valid
byte:  mov A,0x7A ; add A,#0xFE ; jc done  two bytes are in: ignore the rest
       add A,#0x78 ; mov R0,A ; mov A,R7 ; mov @R0,A ; inc 0x7A
done:  (stock) pop PSW ; pop ACC ; reti
```

- The index stays 0..2. Its high byte is never written and stays 0.
- For the XMOS nothing changes. Messages of up to two bytes leave RAM as in stock after
  every byte. If it ever sends three or four, the finished message is the one stock keeps.
- No hook, no code in the patch area, no new variables. A call takes 28 clocks at most (stock
  26), of the 2083 between two bytes.
- Updating is not affected. The Source key in standby and a cold power-up start the
  bootloader, which has its own code for the port.

## What it does not cover

- **A byte that is on the wire at the moment UART1 moves to the XMOS** can still arrive as one
  stray byte, as in stock. The first XMOS message is then read one byte late, and format and
  rate are wrong until the next one.
- **The bootloader.** A cold power-up starts it before the firmware, and it listens to the
  same port. What it does with stray bytes is not known.

## Including it in another build

`fix_uart_overflow.py` holds the fix on its own (`PATCHES`, `XDATA = []`); `build_patch.py` here
is only its standalone image. A build lists it in `INCLUDES` (`docs/development.md`, "Feature
graph"). `tools/build.py` checks that the patch is applied, and `run_tests.py` runs
"fix-uart-overflow in <that image>": this test's `integration()` on the including image.

A debug channel on the header pins in standby, one of the ideas in `docs/bus-map.md`, would have
to take its bytes before this fix drops them.

## Tests (`emu_test.py`)

- **Image diff.** Only 0x5605..0x5622 and the version pointer change.
- **The handler on its own.** RAM is filled with a pattern. Eight random messages of 300 bytes
  change nothing but the buffer, the flag and the index, checked after every byte; the end
  byte and the next message are still read. On the update port's pins none of the 256 values
  changes anything. 2806 messages of up to two bytes (every first byte, every second byte)
  leave the same RAM as stock after every byte. All registers come back as from the stock
  handler.
- **IR sweep.** All 256 NEC commands through 0x5D10, in standby and on pages 0..3, match
  stock.
- **Full firmware, stock and fix side by side**, on models of the EEPROM and the I2C bus.
  LED data is 60 random colours, 30 times a second, at 115200 baud.
  - The six bytes in standby: stock switches on, the fix stays in standby.
  - The eight bytes of the check above: stock comes back with volume 5 and every other setting
    kept, the fix as without them.
  - `02 02 FF` in standby, then Power: stock sets the DAC up for DSD (format code 0xD2, registers
    0x070002 and 0x070004 among others). The fix ends up as without the message.
  - LED data for 5 s in standby, then Power, and LED data from the first moment of a cold
    power-up, three of each: the fix ends up with the settings, the EEPROM, the audio chips
    and the screen of a run without data. Stock fails all six.
  - 25 XMOS messages with the amp on: the same format, DAC setup and screen on both. After 200
    bytes too many the fix reads the next message correctly.
- **Integration** (`--in <feature>`). The handler's checks and the standby and cold power-up
  scenarios on that image.
