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

if __name__ == '__main__':
    patch_locore()
