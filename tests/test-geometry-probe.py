import csv
from io import StringIO
import os
from pathlib import Path
import subprocess
import tempfile
import unittest


ROOT = Path(__file__).resolve().parents[1]
GRID = 48
TRIANGLES = 48


def coordinates():
    state = 0x412fb813
    for _ in range(TRIANGLES * 6):
        state = (1664525 * state + 1013904223) % (2**32)
        yield (state // 65536) % (2 * GRID + 16) - 8


def triangle_side(a, b, point):
    return (b[0] - a[0]) * (point[1] - a[1]) - (b[1] - a[1]) * (point[0] - a[0])


def reference_coverage():
    """Brute-force point inclusion using direct cross products at each pixel."""
    source = coordinates()
    covered = total = 0
    for triangle in range(TRIANGLES):
        a, b, c = [(next(source), next(source)) for _ in range(3)]
        area = triangle_side(a, b, c)
        if not area:
            continue
        for y in range(GRID):
            for x in range(GRID):
                center = (2 * x + 1, 2 * y + 1)
                signed = [triangle_side(start, end, center) for start, end in ((a, b), (b, c), (c, a))]
                if all(value * area >= 0 for value in signed):
                    covered += 1
                    total += (x + 1) * (y + 1) + 3 * (triangle + 1)
    return covered, total


class GeometryProbeTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        temporary = tempfile.TemporaryDirectory()
        cls.addClassCleanup(temporary.cleanup)
        cls.output = Path(temporary.name)
        cls.env = os.environ | {"GEOMETRY_PROBE_OUT": str(cls.output)}
        cls.build("--host-only")
        cls.expected = reference_coverage()

    @classmethod
    def build(cls, *options):
        subprocess.run([ROOT / "scripts/build-geometry-probe.sh", *options], cwd=ROOT, env=cls.env,
                       check=True, timeout=30)

    def run_native(self, *options):
        csv_text = subprocess.check_output([self.output / "geometry-native", *options], text=True, timeout=10)
        return list(csv.DictReader(StringIO(csv_text)))

    def test_first_call_and_fixed_hot_batches_match_independent_reference(self):
        rows = self.run_native("--batches", "3", "--passes", "4")
        self.assertEqual(len(rows), 4)
        self.assertEqual(rows[0]["phase"], "first-call")
        self.assertEqual(int(rows[0]["passes"]), 1)
        self.assertEqual(self.expected, (12927, 8092872))
        for index, row in enumerate(rows):
            passes = 4 if index else 1
            self.assertEqual(int(row["batch"]), index)
            self.assertEqual(int(row["passes"]), passes)
            self.assertGreater(int(row["ticks"]), 0)
            self.assertEqual(int(row["ticks_per_second"]), 1_000_000_000)
            self.assertEqual(int(row["covered"]), passes * self.expected[0])
            self.assertEqual(int(row["position_sum"]), passes * self.expected[1])
            if index:
                self.assertEqual(row["phase"], "hot")

    def test_default_and_maximum_runs_have_fixed_bounds(self):
        for options, hot_batches, passes in (([], 5, 8), (["--batches", "8", "--passes", "16"], 8, 16)):
            with self.subTest(options=options):
                rows = self.run_native(*options)
                self.assertEqual(len(rows), hot_batches + 1)
                self.assertEqual(int(rows[-1]["passes"]), passes)
                self.assertEqual(int(rows[-1]["covered"]), passes * self.expected[0])
                self.assertEqual(int(rows[-1]["position_sum"]), passes * self.expected[1])

    def test_invalid_options_exit_before_measurement(self):
        for options in (["--batches", "9"], ["--passes", "0"], ["--passes", "+1"], ["--batches"], ["--other", "1"]):
            with self.subTest(options=options):
                result = subprocess.run([self.output / "geometry-native", *options], capture_output=True, timeout=10)
                self.assertEqual(result.returncode, 2)
                self.assertEqual(result.stdout, b"")

    def test_windows_targets_and_reproducibility(self):
        binaries = Path(os.environ.get("LLVM_MINGW", ROOT / "build/fibers/toolchain")) / "bin"
        if not all((binaries / name).is_file() for name in ("x86_64-w64-mingw32-clang", "arm64ec-w64-mingw32-clang",
                                                            "llvm-readobj")):
            self.skipTest("LLVM-MinGW cross compilers and llvm-readobj are unavailable")
        self.build()
        x64 = self.output / "geometry-x86_64.exe"
        ec = self.output / "geometry-arm64ec.exe"
        for target, machine in ((x64, "IMAGE_FILE_MACHINE_AMD64"), (ec, "IMAGE_FILE_MACHINE_ARM64EC")):
            header = subprocess.check_output([binaries / "llvm-readobj", "--file-headers", "--coff-load-config", target],
                                             text=True, timeout=10)
            self.assertIn(f"Machine: {machine}", header)
            if target == ec:
                self.assertIn("CHPEMetadata [", header)
        original = [target.read_bytes() for target in (x64, ec)]
        self.build()
        self.assertEqual([target.read_bytes() for target in (x64, ec)], original)


if __name__ == "__main__":
    unittest.main()
