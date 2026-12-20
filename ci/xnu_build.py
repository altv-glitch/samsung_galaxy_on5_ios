#!/usr/bin/env python3
"""Generate headers + compile XNU (xnu-4570.71.2, 32-bit ARM) for armv7 on a Linux host.

Stages (python3 ci/xnu_build.py <stage>...  or `all`):
  options   run Apple's config tool -> option headers + CONFIG_DEFINES (defs.rsp / defs2.rsp)
  gen       MIG headers/sources, assym.s, syscall tables, version.h/.c, stubs
  compile   compile every C/C++/asm file of the kernel (census; never fails the job)
Env: WORK (default ./work). Needs: clang, bison, flex, tcsh, perl, python3, `ci/bootstrap_tools.sh` already run.
"""
import concurrent.futures as cf
import os
import re
import shutil
import subprocess
import sys
import json

WORK = os.path.abspath(os.environ.get('WORK', 'work'))
SRC = WORK + '/src/xnu'
B = WORK + '/xnubuild'
GEN = B + '/gen'
GINT = B + '/gen_int'
MIGCOM = WORK + '/tools/migcom'
LOGS = B + '/logs'
ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
COMPS = ['osfmk', 'bsd', 'libkern', 'iokit', 'pexpert', 'security', 'libsa']


def sh(cmd, cwd=None, env=None, check=True, inp=None, quiet=False):
    r = subprocess.run(cmd, cwd=cwd, env=env, input=inp, capture_output=True, text=True)
    if check and r.returncode:
        sys.stderr.write('FAILED: %s\n%s\n%s\n' % (' '.join(cmd)[:300], r.stdout[-2000:], r.stderr[-3000:]))
        raise SystemExit(1)
    return r


def read(p):
    with open(p, errors='replace') as f:
        return f.read()


# ---------------------------------------------------------------- options
def stage_options():
    os.makedirs(LOGS, exist_ok=True)
    for c in COMPS:
        out = '%s/%s/RELEASE_ARM' % (B, c)
        os.makedirs(out, exist_ok=True)
        env = dict(os.environ, OBJROOT=B, SRCROOT=SRC, SOURCE='%s/%s/conf' % (SRC, c))
        r = sh([SRC + '/SETUP/config/doconf', '-c', '-cpu', 'arm', '-soc', 'S7002', '-d', out,
                '-s', '%s/%s/conf' % (SRC, c), '-m', SRC + '/config', 'RELEASE'],
               cwd='%s/%s/conf' % (SRC, c), env=env, check=False)
        print('doconf %-9s -> %d files %s' % (c, len(os.listdir(out)), '' if r.returncode == 0 else '(rc=%d)' % r.returncode))
    mk = read(B + '/osfmk/RELEASE_ARM/Makefile')
    line = [l for l in mk.split('\n') if l.startswith('export CONFIG_DEFINES = ')][0]
    toks = line.split('= ', 1)[1].split()
    open(B + '/defs.rsp', 'w').write('\n'.join(toks) + '\n')
    have = set(re.match(r'-D([A-Za-z0-9_]+)', t).group(1) for t in toks if t.startswith('-D'))
    extra = {}
    for c in COMPS:
        d = '%s/%s/RELEASE_ARM' % (B, c)
        for f in sorted(os.listdir(d)):
            if not f.endswith('.h'):
                continue
            for l in read(d + '/' + f).split('\n'):
                m = re.match(r'#define\s+([A-Za-z0-9_]+)\s+(.+)$', l.strip())
                if m and m.group(1) not in have and m.group(1) not in extra:
                    extra[m.group(1)] = m.group(2).strip()
    with open(B + '/defs2.rsp', 'w') as o:
        for k, v in sorted(extra.items()):
            o.write('-D%s=%s\n' % (k, v if v.replace('"', '').strip() else '1'))
    print('defs.rsp %d tokens, defs2.rsp %d tokens' % (len(toks), len(extra)))


# ---------------------------------------------------------------- compile flags
def resource_dir():
    return sh(['clang', '-print-resource-dir']).stdout.strip()


