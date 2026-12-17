# Phase 3: building XNU (xnu-4570.71.2, 32-bit ARM) on Linux

Goal of this phase: get the open-source XNU `osfmk/arm` port compiling and linking as an armv7 Mach-O kernel, then write the
Exynos 3475 platform layer. All heavy builds run in GitHub Actions (`.github/workflows/xnu-build.yml`, scripts in `ci/`).

## Why xnu-4570
32-bit iOS ended with iOS 10.3.x. The 32-bit XNU sources are only public in xnu-4570 .. 6153 (`osfmk/arm`). The `pexpert`
platform code only knows Apple SoCs (S7002, T8002, T8004): the Exynos platform layer must be written from scratch.

## Findings
- Timebase: `ml_get_timebase` reads CNTPCT (physical counter). Decrementer: `ml_set_decrementer` writes CNTV_TVAL / CNTV_CTL,
  i.e. the VIRTUAL timer = PPI 27 (verified on the phone, see PHASE2).
- Apple wires the timer to FIQ (`fleh_fiq_generic -> rtclock_intr`). On Exynos it arrives as a GIC IRQ, so `fleh_irq_handler`
  (osfmk/arm/locore.s) must read GICC_IAR and call `rtclock_intr` for id 27.
- Loader prerequisites: start MCT (0x100B0000 G_TCON bit 8), enable GICD, hand off with MMU/D-cache off (works, tested).
- pexpert/arm failures at compile time are the Apple glue (`pe_arm_get_soc_base_phys`, `serial_init`, `ml_io_map_wcomb`).

## What is needed to compile XNU on Linux (all automated in ci/)
| Piece | How |
|---|---|
| armv7 Mach-O object files | clang, `-target armv7-apple-ios10.0 -marm -mcpu=cortex-a7 -mfpu=neon-vfpv4` |
| armv7 Mach-O linker | Apple `ld64` from cctools-port (`ld64.lld` does NOT support armv7) |
| option headers (`mach_debug.h`, ...) + `CONFIG_DEFINES` | Apple `config` tool built from `SETUP/config` (bison+flex) driven by `SETUP/config/doconf` (tcsh) |
| MIG stubs/headers | `migcom` from apple-oss-distributions/bootstrap_cmds (latest), built with b-man/xnu-deps-linux compat headers; two passes (KERNEL_USER / KERNEL_SERVER), exported vs internal header flavours exactly like `osfmk/mach/Makefile` |
| `assym.s` | `osfmk/arm/genassym.c` -> `-S` -> sed (from `osfmk/conf/Makefile.template`) |
| syscall tables | `bsd/kern/makesyscalls.sh` on `syscalls.master` |
| `libkern/version.h`, `version.c` | `config/newvers.pl` |
| libdispatch + BlocksRuntime | needed by ld64 (built from swift-corelibs-libdispatch) |

## Gotchas found (so nobody has to rediscover them)
- Generated headers must come AFTER `osfmk` on the include path, except the "internal" kernel flavour (`gen_int`) which must come first.
  Never let an old `gen/mach/notify.h`, `memory_object.h`, `semaphore.h` shadow the real ones.
- `bsd` needs: `-include meta_features.h -DBSD_KERNEL_PRIVATE -DDRIVER_PRIVATE -D_KERNEL_BUILD -DKERNEL_BUILD -DBSD_BUILD -DLP64_DEBUG=0`.
  `osfmk` needs `-DMACH_KERNEL_PRIVATE`; `iokit`/`libkern` .cpp must use the EXPORTED header flavour (no `gen_int`) and `-fapple-kext -fno-rtti -fno-exceptions`.
- The options in generated `RELEASE_ARM/*.h` (e.g. `IMPORTANCE_INHERITANCE`) must also be turned into `-D` flags (`defs2.rsp`).
- clang rejects the struct assignment in `vm_object.c` because `wired_page_count` is `const`; the CI patches a private copy of `vm_object.h`.
- `kern/remote_time.h` / `machine/machine_remote_time.h` are referenced by commpage.c but missing in this tag -> empty stubs.
- migcom on a 64-bit host: `include/arm/_types.h` of xnu-deps-linux needs `int64_t` = `long` for LP64.

## Status (last local run on a Raspberry Pi, same scripts as CI)
| Component | Compiles |
|---|---|
| osfmk (C) | 207 / 207, all `osfmk/arm/*.s` assemble |
| bsd | 281 / 302 |
| libkern C / C++ | 36 / 37, 18 / 22 |
| iokit C++ | 54 / 62 |
| security | 17 / 22 |
| MIG generated sources | 36 / 45 |
| pexpert | glue to be replaced |

## Next
1. Link everything (first undefined-symbol list = platform TODO list).
2. Exynos platform layer: GIC + timer IRQ in `fleh_irq_handler`, framebuffer console, MCT start, boot-args + device tree builder.
3. Loader: load the kernel, pass boot-args, jump with MMU off.
