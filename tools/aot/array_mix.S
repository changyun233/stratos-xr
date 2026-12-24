.intel_syntax noprefix
.text
.globl array_mix
array_mix:
    mov rax, r8
    test rdx, rdx
    je done
loop:
    mov r9, [rcx]
    imul r9, r9, 16777619
    xor rax, r9
    add rcx, 8
    sub rdx, 1
    jne loop
done:
    ret
