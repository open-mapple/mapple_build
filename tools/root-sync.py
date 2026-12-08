#!/usr/bin/env python3
"""The phone's root against a committed manifest, over the USB link (tools/mapple-link.py).

  root-sync.py manifest MANIFEST STAGED_ROOT    rewrite MANIFEST's f and a lines from mka's staged root ($OUT/root)
  root-sync.py verify MANIFEST [--record]       report what differs, is missing, or is a leftover of ours
  root-sync.py install MANIFEST STAGED_ROOT [--gestalt]
                                                copy what differs, make the links, apply the launchd edits, remove the
                                                gone paths, then verify;
                                                --gestalt removes MobileGestalt's cache, rebuilt at the next boot (after
                                                an ADT change: the baseband or camera nodes)

The key store's record (KEYSTORE) is never copied or replaced: install writes a clear one (no passcode, generation
0) only when there is none, and verify reports it present and valid. The kernel keeps a device without a valid
record locked.

MANIFEST lines are tab-separated: KIND MODE UID GID HASH PATH SOURCE
  f  a file of ours from the staged root (SHA-256)
  a  Apple's file we add or keep beside the IPSW's (SHA-256); copied when the staged root has it
  k  a file of ours kept as it is on the phone until it builds from commits (SHA-256); checked, never copied
  l  a symlink (HASH is its target)
  p  an Apple file with a byte patch (HASH is the patched file's; SOURCE the table, tools/clockpatch): checked,
     never copied; tools/clockpatch/apply.sh writes it from Android
  e  an Apple file our edits change (launchd.plist, the jetsam tables, LocalAuthentication's feature flags):
     install pulls it, drops every org.openmapple job, applies root-tweaks.py's launchd and passcode flag edits
     and mappled's job, and pushes it back; HASH is the result on the phone, which verify --record writes in
Comment lines:
  # scan DIR   DIR's entries that are not in the manifest are leftovers when they are backups of a manifest
               file (its name and a suffix) or DIR is ours
  # ours DIR   every entry of DIR is ours
  # keep PATH  never a leftover
  # gone PATH  a file or folder of ours no longer shipped: a leftover when it is there, and install removes it (a
               folder only when everything in it is marked gone too)
Nothing under /private/var/mobile, and nothing of the modem's or nvram, is ever read, written or removed; verify only
lists the poster store's file sizes, for header-only snapshots (SpringBoard's SIGBUS at the first Camera open).
"""
import hashlib, hmac, importlib.util, os, plistlib, shutil, struct, subprocess, sys, tempfile

HERE = os.path.dirname(os.path.abspath(__file__))
TOP = os.path.abspath(os.path.join(HERE, '../../..'))
MSTAT = '/private/var/root/mapple-dev/mstat'
LIST = '/private/var/tmp/root-sync.lst'
GESTALT = ('/private/var/containers/Shared/SystemGroup/systemgroup.com.apple.mobilegestaltcache/Library/Caches/'
           'com.apple.MobileGestalt.plist')
FORBIDDEN = ('/private/var/mobile', '/var/mobile')
POSTERS = '/private/var/mobile/Library/Application Support/PRBPosterExtensionDataStore'
HEADER_ONLY = 16392     # an .atx header with no ASTC blocks, written before the driver's texture layout fix
KEYSTORE = '/private/var/keybags/mapple.kb'
# struct mapple_aks_rec (xnu_kernel_mapple MappleKeyStorePasscode.h): magic seq has iter salt hash failed gen until,
# then HMAC-SHA256 (empty key) of all that; two slots, a write goes to slot seq & 1
REC = struct.Struct('<IIII16s32sIIQ')
REC_MAGIC, REC_LEN = 0x314b504d, REC.size + 32


def keystore_clear():
    """The file as the kernel's first save leaves it: slot 1 holds seq 1, no passcode, generation 0."""
    body = REC.pack(REC_MAGIC, 1, 0, 0, bytes(16), bytes(32), 0, 0, 0)
    return bytes(REC_LEN) + body + hmac.new(b'', body, hashlib.sha256).digest()


