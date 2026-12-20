; SPDX-License-Identifier: BSD-2-Clause
; R49 research diagnostic only. Standard KERNAL OPEN/CLOSE/TALK/TKSA
; for addressing, VIA1 CB1+CB2 real SRQ/DATA shifting for file payload.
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
SETNAM = $ffbd
SETLFS = $ffba
OPEN = $ffc0
CLOSE = $ffc3
RESULT = $83f0
LEN = $83f1
LENHI = $83f2
SAVED = $83f3
EOI = $83f4
DATA = $6000
.segment "CODE"
entry:
    stz RESULT
    stz LEN
    stz LENHI
    lda #filename_end-filename
    ldx #<filename
    ldy #>filename
    jsr SETNAM
    lda #1
    ldx #8
    ldy #0
    jsr SETLFS
    jsr OPEN           ; ordinary address/name bytes, no fast LISTEN
    bcc open_ok
    lda #6
    sta RESULT
    rts
open_ok:
    ; The firmware only accepts the preamble within 2 ms before ATN.
    ; R49 TALK delays about 1 ms before asserting ATN. Mask guest IRQs
    ; across the preamble and that delay so an IRQ cannot consume the
    ; remaining negotiation window (observed intermittent Windows fail).
    sei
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
    lda #$60
    jsr TKSA           ; R49 waits for talker turnaround CLK low
    sei
next_byte:
    stz EOI
    lda SAVED
    and #$e3
    ora #$0c           ; mode 3, external-clock input
    sta ACR
    stz SR             ; arm eight incoming bits
    ; File/dir producer may need milliseconds to prepare another record.
    ; Bound readiness at ~512 ms independently of the host clock.
    ldx #8*MHZ
ready_timer:
    lda #$ff
    sta T2H
wait_ready:
    bit PB
    bvs ready
    lda IFR
    and #$20
    beq wait_ready
    dex
    bne ready_timer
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
store:
    sta DATA
    inc store+1
    bne :+
    inc store+2
:
    inc LEN
    bne :+
    inc LENHI
:
    lda EOI
    bne finish
    lda LENHI
    cmp #16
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
    cli
restore:
    lda #1
    jsr CLOSE
    pla
    beq done
    lda #$84
    sta IER
done:
    lda PB
    and #$c7
    sta PB
    rts

filename:
.if FILE_KIND = 1
    .byte "$"
.elseif FILE_KIND = 2
    .byte "WEDGE"
.else
    .error "FILE_KIND must be 1 (directory) or 2 (WEDGE)"
.endif
filename_end:
