# Phase 1: Galaxy On5 Pro (SM-G550FY, Exynos 3475) hardware map

Sources: live `/proc/iomem`, `/proc/device-tree`, Samsung kernel source (kernel-o5lteswa, Linux 3.10.9).

| Block | Value | Note |
|---|---|---|
| CPU | 4x Cortex-A7 r0p3, ARMv7, VFPv4, NEON, idiv | 32-bit only |
| RAM | 0x20000000 - 0x7f4fffff (~1.49 GiB, contiguous) | DT has 4 banks of 384MiB/373MiB |
| Kernel load (live) | 0x20008000, DTB 0x21f00000, initrd 0x22000000 | boot.img header says 0x10008000/0x11000000, S-Boot ignores them |
| Interrupt ctrl | GICv2 (arm,cortex-a15-gic): dist 0x10C01000, cpu 0x10C02000, hyp 0x10C04000/0x10C06000 | |
| Timer | Samsung MCT @ 0x100B0000 (exynos4210-mct) | ARM generic timer counter only runs once MCT is started (see PHASE2) |
| SMP | secondary cores via secure firmware SMC (SMC_CMD_CPU1BOOT) | boot single core first |
| eMMC | Synopsys DW-MSHC (exynos3475-dw-mshc) @ 0x13540000, SPI 245, 8-bit, FIFO 64 | HS200/DDR200 capable; start low speed |
| UART | uart0 0x13800000, uart1 0x13810000, uart2 0x13820000 (ttySAC2 = debug tty) | needs jig for access |
| Display | DECON 0x14830000, DSIM 0x14800000 (4 lanes), panel ili9881c / s6d7aa0x62 | 720x1280 32bpp |
| Bootloader fb | 0x57c18000, stride 720 px, 0x00RRGGBB | text console without any display driver |
| Touch | Melfas MMS438 over I2C | needs firmware blob + driver |
| PMIC | S2MPU04, charger SM5703 | |
| GPU | Mali | no iOS driver -> CPU rendering |
| Samsung debug RAM | ess_setup=0x26000000, tima_log 0x27402000, avc_log 0x27604000 | avoid clobbering |

## Risks found
1. XNU arm32 uses the ARM generic timer (CP15) - resolved in Phase 2, works once the MCT is started.
2. TrustZone secure monitor: SMP + power via Samsung-specific SMC. Single core first.
3. Cortex-A7 vs Apple armv7s/armv7k userland: should be OK (VFPv4+idiv present) but untested.
4. No UART access without a jig -> framebuffer console + RAM log.
