#!/usr/bin/env python3
"""root-tweaks.py's camera_encoding() on a scratch root, as an ordinary user (ownership not checked):
the CoreMedia feature-flag override and Camera's Formats, written once and kept when run again.
  python3 tools/root-tweaks-test.py"""
import importlib.util, os, plistlib, tempfile

spec = importlib.util.spec_from_file_location(
    'rt', os.path.join(os.path.dirname(os.path.abspath(__file__)), 'root-tweaks.py'))
rt = importlib.util.module_from_spec(spec)
spec.loader.exec_module(rt)
rt.os.chown = lambda *a: None

with tempfile.TemporaryDirectory() as root:
    prefs = os.path.join(root, 'private/var/mobile/Library/Preferences')
    os.makedirs(prefs)
    with open(os.path.join(prefs, 'com.apple.camera.plist'), 'wb') as f:
        plistlib.dump({'CAMUserPreferenceCaptureEncodingBehavior': 0, 'Other': 7}, f)
    for _ in range(2):
        rt.camera_encoding(root)
    flags = plistlib.load(open(os.path.join(root, 'private/var/preferences/FeatureFlags/Domain/CoreMedia.plist'), 'rb'))
    camera = plistlib.load(open(os.path.join(prefs, 'com.apple.camera.plist'), 'rb'))
    assert flags == {'SeparateCodecProcess_Encode': {'Enabled': False}}, flags
    assert camera == {'CAMUserPreferenceCaptureEncodingBehavior': 1, 'Other': 7}, camera
print('root-tweaks-test: ok')
