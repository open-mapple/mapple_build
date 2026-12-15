#!/usr/bin/env python3
"""root-tweaks.py's camera_encoding() on a scratch root, as an ordinary user (ownership not checked):
an older root's CoreMedia override of SeparateCodecProcess_Encode removed (other flags kept, an emptied file
removed, none written on a stock root), Camera's Formats written once and kept when run again. Then where
launchd() puts the capture services: with mapple-captured to it; with only capture.dylib (mka CAPD=1) left with
cameracaptured; mediaserverd never keeps them.
  python3 tools/root-tweaks-test.py"""
import importlib.util, os, plistlib, tempfile

spec = importlib.util.spec_from_file_location(
    'rt', os.path.join(os.path.dirname(os.path.abspath(__file__)), 'root-tweaks.py'))
rt = importlib.util.module_from_spec(spec)
spec.loader.exec_module(rt)
rt.os.chown = lambda *a: None

FLAGS = 'private/var/preferences/FeatureFlags/Domain/CoreMedia.plist'


def encoding(flags):
    with tempfile.TemporaryDirectory() as root:
        prefs = os.path.join(root, 'private/var/mobile/Library/Preferences')
        os.makedirs(prefs)
        with open(os.path.join(prefs, 'com.apple.camera.plist'), 'wb') as f:
            plistlib.dump({'CAMUserPreferenceCaptureEncodingBehavior': 0, 'Other': 7}, f)
        if flags is not None:
            os.makedirs(os.path.dirname(os.path.join(root, FLAGS)))
            with open(os.path.join(root, FLAGS), 'wb') as f:
                plistlib.dump(flags, f)
        for _ in range(2):
            rt.camera_encoding(root)
        camera = plistlib.load(open(os.path.join(prefs, 'com.apple.camera.plist'), 'rb'))
        assert camera == {'CAMUserPreferenceCaptureEncodingBehavior': 1, 'Other': 7}, camera
        return plistlib.load(open(os.path.join(root, FLAGS), 'rb')) if os.path.exists(os.path.join(root, FLAGS)) else None


OURS = {'SeparateCodecProcess_Encode': {'Enabled': False}}
assert encoding(None) is None
assert encoding(OURS) is None
assert encoding(dict(OURS, Other={'Enabled': True})) == {'Other': {'Enabled': True}}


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
assert jobs['/b.plist']['EnvironmentVariables'] == {'MAPPLE_CAM_AE_ACK': '1', 'MAPPLE_CAM_PAR_16_9': '0'}
assert 'EnvironmentVariables' not in capture_jobs([rt.CAPTURED, rt.CAPTURE_DYLIB])['/b.plist']

jobs = capture_jobs([rt.LOGCAP])
assert jobs['/System/Library/LaunchDaemons/org.openmapple.logcap.plist']['ProgramArguments'] == [rt.LOGCAP]
assert jobs['/System/Library/LaunchDaemons/org.openmapple.logcap.plist']['RunAtLoad'] is True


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
with tempfile.TemporaryDirectory() as root:
    # commcenter staged with its program: its job added, nfcd's removed; SBRendererService at 300 MB in each table
    ld = os.path.join(root, 'System/Library/LaunchDaemons')
    os.makedirs(ld)
    os.makedirs(os.path.join(root, 'System/Library/xpc'))
    os.makedirs(os.path.join(root, 'usr/libexec'))
    open(os.path.join(root, 'usr/libexec/commcenter'), 'wb').close()
    with open(os.path.join(ld, 'org.openmapple.commcenter.plist'), 'wb') as f:
        plistlib.dump({'Label': 'org.openmapple.commcenter', 'ProgramArguments': ['/usr/libexec/commcenter']}, f)
    with open(os.path.join(ld, 'com.apple.jetsamproperties.J171.plist'), 'wb') as f:
        plistlib.dump({'Version4': {'Daemon': {'Override': {}}, 'XPCService': {'Override': {
            'com.apple.springboard.SBRendererService': {'ActiveSoftMemoryLimit': 300, 'InactiveHardMemoryLimit': 16,
                                                        'JetsamPriority': 40}}}}}, f)
    with open(os.path.join(root, 'System/Library/xpc/launchd.plist'), 'wb') as f:
        plistlib.dump({'LaunchDaemons': {'/n.plist': {'Label': 'com.apple.nfcd'}}}, f)
    rt.launchd(root, False)
    labels = [j['Label'] for j in plistlib.load(open(os.path.join(root, 'System/Library/xpc/launchd.plist'), 'rb'))[
        'LaunchDaemons'].values()]
    assert labels == ['org.openmapple.commcenter'], labels
    for t in ('J171', 'D321'):
        x = plistlib.load(open(os.path.join(ld, 'com.apple.jetsamproperties.%s.plist' % t), 'rb'))
        assert x['Version4']['XPCService']['Override']['com.apple.springboard.SBRendererService'] == {
            'ActiveSoftMemoryLimit': 300, 'InactiveHardMemoryLimit': 300, 'JetsamPriority': 40}, x

with tempfile.TemporaryDirectory() as root:
    # Kaleidoscope: a ~iphone link for each ~ipad asset, an existing name kept, and the same again on a second run
    d = os.path.join(root, 'System/Library/PrivateFrameworks/WatchFacesWallpaperSupport.framework/PlugIns/'
                     'KaleidoscopePoster.appex')
    os.makedirs(d)
    for n in ('a~ipad.png', 'b~ipad.car', 'b~iphone.car', 'c.png'):
        open(os.path.join(d, n), 'wb').close()
    rt.idiom_links(root)
    rt.idiom_links(root)
    assert sorted(os.listdir(d)) == ['a~ipad.png', 'a~iphone.png', 'b~ipad.car', 'b~iphone.car', 'c.png']
    assert os.readlink(os.path.join(d, 'a~iphone.png')) == 'a~ipad.png'
    assert not os.path.islink(os.path.join(d, 'b~iphone.car'))
print('root-tweaks-test: ok')
