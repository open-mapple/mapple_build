#!/usr/bin/env python3
"""patch.py check|apply TABLE DIR: iOS 18.7's dyld subcaches in DIR (com.apple.dyld) against TABLE.

The audio and media code in the shared cache assumes a 24 MHz host clock (ticks*125/3 to nanoseconds and
back, 24000000 as its frequency); the table's edits make it 13 MHz, the counter of a MediaTek SoC, and carry
each touched page's new CodeDirectory hash. TABLE lines are tab-separated:
  h SUBCACHE SHA256_ORIGINAL SHA256_PATCHED
  b SUBCACHE OFFSET ORIGINAL_HEX NEW_HEX
check prints each subcache as original, patched or other. apply patches original subcaches in place (links kept),
leaves patched ones, and stops before writing anything if one is neither.
"""
import hashlib, os, sys


def table(path):
    want, edits = {}, {}
    for line in open(path):
        w = line.split()
        if w[0] == 'h':
            want[w[1]] = (w[2], w[3])
        elif w[0] == 'b':
            edits.setdefault(w[1], []).append((int(w[2]), bytes.fromhex(w[3]), bytes.fromhex(w[4])))
    return want, edits


def sha(path):
    h = hashlib.sha256()
    with open(path, 'rb') as f:
        for b in iter(lambda: f.read(1 << 20), b''):
            h.update(b)
    return h.hexdigest()


def states(want, d):
    s = {}
    for n, (orig, new) in want.items():
        h = sha(os.path.join(d, n))
        s[n] = 'original' if h == orig else 'patched' if h == new else 'other'
    return s


def apply(want, edits, d):
    s = states(want, d)
    if 'other' in s.values():
        sys.exit('clockpatch: %s neither original nor patched, nothing written' %
                 ' '.join(n for n, v in s.items() if v == 'other'))
    for n in (n for n, v in s.items() if v == 'original'):
        with open(os.path.join(d, n), 'r+b') as f:
            for off, old, new in edits[n]:
                f.seek(off)
                assert f.read(len(old)) == old
                f.seek(off)
                f.write(new)
        if sha(os.path.join(d, n)) != want[n][1]:
            sys.exit('clockpatch: %s does not hash as patched' % n)
    print('clockpatch: %d patched, %d already' % (list(s.values()).count('original'),
                                                 list(s.values()).count('patched')))


def main():
    if len(sys.argv) != 4 or sys.argv[1] not in ('check', 'apply'):
        sys.exit(__doc__)
    want, edits = table(sys.argv[2])
    if sys.argv[1] == 'check':
        for n, v in states(want, sys.argv[3]).items():
            print(n, v)
    else:
        apply(want, edits, sys.argv[3])


if __name__ == '__main__':
    main()