def keystore_state(data):
    """(passcode set, generation) of the newer valid slot, or None when neither is valid."""
    if len(data) != 2 * REC_LEN:
        return None
    ok = []
    for i in range(2):
        body, mac = data[i * REC_LEN:i * REC_LEN + REC.size], data[i * REC_LEN + REC.size:(i + 1) * REC_LEN]
        r = REC.unpack(body)
        if r[0] == REC_MAGIC and hmac.compare_digest(hmac.new(b'', body, hashlib.sha256).digest(), mac):
            ok.append(r)
    if len(ok) == 2:
        ok = [ok[1] if ((ok[1][1] - ok[0][1]) & 0xffffffff) - (1 << 32 if (ok[1][1] - ok[0][1]) & 0x80000000 else 0)
              > 0 else ok[0]]
    return (bool(ok[0][2]), ok[0][7]) if ok else None


def module(name, path):
    spec = importlib.util.spec_from_file_location(name, path)
    m = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(m)
    return m


def forbidden(path):
    return path.startswith(FORBIDDEN) or any(w in path for w in ('nvram', 'nvdata', 'modem'))


def sha(path):
    h = hashlib.sha256()
    with open(path, 'rb') as f:
        for b in iter(lambda: f.read(1 << 20), b''):
            h.update(b)
    return h.hexdigest()


GONE = []


def read(manifest):
    entries, scan, ours, keep = [], [], [], set()
    GONE.clear()
    for line in open(manifest):
        line = line.rstrip('\n')
        if line.startswith('# gone '):
            if forbidden(line[7:]):
                sys.exit('root-sync: %s is not ours to touch' % line[7:])
            GONE.append(line[7:])
        elif line.startswith('# scan '):
            scan.append(line[7:])
        elif line.startswith('# ours '):
            ours.append(line[7:])
        elif line.startswith('# keep '):
            keep.add(line[7:])
        elif line and not line.startswith('#'):
            kind, mode, uid, gid, h, path, source = line.split('\t')
            if forbidden(path):
                sys.exit('root-sync: %s is not ours to touch' % path)
            entries.append(dict(kind=kind, mode=mode, uid=uid, gid=gid, hash=h, path=path, source=source))
    return entries, scan + ours, ours, keep


def line(e):
    return '\t'.join((e['kind'], e['mode'], e['uid'], e['gid'], e['hash'], e['path'], e['source']))


# Which repository each staged file comes from: the first matching prefix
SOURCES = (
    ('/System/Library/Extensions/MappleMTLDriver.bundle/', 'mapple/gpu/mali'),
    ('/Applications/Mapple.app/', 'mapple/manager'),
    ('/usr/lib/mapple/tweakloader.dylib', 'mapple/manager'),
    ('/usr/lib/mapple/fpdvolume.dylib', 'mapple/manager'),
    ('/usr/libexec/mdinit', 'hardware/mediatek/telephony'),
    ('/usr/libexec/imcbd', 'hardware/mediatek/telephony'),
    ('/usr/lib/telephony/', 'hardware/mediatek/telephony'),
    ('/System/Library/LaunchDaemons/org.openmapple.mdinit.plist', 'hardware/mediatek/telephony'),
    ('/System/Library/LaunchDaemons/org.openmapple.imcbd.plist', 'hardware/mediatek/telephony'),
    ('/usr/libexec/telephonyd', 'mapple/telephony'),
    ('/usr/libexec/callprovider', 'mapple/telephony'),
    ('/usr/libexec/commcenter', 'mapple/telephony'),
    ('/System/Library/LaunchDaemons/org.openmapple.', 'mapple/telephony'),
    ('/', 'mapple/userland'),
)
# Apple's files the staged root carries: the iPhone XS's audio tunings, Phone app and keyboard layouts, and the
# iPad's Camera app and CMCapture folder where our camera needs them (root-tweaks.py's camera_app)
APPLE_FROM = (('/Library/Audio/Tunings/', 'Apple, iPhone XS IPSW'),
              ('/System/Library/Audio/Tunings/', 'Apple, iPhone XS IPSW'),
              ('/Applications/MobilePhone.app/', 'Apple, iPhone XS IPSW'),
              ('/System/Library/PrivateFrameworks/TextInputUI.framework/', 'Apple, iPhone XS IPSW'),
              ('/Applications/Camera.app/', 'Apple, iPad IPSW'),
              ('/System/Library/PrivateFrameworks/CMCapture.framework/', 'Apple, iPad IPSW'))