def base_flags(cxx=False, internal=True):
    f = ['@%s/defs.rsp' % B, '@%s/defs2.rsp' % B,
         '-target', 'armv7-apple-ios10.0', '-marm', '-mcpu=cortex-a7', '-mfpu=neon-vfpv4',
         '-nostdinc', '-isystem', resource_dir() + '/include', '-ffreestanding', '-fno-builtin', '-fno-common',
         '-fno-stack-protector', '-fblocks', '-O1', '-w',
         '-DAPPLE', '-DKERNEL', '-DKERNEL_PRIVATE', '-DXNU_KERNEL_PRIVATE', '-DMACH_KERNEL', '-DPRIVATE',
         '-D__MACHO__=1', '-DARM', '-D__ARM__', '-DARM_BOARD_CONFIG_S7002', '-DCONFIG_EMBEDDED', '-DNO_KDEBUG',
         '-I%s/osfmk/RELEASE_ARM' % B]
    if internal:
        f.append('-I' + GINT)
    f += ['-I.', '-Iosfmk', '-Ibsd', '-Ilibkern', '-Iiokit', '-Ipexpert', '-Isecurity', '-Isan', '-Ilibsa',
          '-IEXTERNAL_HEADERS', '-I' + GEN, '-idirafter', 'osfmk/libsa']
    if cxx:
        f += ['-std=gnu++11', '-fno-exceptions', '-fno-rtti', '-fapple-kext',
              '-DIOKIT_KERNEL_PRIVATE', '-DLIBKERN_KERNEL_PRIVATE']
    else:
        f += ['-std=gnu11']
    return f


def flags_for(path):
    """Per-file flags, mirroring the per-component flags of the Apple Makefiles."""
    cxx = path.endswith('.cpp')
    exported = path.startswith(('iokit/', 'libkern/'))     # these use the EXPORTED header flavour
    f = base_flags(cxx=cxx, internal=not exported)
    if path.startswith('osfmk/') or 'platform/exynos3475' in path:
        f.append('-DMACH_KERNEL_PRIVATE')
    if path in ('bsd/conf/param.c', 'bsd/dev/unix_startup.c'):
        f.append('-DNMBCLUSTERS=((1024*256)/2048)')
    if path.startswith(('bsd/', 'security/')) or '/bsdgen/' in path:
        f += ['-include', GEN + '/bsd_prelude.h']
        f += ['-include', 'meta_features.h', '-DDRIVER_PRIVATE', '-DBSD_KERNEL_PRIVATE', '-DLP64_DEBUG=0',
              '-D_KERNEL_BUILD', '-DKERNEL_BUILD', '-DBSD_BUILD']
    if '/mig_src/' in path:
        f += ['-DMACH_KERNEL_PRIVATE'] + ['-I' + d for d in (GINT + '/mach', GINT + '/device', GEN + '/mach', GEN + '/device')]
        f += ['-I%s/%s' % (GEN, d) for d in ('UserNotification', 'atm', 'gssd', 'kextd', 'lockd')]
        f += ['-include', GEN + '/mig_prelude.h']
    if path.endswith('.cpp') and exported:
        f += ['-include', GEN + '/cxx_prelude.h']
    return f


# ---------------------------------------------------------------- gen
def mig_lists():
    mk = read(SRC + '/osfmk/mach/Makefile')

    def lst(var):
        m = re.search(r'^' + var + r'\s*=\s*((?:.*\\\n)*.*)$', mk, re.M)
        return [w for w in m.group(1).replace('\\\n', ' ').split() if w.endswith(('.h', '.c'))]
    return dict(UU=[h[:-2] for h in lst('MIG_UUHDRS')], US=[h[:-9] for h in lst('MIG_USHDRS')],
                KU=[h[:-2] for h in lst('MIG_KUHDRS')], KS=[h[:-9] for h in lst('MIG_KSHDRS')],
                KUSRC=[h[:-7] for h in lst('MIG_KUSRC')], KSSRC=[h[:-9] for h in lst('MIG_KSSRC')])


MIG_CPP = ['clang', '-E', '-x', 'c', '-D__MACH30__', '-DAPPLE', '-DKERNEL', '-DKERNEL_PRIVATE', '-DXNU_KERNEL_PRIVATE',
           '-DPRIVATE', '-D__MACHO__=1', '-D__arm__', '-DARM', '-D__ARM__', '-DCONFIG_EMBEDDED']


