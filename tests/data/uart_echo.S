.globl _start
.globl input_val
.text
_start:
    la t0, input_val
    lw a0, 0(t0)
    addi t1, a0, 48
    li t2, 0xffffc00c
    sw t1, 0(t2)
    ebreak
.data
input_val: .word 0
