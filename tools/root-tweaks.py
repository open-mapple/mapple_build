#!/usr/bin/env python3
"""Apply the MT6781 bring-up changes to an iOS root made by tools/mkiosroot.sh.

  sudo root-tweaks.py MOUNTED_ROOT [DEVICE]

MOUNTED_ROOT is the HFS+ image mounted read-write (Linux: run
`fsck.hfsplus -fy` on the image, then `mount -t hfsplus -o loop,force`).
Run as root (it writes root/mobile owned files). Idempotent. This is what
turned the plain mkiosroot.sh output into the images that reach the home
screen (image versions v8-v14 in NOTES.md):

  launchd.plist   _PanicOnCrash -> _PanicOnCrasX (a crashing daemon must not
                  panic the system); CommCenter jobs removed (no baseband: it
                  crash-loops and Setup blocks on its CoreTelephony XPC); bluetoothd
                  too, unless DEVICE's device.conf has `bluetooth 1`; mediaserverd's
                  capture services (torch, capture source and session, viewfinder,
                  deferred container) to mapple-captured if the root has it, with
                  a 200 MB jetsam limit (jetsamproperties: its preview buffers and
                  photos), and AVFoundation logging the API violations it would
                  throw for (Camera.app asks the iPhone X's photo features; the
                  reason shows in the log);
                  lskdd and wifip2pd (relaunched about once a second); the cellular
                  jobs (mdinit, imcbd, telephonyd, callprovider, commcenter) mka's CELLULAR=1
                  staged in LaunchDaemons, when their programs are in the root; nfcd's
                  job removed with commcenter's
  containers      /private/var/containers/{Bundle,Data/System,Shared/SystemGroup,Temp}
                  (on iOS they live on the data volume)
  Camera.app      with our camera (mka CAPD=1): from staged_system_apps to
                  /Applications, its placeholder removed; CMCapture's J171
                  folder copied as D321
  migration       DataMigration runs once at the first boot with only
                  SystemAppMigrator (the 32 apps staged in /private/var
                  installed; the other migrators in DataClassMigrators.disabled:
                  all of them take an hour and broke SpringBoard); no
                  LastSystemVersion, which datamigrator then records itself
  audio           VirtualAudio HAL plug-in disabled (mediaserverd crash); with
                  `audio 1` in DEVICE's device.conf it stays, and the audio
                  plug-in (mapple/userland audio/build.sh) goes beside it
  MediaToolbox    StartRecorderServer=false (camera filter prewarm calls a
                  NULL OpenGL function without a GPU -> mediaserverd crash loop)
  SpringBoard     BKNoWatchdogs (one slow CPU path, no scene-create watchdog
                  kills), no cloud-configuration UI
  Setup           skipped: SetupDone, SetupFinishedAllSteps, SetupVersion 11,
                  mini-buddy flags off
  activation      mobileactivationd data ark seeded; the actual Activated state
                  comes from its Hactivation branch, selected by the /chosen
                  security-status properties in tools/mkadt.py
  jetsam          D321's table from the iPad's; our daemons' entries; lsd, installd, pkd, FileProvider and
                  containermanagerd limits raised to 128 MB; SBRendererService 300 MB
  Kaleidoscope    its poster's ~ipad assets as ~iphone symlinks
  static posters  with `static_wallpapers 1`: Mercury, Unity2025 and Pride poster extensions moved to
                  ExtensionKit/Extensions.off
  light UI        with DEVICE and `light_ui 1` in its device.conf: Reduce Motion,
                  Reduce Transparency and Prefer Cross-Fade Transitions on for
                  the mobile user
  camera          CoreMedia's SeparateCodecProcess_Encode as shipped (videocodecd
                  encodes); Camera's Formats Most Compatible (JPEG)
  passcode        LocalAuthentication's DimpleKey and DimpleKey_PassChange off
                  (no Secure Enclave: no Stolen Device Protection; the passcode
                  change goes without its ratchet and Settings shows no
                  security-delay screens); overrides naming them removed
  cellular text   SettingsCellularUI's tables as <lang>.lproj/<Table>.strings (new
                  folders where missing) from their loctables' ~iphone, else
                  ~ipad, entries (the plain ones are the keys themselves); the
                  loctables untouched
"""
import glob, importlib.util, os, plistlib, shutil, sys

BUILD, VERSION = '20H392', '16.7.16'   # replaced from the root's SystemVersion.plist in main()
MOBILE = 501


def load(path):
    with open(path, 'rb') as f:
        return plistlib.load(f)


