# Cloud Uploader

Upload any file to the cloud and share its download link, all from your keyboard. The anonymous servers ask for no account and no API key. And if you prefer a permanent link, you can use your own Dropbox account.

## Usage

Everything starts from one shortcut: **NVDA+alt+o**. It opens a menu with:

- **Upload a file** — paste a file path, a folder path, or a YouTube link in the box, or press Browse to pick a file; you can also press Ctrl+V in the box to paste a file you copied in Explorer — nothing is ever filled in automatically; a pasted YouTube link downloads just its audio straight away, then pick an upload host and expiry.
- **Record** — record a new clip (microphone, computer audio, or both), then pick an upload host and expiry.
- **Background recording** — starts a headless recording with no window (uses your default source and devices). Press NVDA+alt+o again (no need to open the menu) to stop it and open the usual record dialog to preview, edit, and upload.
- **History** — browse your upload history. Enter opens options: Copy link, Open in browser, Remove link from history; Control+C copies the link directly; the Delete key removes a link too. Removing a link always asks first: for normal hosts it confirms, and the file stays on the server until it expires; for Dropbox links it asks whether you want to delete the file from Dropbox or only remove the link from your history. Only Dropbox uploads can be deleted from the server: for those, the options also have "Delete from Dropbox", which deletes the file from your Dropbox and its link stops working. The other hosts do not let Cloud Uploader delete your file, so it stays on their server until it expires or they remove it. Expired links drop off the list automatically.

Each menu item's underlined letter (U, R, B, H) can be pressed directly once the menu is open, the same as any other Windows menu. Escape closes the menu without doing anything.

Only one shortcut is assigned by default, to avoid clashing with NVDA's own commands or other add-ons. Every menu item can also be reached as its own separately-assignable command from NVDA's Input Gestures dialog (NVDA+N → Preferences → Input gestures → Cloud Uploader) — including "Record" on its own, for a direct recording shortcut without opening the menu first.

Each of "Record," "Background recording," and "History" can be hidden from the NVDA+alt+o menu individually in Settings, for example if you've given it its own shortcut and don't need it cluttering the menu, or just don't use it. If all three are hidden, NVDA+alt+o skips the menu entirely and goes straight to choosing a file to upload.

### YouTube links

When you choose "Upload a file", a box opens. Paste a file path, a folder path, or a YouTube link in it, or press Browse to pick a file. If you copied a file in Explorer, press Ctrl+V in the box to paste its path — nothing is ever filled in automatically. A pasted YouTube link downloads just the audio straight away, without ever going through the file picker, and then uploads it like any other file. The file picker itself is only for browsing for a file. By default it converts the audio to MP3 with ffmpeg first; you can turn that off in Settings ("Convert YouTube audio to MP3"), and then the audio is uploaded exactly as downloaded, usually Opus in a .webm file, and no ffmpeg is needed for it at all. Downloaded files are saved in Music/CloudUploader/downloads, separate from your microphone recordings. The first time you do this, it asks before downloading yt-dlp, a small free tool that does the actual downloading, from GitHub; yt-dlp is kept separate from the add-on so it can update itself whenever YouTube changes break it. You can also check for yt-dlp updates yourself from Settings. Downloading from YouTube goes against YouTube's terms of service, and some videos (for example age-restricted ones) cannot be downloaded at all. On Windows 7, the add-on uses a Windows 7 build of yt-dlp from an unofficial fork, kept current for older Windows, and QuickJS, a small extra tool that it downloads from GitHub and sets up the first time you paste a YouTube link; together they handle today's YouTube. If that build cannot be downloaded, it falls back to yt-dlp 2024.09.27, the newest official version that still runs on Windows 7, which is old and may fail on videos the newest yt-dlp handles.

### ffmpeg

ffmpeg is the free tool Cloud Uploader uses to encode recordings to MP3 or FLAC and to convert YouTube audio to MP3. If it is not installed, Cloud Uploader will offer to download it for you (about 120 MB, from gyan.dev) when you need it, or you can download it yourself from Settings, where you can also see which version is installed, once it has been checked. If you say no to the download, the YouTube audio is still downloaded in its original format (usually Opus) and uploaded that way, even when "Convert YouTube audio to MP3" is checked.

### Recording

The record dialog lets you capture the microphone, computer audio, or both together, with Preview, Undo/Redo, silence removal, noise reduction, volume normalizing, and (with both sources) separate volume sliders. Recordings are encoded to MP3, WAV, or FLAC (via ffmpeg) before upload, based on your Settings.

## Upload hosts

Files are uploaded to whichever host you pick. Every host except Dropbox is anonymous; Dropbox uploads go to your own account:

| Host | Link type | Retention |
|---|---|---|
| Litterbox (catbox.moe) | Direct download | 1 hour–3 days, your choice |
| Gofile | Download page | ~10 days |
| Catbox (catbox.moe) | Direct download | Permanent |
| Filebin | Download page | ~6 days |
| Uguu | Direct download | ~48 hours |
| Buzzheavier | Download page (not a direct link) | 15 days, +3 days per download, up to 45 |
| x0.at | Direct download | 3–100 days, depending on file size |
| temp.sh | Download page (not a direct link) | 3 days |
| tmpfile.link | Direct download | 7 days |
| Dropbox (your own account) | Direct download | Permanent, until you delete it |

## Terms of service and acceptable use

**Every host listed above is a free, independently-operated third-party service, not something this add-on runs itself.** Each has its own rules on file size, allowed content, and what happens if those rules are broken. This add-on does not check file content or enforce these rules for you — it is your responsibility to follow each host's terms. A summary, as of 2026:

