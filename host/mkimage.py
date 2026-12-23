# SPDX-License-Identifier: Apache-2.0
"""Build a load image for host/pemu_board.py: JSON {"writes": [[addr, data], ...], "start": mask}.

    python3 host/mkimage.py selftest selftest.json

selftest: UART TX (SM 0) looped back to UART RX (SM 1) through internal GPIO 20, so it needs
no wiring. Push bytes to SM 0; read them back from SM 1 (byte in bits 31:24).
wire: the same UART pair on real pins, TX on uo[0] and RX on ui[0] (DE10-Standard: jumper GPIO[4]
to GPIO[11]), 115384 baud, so a USB-UART adapter on uo[0] at 115200 also reads it.
eth4: the four-SM 10BASE-T transmitter (TD+ uo[1], TD- uo[2]). Per frame: push
pemu.eth_frame64(...)[1..3] to SMs 1-3, pause SM 0, push its 4 words, enable SM 0.
"""
import json
import os
import sys

sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", "tools"))
import pemu  # noqa: E402

FW = os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", "fw")


def fw(name):
    with open(os.path.join(FW, name)) as f:
        return f.read()


def image(name, uart_clkdiv=1):
    if name == "selftest":
        w = [(pemu.REG_PAD_OUT, 1 << 20)]  # TX idles high
        w += pemu.sm_writes(0, fw("uart_tx.pasm"), set_base=20, out_base=20, clkdiv=uart_clkdiv)
        w += pemu.sm_writes(1, fw("uart_rx.pasm"), in_base=20, jmp_pin=20, clkdiv=uart_clkdiv)
        return {"writes": w, "start": 0b0011}
    if name == "wire":
        w = [(pemu.REG_PAD_OUT, 1 << 8)]  # TX idles high
        w += pemu.sm_writes(0, fw("uart_tx.pasm"), set_base=8, out_base=8, clkdiv=65)
        w += pemu.sm_writes(1, fw("uart_rx.pasm"), in_base=15, jmp_pin=15, clkdiv=65)
        return {"writes": w, "start": 0b0011}
    if name == "eth4":
        w = pemu.fabric_writes(fw("eth4.fab"))
        w += pemu.sm_writes(0, fw("eth4_head.pasm"), **pemu.ETH4_HEAD)
        w += pemu.sm_writes(1, fw("eth4_part.pasm"), {"SKIP": 5}, **pemu.ETH4_PART)
        w += pemu.sm_writes(2, fw("eth4_part.pasm"), {"SKIP": 10}, **pemu.ETH4_PART)
        w += pemu.sm_writes(3, fw("eth4_tail.pasm"), **pemu.ETH4_TAIL)
        return {"writes": w, "start": 0b1111}
    raise SystemExit(f"unknown image {name}: selftest, wire, eth4")


if __name__ == "__main__":
    with open(sys.argv[2], "w") as f:
        json.dump(image(sys.argv[1]), f)
