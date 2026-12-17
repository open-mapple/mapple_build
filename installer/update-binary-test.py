#!/usr/bin/env python3
"""
update-binary's checks before it writes: run as the recovery does, with a stand-in mapple-install that only notes its
verbs, a made-up /sys/class/block and empty firmware files. No phone, no partition dumps. Uses /tmp/mapple.
"""
import os, subprocess, sys, tarfile, tempfile, zipfile, hashlib

UB = os.path.join(os.path.dirname(os.path.abspath(__file__)), 'update-binary')
UNIT64, UNIT128 = 15620096, 31240192             # blocks of 4096
BOOT, DATA = (264960, 8192), 2881536
GIB = (1 << 30) // 4096
FW = ('soc2_2_ram_mcu_2_1_hdr.bin soc2_2_ram_wifi_2_1_hdr.bin soc2_2_ram_bt_2_1_hdr.bin '
      'WIFI_RAM_CODE_soc2_2_2_1.bin WMT_SOC.cfg BT_FW.cfg').split()
TOOL = '''#!/bin/sh
echo "$*" >> "$CALLS"
case $1 in ilifw) : > "$3" ;; put) [ "$3" != firmware ] || cp "$4" "$FWTAR" ;; verify-root) exit "${NOROOT:-0}" ;; saved) exit 1 ;; esac
'''
# the recovery's tar writes nothing but plain entries; macOS's has to be told
TAR = '#!/bin/sh\nexec /usr/bin/tar --format ustar --no-xattrs --no-mac-metadata "$@"\n'
failed = 0


def put(path, text=''):
    os.makedirs(os.path.dirname(path), exist_ok=True)
    with open(path, 'w') as f:
        f.write(text)


def archive(path, modem, said):
    """the firmware region's archive as its readers take it; without a modem part, its one warning line"""
    raw, at, names, files = open(path, 'rb').read(), 0, [], {}
    while any(raw[at:at + 512]):
        h = raw[at:at + 512]
        size = int(h[124:136].strip(b'\0 ') or b'0', 8)
        if int(h[148:156].strip(b'\0 '), 8) != sum(h[:148]) + sum(h[156:]) + 8 * 32 or h[257:262] != b'ustar':
            return False
        if h[156:157] not in b'05' or (h[262] == 0 and h[345]):        # a link, a long name's entry, a prefix
            return False
        names.append(h[:100].rstrip(b'\0').decode())
        if h[156:157] == b'0':
            files[names[-1]] = raw[at + 512:at + 512 + size]
        at += 512 + (size + 511) // 512 * 512
    got = {n: b for n, b in files.items() if n.startswith('modem/')}
    if not modem or not modem[2]:
        return not any(n.startswith('modem') for n in names) and said.count("The modem's files could not") == 1
    total = got.pop('modem/COMPLETE', b'')
    return (got == modem[1] and names[-1] == 'modem/COMPLETE' and 'touch/ilifw.bin' in names[:64] and
            total == b'%d %d\n' % (len(got), sum(map(len, got.values()))) and 'could not' not in said and
            not any(os.path.basename(n) in said for n in got))


def partitions(d):
    """made-up files for the modem's four partitions, with what must stay behind beside them"""
    files, env = {}, {}
    for part, name in (('nvdata', 'nvdata'), ('nvcfg', 'nvcfg'), ('protect1', 'protect_f'), ('protect2', 'protect_s')):
        env['MAPPLE_' + part.upper()] = f'{d}/{part}'
        for i, f in enumerate(('MADE/UP/AA00_000', 'MADE/UP/with a space', 'top', 'empty')):
            data = (f'{part} {i} ' * 700 * i).encode()
            files[f'modem/{name}/{f}'] = data
            put(f'{d}/{part}/{f}', data.decode())
        put(f'{d}/{part}/lost+found/x', 'x')
        os.symlink('top', f'{d}/{part}/link')
        os.mkfifo(f'{d}/{part}/fifo')
    return env, files


