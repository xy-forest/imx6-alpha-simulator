.syntax unified
.cpu cortex-a7
.arm
.text
.global _start
.macro store base, offset, value
    ldr r0, =\value
    str r0, [\base, #\offset]
.endm
.macro codec register, value
    mov r0, #\register
    ldr r1, =\value
    adr lr, 99f
    b .Lcodec_write
99:
.endm
_start:
    ldr r11, =0x80002000
1:  ldr r0, [r11]
    cmp r0, #1
    bne 1b
    ldr r4, =0x020c4000
    ldr r5, =0x020c8000
    ldr r6, =0x021a4000
    ldr r7, =0x0202c000
    ldr r0, [r4, #0x1c]
    bic r0, r0, #(3 << 12)
    orr r0, r0, #(2 << 12)
    str r0, [r4, #0x1c]
    store r4, 0x2c, 0xc3
    ldr r0, [r5, #0x170]
    bic r0, r0, #(1 << 15)
    str r0, [r5, #0x170]
    store r5, 0x70, 0x2020
    store r5, 0x80, 768
    store r5, 0x90, 1000
    codec 0x0f, 0
    codec 0x07, 0x42
    codec 0x08, 0x1c7
    codec 0x19, 0xcc
    codec 0x1a, 0x1e0
    codec 0x2f, 0x0c
    codec 0x22, 0x150
    codec 0x25, 0x150
    codec 0x05, 0
    store r7, 0x04, 16
    store r7, 0x0c, 0x10000
    store r7, 0x10, 0x10f1a
    store r7, 0x14, 0x0f0f0f00
    store r7, 0x88, 0x40000000
    store r7, 0x8c, 0x10000
    store r7, 0x90, 0x10f1a
    store r7, 0x94, 0x0f0f0f00
    mov r8, #0x2000
    movw r9, #0xe000
    strh r8, [r7, #0x20]
    strh r9, [r7, #0x20]
    store r7, 0x00, 0x80000000
    store r7, 0x80, 0x80000100
    mov r10, #0
    mov r3, #24
2:  ldr r0, [r7, #0x00]
    tst r0, #0x10000
    beq 3f
    strh r8, [r7, #0x20]
    strh r9, [r7, #0x20]
    subs r3, r3, #1
    rsbeq r8, r8, #0x10000
    rsbeq r9, r9, #0x10000
    moveq r3, #24
3:  ldr r0, [r7, #0x80]
    tst r0, #0x10000
    beq 2b
    ldrh r1, [r7, #0xa0]
    ldr r0, [r7, #0x80]
    tst r0, #0x10000
    beq 2b
    ldrh r2, [r7, #0xa0]
    str r1, [r11, #4]
    str r2, [r11, #8]
    add r10, r10, #1
    str r10, [r11, #12]
    b 2b
.Lcodec_write:
    mov r2, #0xb0
    strb r2, [r6, #8]
    mov r2, #0x34
    strb r2, [r6, #16]
    ldrb r2, [r6, #12]
    tst r2, #1
    bne failure
    orr r2, r1, r0, lsl #9
    lsr r2, r2, #8
    strb r2, [r6, #16]
    strb r1, [r6, #16]
    mov r2, #0x80
    strb r2, [r6, #8]
    bx lr
failure:
    mov r0, #0xff
    str r0, [r11, #16]
    b failure
.ltorg
