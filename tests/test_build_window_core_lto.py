import shlex
from pathlib import Path
import tempfile
import unittest

from scripts import build_window_core_lto as build


class NativeLinkTest(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)
        self.compiler = self.root / "arm64ec-w64-mingw32-clang++"
        self.native = self.root / "lifetime"
        self.native.mkdir()
        extra = "Source/Windows/ARM64EC/Module.S.obj"
        self.a = [build.CORE_OBJECT_DIR + f"core-{i}.cpp.obj" for i in range(57)]
        self.native_args = [extra, build.NATIVE_LONG_JUMP, "FEXCore/Base.a"]
        for item in self.native_args:
            path = self.native / item
            path.parent.mkdir(parents=True, exist_ok=True)
            path.touch()
        self.link = [":", "&&", str(self.compiler), "-shared", "-Wl,--file-alignment=4096,/mllvm:-align-loops=1",
                     "-o", "Bin/libarm64ecfex.dll", "-Wl,--out-implib,Source/Windows/ARM64EC/libarm64ecfex.dll.a",
                     *self.a, *self.native_args, "&&", "dd", "of=Bin/libarm64ecfex.dll"]

    def test_only_merged_inputs_are_replaced_and_lifetime_outputs_are_never_reused(self):
        recipe, bitcode = build.native_link(shlex.join(self.link), self.native, self.compiler)
        self.assertEqual(bitcode, self.a)
        self.assertNotIn(build.NATIVE_LONG_JUMP, bitcode)
        out = self.root / "core-lto"
        args = build.output_link(recipe, bitcode, self.native, out)
        dll = out / "fexbuild/Bin/libarm64ecfex.dll"
        self.assertEqual(args[args.index("-o") + 1], str(dll))
        self.assertIn("-Wl,--out-implib," + str(dll.with_suffix(".dll.a")), args)
        self.assertIn("-Wl,--file-alignment=4096,/mllvm:-align-loops=1", args)
        self.assertIn("-Wl,--no-insert-timestamp", args)
        self.assertIn(str(out / "core.obj"), args)
        self.assertNotIn("dd", args)
        self.assertNotIn("Bin/libarm64ecfex.dll", args)
        self.assertEqual([path for path in args if path.startswith(str(self.native) + "/")],
                         [str(self.native / item) for item in self.native_args])

    def test_reject_unexpected_or_thinlto_link_recipe(self):
        for args in (self.link[:3] + ["-flto=thin"] + self.link[3:],
                     [x for x in self.link if x != build.NATIVE_LONG_JUMP],
                     [x for x in self.link if x != self.a[5]]):
            with self.subTest(args=args), self.assertRaises(ValueError):
                build.native_link(shlex.join(args), self.native, self.compiler)


if __name__ == "__main__":
    unittest.main()
