# samsung_galaxy_on5_ios

Goal: run real iOS natively (no emulation) on a Samsung Galaxy On5 Pro (SM-G550FY, Exynos 3475, ARMv7, 1.4 GB RAM)
by porting the open-source 32-bit XNU (xnu-4570.71.2, `osfmk/arm`) with a new Exynos platform layer.

| Phase | What | Status |
|---|---|---|
| 1 | Hardware map | done (`docs/PHASE1.md`) |
| 2 | Probe loader in BOOT (MMU/GIC/timer verified on hardware) | done (`docs/PHASE2.md`) |
| 3 | Build XNU armv7 on Linux in GitHub Actions | in progress (`docs/PHASE3.md`) |
| 4 | eMMC driver + iOS 10.3.x 32-bit root | todo |
| 5 | Display, touch, home screen | todo |

All heavy compute runs in CI (`.github/workflows/xnu-build.yml`). Flashing is manual and only with explicit go-ahead.
Device dumps, BOOT images and firmware are never committed.
