/* Exynos3475: GICv2 + virtual timer (PPI 27) glue. XNU on Apple SoCs routes the timer to FIQ; here it arrives as a
 * normal IRQ, so locore.s fleh_irq_handler is patched (ci/patch_xnu.py) to call o5_irq_dispatch(). Verified on
 * hardware in Probe E (PPI 27 fires, IAR=0x1b). */
#include <stdint.h>
#include <mach/machine/vm_types.h>
#include <arm/machine_routines.h>

#define O5_GICD_PHYS 0x10C01000u
#define O5_GICC_PHYS 0x10C02000u
#define O5_MCT_PHYS  0x100B0000u
#define O5_MCT_TCON  0x240u          /* G_TCON: bit8 = timer start (24 MHz) */

extern void rtclock_intr(int user_mode);

static volatile uint32_t *gicd, *gicc;
static volatile uint32_t *mct;
int o5_irq_ready;

void o5_irq_init(void)
{
	gicd = (volatile uint32_t *)ml_io_map(O5_GICD_PHYS, 0x1000);
	gicc = (volatile uint32_t *)ml_io_map(O5_GICC_PHYS, 0x1000);
	mct  = (volatile uint32_t *)ml_io_map(O5_MCT_PHYS, 0x1000);
	/* start the MCT so CNTPCT/CNTVCT count (S-Boot leaves it stopped) */
	mct[O5_MCT_TCON / 4] |= (1u << 8);
	gicd[0x100 / 4] |= (1u << 27);   /* ISENABLER0: PPI 27 (virtual timer) */
	gicd[0x000 / 4] |= 1u;           /* GICD_CTLR enable */
	gicc[0x004 / 4] = 0xff;          /* PMR */
	gicc[0x000 / 4] = 1u;            /* GICC_CTLR enable */
	o5_irq_ready = 1;
}

/* mailbox (kernel VA 0x8fff0000): 40 = IRQ count, 41 = last IAR, 43 = storm guard tripped (count) */
static inline void o5_mb(unsigned slot, unsigned v)
{
	volatile unsigned *m = (volatile unsigned *)0x8fff0000u + slot;
	*m = v;
	__asm__ volatile("mcr p15, 0, %0, c7, c10, 1\n\tdsb" :: "r"(m) : "memory");
}

/* called from fleh_irq_handler on the interrupt stack with IRQs masked */
void o5_irq_dispatch(void)
{
	static uint32_t n;
	uint32_t iar, id;
	if (!o5_irq_ready)
		return;
	iar = gicc[0x00C / 4];           /* GICC_IAR */
	id = iar & 0x3ff;
	n++;
	if (n < 64 || (n & 0xfff) == 0) {
		o5_mb(40, n);
		o5_mb(41, iar);
	}
	if (id == 27) {
		if (n > 200000) {
			/* bring-up guard: the timer is a level IRQ; if rtclock never re-arms it we would storm forever */
			__asm__ volatile("mcr p15, 0, %0, c14, c3, 1" :: "r"(3));   /* CNTV_CTL: enable + IMASK */
			o5_mb(43, n);
		} else {
			rtclock_intr(0);
		}
	}
	if (id < 1020)
		gicc[0x010 / 4] = iar;   /* GICC_EOIR */
}