APPLE = tuple(p for p, _ in APPLE_FROM)


def source(path):
    if path.startswith(APPLE):
        return next(s for p, s in APPLE_FROM if path.startswith(p))
    repo = next(r for p, r in SOURCES if path.startswith(p))
    d = os.path.join(TOP, repo)
    if repo == 'mapple/manager' and not os.path.isdir(d):
        conf = os.path.join(TOP, 'vendor/mapple/config/common.conf')
        url = next(l.split(None, 1)[1].strip() for l in open(conf) if l.startswith('mapple_app_url'))
        return 'mapple_app %s' % url.rsplit('/', 2)[-2]
    if subprocess.run(['git', '-C', d, 'status', '--porcelain', '-uno'], capture_output=True, text=True).stdout:
        sys.exit('root-sync: %s has uncommitted changes' % repo)
    head = subprocess.run(['git', '-C', d, 'rev-parse', '--short=9', 'HEAD'], capture_output=True, text=True)
    return '%s %s' % (repo, head.stdout.strip())


def manifest(path, staged):
    old = open(path).read().splitlines() if os.path.exists(path) else []
    kept = [l for l in old if l.startswith('#') or l.split('\t')[0] in ('k', 'l', 'e', 'p')]
    ours = []
    for d, dirs, files in os.walk(staged):
        dirs.sort()
        for name in sorted(files):
            local = os.path.join(d, name)
            p = '/' + os.path.relpath(local, staged)
            if os.path.islink(local):
                continue
            st = os.stat(local)
            mode = '%04o' % (st.st_mode & 0o7777)
            ours.append('\t'.join(('a' if p.startswith(APPLE) else 'f', mode, '0', '0', sha(local), p, source(p))))
    with open(path, 'w') as f:
        f.write('\n'.join([l for l in kept if l.startswith('#')] + sorted(ours + [l for l in kept
                                                                             if not l.startswith('#')])) + '\n')
    print('%s: %d files from %s, %d lines kept' % (path, len(ours), staged, len(kept)))


class Phone:
    def __init__(self):
        self.ml = module('mapple_link', os.path.join(HERE, 'mapple-link.py'))
        self.ml.BYE = False
        self.link = self.ml.Link(None, show_log=False, reconnect=False)
        self.link.connect()
        import threading
        threading.Thread(target=self.link.pump, daemon=True).start()

    def run(self, *args):
        out, status = self.ml.run_capture(self.link, list(args))
        return out, status

    def push(self, local, path, mode):
        self.ml.push(self.link, local, path, mode)

    def pull(self, path, local):
        self.ml.pull(self.link, path, local)

    def sums(self, paths, listed):
        with tempfile.NamedTemporaryFile('w', suffix='.lst', delete=False) as f:
            f.write(''.join(p + '\n' for p in paths) + ''.join('l %s\n' % d for d in listed))
        try:
            self.push(f.name, LIST, 0o644)
        finally:
            os.unlink(f.name)
        out, _ = self.run(MSTAT, 'sum', '-f', LIST)
        self.run(MSTAT, 'rm', LIST)
        have, entries = {}, {}
        for l in out.splitlines():
            w = l.split(' ', 5)
            if l.startswith('- '):
                have[l[2:]] = None
            elif len(w) >= 6 and w[1].isdigit():
                if w[0] == 'l':
                    p, t = l.split(' ', 4)[4].split(' -> ', 1)
                    have[p] = dict(kind='l', mode=w[1], uid=w[2], gid=w[3], hash=t)
                else:
                    have[w[5].replace(' (read error)', '')] = dict(kind=w[0], mode=w[1], uid=w[2], gid=w[3],
                                                                   hash=w[4])
            elif len(w) >= 2 and w[1].startswith('/'):
                entries[l[2:]] = w[0]
        return have, entries


