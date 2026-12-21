#!/usr/bin/env python3
"""Idempotent source patches applied to the pristine xnu checkout before the build."""
import os, re, sys
SRC = os.path.abspath(os.environ.get('WORK', 'work')) + '/src/xnu'

def patch_locore():
    p = SRC + '/osfmk/arm/locore.s'
    s = open(p).read()
    if 'o5_irq_dispatch' in s:
        print('locore.s already patched'); return
    old = """	ldr		r0, [r4, INTERRUPT_TARGET]
	ldr		r1, [r4, INTERRUPT_REFCON]
	ldr		r2, [r4, INTERRUPT_NUB]
	ldr		r3, [r4, INTERRUPT_SOURCE]
	ldr		r5, [r4, INTERRUPT_HANDLER]			//  Call second level exception handler
	blx		r5
"""
    new = """	bl		EXT(o5_irq_dispatch)				// Exynos3475: GICv2 ack + dispatch (platform/exynos3475/irq.c)
"""
    assert s.count(old) == 1, 'fleh_irq_handler block not found exactly once'
    open(p, 'w').write(s.replace(old, new))
    print('locore.s patched: fleh_irq_handler -> o5_irq_dispatch')

def mark(row0, color):
    # 24 rows x 720 px of solid colour at framebuffer row0; uses r12,r2,r3 only (all dead at the insertion points)
    base = 0x57c18000 + row0 * 2880
    return ('\tmovw\tr12, #0x%04x\n\tmovt\tr12, #0x%04x\n\tmovw\tr2, #0x%04x\n\tmovt\tr2, #0x%04x\n'
            '\tmovw\tr3, #%d\n9999:\tstr\tr2, [r12], #4\n\tsubs\tr3, r3, #1\n\tbne\t9999b\n'
            % (base & 0xffff, base >> 16, color & 0xffff, color >> 16, 720 * 24))

MBOX_PHYS = 0x4fff0000   # RAM mailbox (survives a warm reset; the loader prints it on the next boot)
MBOX_VIRT = 0x8fff0000

def _mov32(reg, v):
    return '\tmovw\t%s, #0x%04x\n\tmovt\t%s, #0x%04x\n' % (reg, v & 0xffff, reg, v >> 16)

def mbox_phys(slot, val):          # MMU off: caches are off too, plain stores reach DRAM. Clobbers r12, r2
    return _mov32('r12', MBOX_PHYS + 4 * slot) + _mov32('r2', val) + '\tstr\tr2, [r12]\n'

def mbox_virt(slot, val):          # MMU on, kernel map: write + clean the line to DRAM. Clobbers r12, r2
    return (_mov32('r12', MBOX_VIRT + 4 * slot) + _mov32('r2', 0xA5000000 | val) +
            '\tstr\tr2, [r12]\n\tmcr\tp15, 0, r12, c7, c10, 1\n\tdsb\n')

def patch_exceptions():
    p = SRC + '/osfmk/arm/locore.s'
    s = open(p).read()
    if 'o5 exc log' in s:
        print('exception logging already patched'); return
    kinds = {'reset': 1, 'undef': 2, 'prefabt': 3, 'dataabt': 4, 'addrexc': 5}
    def log(kind):
        return ('\t// o5 exc log: record the fault in the RAM mailbox and hang\n' + _mov32('r12', MBOX_VIRT + 128) +
                '\tmov\tr11, #%d\n\tstr\tr11, [r12, #0]\n\tstr\tlr, [r12, #4]\n\tmrs\tr11, spsr\n\tstr\tr11, [r12, #8]\n'
                '\tmrc\tp15, 0, r11, c5, c0, 0\n\tstr\tr11, [r12, #12]\n\tmrc\tp15, 0, r11, c6, c0, 0\n\tstr\tr11, [r12, #16]\n'
                '\tmrc\tp15, 0, r11, c5, c0, 1\n\tstr\tr11, [r12, #20]\n\tmrc\tp15, 0, r11, c6, c0, 2\n\tstr\tr11, [r12, #24]\n'
                '\tstr\tsp, [r12, #28]\n\tmcr\tp15, 0, r12, c7, c10, 1\n\tdsb\n9996:\tb\t9996b\n' % kind)
    rx = re.compile(r'(LEXT\(fleh_(reset|undef|prefabt|dataabt|addrexc)\)[ \t]*\n)')
    n = [0]
    def rep(m):
        n[0] += 1
        return m.group(1) + log(kinds[m.group(2)])
    s = rx.sub(rep, s)
    assert n[0] == 5, 'expected 5 fleh_* labels, got %d' % n[0]
    open(p, 'w').write(s)
    print('locore.s: exception logging into RAM mailbox')

