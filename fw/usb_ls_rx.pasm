; Low-speed USB packet receiver for usb_ls.fab. Resynchronizes on every edge, 40 clk per bit.
; Config: clkdiv 1, in_base 21, jmp_pin 22, shift right, autopush 32, stuff ones/6,
; CRC16 poly 0xA001 reflected, crc_tap in.
; RX words: PID and data LSB first, 32 bits each; then the partial word (valid bits on top);
; then {status, CRC residue}: status[13:8] = valid bits in the partial word, and the residue
; is 0xB001 for a good data packet.
.define EDGE 4
.define GAP 20              ; no edge: next bit starts 40-41 clk after the last one
.wrap_target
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
    mov y, status
    push
    in crc, 16
    in y, 16
idle:
    mov t, null
    wait 1 gpio 0
.wrap
