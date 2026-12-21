"""Check the synthetic MP4 container and AVC SPS. Never decode a picture."""
import struct
from pathlib import Path

data = Path("sample.mp4").read_bytes()

def child(block, name):
    p = 0
    while p + 8 <= len(block):
        size, kind = struct.unpack_from(">I4s", block, p)
        assert size >= 8 and p + size <= len(block)
        if kind == name:
            return block[p+8:p+size]
        p += size
    raise ValueError(f"missing {name!r}")

stbl = data
for box in (b"moov", b"trak", b"mdia", b"minf", b"stbl"):
    stbl = child(stbl, box)
sample = child(child(stbl,b"stsd")[8:],b"avc1")
assert struct.unpack_from(">HH", sample,24) == (3840,2160)
assert struct.unpack_from(">I",child(stbl,b"stsz"),8)[0] == 180
colr = child(sample[78:],b"colr")
assert colr[:4] == b"nclx" and struct.unpack_from(">HHH", colr,4) == (1,1,1) and colr[10] == 0, colr
cfg = child(sample[78:],b"avcC")
assert cfg[5] & 31
n = int.from_bytes(cfg[6:8],"big")
sps = cfg[8:8+n]
assert sps[0]&31 == 7
bits = "".join(f"{octet:08b}" for octet in sps[1:].replace(b"\0\0\3",b"\0\0"))
cursor = 0
def take(n):
    global cursor
    result = int(bits[cursor:cursor+n],2)
    cursor += n
    return result
def ue():
    zeros = 0
    while not take(1):
        zeros += 1
    return (1 << zeros) - 1 + (take(zeros) if zeros else 0)

profile = take(8)
take(16)
ue()
if profile >= 100:
    assert ue() == 1
    assert ue() == 0 and ue() == 0
    take(1)
    assert take(1) == 0
ue()
order = ue()
if order == 0:
    ue()
else:
    assert order == 2
ue()
take(1)
width, height = 16*(1+ue()), 16*(1+ue())
assert take(1) == 1
take(1)
if take(1):
    width -= 2*(ue()+ue())
    height -= 2*(ue()+ue())
assert (width,height) == (3840,2160)
assert take(1) == 1  # VUI
if take(1) and take(8) == 255:
    take(32)
if take(1):
    take(1)
assert take(1) == 1
take(3)
assert take(1) == 0 and take(1) == 1
assert (take(8),take(8),take(8)) == (1,1,1)
if take(1):
    ue(); ue()
assert take(1)
units, scale = take(32), take(32)
assert scale == 60*units
print("MP4 and AVC SPS: 3840x2160p30, BT.709 primaries/transfer/matrix, limited range, 180 samples")
