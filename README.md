# <img src="icon.png" width="40" alt=""> YTGrab Desktop

A small, Dracula-themed Windows app for saving YouTube and YouTube Music videos, audio and playlists. Paste a link, choose what you want and press the download button.

## Download
1. Go to **Releases** and download `YTGrab.exe`.
2. Run it. The first time, allow it to download FFmpeg (about 100 MB).

You don’t need to install Python. The app isn’t code-signed, so Windows may warn about an unknown publisher.

## Features
- **Videos:** saved as MP4 in Best, 1080p, 720p or 480p (depending on what the video offers).
- **Audio:** saved as MP3 with metadata. YouTube Music links work too.
- **Preview:** see the thumbnail and title before downloading, plus the channel and length for single videos.
- **Trim:** save just part of a single video or audio using hour, minute and second boxes. Trimming takes longer than a normal download.
- **Playlists:** load a playlist, tick the items you want, and save them as video or audio (up to the first 500 items).
- **Queue:** add several downloads, follow their progress, and cancel or retry them.
- **Downloaded files:** a list of what you’ve saved. Double-click to open a file. Clearing the list doesn’t delete your files.
- **Folders:** separate download folders for videos, audio and playlists, which you can change.
- **Link detection:** a copied YouTube link is filled in for you when the link box is empty.
- **Updates:** the **Update yt-dlp** button updates the download engine, which often fixes downloads that stop working.

## File names
Downloads are named automatically by channel and title, so they’re easy to find. Playlist items also include the playlist name and their position, so they stay in order.

Files go to `Downloads\YTGrab` unless you choose other folders.

## Cookies (optional)
Most public videos don’t need them. For age-restricted or private videos your account can view, or a “bot check”, press **Cookies**, pick a source, press **Test**, then **Save**.

Firefox is the most reliable browser for this. Chrome, Edge and other Chromium browsers often block access on Windows. If yours does, or isn’t listed, use an exported `cookies.txt` file.

A cookies file gives access to your account, so never share it. Heavy downloading while signed in can get an account limited.

## “Send to YTGrab” browser button (optional)
1. Open the app once.
2. Download `ytgrab-desktop.user.js` from **Releases** and add it to a userscript manager such as Tampermonkey.
3. Press **Send to YTGrab** on a YouTube page.

If you move the app, open it once again. To remove the link handler, run `YTGrab.exe --unregister`.

## Fair use of the app
Download only what you have permission to save, and follow YouTube’s terms and your local laws.

## For developers
To run from source, install Python 3.10 or newer and double-click `test.bat`. GitHub Actions builds the `.exe` on each push to `main` or `master`. Publishing a release with a tag such as `v1.0` attaches `YTGrab.exe` and the userscript to it.

## License
GPL-3.0-or-later (see `LICENSE`). The app includes [yt-dlp](https://github.com/yt-dlp/yt-dlp), which has its own licenses, and downloads [FFmpeg](https://ffmpeg.org/) on first use.