def save(path, data, uid, gid, mode, fmt=plistlib.FMT_BINARY):
    with open(path, 'wb') as f:
        plistlib.dump(data, f, fmt=fmt)
    os.chown(path, uid, gid)
    os.chmod(path, mode)


def merge_pref(root, name, values):
    """Merge keys into /var/mobile/Library/Preferences/NAME.plist (mobile, 0600)."""
    path = os.path.join(root, 'private/var/mobile/Library/Preferences', name + '.plist')
    data = load(path) if os.path.exists(path) else {}
    data.update(values)
    save(path, data, MOBILE, MOBILE, 0o600)
    print('pref', name, sorted(values))


# Our jobs pass mapple/userland tools/launchd-add.py's check(), as mkiosroot-macos.sh's mappled does
_spec = importlib.util.spec_from_file_location(
    'launchd_add', os.path.join(os.path.dirname(os.path.abspath(__file__)), '../../../mapple/userland/tools/launchd-add.py'))
launchd_add = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(launchd_add)

CAPTURED = '/usr/libexec/mapple-captured'
CAPTURE_DYLIB = '/usr/lib/mapple/capture.dylib'
NANOREGISTRY = '/usr/libexec/mapple-nanoregistry'
NANOREGISTRY_SERVICES = ('com.apple.nano.nanoregistry.paireddeviceregistry', 'com.apple.nanoregistry.versionrequest',
                         'com.apple.nanoregistry.termsacknowledgementregistry')
LOGCAP = '/usr/libexec/logcap'
CELLULAR_JOBS = ('org.openmapple.mdinit', 'org.openmapple.imcbd', 'org.openmapple.telephonyd',
                 'org.openmapple.callprovider', 'org.openmapple.commcenter')
VIEWFINDER = 'com.apple.coremedia.cameraviewfinder'    # NSXPC, not ours to answer: left with nobody
CAPTURE_SERVICES = ('com.apple.coremedia.flashlight', 'com.apple.coremedia.capturesource',
                    'com.apple.coremedia.capturesession', VIEWFINDER,
                    'com.apple.coremedia.capture.deferred.containermanager.xpc')


