; SPI controller, CPHA = 0 (modes 0 and 2), MSB first, 4 SM cycles per bit.
; Pins: side-set = SCK, out_base = MOSI, in_base = MISO, set_base = CS_n.
; Config: side_set 1, out/in shift left, autopull/autopush threshold 8.
; Host: push (nbytes - 1), then each byte as (byte << 24). RX: one byte per word.
; CPOL: define IDLE 0 / LEAD 1 for mode 0, IDLE 1 / LEAD 0 for mode 2.
.define IDLE 0
.define LEAD 1
.side_set 1
.wrap_target
    out x, 32        side IDLE      ; byte count - 1
    set pins, 0      side IDLE      ; CS_n low
byteloop:
    set y, 7         side IDLE
bitloop:
    out pins, 1      side IDLE [1]  ; drive MOSI before the leading edge
    in pins, 1       side LEAD      ; sample MISO on the leading edge
    jmp y-- bitloop  side LEAD
    jmp x-- byteloop side IDLE
    set pins, 1      side IDLE      ; CS_n high
.wrap