def launchd_edits(phone, staged, pulled):
    """pulled: {phone path: local copy}; edits them in place as install pushes them."""
    rt = module('root_tweaks', os.path.join(HERE, 'root-tweaks.py'))
    rt.merge_pref = lambda *a: None     # mobile's preferences are user data: never synced
    conf = rt.device_conf('spaced')
    with tempfile.TemporaryDirectory() as root:
        shutil.copytree(staged, root, symlinks=True, dirs_exist_ok=True)
        for p, local in pulled.items():
            os.makedirs(os.path.dirname(root + p), exist_ok=True)
            shutil.copy(local, root + p)
        lp = root + '/System/Library/xpc/launchd.plist'
        plist = rt.load(lp)
        jobs = plist['LaunchDaemons']
        for k in [k for k, j in jobs.items() if j.get('Label', '').startswith('org.openmapple.')]:
            del jobs[k]
        rt.save(lp, plist, os.getuid(), os.getgid(), 0o644)
        rt.launchd(root, conf.get('bluetooth') == '1')
        rt.passcode_flags(root)
        subprocess.run([sys.executable, os.path.join(TOP, 'mapple/userland/tools/launchd-add.py'), lp, lp,
                        '/usr/libexec/mappled'], check=True, stdout=subprocess.DEVNULL)
        for p, local in pulled.items():
            shutil.copy(root + p, local)


def header_only(phone):
    found, todo = [], [POSTERS]
    while todo:
        d = todo.pop()
        out, _ = phone.run(MSTAT, 'ls', d)
        for l in out.splitlines():
            w = l.split(None, 2)
            if len(w) < 3 or not w[0].isdigit():
                continue
            if w[2].endswith('/'):
                todo.append(d + '/' + w[2][:-1])
            elif w[2].endswith('.atx') and int(w[0]) == HEADER_ONLY:
                found.append(d + '/' + w[2])
    return found


def unpatched(e):
    """The original hash of a p line's file, from its table's h lines."""
    name = os.path.basename(e['path'])
    for l in open(os.path.join(HERE, '..', e['source'])):
        w = l.split()
        if w[0] == 'h' and w[1] == name:
            return w[2]