def launchd(root, bluetooth):
    path = os.path.join(root, 'System/Library/xpc/launchd.plist')
    if not os.path.exists(path):
        print('skip: launchd.plist missing')
        return
    st = os.stat(path)
    plist = load(path)
    jobs = plist['LaunchDaemons']
    renamed = 0
    for job in jobs.values():
        if '_PanicOnCrash' in job:
            job['_PanicOnCrasX'] = job.pop('_PanicOnCrash')
            renamed += 1
    # no baseband; bluetoothd and fairplayd.H2 (iOS 18: .A2) restart in a loop without Bluetooth and media support.
    # While fairplayd restarts launchd holds its port, and FairPlay's clients (locationd, AppleMediaServices) wait for
    # it with no timeout: Settings hangs behind passd, which waits on locationd.
    # lskdd: its daily activity never completes, launchd starts it again at once; wifip2pd: its sandbox check of the
    # caller fails, it exits and is asked again (no AWDL here): each about once a second
    # iOS 18: cryptexd traps in libimage4 (no Image4 environment) and is kept alive until it writes its init file,
    # which it never does (no job waits on it); appprotectiond dies in its CoreData store at every start
    # griddatad (Clean Energy Charging's grid forecast) deadlocks on its own service; PowerUIAgent waits on it at start
    # and Settings > Battery waits on PowerUIAgent (isMCLSupported), with no timeout. Without the job both fail at once.
    # gpsd: no GNSS driver yet, it crashes at each start and its reports regrow coresymbolicationd's ~1 GB cache;
    # back with the GPS work in 1.1.
    # networkserviceproxy spins at about 1.5 cores and has nothing to serve here; back once we know what it waits for.
    labels = ('com.apple.CommCenter', 'com.apple.fairplayd.H2', 'com.apple.fairplayd.A2', 'com.apple.lskdd',
              'com.apple.wifip2pd', 'com.apple.security.cryptexd', 'com.apple.appprotectiond',
              'com.apple.griddatad', 'com.apple.gpsd', 'com.apple.networkserviceproxy') + \
        (() if bluetooth else ('com.apple.bluetoothd',))
    removed = [k for k, j in jobs.items() if j.get('Label') in labels]
    for k in removed:
        del jobs[k]
    # The recorder server is off (MediaToolbox below), so mediaserverd never answers its capture services, and a client
    # (SpringBoard's torch and mic indicator) waits on them with no timeout. They go to our stand-in
    # (mapple/userland tools/mapple-captured: the torch, no cameras) when the root has it; without it a lookup fails.
    # iOS 18 moved them to cameracaptured, inside a feature-flag block ("#Then"); while it holds them the stand-in
    # never starts and the torch button stays off. A root with our camera library and no stand-in (mka CAPD=1) leaves
    # them with cameracaptured, which then has our camera (with mp_capd=1).
    standin = os.path.exists(os.path.join(root, CAPTURED.lstrip('/')))
    ourcam = not standin and os.path.exists(os.path.join(root, CAPTURE_DYLIB.lstrip('/')))
    for job in jobs.values():
        if job.get('Label') == 'com.apple.mediaserverd' or (job.get('Label') == 'com.apple.cameracaptured' and
                                                            not ourcam):
            services = job.get('MachServices', {})
            for name in CAPTURE_SERVICES:
                services.pop(name, None)
                services.get('#Then', {}).pop(name, None)
        elif job.get('Label') == 'com.apple.cameracaptured':
            # our camera library: exposure changes waited for in the frames, and the sensor's 4:3 kept square
            job.setdefault('EnvironmentVariables', {}).update(MAPPLE_CAM_AE_ACK='1', MAPPLE_CAM_PAR_16_9='0')
    if standin:
        jobs['/System/Library/LaunchDaemons/org.openmapple.mapple-captured.plist'] = launchd_add.check({
            'Label': 'org.openmapple.mapple-captured',
            'Program': CAPTURED,
            'ProgramArguments': [CAPTURED],
            'MachServices': {name: True for name in CAPTURE_SERVICES if name != VIEWFINDER},
            'UserName': 'root',
            'StandardErrorPath': '/dev/console',
        })
    # An iPadOS root has no nanoregistryd; presented as an iPhone, donotdisturbd waits for the paired-watch registry
    # while it starts, and everything that asks it waits behind it. Our stand-in answers "no paired watch".
    registry = os.path.exists(os.path.join(root, NANOREGISTRY.lstrip('/'))) and \
        not any(j.get('Label') == 'com.apple.nanoregistryd' for j in jobs.values())
    if registry:
        jobs['/System/Library/LaunchDaemons/org.openmapple.mapple-nanoregistry.plist'] = launchd_add.check({
            'Label': 'org.openmapple.mapple-nanoregistry',
            'Program': NANOREGISTRY,
            'ProgramArguments': [NANOREGISTRY],
            'MachServices': {name: True for name in NANOREGISTRY_SERVICES},
            'RunAtLoad': True,      # running before donotdisturbd asks
            'KeepAlive': True,
            'UserName': 'root',
            'JetsamProperties': {'JetsamPriority': 180, 'JetsamMemoryLimit': -1},
            'EnablePressuredExit': False,
            'StandardErrorPath': '/private/var/log/mapple-nanoregistry.log',      # as root: it may write there
        })
    # logd never trims its store on this root: logcap does, once an hour
    logcap = os.path.exists(os.path.join(root, LOGCAP.lstrip('/')))
    if logcap:
        jobs['/System/Library/LaunchDaemons/org.openmapple.logcap.plist'] = launchd_add.check({
            'Label': 'org.openmapple.logcap',
            'Program': LOGCAP,
            'ProgramArguments': [LOGCAP],
            'RunAtLoad': True,
            'KeepAlive': True,
            'UserName': 'root',
            'StandardOutPath': '/private/var/log/logcap.log',
            'StandardErrorPath': '/private/var/log/logcap.log',
        })
    # Cellular (mka's CELLULAR=1): the jobs it staged in LaunchDaemons, each when its program is in the root too
    cellular = []
    for label in CELLULAR_JOBS:
        staged = os.path.join(root, 'System/Library/LaunchDaemons', label + '.plist')
        if os.path.exists(staged):
            job = load(staged)
            if os.path.exists(os.path.join(root, job['ProgramArguments'][0].lstrip('/'))):
                jobs['/System/Library/LaunchDaemons/%s.plist' % label] = launchd_add.check(job)
                cellular.append(label)
    # With our commcenter the root has a baseband (HasBaseband true): nfcd then opens Apple's baseband controller
    # itself and aborts in TelephonyBasebandCreateController, again at every relaunch.
    if 'org.openmapple.commcenter' in cellular:
        for k in [k for k, j in jobs.items() if j.get('Label') == 'com.apple.nfcd']:
            del jobs[k]
            removed.append(k)
    save(path, plist, st.st_uid, st.st_gid, st.st_mode & 0o7777)
    print(f'launchd.plist: {renamed} _PanicOnCrash renamed, {len(removed)} jobs removed, capture services to '
          f'{"mapple-captured" if standin else "cameracaptured" if ourcam else "nobody"}, paired-watch registry '
          f'{"to mapple-nanoregistry" if registry else "left"}, logcap {"started" if logcap else "absent"}, '
          f'cellular jobs: {", ".join(cellular) or "none"}')
    # launchd's per-model jetsam table; without an entry a daemon gets a few MB
    # launchd reads its jetsam table by hw.targettype (D321, the iPhone XS presentation); an iPadOS root ships only its
    # iPads' (J171, J172), so no daemon got a jetsam priority or limit
    d = os.path.join(root, 'System/Library/LaunchDaemons')
    dst = os.path.join(d, 'com.apple.jetsamproperties.D321.plist')
    src = sorted(glob.glob(os.path.join(d, 'com.apple.jetsamproperties.J*.plist')))
    if src and not os.path.exists(dst):
        shutil.copy2(src[0], dst)
        print('jetsam: %s as %s' % (os.path.basename(src[0]), os.path.basename(dst)))
    # With a table loaded launchd takes our daemons' bands and limits from it, not from their jobs: without an entry
    # a daemon gets the table's default (band 40, 6 MB). mappled's job is added after this script (mkiosroot-macos.sh).
    entries = {
        'org.openmapple.mappled': {'JetsamPriority': 180, 'ActiveSoftMemoryLimit': -1, 'InactiveHardMemoryLimit': -1},
        'org.openmapple.mapple-nanoregistry': {
            'JetsamPriority': 180, 'ActiveSoftMemoryLimit': -1, 'InactiveHardMemoryLimit': -1},
        'org.openmapple.mapple-captured': {'JetsamPriority': 140, 'ActiveSoftMemoryLimit': 200,
                                           'InactiveHardMemoryLimit': 200},
        # the iPhone's entry has no inactive limit, so the default 6 MB; the iPadOS agent idles at ~8 MB and was killed
        # each time it went idle
        'com.apple.iconservices.iconservicesagent': {'JetsamPriority': 140, 'ActiveSoftMemoryLimit': 20,
                                                     'InactiveHardMemoryLimit': 20},
    }
    # the cellular daemons, only in a root that has them: above the UI's bands, as mappled (a call outlives SpringBoard)
    entries.update({label: {'JetsamPriority': 180, 'ActiveSoftMemoryLimit': -1, 'InactiveHardMemoryLimit': -1}
                    for label in cellular})
    tables = glob.glob(os.path.join(root, 'System/Library/LaunchDaemons/com.apple.jetsamproperties.*.plist'))
    for path in tables:
        st = os.stat(path)
        data = load(path)
        try:
            override = data['Version4']['Daemon']['Override']
            override.update(entries)
            floor_limits(override)
            # SpringBoard's renderer holds the home screen's poster textures; at the table's 16 MB inactive limit it
            # was killed each time it went inactive
            xpc = data['Version4']['XPCService']['Override']
            xpc['com.apple.springboard.SBRendererService'] = dict(
                xpc.get('com.apple.springboard.SBRendererService', {}),
                ActiveSoftMemoryLimit=300, InactiveHardMemoryLimit=300)
        except KeyError:
            print('skip: jetsam table shape differs in', os.path.basename(path))
            continue
        save(path, data, st.st_uid, st.st_gid, st.st_mode & 0o7777)
        print('jetsam: our daemons in', os.path.basename(path))
    if standin or ourcam:
        merge_pref(root, 'com.apple.avfoundation', {'avcapture_pardon_api_violations': 1})


