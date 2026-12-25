# SPDX-License-Identifier: Apache-2.0
"""Draw docs/fig/*.svg from traces the tests save with TRACE_DIR set (real simulation data):
    cd test && TRACE_DIR=/tmp/tr make COCOTB_TEST_MODULES=test_can,test_eth,test_usb
    python3 tools/figures.py /tmp/tr
Needs matplotlib (not needed by the tests)."""
import json
import os
import sys

import matplotlib
matplotlib.use("svg")
import matplotlib.pyplot as plt  # noqa: E402

INK, MUTED, ACCENT, WARN = "#1f2328", "#6e7781", "#0969da", "#cf222e"
plt.rcParams.update({"font.family": "sans-serif", "font.size": 9, "svg.fonttype": "none",
                     "axes.spines.top": False, "axes.spines.right": False})
OUT = os.path.join(os.path.dirname(__file__), "..", "docs", "fig")


def lanes(names, height=0.55):
    fig, axs = plt.subplots(len(names), 1, figsize=(9, 0.62 * len(names) + 0.6), sharex=True)
    for ax, n in zip(axs, names):
        ax.set_yticks([])
        ax.set_ylabel(n, rotation=0, ha="right", va="center", color=INK)
        ax.spines["left"].set_visible(False)
        ax.set_ylim(-1.3 if n.startswith("TD") else -0.25, 1.3)
    for ax in axs[:-1]:
        ax.tick_params(bottom=False)
        ax.spines["bottom"].set_visible(False)
    return fig, axs


def step(ax, ys, x0=0, scale=1, color=INK):
    xs = [x0 + i * scale for i in range(len(ys))]
    ax.step(xs, ys, where="post", color=color, lw=1.2)


def can(tr):
    bit = tr["bit"]
    fig, axs = lanes(["chip TXD", "other node", "bus"])
    for ax, key, col in zip(axs, ("chip", "other", "bus"), (ACCENT, MUTED, INK)):
        step(ax, tr[key], scale=1 / bit, x0=-1, color=col)
    lost = next(i for i, (c, b) in enumerate(zip(tr["chip"], tr["bus"])) if c and not b and i > bit and
                all(tr["chip"][i:i + 3 * bit]))
    for ax in axs:
        ax.axvline(lost / bit - 1, color=WARN, lw=0.8, ls="--")
    axs[0].text(lost / bit + 0.3, 0.45, "the chip sends recessive and reads dominant:\nit stops driving for the rest of the frame",
                color=WARN, fontsize=8, va="center")
    axs[-1].set_xlabel("bit times from SOF (1 Mbit/s)")
    fig.suptitle("CAN arbitration: the chip (ID 0x123) loses to ID 0x120 at an ID bit", x=0.01, ha="left", color=INK)
    fig.tight_layout()
    fig.savefig(os.path.join(OUT, "can_arbitration.svg"))


def usb(tr):
    bit = tr["bit"]
    fig, axs = lanes(["D+", "D−", "chip drives"])
    for ax, key, col in zip(axs, ("dp", "dm", "chip"), (INK, INK, ACCENT)):
        step(ax, tr[key], scale=1 / bit, color=col)
    e, rp = tr["eop_end"] / bit, tr["reply"] / bit
    for ax in axs:
        ax.axvspan(e, rp, color=ACCENT, alpha=0.08, lw=0)
    axs[0].text((e + rp) / 2, 1.15, f"{rp - e:.2f} bit times\n(spec: 2 to 6.5)", ha="center", color=ACCENT, fontsize=8)
    axs[2].text(e - 0.5, 0.45, "host: IN token, then end of packet", ha="right", color=MUTED, fontsize=8, va="center")
    axs[2].text(rp + 0.5, 0.45, "chip: its queued DATA1 packet", ha="left", color=ACCENT, fontsize=8, va="center")
    axs[-1].set_xlabel("bit times (1.5 Mbit/s)")
    fig.suptitle("USB device turnaround: the chip answers an IN token with no host CPU in the loop", x=0.01,
                 ha="left", color=INK)
    fig.tight_layout()
    fig.savefig(os.path.join(OUT, "usb_turnaround.svg"))


def eth(tr):
    fig, axs = plt.subplots(2, 1, figsize=(9, 2.6))
    for ax, key, title in zip(axs, ("start", "end"), ("frame start: preamble 1010… into the SFD",
                                                        "frame end: last FCS bits, TP_IDL (300 ns positive), off")):
        ys = tr[key]
        ax.step([i / 6 for i in range(len(ys))], ys, where="post", color=ACCENT, lw=1.1)
        ax.set_yticks([-1, 0, 1], ["−", "off", "+"])
        ax.set_title(title, loc="left", fontsize=8.5, color=INK)
        ax.set_ylim(-1.4, 1.4)
    axs[-1].set_xlabel("bit times (100 ns)")
    fig.suptitle("10BASE-T: TD+ minus TD− from the pin fabric's three-state pair", x=0.01, ha="left", color=INK)
    fig.tight_layout()
    fig.savefig(os.path.join(OUT, "eth_frame.svg"))


if __name__ == "__main__":
    d = sys.argv[1]
    os.makedirs(OUT, exist_ok=True)
    for name, fn in (("can_arbitration", can), ("usb_turnaround", usb), ("eth_frame", eth)):
        fn(json.load(open(os.path.join(d, name + ".json"))))
        print("wrote", name)