def mig_run(defs, extra, args):
    cpp = MIG_CPP + ['@%s/defs.rsp' % B, '-I.', '-Iosfmk', '-Ibsd', '-IEXTERNAL_HEADERS', '-Ilibkern', '-nostdinc'] + extra + [defs]
    cp = subprocess.run(cpp, cwd=SRC, capture_output=True, text=True)
    if cp.returncode:
        return 'cpp: ' + cp.stderr[:100]
    mg = subprocess.run([MIGCOM] + args, input=cp.stdout, capture_output=True, text=True, cwd=SRC)
    if mg.returncode:
        return 'mig: ' + (mg.stdout + mg.stderr)[:120]
    return None


def gen_mig():
    L = mig_lists()
    print('MIG lists:', {k: len(v) for k, v in L.items()})
    for d in (GEN + '/mach', GEN + '/device', GINT + '/mach', GINT + '/device', GEN + '/mig_src'):
        shutil.rmtree(d, ignore_errors=True)      # stale flavours would shadow the real headers
        os.makedirs(d)
    NULL = '/dev/null'
    jobs, fails = 0, []
    for sub in ('mach', 'device'):
        dpath = '%s/osfmk/%s' % (SRC, sub)
        for f in sorted(os.listdir(dpath)):
            if not f.endswith('.defs'):
                continue
            n = f[:-5]
            defs = 'osfmk/%s/%s' % (sub, f)
            todo = []
            if n in L['UU']:
                todo.append(([], ['-novouchers', '-server', NULL, '-user', NULL, '-header', '%s/%s/%s.h' % (GEN, sub, n)]))
            if n in L['US']:
                todo.append(([], ['-novouchers', '-server', NULL, '-user', NULL, '-header', NULL, '-sheader', '%s/%s/%s_server.h' % (GEN, sub, n)]))
            if n in L['KU'] or n in L['KUSRC']:
                usr = '%s/mig_src/%s_user.c' % (GEN, n) if n in L['KUSRC'] else NULL
                todo.append((['-DMACH_KERNEL_PRIVATE', '-DKERNEL_USER=1'],
                             ['-novouchers', '-maxonstack', '1024', '-user', usr, '-header', '%s/%s/%s.h' % (GINT, sub, n),
                              '-server', NULL, '-sheader', NULL]))
            if (n in L['KS'] or n in L['KSSRC']) or (sub == 'device' and n == 'device'):
                srv = '%s/mig_src/%s_server.c' % (GEN, n)
                todo.append((['-DMACH_KERNEL_PRIVATE', '-DKERNEL_SERVER=1'],
                             ['-novouchers', '-user', NULL, '-header', NULL, '-server', srv, '-sheader', '%s/%s/%s_server.h' % (GINT, sub, n)]))
            for extra, args in todo:
                jobs += 1
                r = mig_run(defs, extra, args)
                if r:
                    fails.append('%s: %s' % (defs, r))
    # MIG interfaces that live outside osfmk/mach and osfmk/device
    for defs in ('osfmk/UserNotification/UNDReply.defs', 'osfmk/UserNotification/UNDRequest.defs',
                 'osfmk/atm/atm_notification.defs', 'osfmk/gssd/gssd_mach.defs', 'osfmk/kextd/kextd_mach.defs',
                 'osfmk/lockd/lockd_mach.defs'):
        d = os.path.basename(os.path.dirname(defs)); n = os.path.basename(defs)[:-5]
        os.makedirs('%s/%s' % (GEN, d), exist_ok=True)
        for extra, args in (
                (['-DMACH_KERNEL_PRIVATE', '-DKERNEL_USER=1'], ['-novouchers', '-maxonstack', '1024', '-user', '%s/mig_src/%s_user.c' % (GEN, n),
                                                                '-header', '%s/%s/%s.h' % (GEN, d, n), '-server', NULL, '-sheader', NULL]),
                (['-DMACH_KERNEL_PRIVATE', '-DKERNEL_SERVER=1'], ['-novouchers', '-user', NULL, '-header', NULL,
                                                                  '-server', '%s/mig_src/%s_server.c' % (GEN, n), '-sheader', '%s/%s/%s_server.h' % (GEN, d, n)])):
            jobs += 1
            r = mig_run(defs, extra, args)
            if r:
                fails.append('%s: %s' % (defs, r))
    for n in ('UNDReply', 'UNDRequest'):   # generated sources include <UserNotification/UNDReplyServer.h>
        for a, b in (('%s_server.h' % n, '%sServer.h' % n),):
            p = '%s/UserNotification/%s' % (GEN, b)
            if not os.path.exists(p):
                os.symlink(a, p)
    open(B + '/mig_fail.txt', 'w').write('\n'.join(fails) + '\n')
    print('MIG: %d jobs, %d failed' % (jobs, len(fails)))
    for l in fails[:10]:
        print('  ', l)


