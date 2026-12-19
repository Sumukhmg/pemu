; JTAG controller: up to 32 TCK cycles per command, TDI/TMS LSB first, TDO captured.
; Pins: side-set = TCK, out_base = TDI, out_base + 1 = TMS, in_base = TDO.
; Config: side_set 1, out_count 2, out/in shift right, autopull threshold 32, no autopush.
; Host: push (ncycles - 1), then the TDI/TMS bits two per cycle (cycle i in bits 2i, 2i+1),
;   16 cycles per word. RX: one word per command, TDO of the last cycle in bit 31.
; TDO changes on TCK's falling edge and reaches the SM through the 2-flop synchronizer,
; so TCK stays low LO + 1 cycles before TDO is sampled on the rising edge.
.define LO 4
.side_set 1
.wrap_target
    out x, 32        side 0         ; cycle count - 1
bitloop:
    out pins, 2      side 0 [LO]    ; TDI, TMS while TCK is low
    in pins, 1       side 1         ; TDO, as TCK rises
    jmp x-- bitloop  side 1
    push             side 0
    mov osr, null    side 0         ; drop the unused bits of the last data word,
    out null, 32     side 0         ; so the next out autopulls a fresh word
.wrap