- **Litterbox / Catbox** (catbox.moe): Catbox caps files at 200 MB; Litterbox (temporary) allows up to 1 GB. Both disallow `.exe`, `.scr`, `.cpl`, `.doc*`, and `.jar` files, and ban child sexual abuse material, malware, full pirated TV/anime episodes, and heavy gore. Commercial use (e.g. as a CDN or ecommerce image host) requires prior approval. Violations result in the file being deleted and **your IP address being blacklisted** from the service.
- **Gofile**: No officially published per-file size limit, but free accounts have a traffic allowance (historically around 100 GB/month) and are rate-limited per endpoint — exceeding limits can return errors or trigger a **temporary IP block**. Free-tier files are generally kept around 10 days unless downloaded; content that violates their terms may be removed and accounts restricted.
- **Filebin**: No fixed per-file size cap, but the service has an overall storage capacity limit and will reject new uploads when it's full. IP addresses are logged for abuse handling and **may be shared with law enforcement on request**; IPs found uploading malicious content are blocked. Content is not automatically moderated, but is expected to comply with the terms (no illegal, copyrighted, or malicious material).
- **Uguu**: 128 MiB max file size on the official instance, with a short automatic expiry (a few hours to a few days). Malware is explicitly disallowed. Copyright takedowns go through abuse@pomf.se.
- **Buzzheavier**: no fixed file size limit, and it keeps your original file name. Free files start at 15 days and each download adds 3 days (up to 45). The link Cloud Uploader gives you opens a download page, which has the direct link on it. **x0.at**: 1 GiB max file size, direct link, keeps your file name (cleaned up), and keeps files 3 to 100 days depending on their size. Both are free, independently-operated services with their own rules against abuse; violations can get files removed and **your IP blocked**. There is no way to choose how long a file is kept on either of them.
- **temp.sh**: 4 GB max file size; files expire after 3 days. The link Cloud Uploader gives you opens a download page, not a direct link. temp.sh publishes no terms of service and states no content rules.
- **tmpfile.link**: 100 MB max file size; anonymous uploads are deleted after 7 days. No illegal content, no copyrighted material you don't have the right to share, no malware, no personal information of others without their consent, no CSAM or exploitative content, and no content intended to harass, threaten, or harm others. Full terms: https://tmpfile.link/terms
- **Dropbox**: the one host that uses your own account. The first time you pick it, your browser opens so you can sign in to Dropbox and allow access; after that, uploads go straight to the Apps/CloudUploader NVDA folder in your Dropbox and you get a permanent direct download link. Cloud Uploader can only see that one app folder, nothing else in your Dropbox. Files count against your Dropbox storage, and anyone with the link can download the file, so delete it from Dropbox when you no longer want it shared; you can do that from inside the add-on, in History or right after uploading, with "Delete from Dropbox". That only works for Dropbox: the other hosts do not let Cloud Uploader delete your file, so it stays on their server until it expires or they remove it. You can disconnect Dropbox any time in Settings. Dropbox is completely optional: you do not need a Dropbox account, and you do not need to link anything, for Cloud Uploader to work; the other hosts need no account. You don't need the Dropbox app installed or open on your computer. CloudUploader talks to Dropbox directly, and your files land in the Apps/CloudUploader NVDA folder in your account. A Dropbox upload is not anonymous: the file is stored in your own Dropbox account. Dropbox places may be limited: not necessarily, but at some point new accounts might not be able to link until more places are available. The other hosts are not affected by this.

**In short:** stick to reasonable, legal content and reasonable file sizes, and don't rely on any of these hosts for anything sensitive, permanent, or high-volume. If a host blocks your IP for a terms violation, that block is enforced by the host itself — this add-on has no way to appeal it or work around it for you.

A short summary of this notice is shown, in a dialog, the first time NVDA starts after installing this add-on. You must check "I have read and understand the above" before Agree becomes available. Choosing Disagree, or dismissing the dialog with Escape, does not record acceptance, so it will be shown again the next time NVDA starts. It will not be shown again after that unless the wording of this notice is meaningfully updated in a future version — everyday updates (new features, bug fixes) won't bring it back.

## Settings

Available under NVDA+control+g → Cloud Uploader: a default host, auto-copy on upload, history size, YouTube downloads (the yt-dlp version, checked when needed, with a button to check for updates; a checkbox to convert YouTube audio to MP3; a checkbox to keep the downloaded YouTube audio after uploading (on by default — turn it off and the file is deleted once the upload succeeds, or if you cancel or close the flow before uploading); on Windows 7 also the QuickJS version, checked when needed, with a button to set it up), recording options (format, quality, device, channels, auto-start recording, ffmpeg path, with a button to download ffmpeg), which items show up in the NVDA+alt+o menu, a Dropbox connection status with a "Disconnect Dropbox" button, and a "View debug log" button showing Cloud Uploader's own recent log lines - useful for troubleshooting or reporting a bug, without digging through NVDA's full log.

## Notes

- Only one upload runs at a time.
- Uploading, viewing history, and background recording are all disabled until you've agreed to the terms of service notice above. If you dismiss it without agreeing, restart NVDA to see it again.
- All shortcuts can be reassigned from NVDA's Input Gestures dialog (NVDA+N → Preferences → Input gestures → Cloud Uploader).

## Support

If Cloud Uploader has been useful to you, a "Donate to support development"
button is available in Settings, or you can go directly to
[ko-fi.com/naday](https://ko-fi.com/naday).

## Contact

Questions, bug reports, or feature requests: dianarl0206@gmail.com
