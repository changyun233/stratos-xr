.intel_syntax noprefix
.text
.globl ascii_fold_sum
ascii_fold_sum:
    mov eax, r8d
    test rdx, rdx
    je done
loop:
    movzx r9d, byte ptr [rcx]
    cmp r9d, 0x41
    jb accumulate
    cmp r9d, 0x5a
    ja accumulate
    or r9d, 0x20
accumulate:
    add rax, r9
    add rcx, 1
    sub rdx, 1
    jne loop
done:
    ret
