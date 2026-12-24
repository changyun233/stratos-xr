"""Verify or restore the managed Direct MF buffer-pool PE in an idle xuser-4."""

import argparse
import os
import subprocess

if __package__:
    from . import window_fex as fex, window_mf_pool as pool
else:
    import window_fex as fex
    import window_mf_pool as pool


DIRECT = f"{fex.DRIVE}/stratos-xr/vr/direct"
BACKUP = f"{DIRECT}/winegstreamer.before"
PAIR = f"{DIRECT}/mf-pool"

_GUARD = f'''
target={pool.TARGET}
backup={BACKUP}
pair={PAIR}
unix={pool.LIB}
owner=$(id -u)
regular() {{ test -f "$1" && test ! -L "$1" && test "$(stat -c %u "$1")" = "$owner"; }}
safe_dir() {{ test -d "$1" && test ! -L "$1" && test "$(stat -c %u "$1")" = "$owner"; }}
digest() {{ sha256sum "$1" | cut -d' ' -f1; }}
idle() {{
    names=$(ps -A -o NAME)
    if printf '%s\n' "$names" | grep -Eiq '(wineserver(64)?|FlightSimulator2024[.]exe|steam(webhelper)?[.]exe|dockhost[.]exe|WinHandler[.]exe)$'; then
        exit 1
    fi
}}
idle
for path in {fex.HOME} {fex.HOME}/.wine {fex.DRIVE} {fex.DRIVE}/windows {fex.DRIVE}/windows/system32 \
    {fex.DRIVE}/stratos-xr {DIRECT.rsplit('/', 1)[0]} {DIRECT}; do
    safe_dir "$path" || exit 1
done
regular {DIRECT.rsplit('/', 1)[0]}/.stratos-test
regular "$target"
regular "$unix"
test "$(digest "$unix")" = {pool.UNIX}
test ! -L "$backup"
if test -e "$backup"; then
    regular "$backup"
    test "$(digest "$backup")" = {pool.STOCK}
fi
before=$(digest "$target")
'''

_PREPARE = f'''test "$before" = {pool.STOCK}
for path in "$pair" "$pair/aarch64-windows" "$pair/aarch64-unix"; do
    test ! -L "$path"
    if ! test -e "$path"; then mkdir "$path"; fi
    safe_dir "$path" || exit 1
done
paired_unix="$pair/aarch64-unix/{pool.MODULE}.so"
test ! -L "$paired_unix"
tmp=
trap 'if test -n "$tmp"; then rm -f "$tmp"; fi' EXIT
if ! test -e "$backup"; then
    tmp=$(mktemp "$backup.XXXXXX")
    cp -p "$target" "$tmp"
    test "$(digest "$tmp")" = {pool.STOCK}
    ln "$tmp" "$backup"
    rm "$tmp"
    tmp=
fi
regular "$backup"
test "$(digest "$backup")" = {pool.STOCK}
if ! test -e "$paired_unix"; then
    tmp=$(mktemp "$paired_unix.XXXXXX")
    cp -p "$unix" "$tmp"
    test "$(digest "$tmp")" = {pool.UNIX}
    ln "$tmp" "$paired_unix"
fi
regular "$paired_unix"
test "$(digest "$paired_unix")" = {pool.UNIX}
after={pool.STOCK}
'''

_STAGE = f'''test "$before" = {pool.STOCK}
regular "$backup"
safe_dir "$pair"
safe_dir "$pair/aarch64-windows"
candidate="$pair/aarch64-windows/{pool.MODULE}.dll"
test ! -L "$candidate"
tmp=$(mktemp "$candidate.XXXXXX")
trap 'rm -f "$tmp"' EXIT
cat > "$tmp"
test "$(digest "$tmp")" = {pool.EXPECTED}
idle
regular "$target"
test "$(digest "$target")" = "$before"
test ! -L "$candidate"
if ! test -e "$candidate"; then ln "$tmp" "$candidate"; fi
regular "$candidate"
test "$(digest "$candidate")" = {pool.EXPECTED}
after={pool.STOCK}
'''

_PAIR = f'''
regular "$backup"
safe_dir "$pair"
safe_dir "$pair/aarch64-windows"
safe_dir "$pair/aarch64-unix"
candidate="$pair/aarch64-windows/{pool.MODULE}.dll"
paired_unix="$pair/aarch64-unix/{pool.MODULE}.so"
regular "$candidate"
regular "$paired_unix"
test "$(digest "$candidate")" = {pool.EXPECTED}
test "$(digest "$paired_unix")" = {pool.UNIX}
'''

_SWAP = '''
tmp=$(mktemp "$target.mf-pool.XXXXXX")
trap 'rm -f "$tmp"' EXIT
cp -p "$source" "$tmp"
test "$(digest "$tmp")" = "$after"
idle
regular "$target"
regular "$source"
test "$(digest "$target")" = "$before"
test "$(digest "$source")" = "$after"
mv -f "$tmp" "$target"
'''

_ACTIONS = {
    "prepare": _PREPARE,
    "stage": _STAGE,
    "verify-stock": f'test "$before" = {pool.STOCK}\nafter={pool.STOCK}\n',
    "verify-active": _PAIR + f'test "$before" = {pool.EXPECTED}\nafter={pool.EXPECTED}\n',
    "install": _PAIR + f'test "$before" = {pool.STOCK}\nsource=$candidate\nafter={pool.EXPECTED}\n' + _SWAP,
    "restore": f'''
case "$before" in {pool.STOCK}|{pool.EXPECTED}) ;; *) exit 1 ;; esac
after={pool.STOCK}
if test "$before" != "$after"; then
    regular "$backup"
    source=$backup
''' + _SWAP + '''
fi
''',
}

_RESULT = '''
regular "$target"
test "$(digest "$target")" = "$after"
printf 'before=%s after=%s\n' "$before" "$after"
'''


def switch(action, data=None):
    if action not in _ACTIONS or (action == "stage") != (data is not None):
        raise ValueError("Unknown Direct MF-pool action or unexpected payload")
    return fex.private(_GUARD + _ACTIONS[action] + _RESULT, data).decode("ascii").strip()


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("action", choices=("verify-stock", "verify-active", "restore"))
    args = parser.parse_args(argv)
    if not os.environ.get("ANDROID_SERIAL"):
        parser.error("Select the verified target with ANDROID_SERIAL")
    try:
        print(switch(args.action))
    except (OSError, ValueError, subprocess.SubprocessError):
        parser.exit(1, "Direct MF-pool verification rejected the current prefix, process, or digest\n")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
