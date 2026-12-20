; CAN 2.0A transmitter for a TXD/RXD transceiver, with can.fab (arbitration monitor on GPIO 20).
; Waits for 11 recessive bits, sends SOF, then the host's bits with hardware stuffing (any/5)
; and the CRC15 unit, then CRC, delimiter and ACK slot. Stops driving the moment a recessive bit
; reads back dominant (lost arbitration, or a bit error) and drops the rest of the frame.
; 30 SM cycles per bit, sampled at 77 %: 1 Mbit/s at clkdiv 2, 500k at 4, 125k at 16.
; Config: out_base, set_base = TXD; in_base = jmp_pin = 20; in/out shift left; autopull;
; stuff any/5, stuff_pad 7; CRC15 poly 0x4599 init 0, crc_tap out. TXD idles high (PAD_OUT).
; Host: pemu.can_frame(id, data) (word 0 = bits after SOF - 1, then those bits MSB first),
; queued whole before the SM runs. RX FIFO, one word per frame, low 2 bits: 1 ACKed, 0 no ACK,
; 2 lost. Sets IRQ 1 for the frame it sends, so can_rx.pasm on the same chip does not ACK it.
; Not checked: stuff bits read back (receivers flag those). No error frames or retries; the
; host resends.
.define RXD 0
    set y, 21               ; y = 336 SM cycles: 11.2 bit times of recessive = bus idle
    mov isr, y
    in null, 4
    mov y, isr
.wrap_target
    pull block
    out x, 32               ; x = bits after SOF - 1
idle:
    mov t, null
    wait 1 gpio RXD
    mov t, y
    wait 0 gpio RXD         ; dominant before the timeout: bus busy, start over
    jmp tmo go
    jmp idle
go:
    irq 1                   ; "this frame is ours": can_rx.pasm does not ACK it
    in pins, 1              ; reads 0: the stuff counter now holds the SOF
    set pins, 0 [29]        ; SOF
bits:
    out pins, 1 [22]
    jmp pin lost            ; we sent recessive, the bus is dominant
    jmp !x last
    jmp x-- bits [4]
last:
    mov x, ~null            ; OSR = CRC15 then ones: the 16th bit out is the delimiter
    in crc, 15
    in x, 17
    mov osr, isr
    set x, 14
crcbits:
    out pins, 1 [22]
    jmp pin lost [5]
    jmp x-- crcbits
    out pins, 1 [22]        ; CRC delimiter; a pending stuff bit goes out first
    mov crc, null [29]      ; ready for the next frame
    in pins, 2              ; ACK slot: GPIO 20 = 1 if someone drove it dominant
    push
.wrap
lost:
    in pins, 1              ; reads 1, so the next SOF restarts the stuff count cleanly
    irq clear 1             ; the frame on the bus is someone else's
    mov crc, null
drain:
    jmp !x done             ; drop what is left of the frame (x bits)
    out null, 1
    jmp x-- drain
done:
    set x, 2
    mov isr, x
    push
    mov pc, null
