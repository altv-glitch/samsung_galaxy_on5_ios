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

def patch_start():
    p = SRC + '/osfmk/arm/start.s'
    s = open(p).read()
    if 'o5 marker' in s:
        print('start.s already patched'); return
    a = "LEXT(_start)\n\t// r0 has the boot-args pointer \n\t// r1 set to zero\n\tmov\t\tr1, #0\n"
    assert s.count(a) == 1, 'start.s _start anchor'
    s = s.replace(a, a + '\t// o5 marker A: _start reached (red)\n' + mark(0, 0x00ff0000))
    # map the S-Boot framebuffer (phys 0x57c00000, 1 MB section) at VA 0xC0000000 so later stages can draw after the MMU is on
    fbmap = ('\t// o5: extra L1 section for the framebuffer at VA 0xC0000000\n'
             '\tmovw\tr12, #0x3000\n\tadd\tr12, r4, r12\n\tmovw\tr2, #0x0412\n\tmovt\tr2, #0x57c0\n'
             '\tstr\tr2, [r12]\n\tmcr\tp15, 0, r12, c7, c10, 1\n\tdsb\n')
    b = "\t// set SCTLR\n\tmrc\t\tp15, 0, r11, c1, c0, 0\t\t\t\t// read  system control\n"
    assert s.count(b) == 1, 'start.s SCTLR anchor'
    s = s.replace(b, '\t// o5 marker B: page tables ready, enabling MMU (green)\n' + mark(32, 0x0000ff00) + fbmap + b)
    import re as _re
    rx = _re.compile(r'(\tisb[^\n]*// before moving on\n)(\n#if __ARM_VFP__)')
    assert len(rx.findall(s)) == 1, 'start.s post-MMU anchor'
    # marker C: first instructions with the MMU on, drawn through the new VA mapping (blue bar, 24x24 px at row 64)
    mc = ('\t// o5 marker C: MMU is on (blue 24x24 block at row 64)\n'
          '\tmovw\tr12, #0x%04x\n\tmovt\tr12, #0x%04x\n\tmovw\tr2, #0x00ff\n\tmovt\tr2, #0x0000\n'
          '\tmov\tr3, #24\n9998:\tmov\tr1, #24\n\tmov\tr5, r12\n9997:\tstr\tr2, [r5], #4\n\tsubs\tr1, r1, #1\n\tbne\t9997b\n'
          '\tadd\tr12, r12, #2880\n\tsubs\tr3, r3, #1\n\tbne\t9998b\n'
          % ((0xC0018000 + 64 * 2880) & 0xffff, (0xC0018000 + 64 * 2880) >> 16))
    s = rx.sub(lambda m: m.group(1) + mc + m.group(2), s)
    open(p, 'w').write(s)
    print('start.s patched: markers A (red) and B (green)')

def patch_arm_init():
    p = SRC + '/osfmk/arm/arm_init.c'
    s = open(p).read()
    if 'o5_stage' in s:
        print('arm_init.c already patched'); return
    helper = '''
/* o5: progress bar on the S-Boot framebuffer (VA 0xC0000000 maps phys 0x57c00000, see start.s patch). Bar n is 24*n px wide. */
static inline void o5_stage(unsigned n)
{
	volatile unsigned *fb = (volatile unsigned *)(0xC0018000u + 96u * 2880u);
	for (unsigned y = 0; y < 24; y++)
		for (unsigned x = 0; x < 24 * n; x++)
			fb[y * 720 + x] = 0x00ffff00u;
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
    a = "\tarm_vm_init(xmaxmem, args);\n"
    assert s.count(a) == 1
    s = s.replace(a, '\to5_stage(12);\n' + a + '\to5_stage(13);\n')
    open(p, 'w').write(s)
    print('arm_init.c patched: progress bar stages 2..13')

if __name__ == '__main__':
    patch_locore()
    patch_start()
    patch_arm_init()
