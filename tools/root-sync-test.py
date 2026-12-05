#!/usr/bin/env python3
"""root-sync.py's key store record: the clear one reads as no passcode, generation 0; a changed byte or a short
file is invalid; of two valid slots the later sequence wins, across the wrap.
  python3 tools/root-sync-test.py"""
import hashlib, hmac, importlib.util, os

spec = importlib.util.spec_from_file_location(
    'rs', os.path.join(os.path.dirname(os.path.abspath(__file__)), 'root-sync.py'))
rs = importlib.util.module_from_spec(spec)
spec.loader.exec_module(rs)


def slot(seq, has, gen):
    body = rs.REC.pack(rs.REC_MAGIC, seq, has, 1000, bytes(16), bytes(32), 0, gen, 0)
    return body + hmac.new(b'', body, hashlib.sha256).digest()


clear = rs.keystore_clear()
assert len(clear) == 224 and clear[:112] == bytes(112)
assert rs.keystore_state(clear) == (False, 0)
for i in (112, 150, 223):
    bad = bytearray(clear)
    bad[i] ^= 1
    assert rs.keystore_state(bytes(bad)) is None
assert rs.keystore_state(clear[:200]) is None and rs.keystore_state(bytes(224)) is None
assert rs.keystore_state(slot(4, 1, 3) + slot(5, 0, 4)) == (False, 4)
assert rs.keystore_state(slot(6, 1, 5) + slot(5, 0, 4)) == (True, 5)
assert rs.keystore_state(slot(0, 1, 9) + slot(0xffffffff, 0, 8)) == (True, 9)
print('root-sync-test: ok')