def containers(root):
    base = os.path.join(root, 'private/var/containers')
    for sub, uid in (('Bundle', 33), ('Data/System', 0), ('Shared/SystemGroup', 0), ('Temp', 0)):
        d = os.path.join(base, sub)
        if not os.path.isdir(d):
            os.makedirs(d)
            os.chown(d, uid, uid)
            os.chmod(d, 0o755)
            print('mkdir', d)


def find_container(root, kind, identifier):
    for meta in glob.glob(os.path.join(root, 'private/var/containers', kind, '*',
                                       '.com.apple.mobile_container_manager.metadata.plist')):
        if load(meta).get('MCMMetadataIdentifier') == identifier:
            return os.path.dirname(meta)
    return None


def activation(root):
    c = find_container(root, 'Data/System', 'com.apple.mobileactivationd')
    if c is None:
        print('skip: no mobileactivationd system container in the image (data ark)')
        return
    d = os.path.join(c, 'Library/internal')
    os.makedirs(d, exist_ok=True)
    os.chown(d, MOBILE, MOBILE)
    os.chmod(d, 0o755)
    save(os.path.join(d, 'data_ark.plist'), {
        '-ActivationState': 'Activated', '-BrickState': False,
        '-BuildVersion': BUILD, '-ProductVersion': VERSION,
        '-DataMigrationCompleted': True, '-PreSydroDataMigrationCompleted': True,
    }, MOBILE, MOBILE, 0o600)
    print('data ark', d)


