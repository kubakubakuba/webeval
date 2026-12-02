.option norelax
.globl    array_size
.globl    array_start
.text
.globl _start
_start:
	la   a0, array_start
	la   a1, array_size
	lw   a1, 0(a1)
	addi t0, a1, -1        // outer counter
outer:
	blez t0, end_loop
	mv   t1, a0
	mv   t2, t0
inner:
	lw   t3, 0(t1)
	lw   t4, 4(t1)
	ble  t3, t4, noswap
	sw   t4, 0(t1)
	sw   t3, 4(t1)
noswap:
	addi t1, t1, 4
	addi t2, t2, -1
	bnez t2, inner
	addi t0, t0, -1
	j outer
end_loop:
	fence
	ebreak
	j end_loop
.data
array_size:
.word	15
array_start:
.word	5, 3, 4, 1, 15, 8, 9, 2, 10, 6, 11, 1, 6, 9, 12
