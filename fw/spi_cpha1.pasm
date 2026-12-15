; SPI controller, CPHA = 1 (modes 1 and 3), MSB first, 4 SM cycles per bit.
; Same pins, config and host protocol as spi_cpha0.pasm.
; CPOL: define IDLE 0 / LEAD 1 for mode 1, IDLE 1 / LEAD 0 for mode 3.
.define IDLE 0
.define LEAD 1
.side_set 1
.wrap_target
    out x, 32        side IDLE      ; byte count - 1
    set pins, 0      side IDLE      ; CS_n low
byteloop:
    set y, 7         side IDLE
bitloop:
    out pins, 1      side LEAD [1]  ; drive MOSI on the leading edge
    in pins, 1       side IDLE      ; sample MISO on the trailing edge
    jmp y-- bitloop  side IDLE
    jmp x-- byteloop side IDLE
    set pins, 1      side IDLE      ; CS_n high
.wrap