def patch_start():
    p = SRC + '/osfmk/arm/start.s'
    s = open(p).read()
    if 'o5 marker' in s:
        print('start.s already patched'); return
    a = "LEXT(_start)\n\t// r0 has the boot-args pointer \n\t// r1 set to zero\n\tmov\t\tr1, #0\n"
    assert s.count(a) == 1, 'start.s _start anchor'
    s = s.replace(a, a + '\t// o5 marker A: _start reached (red)\n' + mark(0, 0x00ff0000) + mbox_phys(0, 0x4f354c47) + mbox_phys(1, 0xA0))
    b = "\t// set SCTLR\n\tmrc\t\tp15, 0, r11, c1, c0, 0\t\t\t\t// read  system control\n"
    assert s.count(b) == 1, 'start.s SCTLR anchor'
    s = s.replace(b, '\t// o5 marker B: page tables ready, enabling MMU (green)\n' + mark(32, 0x0000ff00) + mbox_phys(2, 0xB0) + b)
    import re as _re
    rx = _re.compile(r'(\tisb[^\n]*// before moving on\n)(\n#if __ARM_VFP__)')
    assert len(rx.findall(s)) == 1, 'start.s post-MMU anchor'
    mc = mbox_virt(3, 0xC0)
    s = rx.sub(lambda m: m.group(1) + mc + m.group(2), s)
    open(p, 'w').write(s)
    print('start.s patched: markers A (red) and B (green)')

def patch_arm_init():
    p = SRC + '/osfmk/arm/arm_init.c'
    s = open(p).read()
    if 'o5_stage' in s:
        print('arm_init.c already patched'); return
    helper = '''
/* o5: progress log in the RAM mailbox (kernel VA 0x8fff0000 = phys 0x4fff0000); the loader prints it after a reset. */
static inline void o5_stage(unsigned n)
{
	volatile unsigned *m = (volatile unsigned *)0x8fff0000u + 4 + n;
	*m = 0xA5000000u | n;
	__asm__ volatile("mcr p15, 0, %0, c7, c10, 1\\n\\tdsb" :: "r"(m) : "memory");
}
'''
    i = s.index('\narm_init(')
    j = s.rfind('\n\n', 0, i)
    s = s[:j] + '\n' + helper + s[j:]
    pts = [("\tBootArgs = &const_boot_args;\n", 2), ("\tcpu_data_init(&BootCpuData);\n", 3),
           ("\tPE_init_platform(FALSE, args);\t/* Get platform expert set up */\n", 4), ("\tml_parse_cpu_topology();\n", 5),
           ("\tthread_bootstrap();\n", 6), ("\tcpu_bootstrap();\n", 7), ("\trtclock_early_init();\n", 8),
           ("\tkernel_early_bootstrap();\n", 9), ("\tprocessor_bootstrap();\n", 11)]
    for a, n in pts:
        assert s.count(a) == 1, 'arm_init anchor ' + a
        s = s.replace(a, a + '\to5_stage(%d);\n' % n)
    for a, n in [("\tpanic_init();\n", 14), ("\tPE_init_kprintf(FALSE);\n", 15), ("\tPE_create_console();\n", 16),
                 ("\tPE_init_printf(FALSE);\n", 17), ("\tcpu_machine_idle_init(TRUE);\n", 18),
                 ("\tPE_init_platform(TRUE, &BootCpuData);\n", 19), ("\tfiq_context_init(TRUE);\n", 20),
                 ("\t__stack_chk_guard &= ~(0xFFULL << 8);\n", 21)]:
        assert s.count(a) >= 1, 'arm_init anchor ' + a
        s = s.replace(a, a + '\to5_stage(%d);\n' % n, 1)   # first occurrence = inside arm_init()
    a = "\tarm_vm_init(xmaxmem, args);\n"
    assert s.count(a) == 1
    s = s.replace(a, '\to5_stage(12);\n' + a + '\to5_stage(13);\n')
    open(p, 'w').write(s)
    print('arm_init.c patched: progress bar stages 2..13')

