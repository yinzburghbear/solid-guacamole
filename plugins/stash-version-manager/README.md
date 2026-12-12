# Plugin & Scraper Version Manager

Requires Python 3 and Git in the environment running the script. No pip packages.

Copy this folder into Stash's plugins directory, then reload plugins. The default root is two levels above the plugin folder (the directory containing both plugins and scrapers). For other layouts create settings.json next to the script with e.g. {"root":"/config","repo":"/backups/stash-history"}. Use paths visible inside the container when running from Stash. The default repository is root/version-history. Prefer a persistent volume on another disk for actual disaster recovery.

Run Backup All from Stash before updating anything. Other tasks back up individual directories or show the last 20 commits and file statistics. Task output availability depends on Stash version. No custom frontend is included.

Automatic snapshots: run independently with a scheduler every 15 minutes, or keep this process running:

    python3 versionManager.py --root /config --repo /backups/stash-history --watch 900

On Windows use python instead of python3 if needed, and Windows paths. For Docker, Git and Python must be installed inside the container for Stash tasks; alternatively run the CLI on the host against mounted directories. The watcher is polling, not a filesystem event watcher. Changes between polls can be missed. Always run Backup All immediately before updates. No automatic pre-update hook is included.

## Inspect and recover

From the backup repository:

    git log --all -- scrapers/path/to/file.yml
    git diff OLD_COMMIT NEW_COMMIT -- scrapers/path/to/file.yml
    git show OLD_COMMIT:scrapers/path/to/file.yml

To recover without touching live files, use git archive or extract the desired file with a Git GUI. Copy it manually into Stash after reviewing. Never use git reset to restore the live installation: the repository is a separate mirror.

## Caveats

Local only; no remote configured. Source files can contain secrets even with common credential filenames excluded. Keep repository permissions restricted. Symlinks, OFJSON, caches, common database/log/archive files are excluded. Adjust EXCLUDED and ignore() for your layout. Do not edit the mirror manually. If interrupted, check that no process is running before removing .snapshot-lock and rerunning. Snapshots are not atomic across live files: avoid concurrent updates. Git history does not protect against disk failure. No retention pruning. Tested with a temporary local directory, not a live Stash instance.