def run(name, want, calls, unit=UNIT64, xnusys=0, root=25, vendor='spaced', battery='80', boot=BOOT, gap=0, member='split_size', noroot=0, modem=None):
    """want: how the last line starts; calls: the verbs mapple-install was given; modem: (the modem's partitions, their
    files with the path in the archive, whether the archive has them)"""
    global failed
    with tempfile.TemporaryDirectory() as d:
        end = unit - 4104 - gap
        parts = {'boot': boot, 'userdata': (DATA, end - DATA - xnusys * GIB)}
        if xnusys:
            parts['xnusys'] = (end - xnusys * GIB, xnusys * GIB)
        for p, (start, size) in parts.items():
            put(f'{d}/blk/{p}')
            put(f'{d}/sys/{p}/start', f'{start * 8}\n')
            put(f'{d}/sys/{p}/size', f'{size * 8}\n')
        put(f'{d}/disk')
        put(f'{d}/sys/disk/size', f'{unit * 8}\n')
        for f in FW:
            put(f'{d}/fw/vendor/firmware/{f}')
        put(f'{d}/fw/odm/firmware/tp/1/FW_NF_ILI7807S_X.bin')
        if vendor is not None:
            put(f'{d}/fw/vendor/build.prop', f'ro.product.vendor.brand=realme\nro.product.vendor.device={vendor}\n')
        files = {'mapple-install': TOOL, 'mtkloader.bin': '', 'xnup.bin': '', member: '27\n',
                 'root.ranges': f'mapple-root 1\nblock_size 4096\nblocks {root * GIB}\n'}
        with zipfile.ZipFile(f'{d}/z.zip', 'w') as z:
            for n, t in files.items():
                z.writestr(n, t)
            z.writestr('SHA256SUMS', ''.join(f'{hashlib.sha256(t.encode()).hexdigest()}  {n}\n' for n, t in files.items()))
        env = dict(os.environ, MAPPLE_DEVICE='spaced', MAPPLE_BLOCK=f'{d}/blk', MAPPLE_DISK=f'{d}/disk', MAPPLE_FW=f'{d}/fw',
                   MAPPLE_TP='/nonexistent', MAPPLE_SYS=f'{d}/sys', MAPPLE_BATT=battery, CALLS=f'{d}/calls', NOROOT=str(noroot),
                   FWTAR=f'{d}/fw.tar', PATH=f'{d}/bin:' + os.environ['PATH'])
        put(f'{d}/bin/tar', TAR)
        os.chmod(f'{d}/bin/tar', 0o755)
        if modem:
            env.update(modem[0])
        r = subprocess.run(['sh', UB, '3', '1', f'{d}/z.zip'], env=env, capture_output=True, text=True)
        last = [l[9:] for l in r.stdout.splitlines() if len(l) > 9][-1]
        got = [l.split()[0] for l in open(f'{d}/calls')] if os.path.exists(f'{d}/calls') else []
        ok = last.startswith(want) and got == calls and (r.returncode == 0) != want.startswith('Stopped')
        if ok and 'put' in calls:
            ok = archive(f'{d}/fw.tar', modem, r.stdout + r.stderr) and not any(
                os.path.exists(f'/tmp/mapple/{n}') for n in ('fw', 'fw.tar', 'list'))
        failed += not ok
        print('PASS' if ok else 'FAIL', name + ':', last, '' if ok else f'{got} {r.stderr}')


CARVE = ['split-carve']
CHAIN = ['verify-root', 'ilifw', 'put', 'put', 'put', 'split-chain']
run('fresh, 64 GB', 'Next:', CARVE)
run('fresh, 128 GB', 'Next:', CARVE, unit=UNIT128)
run('second pass', 'Done:', CHAIN, xnusys=27)
run('update, its own root', 'Done:', CHAIN, xnusys=22, root=20)
run('update, before the flash', 'Stopped: flash the root first', ['verify-root', 'saved'], xnusys=22, root=20, noroot=1)
run('a 25 GiB root for a 22 GiB xnusys', 'Stopped: xnusys is 22 GiB, too small', [], xnusys=22)
run("realme's own software", 'Stopped: this needs a custom ROM', [], vendor='RE54B4L1')
run('no build.prop', 'Stopped: this needs a custom ROM', [], vendor=None)
run('battery at 59', 'Stopped: battery at 59', [], battery='59')
run('battery unreadable', 'Stopped: battery', [], battery='')
run('boot elsewhere', "Stopped: this is not the realme 8i's", [], boot=(264961, 8192))
run('a smaller unit', "Stopped: this is not the realme 8i's", [], unit=UNIT64 // 2)
run('userdata ends early', 'Stopped: userdata does not end', [], gap=256)
run('uninstall at a low battery', 'Done:', ['split-uninstall'], xnusys=27, member='uninstall', battery='10', vendor=None)
MODEM = dict(xnusys=27, want='Done:', calls=CHAIN)
for case in 'all there', 'protect2 missing', 'nvcfg unreadable', 'nvdata empty', 'a name too long', 'too big':
    with tempfile.TemporaryDirectory() as d:
        env, files = partitions(d)
        if case == 'protect2 missing':
            env['MAPPLE_PROTECT2'] = f'{d}/none'
        elif case == 'nvcfg unreadable':
            os.chmod(f'{d}/nvcfg/top', 0)
        elif case == 'nvdata empty':
            env['MAPPLE_NVDATA'] = f'{d}/empty'
            os.mkdir(f'{d}/empty')
        elif case == 'a name too long':
            put(f'{d}/nvdata/' + 'n' * 90)
        elif case == 'too big':
            put(f'{d}/nvdata/big', 'b' * (15 << 20))
        run(f'modem files, {case}', modem=(env, files, case == 'all there'), **MODEM)
sys.exit(f'{failed} failed' if failed else 0)