def verify(manifest_path, record=False, phone=None):
    entries, scan, ours, keep = read(manifest_path)
    phone = phone or Phone()
    have, listed = phone.sums([e['path'] for e in entries] + GONE, scan)
    bad = 0
    edited = [e for e in entries if e['kind'] == 'e']
    if edited:
        with tempfile.TemporaryDirectory() as tmp:
            pulled = {e['path']: os.path.join(tmp, str(i)) for i, e in enumerate(edited)}
            for p, local in pulled.items():
                phone.pull(p, local)
            before = {p: sha(l) for p, l in pulled.items()}
            launchd_edits(phone, staged_root_for_edits(), pulled)
            for e in edited:
                if sha(pulled[e['path']]) != before[e['path']]:
                    print('EDITS NOT APPLIED %s' % e['path'])
                    bad += 1
    for e in entries:
        h = have.get(e['path'])
        if h is None:
            print('MISSING %s (%s)' % (e['path'], e['source']))
            bad += 1
            continue
        if e['kind'] == 'e' and record:
            e['hash'], e['mode'], e['uid'], e['gid'] = h['hash'], h['mode'], h['uid'], h['gid']
        want = 'l' if e['kind'] == 'l' else 'f'
        diff = [k for k in ('mode', 'uid', 'gid', 'hash') if h[k] != e[k]] if h['kind'] == want else ['type']
        if diff and e['kind'] == 'p' and h['hash'] == unpatched(e):
            print('UNPATCHED %s (%s)' % (e['path'], e['source']))
            bad += 1
        elif diff:
            print('DIFFERS %s: %s (%s)' % (e['path'], ', '.join('%s %s, not %s' % (k, h.get(k), e.get(k))
                                                                  for k in diff), e['source']))
            bad += 1
        elif e['kind'] == 'p':
            print('patched %s (%s)' % (e['path'], e['source']))
    paths = {e['path'] for e in entries}
    parents = {os.path.dirname(p) for p in paths}
    for p in sorted(listed):
        d, name = os.path.split(p)
        if p in paths or p in keep or any(q.startswith(p + '/') for q in parents | paths):
            continue
        backup = any(os.path.dirname(q) == d and name.startswith(os.path.basename(q) + '.') for q in paths)
        if backup or (d in ours and not name.startswith('.')):
            print('LEFTOVER %s%s' % (p, '/' if listed[p] == 'd' else ''))
            bad += 1
    for p in header_only(phone):
        print('HEADER-ONLY %s' % p)
        bad += 1
    for p in GONE:
        if have.get(p) is not None:
            print('LEFTOVER %s' % p)
            bad += 1
    bad += keystore(phone, write=False)
    if record:
        with open(manifest_path) as f:
            text = [l.rstrip('\n') for l in f]
        byp = {e['path']: e for e in edited}
        out = [line(byp[l.split('\t')[5]]) if l and not l.startswith('#') and l.split('\t')[0] == 'e' else l
               for l in text]
        with open(manifest_path, 'w') as f:
            f.write('\n'.join(out) + '\n')
        print('recorded the edited files\' hashes in %s' % manifest_path)
    print('verify: %s' % ('clean' if not bad else '%d differences' % bad))
    return bad


def keystore(phone, write):
    """Check the key store's record; with write, put a clear one where there is none. Returns 1 when not valid."""
    have, _ = phone.sums([KEYSTORE], [])
    if have.get(KEYSTORE) is None and write:
        phone.run(MSTAT, 'mkdir', os.path.dirname(KEYSTORE))     # fails harmlessly when it is there
        with tempfile.NamedTemporaryFile(delete=False) as f:
            f.write(keystore_clear())
        try:
            phone.push(f.name, KEYSTORE + '.new', 0o600)
        finally:
            os.unlink(f.name)
        phone.run(MSTAT, 'mv', KEYSTORE + '.new', KEYSTORE)
        print('key store: clear record written (no passcode, generation 0)')
        have, _ = phone.sums([KEYSTORE], [])
    h = have.get(KEYSTORE)
    if h is None:
        print('MISSING %s (the key store\'s record: the device would stay locked)' % KEYSTORE)
        return 1
    with tempfile.TemporaryDirectory() as tmp:
        local = os.path.join(tmp, 'kb')
        phone.pull(KEYSTORE, local)
        state = keystore_state(open(local, 'rb').read())
    if state is None or (h['mode'], h['uid'], h['gid']) != ('0600', '0', '0'):
        print('INVALID %s (%s)' % (KEYSTORE, 'no valid record' if state is None else
                                   'mode %s uid %s gid %s' % (h['mode'], h['uid'], h['gid'])))
        return 1
    print('key store: valid, passcode %s, generation %d' % ('set' if state[0] else 'not set', state[1]))
    return 0


STAGED = []


def staged_root_for_edits():
    if not STAGED:
        sys.exit('root-sync: verify needs the staged root for the launchd edits: ROOT_SYNC_STAGED=$OUT/root')
    return STAGED[0]


