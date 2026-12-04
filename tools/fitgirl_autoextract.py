"""
FitGirl auto-extractor for Free Download Manager.

FDM add-ons cannot react to "download finished", so this runs alongside FDM:
it watches the download folder, waits until ALL downloads are finished
(no FDM temp files and no file growing for a quiet period), then extracts
each multi-part archive set one by one with 7-Zip.

Usage:
    python fitgirl_autoextract.py                      # watch ~/Downloads forever
    python fitgirl_autoextract.py --watch "D:\\Games"  # watch another folder
    python fitgirl_autoextract.py --once               # extract what's complete, then exit
    python fitgirl_autoextract.py --keep-archives      # do NOT delete archives after extracting

By default each archive set is PERMANENTLY deleted (not sent to the Recycle Bin)
right after it extracts successfully. If 7-Zip reports any error, nothing is deleted.
"""

import argparse
import json
import os
import re
import shutil
import subprocess
import sys
import time
from datetime import datetime

# Files FDM (and browsers) use while a download is still in progress.
TEMP_SUFFIXES = (".fdmdownload", ".crdownload", ".part", ".partial", ".tmp", ".download")

PART_RE = re.compile(r"^(?P<base>.+?)\.part(?P<num>\d+)\.rar$", re.IGNORECASE)
SINGLE_RE = re.compile(r"^(?P<base>.+)\.(?P<ext>rar|zip|7z)$", re.IGNORECASE)
FITGIRL_TAG = re.compile(r"_?-*_?fitgirl-repacks\.site_?-*_?", re.IGNORECASE)

STATE_NAME = ".fitgirl_autoextract.json"
LOG_NAME = "fitgirl_autoextract.log"


# --------------------------------------------------------------------------- helpers

def find_7z(user_path):
    candidates = [user_path] if user_path else []
    candidates += [
        shutil.which("7z"),
        shutil.which("7za"),
        r"C:\Program Files\7-Zip\7z.exe",
        r"C:\Program Files (x86)\7-Zip\7z.exe",
    ]
    for c in candidates:
        if c and os.path.isfile(c):
            return c
    return None


class Logger:
    def __init__(self, path):
        self.path = path

    def __call__(self, msg):
        line = f"[{datetime.now():%Y-%m-%d %H:%M:%S}] {msg}"
        print(line, flush=True)
        try:
            with open(self.path, "a", encoding="utf-8") as f:
                f.write(line + "\n")
        except OSError:
            pass


def load_state(path):
    try:
        with open(path, "r", encoding="utf-8") as f:
            return json.load(f)
    except (OSError, ValueError):
        return {}


def save_state(path, state):
    tmp = path + ".tmp"
    with open(tmp, "w", encoding="utf-8") as f:
        json.dump(state, f, indent=2)
    os.replace(tmp, path)


def clean_title(base):
    """'Some_Game_--_fitgirl-repacks.site_--_' -> 'Some Game'"""
    t = FITGIRL_TAG.sub("", base)
    t = t.replace("_", " ").strip(" .-")
    t = re.sub(r"\s{2,}", " ", t)
    return re.sub(r'[<>:"/\\|?*]', "_", t) or base


def is_fitgirl(base):
    b = base.lower()
    return "fitgirl-repacks" in b or b.startswith("fg-")


def is_extra(base):
    """fg-optional-* / fg-selective-* sets belong next to the main game's files."""
    return base.lower().startswith("fg-")


# --------------------------------------------------------------------------- scanning

def norm(p):
    return os.path.normcase(os.path.abspath(p))


def walk_files(root, max_depth, exclude=()):
    root = os.path.abspath(root)
    base_depth = root.rstrip(os.sep).count(os.sep)
    for dirpath, dirnames, filenames in os.walk(root):
        depth = dirpath.rstrip(os.sep).count(os.sep) - base_depth
        if depth >= max_depth:
            dirnames[:] = []
        # never descend into hidden folders or folders we extracted into
        # (games often ship their own .zip/.rar files that must not be touched)
        dirnames[:] = [d for d in dirnames
                       if not d.startswith(".") and norm(os.path.join(dirpath, d)) not in exclude]
        for name in filenames:
            yield dirpath, name


def extracted_dirs(state):
    return {norm(v["dest"]) for v in state.values() if v.get("dest")}


def snapshot(root, max_depth, exclude=()):
    """Return (busy_files, {path: (size, mtime)}) for the whole watch tree."""
    busy, sizes = [], {}
    for d, name in walk_files(root, max_depth, exclude):
        p = os.path.join(d, name)
        if name.lower().endswith(TEMP_SUFFIXES):
            busy.append(p)
            continue
        if name.lower().endswith((".rar", ".zip", ".7z")):
            try:
                st = os.stat(p)
                sizes[p] = (st.st_size, int(st.st_mtime))
            except OSError:
                pass
    return busy, sizes


