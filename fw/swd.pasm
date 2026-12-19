; SWD host (ARM serial wire debug), as a half-duplex bit engine the host sequences.
; Pins: side-set = SWCLK, out_base = in_base = set_base = SWDIO (set_count 1).
; Config: side_set 1, out/in shift right, autopull threshold 32, no autopush.
; Host word: bit 0 = 1 to drive SWDIO, bits [31:1] = cycles - 1. Then
;   drive: data words, one bit per cycle, LSB first, any length;
;   read:  nothing; up to 32 cycles, RX gets one word with the last bit in bit 31.
; The target changes SWDIO on the rising edge, so a read samples late in the high phase.
; Transaction: drive 8 (request), read 4 (turnaround + ACK), then
;   read: read 32 (data), read 2 (parity + turnaround);  write: read 1, drive 33 (data, parity).
.define LO 4
.define HI 4
.side_set 1
.wrap_target
    out y, 1          side 0
    out x, 31         side 0
    jmp !y read       side 0
    set pindirs, 1    side 0
wloop:
    out pins, 1       side 0 [LO]   ; SWDIO changes while SWCLK is low
    jmp x-- wloop     side 1 [HI]   ; target samples on the rising edge
    jmp flush         side 0
read:
    set pindirs, 0    side 0
rloop:
    nop               side 1 [HI]   ; target drives SWDIO after the rising edge...
    in pins, 1        side 0        ; ...and it has crossed the synchronizer by now
    jmp x-- rloop     side 0
    push              side 0
flush:
    mov osr, null     side 0        ; drop the unused bits of the last data word
    out null, 32      side 0
.wrap
