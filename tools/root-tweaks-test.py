#!/usr/bin/env python3
"""root-tweaks.py's camera_encoding() on a scratch root, as an ordinary user (ownership not checked):
the CoreMedia feature-flag override and Camera's Formats, written once and kept when run again. Then where
launchd() puts the capture services: with mapple-captured to it; with only capture.dylib (mka CAPD=1) left with
cameracaptured; mediaserverd never keeps them.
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


def capture_jobs(files):
    with tempfile.TemporaryDirectory() as root:
        os.makedirs(os.path.join(root, 'System/Library/xpc'))
        os.makedirs(os.path.join(root, 'private/var/mobile/Library/Preferences'))
        for f in files:
            os.makedirs(os.path.dirname(os.path.join(root, f.lstrip('/'))), exist_ok=True)
            open(os.path.join(root, f.lstrip('/')), 'wb').close()
        jobs = {'/a.plist': {'Label': 'com.apple.mediaserverd', 'MachServices': {rt.CAPTURE_SERVICES[0]: True}},
                '/b.plist': {'Label': 'com.apple.cameracaptured',
                             'MachServices': {'#Then': {n: True for n in rt.CAPTURE_SERVICES}, 'other': True}}}
        with open(os.path.join(root, 'System/Library/xpc/launchd.plist'), 'wb') as f:
            plistlib.dump({'LaunchDaemons': jobs}, f)
        rt.launchd(root, False)
        return plistlib.load(open(os.path.join(root, 'System/Library/xpc/launchd.plist'), 'rb'))['LaunchDaemons']


jobs = capture_jobs([rt.CAPTURED, rt.CAPTURE_DYLIB])
assert jobs['/b.plist']['MachServices'] == {'#Then': {}, 'other': True} and jobs['/a.plist']['MachServices'] == {}
assert any(j['Label'] == 'org.openmapple.mapple-captured' for j in jobs.values())
jobs = capture_jobs([rt.CAPTURE_DYLIB])
assert jobs['/b.plist']['MachServices']['#Then'] == {n: True for n in rt.CAPTURE_SERVICES}, jobs['/b.plist']
assert jobs['/a.plist']['MachServices'] == {} and len(jobs) == 2


def camera_layout(files):
    with tempfile.TemporaryDirectory() as root:
        for f in files:
            os.makedirs(os.path.join(root, os.path.dirname(f.lstrip('/'))), exist_ok=True)
            open(os.path.join(root, f.lstrip('/')), 'wb').close()
        for d in ('private/var/staged_system_apps/Camera.app', 'System/Library/AppPlaceholders/Camera.app'):
            os.makedirs(os.path.join(root, d))
            open(os.path.join(root, d, 'Info.plist'), 'wb').close()
        cmc = 'System/Library/PrivateFrameworks/CMCapture.framework/'
        for m in ('J171', 'J172'):
            os.makedirs(os.path.join(root, cmc + m))
            open(os.path.join(root, cmc + m, 'AVCaptureSession.plist'), 'wb').close()
        rt.camera_app(root)
        return [d for d in ('Applications/Camera.app', 'private/var/staged_system_apps/Camera.app',
                            'System/Library/AppPlaceholders/Camera.app', cmc + 'D321/AVCaptureSession.plist')
                if os.path.exists(os.path.join(root, d))]


assert camera_layout([rt.CAPTURE_DYLIB]) == ['Applications/Camera.app',
                                             'System/Library/PrivateFrameworks/CMCapture.framework/D321/AVCaptureSession.plist']
assert camera_layout([rt.CAPTURE_DYLIB, rt.CAPTURED]) == ['private/var/staged_system_apps/Camera.app',
                                                          'System/Library/AppPlaceholders/Camera.app']
print('root-tweaks-test: ok')