def collect_sets(sizes, include_all):
    """Group archive files into extractable sets."""
    sets = {}
    for p in sizes:
        d, name = os.path.split(p)
        m = PART_RE.match(name)
        if m:
            key = (d, m.group("base"))
            s = sets.setdefault(key, {"dir": d, "base": m.group("base"), "parts": {}})
            s["parts"][int(m.group("num"))] = p
            continue
        m = SINGLE_RE.match(name)
        if m:
            key = (d, m.group("base"))
            s = sets.setdefault(key, {"dir": d, "base": m.group("base"), "parts": {}})
            s["parts"].setdefault(1, p)

    out = []
    for s in sets.values():
        if not include_all and not is_fitgirl(s["base"]):
            continue
        nums = sorted(s["parts"])
        s["missing"] = [n for n in range(1, nums[-1] + 1) if n not in s["parts"]]
        s["first"] = s["parts"][nums[0]]
        s["files"] = [s["parts"][n] for n in nums]
        s["id"] = os.path.join(s["dir"], s["base"])
        s["signature"] = [list(sizes[f]) for f in s["files"]]
        out.append(s)
    # main game sets first, then optional/selective extras; alphabetical within each
    out.sort(key=lambda s: (is_extra(s["base"]), s["dir"].lower(), s["base"].lower()))
    return out


def destination(s, all_sets, out_root, state):
    root = out_root or s["dir"]
    if is_extra(s["base"]):
        # attach optional/selective files to the one usable main game in the same folder
        mains = [x for x in all_sets if x["dir"] == s["dir"] and not is_extra(x["base"])
                 and not x["missing"]
                 and state.get(x["id"], {}).get("status") not in ("failed", "incomplete")]
        if len(mains) == 1:
            return os.path.join(out_root or mains[0]["dir"], clean_title(mains[0]["base"]))
    return os.path.join(root, clean_title(s["base"]))


# --------------------------------------------------------------------------- extraction

def extract(seven_zip, s, dest, log):
    os.makedirs(dest, exist_ok=True)
    cmd = [seven_zip, "x", s["first"], f"-o{dest}", "-y", "-aoa", "-bsp1", "-bso0"]
    log(f"Extracting {len(s['files'])} part(s): {os.path.basename(s['first'])}")
    log(f"        -> {dest}")
    started = time.time()
    rc = subprocess.call(cmd)
    mins = (time.time() - started) / 60
    if rc == 0:
        log(f"OK      {s['base']}  ({mins:.1f} min)")
        return True
    log(f"FAILED  {s['base']}  (7-Zip exit code {rc}; a part may be corrupt or incomplete)"
        " - archives kept")
    try:
        os.rmdir(dest)  # only succeeds if 7-Zip left it empty
    except OSError:
        pass
    return False


def run_pass(args, seven_zip, state, state_path, log):
    """Extract every pending set, one by one. Returns number extracted."""
    busy, sizes = snapshot(args.watch, args.depth, extracted_dirs(state))
    if busy:
        return -1
    sets = collect_sets(sizes, args.all)
    done = 0
    for s in sets:
        rec = state.get(s["id"], {})
        status = rec.get("status")

        if status == "done" and rec.get("signature") == s["signature"]:
            continue
        if status == "failed" and rec.get("signature") == s["signature"]:
            continue  # unchanged since it failed; wait for the files to change
        if s["missing"]:
            if rec.get("missing") != s["missing"]:
                log(f"WAITING {s['base']}: missing part(s) {s['missing']}")
                state[s["id"]] = {"status": "incomplete", "missing": s["missing"]}
                save_state(state_path, state)
            continue

        dest = destination(s, sets, args.out, state)
        if (not rec and not is_extra(s["base"]) and os.path.isdir(dest)
                and os.listdir(dest) and not args.force):
            log(f"SKIP    {s['base']}: '{dest}' already exists (use --force to re-extract)")
            state[s["id"]] = {"status": "done", "signature": s["signature"], "dest": dest,
                              "note": "pre-existing"}
            save_state(state_path, state)
            continue

        # re-check right before extracting: has anything started downloading again?
        busy, now = snapshot(args.watch, args.depth, extracted_dirs(state))
        if busy or any(now.get(f) != sizes.get(f) for f in s["files"]):
            log("New download activity detected; pausing extraction.")
            return done

        state[s["id"]] = {"status": "extracting", "signature": s["signature"], "dest": dest}
        save_state(state_path, state)

        ok = extract(seven_zip, s, dest, log)
        state[s["id"]] = {"status": "done" if ok else "failed",
                          "signature": s["signature"], "dest": dest,
                          "time": datetime.now().isoformat(timespec="seconds")}
        save_state(state_path, state)
        if ok:
            done += 1
            if not args.keep_archives:
                delete_parts(s, log)
    return done


