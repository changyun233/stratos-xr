import unittest

from scripts import aot_pe_leaf as leaf


class LiftTest(unittest.TestCase):
    def test_register_data_and_zero_branch(self):
        program = {
            0: (3, "mov", "rax, r8"),
            3: (6, "test", "rdx, rdx"),
            6: (8, "je", "0xa"),
            8: (10, "xor", "rax, rdx"),
            10: (11, "ret", ""),
        }
        generated = leaf.lift(0, program)
        self.assertIn("if (zero) goto xa;", generated)
        self.assertIn("zero = (rdx & rdx) == 0;", generated)
        self.assertIn("return rax;", generated)

    def test_reject_branch_into_instruction(self):
        program = {0: (3, "test", "rdx, rdx"), 3: (5, "jne", "0x1"), 5: (6, "ret", "")}
        with self.assertRaisesRegex(ValueError, "instruction boundaries"):
            leaf.lift(0, program)

    def test_reject_undefined_flags_after_imul(self):
        program = {
            0: (3, "test", "rdx, rdx"),
            3: (10, "imul", "rax, r8, 3"),
            10: (12, "jne", "0x3"),
            12: (13, "ret", ""),
        }
        with self.assertRaisesRegex(ValueError, "undefined guest state"):
            leaf.lift(0, program)

    def test_byte_load_and_32_bit_register_write_define_full_register(self):
        program = {
            0: (3, "mov", "eax, r8d"),
            3: (7, "movzx", "r9d, byte ptr [rcx]"),
            7: (11, "cmp", "r9d, 0x41"),
            11: (13, "jb", "0x10"),
            13: (16, "or", "r9d, 0x20"),
            16: (19, "add", "rax, r9"),
            19: (20, "ret", ""),
        }
        generated = leaf.lift(0, program)
        self.assertIn("rax = (uint32_t)r8;", generated)
        self.assertIn("r9 = *(const unsigned char *)(uintptr_t)rcx;", generated)
        self.assertIn("carry = (uint32_t)r9 < (uint32_t)(0x41);", generated)
        self.assertIn("if (carry) goto x10;", generated)

    def test_reject_carry_consumer_after_unmodeled_flag_producer(self):
        program = {
            0: (4, "cmp", "edx, 0x41"),
            4: (11, "imul", "rax, r8, 3"),
            11: (13, "ja", "0x4"),
            13: (14, "ret", ""),
        }
        with self.assertRaisesRegex(ValueError, "undefined guest state"):
            leaf.lift(0, program)

    def test_reject_partial_register_write_and_other_load_widths(self):
        for op, args in (
            ("mov", "al, byte ptr [rcx]"),
            ("movzx", "r9d, word ptr [rcx]"),
            ("cmp", "r9b, 0x41"),
            ("movsx", "r9d, byte ptr [rcx]"),
            ("mov", "eax, r8"),
        ):
            with self.subTest(op=op, args=args):
                with self.assertRaisesRegex(ValueError, "Unsupported instruction"):
                    leaf.translate(op, args)

    def test_reject_unmodeled_addressing_and_opcode(self):
        with self.assertRaisesRegex(ValueError, "Unsupported instruction"):
            leaf.translate("mov", "rax, qword ptr [rcx + 4]")
        with self.assertRaisesRegex(ValueError, "Unsupported instruction"):
            leaf.translate("call", "0x10")


if __name__ == "__main__":
    unittest.main()
