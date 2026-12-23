# SPDX-License-Identifier: Apache-2.0
"""pemu host over the DE10-Standard's USB-Blaster cable (no extra hardware). Runs on the PC
that has Quartus: it drives `quartus_stp`, which talks to the virtual JTAG node in the FPGA
build (fpga/jtag_host.v).

    python host/pemu_jtag.py selftest      # load the UART self-test image, send b"pemu" back
    python host/pemu_jtag.py wire          # the same over real pins: jumper uo[0] to ui[0]
or from Python:
    p = pemu_jtag.open_quartus()
    p.run_image(mkimage.image("eth4"))     # same API as host/pemu_board.py
"""
import os
import re
import subprocess
import sys
import time

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from pemu_board import ID, REG_ID, Pemu  # noqa: E402


class JtagPemu(Pemu):
    """Pemu whose transfers go through `shift(value40) -> captured40`, one DR scan each."""

    def __init__(self, shift):
        self.shift, self.en = shift, 0

    def xfer(self, rw, addr, data=0):
        # The USB-Blaster stops TCK after each scan, so jtag_host sees a scan's Update-DR only at
        # the start of the next scan: a transfer starts one scan late, and its reply is captured
        # two scans later. Follow-up scans read ID, which has no side effects.
        nop = 1 << 39 | REG_ID << 32
        self.shift(rw << 39 | addr << 32 | data)
        self.shift(nop)                       # starts this transfer
        return self.shift(nop) & 0xFFFFFFFF if rw else 0


class Quartus:
    """A quartus_stp Tcl shell with the FPGA's virtual JTAG node open."""

    def __init__(self, exe="quartus_stp"):
        self.p = subprocess.Popen([exe, "-s"], stdin=subprocess.PIPE, stdout=subprocess.PIPE,
                                  stderr=subprocess.STDOUT, text=True, bufsize=1)
        self.tcl("set hw [lindex [get_hardware_names] 0]")
        # The chain also holds the HPS; take the Cyclone V FPGA (5CS...).
        self.tcl("set dev [lsearch -inline [get_device_names -hardware_name $hw] *5CS*]")
        self.tcl("open_device -hardware_name $hw -device_name $dev")
        self.tcl("device_lock -timeout 10000")
        self.tcl("device_virtual_ir_shift -instance_index 0 -ir_value 1 -no_captured_ir_value")

    def tcl(self, cmd):
        self.p.stdin.write(f'puts "@@[{cmd}]@@"\n')
        for line in self.p.stdout:
            m = re.search(r"@@(.*)@@", line)
            if m:
                return m.group(1)
            if "ERROR" in line:
                raise RuntimeError(line.strip())
        raise RuntimeError("quartus_stp exited")

    def shift(self, v):
        out = self.tcl(f"device_virtual_dr_shift -instance_index 0 -length 40 "
                       f"-dr_value {v:010X} -value_in_hex")
        return int(out, 16)


def open_quartus(exe="quartus_stp"):
    p = JtagPemu(Quartus(exe).shift)
    got = p.read(REG_ID)
    assert got == ID, f"ID register reads {got:#010x}: is the FPGA programmed?"
    return p


if __name__ == "__main__":
    import mkimage
    p = open_quartus()
    p.run_image(mkimage.image(sys.argv[1] if len(sys.argv) > 1 else "selftest"))
    if len(sys.argv) < 2 or sys.argv[1] in ("selftest", "wire"):
        for b in b"pemu":
            p.push(0, b)
        time.sleep(0.1)
        got = bytes((p.pull(1) or 0) >> 24 for _ in range(4))  # 0 if nothing arrived
        print("self-test:", got, "OK" if got == b"pemu" else "FAIL")
