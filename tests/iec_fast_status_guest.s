; SPDX-License-Identifier: BSD-2-Clause
; R49 research diagnostic only. Standard KERNAL TALK/TKSA/UNTALK
; for addressing, VIA1 CB1+CB2 real SRQ/DATA shifting for payload.
; No claim of transparent KERNAL LOAD or 1571 U0 block commands.
.setcpu "65C02"
.ifndef MHZ
    .error "Specify MHZ=2 or 8"
.endif
PB = $9f00
DDR = $9f02
T2L = $9f08
T2H = $9f09
SR = $9f0a
ACR = $9f0b
IFR = $9f0d
IER = $9f0e
TALK = $ffb4
TKSA = $ff96
UNTALK = $ffab
RESULT = $83f0
LEN = $83f1
SAVED = $83f2
EOI = $83f3
DATA = $8400
.segment "CODE"
entry:
    stz RESULT
    stz LEN
    lda ACR
    sta SAVED
    lda IER
    and #4
    pha
    lda #4
    sta IER            ; poll SR IFR, not CPU IRQ
    lda PB
    and #$c7
    sta PB             ; release ATN/ordinary CLK/DATA
    lda DDR
    ora #$38
    sta DDR
    lda SAVED
    and #$e3
    ora #$14           ; mode 5, T2-controlled output
    sta ACR
    lda #5*MHZ-2
    sta T2L
    lda #$ff
    sta SR             ; eight SRQ pulses, DATA released
    ldx #0
preamble:
    lda IFR
    and #4
    bne preamble_done
    dex
    bne preamble
    lda #1
    jmp fail_early
preamble_done:
    lda SAVED
    sta ACR
    lda #8
    jsr TALK
    lda #$6f
    jsr TKSA           ; R49 waits for talker turnaround CLK low
    sei
next_byte:
    stz EOI
    lda SAVED
    and #$e3
    ora #$0c           ; mode 3, external-clock input
    sta ACR
    stz SR             ; arm eight incoming bits
    lda #$ff
    sta T2H
wait_ready:
    bit PB
    bvs ready
    lda IFR
    and #$20
    beq wait_ready
    lda #2
    bra fail
ready:
    lda #MHZ
    sta T2H
    lda PB
    and #$df
    sta PB             ; ready for byte: release DATA
wait_start:
    bit PB
    bvc byte_start
    lda IFR
    and #$20
    beq wait_start
    lda EOI
    bne start_timeout
    inc EOI
    lda PB
    ora #$20
    sta PB             ; EOI acknowledge DATA low for >=80us
    ldx #16*MHZ
hold:
    dex
    bne hold
    bra ready
start_timeout:
    lda #3
    bra fail
byte_start:
    lda #4*MHZ
    sta T2H
wait_shift:
    lda IFR
    and #4
    bne shifted
    lda IFR
    and #$20
    beq wait_shift
    lda #4
    bra fail
shifted:
    lda PB
    ora #$20
    sta PB             ; ACK received byte
    lda SR
    ldy LEN
    sta DATA,y
    inc LEN
    lda EOI
    bne finish
    lda LEN
    cmp #128
    bcs :+
    jmp next_byte
:
    lda #5
fail:
    sta RESULT
finish:
    lda SAVED
    sta ACR
    cli
    jsr UNTALK
    bra restore
fail_early:
    sta RESULT
    lda SAVED
    sta ACR
restore:
    pla
    beq done
    lda #$84
    sta IER
done:
    lda PB
    and #$c7
    sta PB
    rts