def delete_parts(s, log):
    removed = 0
    for f in s["files"]:
        try:
            os.remove(f)          # permanent delete, bypasses the Recycle Bin
            removed += 1
        except OSError as e:
            log(f"        could not delete {f}: {e}")
    log(f"        permanently deleted {removed}/{len(s['files'])} archive part(s)")


# --------------------------------------------------------------------------- manual mode

def archive_contents(seven_zip, archive):
    """List the files inside an archive (works from any volume): [(relpath, size)]."""
    try:
        out = subprocess.run([seven_zip, "l", "-slt", "-ba", archive], capture_output=True,
                             text=True, encoding="utf-8", errors="replace", timeout=600,
                             creationflags=0x08000000 if os.name == "nt" else 0).stdout
    except (OSError, subprocess.SubprocessError):
        return []
    items = []
    for block in out.split("\n\n"):
        fields = dict(l.split(" = ", 1) for l in block.splitlines() if " = " in l)
        if "Path" not in fields or fields.get("Folder") == "+" or "D" in fields.get("Attributes", "")[:1]:
            continue
        try:
            items.append((fields["Path"], int(fields.get("Size", "-1"))))
        except ValueError:
            pass
    return items


def already_extracted(seven_zip, s, places):
    """Return the folder where every file of this archive already exists with the right size."""
    contents = archive_contents(seven_zip, s["files"][0])
    if not contents:
        return None
    for place in places:
        if all(os.path.isfile(os.path.join(place, p))
               and os.path.getsize(os.path.join(place, p)) == size for p, size in contents):
            return place
    return None


def fmt_parts(nums):
    """[1,2,3,5,7,8] -> '1-3, 5, 7-8'"""
    out, start = [], None
    for i, n in enumerate(nums):
        if start is None:
            start = n
        if i + 1 == len(nums) or nums[i + 1] != n + 1:
            out.append(str(start) if start == n else f"{start}-{n}")
            start = None
    return ", ".join(out)


def pick_files(initial_dir):
    """Open a Windows file picker; returns the selected paths (may be empty)."""
    import tkinter
    from tkinter import filedialog
    root = tkinter.Tk()
    root.withdraw()
    root.attributes("-topmost", True)
    paths = filedialog.askopenfilenames(
        title="Select archives to extract (any part of a game selects the whole set)",
        initialdir=initial_dir,
        filetypes=[("Archives", "*.rar *.zip *.7z"), ("All files", "*.*")])
    root.destroy()
    return list(paths)