def gen_misc():
    # System/mach -> osfmk/mach  (some MIG headers include <System/mach/...>)
    os.makedirs(GEN + '/System', exist_ok=True)
    if not os.path.islink(GEN + '/System/mach'):
        os.symlink(SRC + '/osfmk/mach', GEN + '/System/mach')
    # stubs: referenced by commpage.c but not present in this tag
    for p in ('kern/remote_time.h', 'machine/machine_remote_time.h'):
        os.makedirs(os.path.dirname('%s/%s' % (GEN, p)), exist_ok=True)
        open('%s/%s' % (GEN, p), 'w').close()
    # clang rejects `*object = vm_object_template` because wired_page_count is const
    os.makedirs(GINT + '/vm', exist_ok=True)
    s = read(SRC + '/osfmk/vm/vm_object.h')
    s = re.sub(r'const unsigned int(\s+)wired_page_count', r'unsigned int\1wired_page_count', s)
    open(GINT + '/vm/vm_object.h', 'w').write(s)
    # config-generated pseudo-device headers
    open(GEN + '/loop.h', 'w').write('#define NLOOP 1\n')
    open(GEN + '/pty.h', 'w').write('#define NPTY 16\n')
    open(GEN + '/compat_43.h', 'w').write('')
    open(GEN + '/mig_prelude.h', 'w').write(
        '#include <mach/message.h>\n'
        'extern void mach_msg_destroy_from_kernel(mach_msg_header_t *);\n'
        'extern mach_msg_return_t mach_msg();\nextern void mig_deallocate(unsigned long, unsigned long);\n'
        'extern void *memchr(const void *, int, __SIZE_TYPE__);\n')
    open(GEN + '/bsd_prelude.h', 'w').write(
        '#define STATIC static\nvoid kmstartup(void);\n'
        '#ifndef MACH_KERNEL_PRIVATE\n'
        'struct pmap_statistics { int resident_count, resident_max, wired_count, device, device_peak, internal, internal_peak,'
        ' external, external_peak, reusable, reusable_peak; unsigned long long compressed __attribute__((aligned(8))),'
        ' compressed_peak __attribute__((aligned(8))), compressed_lifetime __attribute__((aligned(8))); };\n'
        'struct mpqueue_head; typedef struct mpqueue_head mpqueue_head_t;\n'
        '#endif\n'
        '#include <kern/simple_lock.h>\n'
        'typedef unsigned int ast_t;\n'
        '#define AST_KEVENT_RETURN_TO_KERNEL 0x0001\n#define AST_KEVENT_REDRIVE_THREADREQ 0x0002\n')
    os.makedirs(GEN + '/os', exist_ok=True)
    open(GEN + '/os/firehose_buffer_private.h', 'w').write(
        '/* stub: Apple does not publish this header */\n#include <firehose/firehose_types_private.h>\n'
        '')
    open(GEN + '/cxx_prelude.h', 'w').write('typedef char *io_buf_ptr_t;\n')
    # libkern/version.h and version.c
    env = dict(os.environ, SRCROOT=SRC, OBJROOT=B)
    os.makedirs(GEN + '/libkern', exist_ok=True)
    os.makedirs(GEN + '/vergen', exist_ok=True)
    shutil.copy(SRC + '/libkern/libkern/version.h.template', GEN + '/libkern/version.h')
    sh(['perl', SRC + '/config/newvers.pl', 'version.h'], cwd=GEN + '/libkern', env=env)
    shutil.copy(SRC + '/config/version.c', GEN + '/vergen/version.c')
    sh(['perl', SRC + '/config/newvers.pl', 'version.c'], cwd=GEN + '/vergen', env=env)
    os.remove(GEN + '/libkern/version.h') if False else None
    # BSD syscall tables / headers
    os.makedirs(GEN + '/bsdgen', exist_ok=True)
    os.makedirs(GEN + '/sys', exist_ok=True)
    for m in ('header', 'proto', 'table', 'names', 'audit', 'systrace'):
        sh(['sh', SRC + '/bsd/kern/makesyscalls.sh', SRC + '/bsd/kern/syscalls.master', m], cwd=GEN + '/bsdgen')
    for h in ('syscall.h', 'sysproto.h'):
        shutil.copy('%s/bsdgen/%s' % (GEN, h), '%s/sys/%s' % (GEN, h))
    print('misc generated: version.h/.c, syscall tables, stubs, patched vm_object.h')


