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
    b = "\t// set SCTLR\n\tmrc\t\tp15, 0, r11, c1, c0, 0\t\t\t\t// read  system control\n"
    assert s.count(b) == 1, 'start.s SCTLR anchor'
    s = s.replace(b, '\t// o5 marker B: page tables ready, enabling MMU (green)\n' + mark(32, 0x0000ff00) + b)
    open(p, 'w').write(s)
    print('start.s patched: markers A (red) and B (green)')

if __name__ == '__main__':
    patch_locore()
    patch_start()
