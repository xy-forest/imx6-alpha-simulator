.syntax unified
.arm
.text
.global _start
_start:
    ldr r0, =0x020c406c
    ldr r1, [r0]
    orr r1, r1, #0x0c000000
    str r1, [r0]

    ldr r0, =0x020e0068
    mov r1, #5
    str r1, [r0]

    ldr r0, =0x0209c000
    ldr r1, [r0]
    bic r1, r1, #8
    str r1, [r0]
    ldr r1, [r0, #4]
    orr r1, r1, #8
    str r1, [r0, #4]
1:  b 1b
