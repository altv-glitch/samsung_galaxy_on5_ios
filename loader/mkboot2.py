#!/usr/bin/env python3
"""mkboot2.py OUT LOADER_BIN TEMPLATE  -> boot.img = template with kernel := loader(0x10000 padded) + original zImage.
Template should be the boot image that is currently live (so ramdisk/Magisk stay identical). Footer is kept as the 16-byte
SEANDROIDENFORCE marker only (the 13 MiB partition dump has trailing zeros that must not be copied).
NOTE: needs YOUR OWN dump of the phone's BOOT partition (Samsung proprietary, never commit it)."""
import struct, hashlib, sys
OUT, LOADER, TPL = sys.argv[1], sys.argv[2], sys.argv[3]
MACHO = sys.argv[4] if len(sys.argv) > 4 else None   # optional: replace the chained zImage by a Mach-O kernel
PART_SIZE = 13631488
d = open(TPL, 'rb').read()
hdr = bytearray(d[:2048])
magic, ksize, kaddr, rsize, raddr, ssize, saddr, tags, page, dtsize, osver = struct.unpack('<8s10I', hdr[:48])
assert magic == b'ANDROID!' and page == 2048
up = lambda n: (n + page - 1) // page * page
k_off = page; r_off = k_off + up(ksize); s_off = r_off + up(rsize); dt_off = s_off + up(ssize); end = dt_off + up(dtsize)
kernel = d[k_off:k_off+ksize]; ramdisk = d[r_off:r_off+rsize]; second = d[s_off:s_off+ssize]; dt = d[dt_off:dt_off+dtsize]
assert kernel[0x24:0x28] == bytes.fromhex('18286f01'), 'template kernel is not a zImage'
footer = d[end:end+16]
assert footer == b'SEANDROIDENFORCE', 'footer marker missing: %r' % footer
def idhash(k, r, s, t):
    h = hashlib.sha1()
    for blob in (k, r, s):
        h.update(blob); h.update(struct.pack('<I', len(blob)))
    if dtsize: h.update(t); h.update(struct.pack('<I', len(t)))
    return h.digest().ljust(32, b'\0')
assert idhash(kernel, ramdisk, second, dt) == bytes(hdr[0x240:0x260]), 'header id formula does NOT match template'
print('header id formula verified against template')
loader = open(LOADER, 'rb').read()
assert len(loader) <= 0x10000, 'loader too big'
newk = loader.ljust(0x10000, b'\0') + (open(MACHO, 'rb').read() if MACHO else kernel)
struct.pack_into('<I', hdr, 8, len(newk))
hdr[0x240:0x260] = idhash(newk, ramdisk, second, dt)
pad = lambda b: b + b'\0' * (up(len(b)) - len(b))
out = bytes(hdr) + pad(newk) + pad(ramdisk) + pad(second) + pad(dt) + footer
assert len(out) <= PART_SIZE, 'image bigger than BOOT partition'
open(OUT, 'wb').write(out)
print('wrote', OUT, len(out), 'bytes (partition %d); kernel section %#x' % (PART_SIZE, len(newk)))
