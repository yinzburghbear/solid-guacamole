#!/usr/bin/env python3
"""Local snapshots. Never modifies the live source directories."""
import argparse
import datetime
import json
import os
from pathlib import Path
import shutil
import subprocess
import sys
import tempfile
import time

EXCLUDED = {'.git', '__pycache__', 'ofjson', 'node_modules', '.venv', 'venv', '.cache', 'cache', '.env', 'credentials.json', 'cookies.txt'}

def git(repo, *args):
    p = subprocess.run(['git', '-C', str(repo), *args], capture_output=True, text=True, encoding='utf-8', errors='replace')
    if p.returncode:
        raise RuntimeError(p.stderr.strip() or 'Git command failed')
    return p.stdout.strip()

def ignore(folder, names):
    return [n for n in names if n.lower() in EXCLUDED or n.lower().startswith('.env.') or n.lower().endswith(('.pyc', '.tmp', '.log', '.sqlite', '.sqlite3', '.db', '.zip', '.bak')) or (Path(folder)/n).is_symlink()]

def snapshot(root, repo, mode):
    root, repo = root.resolve(), repo.resolve()
    for name in ('plugins', 'scrapers'):
        source = (root/name).resolve()
        if repo == source or source in repo.parents or repo in source.parents:
            raise ValueError('Backup repository must be separate from source directories')
    repo.mkdir(parents=True, exist_ok=True)
    lock = repo/'.snapshot-lock'
    try:
        lock.mkdir()
    except FileExistsError:
        raise RuntimeError('Another snapshot is running, or a stale .snapshot-lock exists')
    try:
        if not (repo/'.git').exists():
            if any(p != lock for p in repo.iterdir()):
                raise RuntimeError('Refusing to initialize a nonempty backup directory')
            git(repo, 'init')
            git(repo, 'config', 'user.name', 'Stash Version Manager')
            git(repo, 'config', 'user.email', 'stash-backup@localhost')
            git(repo, 'config', 'core.autocrlf', 'false')
            (repo/'.gitignore').write_text('/.snapshot-lock/\n', encoding='utf-8')
        if mode == 'report':
            return git(repo, 'log', '-20', '--date=iso', '--format=%h %ad %s', '--stat') if git(repo,'rev-list','--all','--count') != '0' else 'No snapshots yet.'
        names = ('plugins', 'scrapers') if mode == 'all' else (mode,)
        for name in names:
            if not (root/name).is_dir():
                raise RuntimeError(f'Missing source: {root/name}; refusing to record deletions')
        with tempfile.TemporaryDirectory(prefix='stash-snapshot-', dir=repo.parent) as tmp:
            stage = Path(tmp)
            for name in names:
                shutil.copytree(root/name, stage/name, ignore=ignore)
            for name in names:
                target = repo/name
                if target.exists():
                    target.rename(stage/(name+'-previous'))
                (stage/name).rename(target)
        git(repo, 'add', '-A', '--', '.gitignore', *names)
        changes = git(repo, 'diff', '--cached', '--stat')
        if not changes:
            return 'No changes since previous snapshot.'
        git(repo, 'commit', '-m', f'Snapshot {mode}: {datetime.datetime.now().astimezone().isoformat(timespec="seconds")}')
        return git(repo, 'rev-parse', '--short', 'HEAD')+'\n'+changes
    finally:
        lock.rmdir()

def main():
    parser = argparse.ArgumentParser()
    parser.add_argument('--root', type=Path)
    parser.add_argument('--repo', type=Path)
    parser.add_argument('--mode', choices=['all','plugins','scrapers','report'], default='all')
    parser.add_argument('--watch', type=int, metavar='SECONDS')
    args = parser.parse_args()
    config_path = Path(__file__).with_name('settings.json')
    config = json.loads(config_path.read_text()) if config_path.exists() else {}
    plugin = args.root is None
    payload = json.load(sys.stdin) if plugin else {}
    root = args.root or Path(config.get('root') or Path(__file__).resolve().parents[2])
    repo = args.repo or Path(config.get('repo') or root/'version-history')
    mode = payload.get('args', {}).get('mode', args.mode)
    if mode not in ('all','plugins','scrapers','report'):
        raise ValueError('Invalid mode')
    while True:
        try:
            result = snapshot(root, repo, mode)
            if plugin:
                print(json.dumps({'output': result}))
            else:
                print(result, flush=True)
        except Exception as e:
            if plugin:
                print(json.dumps({'error': str(e)}))
            else:
                print(str(e), file=sys.stderr, flush=True)
            if not args.watch:
                return 1
        if not args.watch:
            return 0
        time.sleep(max(5, args.watch))

if __name__ == '__main__':
    sys.exit(main())
