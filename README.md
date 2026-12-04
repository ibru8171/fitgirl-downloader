<h1 align="center" style="margin-bottom: 1px;">FitGirl Downloader</h1>
<p align="center">
  <img src="/add-on/icon.svg" alt="icon">
</p>

<p align="center"><b>Paste a FitGirl link &rarr; it downloads, extracts and deletes the archives.</b></p>

## Install in one command

Open **PowerShell** (press <kbd>Win</kbd>, type `powershell`, press <kbd>Enter</kbd>), paste this line and press <kbd>Enter</kbd>:

```powershell
irm https://raw.githubusercontent.com/ibru8171/fitgirl-downloader/main/install.ps1 | iex
```

That's it. It installs Python and 7-Zip if needed, installs **FitGirl Downloader**, adds it to your
**Desktop** and **Start Menu**, and opens it. Next time just open **FitGirl Downloader** from the Start Menu.

- **Update:** run the same command again.
- **Uninstall:**
  ```powershell
  & ([scriptblock]::Create((irm https://raw.githubusercontent.com/ibru8171/fitgirl-downloader/main/install.ps1))) -Uninstall
  ```

Then follow [Download a game](#download-a-game).

---

FitGirl Downloader downloads FitGirl Repacks from `paste.fitgirl-repacks.site` links (FuckingFast file host),
then **extracts each game and deletes the archives** for you.

It comes in two forms. Pick one:

| | What it is | Best for |
|---|---|---|
| **A. FitGirl Downloader app** (recommended) | One window: paste link → download → extract → delete. No FDM needed. | Doing everything in one place |
| **B. FDM add-on + extract tools** | The original Free Download Manager add-on, plus tools that extract and delete after FDM finishes | People who already use FDM |

Based on [sagarchaulagai/fistgirl](https://github.com/sagarchaulagai/fistgirl) (the "Fistgirl" FDM add-on). This project adds the app and the extract / delete tools.

Both use the same download process (the add-on's own `parser.js` / `msparser.js` logic and `add-on/get_ff_link.py`).

---

## Requirements

- **Windows 10 / 11**
- **Python 3.10 or newer** – https://www.python.org/downloads/
  (during install, tick **"Add python.exe to PATH"**)
- **7-Zip** – https://www.7-zip.org/ (the setup script installs it for you if it's missing)
- For option B only: **Free Download Manager 6** – https://www.freedownloadmanager.org/

---

## Get the files (manual install)

Skip this if you used the one-command install above.


**With Git:**
```
git clone https://github.com/ibru8171/fitgirl-downloader.git
```
**Without Git:** on the GitHub page click **Code → Download ZIP**, then right-click the ZIP → **Extract All**.

Keep the folder somewhere permanent (for example `D:\Apps\fistgirl`); the shortcuts point into it.

---

## Option A – FitGirl Downloader app

<img src="screenshots/app.png" alt="FitGirl Downloader app">

### One-time setup (manual install only)

1. Open the `tools` folder.
2. Double-click **`setup.bat`**. It will:
   1. check that Python is installed
   2. install the Python package it needs (`requests`)
   3. install 7-Zip if it's missing
   4. put a **FitGirl Downloader** shortcut on your Desktop
   5. add **Send to → Extract and delete (FitGirl)** to the Explorer right-click menu
3. When it says *Setup complete*, press any key.

<details>
<summary>Manual setup (if you prefer not to run setup.bat)</summary>

```
cd tools
python -m pip install --user -r requirements.txt
winget install --id 7zip.7zip -e
python fitgirl_autoextract.py --install-desktop
python fitgirl_autoextract.py --install-sendto
```
You can also start the app directly by double-clicking `tools\fitgirl_app.pyw`.
</details>

### Download a game

1. Open **FitGirl Downloader** from your Desktop or Start Menu.
2. On the game's FitGirl page, right-click the **Filehoster: FuckingFast** link → **Copy link**
   (it looks like `https://paste.fitgirl-repacks.site/?…#…`).
3. In the app click **Paste** (or paste into the box), then **Add to queue**.
   The app reads the paste and lists every file of the game.
4. Choose what to download:
   - click the **☑** in a row to tick / untick that file
   - **Skip optional files** unticks every `fg-optional-…` / `fg-selective-…` file
   - **Select all / Select none**
5. Check **Save to**. Each game gets its own folder inside it: `Save to\<Game Title>`.
6. Click **▶ Start**.

**Another game, in its own folder:** click **+ New game…**, paste the game's link, choose its **Save to**
folder (any drive) and click **Add game**. With *Start downloading right away* ticked it starts at once;
if the queue is already running, the new game is simply added to it.

What happens next:

1. **Download** – files download in parallel (*Parallel downloads*, default 3), with progress, speed and time left.
2. **Extract** – when **all** ticked files are downloaded, each game is extracted with 7-Zip into its folder, one game at a time.
3. **Delete** – after a game extracts **without errors**, its `.rar` parts are **permanently deleted** (not sent to the Recycle Bin).
   If 7-Zip reports any error, the archives are kept so you can retry.
4. Run `setup.exe` in the game folder to install the game.

### Controls and options

| Control | What it does |
|---|---|
| **❚❚ Pause / ▶ Resume** | Pause all downloads |
| **■ Stop** | Stop everything. Partial downloads (`*.fgpart`) are kept and continue next time |
| **Remove** / `Delete` key | Remove the selected game or file from the queue (files on disk are not touched) |
| **Open folder** | Open the selected game's folder |
| **Clear list** | Remove every game from the list and delete unfinished downloads (the cache). Finished downloads and extracted games stay |
| **Extract local files…** | Extract archives you already have on disk (see below) |
| *Extract when downloads finish* | Untick to only download |
| *Permanently delete archives after a successful extract* | Untick to keep the `.rar` files |
| *New game clears the old list* | On (default): adding a game removes the other games, deletes their unfinished downloads and starts the new one (you are asked first if unfinished downloads would be lost). Off: games are added to the list |

- The queue is saved: close the app (or restart the PC) and click **Start** again to resume.
- The PC is kept awake while a queue is running.
- If a file fails, it is retried automatically (up to 8 times). Click **Start** again to retry failed files.

### Extract files you already downloaded

Use any of these. Selecting **any one part** of a game (e.g. `part07.rar`) picks up the whole set.

- **In the app:** click **Extract local files…** and pick the archives.
- **Right-click in Explorer:** select the files → right-click → **Show more options** → **Send to → Extract and delete (FitGirl)**.
- **Drag & drop:** drag the files onto `tools\extract_selected.bat` (or double-click it to get a file picker).

You see a summary first and nothing happens until you confirm:

- `OK` – will be extracted, then the archives deleted
- `ALREADY EXTRACTED` – every file is already there at the right size; only the leftover archives are deleted
- `SKIP … missing part(s)` – a part is missing. A multi-part RAR is **one archive split into pieces**:
  every part from part 1 up is needed, so download the missing parts first

---

## Option B – FDM add-on + extract tools

### 1. Install the add-on in FDM

1. Download the add-on (`fistgirl.fda`)

<p align="center">
  <a href="https://github.com/ibru8171/fitgirl-downloader/raw/refs/heads/main/fistgirl.fda">
    <img src="https://img.shields.io/badge/Download-Latest%20Release-FF6B35?style=for-the-badge&logo=github" alt="Download Release">
  </a>
</p>

2. Open Free Download Manager
3. Click the hamburger menu button ☰
<img src="screenshots/1.png" alt="Screenshot 1">
4. Click **Add-ons**
<img src="screenshots/2.png" alt="Screenshot 2">
5. Click **Install add-on from file**
<img src="screenshots/3.png" alt="Screenshot 3">
6. Select the downloaded `fistgirl.fda`, install it and allow the **Python** permission
<img src="screenshots/4.png" alt="Screenshot 4">
7. The Fistgirl add-on is now installed.

### 2. Download with FDM

1. Go to your favourite game
2. Right-click the `Filehoster: FuckingFast` link and copy it
<img src="screenshots/5.png" alt="Screenshot 5">
3. Paste it into FDM or click **Download with FDM**
<img src="screenshots/6.png" alt="Screenshot 6">
4. Wait for the add-on to process the links, select the files and start downloading
<img src="screenshots/7.png" alt="Screenshot 7">

### 3. Extract and delete automatically after FDM finishes

FDM add-ons can't run anything when a download completes, so a small watcher runs next to FDM.
(Run `tools\setup.bat` once first – see Option A, *One-time setup*.)

1. Double-click **`tools\start_autoextract.bat`**.
   If FDM saves somewhere other than your `Downloads` folder, edit the `WATCH=` line in that file first.
2. Leave the window open while FDM downloads. Close it (or press `Ctrl+C`) to stop watching.

What it does:

- Waits until **all** downloads are finished (no `.fdmdownload` files and nothing changing for 2 minutes).
- Groups the parts per game (`…part01.rar` … `…partNN.rar`) and checks no part is missing.
- Extracts the games **one by one** into a folder named after the game.
  `fg-optional-*` / `fg-selective-*` sets go into that game's folder.
- **Permanently deletes** each game's archives right after it extracts without errors (kept if 7-Zip reports an error).
- Only touches FitGirl files (names containing `fitgirl-repacks` or starting with `fg-`).
- Never looks inside folders it already extracted into, so archives that ship inside a game are left alone.
- Remembers what it did in `.fitgirl_autoextract.json` and logs to `fitgirl_autoextract.log` in the watched folder.

To extract specific files yourself, see *Extract files you already downloaded* above.

### Command-line reference (`tools\fitgirl_autoextract.py`)

```
python fitgirl_autoextract.py                         watch Downloads, extract when all downloads finish
python fitgirl_autoextract.py --watch "D:\Games"      watch another folder
python fitgirl_autoextract.py --once                  extract what is complete, then exit
python fitgirl_autoextract.py --files <files/folders> extract these now (no paths = file picker)
python fitgirl_autoextract.py --install-desktop       create the app's Desktop shortcut
python fitgirl_autoextract.py --install-sendto        add the Send to menu entry
python fitgirl_autoextract.py --uninstall-sendto      remove the Send to menu entry

Options:
  --keep-archives   keep the archives instead of deleting them
  --out <folder>    extract into this folder instead of next to the archives
  --quiet <sec>     seconds without download activity before extracting (default 120)
  --all             include non-FitGirl archives
  --force           re-extract even if the destination already exists
  --yes             don't ask for confirmation (with --files)
```

---

## Files

```
install.ps1                  one-command installer / updater / uninstaller
add-on/                      the Fistgirl FDM add-on (packaged as fistgirl.fda)
  parser.js                  paste link -> list of fuckingfast.co links
  msparser.js                fuckingfast.co link -> direct download
  get_ff_link.py             gets the direct download URL from fuckingfast.co
  manifest.json, icon.svg    add-on metadata
tools/
  fitgirl_app.pyw            FitGirl Downloader app (download -> extract -> delete)
  fitgirl_autoextract.py     extract / delete engine, watcher, Send to, shortcuts
  setup.bat                  one-time setup
  start_autoextract.bat      start the watcher for FDM downloads
  extract_selected.bat       extract chosen files (picker or drag & drop)
  requirements.txt           Python packages
package.bat                  rebuilds fistgirl.fda from add-on/
```

## How downloading works

1. **URL check** – the link must look like `https://paste.fitgirl-repacks.site/?<id>#<key>`.
2. **Paste fetch** – the paste is requested as JSON.
3. **Decryption** – the encrypted paste is decrypted through the add-on's decryption API.
4. **Link extraction** – all `fuckingfast.co` links are collected and validated (max 200).
5. **Direct link** – `add-on/get_ff_link.py` asks fuckingfast.co for each file's direct download URL.
6. **Download** – FDM (option B) or the app (option A) downloads each file.

Note: the paste link, including its key, is sent to the decryption API
(`privatebin-decrypt-api-kappa.vercel.app`) to read the list of files.

## Where things are stored

| What | Where |
|---|---|
| App settings, queue and log | `%APPDATA%\FitGirlDL\` |
| Downloaded and extracted games | the app's **Save to** folder, one sub-folder per game |
| Unfinished downloads | `<file>.fgpart` next to the final file |
| Watcher log / state | `fitgirl_autoextract.log` / `.fitgirl_autoextract.json` in the watched folder |

## Troubleshooting

| Message | What to do |
|---|---|
| **"Invalid JSON from server"** | The paste URL is malformed or the paste no longer exists. Copy the link again. |
| **"API error" / "Failed to decrypt paste"** | The key after `#` is wrong, or the decryption API is down. Try again later. |
| **"No links found"** | The paste has no fuckingfast.co links (other file hosts aren't supported). |
| **"get_ff_link.py failed"** | fuckingfast.co refused the request or the file was removed. The app retries automatically; click **Start** again later. |
| **"missing part(s)"** | Download the missing parts first (every part from part 1 up is needed). |
| **"extraction FAILED"** | A part is corrupt or incomplete. The archives are kept; delete the bad part and download it again. |
| **"7-Zip not found"** | Install 7-Zip from https://www.7-zip.org/ or run `tools\setup.bat`. |
| **App doesn't open** | Run `python tools\fitgirl_app.pyw` from a terminal to see the error, and make sure `setup.bat` finished. |

## Support

If this project helps you, you can support the original author here:

https://ko-fi.com/sagarchaulagain

## Contributing

Contributions are welcome! Please feel free to submit issues, feature requests, or pull requests.

1. Clone the repository
2. Make your changes (`add-on/` for the FDM add-on, `tools/` for the app and extract tools)
3. Test the add-on with FDM (rebuild with `package.bat`), or run `python tools\fitgirl_app.pyw`
4. Submit a pull request

## License

This project is licensed under the MIT License - see the [LICENSE](LICENSE) file for details.

## Disclaimer

This software is for educational purposes and to facilitate legitimate downloads. Please respect copyright laws and only download content you have the right to access. The authors are not responsible for any misuse of this software.
