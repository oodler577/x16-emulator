; Run with the stock Calypso NET.BIN in RAM bank 2. BSD-2-Clause.
.cpu "65c02"
.enc "ascii"
.cdef 0,127,0
* = $0800
    sei
    cld
    stz $9fb4
    lda serial_enabled
    beq select_bank
    lda #4
    ldx #$e0
    ldy #$9f
    jsr $8000
    bcs fail
    jsr $8018
    bcs fail
    ldx #<serial_endpoint
    ldy #>serial_endpoint
    jsr $801b
    bcs fail
select_bank:
    lda #2
    sta $00
    ldx #<hostname
    ldy #>hostname
    stx $04
    sty $05
    lda #9
    sta $06
    jsr $a00f
    lda $15
    bne fail
    lda $14
    cmp #4
    bne fail
    lda $04
    cmp #127
    bne fail
    ldx #15
save_ip:
    lda $04,x
    sta address,x
    dex
    bpl save_ip

    stz slot
open:
    ldx #15
copy_ip:
    lda address,x
    sta $04,x
    dex
    bpl copy_ip
    lda #4
    sta $14
    lda slot
    sta $15
    lda #1
    sta $16
    ldx slot
    lda port_low,x
    sta $17
    lda port_high,x
    sta $18
    jsr $a000
    lda $04
    bne fail
    inc slot
    lda slot
    cmp #4
    bne open

    stz slot
wait_connected:
    jsr $a00c
    ldx slot
    lda $04,x
    and #6
    cmp #4
    beq fail
    cmp #2
    bne wait_connected
    inc slot
    lda slot
    cmp #4
    bne wait_connected

    lda serial_enabled
    beq exchange_start
    lda #$5a
    jsr serial_echo
exchange_start:
    stz slot
exchange:
    lda slot
    sta outgoing
    jsr set_args
    lda #<outgoing
    sta $07
    lda #>outgoing
    sta $08
    jsr $a006
    lda $04
    bne fail
    lda $05
    cmp #1
    bne fail
wait_read:
    jsr $a00c
    ldx slot
    lda $04,x
    and #1
    beq wait_read
    jsr set_args
    lda #<incoming
    sta $07
    lda #>incoming
    sta $08
    jsr $a009
    lda $04
    bne fail
    lda $05
    cmp #1
    bne fail
    lda outgoing
    eor #$ff
    cmp incoming
    bne fail
    lda slot
    sta $04
    jsr $a003
    inc slot
    lda serial_enabled
    beq next
    lda slot
    cmp #1
    bne next
    ; Slot 0 is closed while serial and Calypso slots 1–3 remain live.
    lda #$a5
    jsr serial_echo
    jsr $801e
    bcs fail
next:
    lda slot
    cmp #4
    bne exchange

    ; A refused connect reads $24 (error bit and reset code), also after
    ; the close, until the slot is opened again.
    ldx #15
copy_refused_ip:
    lda address,x
    sta $04,x
    dex
    bpl copy_refused_ip
    lda #4
    sta $14
    stz $15
    lda #1
    sta $16
    lda refused_port
    sta $17
    lda refused_port+1
    sta $18
    jsr $a000
    lda $04
    bne fail
wait_refused:
    jsr $a00c
    lda $04
    beq wait_refused
    cmp #$24
    bne fail
    stz $04
    jsr $a003
    jsr $a00c
    lda $04
    cmp #$24
    bne fail
    ldx #<success
    ldy #>success
    bra report
fail:
    ldx #<failure
    ldy #>failure
report:
    stx $fa
    sty $fb
    ldy #0
print:
    lda ($fa),y
    beq done
    jsr $ffd2
    iny
    bra print
done:
    jmp $ffff
serial_echo:
    sta serial_value
serial_send:
    lda serial_value
    jsr $8009
    bcc serial_read
    cmp #1
    beq serial_send
    bra fail
serial_read:
    jsr $8006
    bcc serial_compare
    cmp #1
    beq serial_read
    bra fail
serial_compare:
    eor #$ff
    cmp serial_value
    bne fail
    rts
set_args:
    lda slot
    sta $04
    lda #1
    sta $05
    stz $06
    rts
serial_enabled: .text "SERIAL"
serial_endpoint: .text "127.0.0.1:00000", 0
serial_value: .byte 0
hostname: .text "localhost"
port_low: .text "LOWS"
port_high: .text "HIGH"
refused_port: .text "RP"
success: .text "CALYPSO PASS", 13, 0
failure: .text "CALYPSO FAIL", 13, 0
address: .fill 16, 0
slot: .byte 0
outgoing: .byte 0
incoming: .byte 0
