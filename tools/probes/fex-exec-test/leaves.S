/* Only static executable leaves. No runtime code writes. */
.section .leaves,"xr"
.p2align 12
.globl leaf_a, leaf_b, leaf_c, cross_leaf, inside_cross, write_leaf, after_write
leaf_a:
    nop
    leal 3(%rcx), %eax
    retq
.p2align 5
leaf_b:
    nop
    leal 7(%rcx), %eax
    retq
.p2align 12
leaf_c:
    nop
    leal 11(%rcx), %eax
    retq
.p2align 12
.space 4093, 0x90
cross_leaf:
    /* This LEA straddles a 4KiB boundary. Its successor is inside the block. */
    leal 257(%rcx), %eax
inside_cross:
    nop
    addl $13, %eax
    retq
.p2align 12
write_leaf:
    movl %ecx, test_cell(%rip)
after_write:
    leal 19(%rcx), %eax
    retq