def gen_assym():
    os.makedirs(LOGS, exist_ok=True)
    cmd = ['clang'] + flags_for('osfmk/arm/genassym.c') + ['-S', '-o', GEN + '/genassym.S', 'osfmk/arm/genassym.c']
    r = sh(cmd, cwd=SRC, check=False)
    if r.returncode:
        sys.stderr.write(r.stderr[-3000:])
        raise SystemExit('genassym failed')
    sed = ['sed', '-e', r'/^[[:space:]]*DEFINITION__define__/!d;{N;s/\n//;}',
           '-e', r's/^[[:space:]]*DEFINITION__define__\([^:]*\):.*ascii.*"[$]*\([-0-9#]*\)".*$/#define \1 \2/', '-e', 'p',
           '-e', 's/#//2',
           '-e', r's/^[[:space:]]*#define \([A-Za-z0-9_]*\)[[:space:]]*[$#]*\([-0-9]*\).*$/#define \1_NUM \2/',
           GEN + '/genassym.S']
    out = sh(sed).stdout
    open(GEN + '/assym.s', 'w').write(out)
    print('assym.s: %d lines' % len(out.split('\n')))


def stage_gen():
    gen_misc()
    gen_mig()
    gen_assym()


# ---------------------------------------------------------------- compile
def makefile_list(comp, var, exts):
    t = read('%s/%s/RELEASE_ARM/Makefile' % (B, comp))
    m = re.search(r'^' + var + r'=\s*((?:.*\\\n)*.*)$', t, re.M)
    if not m:
        return []
    out = []
    for w in m.group(1).replace('\\\n', ' ').split():
        w = w.replace('$(SOURCE_DIR)/', '')
        if w.endswith(exts) and not w.startswith('./'):
            out.append(w)
    return out


def build_lists():
    lists = {}
    for c in ('osfmk', 'bsd', 'libkern', 'iokit', 'security'):
        lists[c + '.c'] = makefile_list(c, 'CFILES', ('.c',))
    lists['libkern.cpp'] = makefile_list('libkern', 'CXXFILES', ('.cpp',))
    lists['iokit.cpp'] = makefile_list('iokit', 'CXXFILES', ('.cpp',))
    lists['pexpert.c'] = [x for x in makefile_list('pexpert', 'CFILES', ('.c',)) if not x.startswith('pexpert/arm/pe_') or x.endswith('pe_bootargs.c')]
    lists['arm.s'] = [l.split()[0] for l in read(SRC + '/osfmk/conf/files.arm').split('\n')
                      if re.match(r'^osfmk/arm/[A-Za-z0-9_]+\.s\b', l) and 'mcount' not in l]
    gen_c = []
    for l in read(SRC + '/osfmk/conf/files').split('\n'):
        m = re.match(r'^\./[A-Za-z_]+/([A-Za-z0-9_]+\.c)\s', l)       # MIG outputs XNU really links (osfmk/conf/files)
        if not m:
            continue
        n = m.group(1)
        for cand in (n, re.sub(r'Server\.c$', '_server.c', n)):
            if os.path.exists(GEN + '/mig_src/' + cand):
                gen_c.append(GEN + '/mig_src/' + cand)
                break
        else:
            print('note: MIG source listed in files but not generated:', n)
    gen_c = sorted(set(gen_c))
    gen_c += sorted(os.path.join(GEN + '/bsdgen', f) for f in os.listdir(GEN + '/bsdgen') if f.endswith('.c'))
    gen_c.append(GEN + '/vergen/version.c')
    lists['generated.c'] = gen_c
    lists['platform.c'] = sorted(os.path.relpath(os.path.join(ROOT, 'platform/exynos3475', f), SRC) for f in os.listdir(ROOT + '/platform/exynos3475') if f.endswith('.c'))
    return lists


