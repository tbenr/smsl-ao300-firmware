"""Fix: bytes on the update port no longer overwrite the firmware's RAM.

Stock v1.4: uart1_isr (0x55F2) stores every byte that is not 0xFF at 0x76 + index and adds one to
the index (RAM 0x7A), with no limit; only a 0xFF sets the index back. The buffer is two bytes. The
third byte in a row overwrites the valid flag (0x78), the fourth and the fifth the index itself,
and the sixth goes to an address the fifth has chosen. The XMOS sends two bytes and a 0xFF, but in
standby and until the amp has powered on UART1 is on P3.0/P3.1, the update port, and there the
bytes come from whatever the USB cable's other end sends to a CH340. RGB lighting software that
takes the chip for an LED strip is enough: the amp switches itself on, stops answering, or loses
its settings. A finished message there does harm without any overflow: format_poll reads it at the
next power-on and may set the DAC up for DSD.

The fix, in place: a byte that arrives on the update port's pins is dropped, and from the XMOS
only the first two bytes of a message are stored. The rest is ignored until the 0xFF, which for a
third and a fourth byte gives the same finished message as stock. The index therefore stays 0..2,
and its high byte (0x79), which nothing else reads, stays 0.

Other builds list "fix-uart-overflow" in INCLUDES and take the patch through features.patches(INCLUDES)
(tools/patch/features.py; docs/development.md, "Feature graph").
"""
import os
import sys

sys.path.insert(0, os.path.join(os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__)))),
                                "tools", "patch"))
from asm51 import Asm  # noqa: E402
from uikit import S  # noqa: E402

ADDR = 0x5605                         # after the handler's `mov R7,SBUF`; the stock `pop PSW` at 0x5623 follows
# Stock: FF -> index = 0, valid = FF; any other byte -> mov @(0x76 + index),R7 / inc index (16 bits)
STOCK = bytes.fromhex("eff46011 7476257af8a60f057ae57a700d05798009 757900757a007578ff")
XDATA = []                            # XDATA the fix uses: none (stock RAM 0x76..0x78 and 0x7A only)


def body():
    """The new body of the handler, assembled at ADDR."""
    a = Asm(ADDR)
    S(a, """
; uart1_isr's body: R7 (bank 1, RAM 0x0F) holds the byte, 0x5623 restores PSW and A and returns.
mov A,0xA2                  ; P_SW1, bits 7:6: the pins UART1 is on
anl A,#0xC0
jz 0x5623                   ; P3.0/P3.1, the update port: not the XMOS, drop the byte
cjne R7,#0xFF,uo_byte
mov 0x7A,#0x00              ; end of the message: index = 0,
mov 0x78,#0xFF              ; buffer valid
sjmp 0x5623
uo_byte:
mov A,0x7A                  ; index
add A,#0xFE                 ; index - 2, carry from 2 on
jc 0x5623                   ; two bytes are in: ignore the rest until the 0xFF
add A,#0x78                 ; 0x76 + index
mov R0,A
mov A,R7
""")
    a.i("mov @R0,A", 0xF6)            # not in Asm's instruction table
    S(a, "inc 0x7A")
    code = a.resolve()
    if len(code) != len(STOCK):
        raise SystemExit("fix-uart-overflow: the body is %d bytes, not %d" % (len(code), len(STOCK)))
    return code, a


PATCHES = [(ADDR, STOCK, body()[0], "uart1_isr: nothing from the update port, two bytes a message from the XMOS")]
