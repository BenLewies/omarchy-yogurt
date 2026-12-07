#!/usr/bin/env python3
"""Read only Yogurt session metadata. Never read audio, transcripts or notes."""
import argparse
import json
import os
from pathlib import Path
import shlex
import sqlite3
import time
from urllib.parse import quote


def snapshot(profile=None):
    directory = Path(profile).expanduser() if profile else Path(os.environ.get('XDG_CONFIG_HOME', str(Path.home() / '.config'))) / 'Yogurt'
    database = directory / 'yogurt.db'
    if not database.is_file():
        return {'available': False, 'recording': None, 'recent': [], 'message': 'no-library'}
    try:
        # mode=ro must not be replaced by immutable=1: an active WAL holds live state.
        with sqlite3.connect('file:' + quote(str(database), safe='/') + '?mode=ro', uri=True, timeout=0.2) as connection:
            connection.execute('PRAGMA query_only=ON')
            connection.row_factory = sqlite3.Row
            columns = {row[1] for row in connection.execute('PRAGMA table_info(meetings)')}
            required = {'id', 'title', 'state', 'started_at', 'ended_at'}
            if not required <= columns:
                return {'available': False, 'recording': None, 'recent': [], 'message': 'unsupported-library'}
            optional = [column for column in ('duration_ms', 'transcription_state', 'transcription_pending', 'trashed_at') if column in columns]
            selected = ','.join(['id', 'title', 'state', 'started_at', 'ended_at'] + optional)
            where = 'WHERE trashed_at IS NULL' if 'trashed_at' in columns else ''
            rows = connection.execute(f'SELECT {selected} FROM meetings {where} ORDER BY started_at DESC LIMIT 12').fetchall()
            sessions = []
            for row in rows:
                value = dict(row)
                started = value.get('started_at')
                ended = value.get('ended_at')
                if not isinstance(started, (float, int)) or started < 0:
                    continue
                duration = value.get('duration_ms')
                if duration is None and isinstance(ended, (int, float)):
                    duration = max(0, ended - started)
                sessions.append({
                    'id': str(value['id'])[:128], 'title': str(value.get('title') or '')[:160],
                    'state': str(value['state'])[:32], 'startedAt': started,
                    'durationMs': max(0, duration or 0),
                    'transcriptionState': str(value.get('transcription_state') or '')[:32],
                    'pending': bool(value.get('transcription_pending', False)),
                })
            return {'available': True, 'recording': next((row for row in sessions if row['state'] == 'recording'), None),
                    'recent': [row for row in sessions if row['state'] not in ('recording', 'prepared')][:3],
                    'updatedAt': int(time.time() * 1000), 'message': ''}
    except (sqlite3.Error, OSError, ValueError, TypeError):
        return {'available': False, 'recording': None, 'recent': [], 'message': 'library-unavailable'}


def app_running(profile=None, proc=Path('/proc')):
    """Detect this user's main Yogurt process, independently of tray and library.

    None means detection is unavailable. A database alone is never liveness.
    Explicit alternate profiles must match --user-data-dir on the process.
    """
    default = Path(os.environ.get('XDG_CONFIG_HOME', str(Path.home() / '.config'))) / 'Yogurt'
    target = Path(profile).expanduser().resolve() if profile else default.resolve()
    uncertain = False
    try:
        processes = list(proc.iterdir())
    except OSError:
        return None
    for process in processes:
        if not process.name.isdigit():
            continue
        try:
            if process.stat().st_uid != os.getuid():
                continue
            args = (process / 'cmdline').read_bytes().decode('utf-8', errors='replace').split('\0')
            # Electron can rewrite argv into one space-separated process title.
            # Prefer the kernel's executable identity, then normalize that title.
            try:
                name = Path(os.readlink(process / 'exe')).name.lower()
            except FileNotFoundError:
                name = Path(args[0].split(' ', 1)[0]).name.lower()
            if len([arg for arg in args if arg]) == 1:
                try:
                    args = shlex.split(args[0])
                except ValueError:
                    uncertain = True
                    continue
            native = name in ('yogurt', 'yogurt-bin', 'yogurt.appimage') or (name.startswith('yogurt-') and name.endswith('.appimage'))
            electron = name == 'electron' and any('/yogurt/' in arg.lower() for arg in args[1:])
            if not (native or electron) or any(arg.startswith('--type=') for arg in args):
                continue
            data_dir = None
            for index, arg in enumerate(args):
                if arg.startswith('--user-data-dir='):
                    data_dir = arg.split('=', 1)[1]
                elif arg == '--user-data-dir' and index + 1 < len(args):
                    data_dir = args[index + 1]
            actual = Path(data_dir).expanduser().resolve() if data_dir else default.resolve()
            if actual == target:
                return True
        except (FileNotFoundError, ProcessLookupError):
            continue
        except OSError:
            uncertain = True
    return None if uncertain else False


def collect_status(profile=None, proc=Path('/proc')):
    result = snapshot(profile)
    result['appRunning'] = app_running(profile, proc)
    result.setdefault('updatedAt', int(time.time() * 1000))
    # Crash leftovers can retain state=recording indefinitely. Only advertise
    # live metadata when a matching app is actually running.
    if result['appRunning'] is not True:
        result['recording'] = None
    return result


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--profile', help='Directory containing Yogurt\'s yogurt.db')
    args = parser.parse_args()
    print(json.dumps(collect_status(args.profile), ensure_ascii=True))


if __name__ == '__main__':
    main()
