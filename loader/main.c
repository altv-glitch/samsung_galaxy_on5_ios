/* Probe loader (variant E), SM-G550FY (Exynos 3475, Cortex-A7, 32-bit).
 * Runs in place of the Android kernel, prints diagnostics on the bootloader
 * framebuffer, then chain-boots the stock zImage that is appended at +0x10000.
 * Freestanding: no libc, no division, no unaligned access. */
#include <stdint.h>
#include "font.h"

#ifdef HOSTTEST
#include <stdio.h>
#include <stdlib.h>
static uint32_t host_fb[720 * 1280];
#define FB_PTR host_fb
#else
#define FB_PTR ((volatile uint32_t *)0x57c18000u)
#endif

#define FB_W 720u
#define FB_H 1280u
#define FB_STRIDE_W 720u          /* stride 2880 bytes = 720 pixels of 32 bit */
#define SCALE 2u
#define CELL_W (8u * SCALE)
#define CELL_H (16u * SCALE)
#define COLS (FB_W / CELL_W)
#define ROWS (FB_H / CELL_H)
#define MCT_BASE 0x100B0000u
#define CHAIN_OFFSET 0x10000u
#define CHAIN_SECONDS 25u
#define SPIN_UNIT 150000000u   /* ~0.3-1 s per unit with I-cache on */
#define SPIN_SHORT 200000u

static volatile uint32_t *const fb = FB_PTR;
static uint32_t cx, cy;
static uint32_t col_fg = 0x00ffffffu, col_bg = 0x00000000u;
static int in_exception;
static uint32_t g_orig_base, g_b1, g_b2, g_sctlr_orig;