def compile_one(path):
    base = os.path.basename(path).rsplit('.', 1)[0]
    log = '%s/%s.log' % (LOGS, base)
    obj = '%s/obj/%s.o' % (B, base)
    if path.endswith('.s'):
        cmd = ['clang'] + flags_for(path) + ['-x', 'assembler-with-cpp', '-DASSEMBLER', '-D__ASSEMBLER__', '-c', path, '-o', obj]
    elif path.endswith('.cpp'):
        cmd = ['clang++'] + flags_for(path) + ['-c', path, '-o', obj]
    else:
        cmd = ['clang'] + flags_for(path) + ['-c', path, '-o', obj]
    try:
        r = subprocess.run(cmd, cwd=SRC, capture_output=True, text=True, timeout=300)
        out = r.stderr
        ok = r.returncode == 0
    except subprocess.TimeoutExpired:
        out, ok = 'timeout', False
    open(log, 'w').write(out)
    first = ''
    if not ok:
        errs = re.findall(r'\S+:\d+:\d+: (?:fatal )?error: .*', out)
        errs = [re.sub(r'^.*?/(xnu|gen|gen_int)/', '', e) for e in errs]
        first = ' || '.join(e[:150] for e in errs[:3]) if errs else out[:160]
    return path, ok, first


def stage_compile():
    os.makedirs(LOGS, exist_ok=True)
    os.makedirs(B + '/obj', exist_ok=True)
    lists = build_lists()
    summary, allres = {}, []
    with cf.ThreadPoolExecutor(max_workers=os.cpu_count() or 2) as ex:
        for name, files in lists.items():
            res = list(ex.map(compile_one, files))
            ok = sum(1 for r in res if r[1])
            summary[name] = (ok, len(res))
            allres += [(name,) + r for r in res]
            print('%-14s %4d / %4d' % (name, ok, len(res)), flush=True)
    with open(B + '/results.txt', 'w') as o:
        for name, p, ok, first in allres:
            o.write('%s %s %s %s\n' % ('OK  ' if ok else 'FAIL', name, p, first))
    json.dump(summary, open(B + '/summary.json', 'w'), indent=1)
    print('=== FAILED FILES ===')
    for name, p, ok, first in allres:
        if not ok:
            print('FAILX %s | %s' % (p, first))
    kinds = {}
    for name, p, ok, first in allres:
        if not ok:
            k = re.sub(r"'[^']*'", 'X', first)
            kinds[k] = kinds.get(k, 0) + 1
    md = ['## XNU 4570 armv7 compile census', '', '| set | compiled |', '|---|---|']
    tot_ok = tot = 0
    for name, (ok, n) in summary.items():
        md.append('| %s | %d / %d |' % (name, ok, n))
        tot_ok += ok; tot += n
    md.append('| **total** | **%d / %d** |' % (tot_ok, tot))
    md += ['', '### Top failure kinds', '']
    for k, v in sorted(kinds.items(), key=lambda x: -x[1])[:15]:
        md.append('- %d x `%s`' % (v, k.replace('`', "'")))
    text = '\n'.join(md) + '\n'
    open(B + '/census.md', 'w').write(text)
    print(text)
    if os.environ.get('GITHUB_STEP_SUMMARY'):
        open(os.environ['GITHUB_STEP_SUMMARY'], 'a').write(text)