def patch_vm_init():
    """Our kernel has no __PRELINK_TEXT: segPRELINKTEXTB would be 0 and arm_vm_prot_init() then marks
    [0, end_kern) -- i.e. the whole kernel text -- non-executable (prefetch abort, IFSR 0xd). Place the
    (empty) prelink segments at end_kern instead."""
    p = SRC + '/osfmk/arm/arm_vm_init.c'
    s = open(p).read()
    if 'o5 no prelink' in s:
        print('arm_vm_init.c already patched'); return
    a = "\tend_kern = round_page(getlastaddr());   /* Force end to next page */\n"
    assert s.count(a) == 1, 'arm_vm_init anchor'
    s = s.replace(a, a + "\t/* o5 no prelink */\n\tif (segPRELINKTEXTB == 0) { segPRELINKTEXTB = end_kern; segSizePRELINKTEXT = 0; }\n"
                  "\tif (segPRELINKINFOB == 0) { segPRELINKINFOB = end_kern; segSizePRELINKINFO = 0; }\n")
    helper = '''
static inline void o5_stage(unsigned n)
{
	volatile unsigned *m = (volatile unsigned *)0x8fff0000u + 4 + n;
	*m = 0xA5000000u | n;
	__asm__ volatile("mcr p15, 0, %0, c7, c10, 1\\n\\tdsb" :: "r"(m) : "memory");
}
'''
    i = s.index('\narm_vm_init(')
    j = s.rfind('\n\n', 0, i)
    s = s[:j] + '\n' + helper + s[j:]
    for a, n in [("\tpmap_bootstrap((gVirtBase+MEM_SIZE_MAX+0x3FFFFF) & 0xFFC00000);\n", 22),
                 ("\tarm_vm_prot_init(args);\n", 23), ("\tfirst_avail = avail_start;\n", 24)]:
        assert s.count(a) == 1, 'arm_vm_init anchor ' + a
        s = s.replace(a, a + '\to5_stage(%d);\n' % n)
    open(p, 'w').write(s)
    print('arm_vm_init.c: empty prelink segments placed at end_kern')

def patch_cpu():
    """cpu_machine_idle_init(TRUE) copies the low reset vectors into the first DRAM page through an
    ml_io_map() device mapping; on this SoC that write raises an asynchronous external abort (seen inside
    memmove, DFSR 0xc06). The copy is only needed for sleep / secondary-CPU reset, so skip it for now."""
    p = SRC + '/osfmk/arm/cpu.c'
    s = open(p).read()
    if 'o5 skip low vectors' in s:
        print('cpu.c already patched'); return
    a1 = s.index('\t\tLowExceptionVectorsAddr = (void *)ml_io_map(')
    b1 = s.index('\t\tstart_cpu_paddr = ', a1)
    s = s[:a1] + '#if 0 /* o5 skip low vectors */\n' + s[a1:b1] + '#endif\n' + s[b1:]
    a2 = s.index('\t\tBootArgs_paddr = (unsigned int *)ml_static_vtop', b1)
    b2 = s.index('\t\tresume_idle_cpu_paddr = ', a2)
    s = s[:a2] + '#if 0 /* o5 skip reset-handler data */\n' + s[a2:b2] + '#endif\n' + s[b2:]
    a = '\tif (cpu_data_ptr == &BootCpuData) {\n\t\tbcopy(((const void *)running_signature)'
    assert s.count(a) == 1, 'cpu.c running_signature anchor'
    s = s.replace(a, '\tif (cpu_data_ptr == &BootCpuData && LowExceptionVectorsAddr) {\n\t\tbcopy(((const void *)running_signature)')
    open(p, 'w').write(s)
    print('cpu.c: low-vector copy skipped')