def manual_extract(paths, args, seven_zip):
    """Extract the archive sets the user selected, one by one, then delete them."""
    paths = [os.path.abspath(p) for p in paths]
    selected_files = {norm(p) for p in paths if os.path.isfile(p)}
    selected_dirs = [p for p in paths if os.path.isdir(p)]

    # look at every folder involved, so selecting part05 still finds part01..partNN
    folders = {os.path.dirname(p) for p in paths if os.path.isfile(p)} | set(selected_dirs)
    sets, busy = [], []
    for folder in sorted(folders):
        b, sizes = snapshot(folder, 1)
        busy += b
        for s in collect_sets(sizes, include_all=True):
            whole_dir = folder in selected_dirs
            if whole_dir and not (args.all or is_fitgirl(s["base"])):
                continue  # selecting a folder only picks FitGirl sets unless --all
            if whole_dir or any(norm(f) in selected_files for f in s["files"]):
                sets.append(s)

    if not sets:
        print("No .rar / .zip / .7z archives found in the selection.")
        return 1

    log = Logger(os.path.join(sets[0]["dir"], LOG_NAME))
    print()
    print(f"{len(sets)} archive set(s) selected:")
    ready, cleanup = [], []
    for s in sets:
        in_progress = [b for b in busy
                       if os.path.dirname(b) == s["dir"] and os.path.basename(b).startswith(s["base"])]
        dest = destination(s, sets, args.out, {})
        if in_progress:
            print(f"  SKIP  {s['base']}  - still downloading")
            continue
        print(f"  ...   checking {s['base']}", end="\r", flush=True)
        done_in = None if args.force else already_extracted(seven_zip, s, [dest, s["dir"]])
        nums = sorted(s["parts"])
        if done_in:
            print(f"  ALREADY EXTRACTED  {s['base']}  - all files present in {done_in}")
            cleanup.append(s)
        elif s["missing"]:
            print(f"  SKIP  {s['base']}  - missing part(s) {fmt_parts(s['missing'])}"
                  f" (have {fmt_parts(nums)})")
            print("        A multi-part RAR is one archive split into pieces: every part from"
                  " part 1 up is needed. Download the missing part(s) first.")
        else:
            print(f"  OK    {s['base']}  ({len(s['files'])} part(s)) -> {dest}")
            ready.append((s, dest))

    if args.keep_archives:
        cleanup = []
    if not ready and not cleanup:
        print("\nNothing can be extracted.")
        return 1

    if ready:
        action = "kept" if args.keep_archives else "PERMANENTLY DELETED (not Recycle Bin)"
        print(f"\nArchives will be {action} after each set extracts without errors.")
    if cleanup:
        n = sum(len(s["files"]) for s in cleanup)
        gb = sum(os.path.getsize(f) for s in cleanup for f in s["files"]) / 1024 ** 3
        print(f"Leftover archives of already-extracted sets will be PERMANENTLY DELETED: "
              f"{n} file(s), {gb:.1f} GB.")
    if not args.yes:
        try:
            if input("Press Enter to start, or type n to cancel: ").strip().lower().startswith("n"):
                print("Cancelled.")
                return 1
        except EOFError:
            return 1

    for s in cleanup:
        log(f"Cleaning up already-extracted {s['base']}")
        delete_parts(s, log)

    ok_count = 0
    for i, (s, dest) in enumerate(ready, 1):
        log(f"[{i}/{len(ready)}] {s['base']}")
        if extract(seven_zip, s, dest, log):
            ok_count += 1
            if not args.keep_archives:
                delete_parts(s, log)
    log(f"Done: {ok_count}/{len(ready)} set(s) extracted.")
    return 0 if ok_count == len(ready) else 2


SENDTO_NAME = "Extract and delete (FitGirl).lnk"


def sendto_path():
    return os.path.join(os.environ.get("APPDATA", ""), "Microsoft", "Windows", "SendTo", SENDTO_NAME)


def make_shortcut(lnk, target, args, workdir, icon, desc):
    """Create a Windows .lnk. lnk may be 'DESKTOP:<name>.lnk' for the user's (OneDrive-aware) Desktop."""
    ps = (
        "$l=$env:FA_LNK; if($l.StartsWith('DESKTOP:')){"
        "$l=Join-Path ([Environment]::GetFolderPath('Desktop')) $l.Substring(8)};"
        "$s=(New-Object -ComObject WScript.Shell).CreateShortcut($l);"
        "$s.TargetPath=$env:FA_PY; $s.Arguments=$env:FA_ARGS; $s.WorkingDirectory=$env:FA_DIR;"
        "$s.IconLocation=$env:FA_ICON; $s.Description=$env:FA_DESC; $s.Save(); Write-Output $l"
    )
    env = dict(os.environ, FA_LNK=lnk, FA_PY=target, FA_ARGS=args, FA_DIR=workdir,
               FA_ICON=icon, FA_DESC=desc)
    p = subprocess.run(["powershell", "-NoProfile", "-NonInteractive", "-Command", ps], env=env,
                       capture_output=True, text=True)
    return p.returncode, (p.stdout or "").strip()


def shortcut_icon():
    seven = find_7z(None)
    fm = os.path.join(os.path.dirname(seven), "7zFM.exe") if seven else ""
    return (fm if os.path.isfile(fm) else sys.executable) + ",0"


def install_sendto():
    """Add 'Extract and delete (FitGirl)' to Explorer's right-click > Send to menu."""
    script = os.path.abspath(__file__)
    rc, where = make_shortcut(sendto_path(), sys.executable, f'"{script}" --pause --files',
                              os.path.dirname(script), shortcut_icon(),
                              "Extract the selected archives one by one, then permanently delete them")
    print(f"Installed: {where}" if rc == 0 else "Could not create the Send to shortcut.")
    return rc


def install_desktop():
    """Desktop shortcut that opens the FitGirl Downloader app without a console window."""
    app = os.path.join(os.path.dirname(os.path.abspath(__file__)), "fitgirl_app.pyw")
    pyw = os.path.join(os.path.dirname(sys.executable), "pythonw.exe")
    rc, where = make_shortcut("DESKTOP:FitGirl Downloader.lnk", pyw if os.path.isfile(pyw) else sys.executable,
                              f'"{app}"', os.path.dirname(app), shortcut_icon(),
                              "Download, extract and delete FitGirl repacks")
    print(f"Desktop shortcut: {where}" if rc == 0 else "Could not create the desktop shortcut.")
    return rc


