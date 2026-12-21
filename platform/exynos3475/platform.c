/* Exynos 3475 (Galaxy On5) platform layer for XNU armv7 -- replaces Apple's pexpert/arm board glue.
 * No UART is reachable without a jig, so console output goes to a RAM log ring (physical 0x7f000000
 * region, later also the S-Boot framebuffer at 0x57c18000, 720x1280 XRGB). */
#include <pexpert/pexpert.h>
#include <pexpert/arm/boot.h>
#include <pexpert/device_tree.h>
#include <kern/debug.h>
#include <mach/machine/vm_types.h>
#include <stdint.h>

PE_state_t PE_state;
uint8_t gPlatformECID[8];
uint32_t gPlatformMemoryID;
int32_t gPESerialBaud = -1;
clock_frequency_info_t gPEClockFrequencyInfo;
char gModelTypeBuffer[32] = "Exynos3475";
char gTargetTypeBuffer[16] = "SM-G550FY";
vm_offset_t gPanicBase;
unsigned int gPanicSize;
struct embedded_panic_header *panic_info;
void (*PE_kputc)(char c);
void (*PE_putc)(char c);
int (*PE_poll_input)(unsigned int options, char *c);
void (*PE_arm_debug_panic_hook)(const char *str);
unsigned int disable_serial_output = 0;

static timebase_callback_func tb_cb;

/* Console = RAM ring at kernel VA 0x8fff1000 (phys 0x4fff1000); write position in mailbox word 30. Every char is cleaned
 * to DRAM so that the text survives a hang + warm reset; the loader prints the tail of it on the next boot. */
#define O5_LOG_VA 0x8fff1000u
#define O5_LOG_SZ 0x8000u
static void o5_putc(char c)
{
	volatile unsigned *pos = (volatile unsigned *)0x8fff0078u;
	volatile char *log = (volatile char *)O5_LOG_VA;
	unsigned p = *pos;
	volatile char *at = log + (p % O5_LOG_SZ);
	*at = c;
	*pos = p + 1;
	__asm__ volatile("mcr p15, 0, %0, c7, c10, 1\n\tmcr p15, 0, %1, c7, c10, 1\n\tdsb" :: "r"(at), "r"(pos) : "memory");
}
int serial_init(void) { return 1; }
void serial_putc(char c) { o5_putc(c); }
int serial_getc(void) { return -1; }

static int o5_poll_input(unsigned int options, char *c) { (void)options; (void)c; return -1; }

void PE_init_platform(boolean_t vm_initialized, void *args)
{
	boot_args *ba = (boot_args *)args;

	if (vm_initialized) {
		extern void o5_irq_init(void);
		o5_irq_init();
	}
	if (PE_state.initialized == FALSE) {
		PE_state.initialized = TRUE;
		PE_state.bootArgs = ba;
		PE_state.deviceTreeHead = ba->deviceTreeP;      /* virtual address, set by the loader */
		PE_state.video.v_baseAddr = ba->Video.v_baseAddr;
		PE_state.video.v_rowBytes = ba->Video.v_rowBytes;
		PE_state.video.v_width = ba->Video.v_width;
		PE_state.video.v_height = ba->Video.v_height;
		PE_state.video.v_depth = (ba->Video.v_depth >> kBootVideoDepthDepthShift) & kBootVideoDepthMask;
		PE_state.video.v_rotate = (ba->Video.v_depth >> kBootVideoDepthRotateShift) & kBootVideoDepthMask;
		PE_state.video.v_scale = ((ba->Video.v_depth >> kBootVideoDepthScaleShift) & kBootVideoDepthMask) + 1;
		PE_state.video.v_display = ba->Video.v_display;
	}
	if (!vm_initialized)
		DTInit(PE_state.deviceTreeHead);
	PE_kputc = o5_putc;
	PE_putc = o5_putc;
	PE_poll_input = o5_poll_input;
	gPEClockFrequencyInfo.timebase_frequency_hz = 24000000;   /* MCT / generic timer, 24 MHz */
	gPEClockFrequencyInfo.bus_clock_rate_hz = 24000000;
	gPEClockFrequencyInfo.cpu_clock_rate_hz = 1400000000;
}
void PE_init_kprintf(boolean_t vm_initialized) { (void)vm_initialized; PE_kputc = o5_putc; disable_serial_output = 0; }
extern int disableConsoleOutput;
void PE_init_printf(boolean_t vm_initialized) { (void)vm_initialized; PE_putc = o5_putc; disableConsoleOutput = 0; }
extern void ml_init_max_cpus(unsigned int);
/* IOKit's CPU driver normally calls this; without it ml_get_max_cpus() (used by commpage_populate) blocks forever. */
extern void IOLibInit(void);
extern void OSlibkernInit(void);
#define O5M(n) (*(volatile uint32_t *)(0x8fff0000u + 4u * 42u) = (n))
/* Real StartIOKit() does IOLibInit() + OSlibkernInit() (OSSymbol pool, static C++ ctors); bsd_init needs them. */
void PE_init_iokit(void) {
    ml_init_max_cpus(1);
    O5M(0x100); IOLibInit();
    O5M(0x101); OSlibkernInit();
    O5M(0x102);
}
void PE_register_timebase_callback(timebase_callback_func cb) { tb_cb = cb; }
uint32_t PE_i_can_has_debugger(uint32_t *mode) { if (mode) *mode = 0; return 1; }
uint32_t PE_get_offset_into_panic_region(char *loc) { return (uint32_t)((vm_offset_t)loc - gPanicBase); }
void PE_init_panicheader(void) { }
void PE_update_panicheader_nestedpanic(void) { }
void PE_sync_panic_buffers(void) { }
void PE_save_buffer_to_vram(unsigned char *buf, unsigned int *size) { (void)buf; if (size) *size = 0; }
int PE_consistent_debug_inherit(void) { return 0; }
int PE_current_console(PE_Video *info) { *info = PE_state.video; return 0; }
void PE_create_console(void) { }
int PE_initialize_console(PE_Video *newInfo, int op) { (void)op; if (newInfo) PE_state.video = *newInfo; return 0; }
void PE_display_icon(unsigned int flags, const char *name) { (void)flags; (void)name; }
