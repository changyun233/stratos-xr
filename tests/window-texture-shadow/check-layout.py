#!/usr/bin/env python3
"""Verify ARM64EC size, alignment and preexisting d3d12_resource members."""
import json
import os
from pathlib import Path
import re
import shlex
import subprocess

build = Path(__file__).resolve().parents[2] / 'build'
lab = build / 'window-texture-shadow'
toolchain = build / 'fibers/toolchain/bin'
env = dict(os.environ, PATH=str(toolchain) + os.pathsep + os.environ['PATH'], TMPDIR=str(lab))


def resource_layout(obj):
    db = subprocess.check_output(['ninja', '-C', str(obj), '-t', 'compdb'], env=env, text=True)
    commands = [item for item in json.loads(db) if item['file'].endswith('/libs/vkd3d/resource.c')]
    assert len(commands) == 1
    command = iter(shlex.split(commands[0]['command']))
    filtered = []
    for arg in command:
        if arg in ('-o', '-MQ', '-MT', '-MF'):
            next(command)
        elif arg not in ('-c', '-MD', '-MMD'):
            filtered.append(arg)
    output = subprocess.check_output([*filtered, '-fsyntax-only', '-Xclang', '-fdump-record-layouts'],
                                     cwd=commands[0]['directory'], env=env, text=True, stderr=subprocess.DEVNULL)
    match = re.search(r'^\s+0 \| struct d3d12_resource\n(.*?\[sizeof=\d+, align=\d+\])',
                      output, flags=re.MULTILINE | re.DOTALL)
    if not match:
        raise RuntimeError('No actual ARM64EC resource layout in compiler output')
    rows = match.group(1).splitlines()
    return [row for row in rows if 'window_texture_shadow_tracked' not in row], rows[-1].strip()


old, size = resource_layout(build / 'window-scratch-stats/obj')
new, _ = resource_layout(lab / 'obj')
if old != new:
    raise SystemExit('d3d12_resource size, alignment or existing offsets changed')
print(size)
