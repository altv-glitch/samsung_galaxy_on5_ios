@ Probe loader entry (variant E). S-Boot jumps here (Linux boot protocol):
@ r0=0, r1=machine id, r2=DTB phys. NOTE: S-Boot hands over with MMU+caches ON (identity map), see docs/PHASE2.md.
@ Position independent until relocated to __link_base.
    .syntax unified
    .arm
    .section .text.entry, "ax"
    .global _start
_start:
    cpsid   if
    mov     r8, r0              @ boot r0
    mov     r9, r1              @ boot r1
    mov     r10, r2             @ boot r2 (DTB)
    adr     r4, _start          @ actual load address
    mov     r11, r4             @ remember it
    ldr     r5, =__link_base
    ldr     r6, =__image_size
    mov     r7, r5
1:  ldr     r0, [r4], #4
    str     r0, [r7], #4
    subs    r6, r6, #4
    bgt     1b
    ldr     r0, =__link_base        @ clean the copied code out of the D-cache (to PoU)
    ldr     r1, =__image_size
    add     r1, r0, r1
    bic     r0, r0, #31
5:  mcr     p15, 0, r0, c7, c11, 1   @ DCCMVAU
    add     r0, r0, #32
    cmp     r0, r1
    blo     5b
    dsb
    mov     r0, #0
    mcr     p15, 0, r0, c7, c5, 0   @ ICIALLU
    mcr     p15, 0, r0, c7, c5, 6   @ BPIALL
    dsb
    isb
    ldr     pc, =reloc_main

    .ltorg

reloc_main:
    ldr     sp, =__stack_top
    ldr     r0, =__bss_start
    ldr     r1, =__bss_end
    mov     r2, #0
2:  cmp     r0, r1
    strlt   r2, [r0], #4
    blt     2b
    mov     r0, r11             @ orig load base
    mov     r1, r8
    mov     r2, r9
    mov     r3, r10
    bl      loader_main
3:  b       3b

    .ltorg

    .balign 32
    .global vectors
vectors:
    b   exc_reset
    b   exc_undef
    b   exc_svc
    b   exc_pabt
    b   exc_dabt
    b   exc_hyp
    b   exc_irq
    b   exc_fiq
exc_reset: mov r0, #0
    b   exc_common
exc_undef: mov r0, #1
    b   exc_common
exc_svc:   mov r0, #2
    b   exc_common
exc_pabt:  mov r0, #3
    b   exc_common
exc_dabt:  mov r0, #4
    b   exc_common
exc_hyp:   mov r0, #5
    b   exc_common
exc_irq:
    sub     lr, lr, #4
    ldr     sp, =irq_stack_top
    push    {r0-r3, r12, lr}
    bl      irq_c
    ldm     sp!, {r0-r3, r12, pc}^
exc_fiq:   mov r0, #7
    b   exc_common
exc_common:
    mov     r1, lr
    ldr     sp, =__stack_top
    bl      exception_c
4:  b       4b
    .ltorg

    .text
    .balign 4
@ ---- helpers ----
    .global mmu_off
mmu_off:                            @ clean+invalidate all D-cache levels, then clear SCTLR.M and SCTLR.C
    push    {r4-r11, lr}
    dmb
    mrc     p15, 1, r0, c0, c0, 1   @ CLIDR
    ands    r3, r0, #0x7000000
    lsr     r3, r3, #23
    beq     5f
    mov     r10, #0
1:  add     r2, r10, r10, lsr #1
    lsr     r1, r0, r2
    and     r1, r1, #7
    cmp     r1, #2
    blt     4f
    mcr     p15, 2, r10, c0, c0, 0  @ CSSELR
    isb
    mrc     p15, 1, r1, c0, c0, 0   @ CCSIDR
    and     r2, r1, #7
    add     r2, r2, #4
    movw    r4, #0x3ff
    ands    r4, r4, r1, lsr #3
    clz     r5, r4
    movw    r7, #0x7fff
    ands    r7, r7, r1, lsr #13
2:  mov     r9, r4
3:  orr     r11, r10, r9, lsl r5
    orr     r11, r11, r7, lsl r2
    mcr     p15, 0, r11, c7, c14, 2 @ DCCISW
    subs    r9, r9, #1
    bge     3b
    subs    r7, r7, #1
    bge     2b
4:  add     r10, r10, #2
    cmp     r3, r10
    bgt     1b
5:  dsb
    mov     r10, #0
    mcr     p15, 2, r10, c0, c0, 0
    isb
    mrc     p15, 0, r0, c1, c0, 0
    bic     r0, r0, #5              @ M=0, C=0
    mcr     p15, 0, r0, c1, c0, 0
    isb
    mcr     p15, 0, r10, c8, c7, 0  @ TLBIALL
    mcr     p15, 0, r10, c7, c5, 6  @ BPIALL
    dsb
    isb
    pop     {r4-r11, pc}

    .global mmu_on
mmu_on:                             @ r0 = SCTLR value to write
    mov     r1, #0
    mcr     p15, 0, r1, c8, c7, 0   @ TLBIALL
    mcr     p15, 0, r1, c7, c5, 6   @ BPIALL
    mcr     p15, 0, r1, c7, c5, 0   @ ICIALLU
    dsb
    isb
    mcr     p15, 0, r0, c1, c0, 0
    isb
    bx      lr

    .section .bss
    .balign 8
irq_stack:
    .space  1024
    .global irq_stack_top
irq_stack_top:
