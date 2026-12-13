# Cloud Uploader (NVDA add-on)

Upload any file to the cloud and share its download link, all from your keyboard. The anonymous servers ask for no account and no API key. And if you prefer a permanent link, you can use your own Dropbox account. You can also download audio from YouTube as MP3, and if the add-on needs ffmpeg or anything else to work, it can download that for you.

## What's new in 5.1.1

- Removing a link from History now asks first. For Dropbox links, it asks whether you want to delete the file from Dropbox or only remove the link from your history.

## What's new in 5.1.0

- Upload to your own Dropbox account for a permanent direct download link. Sign in once in your browser, no API key needed. You can disconnect Dropbox any time in Settings. Dropbox is completely optional: no Dropbox account or linking is needed for Cloud Uploader to work, and the other hosts need no account. You don't need the Dropbox app installed or open on your computer. CloudUploader talks to Dropbox directly, and your files land in the Apps/CloudUploader NVDA folder in your account. Dropbox uploads are not anonymous, the file goes to your own account. Dropbox places may be limited: not necessarily, but at some point new accounts might not be able to link until more places are available; the other hosts are not affected. Only Dropbox uploads can be deleted from the server from inside the add-on (in History, or right after uploading); the other hosts do not let Cloud Uploader delete your file, so it stays until it expires or they remove it.

## What's new in 5.0.0

- Download audio from YouTube, converted to MP3
- The add-on can download ffmpeg for you when it's needed, and everything else it requires
- Full French translation
- Some bug fixes

## Download

[cloudUploader.nvda-addon](https://github.com/Nadayy/CloudUploader/releases/download/v5.1.1/cloudUploader.nvda-addon)

See [doc/en/readme.html](doc/en/readme.html) for full usage instructions.

## Support this add-on

If Cloud Uploader has been useful to you, you can support development at [ko-fi.com/naday](https://ko-fi.com/naday).

## License

GPL v2 or later. See [LICENSE](LICENSE).
