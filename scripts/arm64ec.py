#!/usr/bin/env python3
"""Install or restore the experimental PE pair in the dedicated StratosXR debug app."""
import argparse
import hashlib
import shlex
import time

if __package__:
    from .phase1 import APP, ROOT, Pico, require, shortcut
else:
    from phase1 import APP, ROOT, Pico, require, shortcut

BUILD = ROOT / 'build/fibers/current'
NTDLL = '93de8cc20492f4d69f28e1e0bf02e7b902d86f9680a4f6b4591273a72f30dbe7'
FEX = 'ecbcd1c294a857216ad532661c97a60878021e206feca27d2a96e06bda930cb2'
D3D11 = 'cb71b617048d3fab02f0fbfbc9d3d83423502ddfd46b8be5def9d5986c02571d'
DXGI = '1cde15944d6f01d628c6586a639525c7ddbd83a73eebdc5a3cd7ec3364a36930'
D3D12 = 'b15ff2a95d6f8f70bbb53ff10d5921b2f1ca018baa1080279337af1751898772'
D3D12CORE = '229fcb781cdb199314f4b942ca2cfa210d5fbbbd6264957695de4f04790f1831'


def idle(p):
    require(not p.shell(f'pidof {APP}:vr_process || true'), 'Close the active WinlatorXR session first')


def deploy(p, restore, dxvk=False, vkd3d=False):
    idle(p)
    system = p.drive + '/windows/system32'
    stock = 'files/contents/Proton/11.0-2-arm64ec-7/lib/wine/aarch64-windows'
    backup = p.home + '/.stratos-arm64ec'
    p.private(f'test -f {p.drive}/"Program Files (x86)"/Steam/.stratos-1769731672 && '
              f'mkdir -p {backup}')
    ntdll = BUILD / 'wine-build/dlls/ntdll/aarch64-windows/ntdll.dll'
    fex = BUILD / 'fexbuild/Bin/libarm64ecfex.dll'
    paths = [(stock + '/ntdll.dll', ntdll, NTDLL), (system + '/ntdll.dll', ntdll, NTDLL),
             (system + '/libarm64ecfex.dll', fex, FEX)]
    if dxvk or (restore and p.private(f'if test -f {backup}/active-3; then echo yes; fi')):
        video = ROOT / 'build/video/proton-dxvk/src'
        paths += [(system + '/d3d11.dll', video / 'd3d11/d3d11.dll', D3D11),
                  (system + '/dxgi.dll', video / 'dxgi/dxgi.dll', DXGI)]
    # Backup slots are persistent even when the optional pairs are selected independently.
    slots = list(enumerate(paths))
    if vkd3d or (restore and p.private(f'if test -f {backup}/active-5; then echo yes; fi')):
        graphics = ROOT / 'build/video/proton-vkd3d/libs'
        slots += [(5, (system + '/d3d12.dll', graphics / 'd3d12/d3d12.dll', D3D12)),
                  (6, (system + '/d3d12core.dll', graphics / 'd3d12core/d3d12core.dll', D3D12CORE))]
    operations = []
    for i, (target, local, sha) in slots:
        original = f'{backup}/stock-{i}'
        previous = f'{backup}/active-{i}'
        current = p.private(f'sha256sum {target}').split()[0]
        if current != sha:
            recorded = p.private(f'if test -s {previous}; then cat {previous}; fi')
            require(current == recorded, f'Unrecognized runtime file {target}')
        elif not restore:
            p.private(f'test -f {original} || cp -p {target} {original}')
        require(p.private(f'sha256sum {original}').split()[0] == sha, 'Unexpected stock image')
        stage = target + '.stratos-new'
        if restore:
            p.private(f'cp -p {original} {stage}')
            digest = sha
        else:
            data = local.read_bytes()
            require(data[:2] == b'MZ' and (sha != NTDLL or data[64:81] == b'Wine builtin DLL\0'),
                    'Invalid PE image')
            digest = hashlib.sha256(data).hexdigest()
            p.put(stage, data)
            p.private(f'chmod 700 {stage}')
        require(p.private(f'sha256sum {stage}').split()[0] == digest, 'Transfer incomplete')
        operations.append(f'mv -f {stage} {target} && echo {digest} > {previous}')
    idle(p)
    p.private(' && '.join(operations))
    print('Restored stock DLLs' if restore else 'Installed experimental Wine PE + FEX 2610'
          + (' + Proton DXVK' if dxvk else '') + (' + Proton VKD3D' if vkd3d else ''), flush=True)


def probe(p):
    idle(p)
    name = 'StratosContext'
    entry = f'{p.desktop}/{name}.desktop'
    p.put(f'{p.base}/{name}.exe', (ROOT / 'build' / (name + '.exe')).read_bytes())
    p.put(entry, shortcut(p.id, True, host=name + '.exe',
                          extra_env={'WINEDEBUG': '-all,err+module,err+seh,trace+seh,trace+loaddll'}))
    report = f'{p.base}/context.txt'
    p.private(f': > {report}')
    directory = p.private('pwd')
    print(p.shell(shlex.join(['am', 'start', '-W', '-n', APP + '/com.winlator.xr.runtime.Pico',
                              '--ei', 'container_id', str(p.id), '--es', 'shortcut_path',
                              f'{directory}/{entry}', '--es', 'shortcut_name', name])), flush=True)
    for i in range(40):
        time.sleep(1)
        result = p.private(f'cat {report}')
        if 'result=pass' in result or (i > 5 and not p.shell(f'pidof {APP}:vr_process || true')):
            break
    print(result)
    require('result=pass' in result, 'Context probe failed')


if __name__ == '__main__':
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('action', choices=['test', 'install', 'probe', 'restore'])
    parser.add_argument('--serial', required=True)
    parser.add_argument('--dxvk', action='store_true', help='Use the Proton-pinned DXGI and D3D11 pair')
    parser.add_argument('--vkd3d', action='store_true', help='Use the experimental ARM64EC D3D12 pair')
    args = parser.parse_args()
    pico = Pico(args.serial)
    if args.action != 'probe':
        deploy(pico, args.action == 'restore', args.dxvk, args.vkd3d)
    if args.action in ('probe', 'test'):
        probe(pico)