def stage_link():
    ld = WORK + '/tools/bin/armv7-apple-darwin-ld'
    objs = sorted(os.path.join(B, 'obj', f) for f in os.listdir(B + '/obj') if f.endswith('.o'))
    objs = [o for o in objs if os.path.getsize(o) > 0]
    print('linking %d objects' % len(objs))
    r = subprocess.run([ld, '-arch', 'armv7', '-static', '-kernel', '-no_uuid', '-e', '__start', '-pagezero_size', '0', '-image_base', '0x80001000', '-o', B + '/mach_kernel'] + objs,
                       capture_output=True, text=True)
    out = r.stdout + r.stderr
    open(B + '/link.log', 'w').write(out)
    und = sorted(set(re.findall(r'"(_[^"]+)", referenced from', out)))
    dup = sorted(set(re.findall(r'duplicate symbol (\S+)', out)))
    open(B + '/undefined.txt', 'w').write('\n'.join(und) + '\n')
    print('link rc=%d undefined=%d duplicate=%d' % (r.returncode, len(und), len(dup)))
    stubbed = 0
    if und and not os.environ.get('NO_AUTOSTUB'):
        # bring-up only: every still-undefined symbol becomes `bx lr` so we get a complete image to inspect
        # classify: a symbol that is the target of a `bl` (ARM_RELOC_BR24) somewhere is a function -> `bx lr` stub;
        # anything else is data (e.g. mbutl) and needs real writable storage, not code in read-only __TEXT.
        from concurrent.futures import ThreadPoolExecutor
        def _brs(o):
            t = subprocess.run(['llvm-objdump', '--macho', '-r', o], capture_output=True, text=True).stdout
            # otool-style row: "<addr> <pcrel> <len> <extern> ARM_RELOC_BR24 <scattered> <symbol>" -> symbol is the last token
            return set(l.split()[-1] for l in t.splitlines() if 'ARM_RELOC_BR24' in l and l.split()[-1].startswith('_'))
        with ThreadPoolExecutor(8) as ex:
            callt = set().union(*ex.map(_brs, objs))
        print('BR24 sample:', sorted(callt)[:8], 'targets:', len(callt))
        _smp = subprocess.run(['llvm-objdump', '--macho', '-r', objs[0]], capture_output=True, text=True).stdout
        print('objdump -r sample:\n' + '\n'.join(_smp.splitlines()[:12]))
        funcs = [u for u in und if u in callt]
        datas = [u for u in und if u not in callt]
        if not funcs:
            print('WARNING: no BR24 targets found, treating every undefined symbol as a function')
            funcs, datas = list(und), []
        open(B + '/datastubs.txt', 'w').write('\n'.join(datas) + '\n')
        print('autostubs: %d functions, %d data symbols' % (len(funcs), len(datas)))
        for u in datas:
            print('DATASTUB', u)
        with open(B + '/autostubs.s', 'w') as o:
            o.write('.text\n.arm\n.align 2\n')
            for u in funcs:
                o.write('.globl %s\n%s:\n  bx lr\n' % (u, u))
            for u in datas:
                o.write('.globl %s\n.zerofill __DATA,__bss,%s,4096,4\n' % (u, u))
        sh(['clang', '-target', 'armv7-apple-ios10.0', '-c', B + '/autostubs.s', '-o', B + '/autostubs.o'])
        r = subprocess.run([ld, '-arch', 'armv7', '-static', '-kernel', '-no_uuid', '-e', '__start', '-pagezero_size', '0', '-image_base', '0x80001000', '-o', B + '/mach_kernel']
                           + objs + [B + '/autostubs.o'], capture_output=True, text=True)
        out2 = r.stdout + r.stderr
        open(B + '/link2.log', 'w').write(out2)
        und2 = sorted(set(re.findall(r'"(_[^"]+)", referenced from', out2)))
        stubbed = len(und)
        print('relink with %d auto stubs: rc=%d, still undefined=%d' % (stubbed, r.returncode, len(und2)))
        print(out2[:1200])
        if r.returncode == 0 and os.path.exists(B + '/mach_kernel'):
            print('mach_kernel size', os.path.getsize(B + '/mach_kernel'))
            nm = subprocess.run(['llvm-nm', B + '/mach_kernel'], capture_output=True, text=True).stdout
            for l in nm.split('\n'):
                if re.search(r' (__start|_arm_init|_o5_irq_dispatch|_o5_irq_init|_PE_init_platform|_kernel_bootstrap|_arm_vm_init|_rtclock_intr|_fleh_irq)$', l):
                    print('SYM', l)
            seg = subprocess.run(['llvm-objdump', '--macho', '--private-headers', B + '/mach_kernel'], capture_output=True, text=True)
            print('\n'.join(l for l in seg.stdout.split('\n') if re.search(r'UNIXTHREAD|^\s+r15|  pc |segname|vmaddr|vmsize', l))[:3000] or seg.stderr[:500])
    print('=== UNDEFINED ===')
    for u in und:
        print('UNDEF', u)
    for d in dup[:50]:
        print('DUP', d)
    print(out[:1500] if not und else '')
    if os.environ.get('GITHUB_STEP_SUMMARY'):
        open(os.environ['GITHUB_STEP_SUMMARY'], 'a').write('\n## Link: rc=%d, %d undefined symbols, %d duplicates\n' % (r.returncode, len(und), len(dup)))


def stage_patch():
    sh([sys.executable, ROOT + '/ci/patch_xnu.py'], env=dict(os.environ, WORK=WORK))


STAGES = {'patch': stage_patch, 'options': stage_options, 'gen': stage_gen, 'compile': stage_compile, 'link': stage_link}

if __name__ == '__main__':
    todo = sys.argv[1:] or ['all']
    if todo == ['all']:
        todo = ['patch', 'options', 'gen', 'compile', 'link']
    for s in todo:
        print('=== stage %s ===' % s, flush=True)
        STAGES[s]()