def audio(root, plugin):
    top = os.path.join(os.path.dirname(os.path.abspath(__file__)), '../../..')
    if plugin and not os.path.isdir(os.path.join(root, 'System/Library/Audio/Plug-Ins/HAL/MappleAudio.driver')) and \
            not os.path.isdir(os.path.join(top, 'mapple/userland/audio/out/MappleAudio.driver')):
        print('skip: no MappleAudio.driver built for this root; audio left as shipped')
        return
    src = os.path.join(root, 'Library/Audio/Plug-Ins/HAL/VirtualAudio.plugin')
    dst_dir = os.path.join(root, 'Library/Audio/Plug-Ins/HAL.disabled')
    if plugin:
        # VirtualAudio routes iOS's sound to MappleAudio's "Speaker"; put back if an earlier run moved it
        if os.path.exists(os.path.join(dst_dir, 'VirtualAudio.plugin')) and not os.path.exists(src):
            os.makedirs(os.path.dirname(src), exist_ok=True)
            shutil.move(os.path.join(dst_dir, 'VirtualAudio.plugin'), src)
            print('VirtualAudio.plugin enabled again')
        dst = os.path.join(root, 'System/Library/Audio/Plug-Ins/HAL/MappleAudio.driver')
        if not os.path.isdir(dst):   # mka puts it on the root first
            top = os.path.join(os.path.dirname(os.path.abspath(__file__)), '../../..')
            bundle = os.path.join(top, 'mapple/userland/audio/out/MappleAudio.driver')
            if not os.path.isdir(bundle):
                sys.exit(bundle + ' missing: mapple/userland/audio/build.sh first')
            shutil.copytree(bundle, dst)
        for d, _, files in os.walk(dst):
            os.chown(d, 0, 0)
            os.chmod(d, 0o755)
            for f in files:
                os.chown(os.path.join(d, f), 0, 0)
                os.chmod(os.path.join(d, f), 0o755 if f == 'MappleAudio' else 0o644)
        print('MappleAudio.driver installed')
    elif os.path.exists(src):
        os.makedirs(dst_dir, exist_ok=True)
        shutil.move(src, dst_dir)
        print('VirtualAudio.plugin disabled')
    for conf in glob.glob(os.path.join(root, 'System/Library/Frameworks/MediaToolbox.framework/*/SubServerConfiguration.plist')):
        st = os.stat(conf)
        data = load(conf)
        if 'StartRecorderServer' not in data:
            print('skip: no StartRecorderServer key in', os.path.relpath(conf, root))
            continue
        data['StartRecorderServer'] = False
        save(conf, data, st.st_uid, st.st_gid, st.st_mode & 0o7777, plistlib.FMT_XML)
        print('StartRecorderServer off', os.path.relpath(conf, root))


def camera_app(root):
    # iPadOS 18's Camera.app is a staged system app (/private/var/staged_system_apps, a placeholder in
    # System/Library/AppPlaceholders) that SystemAppMigrator installs at the first boot, or skips (it did on our
    # roots). A root with our camera (mka CAPD=1) gets it where iOS 16 has it, in /Applications, and no placeholder,
    # so the migrator has nothing of it to skip or demote.
    if os.path.exists(os.path.join(root, CAPTURED.lstrip('/'))) or \
            not os.path.exists(os.path.join(root, CAPTURE_DYLIB.lstrip('/'))):
        return
    staged = os.path.join(root, 'private/var/staged_system_apps/Camera.app')
    app = os.path.join(root, 'Applications/Camera.app')
    if os.path.isdir(staged) and not os.path.exists(app):
        shutil.move(staged, app)
    placeholder = os.path.join(root, 'System/Library/AppPlaceholders/Camera.app')
    if os.path.isdir(placeholder):
        shutil.rmtree(placeholder)
    print('camera app:', 'in /Applications' if os.path.isdir(app) else 'NOT FOUND')
    # CMCapture reads its devices and formats (AVCaptureSession.plist, CameraSetup.plist) from a folder named by
    # hw.model without its AP (D321); an iPadOS root has only its iPads' (J171, J172, the same files).
    cmc = os.path.join(root, 'System/Library/PrivateFrameworks/CMCapture.framework')
    src = sorted(glob.glob(os.path.join(cmc, 'J*')))
    if src and not os.path.exists(os.path.join(cmc, 'D321')):
        shutil.copytree(src[0], os.path.join(cmc, 'D321'))
        print('camera: CMCapture %s as D321' % os.path.basename(src[0]))


