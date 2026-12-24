#!/usr/bin/env python3
"""Lift the integer leaf in a self-authored, single-text-section x86-64 PE."""
import argparse
from pathlib import Path
import re
import struct
import subprocess


REG = r"(rax|rcx|rdx|r8|r9)"
REG32_ALIASES = {"eax": "rax", "ecx": "rcx", "edx": "rdx", "r8d": "r8", "r9d": "r9"}
REG32 = "(" + "|".join(REG32_ALIASES) + ")"
CONDITIONS = {
    "je": ("zero", {"zero"}),
    "jne": ("!zero", {"zero"}),
    "jb": ("carry", {"carry"}),
    "ja": ("!carry && !zero", {"carry", "zero"}),
}
IMM = r"(-?(?:0x[\da-f]+|\d+))"
LINE = re.compile(r"^\s*([\da-f]+):\s*((?:[\da-f]{2} )+)\s*(\w+)(?:\s+([^<\n]*))?")


def text_section(data):
    pe, = struct.unpack_from("<I", data, 60)
    if data[:2] != b"MZ" or data[pe:pe + 4] != b"PE\0\0":
        raise ValueError("Expected PE")
    machine, sections, _, _, _, optional_size, _ = struct.unpack_from("<HHIIIHH", data, pe + 4)
    opt = pe + 24
    magic, = struct.unpack_from("<H", data, opt)
    entry, = struct.unpack_from("<I", data, opt + 16)
    image, = struct.unpack_from("<Q", data, opt + 24)
    if machine != 0x8664 or magic != 0x20B or sections != 1 or optional_size < 112:
        raise ValueError("Expected a PE32+ x86-64 with one section")
    sec = opt + optional_size
    name, size, rva, raw_size, offset = struct.unpack_from("<8sIIII", data, sec)
    flags, = struct.unpack_from("<I", data, sec + 36)
    if name.rstrip(b"\0") != b".text" or not flags & 0x20000000 or entry != rva:
        raise ValueError("Expected an executable .text section beginning at the entry point")
    if not 0 < size <= raw_size or offset + raw_size > len(data):
        raise ValueError("Invalid .text data extent")
    return image + rva, data[offset:offset + size]


def disassemble(path, address, code, objdump):
    result = subprocess.run([objdump, "-d", "--x86-asm-syntax=intel", str(path)],
                            check=True, capture_output=True, text=True)
    instructions = {}
    position = 0
    for line in result.stdout.splitlines():
        parsed = LINE.match(line)
        if parsed is None:
            continue
        pc, raw, op, args = parsed.groups()
        pc, raw = int(pc, 16), bytes.fromhex(raw)
        if pc != address + position or code[position:position + len(raw)] != raw:
            raise ValueError("Disassembly must cover the PE entry section in order")
        position += len(raw)
        instructions[pc] = pc + len(raw), op, (args or "").strip()
    if position != len(code):
        raise ValueError("Disassembly did not cover the complete code section")
    return instructions


