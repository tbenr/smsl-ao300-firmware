#!/usr/bin/env python3
"""Build the fix-uart-overflow image: the stock v1.4 image plus the corrected UART1 handler (fix_uart_overflow.py).

Usage: build_patch.py [base_image]   (default original/extracted/flash.bin)
Writes build/flash_fixuartoverflow.bin and the listing fix_uart_overflow.asm.
"""
import os
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.dirname(os.path.dirname(HERE))
sys.path.insert(0, os.path.join(ROOT, "tools", "patch"))
sys.path.insert(0, HERE)
import features  # noqa: E402
from asm51 import Asm  # noqa: E402
import uikit  # noqa: E402
import fix_uart_overflow  # noqa: E402

BASE = features.STOCK               # the stock v1.4 image (tools/patch/features.py)
INCLUDES = []                       # fix features linked into this image
XDATA = fix_uart_overflow.XDATA     # none
BASE_IMAGE = features.image(BASE)
BASE_SHA = features.STOCK_SHA
OUT_IMAGE = os.path.join(HERE, "build", "flash_fixuartoverflow.bin")
OUT_LISTING = os.path.join(HERE, "fix_uart_overflow.asm")
CODE_ADDR = 0x9640                  # before fix-menu-input (0x9650..0x9675); only the version string goes here
HOOKS = []
PATCHES = [(addr, orig, (lambda labels, new=new: new), note) for addr, orig, new, note in fix_uart_overflow.PATCHES]
VERSION_TEXT = "v1.4 tbenr uo1"


def assemble():
    a = Asm(CODE_ADDR)              # no code here: the fix is in place, listed below as a comment
    for line in fix_uart_overflow.body()[1].listing().splitlines():
        a.comment(line.replace("            ; ", "", 1) if line.startswith("            ; ") else line)
    return a.resolve(), a.labels, a


def main():
    uikit.build_image(base_path=sys.argv[1] if len(sys.argv) > 1 else BASE_IMAGE, base_sha=BASE_SHA,
                      code_addr=CODE_ADDR, assemble=assemble, hooks=HOOKS, patches=PATCHES,
                      version_text=VERSION_TEXT, out_image=OUT_IMAGE, out_listing=OUT_LISTING,
                      title="fix-uart-overflow patch", label_prefixes=("uo_",))


if __name__ == "__main__":
    main()
