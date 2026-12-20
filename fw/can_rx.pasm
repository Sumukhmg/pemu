; CAN 2.0A receiver for a TXD/RXD transceiver: waits for bus idle, syncs on SOF, samples each
; bit at 50 %, destuffs (any/5) and checks CRC15 in hardware, and drives the ACK slot on TXD if
; the CRC is right and the frame is not this chip's own (IRQ 1, set by can_tx.pasm).
; 30 SM cycles per bit, like can_tx.pasm: 1 Mbit/s at clkdiv 2.
; Config: in_base = RXD, set_base = TXD; in shift left, out shift right; autopush 32;
; stuff any/5; CRC15 poly 0x4599 init 0, crc_tap in.
; RX FIFO per frame: the header (low 18 bits: ID, RTR, IDE, r0, DLC), then the 8*DLC + 15 data
; and CRC bits MSB first in 32-bit words, the last one partial (low bits). pemu.can_parse()
; turns them back into a frame. The host may read them after the frame (at most 4 words).
; Not handled: DLC > 8, remote frames with DLC != 0, error frames; edges after SOF do not
; resync, so nodes must agree on the bit rate to about 0.3 %.
; Exactly 64 words. The destuffer drops a stuff bit but the loop still runs, so each loop asks
; `status` first whether the next bit is a stuff bit, and only counts the others.
.define RXD 0
.wrap_target
    set y, 21               ; y = 336 SM cycles: 11.2 bit times of recessive = bus idle
    mov isr, y
    in null, 4
    mov y, isr
idle:
    mov t, null
    wait 1 gpio RXD
    mov t, y
    wait 0 gpio RXD         ; dominant before the timeout: bus busy, start over
    jmp tmo ready
    jmp idle
ready:
    in pins, 1              ; reads 1: the stuff counter ends in 1s, so the SOF starts a run
    mov isr, null
    mov crc, null
    set x, 18               ; SOF + 18 header bits
    wait 0 gpio RXD         ; SOF edge
    jmp hkeep [12]          ; the SOF is never a stuff bit
hbit:
    mov osr, status [12]
    out y, 1                ; y = 1: this bit is a stuff bit
    jmp !y hkeep
    in pins, 1              ; stuff bit: sampled for the destuffer, not kept, not counted
    jmp hbit [13]
hkeep:
    in pins, 1
    jmp !x hdone
    jmp x-- hbit [12]
hdone:
    mov y, isr              ; header
    push
    in y, 4
    in null, 3
    mov x, isr              ; x = 8 * DLC: the data loop runs 8 * DLC + 1 bits
    mov isr, null
    nop
    nop [5]                 ; keeps the bit timing, and starts the next loop on page 1
dbit:
    mov osr, status [12]
    out y, 1
    jmp !y dkeep
    in pins, 1
    jmp dbit [13]
dkeep:
    in pins, 1
    jmp !x ddone
    jmp x-- dbit [12]
ddone:
    set x, 13 [12]          ; the other 14 CRC bits
cbit:
    mov osr, status [12]
    out y, 1
    jmp !y ckeep
    in pins, 1
    jmp cbit [13]
ckeep:
    in pins, 1
    jmp !x cdone
    jmp x-- cbit [12]
cdone:
    push                    ; the last, partial word
    mov y, crc              ; 0 if the CRC is right
    mov osr, status
    out x, 1                ; x = 1: a stuff bit follows the CRC
    jmp !y crcok
    mov pc, null            ; bad CRC: no ACK
crcok:
    jmp !x nostuff [9]
    nop [29]                ; skip the stuff bit
nostuff:
    set y, 1 [24]           ; ... through the CRC delimiter
    mov t, y
    wait 1 irq 1            ; our own frame: IRQ 1 is set; clear it and stay quiet
    jmp tmo ack
    mov pc, null
ack:
    set pins, 0 [29]        ; ACK slot
    set pins, 1
.wrap