def patch_console_startup():
    """printf/panic output -> serial ops -> serial_putc (our RAM ring); kernel_bootstrap_log -> mailbox slot 31."""
    p = SRC + '/osfmk/console/serial_console.c'
    s = open(p).read()
    if 'o5 serial default' not in s:
        a = 'uint32_t cons_ops_index = VC_CONS_OPS;'
        assert s.count(a) == 1, 'cons_ops_index anchor'
        s = s.replace(a, 'uint32_t cons_ops_index = 0; /* o5 serial default (0 = SERIAL_CONS_OPS) */')
        open(p, 'w').write(s)
        print('serial_console.c: default console = serial ops')
    p = SRC + '/osfmk/kern/startup.c'
    s = open(p).read()
    if 'o5 klog' not in s:
        a = '\tkernel_debug_string_early(message);\n}'
        assert s.count(a) >= 1, 'startup.c klog anchor'
        i = s.index('kernel_bootstrap_log(const char *message)')   # first helper only
        j = s.index(a, i)
        s = s[:j] + ('\t{ /* o5 klog */ volatile unsigned *o5m = (volatile unsigned *)0x8fff0000u + 31; *o5m = (unsigned)message;\n'
                      '\t  __asm__ volatile("mcr p15, 0, %0, c7, c10, 1\\n\\tdsb" :: "r"(o5m) : "memory"); }\n' + a) + s[j + len(a):]
        macro = ('#define O5_MARK(n) do { volatile unsigned *o5mm = (volatile unsigned *)0x8fff0000u + 42; *o5mm = (n); \\\n'
                 '\t__asm__ volatile("mcr p15, 0, %0, c7, c10, 1\\n\\tdsb" :: "r"(o5mm) : "memory"); } while (0)\n')
        hook = 'static inline void\nkernel_bootstrap_log(const char *message)'
        assert s.count(hook) == 1
        s = s.replace(hook, macro + hook)
        for a, repl in [('\t(void) spllo();\t\t/* Allow interruptions */\n', '\tO5_MARK(1);\n%s\tO5_MARK(2);\n'),
                        ('\tvm_shared_region_init();\n', '%s\tO5_MARK(3);\n'),
                        ('\tvm_commpage_init();\n', '%s\tO5_MARK(4);\n'),
                        ('\tvm_commpage_text_init();\n', '%s\tO5_MARK(5);\n')]:
            k = s.index('kernel_bootstrap_thread(void)')
            j = s.index(a, k)
            s = s[:j] + (repl % a) + s[j + len(a):]
        open(p, 'w').write(s)
        print('startup.c: kernel_bootstrap_log -> mailbox slot 31')

def patch_panic_commpage():
    """Mailbox hooks: panic() format/caller/args (slots 44..48, spin flag 49); commpage_populate progress marks (slot 42)."""
    p = SRC + '/osfmk/kern/debug.c'
    s = open(p).read()
    if 'o5 panic' not in s:
        a = '\t\t\t*ctx, uint64_t panic_options_mask, unsigned long panic_caller)\n{\n'
        assert s.count(a) == 1, 'panic_trap_to_debugger anchor'
        hook = ('\t{ /* o5 panic */ volatile unsigned *o5p = (volatile unsigned *)0x8fff0000u; char *o5a = panic_args ? *(char **)panic_args : (char *)0;\n'
                '\t  o5p[44] = (unsigned)panic_format_str; o5p[45] = (unsigned)panic_caller;\n'
                '\t  if (o5a) { o5p[46] = ((unsigned *)o5a)[0]; o5p[47] = ((unsigned *)o5a)[1]; o5p[48] = ((unsigned *)o5a)[2]; }\n'
                '\t  __asm__ volatile("mcr p15, 0, %0, c7, c10, 1\\n\\tmcr p15, 0, %1, c7, c10, 1\\n\\tdsb" :: "r"(o5p + 44), "r"(o5p + 48) : "memory"); }\n')
        s = s.replace(a, a + hook)
        b = 'panic_spin_forever()\n{\n'
        assert s.count(b) == 1, 'panic_spin_forever anchor'
        s = s.replace(b, b + '\t{ volatile unsigned *o5q = (volatile unsigned *)0x8fff0000u + 49; *o5q = 0xDEAD0001u;\n'
                      '\t  __asm__ volatile("mcr p15, 0, %0, c7, c10, 1\\n\\tdsb" :: "r"(o5q) : "memory"); }\n')
        open(p, 'w').write(s)
        print('debug.c: panic hook -> mailbox 44..49')
    p = SRC + '/osfmk/arm/commpage/commpage.c'
    s = open(p).read()
    if 'O5_MARK' not in s:
        macro = ('#define O5_MARK(n) do { volatile unsigned *o5mm = (volatile unsigned *)0x8fff0000u + 42; *o5mm = (n); \\\n'
                 '\t__asm__ volatile("mcr p15, 0, %0, c7, c10, 1\\n\\tdsb" :: "r"(o5mm) : "memory"); } while (0)\n')
        hook = 'void\ncommpage_populate(\n\tvoid)\n{'
        assert s.count(hook) == 1, 'commpage_populate anchor'
        s = s.replace(hook, macro + hook)
        for a, n in [('\tsharedpage_rw_addr = pmap_create_sharedpage();\n', 10), ('\tcommpage_init_cpu_capabilities();\n', 11),
                     ('\tcommpage_set_timestamp(0, 0, 0, 0, 0);\n', 12), ('\tcpufamily = cpuid_get_cpufamily();\n', 13),
                     ('\tcommpage_update_timebase();\n', 14),
                     ('\tclock_get_boottime_microtime(&secs, &microsecs);\n', 15),
                     ('\tcommpage_update_kdebug_state();\n', 16)]:
            k = s.index('commpage_populate(\n')
            assert s.count(a) >= 1, 'commpage anchor ' + a
            j = s.index(a, k)
            s = s[:j + len(a)] + '\tO5_MARK(%d);\n' % n + s[j + len(a):]
        open(p, 'w').write(s)
        print('commpage.c: progress marks 10..16')