def migration(root):
    merge_pref(root, 'com.apple.migration', {
        'DMUserDataDisposition': {'SyntheticDidUpgrade': False, 'buildVersion': BUILD}})
    path = os.path.join(root, 'private/var/mobile/Library/Preferences/com.apple.migration.plist')
    data = load(path)
    if data.pop('LastSystemVersion', None) is not None:
        save(path, data, MOBILE, MOBILE, 0o600)
    src = os.path.join(root, 'System/Library/DataClassMigrators')
    dst = src + '.disabled'
    if not os.path.isdir(src):
        print('skip: no DataClassMigrators')
        return
    moved = [m for m in sorted(os.listdir(src)) if m != 'SystemAppMigrator.migrator']
    if moved:
        if not os.path.isdir(dst):
            st = os.stat(src)
            os.mkdir(dst)
            os.chown(dst, st.st_uid, st.st_gid)
            os.chmod(dst, st.st_mode & 0o7777)
        for m in moved:
            shutil.move(os.path.join(src, m), os.path.join(dst, m))
    print(f'migration: SystemAppMigrator alone, {len(moved)} migrators to DataClassMigrators.disabled')


def device_conf(name):
    """The settings of `device NAME` in device/*/NAME/device.conf of this checkout."""
    top = os.path.join(os.path.dirname(os.path.abspath(__file__)), '../../..')
    paths = glob.glob(os.path.join(top, 'device/*', name, 'device.conf'))
    if len(paths) != 1:
        sys.exit('no device.conf for ' + name)
    conf, inside = {}, False
    for line in open(paths[0]):
        if line.startswith('device '):
            inside = line.split()[1] == name
        elif inside and line.startswith('\t'):
            key, _, value = line.strip().partition('\t')
            conf[key] = value
    return conf


def light_ui(root):
    # the keys libAccessibility's setters write (_AXSSetReduceMotionEnabled,
    # _AXSSetEnhanceBackgroundContrastEnabled, _AXSSetReduceMotionReduceSlideTransitionsEnabled);
    # AXSDidResetD22Preferences: AccessibilitySettingsLoader's one-time _resetD22ReduceMotion is done already
    merge_pref(root, 'com.apple.Accessibility', {
        'ReduceMotionEnabled': True,
        'EnhancedBackgroundContrastEnabled': True,
        'ReduceMotionReduceSlideTransitionsPreference': True,
        'AXSDidResetD22Preferences': True})


def event_timing(root):
    # UIKit looks the profiles up by the ADT's target (D321, the iPhone XS presentation); an iPadOS root ships only
    # its iPads' (J171, J172). Without D321.Default.plist SpringBoard shows "Misconfigured Device" at every boot.
    d = os.path.join(root, 'System/Library/EventTimingProfiles')
    for kind in ('Default', 'Touch'):
        dst = os.path.join(d, 'D321.%s.plist' % kind)
        src = sorted(glob.glob(os.path.join(d, 'J*.%s.plist' % kind)))
        if os.path.exists(dst) or not src:
            continue
        shutil.copy2(src[0], dst)
        print('event timing: %s as %s' % (os.path.basename(src[0]), os.path.basename(dst)))


def cellular_strings(root):
    # SettingsCellularUI's Cellular and Aries tables carry their text only under "<lang>~iphone" or "<lang>~ipad" (the
    # iPad root's); the plain "<lang>" entries map each key to itself, so the presented iPhone, which looks up ~iphone,
    # shows "CELLULAR_TITLE". A <lang>.lproj/<Table>.strings beside the loctable is used instead of it, so each gets one
    # built from the loctable's own entries (~iphone, else ~ipad, over the plain ones). The loctables stay as they are.
    d = os.path.join(root, 'System/Library/PrivateFrameworks/SettingsCellularUI.framework')
    if not os.path.isdir(d):
        return
    fw = os.stat(d)
    for path in sorted(glob.glob(os.path.join(d, '*.loctable'))):
        table = os.path.basename(path)[:-len('.loctable')]
        before = open(path, 'rb').read()
        try:
            lt = plistlib.loads(before)
        except plistlib.InvalidFileException:
            continue
        langs = sorted({k.rsplit('~', 1)[0] for k in lt if k.endswith(('~iphone', '~ipad'))})
        n = 0
        for lang in langs:
            variant = lt.get(lang + '~iphone') or lt.get(lang + '~ipad')
            if not isinstance(variant, dict):
                continue
            lproj = os.path.join(d, lang + '.lproj')
            dst = os.path.join(lproj, table + '.strings')
            if os.path.exists(dst):
                continue
            if not os.path.isdir(lproj):
                os.mkdir(lproj)
                os.chown(lproj, fw.st_uid, fw.st_gid)
                os.chmod(lproj, 0o755)
            strings = dict(lt.get(lang) or {})
            strings.update(variant)
            st = os.stat(path)
            save(dst, strings, st.st_uid, st.st_gid, 0o644)
            n += 1
        if open(path, 'rb').read() != before:
            sys.exit('cellular strings: %s changed' % os.path.basename(path))
        if n:
            print('cellular strings: %s for %d languages' % (table, n))


