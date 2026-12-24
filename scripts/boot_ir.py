"""Export oryon-ir's bounded operation map after exit and resolve PMU leaves."""
import hashlib
import json
import re
import struct

if __package__:
    from . import window_fex as fex
else:
    import window_fex as fex

SIZE = 128 << 20


def op_names():
    # Derive IDs only from the build used to produce the pinned PE.
    fex.lifetime_binary("oryon-ir")
    root = fex.ROOT / "build" / fex.ORYON_IR_BUILD / "fexbuild"
    source, = root.rglob("IRDefines.inc")
    enum = source.read_text().split("enum IROps : uint16_t {", 1)[1].split("}", 1)[0]
    names = re.findall(r"^\s*OP_(\w+),", enum, re.M)
    if len(names) < 255 or names[0] != "DUMMY" or "=" in enum:
        raise ValueError("Unexpected FEX operation enum")
    return ["unclassified", *names[1:255], "other_ir"]


def ranges(data, pid, count):
    if (len(data) != SIZE or struct.unpack_from("<4sIII", data) != (b"FXIR", pid, 1, 0)
            or not 0 < count <= 382):
        raise ValueError("Wrong IR sidecar size, version, PID or buffer count")
    spans = list(struct.iter_unpack("<II", data[16:16 + 8 * count]))
    end = 4096
    for start, length in sorted(spans):
        if start == length == 0:
            continue
        if start < end or not length or start + length > SIZE:
            raise ValueError("Overlapping or invalid IR buffer")
        end = start + length
    return spans


def export(path, pid, counters):
    # Wine must be idle. Preserve the device copy until the host copy is verified.
    check = f"""
f={fex.IR_FILE}
test -f "$f" && test ! -L "$f" && test "$(stat -c %s "$f")" = {SIZE} || exit 1
test "$(stat -c %u "$f")" = "$(id -u)"
test "$(sha256sum {fex.PROFILE_FILE} | cut -c1-64)" = {fex.sha(counters)}
"""
    data = fex.private(check + 'cat "$f"')
    ranges(data, pid, struct.unpack_from("<Q", counters, 1032)[0])
    digest = hashlib.sha256(data).hexdigest()
    path.mkdir(mode=0o700)
    (path / "ir.bin").write_bytes(data)
    (path / "final.bin").write_bytes(counters)
    (path / "checks.json").write_text(json.dumps([digest, fex.sha(counters)]))
    if fex.sha((path / "ir.bin").read_bytes()) != digest:
        raise ValueError("IR export failed")
    # Keep a backup like the ordinary counter archive.
    fex.private(check + f"""
test -d {fex.SAVE} && test ! -L {fex.SAVE} || exit 1
test "$(sha256sum "$f" | cut -c1-64)" = {digest}
dst=$(mktemp -d {fex.SAVE}/ir.XXXXXX)
mv -n "$f" "$dst/ir.bin"
test "$(sha256sum "$dst/ir.bin" | cut -c1-64)" = {digest}
""")


class Operations:
    def __init__(self, path):
        self.data = (path / "ir.bin").read_bytes()
        self.final = (path / "final.bin").read_bytes()
        if json.loads((path / "checks.json").read_text()) != [fex.sha(self.data), fex.sha(self.final)]:
            raise ValueError("IR or counter digest mismatch")
        self.names = op_names()
        self.spans = ranges(self.data, struct.unpack_from("<I", self.final, 24)[0],
                            struct.unpack_from("<Q", self.final, 1032)[0])

    def lookup(self, generation, size, offset):
        start, length = self.spans[generation]
        if not length:
            return "untracked"
        if length * 4 != size or not 0 <= offset < size or offset % 4:
            raise ValueError("Inconsistent IR mapping or PC")
        return self.names[self.data[start + offset // 4]]
