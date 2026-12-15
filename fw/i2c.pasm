; I2C controller, open drain, with clock stretching. Bit = 4 * (Q + 1) SM cycles.
; Pins: SDA = set_base = out_base = in_base, SCL = SDA + 1 = side-set (as pindirs).
; Config: side_set 1, side_pindirs, out/in shift left, pad values 0 (pull-ups external):
; a pin's OE = 1 pulls the line low, OE = 0 releases it.
;
; Host word per byte:  [31] START before  [30] STOP after  [29:22] data  [21] ack bit
;   write: data = byte, ack bit = 1 (release, so the target can ACK)
;   read:  data = 0xFF (release), ack bit = 0 to ACK, 1 to NACK the last byte
; RX word per byte: [8:1] bus data, [0] ACK as seen on the bus (0 = ACK).
.define Q 14
.side_set 1
idle:
    pull                side 0          ; bus idle: SCL released
    jmp parse           side 1
held:
    pull                side 1          ; mid-transfer: hold SCL low
parse:
    out x, 1            side 1          ; START flag
    out y, 1            side 1          ; STOP flag
    mov osr, ~osr       side 1          ; bits now mean "pull low"
    jmp !x bytestart    side 1
    set pindirs, 0      side 1 [Q]      ; SDA released while SCL low
    wait 1 pin 1        side 0 [Q]      ; SCL high (honour stretching)
    set pindirs, 1      side 0 [Q]      ; SDA falls while SCL high: START
bytestart:
    set x, 8            side 1 [Q]      ; 8 data bits + ACK
bitloop:
    out pindirs, 1      side 1 [Q]      ; SDA while SCL low
    wait 1 pin 1        side 0 [Q]      ; release SCL, wait while target stretches
    in pins, 1          side 0 [Q]      ; sample SDA while SCL high
    jmp x-- bitloop     side 1 [Q]
    push                side 1
    jmp !y held         side 1
    set pindirs, 1      side 1 [Q]      ; SDA low while SCL low
    wait 1 pin 1        side 0 [Q]      ; SCL high
    set pindirs, 0      side 0 [Q]      ; SDA rises while SCL high: STOP
    jmp idle            side 0