def patch_thread_marks():
    """More O5_MARKs (slot 42) in kernel_bootstrap_thread: past the commpage up to vm_pageout."""
    p = SRC + '/osfmk/kern/startup.c'
    s = open(p).read()
    if 'O5_MARK(30)' in s:
        print('thread marks already patched'); return
    k = s.index('kernel_bootstrap_thread(void)')
    for a, before, after in [('\tvm_set_restrictions();\n', None, 29), ('\tbsd_init();\n', 30, 31),
                             ('\tOSKextRemoveKextBootstrap();\n', None, 32), ('\tvm_pageout();\n', 33, None)]:
        j = s.index(a, k)
        rep = ('\tO5_MARK(%d);\n' % before if before else '') + a + ('\tO5_MARK(%d);\n' % after if after else '')
        s = s[:j] + rep + s[j + len(a):]
    open(p, 'w').write(s)
    print('startup.c: thread marks 29..33')

def patch_iolib():
    """IOLib.cpp does not compile (proc_name undeclared), so IOLibInit/IOLockGroup were stubbed and
    OSlibkernInit hit lck_grp_reference(NULL). Declare proc_name."""
    p = SRC + '/iokit/Kernel/IOLib.cpp'
    s = open(p).read()
    if 'o5 proc_name' in s:
        print('IOLib.cpp already patched'); return
    a = '#include <console/serial_protos.h>\n'
    assert a in s
    s = s.replace(a, a + 'extern "C" void proc_name(int pid, char * buf, int size); /* o5 proc_name */\n', 1)
    open(p, 'w').write(s)
    print('IOLib.cpp patched')

def patch_ossymbol():
    """Static C++ ctors call OSSymbol::withCString before the OSSymbol metaclass initializer has created the
    pool (NULL deref in withCString). Make the pool lazily created and initialize() idempotent."""
    p = SRC + '/libkern/c++/OSSymbol.cpp'
    s = open(p).read()
    if 'o5 lazy pool' in s:
        print('OSSymbol.cpp already patched'); return
    a = 'void OSSymbol::initialize()\n{\n'
    assert a in s
    s = s.replace(a, a + '    if (pool) return; /* o5 lazy pool */\n', 1)
    for sig in ('const OSSymbol *OSSymbol::withCString(const char *cString)\n{\n',
                'const OSSymbol *OSSymbol::withCStringNoCopy(const char *cString)\n{\n'):
        assert sig in s
        s = s.replace(sig, sig + '    if (!pool) OSSymbol::initialize(); /* o5 lazy pool */\n', 1)
    open(p, 'w').write(s)
    print('OSSymbol.cpp patched')

if __name__ == '__main__':
    patch_locore()
    patch_exceptions()
    patch_start()
    patch_arm_init()
    patch_vm_init()
    patch_cpu()
    patch_console_startup()
    patch_panic_commpage()
    patch_thread_marks()
    patch_iolib()
    patch_ossymbol()