def translate(op, args):
    """Return C statement, read registers, written registers, branch target."""
    if op == "ret" and not args:
        return "return rax;", {"rax"}, set(), None
    if op in CONDITIONS and re.fullmatch(r"0x[\da-f]+", args):
        target = int(args, 16)
        condition, flags = CONDITIONS[op]
        return f"if ({condition}) goto x{target:x};", flags, set(), target
    match = re.fullmatch(fr"{REG}, {REG}", args)
    if match and op in {"mov", "xor", "test", "add"}:
        dst, src = match.groups()
        if op == "mov":
            return f"{dst} = {src};", {src}, {dst}, None
        if op == "xor":
            return f"{dst} ^= {src}; zero = {dst} == 0; carry = 0;", {dst, src}, {dst, "zero", "carry"}, None
        if op == "add":
            return (f"carry = UINT64_MAX - {dst} < {src}; {dst} += {src}; zero = {dst} == 0;",
                    {dst, src}, {dst, "zero", "carry"}, None)
        return f"zero = ({dst} & {src}) == 0; carry = 0;", {dst, src}, {"zero", "carry"}, None
    match = re.fullmatch(fr"{REG32}, {REG32}", args)
    if op == "mov" and match:
        dst, src = (REG32_ALIASES[reg] for reg in match.groups())
        return f"{dst} = (uint32_t){src};", {src}, {dst}, None
    match = re.fullmatch(fr"{REG32}, byte ptr \[{REG}\]", args)
    if op == "movzx" and match:
        dst32, src = match.groups()
        dst = REG32_ALIASES[dst32]
        return f"{dst} = *(const unsigned char *)(uintptr_t){src};", {src}, {dst}, None
    match = re.fullmatch(fr"{REG32}, {IMM}", args)
    if op in {"cmp", "or"} and match:
        dst32, immediate = match.groups()
        dst = REG32_ALIASES[dst32]
        operand = f"(uint32_t)({immediate})"
        if op == "cmp":
            return (f"zero = (uint32_t){dst} == {operand}; carry = (uint32_t){dst} < {operand};",
                    {dst}, {"zero", "carry"}, None)
        return (f"{dst} = (uint32_t){dst} | {operand}; zero = {dst} == 0; carry = 0;",
                {dst}, {dst, "zero", "carry"}, None)
    match = re.fullmatch(fr"{REG}, qword ptr \[{REG}\]", args)
    if op == "mov" and match:
        dst, src = match.groups()
        return f"memcpy(&{dst}, (const void *)(uintptr_t){src}, 8);", {src}, {dst}, None
    match = re.fullmatch(fr"{REG}, {REG}, {IMM}", args)
    if op == "imul" and match:
        dst, src, immediate = match.groups()
        return f"{dst} = {src} * (uint64_t)({immediate});", {src}, {dst}, None
    match = re.fullmatch(fr"{REG}, {IMM}", args)
    if op in {"add", "sub"} and match:
        dst, immediate = match.groups()
        operand = f"(uint64_t)({immediate})"
        if op == "add":
            update = f"carry = UINT64_MAX - {dst} < {operand}; {dst} += {operand};"
        else:
            update = f"carry = {dst} < {operand}; {dst} -= {operand};"
        return f"{update} zero = {dst} == 0;", {dst}, {dst, "zero", "carry"}, None
    raise ValueError(f"Unsupported instruction: {op} {args}")


def lift(entry, instructions):
    translated = {pc: translate(op, args) for pc, (_, op, args) in instructions.items()}
    targets = {target for _, _, _, target in translated.values() if target is not None}
    seen = set()
    pending = [(entry, frozenset({"rcx", "rdx", "r8"}))]
    while pending:
        pc, initialized = pending.pop()
        if (pc, initialized) in seen:
            continue
        seen.add((pc, initialized))
        if pc not in translated:
            raise ValueError("Control flow leaves the decoded instruction boundaries")
        _, reads, writes, target = translated[pc]
        if reads - initialized:
            raise ValueError("Instruction reads undefined guest state")
        next_pc, op, _ = instructions[pc]
        # IMUL leaves ZF undefined. This subset does not model its signed-overflow CF.
        defined = (initialized | writes) - ({"zero", "carry"} if op == "imul" else set())
        if op != "ret":
            pending.append((next_pc, frozenset(defined)))
        if target is not None:
            pending.append((target, frozenset(defined)))
    if targets - instructions.keys() or {pc for pc, _ in seen} != instructions.keys():
        raise ValueError("Invalid branch target or unreachable instruction")
    lines = ["#include <stdint.h>", "#include <string.h>",
             "uint64_t lifted_leaf(const void *data, uint64_t rdx, uint64_t r8) {",
             "    uint64_t rcx = (uintptr_t)data, rax, r9;",
             "    int zero __attribute__((unused)), carry __attribute__((unused));"]
    for pc, (statement, _, _, _) in translated.items():
        if pc in targets:
            lines.append(f"x{pc:x}:")
        lines.append(f"    {statement}")
    return "\n".join(lines + ["}", ""])


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("pe", type=Path)
    parser.add_argument("generated_c", type=Path)
    parser.add_argument("guest_bin", type=Path)
    parser.add_argument("--objdump", default="llvm-objdump")
    args = parser.parse_args()
    try:
        entry, code = text_section(args.pe.read_bytes())
        generated = lift(entry, disassemble(args.pe, entry, code, args.objdump))
    except (ValueError, struct.error, OSError, subprocess.CalledProcessError) as error:
        parser.error(str(error))
    args.generated_c.write_text(generated)
    args.guest_bin.write_bytes(code)


if __name__ == "__main__":
    main()