def main():
    if "--install-sendto" in sys.argv:
        sys.exit(install_sendto())
    if "--install-desktop" in sys.argv:
        sys.exit(install_desktop())
    if "--uninstall-sendto" in sys.argv:
        try:
            os.remove(sendto_path())
            print("Removed the Send to shortcut.")
        except OSError:
            print("Send to shortcut was not installed.")
        sys.exit(0)

    ap = argparse.ArgumentParser(description="Extract FitGirl archives one by one after FDM finishes downloading.")
    ap.add_argument("--watch", default=os.path.join(os.path.expanduser("~"), "Downloads"),
                    help="folder FDM downloads into (default: your Downloads folder)")
    ap.add_argument("--out", default=None,
                    help="extract into this folder (default: next to the archives)")
    ap.add_argument("--quiet", type=int, default=120,
                    help="seconds with no download activity before extracting (default 120)")
    ap.add_argument("--interval", type=int, default=30, help="seconds between checks (default 30)")
    ap.add_argument("--depth", type=int, default=3, help="how many sub-folders deep to look (default 3)")
    ap.add_argument("--once", action="store_true", help="do one pass (if idle) and exit")
    ap.add_argument("--keep-archives", action="store_true",
                    help="keep the archive parts (default: permanently delete them after a successful extract)")
    ap.add_argument("--all", action="store_true",
                    help="extract every archive, not only FitGirl ones")
    ap.add_argument("--force", action="store_true",
                    help="re-extract even if the destination folder already exists")
    ap.add_argument("--7z", dest="seven_zip", default=None, help="path to 7z.exe")
    ap.add_argument("--files", nargs="*", default=None, metavar="PATH",
                    help="manual mode: extract these archives/folders now (no paths = open a file picker)")
    ap.add_argument("--yes", action="store_true", help="manual mode: don't ask for confirmation")
    ap.add_argument("--pause", action="store_true", help="wait for Enter before closing (for shortcuts)")
    args = ap.parse_args()

    if args.files is not None:
        seven_zip = find_7z(args.seven_zip)
        if not seven_zip:
            rc = 1
            print("7-Zip not found. Install it from https://www.7-zip.org/ or pass --7z <path>.")
        else:
            paths = args.files or pick_files(args.watch)
            rc = manual_extract(paths, args, seven_zip) if paths else 1
            if not paths:
                print("No files selected.")
        if args.pause:
            try:
                input("\nPress Enter to close...")
            except EOFError:
                pass
        sys.exit(rc)

    args.watch = os.path.abspath(args.watch)
    if not os.path.isdir(args.watch):
        sys.exit(f"Watch folder not found: {args.watch}")
    seven_zip = find_7z(args.seven_zip)
    if not seven_zip:
        sys.exit("7-Zip not found. Install it from https://www.7-zip.org/ or pass --7z <path>.")

    state_path = os.path.join(args.watch, STATE_NAME)
    log = Logger(os.path.join(args.watch, LOG_NAME))
    state = load_state(state_path)
    # a crash mid-extract leaves 'extracting'; redo those
    for k, v in state.items():
        if v.get("status") == "extracting":
            v["status"] = "retry"

    log(f"Watching {args.watch}  (extract after {args.quiet}s of no download activity; "
        f"{'keeping' if args.keep_archives else 'permanently deleting'} archives after extract)")
    last_sizes, quiet_since, announced = None, time.time(), False

    while True:
        busy, sizes = snapshot(args.watch, args.depth, extracted_dirs(state))
        if busy or sizes != last_sizes:
            if busy and not announced:
                log(f"Downloads in progress ({len(busy)} file(s)); waiting until all are finished...")
                announced = True
            quiet_since = time.time()
            last_sizes = sizes
        elif time.time() - quiet_since >= args.quiet:
            n = run_pass(args, seven_zip, state, state_path, log)
            if n > 0:
                log(f"Finished: {n} set(s) extracted.")
            announced = False
            if args.once:
                return
            quiet_since = time.time()          # don't rescan constantly while idle
            last_sizes = snapshot(args.watch, args.depth, extracted_dirs(state))[1]
        if args.once and busy:
            log("Downloads still running; nothing extracted (--once).")
            return
        time.sleep(args.interval if not args.once else min(args.interval, 5))


if __name__ == "__main__":
    try:
        main()
    except KeyboardInterrupt:
        print("\nStopped.")