#ifndef HOSTTEST
#define CP15_READ(name, op1, crn, crm, op2) \
    static inline uint32_t name(void) { uint32_t v; \
        __asm__ volatile("mrc p15, " #op1 ", %0, " #crn ", " #crm ", " #op2 : "=r"(v)); return v; }
static inline uint32_t rd_cpsr(void) { uint32_t v; __asm__ volatile("mrs %0, cpsr" : "=r"(v)); return v; }
static inline void wr_vbar(uint32_t v) { __asm__ volatile("mcr p15, 0, %0, c12, c0, 0" :: "r"(v)); }
static inline void wr_sctlr(uint32_t v) { __asm__ volatile("mcr p15, 0, %0, c1, c0, 0\n\tisb" :: "r"(v) : "memory"); }
static inline void icache_inval(void) {
    __asm__ volatile("mcr p15, 0, %0, c7, c5, 0\n\tmcr p15, 0, %0, c7, c5, 6\n\tdsb\n\tisb" :: "r"(0) : "memory");
}
#else
#define CP15_READ(name, op1, crn, crm, op2) static inline uint32_t name(void) { return 0xAA55u; }
static inline uint32_t rd_cpsr(void) { return 0x1d3u; }
static inline void wr_vbar(uint32_t v) { (void)v; }
static inline void wr_sctlr(uint32_t v) { (void)v; }
static inline void icache_inval(void) {}
#endif
CP15_READ(rd_midr,   0, c0,  c0, 0)
CP15_READ(rd_ctr,    0, c0,  c0, 1)
CP15_READ(rd_mpidr,  0, c0,  c0, 5)
CP15_READ(rd_idpfr0, 0, c0,  c1, 0)
CP15_READ(rd_idpfr1, 0, c0,  c1, 1)
CP15_READ(rd_idmmfr0,0, c0,  c1, 4)
CP15_READ(rd_sctlr,  0, c1,  c0, 0)
CP15_READ(rd_dfsr,   0, c5,  c0, 0)
CP15_READ(rd_ifsr,   0, c5,  c0, 1)
CP15_READ(rd_dfar,   0, c6,  c0, 0)
CP15_READ(rd_cntfrq, 0, c14, c0, 0)
#ifdef PROBE_CNTPCT
#ifndef HOSTTEST
static inline void rd_cntpct(uint32_t *lo, uint32_t *hi) { __asm__ volatile("mrrc p15, 0, %0, %1, c14" : "=r"(*lo), "=r"(*hi)); }
static inline void rd_cntvct(uint32_t *lo, uint32_t *hi) { __asm__ volatile("mrrc p15, 1, %0, %1, c14" : "=r"(*lo), "=r"(*hi)); }
#else
static uint32_t fake_pct;
static inline void rd_cntpct(uint32_t *lo, uint32_t *hi) { *lo = fake_pct += 1000u; *hi = 0; }
static inline void rd_cntvct(uint32_t *lo, uint32_t *hi) { *lo = fake_pct; *hi = 0; }
#endif
#endif

/* ---------- framebuffer text console ---------- */
static void fb_fill(uint32_t color) {
    for (uint32_t i = 0; i < FB_STRIDE_W * FB_H; i++) fb[i] = color;
}
static void fb_rect(uint32_t x, uint32_t y, uint32_t w, uint32_t h, uint32_t color) {
    for (uint32_t j = 0; j < h; j++)
        for (uint32_t i = 0; i < w; i++) fb[(y + j) * FB_STRIDE_W + x + i] = color;
}
static void put_glyph(char c, uint32_t col, uint32_t row) {
    if (c < 32 || c > 126) c = '?';
    const uint8_t *g = font8x16[c - 32];
    uint32_t x0 = col * CELL_W, y0 = row * CELL_H;
    for (uint32_t y = 0; y < 16; y++) {
        uint8_t bits = g[y];
        for (uint32_t x = 0; x < 8; x++) {
            uint32_t color = (bits & (0x80u >> x)) ? col_fg : col_bg;
            for (uint32_t sy = 0; sy < SCALE; sy++)
                for (uint32_t sx = 0; sx < SCALE; sx++)
                    fb[(y0 + y * SCALE + sy) * FB_STRIDE_W + x0 + x * SCALE + sx] = color;
        }
    }
}
static void putc_(char c) {
#ifdef HOSTTEST
    putchar(c);
#endif
    if (c == '\n') { cx = 0; cy++; return; }
    if (cx >= COLS) { cx = 0; cy++; }
    if (cy >= ROWS) return;
    put_glyph(c, cx, cy);
    cx++;
}
static void puts_(const char *s) { while (*s) putc_(*s++); }
static void puthex(uint32_t v) {
    static const char h[] = "0123456789abcdef";
    putc_('0'); putc_('x');
    for (int i = 28; i >= 0; i -= 4) putc_(h[(v >> i) & 0xf]);
}
static void putdec(uint32_t v) {
    char buf[11]; int n = 0;
    if (v == 0) { putc_('0'); return; }
    while (v) { uint32_t q = (v >> 3) + (v >> 4); /* avoid hw divide: use repeated subtract */
        (void)q; uint32_t d = 0; while (v >= 10) { v -= 10; d++; } buf[n++] = (char)('0' + v); v = d; }
    while (n) putc_(buf[--n]);
}
static void row(const char *label, uint32_t v, const char *note) {
    uint32_t n = 0; const char *p = label;
    while (*p) { putc_(*p++); n++; }
    while (n < 12) { putc_(' '); n++; }
    puts_(": "); puthex(v);
    if (note) { putc_(' '); puts_(note); }
    putc_('\n');
}

/* ---------- timing ---------- */
static int mct_works;
#ifdef HOSTTEST
static uint32_t fake_mct, fake_tcon;
static inline uint32_t mct_cnt(void) { return fake_mct += 100000u; }
#define MCT_TCON_PTR ((volatile uint32_t *)&fake_tcon)
#else
static inline uint32_t mct_cnt(void) { return *(volatile uint32_t *)(MCT_BASE + 0x100); }
#define MCT_TCON_PTR ((volatile uint32_t *)(MCT_BASE + 0x240))
#endif
static void spin(uint32_t n) { while (n--) { __asm__ volatile("" ::: "memory"); } }

static void wait_seconds(uint32_t secs) {
    for (uint32_t i = 0; i < secs; i++) {
        if (mct_works) {
            uint32_t start = mct_cnt();
            while ((mct_cnt() - start) < 24000000u) { }
        } else {
            spin(SPIN_UNIT);
        }
        putc_('.');
    }
}

/* ---------- chain boot ---------- */
static void __attribute__((noreturn)) chain(void) {
    uint32_t mode = rd_cpsr() & 0x1fu;
#ifdef HOSTTEST
    printf("\n[chain -> %08x r1=%08x r2=%08x mode=%02x]\n", g_orig_base + CHAIN_OFFSET, g_b1, g_b2, mode);
    exit(0);
#else
    if (mode != 0x13u && mode != 0x1au) __asm__ volatile("cpsid if, #0x13");
    wr_sctlr(g_sctlr_orig);   /* hand over with the SCTLR S-Boot gave us */
    icache_inval();
    register uint32_t r0 __asm__("r0") = 0;
    register uint32_t r1 __asm__("r1") = g_b1;
    register uint32_t r2 __asm__("r2") = g_b2;
    uint32_t entry = g_orig_base + CHAIN_OFFSET;
    __asm__ volatile("bx %3" :: "r"(r0), "r"(r1), "r"(r2), "r"(entry));
    __builtin_unreachable();
#endif
}


#ifdef BOOT_XNU
#ifndef HOSTTEST
extern void mmu_off(void);
#endif
/* ---------- boot a 32-bit XNU Mach-O (built by CI) ---------- */
#define K_PHYS_BASE 0x40000000u
#define K_VIRT_BASE 0x80000000u
#define K_MEM_SIZE  0x10000000u
#define BA_ADDR     0x40700000u
#define DT_ADDR     0x40710000u
#define TOP_KDATA   0x40800000u
#define MH_MAGIC_32 0xfeedfaceu

struct macho_hdr { uint32_t magic, cputype, cpusubtype, filetype, ncmds, sizeofcmds, flags; };
struct macho_seg { uint32_t cmd, cmdsize; char name[16]; uint32_t vmaddr, vmsize, fileoff, filesize, maxprot, initprot, nsects, flags; };

static void mcopy(volatile uint8_t *d, const uint8_t *s, uint32_t n) { while (n--) *d++ = *s++; }
static void mzero(volatile uint8_t *d, uint32_t n) { while (n--) *d++ = 0; }
static void w32(uint8_t **p, uint32_t v) { for (int i = 0; i < 4; i++) *(*p)++ = (uint8_t)(v >> (8 * i)); }
static void dt_node(uint8_t **p, uint32_t nprops, uint32_t nchild) { w32(p, nprops); w32(p, nchild); }
static void dt_prop(uint8_t **p, const char *name, const void *val, uint32_t len) {
    uint8_t *q = *p; int i = 0;
    for (; i < 32; i++) q[i] = 0;
    for (i = 0; name[i] && i < 31; i++) q[i] = (uint8_t)name[i];
    *p += 32; w32(p, len);
    for (uint32_t k = 0; k < len; k++) (*p)[k] = ((const uint8_t *)val)[k];
    for (uint32_t k = len; k & 3u; k++) (*p)[k] = 0;
    *p += (len + 3u) & ~3u;
}
static void dt_str(uint8_t **p, const char *name, const char *v) { uint32_t n = 0; while (v[n]) n++; dt_prop(p, name, v, n + 1); }

static uint32_t build_dt(uint8_t *base) {
    uint8_t *p = base; uint32_t zero = 0;
    dt_node(&p, 3, 4);                                   /* root */
    dt_str(&p, "name", "device-tree"); dt_str(&p, "compatible", "exynos3475,o5lte"); dt_str(&p, "model", "SM-G550FY");
    dt_node(&p, 1, 1); dt_str(&p, "name", "cpus");       /* /cpus */
    dt_node(&p, 4, 0); dt_str(&p, "name", "cpu0"); dt_prop(&p, "reg", &zero, 4);
    dt_prop(&p, "cpu-id", &zero, 4); dt_str(&p, "state", "running");
    dt_node(&p, 1, 0); dt_str(&p, "name", "defaults");   /* /defaults (no pmap-io ranges yet) */
    dt_node(&p, 1, 0); dt_str(&p, "name", "chosen");     /* /chosen */
    dt_node(&p, 1, 0); dt_str(&p, "name", "memory-map"); /* /memory-map (empty) */
    return (uint32_t)(p - base);
}

static void __attribute__((noreturn)) boot_xnu(const uint8_t *img) {
    const struct macho_hdr *h = (const struct macho_hdr *)img;
    puts_("\n[XNU] Mach-O at "); puthex((uint32_t)(uintptr_t)img); putc_('\n');
    {   /* RAM mailbox written by the previous XNU run (kernel patches in ci/patch_xnu.py); DRAM usually survives a warm reset */
        volatile uint32_t *mb = (volatile uint32_t *)0x4fff0000u;
        if (mb[0] != 0x4f354c47u) {
            puts_("[mailbox: no data from previous run]\n");
        } else {
            fb_fill(col_bg); cx = 0; cy = 0;   /* own screen so nothing scrolls off */
            puts_("[PREV RUN MAILBOX] (stage n = slot 4+n)\n");
            { uint32_t k = 0;
              for (uint32_t i = 1; i < 30; i++) if (mb[i]) {
                  putdec(i); putc_('='); puthex(mb[i]); putc_(++k % 2 ? ' ' : '\n');
              }
              if (k % 2) putc_('\n'); }
            if (mb[32]) {
                puts_(" EXC kind "); putdec(mb[32]); puts_(" (2 undef 3 pabt 4 dabt)\n");
                row(" lr", mb[33], 0); row(" spsr", mb[34], 0); row(" DFSR", mb[35], 0); row(" DFAR", mb[36], 0);
                row(" IFSR", mb[37], 0); row(" IFAR", mb[38], 0); row(" sp", mb[39], 0);
            }
            row(" console chars", mb[30], 0);
            if (mb[31]) row(" last klog msg ptr", mb[31], 0);
            row(" irq count", mb[40], 0); row(" last IAR", mb[41], 0); row(" mark", mb[42], 0); row(" storm guard", mb[43], 0);
            if (mb[44] || mb[49]) { row(" PANIC fmt", mb[44], 0); row(" caller", mb[45], 0); row(" arg0", mb[46], 0); row(" arg1", mb[47], 0); row(" arg2", mb[48], 0); row(" spin", mb[49], 0); }
            puts_("holding 20 s, then the kernel console text ...\n");
            wait_seconds(20);
            if (mb[30]) {   /* kernel console = RAM ring written by platform/exynos3475/platform.c */
                volatile char *lg = (volatile char *)0x4fff1000u;
                uint32_t pos = mb[30];
                uint32_t n = pos < 1400u ? pos : 1400u;
                fb_fill(col_bg); cx = 0; cy = 0;
                puts_("[KERNEL CONSOLE TAIL] chars="); putdec(pos); putc_('\n');
                for (uint32_t i = 0; i < n; i++) {
                    char ch = lg[(pos - n + i) % 0x8000u];
                    if (ch == '\n' || (ch >= 32 && ch < 127)) putc_(ch);
                }
                puts_("\n--- holding 60 s ---\n");
                wait_seconds(60);
            }
        }
        for (uint32_t i = 0; i < 64; i++) mb[i] = 0;
        for (uint32_t i = 0; i < 0x2000; i++) ((volatile uint32_t *)0x4fff1000u)[i] = 0;
    }
    if (h->magic != MH_MAGIC_32 || h->cputype != 12u) { puts_("NOT an armv7 Mach-O, abort\n"); for (;;) { } }
    const uint8_t *lc = img + sizeof(*h);
    uint32_t entry_v = 0, copied = 0;
    for (uint32_t i = 0; i < h->ncmds; i++) {
        uint32_t cmd = ((const uint32_t *)lc)[0], sz = ((const uint32_t *)lc)[1];
        if (cmd == 1u) {
            const struct macho_seg *s = (const struct macho_seg *)lc;
            if (s->vmsize) {
                uint32_t pa = s->vmaddr - K_VIRT_BASE + K_PHYS_BASE;
                mcopy((volatile uint8_t *)(uintptr_t)pa, img + s->fileoff, s->filesize);
                if (s->vmsize > s->filesize) mzero((volatile uint8_t *)(uintptr_t)(pa + s->filesize), s->vmsize - s->filesize);
                copied += s->vmsize;
                puts_(s->name); putc_(' '); puthex(pa); putc_(' '); puthex(s->vmsize); putc_('\n');
            }
        } else if (cmd == 5u) {                      /* LC_UNIXTHREAD: flavor, count, r0..r12,sp,lr,pc,cpsr */
            entry_v = ((const uint32_t *)lc)[2 + 2 + 15];
        }
        lc += sz;
    }
    if (!entry_v) { puts_("no LC_UNIXTHREAD, abort\n"); for (;;) { } }
    uint32_t entry_p = entry_v - K_VIRT_BASE + K_PHYS_BASE;
    row("entry virt", entry_v, 0); row("entry phys", entry_p, 0); row("image bytes", copied, 0);

    uint32_t dtlen = build_dt((uint8_t *)(uintptr_t)DT_ADDR);
    volatile uint8_t *ba = (volatile uint8_t *)(uintptr_t)BA_ADDR;
    mzero(ba, 320);
    volatile uint16_t *ba16 = (volatile uint16_t *)ba; volatile uint32_t *ba32 = (volatile uint32_t *)ba;
    ba16[0] = 2; ba16[1] = 2;                       /* Revision, Version */
    ba32[1] = K_VIRT_BASE; ba32[2] = K_PHYS_BASE; ba32[3] = K_MEM_SIZE; ba32[4] = TOP_KDATA;
    ba32[5] = 0x57c18000u; ba32[6] = 0; ba32[7] = 2880; ba32[8] = 720; ba32[9] = 1280; ba32[10] = 32;  /* Boot_Video */
    ba32[11] = 0x1f45u;                              /* machineType (S-Boot id) */
    ba32[12] = DT_ADDR - K_PHYS_BASE + K_VIRT_BASE; ba32[13] = dtlen;   /* XNU reads deviceTreeP as a VIRTUAL address */
    { const char *cl = "-v cpus=1 debug=0x14e ncl=512"; volatile char *d = (volatile char *)ba + 56; while (*cl) *d++ = *cl++; }
    ba32[78] = 0; ba32[79] = K_MEM_SIZE;            /* bootFlags, memSizeActual */
    row("boot_args", BA_ADDR, 0); row("dt len", dtlen, 0);
    /* Time-box the run: s3c2410 watchdog (0x101C0000), reset enabled, ~20-30 s. If XNU hangs/panics the SoC
       resets, DRAM (mailbox) survives, and the loader prints the log again without any button press. */
    {
        volatile uint32_t *wdt = (volatile uint32_t *)0x101C0000u;
        wdt[1] = 0xffffu; wdt[2] = 0xffffu;
        wdt[0] = 0xff00u | (3u << 3) | (1u << 5) | 1u;
        row("WTCON rb", wdt[0], "watchdog armed");
    }
    puts_("jumping to XNU in 3 s ...\n");
    wait_seconds(3);

    mmu_off();
    icache_inval();
    register uint32_t r0 __asm__("r0") = BA_ADDR;
    register uint32_t r1 __asm__("r1") = 0;
    __asm__ volatile("cpsid if, #0x13\n\tbx %2" :: "r"(r0), "r"(r1), "r"(entry_p));
    __builtin_unreachable();
}
#endif

static void finish(void) {
#ifdef BOOT_XNU
    boot_xnu((const uint8_t *)(uintptr_t)(g_orig_base + CHAIN_OFFSET));
#endif
    puts_("\nBooting stock Android in ");
    putdec(CHAIN_SECONDS);
    puts_(" s ...\n");
    wait_seconds(CHAIN_SECONDS);
    chain();
}

void exception_c(uint32_t n, uint32_t lr) {
    static const char *const names[8] = {"RESET", "UNDEF", "SVC", "PABT", "DABT", "HYP", "IRQ", "FIQ"};
    if (in_exception) for (;;) { }
    in_exception = 1;
    col_fg = 0x00ff4040u;
    puts_("\n!! EXCEPTION "); puts_(names[n & 7]); putc_('\n');
    row("lr", lr, "(faulting insn + 4/8)");
    row("DFSR", rd_dfsr(), 0); row("DFAR", rd_dfar(), 0); row("IFSR", rd_ifsr(), 0);
    col_fg = 0x00ffffffu;
    finish();
}

extern uint32_t vectors[];

static const char *mode_name(uint32_t m) {
    switch (m & 0x1f) {
    case 0x10: return "USR"; case 0x11: return "FIQ"; case 0x12: return "IRQ";
    case 0x13: return "SVC"; case 0x16: return "MON"; case 0x17: return "ABT";
    case 0x1a: return "HYP"; case 0x1b: return "UND"; case 0x1f: return "SYS";
    default: return "?";
    }
}

/* ---------- MMU map helpers ---------- */
CP15_READ(rd_ttbr0,  0, c2,  c0, 0)
CP15_READ(rd_ttbr1,  0, c2,  c0, 1)
CP15_READ(rd_ttbcr,  0, c2,  c0, 2)
CP15_READ(rd_dacr,   0, c3,  c0, 0)
CP15_READ(rd_prrr,   0, c10, c2, 0)
CP15_READ(rd_nmrr,   0, c10, c2, 1)
CP15_READ(rd_ctxid,  0, c13, c0, 1)
CP15_READ(rd_actlr,  0, c1,  c0, 1)

static void puthex8(uint32_t v) {
    static const char h[] = "0123456789abcdef";
    for (int i = 28; i >= 0; i -= 4) putc_(h[(v >> i) & 0xf]);
}
static uint32_t read_l1(uint32_t ttb, uint32_t va) {
#ifdef HOSTTEST
    (void)ttb; return (va & 0xfff00000u) | 0xc0eu;
#else
    return *(volatile uint32_t *)(uintptr_t)((ttb & 0xffffc000u) + ((va >> 20) << 2));
#endif
}
static void l1row(uint32_t ttb, uint32_t va) {
    uint32_t d = read_l1(ttb, va);
    puts_("L1 "); puthex8(va); putc_(' '); puthex8(d); putc_(' ');
    if ((d & 3u) == 0) puts_("FAULT");
    else if ((d & 3u) == 1) puts_("PT");
    else if ((d & 3u) == 3) puts_("RSVD");
    else {
        puts_((d & (1u << 18)) ? "SUP" : "SEC");
        puts_(" T"); putdec((d >> 12) & 7u);
        puts_(" C"); putdec((d >> 3) & 1u);
        puts_(" B"); putdec((d >> 2) & 1u);
        puts_(" X"); putdec((d >> 4) & 1u);
        puts_(" A"); putdec(((d >> 10) & 3u) | (((d >> 15) & 1u) << 2));
    }
    putc_('\n');
}
static void flag(const char *n, uint32_t v, uint32_t bit) {
    puts_(n); putdec((v >> bit) & 1u); putc_(' ');
}

/* ---------- generic virtual timer through the GICv2 (PPI 27), MCT start ---------- */
#ifndef PROBE_CNTPCT
#error build with -DPROBE_CNTPCT
#endif
#define GICD 0x10C01000u
#define GICC 0x10C02000u

#ifdef HOSTTEST
static uint32_t host_gic[0x4000 / 4];
static inline uint32_t rd32(uint32_t a) { return host_gic[(a & 0x3fffu) >> 2]; }
static inline void wr32(uint32_t a, uint32_t v) { host_gic[(a & 0x3fffu) >> 2] = v; }
static inline void wr8(uint32_t a, uint32_t v) { (void)a; (void)v; }
static void mmu_off(void) {}
static void mmu_on(uint32_t s) { (void)s; }
static void wr_cntp_tval(uint32_t v) { (void)v; }
static void wr_cntp_ctl(uint32_t v) { (void)v; }
static uint32_t rd_cntp_ctl(void) { return 0x5u; }
static void irq_on(void) {}
static void irq_off(void) {}
#else
static inline uint32_t rd32(uint32_t a) { return *(volatile uint32_t *)(uintptr_t)a; }
static inline void wr32(uint32_t a, uint32_t v) { *(volatile uint32_t *)(uintptr_t)a = v; }
static inline void wr8(uint32_t a, uint32_t v) { *(volatile uint8_t *)(uintptr_t)a = (uint8_t)v; }
extern void mmu_off(void);
extern void mmu_on(uint32_t sctlr);
/* NOTE: these use CNTV_* (c14,c3,x) = the VIRTUAL timer that XNU's ml_set_decrementer uses */
static inline void wr_cntp_tval(uint32_t v) { __asm__ volatile("mcr p15, 0, %0, c14, c3, 0\n\tisb" :: "r"(v) : "memory"); }
static inline void wr_cntp_ctl(uint32_t v) { __asm__ volatile("mcr p15, 0, %0, c14, c3, 1\n\tisb" :: "r"(v) : "memory"); }
static inline uint32_t rd_cntp_ctl(void) { uint32_t v; __asm__ volatile("mrc p15, 0, %0, c14, c3, 1" : "=r"(v)); return v; }
static inline void irq_on(void) { __asm__ volatile("cpsie i" ::: "memory"); }
static inline void irq_off(void) { __asm__ volatile("cpsid i" ::: "memory"); }
#endif

#ifdef HOSTTEST
static inline uint32_t rd_cntkctl(void) { return 0; }
#else
static inline uint32_t rd_cntkctl(void) { uint32_t v; __asm__ volatile("mrc p15, 0, %0, c14, c1, 0" : "=r"(v)); return v; }
#endif
static volatile uint32_t irq_count, irq_last_iar;

void irq_c(void) {
    uint32_t iar = rd32(GICC + 0x0c);
    uint32_t id = iar & 0x3ffu;
    irq_last_iar = iar;
    if (id == 27u) wr_cntp_ctl(0);
    else if (id < 1020u) wr32(GICD + 0x180u + (id >> 5) * 4u, 1u << (id & 31u));
    if (id < 1020u) wr32(GICC + 0x10, iar);
    irq_count++;
}

void loader_main(uint32_t orig_base, uint32_t b0, uint32_t b1, uint32_t b2) {
    (void)b0;
    g_orig_base = orig_base; g_b1 = b1; g_b2 = b2;
    g_sctlr_orig = rd_sctlr();
    wr_sctlr((g_sctlr_orig | (1u << 12) | (1u << 11)) & ~(1u << 13));
    fb_fill(col_bg);
    fb_rect(FB_W - 3 * 48 - 8, 8, 40, 24, 0x00ff0000u);
    fb_rect(FB_W - 2 * 48 - 8, 8, 40, 24, 0x0000ff00u);
    fb_rect(FB_W - 1 * 48 - 8, 8, 40, 24, 0x000000ffu);
    puts_("XNU/ARM32 PROBE LOADER\n");
    puts_("variant E: CNTV timer PPI 27\n");

    uint32_t cpsr = rd_cpsr();
    row("CPSR", cpsr, mode_name(cpsr));
    if ((cpsr & 0x1fu) != 0x1au) wr_vbar((uint32_t)(uintptr_t)vectors);
    uint32_t sc = rd_sctlr();
    row("SCTLR", sc, 0);
    flag("M", sc, 0); flag("C", sc, 2); flag("I", sc, 12); flag("V", sc, 13);
    putc_('\n');
    l1row(rd_ttbr0(), 0x30000000u);
    l1row(rd_ttbr0(), 0x57c00000u);

    {
        volatile uint32_t *tcon = MCT_TCON_PTR;
        *tcon = *tcon | (1u << 8);
        spin(200000);
        uint32_t a0 = mct_cnt(); spin(2000000);
        mct_works = (mct_cnt() != a0);
        row("MCT", a0, mct_works ? "counting" : "STUCK");
        row("CNTKCTL", rd_cntkctl(), 0);
    }

    /* [T2] GICv2 state and enabling PPI 27 */
    puts_("\n[T2] GIC PPI 27\n");
    uint32_t o_d = rd32(GICD), o_c = rd32(GICC), o_pmr = rd32(GICC + 4), o_isen = rd32(GICD + 0x100);
    row("GICD_CTLR", o_d, 0);
    row("GICC_CTLR", o_c, 0);
    row("PMR", o_pmr, 0);
    row("IGROUPR0", rd32(GICD + 0x80), 0);
    row("ISENABLER0", o_isen, 0);
    wr32(GICD, o_d | 1u);
    wr8(GICD + 0x400u + 27u, 0xa0u);
    wr32(GICD + 0x100u, 1u << 27);
    wr32(GICC + 4, 0xf0u);
    wr32(GICC, o_c | 1u);
    row("rb ISEN0", rd32(GICD + 0x100), ((rd32(GICD + 0x100) >> 27) & 1u) ? "bit27 SET" : "bit27 NOT set");
    row("rb PRIO27", (rd32(GICD + 0x400u + 24u) >> 24) & 0xffu, 0);
    row("rb GICC", rd32(GICC), 0);

    /* [T3] virtual timer interrupt through the GIC */
    puts_("\n[T3] CNTV IRQ (PPI 27)\n");
    if (!mct_works) {
        puts_("skipped: MCT not running\n");
    } else {
        uint32_t t0, ctl;
        irq_count = 0; irq_last_iar = 0;
        wr_cntp_tval(240000u);
        wr_cntp_ctl(1u);
        t0 = mct_cnt();
        while (!(rd_cntp_ctl() & 4u) && (mct_cnt() - t0) < 24000000u) { }
        ctl = rd_cntp_ctl();
        row("CNTV_CTL", ctl, (ctl & 4u) ? "ISTATUS fired" : "NO fire");
        row("ISPENDR0", rd32(GICD + 0x200), 0);
        row("HPPIR", rd32(GICC + 0x18), 0);
        irq_on();
        t0 = mct_cnt();
        while (!irq_count && (mct_cnt() - t0) < 48000000u) { }
        irq_off();
        row("irq_count", irq_count, irq_count ? "IRQ TAKEN" : "NO IRQ");
        row("last IAR", irq_last_iar, 0);
        wr_cntp_ctl(0);
    }
    /* restore S-Boot's GIC state */
    wr32(GICD + 0x180u, (~o_isen) & (1u << 27));
    wr32(GICC, o_c);
    wr32(GICC + 4, o_pmr);
    wr32(GICD, o_d);
    puts_("PROBE DONE\n");
    finish();
}

#ifdef HOSTTEST
int main(void) {
    loader_main(0x20008000u, 0, 0xffffffffu, 0x21000000u);
    return 0;
}
#endif