def remove_gone(phone):
    """The only deletes install makes: GONE's paths that are there, deepest first, each one logged."""
    have, _ = phone.sums(GONE, [])
    gone = set(GONE)
    for p in sorted((p for p in GONE if have.get(p)), key=lambda p: -p.count('/')):
        folder = have[p]['kind'] == 'd'
        if folder and any(q.startswith(p + '/') and q not in gone for q in have):
            print('KEPT %s/: holds files not marked gone' % p)
            continue
        out, _ = phone.run(MSTAT, 'rm', '-r', p) if folder else phone.run(MSTAT, 'rm', p)
        print(('REMOVED %s' % p) if 'removed %s' % p in out.splitlines() else 'NOT REMOVED %s: %s' % (p, out.strip()))


def install(manifest_path, staged, gestalt=False):
    entries, scan, ours, keep = read(manifest_path)
    phone = Phone()
    me = next((e for e in entries if e['path'] == MSTAT), None)
    if me:   # the sync needs our mstat (sum -f, rm) before anything else
        out, _ = phone.run(MSTAT, 'sum', MSTAT)
        if me['hash'] not in out:
            phone.push(staged + MSTAT, MSTAT + '.new', int(me['mode'], 8))
            phone.run(MSTAT, 'mv', MSTAT + '.new', MSTAT)
    have, _ = phone.sums([e['path'] for e in entries], [])
    made = set()
    for e in entries:
        h = have.get(e['path'])
        if e['kind'] in 'fa' and (h is None or any(h.get(k) != e[k] for k in ('mode', 'uid', 'gid', 'hash'))):
            local = staged + e['path']
            if not os.path.isfile(local) or sha(local) != e['hash']:
                print('SKIPPED %s: the staged root has no copy with its hash' % e['path'])
                continue
            d = os.path.dirname(e['path'])
            chain = []
            while d not in made and d != '/' and have.get(d, 1) is not None:
                chain.append(d)
                d = os.path.dirname(d)
            for d in reversed(chain):
                phone.run(MSTAT, 'mkdir', d)     # fails harmlessly when it is there
                made.add(d)
            phone.push(local, e['path'] + '.new', int(e['mode'], 8))
            phone.run(MSTAT, 'mv', e['path'] + '.new', e['path'])
            if (e['uid'], e['gid']) != ('0', '0'):
                phone.run(MSTAT, 'chown', e['uid'], e['gid'], e['path'])
        elif e['kind'] == 'l' and (h is None or h['hash'] != e['hash']):
            phone.run('/private/var/root/mapple-dev/vln', e['hash'], e['path'])
    edited = [e for e in entries if e['kind'] == 'e']
    if edited:
        with tempfile.TemporaryDirectory() as tmp:
            pulled = {e['path']: os.path.join(tmp, str(i)) for i, e in enumerate(edited)}
            for p, local in pulled.items():
                phone.pull(p, local)
            launchd_edits(phone, staged, pulled)
            for e in edited:
                phone.push(pulled[e['path']], e['path'] + '.new', 0o644)
                phone.run(MSTAT, 'mv', e['path'] + '.new', e['path'])
    keystore(phone, write=True)
    remove_gone(phone)
    if gestalt:
        phone.run(MSTAT, 'rm', GESTALT)
    phone.run(MSTAT, 'sync')
    STAGED.append(staged)
    return verify(manifest_path, phone=phone)


def main():
    a = sys.argv[1:]
    if len(a) >= 3 and a[0] == 'manifest':
        manifest(a[1], os.path.abspath(a[2]))
    elif len(a) >= 2 and a[0] == 'verify':
        if os.environ.get('ROOT_SYNC_STAGED'):
            STAGED.append(os.environ['ROOT_SYNC_STAGED'])
        sys.exit(1 if verify(a[1], record='--record' in a) else 0)
    elif len(a) >= 3 and a[0] == 'install':
        sys.exit(1 if install(a[1], os.path.abspath(a[2]), '--gestalt' in a) else 0)
    else:
        sys.exit(__doc__)


if __name__ == '__main__':
    main()