def boot_logo(root):
    # ProgressUI asks UIKit for "apple-logo" and "apple-logo-black"; an iPadOS root has them only as ~ipad, which an
    # iPhone presentation never matches, so the boot and migration screens show the bar alone. The iPad art under the
    # iPhone names (a copy inside the image).
    d = os.path.join(root, 'System/Library/PrivateFrameworks/ProgressUI.framework')
    for name in ('apple-logo', 'apple-logo-black'):
        src = os.path.join(d, '%s@2x~ipad.png' % name)
        for scale in (2, 3):
            dst = os.path.join(d, '%s@%dx~iphone.png' % (name, scale))
            if os.path.exists(src) and not os.path.exists(dst):
                shutil.copy2(src, dst)
                print('boot logo: %s as %s' % (os.path.basename(src), os.path.basename(dst)))


# LaunchServices' database is rebuilt from nothing after a reboot that changed apps; the iPhone's few-MB limits let jetsam
# kill lsd (and the installers around it) halfway, and apps installed from a file then don't launch
FLOORED = ('com.apple.lsd', 'com.apple.mobile.installd', 'com.apple.pluginkit.pkd', 'com.apple.FileProvider',
           'com.apple.containermanagerd')
FLOOR_MB = 128


def floor_limits(override):
    for label in [l for l in override if l in FLOORED or l.startswith(tuple(f + '.' for f in FLOORED))]:
        e = dict(override[label])
        for key in ('ActiveSoftMemoryLimit', 'InactiveHardMemoryLimit'):
            if e.get(key, 0) != -1:
                e[key] = max(e.get(key, 0), FLOOR_MB)
        override[label] = e


def static_wallpapers(root):
    # the animated posters (each a full-screen shader per frame) are more than this GPU draws smoothly or coolly; moved
    # aside, not deleted: move them back to restore them. The gallery keeps the static kinds.
    d = os.path.join(root, 'System/Library/ExtensionKit/Extensions')
    off = d + '.off'
    for name in ('MercuryPosterExtension.appex', 'Unity2025Poster.appex', 'PridePosterExtension.appex'):
        if os.path.isdir(os.path.join(d, name)):
            os.makedirs(off, exist_ok=True)
            shutil.move(os.path.join(d, name), os.path.join(off, name))
            print('static wallpapers: %s moved to Extensions.off' % name)


def idiom_links(root):
    # Kaleidoscope's poster asks for its ~iphone assets (the presented idiom); the iPadOS root has only ~ipad ones.
    # Each NAME~ipad.EXT gets a NAME~iphone.EXT symlink beside it, unless that name exists.
    d = os.path.join(root, 'System/Library/PrivateFrameworks/WatchFacesWallpaperSupport.framework/PlugIns/'
                     'KaleidoscopePoster.appex')
    if not os.path.isdir(d):
        return
    made = 0
    for name in sorted(os.listdir(d)):
        if '~ipad.' in name:
            link = os.path.join(d, name.replace('~ipad.', '~iphone.', 1))
            if not os.path.lexists(link):
                os.symlink(name, link)
                made += 1
    print('kaleidoscope: %d ~iphone links' % made)


def wallpapers(root):
    # WallpaperKit reads Wallpapers~<idiom>.plist, DefaultWallpapers~<idiom>.plist and Collections/Collections~<idiom>.plist;
    # an iPadOS root has only ~ipad.
    d = os.path.join(root, 'Library/Wallpaper')
    for name in ('Wallpapers', 'DefaultWallpapers', 'Collections/Collections'):
        src, dst = os.path.join(d, name + '~ipad.plist'), os.path.join(d, name + '~iphone.plist')
        if os.path.exists(src) and not os.path.exists(dst):
            shutil.copy2(src, dst)
            print('wallpaper: %s as %s' % (os.path.basename(src), os.path.basename(dst)))


