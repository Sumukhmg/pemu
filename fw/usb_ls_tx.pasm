; Low-speed USB packet transmitter for usb_ls.fab: NRZI, bit stuffing, CRC16 and EOP.
; 8 SM cycles per bit at clkdiv 5. Config: out_base 20, set_base 13, set_count 2, stuff ones/6,
; stuff_pad 4, CRC16 poly 0xA001 reflected, crc_tap out.
; Host words: {PID, sync 0x80} << 16 | n, then the payload LSB first. n = payload bits - 1,
; or 0 for a handshake (no payload, no CRC). If the payload is a multiple of 32 bits (or
; empty), append one dummy word.
; Host mode: the packet must be in the FIFO before it starts: clear the SM's enable bit, push,
; set it again.
; Device mode (defines TSRC irq, TIDX 0, PULLMODE noblock, TURN 28): every packet waits for the
; receiver's IRQ 0 and starts 3.4 bit times after the host's EOP (the spec allows 2 to 6.5);
; with nothing queued it sends a NAK. Queue a reply only while the bus is idle.
; 32 words: every jmp must stay in the first 32-word page.
.define TSRC gpio
.define TIDX 13             ; host mode: GPIO 13 is high after the set below, so no wait
.define PULLMODE block
.define TURN 0
    set x, 21               ; ISR = NAK header 0x5A800000 (21's low nibble is 0x5A's high one)
    mov isr, ::x
    in x, 4
.wrap_target
    set pins, 1             ; NRZI state to J, not driving
    wait 1 TSRC TIDX [TURN]
    mov x, isr
    pull PULLMODE           ; device mode: an empty FIFO gives the NAK in x
    out x, 16
    set y, 15
    set pins, 2             ; drive J
head:
    out pins, 1 [3]         ; sync and PID
    mov crc, ~null          ; the CRC covers only the payload
    pull ifempty noblock
    jmp y-- hmore
    jmp !x eop
data:
    out pins, 1 [3]
    pull ifempty noblock
    jmp x-- dmore
    mov osr, ~crc
    set y, 15
tail:
    out pins, 1 [3]         ; CRC16
    jmp y-- tmore
    mov osr, ~status        ; bit 0 = no stuff bit pending
    out y, 1
    jmp y-- eop
    out pins, 1             ; CRC ended in six 1s: send the stuff bit (then a 1 = no change)
    nop [1]
eop:
    set pins, 3 [15]        ; SE0 for 2 bits
    set pins, 2 [7]         ; J for 1 bit; the release is the set at the top
.wrap
hmore:
    jmp head
dmore:
    jmp data [1]
tmore:
    jmp tail [2]
