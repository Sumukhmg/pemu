; 10BASE-T, four SMs, part 1 of 3 (SM 0). With eth4.fab, eth4_part.pasm (SMs 1, 2) and
; eth4_tail.pasm (SM 3) it sends a full 64-byte frame from 60 host bytes (pemu.eth_frame64),
; which one SM's FIFO could not hold and the SPI port could not stream at 10 Mbit/s.
; Idle: link pulses about every 16 ms. When its FIFO fills: raise GO (GPIO 21) on a bit
; boundary, so the other SMs start counting from the same bit, send the preamble and SFD,
; then the first 16 bytes. Every SM waits on the fabric's bit clock, so they hand over on
; exact bit boundaries without talking to each other.
; Config: out_base 20, set_base 21, set_count 3 (GO, driver on, hold positive), in shift left,
; out shift right, autopull. Queue the 4 words with this SM paused.
.define NLP 23              ; link pulse period: NLP * 2048 polls of 20 cycles (23: 15.7 ms)
.define CLK 2               ; fabric cell with the bit clock
.wrap_target
top:
    set x, NLP
    mov isr, x
    in null, 11
    mov x, isr
    jmp poll
wait:
    jmp x-- poll [15]
    mov pins, ~null
    set pins, 6 [5]         ; link pulse: driver on, held positive, 100 ns
    set pins, 0
.wrap
poll:
    mov osr, status
    out null, 1
    out y, 3                ; y = TX FIFO level
    jmp !y wait
    set y, 3                ; y = 127: our 16 bytes
    mov isr, y
    set y, 31
    in y, 5
    mov y, isr
    pull block
    mov pins, ~null         ; data 1, driver still off
    set x, 30
    wait 1 fab CLK
    wait 0 fab CLK
    set pins, 3             ; bit 0 (a 1): GO, driver on. The other SMs see GO in this half
    wait 1 fab CLK
pre:
    wait 0 fab CLK          ; bits 1-62: 0101...
    mov pins, null
    wait 1 fab CLK
    wait 0 fab CLK
    mov pins, ~null
    wait 1 fab CLK
    jmp x-- pre
    wait 0 fab CLK          ; bit 63, the SFD's last 1
    set pins, 2             ; GO low again, driver stays on
    wait 1 fab CLK
data:
    wait 0 fab CLK
    out pins, 1
    wait 1 fab CLK
    jmp y-- data
    mov pc, null
