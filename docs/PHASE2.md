# Phase 2 results (SM-G550FY, Exynos 3475, Cortex-A7 r0p3), measured on hardware

Probes A..E run in place of the Android kernel (S-Boot hands over at 0x20008000), print on the framebuffer at 0x57c18000
and then chain to the stock zImage at +0x10000 (see `loader/`). The device was restored/booted back to Android after every probe.

## Entry state (S-Boot hand-off)
- SVC mode, r0=0, r1=0x1f45, r2=0x21f00000 (valid FDT)
- SCTLR=0x00c5187f: MMU on, D-cache on, I-cache on, A=1, V=0
- ACTLR=0x6040 (SMP=1); ID_PFR1=0x00011011 (Sec=1, Virt=1, GenTimer=1)
- TTBR0=0x240fc000, TTBCR=0, DACR=0xffff, identity 1 MB sections
  - RAM 0x20000000 strongly-ordered, 0x30000000 and 0x57c00000 normal write-through
  - SoC regs 0x10000000, 0x10c00000, 0x13500000, 0x13800000, 0x14800000 strongly-ordered
- CNTFRQ = 0 (not programmed by S-Boot)

## Timers (Probe D, T1)
- MCT (0x100B0000) is STOPPED at entry (G_TCON=0). Setting G_TCON bit 8 starts it (~24 MHz).
- Generic-timer physical counter (CNTPCT) is STUCK at 0 until the MCT global counter is started. After that it counts (dPCT ~ dMCT).
  => the loader must start the MCT before handing over to XNU.

## GICv2 (Probe D physical timer PPI 30, Probe E virtual timer PPI 27)
- Dist 0x10C01000, CPU if 0x10C02000. At entry: GICD_CTLR=0, GICC_CTLR=1, PMR=0xf0, ISENABLER0=0xfeff, IGROUPR0 reads 0
- Enabling GICD_CTLR bit0 + the PPI (prio 0xa0) works for BOTH PPI 30 (CNTP) and PPI 27 (CNTV, what XNU's `ml_set_decrementer` uses):
  ISTATUS fires, the IRQ is delivered as a normal IRQ (not FIQ), IAR=30/27, handler runs, EOI OK.
- CNTKCTL = 0 at entry (XNU sets it itself).

## MMU hand-off (Probe D, T4)
- Clean+invalidate D-cache by set/way (DCCISW), SCTLR M=0 C=0 -> SCTLR=0x00c5187a, then back on -> 0x00c5187f. No hang. Safe to hand off to XNU with MMU off.

## Still unknown
- Whether we run Secure or Non-secure (IGROUPR0 RAZ in NS view makes it ambiguous). SMC for CPU1..3 boot (Samsung SMC_CMD_CPU1BOOT) untested. Plan: single core first.
- Is the eMMC (DW-MSHC 0x13540000) usable from the loader after S-Boot? Not yet probed.

Probe D image md5 69cf34de8579cf13f2ad88386b24634d, Probe E md5 f427fd4080c2d5dcf5b183c698599367