def camera_encoding(root):
    # No HEVC encoder here (AVE is the iPhone's). CoreMedia's SeparateCodecProcess_Encode stays on, as shipped:
    # videocodecd runs other processes' encodes, with our H.264 encoder from videoencoder.dylib (mp_vcd=1). Older
    # roots turned it off in the feature-flag override; that entry is removed. Camera's Formats are Most Compatible,
    # JPEG photos (CameraUI takes CAMUserPreferenceCaptureEncodingBehavior 1 as no HEVC).
    path = os.path.join(root, 'private/var/preferences/FeatureFlags/Domain/CoreMedia.plist')
    if os.path.exists(path):
        data = load(path)
        if data.pop('SeparateCodecProcess_Encode', None) is not None:
            if data:
                save(path, data, 0, 0, 0o644)
            else:
                os.remove(path)
            print('feature flag CoreMedia/SeparateCodecProcess_Encode as shipped')
    merge_pref(root, 'com.apple.camera', {'CAMUserPreferenceCaptureEncodingBehavior': 1})


def passcode_flags(root):
    # Stolen Device Protection's ratchet needs the Secure Enclave (ACM answers -5 here): DimpleKey_PassChange makes
    # the passcode change wait on it, DimpleKey shows the protection and its security delay in Settings > Passcode.
    flags = ('DimpleKey', 'DimpleKey_PassChange')
    path = os.path.join(root, 'System/Library/FeatureFlags/Domain/LocalAuthentication.plist')
    if not os.path.exists(path):
        print('skip: LocalAuthentication feature flags missing')
        return
    data = load(path)
    if any(data.get(f) != {'Enabled': False} for f in flags):
        for f in flags:
            data[f] = {'Enabled': False}
        st = os.stat(path)
        save(path, data, st.st_uid, st.st_gid, st.st_mode & 0o7777, plistlib.FMT_XML)
    for o in glob.glob(os.path.join(root, 'private/var/preferences/FeatureFlags/**/LocalAuthentication.plist'),
                       recursive=True):
        od = load(o)
        if [f for f in flags if od.pop(f, None) is not None]:
            if od:
                st = os.stat(o)
                save(o, od, st.st_uid, st.st_gid, st.st_mode & 0o7777)
            else:
                os.remove(o)
            print('feature flags: override removed from', o[len(root):])
    print('feature flags: LocalAuthentication DimpleKey, DimpleKey_PassChange off')


def main():
    if len(sys.argv) not in (2, 3) or not os.path.isdir(os.path.join(sys.argv[1], 'System/Library/xpc')):
        sys.exit(__doc__)
    root = sys.argv[1]
    global BUILD, VERSION
    try:
        sv = load(os.path.join(root, 'System/Library/CoreServices/SystemVersion.plist'))
        BUILD, VERSION = sv['ProductBuildVersion'], sv['ProductVersion']
    except (OSError, KeyError):
        pass
    print('root', VERSION, BUILD)
    conf = device_conf(sys.argv[2]) if len(sys.argv) == 3 else {}
    launchd(root, conf.get('bluetooth') == '1')
    containers(root)
    activation(root)
    audio(root, conf.get('audio') == '1')
    camera_app(root)
    migration(root)
    event_timing(root)
    cellular_strings(root)
    boot_logo(root)
    wallpapers(root)
    idiom_links(root)
    camera_encoding(root)
    passcode_flags(root)
    merge_pref(root, 'com.apple.springboard', {
        'BKNoWatchdogs': True,
        'FBLaunchWatchdogExceptions': {'com.apple.purplebuddy': 100.0},
        'MCForceShowCloudConfigurationUI': False})
    merge_pref(root, 'com.apple.purplebuddy', {
        'SetupDone': True, 'SetupFinishedAllSteps': True, 'SetupVersion': 11,
        'daemonizeNeedsToRun': False})
    merge_pref(root, 'com.apple.purplebuddy.notbackedup', {
        k: False for k in ('ShouldRunDiagnosticsMiniBuddy', 'ShouldRunHSA2MiniBuddy',
                           'ShouldRunKeychainSyncMiniBuddy', 'ShouldRunMesaMiniBuddy',
                           'ShouldRunPaymentMiniBuddy', 'ShouldRunStandardMiniBuddy',
                           'SilentICDPUpgrade')})
    merge_pref(root, 'com.apple.managedconfiguration.notbackedup', {
        'LockdownActivationIndicatesCloudConfigurationAvailable': False})
    if conf.get('light_ui') == '1':
        light_ui(root)
    if conf.get('static_wallpapers') == '1':
        static_wallpapers(root)


if __name__ == '__main__':
    main()
