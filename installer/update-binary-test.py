#!/usr/bin/env python3
"""
update-binary's checks before it writes: run as the recovery does, with a stand-in mapple-install that only notes its
verbs, a made-up /sys/class/block and empty firmware files. No phone, no partition dumps. Uses /tmp/mapple.
"""
import os, subprocess, sys, tempfile, zipfile, hashlib

UB = os.path.join(os.path.dirname(os.path.abspath(__file__)), 'update-binary')
UNIT64, UNIT128 = 15620096, 31240192             # blocks of 4096
BOOT, DATA = (264960, 8192), 2881536
GIB = (1 << 30) // 4096
FW = ('soc2_2_ram_mcu_2_1_hdr.bin soc2_2_ram_wifi_2_1_hdr.bin soc2_2_ram_bt_2_1_hdr.bin '
      'WIFI_RAM_CODE_soc2_2_2_1.bin WMT_SOC.cfg BT_FW.cfg').split()
TOOL = '''#!/bin/sh
echo "$*" >> "$CALLS"
case $1 in ilifw) : > "$3" ;; verify-root) exit "${NOROOT:-0}" ;; saved) exit 1 ;; esac
'''
failed = 0


def put(path, text=''):
    os.makedirs(os.path.dirname(path), exist_ok=True)
    with open(path, 'w') as f:
        f.write(text)


def run(name, want, calls, unit=UNIT64, xnusys=0, root=25, vendor='spaced', battery='80', boot=BOOT, gap=0, member='split_size', noroot=0):
    """want: how the last line starts; calls: the verbs mapple-install was given"""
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
                   MAPPLE_TP='/nonexistent', MAPPLE_SYS=f'{d}/sys', MAPPLE_BATT=battery, CALLS=f'{d}/calls', NOROOT=str(noroot))
        r = subprocess.run(['sh', UB, '3', '1', f'{d}/z.zip'], env=env, capture_output=True, text=True)
        last = [l[9:] for l in r.stdout.splitlines() if len(l) > 9][-1]
        got = [l.split()[0] for l in open(f'{d}/calls')] if os.path.exists(f'{d}/calls') else []
        ok = last.startswith(want) and got == calls and (r.returncode == 0) != want.startswith('Stopped')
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
sys.exit(f'{failed} failed' if failed else 0)
