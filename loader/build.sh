#!/bin/sh
# Builds the probe loader (loader.bin). With TPL=<your own BOOT dump> it also builds a flashable boot_probe.img.
set -e
cd "$(dirname "$0")"
python3 mkfont.py >/dev/null
CF="-mcpu=cortex-a7 -marm -mfloat-abi=soft -mno-unaligned-access -ffreestanding -fno-builtin -fno-stack-protector -O1 -Wall -Wextra"
mkdir -p out
arm-none-eabi-gcc $CF -c start.S -o out/start.o
arm-none-eabi-gcc $CF -DPROBE_CNTPCT -c main.c -o out/main.o
arm-none-eabi-gcc -nostdlib -mcpu=cortex-a7 -T link.ld out/start.o out/main.o -o out/loader.elf -lgcc
arm-none-eabi-objcopy -O binary out/loader.elf out/loader.bin
arm-none-eabi-size out/loader.elf | tail -1
# XNU-boot variant: same loader, but boots a Mach-O (kernel slot = loader + mach_kernel) instead of chaining Android
arm-none-eabi-gcc $CF -DPROBE_CNTPCT -DBOOT_XNU -c main.c -o out/main_xnu.o
arm-none-eabi-gcc -nostdlib -mcpu=cortex-a7 -T link.ld out/start.o out/main_xnu.o -o out/loader_xnu.elf -lgcc
arm-none-eabi-objcopy -O binary out/loader_xnu.elf out/loader_xnu.bin
if arm-none-eabi-objdump -d out/loader_xnu.elf | grep -q '__aeabi'; then echo "ERROR: __aeabi helper linked (xnu variant)"; exit 1; fi
# no division helpers must be linked (MMU may be off, no libgcc runtime)
if arm-none-eabi-objdump -d out/loader.elf | grep -q '__aeabi'; then echo "ERROR: __aeabi helper linked"; exit 1; fi
# host test: runs the same logic against fake registers
gcc -O1 -Wall -DHOSTTEST -DPROBE_CNTPCT -o out/hosttest main.c hstub.c 2>&1 | grep -v unused || true
./out/hosttest > out/hosttest.txt && tail -3 out/hosttest.txt
if [ -n "$TPL" ]; then python3 mkboot2.py out/boot_probe.img out/loader.bin "$TPL"; fi
if [ -n "$TPL" ] && [ -n "$MACHO" ]; then python3 mkboot2.py out/boot_xnu.img out/loader_xnu.bin "$TPL" "$MACHO"; fi
