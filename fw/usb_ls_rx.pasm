; Low-speed USB packet receiver for usb_ls.fab. Resynchronizes on every edge, 40 clk per bit.
; Config: clkdiv 1, in_base 21, jmp_pin 22, shift right, autopush 32, stuff ones/6,
; CRC16 poly 0xA001 reflected, crc_tap in.
; RX words: PID and data LSB first, 32 bits each; then the partial word (valid bits on top);
; then {status, CRC residue}: status[13:8] = valid bits in the partial word, and the residue
; is 0xB001 for a good data packet.
; Device replies: after a data packet with a good CRC, or an IN token equal to the word the host
; pushed to this SM (usb_in_token(): PID, address, endpoint and CRC5 in one compare), raise
; IRQ 0 when the host's EOP ends, so the transmitter answers in time. Define SKIP 22 in device
; mode: the receiver then skips its own reply. Words past 31 return through `mov pc, null`.
.define EDGE 4
.define GAP 20              ; no edge: next bit starts 40-41 clk after the last one
.define SKIP 0              ; host mode: D- is high here, so nothing is skipped
idle:
    mov t, null
    wait 1 gpio 0
.wrap
.wrap_target
    mov x, osr              ; the IN token to answer
    pull noblock            ; a new one if the host pushed it, else x keeps the old one
    mov isr, null
    mov t, null             ; wait for a packet without timeout
    set x, GAP
    set y, 7
    wait 1 fab EDGE [17]    ; to mid-bit
sync:
    jmp pin idle            ; SE0 here: keep-alive, not a packet
    in pins, 1
    mov t, x
    wait 1 fab EDGE [17]    ; next edge, or T clocks without one
    jmp y-- sync
    mov isr, null
    set y, 7
pid:
    in pins, 1
    mov crc, ~null
    mov t, x
    wait 1 fab EDGE [17]
    jmp y-- pid
data:
    jmp pin eop
    in pins, 1
    mov t, x
    wait 1 fab EDGE [17]
    jmp data
eop:
    mov y, isr              ; the partial word: a whole token, if this was one
    mov x, status
    push
    in crc, 16
    in x, 16
    mov x, osr
    jmp x!=y notin
reply:
    mov t, null             ; T may hold the rest of the last bit's timeout
    wait 1 gpio 0           ; J: the host's EOP is ending
    irq 0                   ; the transmitter answers
    wait 1 gpio SKIP        ; device mode: let our own reply go by (to its SE0)
home:
    mov pc, null
notin:
    set x, 1                ; x = 0xB001 << 16, the CRC16 residue of a good packet
    in x, 12
    set x, 11
    in x, 4
    mov x, isr
    mov isr, null
    in crc, 16
    mov y, isr
    jmp x!=y home
    jmp reply
